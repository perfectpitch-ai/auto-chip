"""分层交付边界。只用通过本地验收的子模块，顶层验证侧看不到其源码或测试。"""
from pathlib import Path
import json
import re

from capabilities import artifacts as a
from capabilities.eda import eda_runner
from capabilities.review import collab_audit
from capabilities.verification import hierarchy_plan, quality

SCENARIOS = 'integration/scenarios.json'
TESTS = 'contracts/integration-tests.json'
ROUTING = 'integration/routing.json'
PROOFS = 'integration/modules.json'
SCHEMAS = Path(__file__).resolve().parents[2] / 'schemas'
RTL = 'engineering/design/'
TB = 'engineering/verification/'
CLASSIC_REPORTS = ('contracts/plan-audit.json', 'docs/设计方案评审报告.md',
                   'docs/验证方案评审报告.md', 'docs/验证结果评分与归因报告.md')


def read(block, entries, name):
    if name not in entries:
        raise a.HarnessError('未提交必需的分层产物 '+name)
    return json.loads(a.Store(block).get(entries[name]['sha256']))


def plan(block, state):
    name = hierarchy_plan.PLAN
    task = state['tasks']['2.split']
    entry = a.require_artifact(state, name)
    if (task['record']['artifacts'].get(name) != entry or task['attempt'] != entry['attempt']
            or task['record']['packet']['basis_hash'] != a.task_basis(state, task)
            or a.read_json(a.task_directory(block, state, task)/'submission.json') != task['record']):
        raise a.HarnessError('模块清单未绑定当前拆分任务')
    value = read(block, state['artifacts'], name)
    hierarchy_plan.validate(block, state, value)
    return value


def _hdl(block, entries, prefix):
    store = a.Store(block)
    raw = '\n'.join(store.get(e['sha256']).decode() for name, e in entries.items()
                    if name.startswith(prefix) and name.endswith(('.v', '.sv')))
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', quality.uncomment(raw))


def _instances(code, name):
    # 内置适配器采用自包含 SystemVerilog。完整语法、端口绑定和连通性仍由编译和独立审查核对。
    return re.findall(r'\b'+re.escape(name)+r'\b\s*(?:#\s*\([^;]*?\)\s*)?'
                      r'([A-Za-z_]\w*)\s*(?:\[[^\]]+\]\s*)?\(', code)


def _rtl_names(code):
    return re.findall(r'\bmodule\s+(?:(?:automatic|static)\s+)?([A-Za-z_]\w*)\b', code)


def _interfaces(store, entry):
    """直修限于模块内部。保守比较模块头和非 ANSI 端口声明，存疑时交由原作者处理。"""
    code = quality.uncomment(store.get(entry['sha256']).decode())
    signatures = re.findall(r'\b(?:module|input|output|inout|parameter)\b[^;]*;', code)
    return [' '.join(signature.split()) for signature in signatures]


def _check_tests(state, block, entries):
    value = read(block, entries, TESTS)
    a.validate(value, a.read_json(SCHEMAS/'integration-tests.schema.json'))
    matrix = read(block, entries, 'contracts/acceptance.json')
    h = state['hierarchy']
    wanted = set(h['integration_requirements'])
    for unit in h['units']:
        wanted.update(unit['requirements'])
    _requirements(matrix, wanted)
    checks = {k for req in matrix['requirements'] for k in req['checks']}
    rows = value['scenarios']
    if (sorted(r['index'] for r in rows) != list(range(1, len(h['scenarios'])+1))
            or any(not set(r['checks']) <= checks for r in rows)):
        raise a.HarnessError('黑盒测试必须逐一映射全部集成场景及有效验收检查')
    previous = h.get('tests_hash')
    if previous and a.digest(value) != previous:
        raise a.HarnessError('首次 Ready 后不可更改集成场景检查编号')
    text = _hdl(block, entries, TB)
    instances = _instances(text, h['top'])
    if (not instances or h['top'] in _rtl_names(text)
            or any(_instances(text, u['id']) or u['id'] in _rtl_names(text) for u in h['units'])
            or any(re.search(r'\b'+re.escape(k)+r'\s*\.', text) for k in instances)
            or re.search(r'\b(?:force|release|bind)\b', text)):
        raise a.HarnessError('黑盒验证需要实例化原始顶层，禁止替代 DUT、直接访问实例内部或注入内部信号')
    vcs = TB+'vcs.json'
    if vcs in entries:
        config = read(block, entries, vcs)
        if (not isinstance(config, dict) or 'design/*.sv' not in config.get('sources', [])
                or not config.get('dut_modules') or config['dut_modules'][0] != h['top']):
            raise a.HarnessError('集成测试须编译冻结的 design/*.sv 且以实际 DUT 为首个模块')


