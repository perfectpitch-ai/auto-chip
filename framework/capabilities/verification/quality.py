"""Bounded static checks for SystemVerilog. Semantic signoff stays with review 3.5."""
import json
import re

from adapters.vcs_adapter import expand_design
from capabilities import artifacts as a, direct
from capabilities.scope import KEY, policy

PROOF = "evidence/implementation.json"
NAME = r"[A-Za-z_][A-Za-z0-9_$]*"
RTL_TOOLS = ("check_lint","check_synthesis","check_cdc","check_rdc","check_formal")


def uncomment(text):
    # Retain strings for checker identifiers. Avoid accepting a commented-out marker.
    return re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
                  lambda m: m[0] if m[0].startswith('"') else " ", text, flags=re.S)


def expected_ports(plan):
    section=re.search(r"^##\s*外部接口与时序\s*$(.*?)(?=^##\s|\Z)",plan,re.M|re.S)
    body=section[1] if section else plan
    pairs=re.findall(r"^\|\s*\x60?("+NAME+r")\x60?\s*\|\s*(输入|输出|双向|input|output|inout)\s*\|\s*(\d+)\s*\|",body,re.M)
    if not pairs or len({x[0] for x in pairs})!=len(pairs):
        raise ValueError('未取得唯一的方案端口表')
    return {n:({'输入':'input','输出':'output','双向':'inout'}.get(d,d),int(w)) for n,d,w in pairs}


def actual_ports(source,top):
    clean=re.sub(r'"(?:\\.|[^"\\])*"',' ',uncomment(source))
    matches=re.findall(r"\bmodule\s+(?:automatic\s+|static\s+)?"+re.escape(top)+r"\s*(?:#\s*\(([^;]*)\)\s*)?\(([^;]*)\)\s*;",clean)
    if len(matches)!=1:
        raise ValueError('无法唯一提取顶层 '+top)
    params,header=matches[0]
    values=dict(re.findall(r"\b("+NAME+r")\s*=\s*(\d+)(?=\s*(?:,|$))",params))
    result={}
    direction=None
    width=1
    for decl in header.split(','):
        decl=decl.strip()
        match=re.fullmatch(r"(input|output|inout)\s+(?:(?:bit|logic|reg|wire|signed|unsigned)\s+)*(?:\[\s*([^:\]]+):\s*(\d+)\s*\]\s*)?("+NAME+r")",decl)
        if match:
            direction,high,low,name=match.groups()
            width=1
            if high is not None:
                bound=re.fullmatch(r"(\d+|"+NAME+r")(?:\s*-\s*(\d+))?",high.strip())
                if not bound:
                    raise ValueError('暂不支持此位宽表达式 '+name)
                upper=int(values.get(bound[1],bound[1]))-int(bound[2] or 0)
                width=abs(upper-int(low))+1
        elif direction and re.fullmatch(NAME,decl):
            name=decl
        else:
            raise ValueError('无法判定 ANSI 端口 '+decl[:100])
        if name in result:
            raise ValueError('重复端口 '+name)
        result[name]=(direction,width)
    return result


def compare(plan, rtl, tb, top, spec):
    failures=[]
    expected={}
    actual={}
    try:
        actual=actual_ports(rtl,top)
        if plan is not None:
            expected=expected_ports(plan)
            for name in sorted(set(expected)|set(actual)):
                if actual.get(name)!=expected.get(name):
                    failures.append('port:'+name)
    except ValueError as exc:
        failures.append('port_table:'+str(exc))
    clean=uncomment(tb)
    declared=set(re.findall(r'"HARNESS_CHECK\s+([A-Za-z0-9_.-]+)\s+(?:PASS|FAIL)',clean))
    if re.search(r'"HARNESS_CHECK\s+%s\s+',clean):
        declared.update(re.findall(r'"([A-Za-z0-9_.-]+)"',clean))
    missing=sorted(set(spec['required_checks'])-declared)
    failures.extend('checker:'+name for name in missing)
    if plan is None:
        return dict(top=top, ports=actual, missing_check_ids=missing, failures=failures,
                    scope='RTL 顶层端口和 TB 检查标记。报告提交时核对端口表及检查编号。')
    return dict(top=top,planned_ports=len(expected),actual_ports=len(actual),
                missing_check_ids=missing,failures=failures,
                scope="ANSI 端口声明和 TB 检查标记。行为、可达性和真实判据须由执行与 3.5 复核。")


