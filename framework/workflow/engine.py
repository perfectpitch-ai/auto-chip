"""把声明式的流程展开为任务、调度组和处理器。组件独占角色授权与验收规则。"""
from collections import Counter
from pathlib import Path

from core import artifacts as a
from .handoffs import Handoffs
from stages import (assurance, paired, hierarchical, stage1_input as inputs, stage2_plan as plan,
                    stage23_collab as collab, stage23_dual as dual,
                    stage3_verify as verify, stage4_delivery as delivery)

RECIPES = Path(__file__).resolve().parents[1] / 'flows.yaml'
DEFAULT_FLOW = 'collab'
# 流程名同时是既有检查点和监控的协议。独立约束不可由项目配置降级。
REQUIRED = {
    'classic': {'plans', 'implement', 'plan_review', 'result_review'},
    'dual': {'drafts', 'finalize', 'diagnosis'},
    'collab': {'authors', 'resolve'},
    'hierarchical': {'modules', 'authors', 'resolve'},
}
FLOWS = tuple(REQUIRED)


def select_flow(requested=None, *, assured=False):
    flow = requested if requested is not None else ('classic' if assured else DEFAULT_FLOW)
    if flow not in FLOWS:
        raise a.HarnessError('未知流程，请选择 ' + '、'.join(FLOWS))
    if assured and flow != 'classic':
        raise a.HarnessError('三模型独立评审要求 classic 流程，请使用 --flow classic')
    return flow


# 只能引用已注册的组件。项目文件不能指定可执行代码、任务 ID、输入路径或角色权限。
COMPONENTS = {
    'input': (inputs, inputs.definitions),
    'plans': (plan, plan.author_tasks),
    'drafts': (plan, lambda: dual.paired(plan.author_tasks())),
    'align': (plan, plan.alignment_tasks),
    'plan_review': (plan, plan.plan_reviews),
    'implement': (verify, verify.implementation_tasks),
    'finalize': (verify, lambda: dual.paired(verify.implementation_tasks())),
    'result_review': (verify, verify.result_reviews),
    'diagnosis': (verify, dual.diagnosis),
    'modules': (hierarchical, hierarchical.module_tasks),
    'criteria': (collab, assurance.criteria_tasks),
    'mutants': (collab, assurance.plan_tasks),
    'mutation': (collab, assurance.run_tasks),
    'authors': (collab, collab.author_tasks),
    'plan_pair': (collab, lambda: paired.tasks('plan')),
    'exit_pair': (collab, lambda: paired.tasks('exit')),
    'sync': (collab, collab.sync_tasks),
    'gate': (collab, collab.gate_tasks),
    'resolve': (collab, collab.decision_tasks),
    'delivery': (delivery, delivery.definitions),
}
GROUPS = {'plans', 'drafts', 'plan_review', 'implement', 'finalize', 'authors', 'result_review', 'plan_pair', 'exit_pair'}
BRANCHES = {'debug': collab.DEBUG, 'audit': collab.AUDIT}


def require(condition, message):
    if not condition:
        raise a.HarnessError('工作流配置错误，' + message)


