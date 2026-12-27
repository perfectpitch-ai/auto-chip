"""Scripted agent and tool fixtures. No credentials, subprocess model or EDA calls."""
import json

from capabilities import artifacts as a
from capabilities.eda.eda_runner import job_manifest
from engine.authorization import check_workspace
from engine.infinity import ROUTES
from test_harness import SyntheticBackend


def configure(controller, *, calls=80):
    controller.initialize('demo', flow='infinity')
    block = controller.block
    (block/'inputs/BlockSPEC.md').write_text('SPEC-001 输入 a 应原样输出到 y，须验证两种输入。\n')
    fixture_tools(block, calls)


def fixture_tools(block, calls=80):
    """Supply a local budget and tool contracts to an already initialized test block."""
    for name in ('project', 'tools'):
        path = block/'config'/(name + '.yaml')
        cfg = a.read_config(path)
        if name == 'project':
            cfg.update(max_agent_calls=calls, max_storage_bytes=500_000_000)
        else:
            for key, slot in cfg['tools'].items():
                if slot['enabled'] or key == 'check_lint':
                    slot.update(enabled=True, command=['fixture-' + key], timeout_seconds=10)
        a.write_config(path, cfg)


def proposal(action, experts=(), **fields):
    plan = dict(title=ROUTES.get(action, ('分析风险',))[0], reason='根据当前工程状态选择', goal='取得可复验的证据',
                action=action, experts=[dict(role=role, title=role + str(i), objective='核对输入极值')
                                        for i, role in enumerate(experts)], outlook=['完成后复核实际结果'])
    return dict(plan, **fields)


class Backend(SyntheticBackend):
    def __init__(self, plans=(), coverage=(100,), **kwargs):
        super().__init__(**kwargs)
        self.plans = list(plans)
        self.functional = coverage
        self.requests = []
        self.inputs = {}

    def plan(self, request):
        self.requests.append(request)
        if self.plans:
            return self.plans.pop(0)
        return proposal(next(key for key in ('criteria', 'coauthor', 'rtl', 'verification', 'submit', 'plan_review',
                                              'verify', 'regression', 'challenge', 'mutation', 'diagnose',
                                              'audit', 'resolve', 'release') if key in request['actions']))

    def expert(self, task, inputs):
        return dict(summary='分别核对两种输入', risk='medium',
                    findings=[dict(source='sources/BlockSPEC.md', observation='有两个输入值', recommendation='补零值用例')])

    def agent(self, block, framework, state, task):
        check_workspace(block, state, task, framework=framework)
        key = task['id']
        self.inputs[a.task_key(task)] = a.allowed_sources(state, task)
        if key.startswith('2.inf.'):
            self.agent_calls.append(key)
            base, out = a.prepare(block, framework, state, task)
            name, = task['outputs']
            request = a.read_json((base/'input'/name).parent/'request.json')
            proposal = self.plan(request) if task['role_type'] == 'infinity_planner' else self.expert(task, base/'input')
            a.write_json(out/name, proposal)
            return dict(task_id=key, role_id=task['role'], attempt=task['attempt'], basis_hash=task['basis_hash'],
                        artifacts=[dict(name=name, path=name, kind='contract')], status='COMPLETE',
                        notes='Synthetic planning fixture only', review=None), out
        packet, out = super().agent(block, framework, state, task)
        if key == '3.2':
            path = out/'contracts/acceptance.json'
            matrix = a.read_json(path)
            matrix['required_tools'].append('check_lint')
            a.write_json(path, matrix)
        if key == '3.5.debug':
            path = out/'contracts/debug-batch.json'
            batch = a.read_json(path)
            batch['issues'][0].update(check_ids=['COV-FUNC'], root_cause='缺少零值激励', suggested_side='verification')
            a.write_json(path, batch)
        return packet, out

    def eda(self, block, framework, state, task):
        result, entries = super().eda(block, framework, state, task)
        if task['id'] == '3.mutation':
            return result, entries
        store = a.Store(block)
        matrix = json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256']))

        def put(path, data):
            entries[path] = dict(name=path, sha256=store.put(data), task_id=task['id'], attempt=task['attempt'])
        if task['id'] == '3.4':
            result['reports'][1]['result']['coverage'][1]['value'] = self.functional[min(self.regressions - 1,
                                                                                       len(self.functional) - 1)]
            lint = dict(status='PASS', reason='fixture', checks=[dict(id='RTL-LINT', status='PASS', evidence=['lint.log'])],
                        coverage=[], selftests=[])
            result['reports'].append(dict(tool='check_lint', result=lint))
        for row in result['reports']:
            prefix = 'evidence/raw/' + a.task_key(task) + '/' + row['tool'] + '/'
            row['evidence_prefix'] = prefix
            put(prefix + 'job.json', a.canonical(job_manifest(state, matrix, row['tool'], None)))
            put(prefix + 'result.json', a.canonical(row['result']))
            for field in ('checks', 'coverage', 'selftests'):
                for record in row['result'][field]:
                    for name in record['evidence']:
                        if prefix + name not in entries:
                            put(prefix + name, 'Synthetic evidence only')
        put('evidence/' + ('integration' if task['id'] == '3.3' else 'regression') + '.json', a.canonical(result))
        return result, entries
