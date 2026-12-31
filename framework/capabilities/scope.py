"""Stage 1 acceptance scope. Only a Block owner can edit config/scope.yaml.
Candidate extraction is a starting point, not authority to discard a clause.
"""
from collections import defaultdict
import json
from pathlib import Path
import re

from capabilities import artifacts as a, direct

IDENT = re.compile(r"(?<![A-Za-z0-9_-])[A-Z][A-Za-z0-9]*(?:-[A-Z0-9]+)+(?![A-Za-z0-9_-])")
DECLARED = re.compile(r"^(?:[-*]\s+)?(?:\*\*|\x60)?((?:[A-Za-z0-9]+-)*SPEC-(?:REQ-)?\d+)(?:\*\*|\x60)?(?=\s|[：:])")
LIMIT = re.compile(r"(代码|功能)覆盖率\s*(?:至少|必须达到|不低于|>=|≥|须达到|应达到)\s*(\d+(?:\.\d+)?)\s*%")
FILE = "config/scope.yaml"
KEY = "contracts/approved-scope.json"


def policy(state):
    return state.get('baseline', {}).get('configs', {}).get('project', {}).get('assurance', {})


def candidates(raw):
    rows = []
    for source, data in raw.items():
        loc = defaultdict(list)
        for n, line in enumerate(data.decode().splitlines(), 1):
            for key in sorted(set(IDENT.findall(line))):
                loc[key].append(n)
        for key, lines in loc.items():
            rows.append(dict(source=source, id=key, lines=lines, kind="required", reason="", checks=[]))
    return rows


def draft(block, cfg):
    raw = a.read_inputs(block, cfg)
    images = a.read_input_images(block, cfg, a.Store(block))
    value = dict(approved_by="", inputs={k:a.digest(v) for k,v in raw.items()},
                 images=images, requirements=candidates(raw), coverage_targets=[], regression_matrix=[])
    # Never overwrite a previously reviewed file. Return the draft on stdout.
    return value


def _validate(data, raw, images):
    expected = {k:a.digest(v) for k,v in raw.items()}
    if not isinstance(data, dict) or set(data) != {
            'approved_by','inputs','images','requirements','coverage_targets','regression_matrix'}:
        raise a.HarnessError('scope.yaml 字段错误，使用 scope-draft 查看当前格式')
    if not isinstance(data['approved_by'], str) or not data['approved_by'].strip():
        raise a.NeedsHuman('必验范围和门槛尚未确认')
    if data['inputs'] != expected or data['images'] != images:
        raise a.NeedsHuman('原文或附图变化，须重新确认必验范围')
    if not isinstance(data['requirements'], list):
        raise a.HarnessError('必验条款应为数组')
    required = set()
    seen = set()
    for row in data['requirements']:
        if not isinstance(row, dict) or set(row) != {'source','id','lines','kind','reason','checks'}:
            raise a.HarnessError('条款需要来源、编号、行号、适用性、理由和检查清单')
        name = a.identifier(row['id'])
        source = a.identifier(row['source'])
        if source not in raw or (source,name) in seen:
            raise a.HarnessError('来源错误或重复条款 '+name)
        seen.add((source,name))
        if row['kind'] not in ('required','reference','example','assumption','excluded'):
            raise a.HarnessError('条款适用性未确认 '+name)
        if not isinstance(row['reason'], str) or (row['kind']!='required' and not row['reason'].strip()):
            raise a.HarnessError('请给出非必验条款的理由 '+name)
        lines = raw[source].decode().splitlines()
        if (not isinstance(row['lines'],list) or not row['lines'] or
                any(type(i) is not int or not 1<=i<=len(lines) for i in row['lines'])):
            raise a.HarnessError('缺少有效原文位置 '+name)
        if not any(name in IDENT.findall(lines[i-1]) for i in row['lines']):
            # Unnumbered text/figure requirements can be anchored with a local ID.
            if not name.startswith("LOCAL-") or not row['reason'].strip():
                raise a.HarnessError('编号与原文位置不一致 '+name)
        if not isinstance(row['checks'], list):
            raise a.HarnessError('checks 必须为数组')
        for check in row['checks']:
            a.identifier(check)
        if len(set(row['checks']))!=len(row['checks']) or (row['kind']!='required' and row['checks']):
            raise a.HarnessError('同一条款不应重复检查，非必验条款不要填写检查 '+name)
        if row['kind']=='required':
            if name in required:
                raise a.HarnessError('同名必验要求必须指定唯一归属 '+name)
            required.add(name)
    missing = {(r['source'],r['id']) for r in candidates(raw)} - seen
    if missing or not required:
        raise a.NeedsHuman('存在未分类编号或无必验要求 '+str(sorted(missing)))
    tools = a.read_json(Path(__file__).resolve().parents[1]/'schemas/acceptance.schema.json')['anyOf'][0]['properties']
    a.validate(data['coverage_targets'], tools['coverage_targets'])
    targets=data['coverage_targets']
    if any(t['requirement_id'] not in required for t in targets) or len({t['id'] for t in targets})!=len(targets):
        raise a.HarnessError('覆盖目标必须唯一且关联必验条款')
    configs={t['config'] for t in targets}
    if any({t['kind'] for t in targets if t['config']==cfg}!={'code','functional'} for cfg in configs):
        raise a.HarnessError('每个配置须有代码及功能覆盖门槛')
    matrix=data['regression_matrix']
    if matrix!=[]:
        a.validate(matrix, tools['regression_matrix'])
        if {x['config'] for x in matrix}!=configs or len(matrix)!=len(configs):
            raise a.HarnessError('种子矩阵与覆盖目标的配置不一致')
        for x in matrix:
            if len(x['seeds']) != len(set(x['seeds'])):
                raise a.HarnessError('同一配置种子不能重复')
    elif len(configs)!=1:
        raise a.HarnessError('多配置须明确必跑种子')


