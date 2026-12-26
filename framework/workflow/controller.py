"""全局控制器：阶段选择、唯一状态写入者、检查点与人工恢复。

独立角色可并行调用后端，阶段脚本统一处理收件与裁决。只有主调度线程
更新全局状态，并在任务边界调用 save 持久化检查点。
旧 0.1 状态不猜测转换，避免把旧的通过结论误用在新流程。
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import uuid

from . import driver
from .handoffs import HandoffError
from core import VERSION, agent_runner, artifacts as a, collab_channel, plan_history, plan_recovery
from .engine import Workflow, select_flow
from .engine import FLOWS, DEFAULT_FLOW, definitions  # 保留原有 Python 调用入口
from stages import stage2_plan, stage3_verify, stage23_collab, hierarchical, paired

CLI_PROFILES = {'ppaibb-gemini': 'cli.ppaibb-gemini.yaml.example'}


def _initialize_cli(block, framework, profile):
    """只创建新模板。保留预置凭据，显式选择模板时遇到冲突就中止。"""
    if profile is not None and profile not in CLI_PROFILES:
        raise a.HarnessError('未知的 CLI 配置模板')
    template = CLI_PROFILES.get(profile, 'cli.yaml.example')
    from core.config_yaml import config_path, dumps
    data = a.read_config(framework / 'config-templates' / template)
    try:
        path = config_path(block / 'config', 'cli')
    except ValueError as exc:
        raise a.HarnessError(str(exc)) from exc
    if path.suffix == '.json':
        if profile is not None:
            raise a.HarnessError('已有 config/cli.json，无法套用 CLI 配置模板')
        return
    path.parent.mkdir(exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if profile is not None:
            raise a.HarnessError('已有 config/cli.yaml，无法套用 CLI 配置模板') from None
        return
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(dumps(data))


def framework_files(framework):
    root = Path(framework)
    return {str(p.relative_to(root)): a.digest(p.read_bytes())
            for p in sorted(root.rglob('*')) if p.is_file()
            and '__pycache__' not in p.parts and p.name not in ('file-manifest.json', 'base-launch.yaml', 'base-launch.json')
            and p.relative_to(root).parts[0] != 'base'}


def framework_hash(framework):
    """程序、角色、Schema 和模板均参与版本；缓存与产物不参与。"""
    return a.digest(framework_files(framework))


class Controller:
    def __init__(self, block, framework, agent_backend=None, eda_backend=None, *, owner=None):
        self.owner = owner
        self.block = Path(block).resolve()
        self.framework = Path(framework).resolve()
        # 可注入后端仅供内部回归测试；生产 CLI 不提供 mock 开关。
        self.agent_backend = agent_backend
        self.eda_backend = eda_backend
        self.state_path = self.block/'state/state.json'
        if (self.block/'.harness/state.json').exists() and not self.state_path.exists():
            raise a.HarnessError('发现 0.1 运行状态；请保留旧工程，使用新的 Block 运行目录重新评审，不自动继承旧结论')
        self.state = driver.load(self.block, self.framework, self.owner)
        if self.state and self.state.get('version') != VERSION:
            raise a.HarnessError('运行状态版本不匹配；禁止静默迁移已批准证据')
        if self.state and self.flow != self.state['baseline'].get('flow', 'classic'):
            raise a.HarnessError('流程与运行基线不一致')

        self.program = self._compile(self.flow, self.state['baseline']['configs']) if self.state else None
        if self.state and driver.needs_projection(self.block, self.owner, self.state):
            self._publish_checkpoint()
        if self.state and not self.state.get('wait') and self.state['status'] != 'COMPLETE':
            unresolved = driver.unresolved(self.block, self.owner, self.state)
            if unresolved:
                first = self.state['tasks'][next(iter(unresolved))]
                self.wait(first, '、'.join(unresolved.values())+'。核对原作业已结束后用 --retry 和 --resolution 重试',
                          'job_unknown', failures=unresolved)

    def _compile(self, flow, cfg):
        config = cfg['workflow']
        return Workflow(flow, config.get('sequence'), framework=self.framework, handoffs=config.get('handoffs'),
                        paired_reviews=not self.owner and config.get('paired_reviews', True))

    @property
    def flow(self):
        # 引入流程选择前的检查点始终属于原四阶段流程。
        return self.state.get('flow', 'classic')

    @property
    def run_dir(self):
        return self.block/'runs'/self.state['run_id']

    def initialize(self, block_id, assured=False, *, cli_profile=None, flow=None):
        if self.state or (self.block/'config/project.yaml').exists():
            raise a.HarnessError('已有 Block，禁止覆盖初始化')
        a.identifier(block_id)
        flow = select_flow(flow, assured=assured)
        # 先检查模板和 YAML 依赖，避免缺包时留下无法再次初始化的半个 Block。
        templates = {p.name: a.read_config(p) for p in (self.framework/'config-templates').glob('*.yaml')}
        self.block.mkdir(parents=True, exist_ok=True)
        self.block.chmod(0o700)
        _initialize_cli(self.block, self.framework, cli_profile)
        for name, value in templates.items():
            if name == 'workflow.yaml':
                value['flow'] = flow
            if name == 'project.yaml':
                value['block_id'] = block_id
                if assured:
                    value['assurance']=dict(requirements=True,issue_review=True,implementation=True,
                                            multi_model=True,isolation=True,rtl_checks=[])
            a.write_config(self.block/'config'/name, value)
        # 初始只创建必需 SPEC；可选输入由用户提供并显式启用。
        for name in (a.INPUTS['spec'],):
            a.atomic_write(self.block/'inputs'/name, '# '+Path(name).stem+'\n\n待填写：请放入人类确认的原始输入。\n')
        for name in ('workspaces', 'state', 'runs', 'delivery', 'history'):
            (self.block/name).mkdir(exist_ok=True)
        return {'block_id': block_id, 'path': str(self.block), 'flow': flow, 'status': 'INITIALIZED_NOT_READY'}

    def selected_flow(self, flow=None, cfg=None):
        if self.state:
            if flow is not None and flow != self.flow:
                raise a.HarnessError('当前运行已固定为 '+self.flow+'，切换流程请使用新的 Block 目录')
            return self.flow
        cfg = cfg or a.configs(self.block, owner=self.owner)
        return select_flow(flow if flow is not None else cfg['workflow'].get('flow'),
                           assured=cfg['project'].get('assurance', {}).get('multi_model'))

    def start(self, *, flow=None):
        cfg = None if self.state else a.configs(self.block, owner=self.owner)
        flow = self.selected_flow(flow, cfg)
        if self.state:
            return
        agent_runner.check_review_models(cfg, flow)
        self.program = self._compile(flow, cfg)
        if self.program.paired_reviews and cfg['workflow'].get('max_parallel_agents', 1) < 2:
            raise a.HarnessError('双审要求 max_parallel_agents 至少为 2')
        if cfg['project']['framework_version'] != VERSION:
            raise a.HarnessError('Block 固定的框架版本不匹配')
        baseline = a.snapshot(self.block, cfg, flow=flow)
        baseline['framework_hash'] = framework_hash(self.framework)
        self.state = dict(version=VERSION, run_id='run-'+uuid.uuid4().hex[:16],
                          status='READY', epoch=0, baseline=baseline, flow=flow, tasks=deepcopy(self.program.tasks),
                          artifacts={}, issues={}, sessions={}, decisions=[], review_cycles={},
                          review_snapshots={}, events=[], wait=None, approved_snapshot=None,
                          counters={'agent_calls': 0, 'steps': 0, 'sequence': 0})
        if self.program.collaborative:
            self.state['collab'] = stage23_collab.initial()
        if self.program.subflow:
            self.state['hierarchy'] = hierarchical.initial()
        self.save_config()
        self.save('run_started')

    def save_config(self):
        cfg = self.state['baseline']['configs']
        workflow = dict(cfg['workflow'], flow=self.flow, sequence=self.program.sequence,
                        handoffs=self.program.handoffs.rules)
        a.write_json(self.run_dir/'config.snapshot.json', dict(cfg, workflow=workflow))

    def save(self, event):
        """先提交 Base 快照，再发布旧版状态、清单和历史视图。"""
        state = self.state
        state['events'].append({'at': a.now(), 'event': event})
        a.validate(state, a.read_json(self.framework/'schemas/state.schema.json'))
        for issue in state['issues'].values():
            a.validate(issue,a.read_json(self.framework/'schemas/issue.schema.json'))
        driver.save(self.block, self.framework, self.owner, state)
        self._publish_checkpoint()

    def _publish_checkpoint(self):
        state = self.state
        sha = a.Store(self.block).put(a.canonical(state))
        checkpoint = {'at': state['events'][-1]['at'], 'state_hash': sha, 'run_id': state['run_id']}
        a.write_json(self.block/'state/checkpoints'/(str(len(state['events'])).zfill(8)+'.json'), checkpoint)
        a.write_json(self.run_dir/'manifest.json', {'run_id': state['run_id'], 'flow': self.flow,
                     'baseline': state['baseline'], 'artifacts': state['artifacts'], 'checkpoint': sha})
        a.write_json(self.run_dir/'issues/ledger.json', state['issues'])
        history = self.block/'history/index.json'
        entries = a.read_json(history) if history.exists() else {}
        entries[state['run_id']] = {'status': state['status'], 'manifest': str((self.run_dir/'manifest.json').relative_to(self.block)), 'checkpoint': sha}
        a.write_json(history, entries)
        a.write_json(self.state_path, state)

    def artifact(self, name, data, task=None):
        entry = {'name': name, 'sha256': a.Store(self.block).put(data),
                 'task_id': task['id'] if task else 'system', 'attempt': task['attempt'] if task else 0}
        self.state['artifacts'][name] = entry
        if task is not None:
            task.setdefault('output_map', {})[name] = entry
        self.materialize(entry)
        return entry

    def materialize(self, entry):
        a.Store(self.block).materialize(entry['sha256'], a.artifact_path(self.run_dir, entry['name']))

    def publish(self, task, entries):
        """完成的实现提交是本侧完整快照；阻塞的部分提交不替换正式工程。"""
        if task.get('outcome') == 'COMPLETE':
            for pattern in task['outputs']:
                if (pattern.startswith('engineering/') and pattern.endswith('*')
                        and any(n.startswith(pattern[:-1]) for n in entries)):
                    for name in list(self.state['artifacts']):
                        if name.startswith(pattern[:-1]):
                            del self.state['artifacts'][name]
                            path = a.artifact_path(self.run_dir, name)
                            if path.is_file():
                                path.unlink()
        elif self.program.collaborative and task['kind'] == 'agent' and (
                task['id'] in stage23_collab.WAIT_POINTS or task['id'] == hierarchical.SPLIT):
            # 协作中的 BLOCKED 仅报告阻塞，不把不完整草稿写到已有完整快照上。
            entries = {}
        else:
            entries = {k: v for k, v in entries.items() if not k.startswith('engineering/')}
        self.state['artifacts'].update(entries)
        task.setdefault('output_map', {}).update(entries)
        for entry in entries.values():
            self.materialize(entry)

    def decision_record(self, task, decision):
        entry = {'id': 'decision-'+uuid.uuid4().hex[:12], 'at': a.now(), 'stage': task['id'], **decision}
        a.validate(entry, a.read_json(self.framework/'schemas/decision.schema.json'))
        self.state['decisions'].append(entry)
        if task['kind'] == 'decision':
            target = a.review_directory(self.block, self.state, task)/'decision.json'
        else:
            target = a.task_directory(self.block, self.state, task)/'decision.json'
        if target.exists():
            a.write_json(target.parent/(entry['id']+'.json'), entry)
        else:
            a.write_json(target, entry)
        return entry

    def wait(self, task, reason, category='decision', *, failures=None, producer=None):
        """阶段二可以在任一发现 SPEC 争议的任务停下，禁止自动改动输入。"""
        key = task['id']
        if not (category in ('job_unknown', 'handoff') or key.startswith('2.') or key=='1' or task.get('review_group') == '3.5' or key=='3.5'
                or (self.program.collaborative and key in stage23_collab.WAIT_POINTS)):
            raise a.HarnessError('非法人工出口: '+key)
        self.state['status'] = 'NEEDS_HUMAN'
        self.state['wait'] = {'task_id': key, 'reason': reason, 'category': category, 'at': a.now()}
        if category == 'handoff':
            self.state['wait']['producer'] = producer
        if category in ('changed', 'handoff'):
            # 配置误改后恢复原文时无需重新派发已完成的输入检查。
            self.state['wait']['previous_status'] = task['status']
        task['status'] = 'WAITING'
        if failures:
            self.state['wait']['failed_tasks'] = list(failures)
            for seat, message in failures.items():
                self.state['tasks'][seat].update(status='WAITING', error=message)
        self.artifact('docs/人工介入说明.md', a.human_report(self.state, key, reason))
        self.save('human_required')

    def ready(self):
        tasks = self.state['tasks']
        return [t for t in tasks.values() if t['status'] in ('PENDING', 'RUNNING')
                and all(tasks[d]['status'] in ('DONE', 'SKIPPED') for d in t['deps'])]

    def next_batch(self, remaining):
        """两组评审共用并发额度，小额度时轮流派席；本地决定不占模型并发。"""
        limit = self.state['baseline']['configs']['workflow'].get('max_parallel_agents', 1)
        ready = self.ready()
        # A pair starts together even when the CLI advances one scheduling step.
        if ready and self.program.groups[ready[0]['id']] in ('plan_pair', 'exit_pair'):
            return self.program.batch(ready, 2)
        return self.program.batch(ready, min(remaining, limit))

    def begin(self, task):
        # Recheck restored RUNNING tasks as well. Delivery checks its frozen copy.
        if task['id'] != '4':
            self.program.handoffs.verify(self, task['id'])
        if task['status'] == 'RUNNING':
            return
        task['role'] = task['role_base']+'-e'+str(self.state['epoch'])
        plan_history.attach(self,task)
        if agent_runner.independent(task):
            task['role'] += '-a'+str(task['attempt'])
        if task['kind'] == 'review':
            from core.review import assignment
            task['assignment_snapshot']=assignment(self.state,task)
        task['basis_hash'] = a.task_basis(self.state, task)
        task['status'] = 'RUNNING'
        self.save('task_started:'+task['id'])

    def complete(self, task, submission_hash=None):
        self.state['counters']['sequence'] += 1
        task.update(status='DONE', completed_order=self.state['counters']['sequence'])
        task['submission_hash'] = submission_hash or a.digest(task.get('output_map', task.get('result', {})))

    def invalidate(self, root_ids, *, local_only=False, retry=False):
        """失效依赖闭包并重建有效视图；问题计数、独立提交与旧证据保持不变。"""
        affected = set(root_ids)
        # 失败席位重试仍属原复核轮，保留未失败的锁票和已确认问题。
        roots = [self.state['tasks'][k] for k in affected]
        retry_groups = {t['review_group'] for t in roots if t['kind']=='review'}
        if local_only and not affected <= {'2.1','2.2'}:
            raise a.HarnessError('仅支持暂存本侧作者返修')
        while not local_only:
            extra = {k for k, t in self.state['tasks'].items() if set(t['deps']) & affected}
            if extra <= affected:
                break
            affected |= extra
        if '2.3.request' in affected and '1' not in affected:
            stage2_plan.carry_plans(self.state,affected)
        defaults = deepcopy(self.program.tasks)
        for key in affected:
            task = self.state['tasks'][key]
            # 技术重试沿用本轮的反馈与授权，不重复计费或丢失问题。
            if retry and key in root_ids and (key in plan_history.AUTHORS or
                                              self.program.collaborative and key in stage23_collab.AUTHORS):
                task.setdefault('repair_origin',a.task_key(task))
            elif task['kind'] == 'agent':
                # 上一批的反馈、修复模式与问题编号不能进入新一轮授权。
                for field in ('sources', 'outputs', 'purpose'):
                    task[field] = defaults[key][field]
                for field in ('issue_ids', 'issue_id', 'mode','repair_origin', 'pool_ids'):
                    task.pop(field, None)
            task.pop('pending_revision', None)
            task.pop('model_audit', None)
            task.pop('assignment_snapshot', None)
            challenge = task.pop('challenge', None)
            if key in retry_groups and challenge and challenge['attempt'] == task['attempt']:
                task['challenge'] = dict(challenge, attempt=task['attempt']+1)
            task['status'] = 'PENDING'
            task['attempt'] += 1
            for field in ('record', 'submission_hash', 'basis_hash', 'output_map', 'completed_order', 'result', 'outcome', 'error', 'frozen','plan_package','verdict'):
                task.pop(field, None)
        # Keep the previously accepted local implementation as a repair input even
        # while the new attempt is pending. It is never accepted without new checks.
        kept = {n: e for n, e in self.state['artifacts'].items()
                if e['task_id'] == 'system' or (n.startswith('engineering/') and root_ids != ['1'])
                or (self.program.collaborative and n in stage23_collab.DRAFTS)
                or n in ('docs/设计修复记录.md', 'docs/验证修复记录.md')}
        if (self.program.collaborative and affected.intersection(stage23_collab.AUTHORS)
                and not self.state['collab'].get('active_batch')):
            kept.pop('feedback/batch.json', None)
        if self.program.subflow and '3.sync' in affected:
            kept = {n:e for n,e in kept.items() if e['task_id'] != '3.sync'}
        if '1' in affected:
            # Retain previous attempts in the checkpoint store, never in the new task inputs.
            kept.clear()
            fresh=defaults
            for key,task in fresh.items():
                if key in self.state['tasks']:
                    task['attempt']=self.state['tasks'][key]['attempt']
            self.state['tasks']=fresh
            self.state['review_cycles']={}
            self.state['sessions']={}
        tasks = sorted((t for t in self.state['tasks'].values() if t['status'] in ('DONE','AWAITING_PEER')), key=lambda t: t.get('completed_order', 0))
        for task in tasks:
            # 同一侧的首稿和定稿共用工程路径。只保留上面选定的最新完整快照，
            # 防止返修时被 2.1/2.2 的初稿覆盖，或恢复已删除的旧文件。
            kept.update((n, e) for n, e in task.get('output_map', {}).items()
                        if not n.startswith('engineering/'))
        for name in set(self.state['artifacts']) - set(kept):
            path = a.artifact_path(self.run_dir, name)
            if path.is_file():
                path.unlink()
        if '3.4' in affected:
            self.state.pop('seed_extension',None)
        self.state['artifacts'] = kept
        for entry in kept.values():
            self.materialize(entry)
        self.state['approved_snapshot'] = None
        if not local_only:
            self.state['review_snapshots'] = {k:v for k,v in self.state['review_snapshots'].items()
                                              if k.split('-a')[0] not in affected}
        return sorted(affected)

    def check_versions(self):
        try:
            latest = a.snapshot(self.block, a.configs(self.block, owner=self.owner), flow=self.state.get('flow'))
        except (a.HarnessError, OSError, ValueError) as exc:
            # 已运行后文档丢失/配置失效也属于输入阻塞，保留状态交阶段 1 人工处理。
            raise a.NeedsHuman('已配置输入或配置不可用：' + str(exc)) from exc
        if latest['hash'] != self.state['baseline']['hash'] or framework_hash(self.framework) != self.state['baseline']['framework_hash']:
            raise a.NeedsHuman('输入、配置或框架发生变化；修改原文后使用 resume --accept-changes 固定新版本并重查')

    def _execute_one(self, stage, item, remaining):
        """普通节点消耗一步。子流程按本批实际调度量记账。"""
        used = 1
        try:
            used = stage.execute(self, item, remaining) or 1
        except (a.HarnessError, OSError, ValueError) as exc:
            stage.on_error(self, item, str(exc))
        self.state['counters']['steps'] += used
        self.save('task_boundary:' + item['id'])
        return used

    def _execute_batch(self, stage, tasks, remaining):
        failures = {}
        dispatched = len(tasks)
        def refill(active):
            # A decision can finish and its author can start while the other group
            # is still voting. Never schedule the alignment chain in this window.
            nonlocal dispatched
            if (failures or self.state['status']!='RUNNING' or dispatched>=remaining
                    or (self.block/'state/pause-request.json').exists()):
                return []
            ready = [t for t in self.ready() if t['id'] not in active]
            decisions = [t for t in ready if t['id'] in stage2_plan.GROUPS]
            try:
                self.check_versions()
            except a.NeedsHuman:
                return []  # regular loop handles changed inputs after draining
            if decisions:
                item = decisions[0]
                try:
                    self.begin(item)
                except HandoffError:
                    return []  # 主循环在收齐在途任务后处理交接失败。
                dispatched += self._execute_one(stage, item, remaining - dispatched)
                if self.state['status']!='RUNNING' or dispatched>=remaining:
                    return []
            ready = [t for t in self.ready() if t['id'] not in active and
                     (t['id'] in ('2.1','2.2') or t.get('kind')=='review' and t['review_group'] in stage2_plan.GROUPS)]
            extra = self.program.batch(ready, min(len(tasks)-len(active), remaining-dispatched), active)
            if extra:
                maximum = self.state['baseline']['configs']['project']['max_storage_bytes']
                try:
                    if maximum is None or a.inventory(self.block)['bytes']>maximum:
                        return []
                except FileNotFoundError:
                    # 在途席位可能正在重建 input/。无法确认额度时暂缓补位，
                    # 下一次收件或外层调度会重新核算，已收取的评审票仍然有效。
                    return []
            for t in extra:
                t['resource_blocker']=None
                try:
                    self.begin(t)
                except HandoffError:
                    return []
            dispatched += len(extra)
            return extra

        rolling = (stage is stage2_plan and any(t['kind']=='review' for t in tasks)
                   and remaining>len(tasks))
        spec_tasks = set()
        for task, record, error in agent_runner.execute_parallel(self, tasks, refill if rolling else None):
            try:
                if error is not None:
                    raise a.HarnessError(error)
                if stage in (stage2_plan,stage23_collab) and task.get('outcome')=='BLOCKED':
                    reason=record['packet']['notes'] or '本轮方案未完成'
                    if reason.lstrip().startswith('SPEC'):
                        spec_tasks.add(task['id'])
                    failures[task['id']]=reason
                    continue
                stage.finish_agent(self, task, record)
            except (a.HarnessError, OSError, ValueError) as exc:
                if task['kind'] == 'review' or stage in (stage2_plan,stage23_collab):
                    # 先收齐同批的其他独立提交，最后统一保存失败席位。
                    failures[task['id']] = str(exc)
                    continue
                stage.on_error(self, task, str(exc))
            self.state['counters']['steps'] += 1
            self.save('task_boundary:'+task['id'])
        if failures:
            self.state['counters']['steps'] += len(failures)
            held = self.state.get('wait')
            if held:
                failures[held['task_id']]=held['reason']
                if held['category']=='spec':
                    spec_tasks.add(held['task_id'])
            failures = dict(sorted(failures.items()))
            if spec_tasks:
                owner, category = min(spec_tasks), 'spec'
            elif held:
                owner, category = held['task_id'], held['category']
            else:
                owner=next(iter(failures))
                category=('execution' if stage is stage23_collab else
                          'plan_execution' if any(k in ('2.1','2.2') for k in failures) else 'review_execution')
            reason = '；'.join(key+' '+error for key, error in failures.items())
            self.wait(self.state['tasks'][owner],reason,category,failures=failures)
        return dispatched

    def run(self, max_steps=1, *, until_stage=None, flow=None):
        if self.state and self.state.get('unit_context') and not self.owner:
            raise a.HarnessError('子线由父级 hierarchical 调度，请在父 Block 操作')
        self.start(flow=flow)
        if self.state['status'] in ('PAUSED', 'NEEDS_HUMAN', 'COMPLETE'):
            return self.summary()
        if (self.state['tasks'].keys() != self.program.tasks.keys() or
                any(self.state['tasks'][k]['deps'] != t['deps'] for k, t in self.program.tasks.items())):
            self.wait(self.state['tasks']['1'],'任务定义已变化，需用 resume --accept-changes 重新固定基线并评审','changed')
            return self.summary()
        remaining = min(max_steps, self.state['baseline']['configs']['workflow']['max_auto_steps'])
        alignment = self.program.checkpoint
        agent_runner.check_review_models(self.state['baseline']['configs'], self.flow,
                                          paired_reviews=self.program.paired_reviews and self.agent_backend is None)
        while remaining > 0:
            if until_stage and self.state['tasks'][{'1':'1','2':alignment}[until_stage]]['status']=='DONE':
                break
            if (self.block/'state/pause-request.json').exists():
                self.state['status'] = 'PAUSED'
                self.save('paused')
                break
            tasks = self.next_batch(remaining)
            if not tasks:
                self.wait(self.state['tasks']['3.5'], '无可执行任务，依赖或检查点不完整', 'scheduler')
                break
            task = tasks[0]
            # Stage 4 records changed/missing delivery evidence in its report; it
            # must not initiate another workflow loop after approval.
            if task['id'] != '4':
                try:
                    self.check_versions()
                except a.NeedsHuman as exc:
                    self.wait(self.state['tasks']['1'], str(exc), 'changed')
                    break
            maximum = self.state['baseline']['configs']['project']['max_storage_bytes']
            blocker = ('存储预算未配置或已超限' if maximum is None or a.inventory(self.block)['bytes'] > maximum else None)
            self.state['status'] = 'RUNNING'
            stage = self.program.handlers[task['id']]
            try:
                for member in tasks:
                    if hasattr(stage, 'preflight'):
                        stage.preflight(self, member)
                    member['resource_blocker'] = blocker
                    self.begin(member)
            except HandoffError as exc:
                self.wait(member, str(exc), 'handoff', producer=exc.source)
                break
            except (a.HarnessError,OSError,ValueError) as exc:
                if stage is stage23_collab:
                    self.wait(member if member['id'] in stage.WAIT_POINTS else self.state['tasks']['3.sync'],
                              str(exc),'execution')
                elif member['id'] in ('3.1','3.2'):
                    self.wait(self.state['tasks'][alignment],str(exc),'plan_execution')
                else:
                    stage.on_error(self,member,str(exc))
                break
            used = len(tasks)
            if self.program.groups[task['id']] == 'authors':
                # 同一中继覆盖并行、单步与技术重试。只有调度线程提交全局检查点。
                try:
                    with collab_channel.relay(self, tasks):
                        used = self._execute_batch(stage, tasks, remaining)
                except (a.HarnessError, OSError, ValueError) as exc:
                    if not self.state.get('wait'):
                        self.wait(self.state['tasks'][stage.SYNC], str(exc), 'execution')
                self.save('collab_exchange')
            elif len(tasks) > 1:
                used = self._execute_batch(stage, tasks, remaining)
            else:
                used = self._execute_one(stage, task, remaining)
            remaining -= used
            if self.state['status'] in ('NEEDS_HUMAN', 'COMPLETE'):
                break
        if self.state['status'] == 'RUNNING':
            paused = (self.block/'state/pause-request.json').exists()
            self.state['status'] = 'PAUSED' if paused else 'READY'
            self.save('paused' if paused else 'step_limit_reached')
        return self.summary()

    def resume(self, resolution=None, accept_changes=False, retry=False, route=None,
               issue_id=None, extra_repairs=0, manual_feedback=None, unit=None, *, upgrade_reviews_from=None):
        if not self.state:
            raise a.HarnessError('还没有运行状态')
        if self.state.get('unit_context') and not self.owner:
            raise a.HarnessError('请在父 Block 使用 resume --unit 指定子线')
        if upgrade_reviews_from is not None and (unit or accept_changes or retry or extra_repairs
                or issue_id or manual_feedback is not None or route != 'replan-both'):
            raise a.HarnessError('评审升级仅与 --route replan-both 和 --resolution 配合使用')
        if unit:
            return hierarchical.resume_unit(self, unit, resolution, retry, route, issue_id, extra_repairs,
                                            accept_changes, manual_feedback)
        if self.state['status'] == 'COMPLETE':
            raise a.HarnessError('该运行已正常结束；保留交付结果，使用新 Block 运行目录开展新任务')
        if (self.state.get('wait') or {}).get('category') == 'job_unknown' and (not retry or route):
            raise a.NeedsHuman('外部作业状态未知，核对原作业已结束后用 --retry 和 --resolution 重试')
        if (self.state['status'] == 'NEEDS_HUMAN' or route or extra_repairs) and not resolution:
            raise a.HarnessError('人工处理、路由或扩展轮次必须记录 --resolution')
        cfg = a.configs(self.block, owner=self.owner)
        select_flow(self.flow, assured=cfg['project'].get('assurance', {}).get('multi_model'))
        if cfg['workflow'].get('flow') != self.state['baseline']['configs']['workflow'].get('flow'):
            raise a.HarnessError('运行中不可修改 workflow.flow，请恢复原配置或使用新的 Block 目录')
        latest = a.snapshot(self.block, cfg, flow=self.flow)
        changed = latest['hash'] != self.state['baseline']['hash'] or framework_hash(self.framework) != self.state['baseline']['framework_hash']
        spec_wait = (self.state.get('wait') or {}).get('category')=='spec'
        if spec_wait:
            if changed and latest['inputs']==self.state['baseline']['inputs']:
                raise a.HarnessError('仅更改配置不能替代对 SPEC 问题的决策')
            if not changed and route not in ('replan-design','replan-verification','replan-both'):
                raise a.HarnessError('需更新原始输入并 --accept-changes，或明确维持原要求并用 --route replan-design、replan-verification 或 replan-both 返修')
        if changed or retry or route:
            stage3_verify.require_quiet(self)
        if extra_repairs:
            if extra_repairs < 1 or issue_id not in self.state['issues']:
                raise a.HarnessError('追加轮次需要有效问题编号和正整数')
            issue = self.state['issues'][issue_id]
            if issue['resolved']:
                raise a.HarnessError('不能扩展已关闭的问题')
            issue['total_limit'] = max(issue.get('total_limit', 3), issue['repairs']) + extra_repairs
            issue['stagnant_limit'] = max(issue.get('stagnant_limit', 2), issue['stagnant']) + extra_repairs
            issue['history'].append({'at': a.now(), 'human_extension': extra_repairs, 'reason': resolution})
        if upgrade_reviews_from is not None:
            from .review_upgrade import resume
            resume(self, upgrade_reviews_from, latest, resolution)
        elif changed:
            if not accept_changes:
                raise a.HarnessError('输入/配置/框架已变化，需要 --accept-changes')
            if any(not p['resolved'] and ('target' not in p or 'group' not in p)
                   for p in self.state['issues'].values()):
                raise a.NeedsHuman('旧版未决问题缺少逐项复核信息，请保留原运行并在新 Block 重新执行')
            program = self._compile(self.flow, cfg)
            agent_runner.check_review_models(cfg, self.flow,
                                              paired_reviews=program.paired_reviews and self.agent_backend is None)
            # New evidence is mandatory after any baseline change. Retain approved seed
            # requests, unless the new owner-approved matrix explicitly incorporates them.
            self.state.pop('seed_extension',None)
            extra=self.state.get('additional_seeds')
            if extra and latest.get('scope_sha'):
                new_scope=json.loads(a.Store(self.block).get(latest['scope_sha']))
                matrix={row['config']:row['seeds'] for row in new_scope['regression_matrix']}
                if set(extra)-set(matrix):
                    raise a.NeedsHuman('新基线不含已追加种子的配置，请先确认新矩阵或在新 Block 运行')
                remaining={cfg:[s for s in values if s not in matrix[cfg]] for cfg,values in extra.items()}
                self.state['additional_seeds']={k:v for k,v in remaining.items() if v}
            latest['framework_hash'] = framework_hash(self.framework)
            old_baseline,old_tasks=self.state['baseline'],self.state['tasks']
            self.state['flow'] = self.flow
            self.program = program
            self.state['baseline'] = latest
            self.state['epoch'] += 1
            self.invalidate(['1'])
            if self.program.collaborative:
                stage23_collab.rebase(self.state, old_baseline)
                if self.program.subflow:
                    self.state['hierarchy'] = hierarchical.initial()
            else:
                plan_history.rebase(self,old_baseline,old_tasks)
            self.save_config()
        elif self.state.get('wait') and self.state['wait']['category'] == 'input':
            raise a.HarnessError('原始输入问题必须修改原文，处理说明不能替代原文')
        elif (self.state.get('wait') or {}).get('category') == 'handoff':
            hold = self.state['wait']
            if route:
                raise a.HarnessError('交接未通过，需恢复材料或使用 --retry 重新派发上游')
            if retry:
                self.invalidate([hold['producer']], retry=True)
            else:
                self.state['tasks'][hold['task_id']]['status'] = hold['previous_status']
        elif route and self.program.collaborative:
            stage23_collab.resume_route(self,route,resolution)
        elif (self.program.collaborative and retry and self.state.get('wait')
              and self.state['wait']['task_id'] == '3.5' and self.state['wait']['category'] == 'execution'):
            stage23_collab.resume_route(self, 'retest', resolution)
        elif route:
            if not plan_recovery.resume_route(self, route, issue_id, manual_feedback):
                return self.summary()
        elif self.state.get('wait'):
            task = self.state['tasks'][self.state['wait']['task_id']]
            failed = self.state['wait'].get('failed_tasks', [task['id']])
            if retry:
                roots = [root for key in failed for root in (
                    self.state['tasks'][key]['deps'] if self.state['tasks'][key]['kind']=='decision'
                    and not self.program.collaborative else [key])]
                # 作者技术故障不撤销另一组正在执行的补评、锁票及待交付的接口反馈。
                authors = [k for k in roots if k in ('2.1','2.2')]
                others = [k for k in roots if k not in authors]
                if authors:
                    self.invalidate(authors, local_only=True, retry=True)
                if others:
                    self.invalidate(others, retry=True)
            else:
                for key in failed:
                    task = self.state['tasks'][key]
                    task.pop('error', None)
                    task['status'] = self.state['wait'].get('previous_status') or (
                        'RUNNING' if task.get('basis_hash') else 'PENDING')
        self.state['wait'] = None
        self.state['status'] = 'READY'
        request = self.block/'state/pause-request.json'
        if request.exists():
            request.unlink()
        self.state['events'].append({'at': a.now(), 'event':'human_resolution', 'reason':resolution, 'route':route, 'input_changed':changed})
        self.save('resumed')
        return self.summary()

    def summary(self):
        if not self.state:
            result = {'status':'NOT_STARTED', 'block':str(self.block)}
            if (self.block/'config/workflow.yaml').exists():
                result['flow'] = self.selected_flow()
            return result
        return {**({'hierarchy':hierarchical.summary(self.state)} if self.program.subflow else {}),
                **(paired.summary(self) if self.program.paired_reviews else {}),
                'block':str(self.block), 'run_id':self.state['run_id'], 'flow':self.flow, 'status':self.state['status'],
                'tasks':{k:v['status'] for k,v in self.state['tasks'].items()}, 'wait':self.state['wait'],
                'issues':self.state['issues'], 'counters':self.state['counters'],
                'acceptance':self.state.get('acceptance'), 'reports':str(self.run_dir/'documents')}
