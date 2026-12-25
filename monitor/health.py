"""运行健康度只使用调度记录和当前作业的状态与时间，不把页面轮询当作执行进展。"""
from datetime import datetime, timezone
from functools import lru_cache
from itertools import islice
import json
import os
import re

if __package__:
    from .interactions import checkpoint, ERRORS
    from .metrics import _timestamp
else:
    from interactions import checkpoint, ERRORS
    from metrics import _timestamp

# 收件有时晚于模型或 EDA 作业退出。只有明确的终止状态才报告异常。
PHASE = {"TIMEOUT": "timeout", "STOP_UNCONFIRMED": "error", "FAILED": "error",
         "QUEUED": "queued", "RUNNING": "running"}
WORKFLOW = {"NOT_STARTED": "idle", "READY": "ready", "PAUSED": "paused",
            "NEEDS_HUMAN": "human", "COMPLETE": "complete", "RUNNING": "running"}


def _api():
    # server 调用本模块的 collect，延迟导入以共用路径检查和已知任务清单。
    if __package__:
        from . import server
    else:
        import server
    return server


def _read(block, path, limit):
    with _api().open_file(block, path) as stream:
        return stream.read(limit)


@lru_cache(maxsize=256)
def _failed(block, run, index, at):
    """历史等待只缓存失败席位名，不缓存工程和私有日志。"""
    state = checkpoint(lambda path, limit: _read(block, path, limit), run, index, "human_required", at)
    wait = state["wait"]
    if wait["category"] not in ("execution", "plan_execution", "review_execution"):
        return ()
    return tuple(key for key in wait.get("failed_tasks", [wait["task_id"]])
                 if key in _api().TASK_STEP)


