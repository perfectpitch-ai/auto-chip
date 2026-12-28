#!/usr/bin/env python3
"""Block Harness 命令行入口。

所有写状态命令持有 Block 锁；status 只读，pause 通过请求文件在任务边界生效。
此入口没有 mock 后门；测试注入仅由 unittest 直接调用内部类。
"""
import argparse
from contextlib import nullcontext
import json
import sqlite3
from pathlib import Path
import sys

from capabilities import VERSION
from capabilities.artifacts import clean, inventory, input_scope, read_inputs, read_input_images
from capabilities.artifacts import HarnessError, NeedsHuman, configs, lock, now, read_json, write_json
from capabilities.agents import agent_runner
from capabilities.eda import eda_runner
from capabilities import scope, evidence
from engine import driver
from engine.controller import CLI_PROFILES, Controller
from engine.recipes import ids, profile
from engine import cases, strategies
from plugins import catalog

FRAMEWORK=Path(__file__).resolve().parent


def workflows(selected=None):
    from engine.scheduler import Workflow
    from capabilities.workflow_config import UNIT_FLOWS
    from capabilities.methods import cards
    blocks = ids(FRAMEWORK)
    trials = strategies.library(FRAMEWORK)
    extra = cases.ids(FRAMEWORK)
    if selected in blocks:
        flow = Workflow(selected, framework=FRAMEWORK)
        if flow.adaptive:
            from engine.infinity import ROUTES, EXPERTS, POLICY, CONSULT, REVISION
            actions = {key: dict(title=name, tasks=tasks) for key, (name, tasks) in ROUTES.items()}
            actions.update(consult=dict(title=CONSULT, max_experts=6),
                           revise=dict(title=REVISION, tasks=flow.nodes['authors']))
            return dict(mode='run', workflow_id=selected, planner='infinity', phases={},
                        actions=actions,
                        experts=EXPERTS, policy=POLICY, on_failure=flow.on_failure,
                        operations={k: dict(role=v['role'], deps=v['deps'], purpose=v['purpose'])
                                    for k, v in flow.tasks.items()})
        units = {'unit_flows': UNIT_FLOWS, 'default_unit_flow': flow.subflow} if flow.subflow else {}
        return dict(mode='run', workflow_id=selected, phases=flow.phases, repair_from=flow.repair_from, **units,
                    tasks={k: dict(role=v['role'], deps=v['deps'], purpose=v['purpose'])
                           for k, v in flow.tasks.items()})
    if selected:
        doc = cases.recipe(selected, FRAMEWORK)
        pins = {p: catalog.load(p, FRAMEWORK).digest for p in doc.get('plugins', [])}
        return dict(doc, workflow_id=selected, mode='trial' if selected in trials else 'case', pins=pins)
    rows = []
    for name in extra:
        mode = 'trial' if name in trials else 'case'
        try:
            doc = cases.recipe(name, FRAMEWORK)
            for plugin in doc.get('plugins', []):
                catalog.load(plugin, FRAMEWORK)
        except (HarnessError, OSError, ValueError) as exc:
            rows.append(dict(flow=name, mode=mode, problems=[str(exc)]))
            continue
        rows.append(dict(flow=name, mode=mode, question=doc['question'], patterns=doc['patterns'],
                         plugins=doc.get('plugins', []), max_rounds=doc['max_rounds'], problems=[]))
    return dict(run=blocks, cases=rows, methods=cards(FRAMEWORK))