def _requirements(matrix, required):
    mapped = {r['id'] for r in matrix['requirements'] if r['source']=='spec'}
    if not required <= mapped:
        raise a.HarnessError('验收矩阵遗漏拆分条款 '+str(sorted(required-mapped)))


def _routing(block, state, entries, audit):
    value = read(block, entries, ROUTING)
    a.validate(value, a.read_json(SCHEMAS/'integration-routing.schema.json'))
    routes, coverage = value['routes'], value['scenario_points']
    h = state['hierarchy']
    if audit:
        points = read(block, entries, collab_audit.REPORT)['points']
        targets = {p['id'] for p in points if p['verdict']=='FAIL'}
        by_id = {p['id']: set(p['check_ids']) for p in points}
        tests = read(block, state['artifacts'], TESTS)['scenarios']
        covered = {r['index']: r['points'] for r in coverage}
        if len(covered) != len(coverage) or set(covered) != {r['index'] for r in tests}:
            raise a.HarnessError('独立审查未逐一核对顶层黑盒场景')
        for row in tests:
            ids = covered[row['index']]
            if (not set(ids) <= by_id.keys()
                    or not set(row['checks']) <= {c for pid in ids for c in by_id[pid]}):
                raise a.HarnessError('场景未关联对应的审查功能点及检查')
    else:
        issues = read(block, entries, 'contracts/debug-batch.json')['issues']
        targets = {issue['check_ids'][0] for issue in issues}
        if coverage:
            raise a.HarnessError('Debug 不能代替独立审查')
    if len(routes) != len(targets) or {r['target'] for r in routes} != targets:
        raise a.HarnessError('每个实际根因或未通过功能点须唯一指定处理路径')
    flows = {r['id']: r['flow'] for r in h['units']}
    decisions = {}
    for route in routes:
        if not route['reason'].strip() or route['unit'] not in flows.keys() | {''}:
            raise a.HarnessError('返修缺少依据或模块不在清单内')
        if route['route'] == 'module' and not route['unit']:
            raise a.HarnessError('回派必须指明具体子模块')
        if route['unit'] and route['difficulty']=='complex' and route['route']!='module':
            raise a.HarnessError('复杂的模块内部问题须回派原子线')
        if route['unit'] and flows[route['unit']] != 'collab' and route['route'] != 'module':
            raise a.HarnessError('classic 和 infinity 模块内部问题须回派原作者')
        if route['unit'] and decisions.setdefault(route['unit'], route['route']) != route['route']:
            raise a.HarnessError('同一模块同一批次不能既由集成直修又回派')
    return value


