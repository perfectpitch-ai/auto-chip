#!/usr/bin/env python3
"""Block Harness 命令行入口。

所有写状态命令持有 Block 锁；status 只读，pause 通过请求文件在任务边界生效。
此入口没有 mock 后门；测试注入仅由 unittest 直接调用内部类。
"""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys

from capabilities import VERSION
from capabilities.artifacts import clean, inventory, input_scope, read_inputs, read_input_images
from capabilities.artifacts import HarnessError, NeedsHuman, configs, lock, now, read_json, write_json
from capabilities.agents import agent_runner
from capabilities.eda import eda_runner
from capabilities import scope
from engine import driver
from engine.controller import CLI_PROFILES, Controller
from engine.recipes import ids, profile

FRAMEWORK=Path(__file__).resolve().parent


def doctor(block, flow=None):
    cfg=configs(block, framework=FRAMEWORK)
    problems=[]
    controller=Controller(block, FRAMEWORK)
    workflow_id=controller.selected_flow(flow, cfg)
    flow=profile(workflow_id, FRAMEWORK)
    program=controller._compile(workflow_id, cfg)
    try:
        agent_runner.check_review_models(cfg, flow, paired_reviews=program.paired_reviews)
    except HarnessError as exc:
        problems.append(str(exc))
    problems += ['Agent: '+x for x in agent_runner.preflight(cfg['agents'],agent=True,block=block,
                                                           check_reviewers=flow=='classic')]
    problems += ['EDA: '+x for x in eda_runner.preflight(cfg['tools'])]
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
            'handoffs':program.handoffs.rules,'problems':problems,'storage':inventory(block),'input_scope':scope,'ignored_unconfigured_files':ignored,
            'note':'doctor 仅检查配置与依赖；部署后还需 isolation-probe 和真实 Block 端到端验收。'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version=VERSION)
    workflows=ids(FRAMEWORK)
    sub=parser.add_subparsers(dest='command',required=True)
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
            command.add_argument('--until-stage',choices=['1','2'],help='1 在输入通过时返回，2 在 hierarchical 子线全部通过、collab 双方 Ready、dual 对齐或 classic 终检后返回')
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
    except (HarnessError,OSError,ValueError) as exc:
        print(json.dumps({'error':str(exc),'status':'NEEDS_HUMAN' if isinstance(exc,NeedsHuman) else 'ERROR'},ensure_ascii=False),file=sys.stderr)
        return 2 if isinstance(exc,NeedsHuman) else 1


if __name__=='__main__':
    sys.exit(main())
