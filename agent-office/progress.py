"""多工作流的只读任务索引。仅缓存公开字段，不聚合文件、会话、日志或任务包。"""
import json
import os
import re
import threading

_ROLES = {
    "1": "input_check", "2.split": "planner", "2.criteria": "criteria", "2.1": "design", "2.2": "verification",
    "2.3.request": "verification", "2.3.offer": "design", "2.3.confirm": "verification",
    "3.1": "design", "3.2": "verification", "3.5.check": "verification", "3.5.debug": "debug",
    "3.5.audit": "auditor", "3.mutants": "mutants",
    **{gate + "." + role: role for gate in ("3.plan", "3.exit") for role in ("gpt", "gemini")},
}


def _number(value, default=None):
    return value if type(value) is int and 0 <= value < 2**53 else default


_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError)
_STATES = {"READY", "RUNNING", "PAUSED", "NEEDS_HUMAN", "COMPLETE", "NOT_STARTED"}
_PRIORITY = ("RUNNING", "WAITING", "BLOCKED", "INFRA_ERROR", "FAIL", "PAUSED", "AWAITING_PEER",
             "READY", "DONE", "REUSED", "PENDING", "SKIPPED")
_REVIEWS = {"2.4": "designReview", "2.5": "verifyReview", "3.5": "resultReview"}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_MODULE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,95}")


def _actor(key):
    review = re.fullmatch(r"(2\.4|2\.5|3\.5)\.r[1-3]", key)
    if review:
        return _REVIEWS[review[1]]
    role = {"2.3.judge": "judge", "2.6": "final"}.get(key, _ROLES.get(key))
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


def nodes(state):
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
        result.append(dict(id=key, role=role, task=key, step=key,
                           attempt=_number(task.get("attempt"), 1),
                           status=_task_status(task, tasks, state["status"]),
                           deps=deps, order=len(result)))
    return result


def _project(state, unit=None):
    run, status, flow = state["run_id"], state["status"], state.get("flow", "classic")
    if not _ID.fullmatch(run) or status not in _STATES or flow not in ("classic", "dual", "collab", "hierarchical"):
        raise ValueError
    if unit:
        parent, epoch, name, revision, child_run = unit
        source = state["unit_context"]
        if (flow != "collab" or run != child_run or source.get("parent") != parent or source.get("id") != name
                or _number(source.get("epoch")) != epoch or _number(source.get("revision")) != revision):
            raise ValueError
        return nodes(state)
    project = state.get("baseline", {}).get("configs", {}).get("project", {})
    name = project.get("block_id")
    verdict = state.get("acceptance", {}).get("acceptance_status")
    result = dict(name=name[:120] if isinstance(name, str) else "", run=run, flow=flow, status=status,
                  verdict=verdict if verdict in ("PASS", "FAIL") else "",
                  nodes=nodes(state), epoch=_number(state.get("epoch"), 0))
    children = []
    if flow == "hierarchical":
        epoch = _number(state.get("epoch"))
        seen = set()
        for row in state.get("hierarchy", {}).get("units", []):
            module, child_run = row.get("id"), row.get("run_id")
            revision = _number(row.get("revision"))
            if (epoch is None or revision is None or not isinstance(module, str) or not _MODULE.fullmatch(module)
                    or not isinstance(child_run, str) or not _ID.fullmatch(child_run) or module in seen):
                continue
            seen.add(module)
            children.append((run, epoch, module, revision, child_run))
    active = status == "RUNNING" and state["tasks"].get("2.units", {}).get("status") == "RUNNING"
    return result, children, active


class Progress:
    """每个检查点只保留一版任务摘要。子线独立更新，父检查点未变时也会重新检查子线。"""

    def __init__(self, blocks, open_file, activity=None, projects=None):
        self.blocks = blocks
        self.open = open_file
        self.activity = activity
        self.projects = projects or {}
        self.cache = {}
        self.started = set()
        self.lock = threading.Lock()

    def _read(self, block, path, unit, keep):
        identity = block, path
        with self.open(block, path) as stream:
            info = os.fstat(stream.fileno())
            stamp = (unit, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            keep.add(identity)
            prior = self.cache.get(identity)
            if prior and prior[0] == stamp:
                return prior[1]
            result = _project(json.load(stream), unit)
        self.cache[identity] = stamp, result
        return result

    def _block(self, key, block, keep, focus):
        base = dict(key=key, name=block.name[:120], demo=(block / "DEMO_ONLY.txt").is_file(),
                    agents=[], run="", flow="", verdict="", missing_units=0)
        base.update(project=self.projects.get(block, ""), gates=[], done=0, total=0, epoch=0)
        try:
            projection, children, active = self._read(block, "state/state.json", None, keep)
        except FileNotFoundError:
            if (block / "state").is_dir() and block not in self.started:
                return dict(base, status="NOT_STARTED")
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
        item["total"] = sum(t["status"] != "SKIPPED" for t in tasks)
        item["done"] = sum(t["status"] in ("DONE", "REUSED", "FAIL", "BLOCKED", "INFRA_ERROR")
                           for t in tasks)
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
