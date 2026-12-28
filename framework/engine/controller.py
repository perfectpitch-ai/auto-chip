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

from . import driver, infinity
from .authorization import check_workspace
from capabilities import VERSION, artifacts as a
from capabilities.agents import agent_runner
from capabilities.review import plan_history
from . import plan_recovery
from .recipes import profile, select_flow
from .scheduler import Workflow
from .scheduler import FLOWS, DEFAULT_FLOW, definitions  # 保留原有 Python 调用入口
from engine.nodes import verification, collaboration, hierarchical, paired
from .state import RunState
from .executor import Executor

CLI_PROFILES = {'ppaibb-gpt': 'cli.ppaibb-gpt.yaml.example',
                'ppaibb-gemini': 'cli.ppaibb-gemini.yaml.example'}


def _initialize_cli(block, framework, profile):
    """只创建新模板。保留预置凭据，显式选择模板时遇到冲突就中止。"""
    if profile is not None and profile not in CLI_PROFILES:
        raise a.HarnessError('未知的 CLI 配置模板')
    template = CLI_PROFILES.get(profile, 'cli.yaml.example')
    from capabilities.config_yaml import config_path, dumps
    data = a.read_config(framework / 'config' / template)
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
            # Optional packages have per-project pins. Removing an unused one
            # must not change unrelated runs.
            and p.relative_to(root).parts[0] not in ('base', 'extensions')}


def framework_hash(framework):
    """程序、角色、Schema 和模板均参与版本；缓存与产物不参与。"""
    return a.digest(framework_files(framework))


