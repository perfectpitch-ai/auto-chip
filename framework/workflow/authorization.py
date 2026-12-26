"""角色授权在工作流层重建，未经授权的任务不能增加挂载或复用会话。"""
import re

from core import plan_history
from core.artifacts import NeedsHuman, safe_file, task_workspace


PAIRED_SEATS = {f"3.{phase}.{family}": family
                for phase in ("plan", "exit") for family in ("gpt", "gemini")}


def independent(task):
    """双 Agent 的 3.5.check 复用结果提交格式和锁定机制，由验证作者本人承担。"""
    return (task.get("kind") == "review" and task["id"] != "3.5.check"
            or task["id"] in PAIRED_SEATS or task["id"] in ("3.5.audit", "2.split", "2.criteria", "3.mutants") or task["id"] in plan_history.INDEPENDENT)


def check_workspace(block, state, task):
    """角色身份来自阶段定义。不得将其他角色或旧尝试的路径替换为本次挂载。"""
    from .engine import Workflow
    sequence = state['baseline']['configs'].get('workflow', {}).get('sequence')
    program = Workflow(state.get("flow", "classic"), sequence,
                       paired_reviews="3.plan.gpt" in state["tasks"])
    original = program.tasks.get(task["id"])
    if not original or any(original.get(k) != task.get(k) for k in ("role_type", "role_base", "kind", "review_group")):
        raise NeedsHuman("任务与授权角色不一致")
    if (task["id"] in PAIRED_SEATS or task["id"] in ("2.criteria", "3.mutants")) and task.get("outputs") != original["outputs"]:
        raise NeedsHuman("独立席位只能交付自身的报告")
    expected = original["role_base"] + "-e" + str(state["epoch"])
    if independent(task):
        expected += "-a" + str(task["attempt"])
    if task["role"] != expected:
        raise NeedsHuman("任务角色、基线或评审尝试不一致")
    sources = set(task["sources"])
    allowed = set(original["sources"])
    if not allowed.issubset(sources):
        raise NeedsHuman("缺少角色定义要求的材料范围")
    feedback_kind = None
    if task.get("mode") == "repair":
        side = {"3.1": "design", "3.2": "verification"}.get(task["id"])
        if not side:
            raise NeedsHuman("非实现角色不得访问修复现场")
        allowed.update({"engineering/" + side + ":*",
                        "?docs/设计修复记录.md" if side == "design" else "?docs/验证修复记录.md"})
        feedback_kind = "repair"
    elif task["id"] in ("2.1", "2.2", "2.3.request"):
        feedback_kind = "revision"
    extra = sources - allowed
    if extra and (not feedback_kind or len(extra) != 1 or not re.fullmatch(
            r"feedback/" + re.escape(task["id"]) + r"-a[1-9][0-9]*-" + feedback_kind + r"\.json", next(iter(extra)))):
        raise NeedsHuman("任务输入超出本侧授权")
    base = task_workspace(block, task)
    safe_file(block, base.relative_to(block), must_exist=False)
    for name in ("input", "work", "outbox"):
        if (base / name).is_symlink():
            raise NeedsHuman("角色目录不能为软链接")
