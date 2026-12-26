"""Compile validated YAML into an isolated task graph, then schedule ready work."""
from collections import Counter
from pathlib import Path

from .handoffs import Handoffs
from .recipes import (ROOT, RECIPES, FLOWS, DEFAULT_FLOW, component, contracts, layout,
                      legacy_sequence, recipe, require, select_flow)
from .registry import (ASSURED, BRANCHES, COMPONENTS, GROUPS, PAIRS, REQUIRED, build,
                       enabled, required)
from .routing import Routes


class Workflow:
    def __init__(self, flow, sequence=None, *, framework=ROOT, handoffs=None, paired_reviews=True):
        self.framework = Path(framework)
        self.workflow_id = flow
        doc = recipe(flow, self.framework)
        self.profile = kind = doc['profile']
        self.paired_reviews = kind == 'collab' and paired_reviews
        self.collaborative = 'authors' in REQUIRED[kind]
        self.allow_units = 'modules' in REQUIRED[kind]
        self.on_failure = doc.get('on_failure', {})
        require(not self.on_failure or kind == 'collab', '该流程不支持双审失败策略')
        self.routes = Routes(self.on_failure, paired=self.paired_reviews)
        self.branches, self.subflow, self.child_sequence = {}, None, None
        self.child_handoffs = None
        self.tasks, self.handlers, self.groups, self.limits, self.nodes = {}, {}, {}, {}, {}
        self._outputs = []
        self.sequence = doc.get('sequence') if sequence is None else sequence
        if kind == 'collab':
            if flow != kind:
                require(self.paired_reviews, '派生协作流程必须保留双审')
            if sequence is not None or not self.paired_reviews:
                self.sequence = legacy_sequence(self.sequence, doc['sequence'], self.paired_reviews, ASSURED)
        prefix, body = layout(self.sequence)
        expected = required(kind, self.paired_reviews)
        ordered = list(map(component, [*prefix, *body, 'delivery']))
        require(len(set(ordered)) == len(ordered) and set(ordered) == expected,
                '流程缺少必要节点、节点重复或越过授权范围')
        require(component(body[0]) in {'authors', 'implement', 'finalize'}, 'loop 必须从两侧实现开始')
        for step in prefix:
            self._add(step)
        require(bool(self.subflow) == self.allow_units, '子模块必须在顶层实现前全部汇合')
        for step in body:
            self._add(step)
        self._add('delivery')
        self.loop_heads = self.nodes[component(body[0])]
        if self.paired_reviews:
            # Fail before dispatch if any required verdict would become a sibling
            # rather than an ancestor of the operation it authorizes.
            for gate, consumer in (('criteria', 'authors'), ('plan_pair', 'eda'),
                                   ('mutation', 'gate'), ('exit_pair', 'delivery')):
                guard = self.nodes[gate][-1]
                require(any(guard in self.tasks[key]['deps'] for key in self.nodes[consumer]),
                        gate + ' 未绑定 ' + consumer)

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
        require(handoffs is None or isinstance(handoffs, list), 'handoffs 需要数组')
        self.handoffs = Handoffs(self.framework, self.tasks, rules + doc.get('handoffs', []) + (handoffs or []))

    def stop_at(self, name):
        require(name in self.checkpoints, '未知检查点')
        return self.nodes[self.checkpoints[name]][-1]

    def batch_budget(self, ready, remaining, limit):
        if ready and self.groups[ready[0]['id']] in PAIRS:
            return 2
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
            require(step['foreach'] == 'collab' and set(step) <= {'foreach', 'sequence', 'handoffs'}
                    and self.allow_units, '仅分层流程可为子模块指定 collab 子流程')
            self.subflow = step['foreach']
            for field in ('sequence', 'handoffs'):
                require(field not in step or isinstance(step[field], list), '子流程 ' + field + ' 必须是数组')
            self.child_sequence, self.child_handoffs = step.get('sequence'), step.get('handoffs')
            Workflow(self.subflow, self.child_sequence, framework=self.framework, handoffs=self.child_handoffs,
                     paired_reviews=False)
        else:
            require(step == {'switch': {'FAIL': 'debug', 'PASS': 'audit'}}, '未知控制流或不安全的分支')
            self.branches = {status: BRANCHES[target] for status, target in step['switch'].items()}
        if name in PAIRS:
            require(step == {'parallel': name}, '双席必须并行评审')
            self.limits[name] = 2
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
