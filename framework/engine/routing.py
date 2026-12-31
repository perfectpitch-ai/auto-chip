"""A failed gate can only stop or reopen its safe repair scope."""
from .recipes import require

# Failure events are emitted by the trusted checks. The recipe selects
# whether to pause or use its validated repair boundary.
EVENTS = {'plan_pair', 'exit_pair', 'scenarios', 'mutation', 'invalid_mutant'}


class Routes:
    def __init__(self, config, *, paired, repair_from, direct=False):
        self.rules = {}
        for event, rule in config.items():
            require(event in EVENTS and isinstance(rule, dict) and set(rule) <= {'return_to', 'max_repairs'},
                    '非法的失败策略 ' + event)
            target = rule.get('return_to')
            scope = 'mutants' if event == 'invalid_mutant' else repair_from
            require(target in (scope, 'pause'), '不能跳过失败的验收节点 ' + event)
            limit = rule.get('max_repairs')
            require('max_repairs' not in rule or (type(limit) is int and limit >= 0), '返修次数须为非负整数')
            self.rules[event] = target, limit
        if paired:
            require(self.rules.keys() == (EVENTS - {'plan_pair'} if direct else EVENTS), '缺少验收失败处理规则')

    def target(self, event, failures, ceiling):
        target, limit = self.rules[event]
        if limit is not None:
            ceiling = min(limit, ceiling)
        return target if failures <= ceiling else 'pause'
