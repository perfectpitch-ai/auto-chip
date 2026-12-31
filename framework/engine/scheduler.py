"""Compile validated YAML into an isolated task graph, then schedule ready work."""
from collections import Counter
from pathlib import Path

from capabilities import direct
from capabilities.workflow_config import UNIT_FLOWS
from .handoffs import Handoffs
from .recipes import (ROOT, RECIPES, FLOWS, DEFAULT_FLOW, component, contracts, operations,
                      project, recipe, require, select_flow)
from .registry import (ASSURED, BRANCHES, COMPONENTS, GROUPS, build,
                       enabled, validate_contracts)
from .routing import Routes


class Workflow:
    def __init__(self, flow, sequence=None, *, framework=ROOT, handoffs=None, paired_reviews=True):
        self.framework = Path(framework)
        self.workflow_id = flow
        doc = recipe(flow, self.framework)
        self.profile = kind = doc['profile']
        self.paired_reviews = kind == 'collab' and paired_reviews
        self.direct = flow == direct.FLOW
        self.adaptive = doc.get('planner') == 'infinity'
        self.allow_units = kind == 'hierarchical'
        self.collaborative = kind == 'collab' or self.allow_units
        if kind == 'collab' and flow != kind:
            require(self.paired_reviews, '派生协作流程必须保留 GPT 评审')
        self.on_failure = doc.get('on_failure', {})
        if self.direct:
            self.on_failure.pop('plan_pair', None)
        require(not self.on_failure or kind == 'collab', '该流程不支持评审失败策略')
        self.branches, self.subflow, self.child_sequence = {}, None, None
        self.child_handoffs = None
        self.tasks, self.handlers, self.groups, self.limits, self.nodes = {}, {}, {}, {}, {}
        self._outputs = []
        self.phases, self.phase_of = {}, {}
        self.repair_from = doc['repair_from']
        steps = []
        for title, step in operations(doc, sequence, ASSURED, self.paired_reviews):
            steps.append(step)
            keys = self._add(step)
            self.phases.setdefault(title, []).extend(keys)
            self.phase_of.update(dict.fromkeys(keys, title))
        validate_contracts(self)
        self.sequence = project(steps, self.repair_from)
        self.loop_heads = self.nodes[self.repair_from]
        self.routes = Routes(self.on_failure, direct=self.direct, paired=self.paired_reviews, repair_from=self.repair_from)

        # Every task must be an ancestor of delivery. This catches reordered
        # declarations that would leave a required review outside the chain.
        needed = set(self.nodes['delivery'])
        for key, task in reversed(self.tasks.items()):
            require(key in needed, '任务没有接入交付链 ' + key)
            needed.update(task['deps'])
        self.checkpoints = doc.get('checkpoints', {})
        require(set(self.checkpoints) == {'1', '2'} and all(
                isinstance(name, str) and name in self.nodes for name in self.checkpoints.values()),
                '检查点必须对应已注册节点')
        self.checkpoint = self.stop_at('2')
        rules = [r for r in contracts(self.framework, kind) if enabled(r, self.paired_reviews)]
        if self.direct:
            removed = {'3.plan', '3.plan.gpt'}
            rules = [r for r in rules if r['from'] not in removed and r['to'] not in removed]
            for rule in rules:
                if rule['to'] == '3.3' and rule['from'] == '3.2':
                    rule['files'].pop('docs/验证方案.md', None)
            rules.extend({'from': key, 'to': BRANCHES['audit'], 'files': {path: {'format': 'markdown'}}}
                         for key, path in direct.REPORTS.items())
        require(handoffs is None or isinstance(handoffs, list), 'handoffs 需要数组')
        self.handoffs = Handoffs(self.framework, self.tasks, rules + doc.get('handoffs', []) + (handoffs or []))

    def stop_at(self, name):
        require(name in self.checkpoints, '未知检查点')
        return self.nodes[self.checkpoints[name]][-1]

    def batch_budget(self, ready, remaining, limit):
        return min(remaining, limit)

    def _add(self, step):
        name = component(step)
        if isinstance(step, str):
            require(name not in ('gate', 'modules'), name + ' 缺少控制方式')
            if name in GROUPS:
                self.limits[name] = 1
        elif 'parallel' in step:
            limit = step.get('limit', 6)
            require(name in GROUPS and set(step) <= {'parallel', 'limit'} and type(limit) is int
                    and 1 <= limit <= 6, 'parallel 需要合法的组件和并发上限 1 到 6')
            self.limits[name] = limit
        elif 'foreach' in step:
            require(self.allow_units and step['foreach'] in UNIT_FLOWS
                    and set(step) <= {'foreach', 'sequence', 'handoffs'},
                    '仅分层流程可为子模块指定 classic、collab 或 infinity')
            self.subflow = step['foreach']
            for field in ('sequence', 'handoffs'):
                require(field not in step or isinstance(step[field], list), '子流程 ' + field + ' 必须是数组')
            self.child_sequence, self.child_handoffs = step.get('sequence'), step.get('handoffs')
            Workflow(self.subflow, self.child_sequence, framework=self.framework, handoffs=self.child_handoffs,
                     paired_reviews=self.subflow == 'infinity')
        else:
            require(step == {'switch': {'FAIL': 'debug', 'PASS': 'audit'}}, '未知控制流或不安全的分支')
            self.branches = {status: BRANCHES[target] for status, target in step['switch'].items()}
        handler, items = build(name, self, self._outputs)
        ids = [t['id'] for t in items]
        for task in items:
            key = task['id']
            require(key not in self.tasks, '重复任务 ' + key)
            require(all(dep in self.tasks for dep in task['deps']), name + ' 缺少前置任务或顺序错误')
            self.tasks[key], self.handlers[key], self.groups[key] = task, handler, name
        self.nodes[name] = ids
        internal = {dep for t in items for dep in t['deps']}
        self._outputs = [key for key in ids if key not in internal]
        return ids

    def batch(self, ready, budget, active=()):
        """只将同组获准的并发任务一起派发。严格方案复审可在另一侧返工时继续。"""
        if not ready or budget <= 0:
            return []
        group = self.groups[ready[0]['id']]
        if group in ('plans', 'plan_review'):
            decisions = [t for t in ready if t['kind'] == 'decision']
            if decisions:
                return decisions[:1]
            votes = [t for t in ready if t['kind'] == 'review']
            if votes:
                authors = [t for t in ready if t['kind'] == 'agent']
                ready = authors + sorted(votes, key=lambda t: t['id'][-1])
        else:
            ready = [t for t in ready if self.groups[t['id']] == group]
        # 滚动补位时，正在执行的作者与评审仍占用各自的并发额度。
        used = Counter(self.groups[key] for key in active)
        batch = []
        for task in ready:
            group = self.groups[task['id']]
            if used[group] < self.limits.get(group, 1):
                batch.append(task)
                used[group] += 1
                if len(batch) == budget:
                    break
        return batch


def definitions(flow=DEFAULT_FLOW):
    return Workflow(flow).tasks
