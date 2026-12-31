"""只读统计本次运行的调度区间和 Agent 计量。每次实际预留只取一份用量。"""
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
import json
import re

if __package__:
    from . import collab, infinity
    from .interactions import checkpoint, ERRORS
else:
    import collab, infinity
    from interactions import checkpoint, ERRORS

GATEWAYS = ("gateway_https_responses", "gateway_https_chat_completions")
# 发布任务归属，不发布会话、工作目录或 Agent 自报身份。
DUAL_ACTORS = {
    "1": "input_check", "2.1": "design", "2.2": "verification",
    "2.3.request": "verification", "2.3.offer": "design", "2.3.confirm": "verification",
    "3.1": "design", "3.2": "verification", "3.3": "eda", "3.4": "eda",
    "3.5.check": "verification", "3.5": "scheduler", "4": "scheduler",
    "3.sync": "scheduler", "3.5.debug": "debug", "3.5.audit": "auditor",
    "3.report.design": "design", "3.report.verification": "verification",
    **collab.REVIEW_SEATS, **dict.fromkeys(collab.REVIEW_GATES, "scheduler"),
    "2.split": "planner", "2.units": "scheduler",
    "2.criteria": "criteria", "3.mutants": "mutants", "3.mutation": "eda",
}


def dual_actor(key):
    return DUAL_ACTORS.get(key) or infinity.actor(key)


def _reused(task):
    return task.get("outcome") == "REUSED" or task.get("status") == "REUSED"


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return at if at.tzinfo else None
    except ValueError:
        return None


def _ms(start, end):
    if start is None or end is None or start > end:
        return None
    return round((end - start).total_seconds() * 1000, 3)


def _union(rows):
    """并行席位、两侧方案、实现等重叠的调度时间只计一次。"""
    total, right = 0, None
    for row in sorted((r for r in rows if r["_start"]), key=lambda r: r["_start"]):
        first, last = row["_start"], row["_end"]
        if not last or last < first:
            continue
        total += max(0, (last - max(first, right or first)).total_seconds())
        right = max(right or last, last)
    return round(total * 1000, 3) if right else None


def _review_overlap(rows):
    """分别合并每组席位的调度区间，再求两组交集。不计本地裁决和复用。"""
    design, verification = ([r for r in rows if r["step"] == group and r["agent"]]
                            for group in ("2.4", "2.5"))
    left, right = _union(design), _union(verification)
    if left is not None and right is not None:
        return round(left + right - _union(design + verification), 3)


def _plan_elapsed(state):
    """只对当前基线已冻结的方案计时，包含写稿至终检间的等待和返修。"""
    audit = state["tasks"].get("2.6", {})
    if audit.get("status") != "DONE" or audit.get("outcome") != "COMPLETE" or not audit.get("frozen"):
        return None
    start = end = None
    for event in state.get("events", []):
        if event.get("input_changed"):
            start = end = None
        name = event["event"]
        if start is None and name in ("task_started:2.1", "task_started:2.2"):
            start = _timestamp(event.get("at"))
        if name == "task_started:2.6":
            end = None
        if name == "task_boundary:2.6":
            end = _timestamp(event.get("at"))
    return _ms(start, end)


def _timeline(state, steps, now):
    events = state.get("events", [])
    origin, stop = None, None
    rows, active, latest = [], {}, {}
    incomplete, waiting = False, False

    def finish(key, at):
        row = active.pop(key, None)
        if row:
            row["_end"] = at
        return row

    for index, event in enumerate(events, 1):
        stamp = event.get("at")
        at = _timestamp(stamp)
        if not at:
            # 缺时间的调用仍可按预留事件计数，不能丢掉调用或把耗时补成零。
            incomplete = True
        else:
            stop = at
        op, _, key = event["event"].partition(":")
        # 同一次子模块调度会连续推进多批并行任务。只在暂停后另起计时区间，不重复预留 Agent。
        if op == "unit_wave_started" and "2.units" not in active:
            op, key = "task_started", "2.units"
        if (event["event"] == "task_boundary:2.units" and index < len(events)
                and events[index]["event"] == "unit_wave_started"):
            continue
        if op == "run_started":
            origin = at
        elif op == "human_required":
            # 一侧需要人工决策时，另一侧可能尚在收件。暂以此处为终点，
            # 有后续收件边界则覆盖，跨越恢复事件则不计人工等待。
            waiting = True
            for row in active.values():
                row["_end"] = at
                if row["agent"]:
                    row.update(_index=index, _event=event["event"], _at=stamp)
        elif op in ("paused", "step_limit_reached", "resumed"):
            waiting = False
            for task in list(active):
                finish(task, active[task]["_end"] or at)
        elif key in steps:
            if op == "task_started":
                waiting = False
                if finish(key, at):
                    incomplete = True
                row = dict(task=key, step=steps[key], started_at=stamp if at else None, agent=False,
                           _start=at, _end=None, _index=index, _event=event["event"], _at=stamp)
                rows.append(row)
                latest[key] = active[key] = row
            elif op == "agent_budget_reserved" and key in latest:
                latest[key]["agent"] = True
            elif op == "task_boundary":
                row = finish(key, at)
                # 返工裁决会在收件边界前使自身失效，裁决版本需取启动快照。
                if row and row["agent"]:
                    row.update(_index=index, _event=event["event"], _at=stamp)
                elif not row and not waiting:
                    # 人工恢复同一尝试时有时只保存收件边界，不补算等待期间。
                    incomplete = True
                if key == "4" and state["status"] == "COMPLETE":
                    break

    running = state["status"] == "RUNNING" or (waiting and any(
        state["tasks"][key]["status"] == "RUNNING" for key in active))
    if running and stop:
        stop = max(now, stop)
    for key, row in active.items():
        row["running"] = running and state["tasks"][key]["status"] == "RUNNING"
        if row["running"]:
            row["_end"] = stop
        elif not row["_end"]:
            incomplete = True
    return rows, latest, origin, stop, incomplete