def follow_up(args):
    if args.command == 'evidence':
        block = args.block.resolve()
        if args.rebuild:
            if not (block/'state/state.json').is_file():
                raise HarnessError('没有可索引的运行')
            with lock(block):
                evidence.rebuild(block)
        return evidence.query(block, limit=args.limit, verify=args.verify,
                              **{k: getattr(args, k) for k in evidence.FILTERS})
    if args.command == 'workflows':
        return workflows(args.flow)
    if args.command == 'plugins':
        if args.id:
            bundle = catalog.load(args.id, FRAMEWORK)
            return dict(bundle.describe(), knowledge=bundle.knowledge)
        plugins, problems = [], {}
        for name in catalog.names(FRAMEWORK):
            try:
                plugins.append(catalog.load(name, FRAMEWORK).describe())
            except (HarnessError, OSError, ValueError) as exc:
                problems[name] = str(exc)
        return dict(plugins=plugins, problems=problems)
    if args.command == 'case':
        return cases.advance(args.flow, args.case.resolve(), block=args.block, framework=FRAMEWORK)
    reports, seen = [], set()
    for entry in args.trial:
        name, _, directory = entry.partition('=')
        if not directory or name not in strategies.library(FRAMEWORK):
            raise HarnessError('对比项需要 策略名=运行目录')
        path = Path(directory).resolve()
        if path in seen:
            raise HarnessError('每条对照记录必须使用独立目录')
        seen.add(path)
        reports.append(cases.advance(name, path, framework=FRAMEWORK))
    return strategies.compare(reports)