def validate_submission(block, state, task, entries):
    key = task['id']
    if key == '2.split':
        hierarchy_plan.validate(block, state, read(block, entries, hierarchy_plan.PLAN))
    elif key in ('3.5.debug', collab_audit.TASK) and state.get('flow') == 'hierarchical':
        _routing(block, state, entries, key == collab_audit.TASK)
    elif key in ('3.1','3.2'):
        side = 'design' if key == '3.1' else 'verification'
        ready = read(block, entries, 'contracts/'+side+'-sync.json')['ready']
        if 'unit_context' in state:
            unit = state['unit_context']
            if ready and key == '3.1' and unit['id'] not in _rtl_names(_hdl(block, entries, RTL)):
                raise a.HarnessError('子线顶层与模块合同不符 '+unit['id'])
            if ready and key == '3.2':
                _requirements(read(block, entries, 'contracts/acceptance.json'), set(unit['requirements']))
        elif key == '3.1':
            h = state['hierarchy']
            if ready:
                validate_patches(block, state, entries)
            reserved = set(h['exports'])
            if reserved.intersection(entries):
                raise a.HarnessError('顶层禁止覆盖已通过审查的子模块，请回派原作者')
            text = _hdl(block, entries, RTL)
            names = _rtl_names(text)
            if set(names).intersection(h['modules']):
                raise a.HarnessError('顶层禁止重新定义冻结的子模块')
            if ready and (names.count(h['top']) != 1 or any(not _instances(text, u['id']) for u in h['units'])):
                raise a.HarnessError('集成工程缺少计划顶层或子模块例化')
        elif ready:
            _check_tests(state, block, entries)


def _approval(block, files, prefix, row, snapshot):
    """复核父级保存的子流程审批摘要，分别识别三席投票、功能点审查与动态规划的审批。"""
    value = read(block, files, prefix+'approval.json')
    flow = row['flow']
    if (value['flow'] != flow or value['run_id'] != row['run_id'] or value['verdict'] != 'PASS'
            or value['snapshot'] != snapshot or value['revision'] != row['revision']):
        raise a.HarnessError('子模块审批与冻结版本不一致 ' + row['id'])
    if flow == 'classic':
        for group in ('2.4', '2.5', '3.5'):
            approval = value['result'] if group == '3.5' else value['plans'][group]
            if set(approval['votes']) != {group+'.r'+str(i) for i in (1, 2, 3)}:
                raise a.HarnessError('classic 子模块缺少三席锁票 ' + row['id'])
        audit = CLASSIC_REPORTS[0]
        if (not 2 <= value['result']['ready'] <= 3 or read(block, files, prefix+audit)['action'] != 'approve'
                or files[prefix+audit]['sha256'] != value['final'][audit]):
            raise a.HarnessError('classic 子模块终检或结果评审未通过 ' + row['id'])
    else:
        audit = collab_audit.REPORT
        if read(block, files, prefix+audit)['verdict'] != 'PASS':
            raise a.HarnessError('子模块未通过独立审查 ' + row['id'])
        if flow == 'infinity' and (not value['assurance']['sha256'] or any(
                value['paired'][stage]['verdict'] != 'PASS' for stage in ('plan', 'exit'))):
            raise a.HarnessError('infinity 子模块缺少方案、变异或出口审批 ' + row['id'])
    return files[prefix+audit]['sha256']


