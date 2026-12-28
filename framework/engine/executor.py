"""按依赖和预算调度任务，在收件或阻塞边界保存状态。"""
from .handoffs import HandoffError
from capabilities.agents import agent_runner, collab_channel
from capabilities import artifacts as a
from engine.nodes import planning, collaboration, adaptive
from . import infinity


class Executor:
    def ready(self):
        tasks = self.state['tasks']
        return [t for t in tasks.values() if t['status'] in ('PENDING', 'RUNNING')
                and all(tasks[d]['status'] in ('DONE', 'SKIPPED') for d in t['deps'])]

    def next_batch(self, remaining):
        """由调度器决定本批额度与可并行的任务。"""
        if self.program.adaptive:
            return infinity.next_batch(self, remaining)
        limit = self.state['baseline']['configs']['workflow'].get('max_parallel_agents', 1)
        ready = self.ready()
        budget = self.program.batch_budget(ready, remaining, limit)
        return self.program.batch(ready, budget)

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
            decisions = [t for t in ready if t['id'] in planning.GROUPS]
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
                     (t['id'] in planning.AUTHORS.values() or
                      t.get('kind') == 'review' and t['review_group'] in planning.GROUPS)]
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

        rolling = (stage is planning and any(t['kind']=='review' for t in tasks)
                   and remaining>len(tasks))
        spec_tasks = set()
        for task, record, error in agent_runner.execute_parallel(self, tasks, refill if rolling else None):
            try:
                if error is not None:
                    raise a.HarnessError(error)
                if stage in (planning,collaboration) and task.get('outcome')=='BLOCKED':
                    reason=record['packet']['notes'] or '本轮方案未完成'
                    if reason.lstrip().startswith('SPEC'):
                        spec_tasks.add(task['id'])
                    failures[task['id']]=reason
                    continue
                stage.finish_agent(self, task, record)
            except (a.HarnessError, OSError, ValueError) as exc:
                if task['kind'] == 'review' or stage in (planning,collaboration,adaptive):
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
                category = ('infinity' if stage is adaptive else 'execution' if stage is collaboration else
                            'plan_execution' if any(k in planning.AUTHORS.values() for k in failures)
                            else 'review_execution')
            reason = '；'.join(key+' '+error for key, error in failures.items())
            self.wait(self.state['tasks'][owner],reason,category,failures=failures)
        return dispatched

    def run(self, max_steps=1, *, until_stage=None, flow=None):
        if self.state and self.state.get('unit_context') and not self.owner:
            raise a.HarnessError('子线由父级 hierarchical 调度，请在父 Block 操作')
        self.start(flow=flow)
        if self.state['status'] in ('PAUSED', 'NEEDS_HUMAN', 'COMPLETE'):
            return self.summary()
        entry = self.program.nodes['input'][0]
        delivery = self.program.nodes['delivery'][-1]
        if (self.state['tasks'].keys() != self.program.tasks.keys() or
                any(self.state['tasks'][k]['deps'] != t['deps'] for k, t in self.program.tasks.items())):
            self.wait(self.state['tasks'][entry], '任务定义已变化，需用 resume --accept-changes 重新固定基线并评审', 'changed')
            return self.summary()
        remaining = min(max_steps, self.state['baseline']['configs']['workflow']['max_auto_steps'])
        stop_at = self.program.stop_at(until_stage) if until_stage else None
        agent_runner.check_review_models(self.state['baseline']['configs'], self.flow,
                                          paired_reviews=self.program.paired_reviews and self.agent_backend is None)
        while remaining > 0:
            if stop_at and self.state['tasks'][stop_at]['status'] == 'DONE':
                break
            if (self.block/'state/pause-request.json').exists():
                self.state['status'] = 'PAUSED'
                self.save('paused')
                break
            tasks = self.next_batch(remaining)
            if not tasks:
                # 优先停在已注册的结果裁决节点。缺少该节点时仍可从入口诊断。
                decision = next((self.program.nodes[name][-1] for name in ('resolve', 'result_review')
                                 if name in self.program.nodes), entry)
                self.wait(self.state['tasks'][decision], '无可执行任务，依赖或检查点不完整', 'scheduler')
                break
            task = tasks[0]
            # 交付节点自行核对冻结的证据，并将缺失或变化记录到验收报告。
            if task['id'] != delivery:
                try:
                    self.check_versions()
                except a.NeedsHuman as exc:
                    self.wait(self.state['tasks'][entry], str(exc), 'changed')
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
                if stage is collaboration:
                    self.wait(member if member['id'] in stage.WAIT_POINTS else self.state['tasks'][stage.SYNC],
                              str(exc),'execution')
                elif member['id'] in self.program.loop_heads:
                    # 实现前的批准失效由其直接上游处理，不能跟着 CLI 的可配置停点走。
                    approval, = self.program.tasks[member['id']]['deps']
                    self.wait(self.state['tasks'][approval], str(exc), 'plan_execution')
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
