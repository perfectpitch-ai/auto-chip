"""受信任的宿主插件。只从检查点和已准备的输入包重建作业，标准输出仅返回收据。"""
import json
import os
from pathlib import Path
import sys

from plugins import bundle
from engine.authorization import check_workspace
from capabilities.agents import agent_auth, agent_runner
from capabilities import artifacts as a
from capabilities.eda import eda_runner, execution_matrix as matrix


FRAMEWORK = Path(__file__).resolve().parents[1]


def _input(block, path, payload):
    raw = a.safe_file(block, path.relative_to(block)).read_bytes()
    if payload != {"input_sha256": a.digest(raw)}:
        raise a.NeedsHuman("作业输入包与派发摘要不匹配")
    return json.loads(raw)


def _agent(block, owner, state, task, payload, manifest):
    # Rebuild authorization independently of the dispatching process and the
    # caller's isolation settings, before reading credentials or mounting files.
    check_workspace(block, state, task, framework=FRAMEWORK)
    base = a.task_workspace(block, task)
    contract = _input(block, base/"input/task.json", payload)
    bundle.verify(block, {"input": base/"input"}, manifest)
    if any(contract[k] != task[k] for k in ("id", "kind", "role", "basis_hash", "attempt")):
        raise a.NeedsHuman("Agent 输入包与任务不匹配")
    record = agent_runner.record_file(block, state, task)
    for path in (base/"outbox", base/"work", record):
        a.safe_file(block, path.relative_to(block), must_exist=False)
    baseline = state["baseline"]["configs"]["agents"]
    if agent_runner._isolated(state):
        agent_runner.require_probe(owner, FRAMEWORK, baseline)
    config = agent_runner.task_config(baseline, task)
    reviewer = agent_runner.strict_reviewer(config, task)
    key = agent_auth.credential(baseline, block=owner, reviewer_model=config["model"] if reviewer else None)
    if key is None:
        # The worker runs from framework/, but legacy auth files may be relative to the CLI.
        auth = Path(config["auth_file"]).expanduser()
        if not auth.is_absolute():
            config = dict(config, auth_file=str(Path(os.environ["HARNESS_BASE_CWD"])/auth))
    scope = agent_runner.session_scope(block, state, task, config, key)
    try:
        return agent_runner.execute_prepared(state, config, key, record, base, base/"outbox", scope)
    except a.HarnessError as exc:
        if key and key in str(exc):
            raise a.NeedsHuman(str(exc).replace(key, "[REDACTED]")) from None
        raise


def _eda(block, state, task, slot, payload, manifest):
    if task["id"] == "3.mutation":
        from capabilities.eda import mutation_runner
        root = eda_runner.workspace(block, state, task) / a.identifier(slot)
        job = _input(block, root / "job/job.json", payload)
        bundle.verify(block, {"source": root / "source", "job": root / "job"}, manifest)
        pair = mutation_runner.verify_prepared(block, state, task, slot, job)
        return eda_runner.execute_prepared(block, FRAMEWORK, state, task, "simulate", pair, mutation_slot=slot)
    acceptance = json.loads(a.Store(block).get(state["artifacts"]["contracts/acceptance.json"]["sha256"]))
    extension = state.get("seed_extension") if task["id"] == "3.4" else None
    subset = [(extension["config"], seed) for seed in extension["seeds"]] if extension else None
    for name, pair in matrix.jobs(task["id"], acceptance, state, subset):
        if slot != matrix.job_name(name, pair):
            continue
        path = eda_runner.workspace(block, state, task)/slot/"job/job.json"
        job = _input(block, path, payload)
        bundle.verify(block, {"source": eda_runner.workspace(block, state, task)/"source",
                              "job": path.parent}, manifest)
        if job != eda_runner.job_manifest(state, acceptance, name, pair):
            raise a.NeedsHuman("EDA 作业与冻结配置或工程不匹配")
        return eda_runner.execute_prepared(block, FRAMEWORK, state, task, name, pair)
    raise a.NeedsHuman("EDA 作业不在已批准的执行矩阵中")


def dispatch(kind, request):
    block = Path(os.environ["HARNESS_BASE_BLOCK"]).resolve()
    state = a.read_json(a.safe_file(block, "state/state.json"))
    spec = request["spec"]
    key = spec["key"]
    task = state["tasks"][key["task_id"]]
    if (spec["capability"] != kind+".run@1" or spec["profile"] != kind+"@1"
            or key["run_id"] != state["run_id"] or key["epoch"] != state["epoch"]
            or task["id"] != key["task_id"] or task["attempt"] != key["attempt"]
            or task["basis_hash"] != spec["basis_hash"] or task["status"] != "RUNNING"):
        raise a.NeedsHuman("作业与当前派发的任务不匹配")
    if kind == "agent" and task["kind"] in ("agent", "review") and key["slot"] == "agent":
        return _agent(block, Path(os.environ["HARNESS_BASE_OWNER"]).resolve(), state, task, request["payload"], request["bundle"])
    if kind == "eda" and task["kind"] == "agent":
        from capabilities.eda import author_compile
        slot = key["slot"]
        if not author_compile.side_for(state, task) or slot not in author_compile.SLOTS:
            raise a.NeedsHuman("作业类型与授权任务不匹配")
        check_workspace(block, state, task, framework=FRAMEWORK)
        root = eda_runner.workspace(block, state, task) / slot
        files = _input(block, root/"job/job.json", request["payload"])
        bundle.verify(block, {"job": root/"job", "source": root/"source"}, request["bundle"])
        return author_compile.execute_prepared(block, state, task, slot, files)
    if kind == "eda" and task["kind"] == "eda" and task["id"] in ("3.3", "3.4", "3.mutation"):
        return _eda(block, state, task, key["slot"], request["payload"], request["bundle"])
    raise a.NeedsHuman("作业类型与授权任务不匹配")


if __name__ == "__main__":
    try:
        receipt = dispatch(sys.argv[1], json.load(sys.stdin))
    except a.HarnessError as exc:
        receipt = {"worker_error": str(exc)}
    except Exception as exc:
        # 不能在 RPC 回显原始报文、认证数据、环境变量或子进程参数。
        receipt = {"worker_error": "执行插件异常 " + type(exc).__name__}
    print(json.dumps(receipt, ensure_ascii=True))