def export(ctx, item, children):
    """从本地冻结成果导出，拒绝跨子线重名、旧审查和不完整快照。"""
    h = ctx.state['hierarchy']
    exports, names, proofs = {}, set(), []
    for row, child in zip(h['units'], children):
        child.check_versions()
        unit, state = row['id'], child.state
        frozen = state['approved_snapshot']
        if (not frozen or frozen['hash'] != state['acceptance']['approved_snapshot']
                or frozen['run_id'] != row['run_id'] or frozen['baseline_hash'] != state['baseline']['hash']
                or child.workflow_id != row['flow'] or state['status'] != 'COMPLETE'
                or state['acceptance'].get('workflow_id', state['acceptance']['flow']) != row['flow']
                or frozen['hash'] != a.digest({k:v for k,v in frozen.items() if k!='hash'})
                or state['acceptance']['acceptance_status']!='PASS'
                or state['unit_context']['revision'] != row['revision']):
            raise a.HarnessError('模块缺少匹配的通过快照 '+unit)
        locked = dict(state, artifacts=frozen['artifacts'])
        _requirements(read(child.block, frozen['artifacts'], 'contracts/acceptance.json'),
                      set(state['unit_context']['requirements']))
        if not eda_runner.acceptance_gate(child.block, locked)['passed']:
            raise a.HarnessError('子模块冻结工程未通过验收复核 ' + unit)
        if (not row['audit'] or row['audit']['verdict'] != 'PASS' or
                (row['flow'] != 'classic' and collab_audit.current(child.block, locked)['verdict'] != 'PASS')):
            raise a.HarnessError('子模块未通过独立审查 '+unit)
        store = a.Store(child.block)
        prefix = 'modules/'+unit+'/'
        local = frozen['artifacts']
        modules = _rtl_names(_hdl(child.block, local, RTL))
        if (unit not in modules or names.intersection(modules) or h['top'] in modules
                or len(set(modules)) != len(modules)):
            raise a.HarnessError('子模块 RTL 名称缺失或冲突 '+unit)
        names.update(modules)
        design = {}
        for name, entry in local.items():
            if name.startswith(RTL) and name.endswith(('.sv','.v')):
                if name in exports:
                    raise a.HarnessError('子线导出的源码路径冲突 '+name)
                exports[name] = design[name] = entry['sha256']
                ctx.artifact(prefix+'rtl/'+name[len(RTL):], store.get(entry['sha256']), item)
            elif name in (collab_audit.REPORT, 'docs/独立功能点审查报告.md', 'docs/详细设计方案.md',
                          'docs/验证方案.md', 'contracts/acceptance.json', *CLASSIC_REPORTS):
                ctx.artifact(prefix+name, store.get(entry['sha256']), item)
        ctx.artifact(prefix+'acceptance.json', a.canonical(state['acceptance']), item)
        ctx.artifact(prefix+'BlockSPEC.md', store.get(state['baseline']['inputs']['spec']), item)
        audit = _approval(ctx.block, ctx.state['artifacts'], prefix, row, frozen['hash'])
        proofs.append(dict(unit=unit, flow=row['flow'], revision=row['revision'], run_id=row['run_id'],
                           snapshot=frozen['hash'], rtl=design, audit=audit,
                           approval=ctx.state['artifacts'][prefix+'approval.json']['sha256']))
    h.update(exports=exports, modules=sorted(names))
    ctx.artifact(PROOFS, a.canonical(proofs), item)


def assemble(ctx, item):
    h = ctx.state['hierarchy']
    for name, sha in h['exports'].items():
        if name in ctx.state['artifacts'] and ctx.state['artifacts'][name]['task_id'] != item['id']:
            raise a.HarnessError('不允许覆盖子模块代码 '+name)
        ctx.artifact(name, a.Store(ctx.block).get(sha), item)
    h['tests_hash'] = a.digest(read(ctx.block, ctx.state['artifacts'], TESTS))


def _locked_routing(block, state, audit):
    task = state['tasks'][collab_audit.TASK if audit else '3.5.debug']
    if (task['status']!='DONE' or task['record']['artifacts'].get(ROUTING) != state['artifacts'].get(ROUTING)
            or a.read_json(a.task_directory(block, state, task)/'submission.json') != task['record']):
        raise a.HarnessError('集成分派与本轮提交不符')
    return _routing(block, state, state['artifacts'], audit)