def doctor(block, flow=None):
    cfg=configs(block, framework=FRAMEWORK)
    problems=[]
    controller=Controller(block, FRAMEWORK)
    workflow_id=controller.selected_flow(flow, cfg)
    flow=profile(workflow_id, FRAMEWORK)
    program=controller._compile(workflow_id, cfg)
    selected_units = {}
    if program.subflow:
        from capabilities.workflow_config import unit_problems
        selected_units.update(cfg['workflow'].get('unit_flows', {}))
        if controller.state:
            selected_units.update({row['id']: row['flow'] for row in controller.state['hierarchy']['units']})
        for name, child_flow in sorted(selected_units.items()):
            problems.extend(f'{name} ({child_flow}) {why}' for why in unit_problems(cfg, child_flow))
    try:
        agent_runner.check_review_models(cfg, flow, paired_reviews=program.paired_reviews)
    except HarnessError as exc:
        problems.append(str(exc))
    problems += ['Agent: '+x for x in agent_runner.preflight(cfg['agents'],agent=True,block=block,
                                                           check_reviewers=flow=='classic' or 'classic' in selected_units.values())]
    problems += ['EDA: '+x for x in eda_runner.preflight(cfg['tools'])]
    if program.adaptive:
        from capabilities.infinity import problems as infinity_problems
        problems += infinity_problems(cfg)
    options=cfg['project'].get('assurance',{})
    if options.get('isolation') or cfg['agents'].get('reviewer_models'):
        try:
            agent_runner.require_probe(block,FRAMEWORK,cfg['agents'])
        except (HarnessError,ValueError,OSError) as exc:
            problems.append('隔离探针待运行 '+str(exc))
    for name in options.get('rtl_checks',[]):
        if not cfg['tools']['tools'].get(name,{}).get('enabled'):
            problems.append('必需的 RTL 检查未启用 '+name)
    for key in ('max_agent_calls','max_storage_bytes'):
        if not isinstance(cfg['project'].get(key),int) or cfg['project'][key]<=0:
            problems.append('未配置正整数资源预算: '+key)
    for name,item in cfg['tools']['tools'].items():
        if item['enabled'] and (not item['command'] or not item['timeout_seconds']):
            problems.append('未配置工具适配入口或时限: '+name)
    try:
        read_inputs(block,cfg)
        read_input_images(block,cfg)
        if options.get('requirements'):
            from capabilities.artifacts import snapshot
            snapshot(block,cfg)
    except (HarnessError,OSError,ValueError) as exc:
        problems.append('原始输入待准备: '+str(exc))
    scope=input_scope(cfg['project'])
    # 未启用文件不进入基线；明确提示，避免用户只拷贝文件却忘记配置路径。
    from capabilities.artifacts import INPUTS
    ignored=[name for key,name in INPUTS.items()
             if scope[key]=='not_provided' and (Path(block)/'inputs'/name).exists()]
    return {'ready':not problems,'version':VERSION,'flow':flow,'workflow_id':workflow_id,
            **({'unit_flows': selected_units} if program.subflow else {}),
            'handoffs':program.handoffs.rules,'problems':problems,'storage':inventory(block),'input_scope':scope,'ignored_unconfigured_files':ignored,
            'note':'doctor 仅检查配置与依赖；部署后还需 isolation-probe 和真实 Block 端到端验收。'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version=VERSION)
    workflows=ids(FRAMEWORK)
    sub=parser.add_subparsers(dest='command',required=True)
    listing = sub.add_parser('workflows', help='列出工作流、策略与方法，或展开单条编排')
    listing.add_argument('--flow')
    plugins = sub.add_parser('plugins', help='发现插件及其版本，不启动工具')
    plugins.add_argument('--id', help='读取指定插件的知识和入口')
    follow = sub.add_parser('case', help='用外部回执推进专项工作流，返回就绪任务及交接合同')
    follow.add_argument('--flow', required=True, help='选择 workflows 列表中的 cases 项，专项结果不签核 Block')
    follow.add_argument('--case', required=True, type=Path, help='含 case.yaml 的独立目录')
    follow.add_argument('--block', type=Path, help='只读引用已冻结的 Block 文件')
    compare = sub.add_parser('compare', help='以相同输入、保留集、判据和插件版本比较协作策略')
    compare.add_argument('--trial', action='append', required=True, metavar='FLOW=DIR')
    index = sub.add_parser('evidence', help='按运行、任务、工具或摘要检索历史，支持校验和重建')
    index.add_argument('--block', required=True, type=Path)
    for key in evidence.FILTERS:
        index.add_argument('--'+key.replace('_','-'), type=int if key in ('epoch','attempt','seed') else str)
    index.add_argument('--verify', action='store_true', help='按 SHA-256 复核命中行所指的原始对象')
    index.add_argument('--rebuild', action='store_true', help='从检查点原子重建派生索引')
    index.add_argument('--limit', type=int, default=50)
    for name in ('init','doctor','status','run','pause','resume','archive','isolation-probe','scope-draft','add-seeds'):
        command=sub.add_parser(name)
        command.add_argument('--block',required=True,type=Path,help='独立 Block 工作区路径')
        if name in ('init', 'run', 'doctor'):
            command.add_argument('--flow',choices=workflows,
                                 help='选择 workflows/ 下的 YAML 文件名，不含扩展名。首次 run 后固定。')
        if name=='init':
            command.add_argument('--name',required=True)
            command.add_argument('--assured',action='store_true',help='启用已确认条款、逐项评审、三模型、实现对照与环境探针')
            command.add_argument('--cli-profile',choices=CLI_PROFILES,help='使用指定的网关与评审模型模板，密钥另填')
        if name=='scope-draft':
            command.add_argument('--format',choices=('yaml','json'),default='yaml',help='人工确认草稿格式，默认 YAML')
        if name=='add-seeds':
            command.add_argument('--config',required=True)
            command.add_argument('--seed',action='append',type=int,required=True,help='可重复给出')
        if name=='run':
            command.add_argument('--max-steps',type=int,default=1,help='最多推进的任务数，默认 1。多步运行按 workflow.max_parallel_agents 并发调度独立角色')
            command.add_argument('--until-stage',choices=['1','2'],help='1 在输入通过时返回，2 在 hierarchical 子模块全部通过、collab/infinity 双方 Ready 或 classic 终检后返回')
        if name=='resume':
            command.add_argument('--unit',help='hierarchical 恢复指定子模块，其余子线保留检查点')
            command.add_argument('--resolution',help='人工处理原因与依据，写入历史')
            command.add_argument('--accept-changes',action='store_true',help='接受新输入/配置/框架版本；保守失效全部相关任务')
            command.add_argument('--upgrade-reviews-from', type=Path, metavar='OLD_FRAMEWORK',
                                 help='仅在独立 collab 方案评审提前暂停且剩余轮次充足时，核对旧框架目录并以新评审程序继续。配合 --route replan-both')
            command.add_argument('--retry',action='store_true',help='创建新尝试；不使用同一个已结束外部作业')
            command.add_argument('--route',choices=['replan-design','replan-verification','replan-both','replan-interface','retest','repair-design','repair-verification'])
            command.add_argument('--issue',help='人工追加轮次所针对的问题 ID')
            command.add_argument('--extra-repairs',type=int,default=0,help='人类明确批准的额外修复次数；保留历史计数')
            command.add_argument('--feedback',type=Path,help='人工指定修复方时可提供严格格式的受控反馈 JSON')
        if name=='isolation-probe':command.add_argument('--target',choices=['agent','eda','both'],default='both')
        if name=='archive':command.add_argument('--apply',action='store_true',help='真正清理已完成运行的 EDA 临时区；默认仅预览')
    args=parser.parse_args(argv)
    try:
        if args.command in ('workflows', 'plugins', 'case', 'compare', 'evidence'):
            result = follow_up(args)
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
            return 2 if result.get('status') == 'NEEDS_HUMAN' else 0
        block=args.block.resolve()
        if args.command=='status':
            result=Controller(block,FRAMEWORK).summary()
        elif args.command=='doctor':
            result=doctor(block, args.flow)
        elif args.command=='scope-draft':
            result=scope.draft(block,configs(block, framework=FRAMEWORK))
            if args.format == 'yaml':
                from capabilities.config_yaml import dumps
                print(dumps(result), end='')
                return 0
        elif args.command=='pause':
            if not (block/'state/state.json').exists():raise HarnessError('没有可暂停的运行')
            write_json(block/'state/pause-request.json',{'requested_at':now()})
            result={'status':'PAUSE_REQUESTED','note':'本批已派发的任务结束并保存后暂停，保留在运行的 EDA 作业。'}
        else:
            mutating = args.command in ('run', 'resume', 'add-seeds')
            with lock(block), driver.scope(block) if mutating else nullcontext():
                scheduler=Controller(block,FRAMEWORK)
                if args.command=='init':result=scheduler.initialize(args.name,args.assured,cli_profile=args.cli_profile,flow=args.flow)
                elif args.command=='add-seeds':
                    from capabilities.eda.seed_extension import schedule
                    result=schedule(scheduler,args.config,args.seed)
                elif args.command=='run':
                    if args.max_steps<1:raise HarnessError('max-steps 必须大于 0')
                    result=scheduler.run(args.max_steps, until_stage=args.until_stage, flow=args.flow)
                elif args.command=='resume':result=scheduler.resume(args.resolution,args.accept_changes,args.retry,args.route,args.issue,args.extra_repairs,read_json(args.feedback) if args.feedback else None,unit=args.unit,upgrade_reviews_from=args.upgrade_reviews_from)
                elif args.command=='archive':
                    if not scheduler.state:raise HarnessError('尚未启动')
                    result=clean(block,scheduler.state,args.apply)
                elif args.command=='isolation-probe':
                    cfg=configs(block, framework=FRAMEWORK)
                    result={}
                    for key,module,config in (('agent',agent_runner,cfg['agents']),('eda',eda_runner,cfg['tools'])):
                        if args.target in (key,'both'):
                            kwargs={'framework':FRAMEWORK} if key=='agent' else {}
                            result[key]=module.probe(config,block/'state/probes'/key,**kwargs)
        if args.command == 'run' and scheduler.agent_backend is None and scheduler.eda_backend is None:
            from feishu_review import after_run
            after_run(result, block)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if result.get('status')=='NEEDS_HUMAN' or result.get('ready') is False:return 2
        return 0
    except driver.Interrupted as exc:
        print(json.dumps({'error':str(exc),'status':'NEEDS_HUMAN'},ensure_ascii=False),file=sys.stderr)
        return 2
    except (HarnessError,OSError,ValueError,sqlite3.Error) as exc:
        print(json.dumps({'error':str(exc),'status':'NEEDS_HUMAN' if isinstance(exc,NeedsHuman) else 'ERROR'},ensure_ascii=False),file=sys.stderr)
        return 2 if isinstance(exc,NeedsHuman) else 1


if __name__=='__main__':
    sys.exit(main())