def _eda_labels(state, key, spec):
    if key == "3.3":
        yield from ("build", "verification_selftest")
        return
    extension = state.get("seed_extension")
    tools = ("simulate", "coverage")
    if not extension:
        for name in spec.get("required_tools", ()):
            if name in ("check_lint", "check_cdc", "check_formal", "check_synthesis", "check_rdc"):
                yield name
    matrix = spec.get("regression_matrix", [])
    if not matrix:
        yield from tools
        return
    for group in matrix:
        config = group["config"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", config):
            continue
        seeds = group["seeds"] + state.get("additional_seeds", {}).get(config, [])
        for seed in seeds:
            if type(seed) is not int or not 0 < seed < 2**31:
                continue
            if extension and (config != extension["config"] or seed not in extension["seeds"]):
                continue
            for tool in tools:
                yield f"{tool}-{config}-{seed}"


def _jobs(state, key, spec):
    task, run = state["tasks"][key], state["run_id"]
    attempt = task.get("attempt")
    if type(attempt) is not int or attempt <= 0:
        return
    if task.get("kind") in ("agent", "review"):
        yield f"state/jobs/agent/{run}-{key}-{attempt}", None
    elif key in ("3.3", "3.4"):
        # 与验证进度一样，仅探测本次尝试前 128 组配置的预定路径，不枚举历史目录。
        for label in islice(_eda_labels(state, key, spec), 261):
            job = f"eda/{run}-{key}-a{attempt}-{label}"
            log = (f"workspaces/eda/{run}/{key}-a{attempt}/{label}/work/vcs/simulate.log"
                   if label.startswith("simulate") else None)
            yield "state/jobs/" + job, log


def _signal(block, path, log):
    record = json.loads(_read(block, path + ".json", 128 * 1024))
    status = record["state"]
    phase = PHASE.get(status)
    if status == "EXITED":
        phase = "collecting" if record.get("exit_code") == 0 else "error"
    elif status == "CREATING" and record.get("runtime") == "singularity":
        phase = "starting"
    if not phase:
        return None
    times = [_timestamp(record.get(k)) for k in ("created_at", "started_at", "finished_at")]
    if status == "RUNNING":
        # 输出只作为写入信号。没有心跳时不推断进程卡死，也不读取日志内容。
        for name in (path + ".stdout", log):
            if not name:
                continue
            try:
                with _api().open_file(block, name) as stream:
                    stat = os.fstat(stream.fileno())
                if stat.st_size:
                    times.append(datetime.fromtimestamp(stat.st_mtime, timezone.utc))
            except (ValueError, OSError, OverflowError):
                continue
    at = max(filter(None, times), default=None)
    job_id = str(record.get("slurm_id"))
    return dict(phase=phase, signal_at=at.isoformat() if at else None,
                job_id=job_id if re.fullmatch(r"[0-9]{1,20}", job_id) else None)


def _task(state, block, key, start, spec):
    row = dict(task=key, since=start, phase="running", signal_at=None, job_id=None)
    latest = None
    try:
        for path, log in _jobs(state, key, spec):
            try:
                signal = _signal(block, path, log)
            except ERRORS:
                continue
            if not signal:
                continue
            at = _timestamp(signal["signal_at"])
            if latest and (not at or at < latest):
                continue
            latest = at
            row.update(signal)
    except ERRORS:
        pass  # 计划未就绪时仍然显示调度器状态。
    return row


def _count(n):
    return n if type(n) is int and n >= 0 else None


def collect(state, block, spec=None):
    phase = WORKFLOW.get(state.get("status"), "idle")
    run = state.get("run_id")
    project = state.get("baseline", {}).get("configs", {}).get("project", {})
    counters = state.get("counters", {})
    base_limit = limit = _count(project.get("max_agent_calls"))
    starts, pending = {}, set()
    progress_at = progress_task = since = wait = None
    waits = retries = 0
    for index, event in enumerate(state.get("events", []), 1):
        op, _, key = event["event"].partition(":")
        at = event.get("at")
        if op == "task_started" and key in _api().TASK_STEP:
            starts[key] = at
            if key in pending:
                pending.remove(key)
                if retries is not None:
                    retries += 1
        elif op == "unit_wave_started":
            starts.setdefault("2.units", at)
        elif op == "task_boundary" and key in _api().TASK_STEP:
            starts.pop(key, None)
            if not wait:
                progress_at, progress_task = at, key
        elif op == "human_required":
            if not wait:
                since = at
                waits += 1
            wait = (index, at)
        elif op == "human_resolution":
            if event.get("input_changed") or event.get("route"):
                pending.clear()
            elif wait:
                # 只统计明确因执行失败、经人工处理后确实重新启动的任务。
                try:
                    pending.update(_failed(block, run, *wait))
                except ERRORS:
                    retries = None
            wait = None
        elif op in ("run_started", "paused", "step_limit_reached", "resumed"):
            since = at
            starts.clear()
        elif op == "supplemental_review_allocation" and event.get("run_id") == run:
            extra = _count(event.get("effective_max_agent_calls"))
            if extra and event.get("original_max_agent_calls") == base_limit:
                limit = extra

    active = []
    if phase in ("running", "human"):
        for key, task in state["tasks"].items():
            if key in _api().TASK_STEP and task.get("status") == "RUNNING":
                active.append(_task(state, block, key, starts.get(key), spec or {}))
    if phase == "running":
        since = min((task["since"] for task in active if task["since"]), default=None)
        statuses = {t["phase"] for t in active}
        phase = next((k for k in ("timeout", "error", "running", "queued", "starting", "collecting")
                      if k in statuses), phase)
    elif phase == "complete":
        since = progress_at
    signals = [_timestamp(t["signal_at"]) for t in active]
    signal = max(filter(None, signals), default=None)
    return dict(phase=phase, since=since, active=active, last_progress_at=progress_at,
                last_progress_task=progress_task, last_signal_at=signal.isoformat() if signal else None,
                human_waits=waits, retries=retries, steps=_count(counters.get("steps")),
                agent_calls=_count(counters.get("agent_calls")), agent_base_limit=base_limit, agent_limit=limit)
