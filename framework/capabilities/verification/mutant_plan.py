"""Check each independent RTL edit against the frozen scenario and source."""
from pathlib import Path
import re

from adapters import vcs_adapter
from contracts import loads
from capabilities import artifacts as a


SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/mutants.schema.json'
PLAN = 'contracts/mutants.json'
LOCKED = 'feedback/locked-mutants.json'
VCS = 'engineering/verification/vcs.json'


def design_path(path):
    """Check the logical path. Call a.safe_file separately for a physical copy."""
    pattern = a.read_json(SCHEMA)['properties']['mutants']['items']['properties']['path']['pattern']
    if not isinstance(path, str) or not re.fullmatch(pattern, path):
        raise a.HarnessError('变异位置必须是 engineering/design/ 下的 .v 或 .sv 普通源文件')
    return path


# Use a narrow expression subset. Never execute snippets, accept a diff or let the
# author select a command. The runner still has to compile and simulate the copy.
_OPAQUE = re.compile(r'//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:[^"\\]|\\.)*"|\\\S+|\x60[^\n]*', re.S)
_NUMBER = r"(?:[0-9][0-9_]*)?'[sS]?(?:[bB][01_]+|[oO][0-7_]+|[dD][0-9_]+|[hH][0-9a-fA-F_]+)|'[01]|[0-9][0-9_]*"
_TOKEN = re.compile(_NUMBER + r'|[A-Za-z_][A-Za-z_0-9]*|===|!==|==|!=|>=|<=|\+\+|--|->|=>|'
                    r'<<<|>>>|<<|>>|&&|\|\||\^~|~\^|~&|~\||\+:|-:|\S')
_UNARY = set('! ~ & | ^ ~^ ^~ ~& ~| + -'.split())
_BINARY = set('== === != !== >= <= < > << >> <<< >>> && || ^~ ~^ & | ^ + - * / %'.split())
_FORBIDDEN = set('assign deassign force release bind import export always always_ff always_comb '
                 'begin end initial final task function fork join disable wait repeat forever '
                 'while for if else case endcase assert assume cover return new'.split())


def _tokens(text, start, stop):
    def mask(match):
        if match.start() < stop and match.end() > start:
            raise a.HarnessError('变异不得触及注释、字符串、转义标识或预处理指令')
        return ' ' if match.group()[0] == '/' else ' # '
    return _TOKEN.findall(_OPAQUE.sub(mask, text))


def _expressions(tokens):
    """Select original conditions and RHSs, excluding calls and loop controls."""
    depth = 0
    condition = rhs = None
    for i, token in enumerate(tokens):
        if token == '(':
            if not depth and i and tokens[i-1] in ('if', 'case', 'casex', 'casez'):
                condition = i + 1
            depth += 1
        elif token == ')':
            depth -= 1
            if not depth and condition is not None:
                yield condition, i
                condition = None
        elif not depth and token in ('=', '<=') and rhs is None:
            rhs = i + 1
        elif not depth and token == ';' and rhs is not None:
            yield rhs, i
            rhs = None


def _expression(expr, known):
    """Reject structure/side effects and normalize obvious spelling-only edits."""
    stack = []
    normalized = []
    operand = True
    pairs = {'(': ')', '[': ']', '{': '}'}
    for index, token in enumerate(expr):
        if token in pairs:
            if (token == '[' and operand) or (token == '(' and not operand):
                return  # No new calls, casts or bare selects.
            if token == '{' and not operand and (not stack or stack[-1][0] != '}'):
                return
            stack.append((pairs[token], len(normalized)))
            operand = True
        elif token in (')', ']', '}'):
            if operand or not stack or stack[-1][0] != token:
                return
            _, start = stack.pop()
            if token == ')' and (len(normalized) == start + 2 or
                                 (index + start == len(expr) - 1 and normalized[:start] == ['('] * start
                                  and expr[index+1:] == [')'] * start)):
                normalized.pop(start)
                continue
        elif token in _UNARY and operand:
            pass
        elif operand:
            if re.fullmatch(_NUMBER, token):
                token = token.lower().replace('_', '')
            elif not token.isidentifier() or token not in known or token in _FORBIDDEN:
                return
            operand = False
        elif token == '?':
            stack.append((':', None))
            operand = True
        elif token == ':' and stack and stack[-1][0] == ':':
            stack.pop()
            operand = True
        elif (token in _BINARY or (stack and stack[-1][0] == ']' and token in (':', '+:', '-:'))
              or (stack and stack[-1][0] == '}' and token == ',')):
            operand = True
        else:
            return
        normalized.append(token)
    if not operand and not stack:
        return tuple(normalized)


