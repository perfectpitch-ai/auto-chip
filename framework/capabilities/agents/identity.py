"""Agent session isolation and independent GPT review tasks."""
from capabilities import direct
from capabilities.review import plan_history


PAIRED_SEATS = frozenset(("3.plan.gpt", "3.exit.gpt"))


def independent(task):
    """独立角色每次派发使用新会话。"""
    return (task.get("kind") == "review"
            or task['id'].startswith('2.inf.')
            or task["id"] in direct.REPORTS
            or task["id"] in PAIRED_SEATS
            or task["id"] in ("3.5.audit", "2.split", "2.criteria", "3.mutants")
            or task["id"] in plan_history.INDEPENDENT)
