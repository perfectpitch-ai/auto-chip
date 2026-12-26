"""Compatibility exports for pre-split Block scripts. New callers use capabilities or engine."""
from importlib import import_module
from capabilities import VERSION


def __getattr__(name):
    if name in ['agent_auth', 'agent_probe', 'agent_runner', 'artifacts', 'collab_audit', 'collab_channel', 'collab_criteria', 'collab_debug', 'collab_review', 'config_yaml', 'eda_runner', 'fastone', 'fastone_bridge', 'hierarchy_integration', 'hierarchy_plan', 'issue_ballot', 'model_proxy', 'mutant_plan', 'mutation_runner', 'plan_history', 'quality', 'review', 'review_delta', 'reviewer_chat', 'scope', 'seed_extension']:
        return import_module('capabilities.' + name)
    raise AttributeError(name)