def pin(block, cfg, raw, images, store):
    if not cfg['project'].get('assurance',{}).get('requirements'):
        return {}
    from capabilities.config_yaml import config_path
    try:
        path = config_path(Path(block) / 'config', 'scope')
    except ValueError as exc:
        raise a.HarnessError(str(exc)) from exc
    if not path.is_file():
        raise a.NeedsHuman('缺少 config/scope.yaml，请用 scope-draft 生成草稿并确认条款与门槛')
    value = a.read_config(a.safe_file(block, path.relative_to(block)))
    _validate(value,raw,images)
    # The design side never sees verification-private sources, checks, thresholds or exclusions.
    design=[{'source':x['source'],'id':x['id'],'lines':x['lines']} for x in value['requirements']
            if x['kind']=='required' and x['source']!='verification_constraints']
    return {'scope_sha':store.put(a.canonical(value)),
            'design_scope_sha':store.put(a.canonical({'requirements':design}))}


def view(baseline, task):
    if 'scope_sha' not in baseline:
        return {}
    group=task.get('review_group', '')
    if baseline.get('flow') in ('collab', 'hierarchical'):
        if task['id'] in ('3.1','2.split'):
            return {'scope/design.json':baseline['design_scope_sha']}
        if (task['id'] in ('2.criteria','3.2','3.mutants','3.5.debug','3.5.audit')
                or task.get('role_type') in ('collab_plan_review','collab_exit_review','collab_report')):
            return {'scope/approved.json':baseline['scope_sha']}
    if task['id'] in ('2.1','2.3.offer') or group=='2.4':
        return {'scope/design.json':baseline['design_scope_sha']}
    if task['id'] in ('1','2.2','2.3.confirm','2.3.judge','2.6') or group in ('2.5','3.5'):
        return {'scope/approved.json':baseline['scope_sha']}
    return {}


def approved(block,state):
    key=state['baseline'].get('scope_sha')
    return json.loads(a.Store(block).get(key)) if key else None


def declared_spec(text):
    """未批准 scope 时，只强制覆盖显式声明的 SPEC 条款及门槛。"""
    declared = set()
    rules = []
    in_code = False
    for line in text.splitlines():
        if line.lstrip().startswith(('~~~', '\x60\x60\x60')):
            in_code = not in_code
            continue
        if in_code or line.lstrip().startswith(('>', '<!--')):
            continue
        match = DECLARED.match(line)
        body = line[match.end():] if match else line
        if re.match(r'[\s：:*-]*(?:示例|例子|引用|参考|Example\b)', body, re.I):
            continue
        if match:
            declared.add(match[1])
        rules.extend(LIMIT.findall(body))
    return declared, rules