def route(ctx, batch, audit):
    h = ctx.state['hierarchy']
    routing = _locked_routing(ctx.block, ctx.state, audit)
    mapping = {r['target']:r for r in routing['routes']}
    repairs = {}
    debug = {} if audit else {r['root_cause']:r['check_ids'][0] for r in
                              read(ctx.block, ctx.state['artifacts'], 'contracts/debug-batch.json')['issues']}
    for issue in batch['issues']:
        key = issue['point_id'] if audit else debug[issue['root_cause']]
        row = mapping[key]
        issue['routing'] = row
        h['routes'].append(dict(row, round=ctx.state['collab']['round'], issue_id=issue['issue_id'],
                                batch_id=batch['batch_id']))
        if row['route']=='module':
            repairs.setdefault(row['unit'], []).append(dict(id=issue['issue_id'], reason=row['reason'],
                                                            symptom=issue['root_cause'], checks=issue['check_ids']))
    if repairs:
        h['repairs'] = repairs
        for row in h['units']:
            if row['id'] in repairs:
                step = '2.1' if row['flow'] == 'classic' else '3.1'
                row.update(revision=row['revision'] + 1, status='PENDING', step=step, verdict=None, audit=None)


def verify(block, state):
    value = plan(block, state)
    h = state['hierarchy']
    files = state['artifacts']
    proof = read(block, files, PROOFS)
    if (h.get('repairs') or [r['unit'] for r in proof] != [u['id'] for u in value['units']]
            or len(proof)!=len(h['units']) or value['scenarios']!=h['scenarios']
            or value['top'] != h['top'] or value['integration_requirements'] != h['integration_requirements']):
        raise a.HarnessError('存在未完成的子线或集成范围改变')
    workflow = state['baseline']['configs']['workflow']
    for p, row, unit in zip(proof, h['units'], value['units']):
        prefix = 'modules/'+p['unit']+'/'
        approval = read(block, files, prefix+'acceptance.json')
        if (row['verdict'] != 'PASS' or row['revision']!=p['revision'] or row['run_id']!=p['run_id']
                or row['id']!=p['unit'] or approval['acceptance_status']!='PASS'
                or row['status'] != 'COMPLETE' or row['requirements'] != unit['requirements']
                or approval['approved_snapshot']!=p['snapshot'] or approval['run_id']!=p['run_id']
                or row['flow'] != hierarchy_plan.selected_flow(unit, workflow, h['default_flow'])
                or p['flow'] != row['flow'] or approval.get('workflow_id', approval['flow']) != row['flow']
                or files[prefix+'approval.json']['sha256'] != p['approval']
                or _approval(block, files, prefix, row, p['snapshot']) != p['audit']):
            raise a.HarnessError('模块审查与集成版本不符 '+p['unit'])
        for path, sha in p['rtl'].items():
            if (a.require_artifact(state, path)['sha256'] != sha
                    or files[prefix+'rtl/'+path[len(RTL):]]['sha256'] != sha):
                raise a.HarnessError('未使用已审查的模块源码 '+path)
    _check_tests(state, block, files)
    _locked_routing(block, state, True)


def report(ctx, item):
    h = ctx.state['hierarchy']
    rows = [[u['id'], u['flow'], u['revision'], u['round'],
             ('结果评审 %d/3 票通过' % u['audit']['passed'] if u['flow'] == 'classic' else
              '功能点审查 %d 项' % u['audit']['total']), u['verdict']] for u in h['units']]
    routes = [[r['round'],r['unit'] or h['top'],r['issue_id'],
               '回派模块' if r['route']=='module' else '集成修复',r['reason']] for r in h['routes']]
    coverage = read(ctx.block, ctx.state['artifacts'], ROUTING)['scenario_points']
    tests = read(ctx.block, ctx.state['artifacts'], TESTS)['scenarios']
    checks = {r['index']:r['checks'] for r in tests}
    points = {r['index']:r['points'] for r in coverage}
    scenarios = [[s, ', '.join(checks[i]), ', '.join(points[i])] for i,s in enumerate(h['scenarios'],1)]
    ctx.artifact('docs/分层集成报告.md', '\n\n'.join([
        '# 分层集成报告', '顶层 '+h['top'], '## 子模块验收',
        a.table(['模块','子流程','版本','轮次','审查','结论'],rows), '## 黑盒场景',
        a.table(['场景','检查','审查点'],scenarios), '## 集成问题修复',
        a.table(['轮次','模块','问题','去向','依据'],routes) if routes else '无集成返修。'])+'\n',item)


