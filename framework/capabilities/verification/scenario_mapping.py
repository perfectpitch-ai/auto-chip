"""冻结场景的角色说明与验收矩阵、验证工程定位校验。"""
from contracts import loads
from capabilities import artifacts as a
from capabilities.verification import collab_criteria
from capabilities.review.plan_checks import ACC

CRITERIA = collab_criteria.REPORT
MAPPING = 'contracts/scenario-map.json'


def instructions(state, item):
    if item['id'] == '2.criteria':
        fixed = state['baseline']['configs']['workflow'].get('required_scenarios', [])
        if fixed:
            return ('\n项目必测场景如下，必须逐项原样纳入。可用 Python 从此文件提取 JSON。'
                    '若列出的 mutation=true 已有五项，其他场景均填 false。\n' + a.json_block(fixed))
    if item['id'] == '3.2':
        return """
## 本轮冻结验收场景
逐条落实 /input/contracts/criteria.json，覆盖其全部条款和每个场景，不得修改或只依据编号生成空判定。
Ready 时必须提交 contracts/scenario-map.json，按 /input/schemas/scenario-map.schema.json 生成。
每个场景恰好一次。首次 Ready 后场景对应的 check_id 不得改变，源码行号按本次工程更新。check_id 属于本条款，stimulus_ref 指向产生触发序列的 TB 源码，
checker_ref 指向独立期望与实际比较的源码，均用 engineering/verification/tb.sv#L行号。
可用 Python 遍历清单配置用例和定位行号，不可仅依据清单统一增加计数。判据可复用，场景必须分别可达。
成功的 simulate 每配置每种子均在 HARNESS_DONE simulate 之前单独打印每个场景一次
HARNESS_SCENARIO <场景ID> <check_id> <正整数实际比较次数>，同时保留其他规定标记。
只在该场景前提成立、真正执行对应比较后累计。缺少触发、计数为零或比较不符均报错。
simulate 发现首个错误可打印 HARNESS_CHECK <required_checks 中有效的检查ID> FAIL 后
$fatal(1,"comparison failed"); 不在自检打印场景标记。组合回归先输出 HARNESS_RUN，
每次有效输入采样输出 HARNESS_STIMULUS，首个比较前就需有采样记录。
若有 feedback/verification-gap.json，逐项核对缺失场景和未检出故障，补足激励与判据。
禁止通过识别变异、改变期望、规避比较、硬编码日志或无条件报错来通过。
"""
    if item['id'] == '3.5.audit':
        return """
按 contracts/criteria.json、contracts/scenario-map.json 和 evidence/scenarios.json 核对每项触发与计数。
查验 contracts/mutants.json、feedback/probes.json 与 evidence/mutation.json 中的故障和检出原因。
检查变异是否真正破坏目标行为，空计数、无关故障或错误判据都要反馈。保留原有逐点审查与见证定位规则。
原文未要求、冻结清单未列且已有等效检查的额外组合属于建议，不能单独判为功能缺失。
"""
    return ''


def read_report(block, state, name):
    return loads(a.Store(block).get(a.require_artifact(state, name)['sha256']))


def check_mapping(block, state, entries):
    store = a.Store(block)
    criteria = read_report(block, state, CRITERIA)
    if ACC not in entries or MAPPING not in entries:
        raise a.HarnessError('Ready 必须交齐验收矩阵和场景映射')
    matrix = loads(store.get(entries[ACC]['sha256']))
    mapping = loads(store.get(entries[MAPPING]['sha256']))
    a.validate(mapping, a.read_json(collab_criteria.SCHEMA.with_name('scenario-map.schema.json')))
    checks = {r['id']: r['checks'] for r in matrix['requirements']}
    by_id = {r['id']: r['requirement_id'] for r in criteria['scenarios']}
    sources = {(r['requirement_id'], r['source_ref'].rsplit('#L', 1)[0]) for r in criteria['scenarios']}
    if sources != {(r['id'], 'sources/' + a.INPUTS[r['source']]) for r in matrix['requirements']}:
        raise a.HarnessError('冻结场景与验收矩阵的条款或原文来源不一致')
    if sorted(r['id'] for r in mapping['scenarios']) != sorted(by_id):
        raise a.HarnessError('每个冻结场景都要映射一次且只能一次')
    pinned = state['collab'].get('scenario_checks')
    if pinned and pinned != {r['id']: r['check_id'] for r in mapping['scenarios']}:
        raise a.HarnessError('首次 Ready 后不得更换场景对应检查，可更新源码行号')
    files = {}
    for row in mapping['scenarios']:
        if row['check_id'] not in checks[by_id[row['id']]]:
            raise a.HarnessError('场景未绑定本条款的有效检查 ' + row['id'])
        for field in ('stimulus_ref', 'checker_ref'):
            path, line = row[field].rsplit('#L', 1)
            if path not in entries:
                raise a.HarnessError('场景未指向本轮验证工程 ' + row[field])
            if path not in files:
                files[path] = store.get(entries[path]['sha256']).decode().splitlines()
            if int(line) > len(files[path]) or files[path][int(line)-1].strip().startswith(('//', '/*', '*')) \
                    or not files[path][int(line)-1].strip():
                raise a.HarnessError('场景缺少有效的激励或比较源码行 ' + row[field])
    return criteria, mapping