def _rewrite(raw, mutant):
    path = design_path(mutant.get('path'))
    line, before, after = (mutant.get(k) for k in ('line', 'before', 'after'))
    if type(line) is not int or line < 1 or any(
            not isinstance(s, str) or not s.strip() or not re.fullmatch(r'[\t -~]{1,1024}', s)
            for s in (before, after)):
        raise a.HarnessError('变异须给出从 1 开始的行号与两个非空单行 RTL 片段')
    try:
        text = raw.decode('utf-8')
    except UnicodeError as exc:
        raise a.HarnessError('变异目标必须是 UTF-8 文本') from exc
    lines = text.split('\n')
    current = lines[line-1] if line <= len(lines) else ''
    if not 0 <= current.find(before) == current.rfind(before):
        raise a.HarnessError(f'{path}#L{line} 的 before 不存在或不唯一')
    start = sum(len(s) + 1 for s in lines[:line-1]) + current.index(before)
    changed = text[:start] + after + text[start + len(before):]
    old = _tokens(text, start, start + len(before))
    new = _tokens(changed, start, start + len(after))
    pos = next((i for i, pair in enumerate(zip(old, new)) if pair[0] != pair[1]), None)
    if pos is None:
        raise a.HarnessError('变异必须改变功能表达式')
    known = set(old)
    for left, right in _expressions(old):
        if not left <= pos <= right:
            continue
        end = right + len(new) - len(old)
        if end >= left and new[end:] == old[right:]:
            old_expr = _expression(old[left:right], known)
            new_expr = _expression(new[left:end], known)
            if old_expr and new_expr and old_expr != new_expr:
                return changed.encode('utf-8'), (path, left, new_expr)
    raise a.HarnessError(f'{path}#L{line} 只能改变一处赋值右值或 if/case 判定，使用本文件已有信号与常量')


def changed_source(raw, mutant):
    """Recheck the exact location and edit without altering the original file."""
    return _rewrite(raw, mutant)[0]


def validate(block, state, task, value):
    a.validate(value, a.read_json(SCHEMA))
    if (value['task_id'] != task['id'] or value['attempt'] != task['attempt']
            or value['basis_hash'] != task['basis_hash'] or value['basis_hash'] != a.task_basis(state, task)):
        raise a.HarnessError('变异任务、尝试或材料版本不匹配')
    store = a.Store(block)
    available = a.allowed_sources(state, task)

    def read(name):
        if name not in available:
            raise a.HarnessError('变异计划缺少授权输入 ' + name)
        return loads(store.get(available[name]))

    scenarios = {s['id']: s for s in read('contracts/criteria.json')['scenarios']}
    checks = {s['id']: s['check_id'] for s in read('contracts/scenario-map.json')['scenarios']}
    matrix = {r['id']: r['checks'] for r in read('contracts/acceptance.json')['requirements']}
    required = {(sid, None) for sid, s in scenarios.items() if s['mutation']}
    probes = set()
    for probe in read('feedback/probes.json')['probes']:
        sid, pid = probe['scenario_id'], probe['id']
        if (sid not in scenarios or probe['requirement_id'] != scenarios[sid]['requirement_id']
                or checks.get(sid) not in probe['check_ids'] or pid in probes):
            raise a.HarnessError('追加变异与冻结场景或检查不匹配 ' + pid)
        probes.add(pid)
        required.add((sid, pid))

    if LOCKED in available:
        for locked in read(LOCKED)['mutants']:
            if locked not in value['mutants']:
                raise a.HarnessError('必须原样保留已锁定变异 ' + locked['id'])
    rtl = set(available)
    if VCS in available:
        try:
            rtl = {'engineering/' + p for p in vcs_adapter.expand_design(read(VCS), available)['sources']}
        except (ValueError, TypeError, KeyError) as exc:
            raise a.HarnessError('无法核对 VCS 设计源文件清单') from exc
    ids, edits = set(), set()
    for row in value['mutants']:
        mid, sid, rid = row['id'], row['scenario_id'], row['requirement_id']
        key = (sid, row['probe_id'])
        if (mid != mid.strip() or mid in ids or not row['fault'].strip() or key not in required
                or rid != scenarios[sid]['requirement_id']
                or row['check_id'] != checks.get(sid) or row['check_id'] not in matrix.get(rid, [])):
            raise a.HarnessError('变异编号、场景、追加项、条款、检查或故障说明不匹配 ' + mid)
        path = row['path']
        if path not in available or path not in rtl:
            raise a.HarnessError('变异目标未授权或未进入编译清单 ' + path)
        _, signature = _rewrite(store.get(available[path]), row)
        if signature in edits:
            raise a.HarnessError('变异不得重复使用同一份 RTL 修改 ' + mid)
        ids.add(mid)
        edits.add(signature)
        required.remove(key)
    if required:
        raise a.HarnessError('缺少冻结场景或追加假设对应的变异 ' + str(required))