def instructions(state, task):
    unit = state.get('unit_context')
    key = task['id']
    if unit:
        review = '三席结果评审' if state['flow'] == 'classic' else '功能点审查'
        return """
当前是独立子模块线。只负责本子模块。以本线 BlockSPEC.md 给出的端口、时序和行为为准。
本线 DUT 顶层必须是 %s。子模块的内部辅助模块、文件请用本线顶层名作为前缀，避免与其他子线重名。
本线矩阵必须覆盖分配的全部 SPEC 编号 %s，独立做自检、真实回归和%s。
如有 feedback/ 中的集成回派，沿用本侧已有方案及工程定位并修复，补上复现该问题的用例。
只把回派证据作为待核事实，禁止修改已锁定的验收条件。
""" % (unit['id'], ', '.join(unit['requirements']), review)
    if key not in ('3.1', '3.2', '3.5.debug', '3.5.audit'):
        return ''
    common = """
当前为分层集成。原始 SPEC 是判断依据。集成顶层名称为 %s。所有本轮材料是只读输入。
原模块的独立审查不能替代集成回归。所有问题仍由集成双方按批逐项回应。回派已由原模块处理的项，
设计侧认领并检查新版接入，验证侧补做黑盒复现，依据当前顶层结果重新判断。
""" % state['hierarchy']['top']
    if key == '3.1':
        return common + """
查看 contracts/module-plan.json 和 modules/<模块名>/rtl/。按接口例化所有子模块，核对时序、流控、异常及复位。
只提交顶层、接线和必要适配逻辑，不得复制、覆盖、重新实现已审查的子模块。调度器自动合入其已验收源码。
仅当任务 outputs 还包含 patches/<模块>/* 时，本批授权你直接修该模块内部的简单错误。认领对应问题，
对照 modules/<模块>/rtl/，在 patches/<模块>/ 下只交有改动的现有源码文件的完整新版本，保持端口不变。
该补丁会独立署名，重新走模块仿真和一致性审查，随后再汇合。其他情形禁止提交 patches。
"""
    if key == '3.2':
        return common + """
只按顶层外部协议搭建黑盒 TB。实例化顶层，独立建模，严禁访问内部层次、bind、force 或用内部信号作为期望。
按接口从外部注错。VCS 使用 design/*.sv，dut_modules 首项为 DUT 顶层。按原文核对完整矩阵，包括跨模块场景。
查看 integration/scenarios.json，为每个场景提供真实激励、可达 Checker 与可追溯证据。Ready 时另交
contracts/integration-tests.json，格式按 schemas/integration-tests.schema.json，scenarios 对每个从 1 起的
index 提交关联的 checks 数组，编号须已在条款下。首次 Ready 后保留该映射。
"""
    return common + """
本轮另须交 integration/routing.json，覆盖原角色中只交一份文件的数量限制。见 schemas/integration-routing.schema.json。
核对 contracts/module-plan.json 和 contracts/integration-tests.json。逐一检查顶层跨模块行为，核实 TB 仅在外部接口施加激励和判定。
routes 对每条 Debug 根因（target 为该条 check_ids 第一项）或每个审查 FAIL 点（target 为点 ID）各给一条。
difficulty 是 simple 或 complex。顶层适配、接线和黑盒 TB 问题选 integration，unit 为空串。简单且无需改动接口、
模块方案和 TB 的局部 RTL 错误仅在 approval.json 标明 collab 时可选 integration 并填写具体 unit，
由集成设计提交补丁并重新通过模块验收。classic 和 infinity 模块的任何内部问题均选 module。
复杂模块内部问题或需要同步更新方案和 TB 时选 module 并给出计划中的模块名，交原作者修复。
同一批次同一模块只有一条处理路径。涉及多模块时先回派最早偏差的责任模块。reason 写明偏差、复现条件及依据。
只可提供可共享的描述，不得复制私有源码或测试。审查 PASS 时 routes 为空数组。
Debug 时 scenario_points 为空数组，审查时每个集成场景一条，index 从 1 起，points 给出本次审查功能点 ID，
合计覆盖该场景全部 checks。缺少有效黑盒判据或路径时必须判 FAIL，不能仅凭模块通过或覆盖率判定。
"""


