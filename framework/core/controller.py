"""全局控制器：阶段选择、唯一状态写入者、检查点与人工恢复。

独立角色可并行调用后端，阶段脚本统一处理收件与裁决。只有主调度线程
更新全局状态，并在任务边界调用 save 持久化检查点。
旧 0.1 状态不猜测转换，避免把旧的通过结论误用在新流程。
"""
import json
import os
from pathlib import Path
import uuid

from . import VERSION, agent_runner, artifacts as a, collab_channel, plan_history
from .review import validate_policy
from stages import stage1_input, stage2_plan, stage3_verify, stage4_delivery, stage23_dual, stage23_collab, hierarchical

STAGES = {'1': stage1_input, '2': stage2_plan, '3': stage3_verify, '4': stage4_delivery}
CLI_PROFILES = {'ppaibb-gemini': 'cli.ppaibb-gemini.json.example'}
FLOWS = ('collab', 'hierarchical', 'dual', 'classic')
DEFAULT_FLOW = 'collab'


def select_flow(requested=None, *, assured=False):
    flow = requested if requested is not None else ('classic' if assured else DEFAULT_FLOW)
    if flow not in FLOWS:
        raise a.HarnessError('未知流程，请选择 collab、hierarchical、dual 或 classic')
    if assured and flow != 'classic':
        raise a.HarnessError('三模型独立评审要求 classic 流程，请使用 --flow classic')
    return flow


