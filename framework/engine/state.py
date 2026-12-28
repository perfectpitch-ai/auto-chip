"""运行状态、产物快照和检查点。只有主调度线程写入。"""
from copy import deepcopy
import uuid
from . import driver, infinity
from capabilities.agents import agent_runner
from capabilities import artifacts as a, evidence
from capabilities.review import plan_history
from engine.nodes import planning, collaboration, hierarchical


class RunState:
    @property
    def run_dir(self):
        return self.block/'runs'/self.state['run_id']

    def phase_status(self):
        """A stable business view over fine-grained restart checkpoints."""
        if self.program.adaptive:
            return infinity.phases(self.state)
        tasks = self.state['tasks']
        phases = []
        for name, ids in self.program.phases.items():
            pending = [key for key in ids if tasks.get(key, {}).get('status') not in ('DONE', 'SKIPPED')]
            status = 'DONE'
            if pending:
                status = ('WAITING' if any(tasks.get(key, {}).get('status') == 'WAITING' for key in pending)
                          else 'RUNNING' if len(pending) < len(ids) or any(
                              tasks.get(key, {}).get('status') == 'RUNNING' for key in pending)
                          else 'PENDING')
            phases.append(dict(name=name, status=status, tasks=ids))
        return phases

    def save_config(self):
        cfg = self.state['baseline']['configs']
        workflow = dict(cfg['workflow'], flow=self.workflow_id, sequence=self.program.sequence,
                        phases=self.program.phases, handoffs=self.program.handoffs.rules, checkpoints=self.program.checkpoints,
                        on_failure=self.program.on_failure if self.program.paired_reviews else {})
        if self.program.adaptive:
            workflow.update(planner='infinity', phases={}, policy=infinity.POLICY)
        a.write_json(self.run_dir/'config.snapshot.json', dict(cfg, workflow=workflow))

    def save(self, event):
        """先提交 Base 快照，再发布旧版状态、清单和历史视图。"""
        state = self.state
        state['events'].append({'at': a.now(), 'event': event})
        if self.program.adaptive:
            infinity.capture(self, event)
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
        a.write_json(self.run_dir/'manifest.json', {'run_id': state['run_id'], 'flow': self.flow, 'workflow_id': self.workflow_id,
                     'baseline': state['baseline'], 'artifacts': state['artifacts'], 'checkpoint': sha})
        a.write_json(self.run_dir/'issues/ledger.json', state['issues'])
        history = self.block/'history/index.json'
        entries = a.read_json(history) if history.exists() else {}
        entries[state['run_id']] = {'status': state['status'], 'manifest': str((self.run_dir/'manifest.json').relative_to(self.block)), 'checkpoint': sha}
        a.write_json(history, entries)
        a.write_json(self.state_path, state)
        evidence.project(self.block, state, sha)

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
                task['id'] in collaboration.WAIT_POINTS or task['id'] == hierarchical.SPLIT
                or task['id'].startswith(infinity.PREFIX)):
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

    def wait(self, task, reason, category='decision', *, failures=None, producer=None, review_findings=None):
        """阶段二可以在任一发现 SPEC 争议的任务停下，禁止自动改动输入。"""
        key = task['id']
        if not (category in ('job_unknown', 'handoff') or key.startswith('2.') or key=='1' or task.get('review_group') == '3.5' or key=='3.5'
                or (self.program.collaborative and key in collaboration.WAIT_POINTS)):
            raise a.HarnessError('非法人工出口: '+key)
        self.state['status'] = 'NEEDS_HUMAN'
        self.state['wait'] = {'task_id': key, 'reason': reason, 'category': category, 'at': a.now()}
        if category == 'review_limit':
            policy = collaboration.review_policy
            self.state['wait'].update(review_round=len(policy.rounds(self.state['collab'])),
                                      review_limit=policy.limit(self), report='documents/人工介入说明.md')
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
        self.artifact('docs/人工介入说明.md', a.human_report(self.state, key, reason, review_findings))
        self.save('human_required')

    def begin(self, task):
        # Recheck restored RUNNING tasks as well. Delivery checks its frozen copy.
        if task['id'] != self.program.nodes['delivery'][-1]:
            self.program.handoffs.verify(self, task['id'])
        if task['status'] == 'RUNNING':
            return
        task['role'] = task['role_base']+'-e'+str(self.state['epoch'])
        plan_history.attach(self,task)
        if agent_runner.independent(task):
            task['role'] += '-a'+str(task['attempt'])
        if task['kind'] == 'review':
            from capabilities.review.classic import assignment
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
            planning.carry_plans(self.state,affected)
        if self.program.adaptive:
            infinity.before_reset(self, affected, retry)
            if '1' in affected:
                # Resetting the input producer also revokes all outstanding grants.
                if self.state['infinity']['stages'][-1]['epoch'] == self.state['epoch']:
                    self.state['epoch'] += 1
                self.program = self._compile(self.workflow_id, self.state['baseline']['configs'])
        defaults = deepcopy(self.program.tasks)
        for key in affected:
            task = self.state['tasks'][key]
            # 技术重试沿用本轮的反馈与授权，不重复计费或丢失问题。
            if retry and key in root_ids and (key in plan_history.AUTHORS or
                                              self.program.collaborative and key in collaboration.AUTHORS):
                task.setdefault('repair_origin',a.task_key(task))
            elif task['kind'] == 'agent' and '1' not in affected:
                # A full rebase replaces the graph below, including any retired seats.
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
                or (self.program.collaborative and n in collaboration.DRAFTS)
                or n in ('docs/设计修复记录.md', 'docs/验证修复记录.md')}
        if (self.program.collaborative and affected.intersection(collaboration.AUTHORS)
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
            if self.program.adaptive:
                infinity.initialize(self)
            self.state['review_cycles']={}
            self.state['sessions']={}
        tasks = sorted((t for t in self.state['tasks'].values() if t['status'] in ('DONE','AWAITING_PEER')), key=lambda t: t.get('completed_order', 0))
        for task in tasks:
            # 工程仅保留最新完整快照，避免恢复已经删除的旧文件。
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