def _count(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _audit(task):
    return task.get("model_audit") or (task.get("record") or {}).get("model_audit") or {}


def _usage(rows):
    jobs = [r for r in rows if r["agent"]]

    def summed(field):
        known = [r[field] for r in jobs if r[field] is not None]
        return sum(known) if known else None

    inputs, outputs = summed("input"), summed("output")
    return dict(input=inputs, output=outputs, total=None if inputs is None and outputs is None
                else (inputs or 0) + (outputs or 0), jobs=len(jobs),
                reported=sum(not r["partial"] for r in jobs),
                partial=any(r["partial"] for r in jobs),
                cli=sum(r["source"] == "cli" for r in jobs))


class Metrics:
    def __init__(self, read, steps):
        self.read, self.steps = read, steps
        self.archive = lru_cache(maxsize=512)(self._archive)
        self.cli_usage = lru_cache(maxsize=256)(self._cli_usage)

    def _archive(self, run, index, event, at, key):
        task = checkpoint(self.read, run, index, event, at)["tasks"][key]
        audit = _audit(task)
        # 不缓存历史工程、输入、票据或其他任务。
        fields = ("source", "actual_model", "expected_model", "status", "error", "requests",
                  "completed", "input_tokens", "output_tokens", "seconds")
        # 对齐判断和全量终检退回时，边界快照已递增 attempt、清空审计。
        # charged_attempt 仍指向实际预留的作业，不能拿下一版的用量。
        attempt = task.get("charged_attempt") if task["status"] == "PENDING" else task["attempt"]
        return attempt, {k: audit[k] for k in fields if k in audit}

    def _json(self, path):
        try:
            data = json.loads(self.read(path, 2 * 1024 * 1024))
            return data if isinstance(data, dict) else {}
        except ERRORS:
            return {}

    def _cli_usage(self, path):
        # 只接受单个作业内唯一的完整结束事件。CLI 数据单独标注，不据此认定模型。
        try:
            limit = 4 * 1024 * 1024
            raw = self.read(path, limit + 1)
            if len(raw) > limit:
                return None
            turns = []
            for line in raw.rpartition(b"\n")[0].splitlines():
                if b"turn.completed" not in line:
                    continue
                item = json.loads(line)
                if isinstance(item, dict) and item.get("type") == "turn.completed":
                    turns.append(item.get("usage"))
            if len(turns) == 1 and isinstance(turns[0], dict):
                return {k: _count(turns[0].get(k)) for k in ("input_tokens", "output_tokens")}
        except ERRORS:
            pass
        return None

    def _measure(self, row, run, saved):
        key, attempt = row["task"], row["attempt"]
        base = f"state/jobs/agent/{run}-{key}-{attempt}"
        seconds = saved.get("seconds")
        recorded = saved.get("source") in GATEWAYS and all(
            _count(saved.get(f)) is not None for f in ("input_tokens", "output_tokens"))
        job = self._json(base + ".json") if attempt and not recorded else {}
        row["job_ms"] = (round(seconds * 1000, 3) if type(seconds) in (int, float) and 0 <= seconds < 2**40
                         else _ms(_timestamp(job.get("started_at")), _timestamp(job.get("finished_at"))))
        candidates = [saved, job.get("model_audit")]
        if attempt and not any(isinstance(a, dict) and a.get("source") for a in candidates):
            locked = self._json(f"runs/{run}/tasks/{key}-a{attempt}/submission.json")
            candidates.append(locked.get("model_audit"))
        audits = [a for a in candidates if isinstance(a, dict) and a.get("source") in GATEWAYS]
        # 作业、检查点和锁定提交中的计量是副本；不跨来源拼接缺失字段。
        audit = max(audits, key=lambda a: sum(_count(a.get(f)) is not None
                    for f in ("input_tokens", "output_tokens")), default={})
        source = "gateway" if audit else None
        if not audit and job.get("state") == "EXITED" and job.get("runtime") in ("docker", "podman"):
            usage = self.cli_usage(base + ".stdout")
            if usage and any(v is not None for v in usage.values()):
                row.update(cli_input=usage["input_tokens"], cli_output=usage["output_tokens"])
                source = "cli"
        inp, out = _count(audit.get("input_tokens")), _count(audit.get("output_tokens"))
        requests, completed = _count(audit.get("requests")), _count(audit.get("completed"))
        incomplete = bool(audit.get("error")) or not requests or requests != completed
        actual = collab.model_name(audit.get("actual_model"))
        if incomplete or actual != audit.get("expected_model") or audit.get("status", "confirmed") != "confirmed":
            actual = None
        row.update(input=inp, output=out, source=source, model=actual, requests=requests, completed=completed,
                   partial=incomplete or inp is None or out is None)

    def collect(self, state, now=None):
        run = state["run_id"]
        flow = state.get("flow", "classic")
        dual = flow == "dual"
        collaborative = flow in collab.FLOWS
        mapping = infinity.steps(state, self.steps)
        rows, latest, start, stop, incomplete = _timeline(state, mapping, now or datetime.now(timezone.utc))
        models = defaultdict(list)
        for row in rows:
            key = row["task"]
            current = state["tasks"].get(key, {"status": "SKIPPED"})
            if dual or collaborative:
                row["actor"] = dual_actor(key)
            attempt, audit = None, {}
            # 跳过的版本没有启动事件，例如复验通过后跳过 Debug。最近一次真实调用仍以历史快照为准。
            if latest[key] is row and current.get("status") not in ("PENDING", "SKIPPED") and not _reused(current):
                attempt, audit = current.get("attempt"), _audit(current)
            else:
                try:
                    attempt, audit = self.archive(run, row["_index"], row["_event"], row["_at"], key)
                except ERRORS:
                    if row["agent"] and latest[key] is row:
                        attempt = current.get("charged_attempt")
            row["attempt"] = _count(attempt)
            row["offset_ms"] = _ms(start, row["_start"])
            row["active_ms"] = _ms(row["_start"], row["_end"])
            row["finished_at"] = row["_end"].isoformat() if row["_end"] and not row.get("running") else None
            if row["agent"]:
                self._measure(row, run, audit)
                models[row["model"]].append(row)

        stages = []
        # 双 Agent 模式保留任务编号，但方案、定稿和修复共用一个执行阶段。
        ids = collab.steps(state) if collaborative else dict.fromkeys(self.steps.values())
        if state.get("workflow_id") == "infinity":
            ids = [*ids, *(k for k in mapping if infinity.actor(k))]
        for stage in (("1", "23", "4") if dual else "134" if flow == "collab" and "2.criteria" not in ids else "1234"):
            members = [r for r in rows if r["step"][0] in stage]
            steps = []
            for key in ids:
                if key[0] not in stage:
                    continue
                if not collaborative and key in (*collab.REPORT_STEPS, *collab.UNIT_STEPS, *collab.ASSURANCE_STEPS, *collab.REVIEW_STEPS,
                                                 "3.sync", "3.5.debug", "3.5.audit"):
                    continue
                tasks = [r for r in members if r["step"] == key]
                if dual and key in ("2.3.judge", "2.4", "2.5", "2.6"):
                    continue
                if key in ("2.3.judge", "2.6") and state["tasks"] and key not in state["tasks"] and not tasks:
                    continue
                steps.append(dict(id=key, active_ms=_union(tasks), usage=_usage(tasks),
                                  reused=_reused(state["tasks"].get(key, {})),
                                  tasks=[{k: v for k, v in r.items() if not k.startswith("_")} for r in tasks]))
            stages.append(dict(id=stage, active_ms=_union(members), usage=_usage(members), steps=steps))
            if stage == "2" and not collaborative:
                stages[-1]["review_overlap_ms"] = _review_overlap(members)
                stages[-1]["plan_elapsed_ms"] = _plan_elapsed(state)
        events = state.get("events", [])
        actors = []
        if dual or collaborative:
            extra = ["debug"] if collaborative else []
            if collaborative and "3.5.audit" in ids:
                extra.append("auditor")
            if collab.paired(state):
                extra.extend(collab.reviewers(state))
            if collab.assured(state):
                extra.extend(("criteria", "mutants"))
            if flow == "hierarchical":
                extra.append("planner")
            if state.get("workflow_id") == "infinity":
                extra.extend(("planner", "expert"))
            for actor in ["design", "verification", *extra, "input_check"]:
                calls = [r for r in rows if r["actor"] == actor and r["agent"]]
                actors.append(dict(actor=actor, active_ms=_union(calls), usage=_usage(calls)))
        return dict(run_id=run, updated=events[-1].get("at") if events else None, timing_incomplete=incomplete,
                    flow=flow, actors=actors,
                    started_at=start.isoformat() if start else None, as_of=stop.isoformat() if stop else None,
                    elapsed_ms=_ms(start, stop), active_ms=_union(rows), usage=_usage(rows), stages=stages,
                    models=[dict(model=m, usage=_usage(group)) for m, group in models.items()])
