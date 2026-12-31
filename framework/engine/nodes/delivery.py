"""只读冻结成果、检查、报告、打包，随后正常结束。

检查缺口不引发新的回环或人工等待；流程 COMPLETE 与验收 PASS 是两个字段。
报告必须保留实际缺口，不因理论上应已在 3.5 拦截而掩盖交付错误。
"""
import copy
import json
from capabilities import VERSION, artifacts as a
from capabilities.review import collab_audit
from capabilities.eda import eda_runner
from . import task


def definitions():
    return [task('4','acceptance','scheduler','',['3.5'],[],[], '核对批准的冻结成果，报告并交付；保留遗留问题后正常结束。')]


def finish(ctx,item,extra=None):
    frozen=ctx.state.get('approved_snapshot')
    problems=list(extra or [])
    if not frozen:
        problems.append('missing_approved_snapshot')
        frozen={'artifacts':{},'baseline_hash':ctx.state['baseline']['hash']}
    if frozen.get('additional_seeds',{}) != ctx.state.get('additional_seeds',{}):
        problems.append('seed_scope_changed')
    if frozen.get('hash') != a.digest({k:v for k,v in frozen.items() if k!='hash'}):
        problems.append('snapshot_checksum_changed')
    expected=copy.deepcopy(ctx.state)
    expected['artifacts']=frozen['artifacts']
    try:
        ctx.program.handoffs.verify(ctx, item['id'], state=expected)
    except a.HarnessError as exc:
        problems.append(str(exc))
    try:
        gate=eda_runner.acceptance_gate(ctx.block,expected)
    except (a.HarnessError,OSError,ValueError) as exc:
        gate={'passed':False,'failures':[str(exc)],'measures':{}}
    if ctx.program.collaborative:
        if ctx.program.paired_reviews:
            from . import paired, assurance, repair
            try:
                for author in repair.AUTHORS:
                    repair.verify(ctx, expected, author)
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError) as exc:
                problems.append('invalid_author_revision:' + str(exc))
            try:
                gate.setdefault('assurance', {})['paired_reviews'] = {
                    phase: paired.require_pass(ctx, expected, phase) for phase in (('exit',) if ctx.program.direct else ('plan', 'exit'))}
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError) as exc:
                problems.append('invalid_paired_review:' + str(exc))
            try:
                gate.setdefault('assurance', {})['scenarios_and_mutations'] = assurance.current(ctx, expected)
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError) as exc:
                problems.append('invalid_scenario_or_mutation:' + str(exc))
        try:
            audit = collab_audit.current(ctx.block, expected)
            if ctx.program.subflow:
                from capabilities.verification import hierarchy_integration as integration
                integration.verify(ctx.block, expected)
                gate.setdefault('assurance', {})['hierarchy'] = integration.read(ctx.block, expected['artifacts'], integration.PROOFS)
            if audit['verdict'] != 'PASS':
                problems.append('spec_audit_failed')
            else:
                gate.setdefault('assurance', {})['spec_audit'] = {
                    'verdict': 'PASS', 'points': len(audit['points']),
                    'suggestions': sum(bool(p.get('suggestion')) for p in audit['points']),
                    'sha256': frozen['artifacts'][collab_audit.REPORT]['sha256']}
        except (a.HarnessError, OSError, ValueError, KeyError, TypeError) as exc:
            problems.append('invalid_spec_audit:' + str(exc))
    try:
        ctx.check_versions()
    except (a.HarnessError,OSError,ValueError) as exc:
        problems.append(str(exc))
    # Hash both the content store and the human-visible current view. Never
    # silently replace changed files and then claim delivery consistency passed.
    store=a.Store(ctx.block)
    available={}
    for name,entry in frozen['artifacts'].items():
        try:
            raw=store.get(entry['sha256'])
            available[name]=raw
            current=a.artifact_path(ctx.run_dir,name)
            if not current.is_file() or a.digest(current.read_bytes())!=entry['sha256']:
                problems.append('current_view_mismatch:'+name)
        except (a.HarnessError,OSError) as exc:
            problems.append('missing_or_corrupt:'+name+':'+str(exc))
    gate['failures']=sorted(set(gate['failures']+problems))
    gate['passed']=not gate['failures']
    delivery=ctx.block/'delivery'/ctx.state['run_id']
    if ctx.state.get('unit_context'):
        delivery = delivery / ('r%d' % ctx.state['unit_context']['revision'])
    delivery.mkdir(parents=True,exist_ok=True)
    try:
        spec=json.loads(available.get('contracts/acceptance.json',b'{}'))
    except (ValueError,TypeError):
        spec={}
        gate['failures'].append('invalid_acceptance_matrix')
        gate['passed']=False
    identity = {'workflow_id': ctx.workflow_id} if ctx.program.adaptive or ctx.program.direct else {}
    report_data={**identity,'flow':ctx.flow,'workflow_status':'COMPLETE','acceptance_status':'PASS' if gate['passed'] else 'FAIL',
                 'input_scope':dict(frozen.get('input_scope',ctx.state['baseline']['input_scope'])),
                 'run_id':ctx.state['run_id'],'approved_snapshot':frozen.get('hash'),
                 'failures':gate['failures'],'coverage_results':gate.get('coverage_results',[]),
                 'requirements':spec.get('requirements',[]),'unresolved_issues':[i['id'] for i in ctx.state['issues'].values() if not i['resolved']]}
    if report_data['unresolved_issues']:
        report_data['acceptance_status']='FAIL'
    headings=a.read_json(ctx.framework/'templates/sections.json')['Block验收报告']
    measures=gate.get('measures',{})
    sections={
        '输入范围与验收边界':a.table(['输入类别','状态','验收边界'],
            [[key,status,'纳入本轮验收' if status=='provided' else '未提供；不作该独立来源的验收承诺']
             for key,status in report_data['input_scope'].items()]),
        '输入与工程版本':a.json_block({**identity,'run_id':ctx.state['run_id'],'flow':ctx.flow,'baseline':frozen['baseline_hash'],'snapshot':frozen.get('hash'),'framework':VERSION}),
        '需求与SPEC验收矩阵':a.table(['来源','条款','检查项','结论'],[[r.get('source'),r['id'],', '.join(r['checks']),
                      'PASS' if all(measures.get(c)==100 for c in r['checks']) else '未满足/缺证据'] for r in spec.get('requirements',[])]),
        '代码覆盖率与功能覆盖率':a.json_block(gate.get('coverage_results',[])),
        '必要检查与自检':a.json_block({'checks':spec.get('required_checks',[]),'selftests':spec.get('required_selftests',[]),'actual':measures,
                         'assurance':gate.get('assurance',{}),'additional_seeds':expected.get('additional_seeds',{}),
                         'matrix_results':gate.get('matrix_results',[]),
                         'execution_errors':gate.get('execution_errors',[])}),
        '评审与修复记录':a.json_block({'issues':ctx.state['issues'],'reports':[n for n in available if '评审' in n or '归因报告' in n or '修复记录' in n or '协作与根因分析报告' in n or '独立功能点审查报告' in n]}),
        '遗留问题与例外':a.json_block({'failures':gate['failures'],'unresolved_issues':report_data['unresolved_issues']})}

    sections['最终结论']='流程正常结束；验收结论：'+report_data['acceptance_status']+'。遗留问题见上述记录，不在阶段 4 自动回退。'
    sections['交付物与复现入口']='固定工程、配置和证据见本交付目录；replay.json 固定任务、工具及镜像版本。需要原有 EDA 环境与许可证。'
    if ctx.program.adaptive:
        sections['最终结论'] = ('Infinity 已结束，验收结果为 ' + report_data['acceptance_status'] +
                            '。每个配置和种子的代码覆盖率和功能覆盖率均须达到 100%。实际路径见同目录 infinity-route.json。')
    report=a.render('Block验收报告',sections)
    ctx.artifact('docs/Block验收报告.md',report,item)
    a.atomic_write(delivery/'Block验收报告.md',report)
    for name,raw in available.items():
        a.atomic_write(a.artifact_path(delivery,name),raw)
    if 'witnesses' in gate:
        a.write_json(delivery/'witnesses.json',gate['witnesses'])
    if ctx.program.adaptive:
        # Route and advisory decisions accompany the separate acceptance verdict.
        from engine import infinity
        route = copy.deepcopy(ctx.state['infinity'])
        final = route['stages'][-1]
        final.update(status='DONE' if report_data['acceptance_status'] == 'PASS' else 'FAILED', end=a.now())
        final['evidence'] = dict(acceptance=report_data['acceptance_status'])
        for member in final['members']:
            if member['task'] == item['id'] and member['attempt'] == item['attempt']:
                member.update(status='DONE', end=final['end'])
        a.write_json(delivery/'infinity-route.json', dict(route, workflow_id=ctx.workflow_id,
                     policy=infinity.POLICY, run_id=ctx.state['run_id'], approved_snapshot=frozen.get('hash')))
    cfg=ctx.state['baseline']['configs']
    a.write_json(delivery/'replay.json',{**identity,'framework_version':VERSION,'run_id':ctx.state['run_id'],'flow':ctx.flow,
                  'tools':cfg['tools'],'approved_snapshot':frozen.get('hash'),
                  'instructions':'使用相同镜像、适配器、工程快照与 job.json 重放；重放结果属于新运行，不改本交付结论。'})
    a.validate(report_data,a.read_json(ctx.framework/'schemas/acceptance.schema.json')['anyOf'][1])
    a.write_json(delivery/'acceptance.json',report_data)
    files={str(p.relative_to(delivery)):a.digest(p.read_bytes()) for p in sorted(delivery.rglob('*')) if p.is_file() and p.name!='manifest.json'}
    a.write_json(delivery/'manifest.json',{**identity,'run_id':ctx.state['run_id'],'flow':ctx.flow,
                  'files':files,'approved_snapshot':frozen.get('hash')})
    ctx.state['acceptance']=report_data
    ctx.complete(item)
    ctx.state['status']='COMPLETE'
    ctx.decision_record(item,{'action':'complete','verdict':report_data['acceptance_status'],
                             'reason':'交付检查完成，报告已记录结论和遗留问题；流程正常结束'})


def execute(ctx, item, remaining=1):
    finish(ctx,item)


def on_error(ctx,item,reason):
    # If output storage itself cannot be written, propagate the I/O error to CLI:
    # no fabricated COMPLETE can substitute for an actually saved report.
    finish(ctx,item,['delivery_exception:'+reason])