class Controller(RunState, Executor):
    authorize_workspace = staticmethod(check_workspace)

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
        if self.state:
            unit = self.state.get('unit_context')
            if unit is not None or owner:
                self._check_unit(unit, self.workflow_id)
            if self.flow not in FLOWS:
                raise a.HarnessError('此检查点属于已停用的流程，请使用原发布版本查看或续跑')
            baseline = self.state['baseline']
            if (self.flow != baseline.get('flow', 'classic')
                    or self.workflow_id != baseline.get('workflow_id', self.flow)):
                raise a.HarnessError('工作流名称或执行策略与运行基线不一致')
            if self.flow == 'hierarchical' and 'default_flow' not in self.state.get('hierarchy', {}):
                raise a.HarnessError('旧版分层检查点缺少子流程绑定，请用原发布版本续跑')
        self.program = self._compile(self.workflow_id, self.state['baseline']['configs']) if self.state else None
        if self.state:
            infinity.restore(self.program, self.state, self.block)
        if self.state and driver.needs_projection(self.block, self.owner, self.state):
            self._publish_checkpoint()
        if self.state and not self.state.get('wait') and self.state['status'] != 'COMPLETE':
            unresolved = driver.unresolved(self.block, self.owner, self.state)
            if unresolved:
                first = self.state['tasks'][next(iter(unresolved))]
                self.wait(first, '、'.join(unresolved.values())+'。核对原作业已结束后用 --retry 和 --resolution 重试',
                          'job_unknown', failures=unresolved)

    def _check_unit(self, unit, workflow_id):
        if not self.owner:
            raise a.HarnessError('子线由父 Block 管理，请从父级操作')
        if (not isinstance(unit, dict) or type(unit.get('epoch')) is not int
                or unit['epoch'] < 0 or unit.get('flow') != workflow_id):
            raise a.HarnessError('子模块未绑定父运行或工作流')
        expected = (Path(self.owner).resolve() / 'units' / a.identifier(unit.get('parent'))
                    / ('e%d' % unit['epoch']) / a.identifier(unit.get('id')))
        if self.block != expected:
            raise a.HarnessError('子模块目录与父级登记不一致')

    def _compile(self, workflow_id, cfg):
        if self.state and profile(workflow_id, self.framework) != self.flow:
            raise a.HarnessError('工作流执行策略与运行基线不一致')
        config = cfg['workflow']
        program = Workflow(workflow_id, config.get('sequence'), framework=self.framework, handoffs=config.get('handoffs'),
                           paired_reviews=config.get('paired_reviews', True))
        if config.get('unit_flows') and not program.subflow:
            raise a.HarnessError('unit_flows 仅适用于 hierarchical 分层工作流')
        if config.get('required_scenarios') and not program.paired_reviews:
            raise a.HarnessError('所选工作流不能关闭 required_scenarios 要求的独立评审')
        return program

    @property
    def flow(self):
        # 引入流程选择前的检查点始终属于原四阶段流程。
        return self.state.get('flow', 'classic')

    @property
    def workflow_id(self):
        """YAML 名称锁定本次编排，flow 保留旧版执行策略和角色权限语义。"""
        return self.state.get('workflow_id', self.flow)

    def initialize(self, block_id, assured=False, *, cli_profile=None, flow=None):
        if self.state or (self.block/'config/project.yaml').exists():
            raise a.HarnessError('已有 Block，禁止覆盖初始化')
        a.identifier(block_id)
        workflow_id = select_flow(flow, assured=assured, framework=self.framework)
        # 先检查模板和 YAML 依赖，避免缺包时留下无法再次初始化的半个 Block。
        templates = {p.name: a.read_config(p) for p in (self.framework/'config').glob('*.yaml')}
        self._compile(workflow_id, {'workflow': templates['workflow.yaml']})
        self.block.mkdir(parents=True, exist_ok=True)
        self.block.chmod(0o700)
        _initialize_cli(self.block, self.framework, cli_profile)
        for name, value in templates.items():
            if name == 'workflow.yaml':
                value['flow'] = workflow_id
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
        return {'block_id': block_id, 'path': str(self.block), 'flow': profile(workflow_id, self.framework),
                'workflow_id': workflow_id, 'status': 'INITIALIZED_NOT_READY'}

    def selected_flow(self, flow=None, cfg=None):
        if self.state:
            if flow is not None and flow != self.workflow_id:
                raise a.HarnessError('当前运行已固定为 '+self.workflow_id+'，切换流程请使用新的 Block 目录')
            return self.workflow_id
        cfg = cfg or a.configs(self.block, owner=self.owner, framework=self.framework)
        return select_flow(flow if flow is not None else cfg['workflow'].get('flow'),
                           assured=cfg['project'].get('assurance', {}).get('multi_model'), framework=self.framework)

    def start(self, *, flow=None, unit_context=None):
        cfg = None if self.state else a.configs(self.block, owner=self.owner, framework=self.framework)
        workflow_id = self.selected_flow(flow, cfg)
        if self.state:
            return
        if unit_context is not None or self.owner:
            self._check_unit(unit_context, workflow_id)
        flow = profile(workflow_id, self.framework)
        agent_runner.check_review_models(cfg, flow)
        self.program = self._compile(workflow_id, cfg)
        if cfg['project']['framework_version'] != VERSION:
            raise a.HarnessError('Block 固定的框架版本不匹配')
        baseline = a.snapshot(self.block, cfg, flow=flow, workflow_id=workflow_id)
        baseline['framework_hash'] = framework_hash(self.framework)
        self.state = dict(version=VERSION, run_id='run-'+uuid.uuid4().hex[:16],
                          status='READY', epoch=0, baseline=baseline, flow=flow, workflow_id=workflow_id,
                          tasks=deepcopy(self.program.tasks),
                          artifacts={}, issues={}, sessions={}, decisions=[], review_cycles={},
                          review_snapshots={}, events=[], wait=None, approved_snapshot=None,
                          counters={'agent_calls': 0, 'steps': 0, 'sequence': 0})
        if unit_context is not None:
            self.state['unit_context'] = deepcopy(unit_context)
        if self.program.collaborative:
            self.state['collab'] = collaboration.initial()
        if self.program.subflow:
            self.state['hierarchy'] = hierarchical.initial(self.program.subflow)
        if self.program.adaptive:
            infinity.initialize(self)
        self.save_config()
        self.save('run_started')

    def check_versions(self):
        try:
            cfg = a.configs(self.block, owner=self.owner, framework=self.framework)
            latest = a.snapshot(self.block, cfg, flow=self.state.get('flow'), workflow_id=self.state.get('workflow_id'))
        except (a.HarnessError, OSError, ValueError) as exc:
            # 已运行后文档丢失/配置失效也属于输入阻塞，保留状态交阶段 1 人工处理。
            raise a.NeedsHuman('已配置输入或配置不可用：' + str(exc)) from exc
        if latest['hash'] != self.state['baseline']['hash'] or framework_hash(self.framework) != self.state['baseline']['framework_hash']:
            raise a.NeedsHuman('输入、配置或框架发生变化；修改原文后使用 resume --accept-changes 固定新版本并重查')

    def resume(self, resolution=None, accept_changes=False, retry=False, route=None,
               issue_id=None, extra_repairs=0, manual_feedback=None, unit=None, *, upgrade_reviews_from=None):
        if not self.state:
            raise a.HarnessError('还没有运行状态')
        if (self.state.get('wait') or {}).get('category') == 'review_limit':
            raise a.HarnessError('评审轮次已达上限，本次运行已停止。请核对人工介入说明，处理后在新 Block 评审。')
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
        cfg = a.configs(self.block, owner=self.owner, framework=self.framework)
        select_flow(self.workflow_id, assured=cfg['project'].get('assurance', {}).get('multi_model'),
                    framework=self.framework)
        if cfg['workflow'].get('flow') != self.state['baseline']['configs']['workflow'].get('flow'):
            raise a.HarnessError('运行中不可修改 workflow.flow，请恢复原配置或使用新的 Block 目录')
        latest = a.snapshot(self.block, cfg, flow=self.flow, workflow_id=self.workflow_id)
        changed = latest['hash'] != self.state['baseline']['hash'] or framework_hash(self.framework) != self.state['baseline']['framework_hash']
        wait = self.state.get('wait') or {}
        if self.program.adaptive and not changed:
            if wait.get('task_id', '').startswith(infinity.PREFIX) and not retry:
                raise a.HarnessError('请记录处理意见后用 --retry 重新派发当前 Infinity 席位')
            if route and any(t['id'].startswith(infinity.PREFIX) and t['status'] in ('RUNNING', 'PENDING', 'WAITING')
                             for t in self.state['tasks'].values()):
                raise a.HarnessError('Infinity 当前委托尚未结束，不能跳过该席位改变路由')
        retry_criteria = wait.get('task_id') == '2.criteria' and retry and not route
        if wait.get('category') == 'spec':
            if changed and all(latest.get(k) == self.state['baseline'].get(k) for k in ('inputs','input_images')):
                raise a.HarnessError('仅更改配置不能替代对 SPEC 问题的决策')
            if not changed and wait.get('task_id') == '2.criteria' and not retry_criteria:
                raise a.HarnessError('场景定义被原文问题阻塞，请修改输入并 --accept-changes，或明确保留原要求并 --retry')
            if not changed and not retry_criteria and route not in ('replan-design','replan-verification','replan-both'):
                raise a.HarnessError('需更新原始输入并 --accept-changes，或明确维持原要求并用 --route replan-design、replan-verification 或 replan-both 返修')
        if changed or retry or route:
            verification.require_quiet(self)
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
            from maintenance.review_upgrade import resume
            resume(self, upgrade_reviews_from, latest, resolution)
        elif changed:
            if not accept_changes:
                raise a.HarnessError('输入/配置/框架已变化，需要 --accept-changes')
            if any(not p['resolved'] and ('target' not in p or 'group' not in p)
                   for p in self.state['issues'].values()):
                raise a.NeedsHuman('旧版未决问题缺少逐项复核信息，请保留原运行并在新 Block 重新执行')
            if self.program.collaborative:
                collaboration.review_policy.check_new_round(self, cfg['workflow'].get('max_review_rounds', 3))
            program = self._compile(self.workflow_id, cfg)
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
                collaboration.rebase(self.state, old_baseline)
                if self.program.subflow:
                    self.state['hierarchy'] = hierarchical.initial(self.program.subflow)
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
        elif retry_criteria and wait['category'] == 'spec':
            self.invalidate(['2.criteria'], retry=True)
            self.artifact('feedback/input-clarification.json', a.canonical(dict(resolution=resolution)))
        elif route and self.program.collaborative:
            collaboration.resume_route(self,route,resolution)
        elif (self.program.collaborative and retry and self.state.get('wait')
              and self.state['wait']['task_id'] == '3.5' and self.state['wait']['category'] == 'execution'):
            collaboration.resume_route(self, 'retest', resolution)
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
                for key in others:
                    if key.startswith(infinity.PREFIX):
                        target = self.state['tasks'][key]
                        self.artifact('infinity/clarifications/' + a.task_key(target) + '.json',
                                      a.canonical(dict(resolution=resolution)))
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
                result['workflow_id'] = self.selected_flow()
                result['flow'] = profile(result['workflow_id'], self.framework)
            return result
        return {**({'hierarchy':hierarchical.summary(self.state)} if self.program.subflow else {}),
                **(paired.summary(self) if self.program.paired_reviews else {}),
                **({'infinity': self.state['infinity']} if self.program.adaptive else {}),
                'block':str(self.block), 'run_id':self.state['run_id'], 'flow':self.flow,
                'workflow_id':self.workflow_id, 'status':self.state['status'],
                'phases': self.phase_status(),
                'tasks':{k:v['status'] for k,v in self.state['tasks'].items()}, 'wait':self.state['wait'],
                'issues':self.state['issues'], 'counters':self.state['counters'],
                'acceptance':self.state.get('acceptance'), 'reports':str(self.run_dir/'documents')}
