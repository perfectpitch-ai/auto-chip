#!/usr/bin/env python3
"""Optional, independent VCS checks for a frozen Block. Does not update its acceptance."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from adapters import vcs_adapter
from capabilities import artifacts as a
from capabilities.eda import eda_runner


def frozen(block):
    block = Path(block).resolve()
    if (block/'DEMO_ONLY.txt').exists():
        raise a.HarnessError('演示工程不参与真实评估')
    state = a.read_json(a.safe_file(block,'state/state.json'))
    approved = state['approved_snapshot']
    receipt = state.get('acceptance') or {}
    if (state['status']!='COMPLETE' or receipt.get('acceptance_status')!='PASS'
            or receipt.get('workflow_status')!='COMPLETE' or receipt.get('run_id')!=state['run_id']
            or receipt.get('flow')!=state.get('flow','classic')
            or not approved or a.digest({k:v for k,v in approved.items() if k!='hash'})!=approved['hash']
            or approved['baseline_hash']!=state['baseline']['hash']
            or approved['hash']!=state['acceptance']['approved_snapshot']
            or approved['run_id']!=state['run_id']):
        raise a.HarnessError('评估只接收已冻结的完整 PASS 工程')
    base=state['baseline']
    current = a.safe_file(block, 'state/base/current.json', must_exist=False)
    if current.exists():
        pointer = a.read_json(current)
        if (pointer.get('run_id') != state['run_id'] or pointer.get('epoch') != state['epoch']
                or pointer.get('baseline_ref') != a.digest(base)):
            raise a.HarnessError('Base 运行入口与检查点不符')
    material={k:v for k,v in base.items() if k not in ('config_hash','hash','framework_hash')}
    if a.digest(material)!=base['hash']:
        raise a.HarnessError('基线摘要不符')
    store=a.Store(block)
    files={name:store.get(info['sha256']) for name,info in approved['artifacts'].items()
           if name.startswith('engineering/') or name in ('contracts/acceptance.json','contracts/observation.json')}
    # A single project keeps its own TB. A cross-pair needs a shared sampling contract.
    semantics = None
    if 'contracts/observation.json' in files:
        events=json.loads(files['contracts/observation.json'])['events']
        if not events:
            raise a.HarnessError('观测事件为空')
        semantics=a.digest(sorted(events,key=lambda row:row['id']))
    elif state.get('flow') not in ('collab', 'hierarchical'):
        raise a.HarnessError('缺少冻结的观测协议')
    cfg=base['configs']['tools']
    if cfg!=a.read_config(a.safe_file(block,'config/tools.yaml')):
        raise a.HarnessError('工具配置已变化，拒绝沿用旧证据')
    return dict(run=state['run_id'],inputs=base['inputs'],images=base.get('input_images',{}),
                digest=approved['hash'],files=files,tools=cfg,semantics=semantics,
                scope=base.get('scope_sha'))


def pair(design,verification):
    if design['run'] != verification['run'] and not (design['semantics'] and verification['semantics']):
        raise a.HarnessError('交叉评估需要明确的观测与采样协议。无协议的 collab 仅支持单工程评估')
    if design['inputs']!=verification['inputs'] or design['images']!=verification['images']:
        raise a.HarnessError('交叉评估要求相同的输入及附图')
    if design['tools']!=verification['tools']:
        raise a.HarnessError('交叉评估须固定工具和环境')
    if any(design[k]!=verification[k] for k in ('semantics','scope')):
        raise a.HarnessError('请先统一观测接口、采样语义和必验范围')
    take=lambda m,role:{k:v for k,v in m['files'].items() if k.startswith('engineering/'+role+'/')}
    return {**take(design,'design'),**take(verification,'verification')}


def mutate(files, spec, case):
    key='engineering/design/'+case['file']
    if key not in files or not key.endswith(('.v','.sv')) or not case['before'] or case['before']==case['after']:
        raise a.HarnessError('需要有效 RTL 变异位置')
    rules={r['id']:r['checks'] for r in spec['requirements']}
    if case['checker'] not in rules.get(case['requirement_id'],[]):
        raise a.HarnessError('变异目标必须绑定对应条款与检查器')
    raw=files[key].decode()
    if raw.count(case['before'])!=1:
        raise a.HarnessError('变异位置缺失或不唯一')
    return {**files,key:raw.replace(case['before'],case['after'],1).encode()}


# Only run inside the EDA sandbox. Log samples are bounded even for a very noisy mutant.
_WORKER = r"""
import re, subprocess, sys
top,seed,config,*sources=sys.argv[1:]
with open("compile.log","wb") as f:
    status=subprocess.call(["vcs","-full64","-sverilog","-top",top,"-o","simv",*sources],
                            stdout=f,stderr=subprocess.STDOUT)