def static_report(block,state,spec):
    items=state['artifacts']
    store=a.Store(block)
    def read(name):
        if name not in items:
            raise a.HarnessError('缺少实现对照材料 '+name)
        return store.get(items[name]['sha256']).decode()
    post = state.get('workflow_id') == direct.FLOW
    plan = None if post else read('docs/详细设计方案.md')
    config='engineering/verification/vcs.json'
    project=expand_design(json.loads(read(config)),items) if config in items else {}
    files=project.get('sources') or [key[len('engineering/'):] for key in items if key.startswith('engineering/') and key.endswith(('.v','.sv'))]
    def hdl(role):
        return '\n'.join(read('engineering/'+key) for key in files if key.startswith(role+'/'))
    rtl=hdl('design')
    tb=hdl('verification')
    tops=project.get('dut_modules',[])
    known=re.findall(r"\bmodule\s+(?:automatic\s+|static\s+)?("+NAME+r")",uncomment(rtl))
    top=tops[0] if tops else (known[0] if len(known)==1 else '')
    if not isinstance(top,str) or not re.fullmatch(NAME,top):
        raise a.HarnessError('无法识别顶层模块，需在 vcs.json 中明确 dut_modules 第一项')
    result=compare(plan,rtl,tb,top,spec)
    if not post:
        vp=read('docs/验证方案.md')
        for check in spec['required_checks']:
            if not re.search(r'(?<![A-Za-z0-9_.-])'+re.escape(check)+r'(?![A-Za-z0-9_-])',vp):
                result['failures'].append('verification_plan:'+check)
    from capabilities.eda.eda_runner import source_fingerprint
    result['source_fingerprint']=source_fingerprint(state)
    return result


def check_report(block, state, name, text):
    if name not in direct.REPORTS.values() or not policy(state).get('implementation'):
        return
    store = a.Store(block)
    def read(path):
        return json.loads(store.get(a.require_artifact(state, path)['sha256']))
    if name == direct.DESIGN:
        try:
            ports = expected_ports(text)
        except ValueError as exc:
            raise a.HarnessError('设计报告端口表无效') from exc
        if a.canonical(ports) != a.canonical(read(PROOF)['ports']):
            raise a.HarnessError('设计报告端口表与冻结 RTL 不符')
    else:
        for check in read('contracts/acceptance.json')['required_checks']:
            if not re.search(r'(?<![A-Za-z0-9_.-])'+re.escape(check)+r'(?![A-Za-z0-9_-])',text):
                raise a.HarnessError('验证报告缺少检查编号 ' + check)


def attach_implementation(block,state,task,result,entries):
    if task['id']!='3.3' or not policy(state).get('implementation'):
        return
    store=a.Store(block)
    try:
        spec=json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256']))
        report=static_report(block,state,spec)
    except (ValueError,TypeError,a.HarnessError,OSError,KeyError,AttributeError) as exc:
        report={'failures':['implementation:'+str(exc)]}
    entries[PROOF]=dict(name=PROOF,task_id='3.3',attempt=task['attempt'],sha256=store.put(a.canonical(report)))
    if report['failures'] and result['status']=='PASS':
        result.update(status='FAIL',error_kind='IMPLEMENTATION_MISMATCH',reason='实现一致性检查未通过 '+','.join(report['failures']))


