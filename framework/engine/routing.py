"""A failed gate can only stop or reopen its safe repair scope."""
from .recipes import require

# Keeping this allowlist outside the workflow prevents a failed gate from
# jumping directly to EDA or delivery. The YAML selects the policy and budget.
TARGETS = {'plan_pair': 'authors', 'exit_pair': 'authors', 'scenarios': 'authors',
           'mutation': 'authors', 'invalid_mutant': 'mutants'}


class Routes:
    def __init__(self, config, *, paired):
        self.rules = {}
        for event, rule in config.items():
            require(event in TARGETS and isinstance(rule, dict) and set(rule) <= {'return_to', 'max_repairs'},
                    '非法的失败策略 ' + event)
            target = rule.get('return_to')
            require(target in (TARGETS[event], 'pause'), '不能跳过失败的验收节点 ' + event)
            limit = rule.get('max_repairs')
            require('max_repairs' not in rule or (type(limit) is int and limit >= 0), '返修次数须为非负整数')
            self.rules[event] = target, limit
        if paired:
            require(self.rules.keys() == TARGETS.keys(), '缺少验收失败处理规则')

    def target(self, event, failures, ceiling):
        target, limit = self.rules[event]
        if limit is not None:
            ceiling = min(limit, ceiling)
        return target if failures <= ceiling else 'pause'