def check_matrix(block,state,spec):
    scope=approved(block,state)
    needed=set(policy(state).get('rtl_checks',[]))
    if not needed.issubset(spec['required_tools']):
        raise a.HarnessError('遗漏项目指定的 RTL 工具 '+str(sorted(needed-set(spec['required_tools']))))
    if not scope:
        text=a.Store(block).get(state['baseline']['inputs']['spec']).decode()
        declared,rules=declared_spec(text)
        missing=declared-{x['id'] for x in spec['requirements'] if x['source']=='spec'}
        if missing:
            raise a.HarnessError('遗漏显式 SPEC 条款 '+str(sorted(missing))+'，引用或示例请用确认基线区分')
        for kind,token in [('code','代码'),('functional','功能')]:
            values={float(n) for k,n in rules if k==token}
            if len(values)==1 and any(t['threshold']<next(iter(values)) for t in spec['coverage_targets'] if t['kind']==kind):
                raise a.HarnessError('验收门槛低于 SPEC 明示要求 '+kind)
        return
    wanted={(r['source'],r['id']):set(r['checks']) for r in scope['requirements'] if r['kind']=='required'}
    actual={(r['source'],r['id']):set(r['checks']) for r in spec['requirements']}
    if wanted.keys()!=actual.keys():
        raise a.HarnessError('验收条款差异，缺失 '+str(sorted(wanted.keys()-actual.keys()))+'，多出 '+str(sorted(actual.keys()-wanted.keys())))
    for key, checks in wanted.items():
        if not checks.issubset(actual[key]):
            raise a.HarnessError('移除已确认检查 '+key[1]+' '+str(sorted(checks-actual[key])))
    if sorted(scope['coverage_targets'],key=lambda x:x['id'])!=sorted(spec['coverage_targets'],key=lambda x:x['id']):
        raise a.HarnessError('覆盖率门槛、适用配置或来源与确认范围不一致')
    if scope['regression_matrix']!=spec.get('regression_matrix',[]):
        raise a.HarnessError('配置或种子与已确认必跑组合不一致')
    # Interface confirmation may add checks. Removing an earlier link requires revising 2.2.
    first=state['tasks'].get('2.2',{}).get('output_map',{}).get('contracts/acceptance.json')
    if first:
        plan=json.loads(a.Store(block).get(first['sha256']))
        for row in plan['requirements']:
            removed=set(row['checks'])-actual.get((row['source'],row['id']),set())
            if removed:
                raise a.HarnessError('与 2.2 相比移除检查 '+row['id']+' '+str(sorted(removed)))


def check_plan(block,state,name,text):
    data=approved(block,state)
    if not data or name not in ('docs/详细设计方案.md','docs/验证方案.md',direct.DESIGN,direct.VERIFICATION):
        return
    design=name in ('docs/详细设计方案.md',direct.DESIGN)
    must={r['id'] for r in data['requirements'] if r['kind']=='required'
          and not (design and r['source']=='verification_constraints')}
    missing={key for key in must if not re.search(
        r'(?<![A-Za-z0-9_.-])'+re.escape(key)+r'(?![A-Za-z0-9_-]|\.[A-Za-z0-9])',text)}
    if missing:
        raise a.HarnessError(name+' 未逐项承接 '+str(sorted(missing)))


def instructions(state,task):
    additions=[]
    files=view(state['baseline'],task)
    if files and task['id'] in ('2.criteria','3.mutants'):
        additions.append('按 /input/scope/approved.json 核对必验条款和原文位置。不得删项、扩大范围或调整门槛。')
    elif files:
        additions.append('读取 /input/'+next(iter(files))+'。按任务要求逐项核对本侧必验条款的完整编号、实施位置或可执行检查与判据。不得删项、改变范围或调整覆盖门槛。')
    opts=policy(state)
    if (opts.get('requirements') or state.get('unit_context', {}).get('witnesses')) and (task.get('role_type') in ('verification_plan','verification_impl','result_reviewer','collab_verification') or task.get('review_group')=='2.5'):
        additions.append('严格验收要求明确每个条款与检查 ID 的对应关系、触发条件和计数点。simulate 模式结束标记之前，按每一条款和检查组合各输出一次 HARNESS_WITNESS <完整条款ID> <检查ID> <已实际比较次数正整数>。不得用常数、全局比较数或覆盖率代替真实触发计数。只在该场景已执行判定时计数。')
    if task.get('role_type') in ('verification_plan','collab_verification') and opts.get('rtl_checks'):
        additions.append('验收矩阵 required_tools 还须包含 '+','.join(opts['rtl_checks'])+'。')
    if opts.get('implementation'):
        if task.get('role_type') in ('design_plan','collab_design') and state.get('workflow_id') != direct.FLOW:
            additions.append('在外部接口与时序章节按 Markdown 表格逐行列出全部顶层端口，前三列依次为信号名称、方向（输入或输出）、位宽（十进制正整数）。')
        if task.get('role_type') in ('verification_impl','collab_verification'):
            additions.append('每项检查须有对应的真实判定。TB 中以字符串常量列出检查 ID 或使用 HARNESS_CHECK <ID> 标记，并输出明确的 PASS/FAIL。')
    return ('\n'+'\n'.join(additions)+'\n') if additions else ''