class Workflow:
    """一次展开产生独立可变任务。顺序为拓扑顺序，返修仅重开任务，不制造依赖环。"""

    def __init__(self, flow, sequence=None, *, framework=RECIPES.parent, handoffs=None, paired_reviews=True):
        flow = select_flow(flow)
        self.framework = framework
        recipes = a.read_config(framework / RECIPES.name)
        require(isinstance(recipes, dict), 'flows.yaml 需要按流程名定义的对象')
        if sequence is None:
            sequence = recipes.get(flow)
        require(isinstance(sequence, list) and len(sequence) >= 3 and
                sequence[0] == 'input' and sequence[-1] == 'delivery', '必须从 input 开始并由 delivery 结束')
        loop = sequence[-2]
        require(isinstance(loop, dict) and list(loop) == ['loop'] and
                isinstance(loop['loop'], list) and loop['loop'], '交付前需要一个非空的 loop')
        self.paired_reviews = flow == 'collab' and paired_reviews
        if flow == 'collab':
            # Old custom sequences have neither pair. Insert both at fixed boundaries.
            body = list(loop['loop'])
            for anchor, group in (('sync', 'plan_pair'), ('resolve', 'exit_pair')):
                step = {'parallel': group}
                if self.paired_reviews:
                    require(anchor in body, '双审缺少前置步骤 ' + anchor)
                    if step not in body:
                        body.insert(body.index(anchor) + 1, step)
                    require(body[body.index(anchor)+1:body.index(anchor)+2] == [step],
                            group + ' 必须紧随 ' + anchor)
                elif step in body:
                    body.remove(step)
            prefix = list(sequence[:-2])
            for steps, anchor, step in ((prefix, 'input', 'criteria'), (body, 'eda', 'mutants'),
                                        (body, 'mutants', 'mutation')):
                if self.paired_reviews:
                    require(anchor in steps, '缺少前置步骤 ' + anchor)
                    index = steps.index(anchor) + 1
                    if step not in steps:
                        steps.insert(index, step)
                    require(steps[index] == step, step + ' 必须紧随 ' + anchor)
                elif step in steps:
                    steps.remove(step)
            loop = {'loop': body}
            sequence = [*prefix, loop, 'delivery']
        self.sequence = sequence
        self.tasks, self.handlers, self.groups, self.limits = {}, {}, {}, {}
        self.branches, self.subflow, self.child_sequence = {}, None, None
        self.child_handoffs = None
        self.allow_units = flow == 'hierarchical'
        for step in sequence[:-2]:
            self._add(step)
        require(bool(self.subflow) == self.allow_units, '子模块必须在顶层实现前全部汇合')
        checkpoint = next(reversed(self.tasks))
        self.loop_heads = self._add(loop['loop'][0])
        require(set(self.loop_heads) == {'3.1', '3.2'}, 'loop 必须从两侧实现开始')
        for step in loop['loop'][1:]:
            self._add(step)
        self._add('delivery')
        names = set(self.groups.values())
        require(REQUIRED[flow] <= names, flow + ' 缺少必要组件')
        # _add 已验证依赖按拓扑序出现。反向检查阻止旁路、孤立任务和未汇合的子线。
        needed = {'4'}
        for key, task in reversed(self.tasks.items()):
            require(key in needed, '任务没有接入交付链 ' + key)
            needed.update(task['deps'])
        self.collaborative = 'authors' in names
        self.checkpoint = collab.SYNC if checkpoint in ('1', '2.criteria') else checkpoint

        # The Block can add requirements but never remove framework checks.
        required = []
        require(isinstance(recipes.get('handoffs', []), list), 'handoffs 需要数组')
        for rule in recipes.get('handoffs', []):
            require(isinstance(rule, dict) and isinstance(rule.get('flows'), list) and rule['flows']
                    and all(name in FLOWS for name in rule['flows']), '交接规则需要指定适用的 flows')
            if not self.paired_reviews and (rule.get('to') in paired.DECISIONS | set(paired.PAIRED_SEATS)
                                            or rule.get('from') in assurance.TASKS or rule.get('to') in assurance.TASKS):
                continue
            if flow in rule['flows']:
                required.append({k:v for k,v in rule.items() if k != 'flows'})
        require(handoffs is None or isinstance(handoffs, list), 'handoffs 需要数组')
        self.handoffs = Handoffs(framework, self.tasks, required + (handoffs or []))

    def _add(self, step):
        limit = None
        if isinstance(step, str):
            name = step
            require(name not in ('gate', 'modules'), name + ' 缺少控制方式')
            # 直接列出组件时串行执行。并发必须通过 parallel 显式开启。
            if name in GROUPS:
                limit = 1
        elif isinstance(step, dict) and 'parallel' in step:
            name, limit = step['parallel'], step.get('limit', 6)
            require(isinstance(name, str) and name in GROUPS and set(step) <= {'parallel', 'limit'}
                    and type(limit) is int and 1 <= limit <= 6, 'parallel 需要合法的组件和并发上限 1 到 6')
        elif isinstance(step, dict) and 'foreach' in step:
            require(step['foreach'] == 'collab' and set(step) <= {'foreach', 'sequence', 'handoffs'}
                    and self.allow_units, '仅分层流程可为子模块指定 collab 子流程')
            name, self.subflow = 'modules', step['foreach']
            if 'sequence' in step:
                require(isinstance(step['sequence'], list), '子流程 sequence 必须是数组')
            if 'handoffs' in step:
                require(isinstance(step['handoffs'], list), '子流程 handoffs 必须是数组')
            self.child_sequence, self.child_handoffs = step.get('sequence'), step.get('handoffs')
            Workflow(self.subflow, self.child_sequence, framework=self.framework, handoffs=self.child_handoffs, paired_reviews=False)
        elif step == {'switch': {'FAIL': 'debug', 'PASS': 'audit'}}:
            name = 'gate'
            self.branches = {status: BRANCHES[target] for status, target in step['switch'].items()}
        else:
            raise a.HarnessError('工作流配置错误，未知控制流或不安全的分支 ' + str(step))

        if name in ('criteria', 'mutants', 'mutation'):
            require(self.paired_reviews, '仅独立 collab 支持场景与变异验收')
        if name in ('plan_pair', 'exit_pair'):
            require(self.paired_reviews and step == {'parallel': name}, '仅独立 collab 支持双席并行评审')
            limit = 2
        if name == 'eda':
            # 严格/双作者从两份实现汇合，协作流程必须先完成同轮同步。
            deps = [collab.SYNC] if 'authors' in self.groups.values() else ['3.1', '3.2']
            handler = collab if collab.SYNC in deps else verify
            items = verify.eda_tasks(['3.plan'] if self.paired_reviews else deps)
        else:
            require(name in COMPONENTS, '未知组件 ' + name)
            handler, build = COMPONENTS[name]
            items = build()
            if self.paired_reviews and name == 'delivery':
                items[0]['deps'] = ['3.exit']
            if self.paired_reviews and name == 'authors':
                for author in items:
                    author['deps'] = ['2.criteria']
                    author['sources'].append('?' + paired.FEEDBACK)
                    if author['id'] == '3.2':
                        author['sources'] += [assurance.CRITERIA, '?' + assurance.MAPPING, '?' + assurance.REPAIR]
                        author['outputs'].append(assurance.MAPPING)
            if self.paired_reviews and name == 'gate':
                audit = next(t for t in items if t['id'] == collab.AUDIT)
                audit['deps'].append('3.mutation')
                audit['sources'] += assurance.PROOFS + [assurance.RAW]
            if name == 'align' and 'drafts' in self.groups.values():
                dual.paired(items)
            if self.subflow and handler is collab:
                hierarchical.integrate(items)
        for task in items:
            key = task['id']
            require(key not in self.tasks, '重复任务 ' + key)
            require(all(dep in self.tasks for dep in task['deps']), name + ' 缺少前置任务或顺序错误')
            self.tasks[key] = task
            self.handlers[key] = handler
            self.groups[key] = name
        if limit is not None:
            self.limits[name] = limit
        return [task['id'] for task in items]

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