def _initialize_cli(block, framework, profile):
    """只创建新模板。保留预置凭据，显式选择模板时遇到冲突就中止。"""
    if profile is not None and profile not in CLI_PROFILES:
        raise a.HarnessError('未知的 CLI 配置模板')
    template = CLI_PROFILES.get(profile, 'cli.json.example')
    data = a.read_json(framework / 'config-templates' / template)
    path = block / 'config/cli.json'
    path.parent.mkdir(exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if profile is not None:
            raise a.HarnessError('已有 config/cli.json，无法套用 CLI 配置模板') from None
        return
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def definitions(flow=DEFAULT_FLOW):
    merged = {'collab':stage23_collab, 'hierarchical':hierarchical, 'dual':stage23_dual}.get(select_flow(flow))
    stages = (stage1_input, merged, stage4_delivery) if merged else STAGES.values()
    return {t['id']: t for stage in stages for t in stage.definitions()}


def framework_hash(framework):
    """程序、角色、Schema 和模板均参与版本；缓存与产物不参与。"""
    root = Path(framework)
    return a.digest({str(p.relative_to(root)): a.digest(p.read_bytes())
                     for p in sorted(root.rglob('*')) if p.is_file()
                     and '__pycache__' not in p.parts and p.name != 'file-manifest.json'
                     })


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
        self.state = a.read_json(self.state_path) if self.state_path.exists() else None
        if self.state and self.state.get('version') != VERSION:
            raise a.HarnessError('运行状态版本不匹配；禁止静默迁移已批准证据')
        if self.state and self.flow != self.state['baseline'].get('flow', 'classic'):
            raise a.HarnessError('流程与运行基线不一致')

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
        self.block.mkdir(parents=True, exist_ok=True)
        self.block.chmod(0o700)
        _initialize_cli(self.block, self.framework, cli_profile)
        for source in (self.framework/'config-templates').glob('*.yaml'):
            value = a.read_json(source)
            if source.stem == 'workflow':
                value['flow'] = flow
            if source.stem == 'project':
                value['block_id'] = block_id
                if assured:
                    value['assurance']=dict(requirements=True,issue_review=True,implementation=True,
                                            multi_model=True,isolation=True,rtl_checks=[])
            a.write_json(self.block/'config'/source.name, value)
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
        if cfg['project'].get('assurance',{}).get('multi_model') and not cfg['agents'].get('reviewer_models'):
            raise a.NeedsHuman('严格模式需在 config/cli.json 配置三种获准的 reviewer_models')
        validate_policy(cfg['workflow'])
        if cfg['project']['framework_version'] != VERSION:
            raise a.HarnessError('Block 固定的框架版本不匹配')
        baseline = a.snapshot(self.block, cfg, flow=flow)
        baseline['framework_hash'] = framework_hash(self.framework)
        self.state = dict(version=VERSION, run_id='run-'+uuid.uuid4().hex[:16],
                          status='READY', epoch=0, baseline=baseline, flow=flow, tasks=definitions(flow),
                          artifacts={}, issues={}, sessions={}, decisions=[], review_cycles={},
                          review_snapshots={}, events=[], wait=None, approved_snapshot=None,
                          counters={'agent_calls': 0, 'steps': 0, 'sequence': 0})
        if flow in ('collab','hierarchical'):
            self.state['collab'] = stage23_collab.initial()
        if flow == 'hierarchical':
            self.state['hierarchy'] = hierarchical.initial()
        self.save_config()
        self.save('run_started')

    def save_config(self):
        cfg = self.state['baseline']['configs']
        a.write_json(self.run_dir/'config.snapshot.json', dict(cfg, workflow=dict(cfg['workflow'], flow=self.flow)))

    def save(self, event):
        """检查点引用内容对象，不重复复制波形；state.json 是恢复唯一入口。"""
        state = self.state
        state['events'].append({'at': a.now(), 'event': event})
        a.validate(state, a.read_json(self.framework/'schemas/state.schema.json'))
        for issue in state['issues'].values():
            a.validate(issue,a.read_json(self.framework/'schemas/issue.schema.json'))
        a.write_json(self.state_path, state)
        sha = a.Store(self.block).put(a.canonical(state))
        checkpoint = {'at': a.now(), 'state_hash': sha, 'run_id': state['run_id']}
        a.write_json(self.block/'state/checkpoints'/(str(len(state['events'])).zfill(8)+'.json'), checkpoint)
        a.write_json(self.run_dir/'manifest.json', {'run_id': state['run_id'], 'flow': self.flow,
                     'baseline': state['baseline'], 'artifacts': state['artifacts'], 'checkpoint': sha})
        a.write_json(self.run_dir/'issues/ledger.json', state['issues'])
        history = self.block/'history/index.json'
        entries = a.read_json(history) if history.exists() else {}
        entries[state['run_id']] = {'status': state['status'], 'manifest': str((self.run_dir/'manifest.json').relative_to(self.block)), 'checkpoint': sha}
        a.write_json(history, entries)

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
        elif self.flow in ('collab','hierarchical') and task['kind'] == 'agent' and (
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

    def wait(self, task, reason, category='decision', *, failures=None):
        """阶段二可以在任一发现 SPEC 争议的任务停下，禁止自动改动输入。"""
        key = task['id']
        if not (key.startswith('2.') or key=='1' or key.split('.r')[0]=='3.5' or key==stage23_dual.CHECK
                or (self.flow in ('collab','hierarchical') and key in stage23_collab.WAIT_POINTS)):
            raise a.HarnessError('非法人工出口: '+key)
        self.state['status'] = 'NEEDS_HUMAN'
        self.state['wait'] = {'task_id': key, 'reason': reason, 'category': category, 'at': a.now()}
        if category == 'changed':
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
        ready = self.ready()
        limit = min(remaining, self.state['baseline']['configs']['workflow'].get('max_parallel_agents', 1))
        if len(ready) < 2:
            return ready[:1]
        first = ready[0]
        if first['id'].startswith('2.'):
            decisions = [t for t in ready if t['kind']=='decision']
            if decisions:
                return decisions[:1]
            seats = [t for t in ready if t['kind']=='review']
            if seats:
                authors = [t for t in ready if t['id'] in ('2.1','2.2')]
                return (authors+sorted(seats,key=lambda t:t['id'][-1]))[:limit]
        if first['kind'] == 'review':
            return [t for t in ready if t['kind'] == 'review' and t['review_group'] == first['review_group']][:limit]
        for pair in (('2.1', '2.2'), ('3.1', '3.2')):
            if first['id'] in pair:
                return [t for t in ready if t['id'] in pair][:limit]
        return ready[:1]

    def begin(self, task):
        if task['status'] == 'RUNNING':
            return
        task['role'] = task['role_base']+'-e'+str(self.state['epoch'])
        plan_history.attach(self,task)
        if agent_runner.independent(task):
            task['role'] += '-a'+str(task['attempt'])
        if task['kind'] == 'review':
            from .review import assignment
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
        defaults = definitions(self.flow)
        for key in affected:
            task = self.state['tasks'][key]
            # 技术重试沿用本轮的反馈与授权，不重复计费或丢失问题。
            if retry and key in root_ids and (key in plan_history.AUTHORS or
                                              self.flow in ('collab','hierarchical') and key in stage23_collab.AUTHORS):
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
            for field in ('record', 'submission_hash', 'basis_hash', 'output_map', 'completed_order', 'result', 'outcome', 'error', 'frozen','plan_package'):
                task.pop(field, None)
        # Keep the previously accepted local implementation as a repair input even
        # while the new attempt is pending. It is never accepted without new checks.
        kept = {n: e for n, e in self.state['artifacts'].items()
                if e['task_id'] == 'system' or (n.startswith('engineering/') and root_ids != ['1'])
                or (self.flow in ('collab','hierarchical') and n in stage23_collab.DRAFTS)
                or n in ('docs/设计修复记录.md', 'docs/验证修复记录.md')}
        if (self.flow in ('collab','hierarchical') and affected.intersection(stage23_collab.AUTHORS)
                and not self.state['collab'].get('active_batch')):
            kept.pop('feedback/batch.json', None)
        if self.flow == 'hierarchical' and '3.sync' in affected:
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
                self.begin(item)
                try:
                    stage.review_step(self,item)
                except (a.HarnessError,OSError,ValueError) as exc:
                    stage.on_error(self,item,str(exc))
                dispatched += 1
                self.state['counters']['steps'] += 1
                self.save('task_boundary:'+item['id'])
                if self.state['status']!='RUNNING' or dispatched>=remaining:
                    return []
            ready = [t for t in self.ready() if t['id'] not in active and
                     (t['id'] in ('2.1','2.2') or t.get('kind')=='review' and t['review_group'] in stage2_plan.GROUPS)]
            extra = ready[:min(len(tasks)-len(active),remaining-dispatched)]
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
                self.begin(t)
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
        if set(self.state['tasks']) != set(definitions(self.flow)):
            self.wait(self.state['tasks']['1'],'任务定义已变化，需用 resume --accept-changes 重新固定基线并评审','changed')
            return self.summary()
        remaining = min(max_steps, self.state['baseline']['configs']['workflow']['max_auto_steps'])
        alignment = {'hierarchical':'2.units', 'collab':'3.sync', 'dual':'2.3.confirm', 'classic':'2.6'}[self.flow]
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
            stage = (hierarchical if self.flow == 'hierarchical' and task['id'].startswith('2.') else
                     stage23_collab if self.flow in ('collab','hierarchical') and task['id'].startswith('3.')
                     else STAGES[task['id'].split('.')[0]])
            try:
                for member in tasks:
                    if stage is stage23_collab:
                        stage.preflight(self, member)
                    else:
                        stage2_plan.preflight(self,member['id'])
                    member['resource_blocker'] = blocker
                    self.begin(member)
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
            if stage is stage23_collab and task['id'] in stage.AUTHORS:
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
                try:
                    if stage is hierarchical:
                        used = stage.execute(self, task, remaining)
                    else:
                        stage.execute(self, task)
                except (a.HarnessError, OSError, ValueError) as exc:
                    stage.on_error(self, task, str(exc))
                self.state['counters']['steps'] += used
                self.save('task_boundary:'+task['id'])
            remaining -= used
            if self.state['status'] in ('NEEDS_HUMAN', 'COMPLETE'):
                break
        if self.state['status'] == 'RUNNING':
            paused = (self.block/'state/pause-request.json').exists()
            self.state['status'] = 'PAUSED' if paused else 'READY'
            self.save('paused' if paused else 'step_limit_reached')
        return self.summary()

    def resume(self, resolution=None, accept_changes=False, retry=False, route=None,
               issue_id=None, extra_repairs=0, manual_feedback=None, unit=None):
        if not self.state:
            raise a.HarnessError('还没有运行状态')
        if self.state.get('unit_context') and not self.owner:
            raise a.HarnessError('请在父 Block 使用 resume --unit 指定子线')
        if unit:
            return hierarchical.resume_unit(self, unit, resolution, retry, route, issue_id, extra_repairs,
                                            accept_changes, manual_feedback)
        if self.state['status'] == 'COMPLETE':
            raise a.HarnessError('该运行已正常结束；保留交付结果，使用新 Block 运行目录开展新任务')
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
            # Controllers ask stages to check external jobs; each stage delegates
            # to its own runner, so there is no shared isolation runtime module.
            stage2_plan.require_quiet(self)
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
        if changed:
            if not accept_changes:
                raise a.HarnessError('输入/配置/框架已变化，需要 --accept-changes')
            if any(not p['resolved'] and ('target' not in p or 'group' not in p)
                   for p in self.state['issues'].values()):
                raise a.NeedsHuman('旧版未决问题缺少逐项复核信息，请保留原运行并在新 Block 重新执行')
            if cfg['project'].get('assurance',{}).get('multi_model') and not cfg['agents'].get('reviewer_models'):
                raise a.NeedsHuman('本项目要求三种评审模型，不得静默降级')
            validate_policy(cfg['workflow'])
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
            self.state['baseline'] = latest
            self.state['epoch'] += 1
            self.invalidate(['1'])
            if self.flow in ('collab','hierarchical'):
                stage23_collab.rebase(self.state, old_baseline)
                if self.flow == 'hierarchical':
                    self.state['hierarchy'] = hierarchical.initial()
            else:
                plan_history.rebase(self,old_baseline,old_tasks)
            self.save_config()
        elif self.state.get('wait') and self.state['wait']['category'] == 'input':
            raise a.HarnessError('原始输入问题必须修改原文，处理说明不能替代原文')
        elif route and self.flow in ('collab','hierarchical'):
            if self.flow == 'hierarchical' and self.state['tasks']['2.units']['status'] != 'DONE':
                raise a.HarnessError('子模块尚未通过验收。请在等待的子线上使用 --unit，或重试当前拆分任务')
            stage23_collab.resume_route(self,route,resolution)
        elif (self.flow in ('collab','hierarchical') and retry and self.state.get('wait')
              and self.state['wait']['task_id'] == '3.5' and self.state['wait']['category'] == 'execution'):
            stage23_collab.resume_route(self, 'retest', resolution)
        elif route:
            routes = {'replan-design':'2.1', 'replan-verification':'2.2', 'replan-interface':'2.3.request', 'retest':'3.3'}
            if route in ('repair-design', 'repair-verification'):
                if not self.state.get('wait') or not self.state['wait']['task_id'].startswith('3.5'):
                    raise a.HarnessError('指定修复方仅用于结果评审等待点')
                if not stage3_verify.schedule_repair(self, route.split('-', 1)[1], manual_feedback, issue_id):
                    return self.summary()
            elif route in routes or route=='replan-both':
                if route=='retest' and self.flow=='dual' and any(
                        self.state['tasks'][k].get('outcome')!='COMPLETE' for k in ('3.1','3.2')):
                    raise a.HarnessError('双方尚未提交完整定稿，不能用首版工程重跑验证')
                roots=['2.1','2.2'] if route=='replan-both' else [routes[route]]
                pending={k for k in ('2.1','2.2') if self.state['tasks'][k]['status']=='WAITING'}
                if pending-set(roots):
                    raise a.HarnessError('返修范围必须覆盖尚未交稿的作者')
                from . import plan_recovery
                feedback = plan_recovery.collect_pending(self,roots) if self.flow=='classic' else {}
                self.invalidate(roots)
                plan_recovery.attach_pending(self,feedback)
                for group,side in stage2_plan.GROUPS.items():
                    if group in self.state['tasks'] and stage2_plan.AUTHORS[side] in roots:
                        self.state['tasks'][group].pop('approval',None)
                if spec_wait:
                    for key in roots:
                        self.state['tasks'][key]['purpose']+=' 用户决定维持已确认的原始要求，请据此修订并禁用未经批准的新增行为。'
            else:
                raise a.HarnessError('不允许绕过评审或直接路由至交付')
        elif self.state.get('wait'):
            task = self.state['tasks'][self.state['wait']['task_id']]
            failed = self.state['wait'].get('failed_tasks', [task['id']])
            if retry:
                roots = [root for key in failed for root in (
                    self.state['tasks'][key]['deps'] if self.state['tasks'][key]['kind']=='decision'
                    and self.flow not in ('collab','hierarchical') else [key])]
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
        return {**({'hierarchy':hierarchical.summary(self.state)} if self.flow == 'hierarchical' else {}),
                'block':str(self.block), 'run_id':self.state['run_id'], 'flow':self.flow, 'status':self.state['status'],
                'tasks':{k:v['status'] for k,v in self.state['tasks'].items()}, 'wait':self.state['wait'],
                'issues':self.state['issues'], 'counters':self.state['counters'],
                'acceptance':self.state.get('acceptance'), 'reports':str(self.run_dir/'documents')}