def witnesses(store,items,spec,regression):
    """Bind observations to the same simulation and proof as their check."""
    want={(r['id'],c) for r in spec['requirements'] for c in r['checks']}
    records=[]
    errors=[]
    for entry in regression['reports']:
        result=entry['result']
        if entry['tool']!='simulate' or result['status']!='PASS':
            continue
        found={}
        files={}
        logs={p for row in result['checks'] for p in row['evidence'] if p.endswith('.log')}
        stream=result.get('stimulus_log')
        if any(p.startswith('vcs/') for p in logs):
            stream='vcs/simulate.log'
        elif not stream and len(logs)==1:
            stream=next(iter(logs))
        for check in result['checks']:
            for path in check['evidence']:
                if path==stream and path in logs:
                    files.setdefault(entry.get('evidence_prefix','')+path,set()).add(check['id'])
        for path,checks in files.items():
            data=store.get(items[path]['sha256'])
            for i,line in enumerate(data.splitlines(),1):
                if line.strip()==b'HARNESS_DONE simulate':
                    break
                if not line.startswith(b'HARNESS_WITNESS'):
                    continue
                tokens=line.decode().split()
                if len(tokens)!=4 or tokens[0]!='HARNESS_WITNESS' or not re.fullmatch('[1-9][0-9]{0,18}',tokens[3]):
                    errors.append('invalid_witness:'+path+'#'+str(i))
                    continue
                _,req,check,count=tokens
                key=(req,check)
                if key in found or key not in want or check not in checks:
                    errors.append('invalid_witness_binding:'+req+':'+check)
                    continue
                found[key]={'requirement':req,'check':check,'count':int(count),'path':path,'line':i}
        errors.extend('no_witness:'+req+':'+check for req,check in sorted(want-found.keys()))
        records.append({'config':result.get('config'),'seed':result.get('seed'),
                        'observations':list(found.values())})
    if not records:
        errors.append('no_simulation_witnesses')
    return records,errors


def extend_gate(block,state,spec,integration,regression,gate):
    opts=policy(state)
    failures=gate['failures']
    items=state['artifacts']
    store=a.Store(block)
    pinned=state['baseline'].get('scope_sha')
    if pinned and items.get(KEY,{}).get('sha256')!=pinned:
        failures.append('scope_not_frozen')
    if pinned or state.get('unit_context', {}).get('witnesses'):
        proof,errors=witnesses(store,items,spec,regression)
        gate['witnesses']=proof
        if proof and errors:
            from capabilities.eda.execution_matrix import issue
            for reason in errors:
                issue(gate,'3.4','simulate','INSUFFICIENT_EVIDENCE',reason)
        elif not proof:
            failures.extend(errors)
    if opts.get('implementation'):
        try:
            expected=static_report(block,state,spec)
            if (PROOF not in items or items[PROOF]['task_id']!='3.3'
                    or store.get(items[PROOF]['sha256']).decode()!=a.canonical(expected)):
                failures.append('implementation_evidence_invalid')
            failures.extend(expected['failures'])
        except (a.HarnessError,OSError,ValueError,KeyError,TypeError,AttributeError):
            failures.append('implementation_unverified')
    needed=set(opts.get('rtl_checks',[])) | (set(spec['required_tools']) & set(RTL_TOOLS))
    by_tool={key:[r for r in regression['reports'] if r['tool']==key] for key in needed}
    for key, reports in by_tool.items():
        if len(reports)!=1 or reports[0]['result']['status']!='PASS':
            failures.append('rtl_tool:'+key)
            continue
        checks=reports[0]['result']['checks']
        if not checks or any(c['status']!='PASS' or not c.get('evidence') for c in checks):
            failures.append('rtl_evidence:'+key)
    gate['assurance']={'scope_sha':pinned,'implementation':PROOF if opts.get('implementation') else None,
                       'witness_pairs':sum(len(r['observations']) for r in gate.get('witnesses',[])),
                       'required_rtl_tools':sorted(needed),'not_assessed':sorted(set(RTL_TOOLS)-needed)}
