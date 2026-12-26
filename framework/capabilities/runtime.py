"""Scoped access to the SDK session already bound to a Block and epoch."""
from contextlib import contextmanager
from pathlib import Path
import threading

from capabilities import artifacts as a


class Interrupted(RuntimeError):
    """Stop this dispatch without translating an uncertain job into a business outcome."""


# A scoped registry also reaches the original parallel reviewer and unit pools.
# CLI always opens a scope for mutating workflows. Legacy injected test backends
# and read-only commands do not need a server.
_scopes = {}
_guard = threading.RLock()


@contextmanager
def scope(block):
    root = Path(block).resolve()
    with _guard:
        if root in _scopes:
            raise a.HarnessError('Block 已绑定调度器')
        _scopes[root] = {}
    try:
        yield
    finally:
        with _guard:
            sessions = _scopes.pop(root)
        for runtime in sessions.values():
            runtime.client.close()


def current(block, state):
    block = Path(block).resolve()
    with _guard:
        for root, sessions in _scopes.items():
            if root == block or root in block.parents:
                key = (block, state['run_id'], state['epoch'])
                if key not in sessions:
                    raise a.HarnessError('未提交检查点，不能派发外部作业')
                return sessions[key]
    return None