def _direct(batch):
    return {issue['issue_id']:issue['routing']['unit'] for issue in batch['issues']
            if issue['routing']['route']=='integration' and issue['routing']['unit']}


def authorize_patches(task, batch):
    for unit in sorted(set(_direct(batch).values())):
        pattern = 'patches/'+unit+'/*'
        if pattern not in task['outputs']:
            task['outputs'].append(pattern)


def validate_patches(block, state, entries):
    book = state['collab']
    allowed = _direct(book['batches'][-1]) if book.get('active_batch') else {}
    if set(allowed.values()) - {u['id'] for u in state['hierarchy']['units'] if u['flow'] == 'collab'}:
        raise a.HarnessError('此模块禁止集成直修，须回派原作者')
    actions = read(block, entries, 'contracts/design-sync.json')['actions']
    if not allowed.keys() <= {r['issue_id'] for r in actions if r['action']=='fix'}:
        raise a.HarnessError('集成设计需认领直修补丁对应的问题')
    store = a.Store(block)
    for name, entry in entries.items():
        if name.startswith('patches/'):
            _, unit, path = name.split('/', 2)
            original = state['artifacts'].get('modules/'+unit+'/rtl/'+path)
            if not original or unit not in allowed.values() or original['sha256'] == entry['sha256']:
                raise a.HarnessError('补丁未获授权、文件不属于目标模块或内容未变化')
            if _interfaces(store, original) != _interfaces(store, entry):
                raise a.HarnessError('集成直修不能修改模块接口或参数，请回派原作者')


def queue_patches(ctx, item):
    state = ctx.state
    book = state['collab']
    if not book.get('active_batch'):
        return False
    batch = book['batches'][-1]
    direct = _direct(batch)
    if not direct:
        return False
    h = state['hierarchy']
    design = state['tasks']['3.1']
    entries = design['record']['artifacts']
    validate_patches(ctx.block, state, entries)
    for row in h['units']:
        key = row['id']
        if key not in direct.values():
            continue
        prefix = 'patches/'+key+'/'
        patches = []
        for path, entry in entries.items():
            if path.startswith(prefix):
                name = RTL + path[len(prefix):]
                patches.append(dict(path=name, base=h['exports'][name], sha256=entry['sha256']))
        if not patches:
            raise a.HarnessError('缺少集成直修文件 '+key)
        proof = dict(patches=patches, parent=state['run_id'], author=design['role'], attempt=design['attempt'],
                     batch_id=batch['batch_id'], issues=[k for k,v in direct.items() if v == key])
        h.setdefault('repairs', {})[key] = proof
        row.update(revision=row['revision']+1, status='PENDING', step='3.sync', verdict=None, audit=None)
        ctx.artifact('batches/'+batch['batch_id']+'/patch-'+key+'.json', a.canonical(proof))
    # 本批已共同提交并计费。重新汇合时确认新接口，不对同一批重复认领。
    book.pop('active_batch')
    book['workspace']['batch_id'] = None
    return True


def apply_patch(ctx, item):
    unit = ctx.state['unit_context']
    proof = unit['patch']
    for patch in proof['patches']:
        current = a.require_artifact(ctx.state, patch['path'])
        if current['sha256'] != patch['base']:
            raise a.HarnessError('补丁的模块基线已过期')
    for patch in proof['patches']:
        ctx.artifact(patch['path'], a.Store(ctx.block).get(patch['sha256']), item)
    ctx.artifact('integration/applied-patch.json', a.canonical(proof), item)
    unit.pop('patch')
