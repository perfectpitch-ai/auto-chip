"""多工作流的只读任务索引。仅缓存公开字段，不聚合文件、会话、日志或任务包。"""
import hashlib
import json
import os
import re
import threading

import yaml

if __package__:
    from . import collab, evidence, metrics, infinity
else:
    import collab, evidence, metrics, infinity

_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError)
_STATES = {"READY", "RUNNING", "PAUSED", "NEEDS_HUMAN", "COMPLETE", "NOT_STARTED"}
_PRIORITY = ("RUNNING", "WAITING", "BLOCKED", "INFRA_ERROR", "FAIL", "PAUSED", "AWAITING_PEER",
             "READY", "DONE", "REUSED", "PENDING", "SKIPPED")
_REVIEWS = {"2.4": "designReview", "2.5": "verifyReview", "3.5": "resultReview"}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_MODULE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,95}")


def base_entry(block, open_file):
    """A Base commit can precede publication of state.json. Never mix epochs."""
    try:
        with open_file(block, "state/base/current.json") as stream:
            entry = json.load(stream)
        return entry["run_id"], entry["epoch"], entry["baseline_ref"]
    except FileNotFoundError:
        return None  # Legacy and synthetic runs use only the state projection.


def check_entry(state, entry):
    if entry is not None:
        raw = json.dumps(state["baseline"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if (state["run_id"], state["epoch"], hashlib.sha256(raw.encode()).hexdigest()) != entry:
            raise ValueError("Base 运行入口与状态导出不一致")


def _actor(key):
    review = re.fullmatch(r"(2\.4|2\.5|3\.5)\.r[1-3]", key)
    if review:
        return _REVIEWS[review[1]]
    role = {"2.3.judge": "judge", "2.6": "final"}.get(key, metrics.dual_actor(key))
    return role if role and role not in ("scheduler", "eda") else "agent"


def _task_status(task, tasks, workflow):
    status = task["status"]
    if status not in _PRIORITY:
        raise ValueError
    if status == "RUNNING" and workflow not in ("RUNNING", "NEEDS_HUMAN"):
        return "PAUSED" if workflow == "PAUSED" else "READY"
    if status in ("DONE", "SKIPPED") and task.get("outcome") in ("FAIL", "BLOCKED", "INFRA_ERROR", "REUSED"):
        return task["outcome"]
    if status == "PENDING" and "deps" in task and all(
            tasks.get(k, {}).get("status") in ("DONE", "SKIPPED") for k in task["deps"]):
        return "READY"
    return status


def nodes(state, steps):
    """任务是最小执行单元。同一角色在不同任务中独立计数，重试保留原任务号。"""
    tasks = state["tasks"]
    result = []
    for key, task in tasks.items():
        if not _ID.fullmatch(key):
            raise ValueError
        kind = task["kind"]
        agent = kind in ("agent", "review")
        role = _actor(key) if agent else ("eda" if kind == "eda" else "scheduler")
        deps = [k for k in task.get("deps", []) if k in tasks and _ID.fullmatch(k)]
        result.append(dict(id=key, role=role, task=key, step=steps.get(key, ""),
                           attempt=collab._number(task.get("attempt"), 1),
                           status=_task_status(task, tasks, state["status"]),
                           deps=deps, order=len(result)))
    return result


def phases(block, state, open_file):
    """Publish only a complete partition from this run's frozen workflow.

    Never consult today's YAML for a historical run or export the surrounding
    configuration. Legacy runs and partial snapshots still have their own DAG.
    """
    if state.get("workflow_id") == "infinity":
        return []  # Dynamic occurrences live in the atomic checkpoint, not the frozen release.
    run = state.get("run_id")
    if not isinstance(run, str) or not _ID.fullmatch(run) or not state.get("tasks"):
        return []
    try:
        limit = 4 * 1024 * 1024
        with open_file(block, f"runs/{run}/config.snapshot.json") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            return []
        workflow = json.loads(raw)["workflow"]
        if workflow["flow"] != state.get("workflow_id", state.get("flow", "classic")):
            return []
        remaining = set(state["tasks"])
        result = []
        for name, ids in workflow["phases"].items():
            if (not name.strip() or len(name) > 120 or not name.isprintable()
                    or not isinstance(ids, list) or not ids):
                return []
            for key in ids:
                if not isinstance(key, str) or not _ID.fullmatch(key) or key not in remaining:
                    return []
                remaining.remove(key)
            result.append(dict(name=name, tasks=ids))
        return [] if remaining else result
    except _ERRORS:
        return []


def initial_workflow(block, open_file):
    """Only the public workflow identity is needed before the first checkpoint."""
    try:
        with open_file(block, "config/workflow.yaml") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) <= 256 * 1024 and yaml.safe_load(raw).get("flow") == "infinity":
            return dict(flow="collab", workflow_id="infinity", phases=[])
    except (*_ERRORS, yaml.YAMLError, IndexError):
        pass
    return {}


def _project(state, steps, unit=None):
    run, status, flow = state["run_id"], state["status"], state.get("flow", "classic")
    if not _ID.fullmatch(run) or status not in _STATES or flow not in ("classic", "dual", *collab.FLOWS):
        raise ValueError
    if unit:
        parent, epoch, name, revision, child_run = unit
        source = state["unit_context"]
        if (flow != "collab" or run != child_run or source.get("parent") != parent or source.get("id") != name
                or collab._number(source.get("epoch")) != epoch or collab._number(source.get("revision")) != revision):
            raise ValueError
        return nodes(state, steps)
    project = state.get("baseline", {}).get("configs", {}).get("project", {})
    name = project.get("block_id")
    verdict = state.get("acceptance", {}).get("acceptance_status")
    workflow_id = state.get("workflow_id", flow)
    if not _ID.fullmatch(workflow_id):
        raise ValueError
    result = dict(name=name[:120] if isinstance(name, str) else "", run=run, flow=flow, workflow_id=workflow_id, status=status,
                  verdict=verdict if verdict in ("PASS", "FAIL") else "",
                  nodes=nodes(state, steps), epoch=collab._number(state.get("epoch"), 0))
    if workflow_id == "infinity":
        result["infinity"] = infinity.project(state, result["nodes"], steps)
    children = []
    if flow == "hierarchical":
        epoch = collab._number(state.get("epoch"))
        seen = set()
        for row in state.get("hierarchy", {}).get("units", []):
            module, child_run = row.get("id"), row.get("run_id")
            revision = collab._number(row.get("revision"))
            if (epoch is None or revision is None or not isinstance(module, str) or not _MODULE.fullmatch(module)
                    or not isinstance(child_run, str) or not _ID.fullmatch(child_run) or module in seen):
                continue
            seen.add(module)
            children.append((run, epoch, module, revision, child_run))
    active = status == "RUNNING" and state["tasks"].get("2.units", {}).get("status") == "RUNNING"
    return result, children, active


class Portfolio:
    """每个检查点只保留一版任务摘要。子线独立更新，父检查点未变时也会重新检查子线。"""

    def __init__(self, blocks, open_file, steps, activity=None, projects=None, scores=None):
        self.blocks = blocks
        self.open = open_file
        self.steps = steps
        self.activity = activity
        self.projects = projects or {}
        self.scores = scores
        self.cache = {}
        self.started = set()
        self.lock = threading.Lock()

    def _read(self, block, path, unit, keep):
        identity = block, path
        entry = None if unit else base_entry(block, self.open)
        with self.open(block, path) as stream:
            info = os.fstat(stream.fileno())
            stamp = (unit, entry, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            keep.add(identity)
            prior = self.cache.get(identity)
            if prior and prior[0] == stamp:
                return prior[1]
            state = json.load(stream)
            check_entry(state, entry)
            result = _project(state, self.steps, unit)
            if not unit:
                result[0]["phases"] = phases(block, state, self.open)
            if not unit and self.scores is not None:
                result[0]["external_score"] = evidence.external_score(state, self.scores)
        self.cache[identity] = stamp, result
        return result

    def _block(self, key, block, keep, focus):
        base = dict(key=key, name=block.name[:120], demo=(block / "DEMO_ONLY.txt").is_file(),
                    agents=[], run="", flow="", verdict="", missing_units=0)
        base.update(project=self.projects.get(block, ""), gates=[], done=0, total=0, epoch=0)
        try:
            projection, children, active = self._read(block, "state/state.json", None, keep)
        except FileNotFoundError:
            if ((block / "state").is_dir() and block not in self.started
                    and not (block / "state/base/current.json").exists()):
                return dict(base, status="NOT_STARTED", **initial_workflow(block, self.open))
            return dict(base, status="UNAVAILABLE")
        except _ERRORS:
            return dict(base, status="UNAVAILABLE")
        self.started.add(block)
        item = {**base, **projection}
        item["name"] = item["name"] or base["name"]
        tasks = list(item.pop("nodes"))
        for unit in children:
            run, epoch, name, revision, child_run = unit
            path = f"units/{run}/e{epoch}/{name}/state/state.json"
            try:
                child_tasks = self._read(block, path, unit, keep)
            except _ERRORS:
                item["missing_units"] += 1
                continue
            for seat in child_tasks:
                status = seat["status"]
                if not active and status == "RUNNING":
                    status = "PAUSED" if item["status"] == "PAUSED" else "READY"
                tasks.append(dict(seat, unit=name, status=status, child_run=child_run, revision=revision))
        # 执行进度和验收结果独立。DONE 的失败结果也已结束，仍需保留告警。
        counted = (item.get("infinity") or {}).get("nodes", tasks)
        item["total"] = sum(t["status"] != "SKIPPED" for t in counted)
        item["done"] = sum(t["status"] in ("DONE", "REUSED", "FAIL", "BLOCKED", "INFRA_ERROR",
                                           "RETURNED", "FAILED", "CANCELLED") for t in counted)
        for node in tasks:
            item["gates" if node["role"] in ("eda", "scheduler") else "agents"].append(node)
        if self.activity and focus and focus[0] == key:
            self._signals(block, item, focus[1:])
        return item

    def _signals(self, block, item, focus):
        """最多读取焦点附近 20 个正在运行的作业。路径仅由已验证的检查点构造。"""
        unit, task = focus
        agents = item["agents"]
        center = next((i for i, a in enumerate(agents)
                       if a["id"] == task and a.get("unit", "") == unit), 0)
        running = [i for i, a in enumerate(agents) if a["status"] == "RUNNING"]
        for i in sorted(running, key=lambda j: abs(j - center))[:20]:
            a = agents[i]
            prefix = f'units/{item["run"]}/e{item["epoch"]}/{a["unit"]}/' if a.get("unit") else ""
            action = self.activity(block, a.get("child_run", item["run"]), a["id"], a["attempt"], prefix)
            agents[i] = dict(a, activity=action)

    def collect(self, focus=None):
        with self.lock:
            keep = set()
            rows = [self._block(k, block, keep, focus) for k, block in self.blocks.items()]
            self.cache = {k: v for k, v in self.cache.items() if k in keep}
            return {"flows": rows}