if status:
    sys.exit(2)
cmd=["./simv","+HARNESS_MODE=simulate","+ntb_random_seed="+seed,
     "+HARNESS_CONFIG="+config,"+HARNESS_SEED="+seed]
proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
with open("simulate.log","wb") as f:
    for line in proc.stdout:
        if line.lstrip().startswith(b"HARNESS_") or re.match(rb"__DIAGNOSTIC__",line,re.I):
            if len(line)>8192 or f.tell()+len(line)>1048576: proc.kill(); sys.exit(3)
            f.write(line)
sys.exit(proc.wait())
""".replace("__DIAGNOSTIC__", vcs_adapter.DIAGNOSTIC.pattern)


def classify(log, checks, expected=None, profile=None):
    lines = log.splitlines()
    events = [line.strip() for line in lines if line.strip().startswith('HARNESS_')]
    if (any(vcs_adapter.DIAGNOSTIC.match(line) for line in lines)
            or not events or events.pop() != 'HARNESS_DONE simulate'):
        return 'INCONCLUSIVE', []
    try:
        rows = vcs_adapter.check_events(events, checks, profile)
    except vcs_adapter.Failure:
        return 'INCONCLUSIVE', []
    failures=sorted(name for name,status in rows.items() if status=='FAIL')
    if expected:
        if expected in failures:
            return 'DETECTED',failures
        return ('WRONG_CHECKER' if failures else 'SURVIVED'),failures
    return ('DISAGREEMENT' if failures else 'PASS'),failures


def trial(site,design,verification,case=None):
    files=pair(design,verification)
    spec=json.loads(verification['files']['contracts/acceptance.json'])
    if case:
        files=mutate(files,spec,case)
    work=site/'work'
    job=site/'job'
    work.mkdir(parents=True)
    job.mkdir()
    for path,raw in files.items():
        a.atomic_write(a.safe_file(site/'copy',path,must_exist=False),raw)
    config,sources,signature=vcs_adapter.project(site/'copy',job)
    seed=config.get('seed',1)
    conf=config.get('config','default')
    profile=None
    if 'regression_matrix' in spec:
        seeds = next((r['seeds'] for r in spec['regression_matrix'] if r['config']==conf), None)
        if not seeds:
            raise a.HarnessError('回归矩阵缺少默认配置的种子')
        seed = seeds[0]
        profile = dict(config=conf, seed=seed)
    cmd=['python3','-c',_WORKER,config['top'],str(seed),conf]+['/job/'+p for p in sources]
    result=eda_runner.execute(design['tools'],site/'runner.json',[(job,'/job',True),(work,'/work',False)],cmd,300)
    data=dict(design=design['run'],verification=verification['run'],signature=signature,seed=seed,
              config=conf,slurm_id=result.get('slurm_id'),exit_code=result.get('exit_code'),
              status='INCONCLUSIVE',failed_checks=[])
    if case:
        data.update(mutation=case['id'],expected=case['checker'],requirement_id=case['requirement_id'],
                    mutation_hash=a.digest(case))
    if result.get('exit_code')==0:
        raw=a.safe_file(work,'simulate.log').read_bytes()
        data['log_sha256']=a.digest(raw)
        data['status'],data['failed_checks']=classify(raw.decode(errors='replace'),spec['required_checks'],
                                                       case['checker'] if case else None, profile)
        if profile and data['status'] != 'INCONCLUSIVE':
            data['stimulus_sha256'] = profile['stimulus_sha256']
    return data


def run(snapshots,mutations,folder):
    if len(snapshots) not in (1,3) or any(len({s[k] for s in snapshots})!=len(snapshots) for k in ('run','digest')):
        raise a.HarnessError('提供一份基准或三份独立生成的工程，不允许重复运行编号或冻结快照')
    if len({c['id'] for c in mutations})!=len(mutations):
        raise a.HarnessError('变异编号重复')
    base=snapshots[0]
    for snap in snapshots:
        pair(base,snap)
    variants=set()
    for case in mutations:
        a.identifier(case['id'])
        if 'equivalent_reason' in case and (not isinstance(case['equivalent_reason'],str)
                or not case['equivalent_reason'].strip()):
            raise a.HarnessError('标为等价时需要说明理由')
        changed=mutate(pair(base,base),json.loads(base['files']['contracts/acceptance.json']),case)
        key='engineering/design/'+case['file']
        config=json.loads(base['files']['engineering/verification/vcs.json'])
        sources=vcs_adapter.expand_design(config,base['files'])['sources']
        if case['file'] and 'design/'+case['file'] not in sources:
            raise a.HarnessError('变异目标未进入 VCS 文件清单')
        signature=(key,a.digest(changed[key]))
        if signature in variants:
            raise a.HarnessError('不同编号生成了同一个变异副本')
        variants.add(signature)
    problems=eda_runner.preflight(base['tools'])
    if problems:
        raise a.HarnessError(' / '.join(problems))
    report={'assessment_only':True,'inputs':base['inputs'],'frozen':[s['digest'] for s in snapshots],
            'scope':base['scope'],'semantics':base['semantics'],
            'mode':'cross' if len(snapshots)==3 else 'single','pairs':[],'mutations':[]}
    def save():
        a.write_json(folder/'report.json',report)
    for i,d in enumerate(snapshots):
        for j,v in enumerate(snapshots):
            row=trial(folder/('rtl%d-tb%d'%(i+1,j+1)),d,v)
            report['pairs'].append(row)
            save()
    if mutations and report['pairs'][0]['status']!='PASS':
        raise a.HarnessError('未通过未变异的对照组，停止变异测试')
    for n,case in enumerate(mutations,1):
        if 'equivalent_reason' in case:
            row=dict(status='EQUIVALENT',design=base['run'],verification=base['run'],
                     reason=case['equivalent_reason'],mutation=case['id'],
                     expected=case['checker'],requirement_id=case['requirement_id'],mutation_hash=a.digest(case))
        else:
            row=trial(folder/('mutant-%02d'%n),base,base,case)
        report['mutations'].append(row)
        save()
    rows=report['mutations']
    valid=[x for x in rows if x['status'] in ('DETECTED','SURVIVED','WRONG_CHECKER')]
    report.update(evaluable=len(valid),detected=sum(x['status']=='DETECTED' for x in valid),
                  equivalent=sum(x['status']=='EQUIVALENT' for x in rows),
                  inconclusive=sum(x['status']=='INCONCLUSIVE' for x in rows))
    save()
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--block',type=Path,action='append',required=True)
    parser.add_argument('--mutations',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    os.umask(0o077)
    target=args.out.resolve()
    if any(p.resolve()==target or p.resolve() in target.parents for p in args.block):
        raise a.HarnessError('测试目录必须在原 Block 外部')
    target.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix='assessment-',dir=target))
    print('Results:',folder,flush=True)
    data=run([frozen(e) for e in args.block],a.read_json(args.mutations) if args.mutations else [],folder)
    print(json.dumps(data,ensure_ascii=False,indent=2))
    return int(any(p['status']!='PASS' for p in data['pairs']) or data['inconclusive']>0)


if __name__=='__main__':
    try:
        sys.exit(main())
    except (a.HarnessError,ValueError,KeyError,OSError,TypeError) as exc:
        sys.exit('Benchmark failed: '+str(exc))
