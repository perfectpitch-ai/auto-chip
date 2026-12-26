"""Agent session isolation and the two independent review seats."""
from capabilities.review import plan_history


PAIRED_SEATS = {f"3.{phase}.{family}": family
                for phase in ("plan", "exit") for family in ("gpt", "gemini")}


def independent(task):
    """双作者诊断复用验证作者的会话，其他独立角色每次派发使用新会话。"""
    return (task.get("kind") == "review" and task["id"] != "3.5.check"
            or task["id"] in PAIRED_SEATS
            or task["id"] in ("3.5.audit", "2.split", "2.criteria", "3.mutants")
            or task["id"] in plan_history.INDEPENDENT)
