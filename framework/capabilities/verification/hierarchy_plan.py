"""校验同级模块划分，从冻结的 SPEC 和已批准范围生成各自的子模块输入。"""
from collections import defaultdict
from pathlib import Path
import re

from capabilities import artifacts as a, scope
from capabilities.workflow_config import UNIT_FLOWS

PLAN = 'contracts/module-plan.json'
SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/module-plan.schema.json'


def selected_flow(unit, workflow, default='collab'):
    """人工固定的流程不能被拆分计划改写。子模块只可使用内置的单 Block 流程。"""
    key = unit['id']
    fixed = workflow.get('unit_flows', {})
    if key in fixed and 'flow' in unit and fixed[key] != unit['flow']:
        raise a.HarnessError('子模块 ' + key + ' 的 flow 与 unit_flows 指定的流程冲突')
    selected = fixed.get(key, unit.get('flow', default))
    if selected not in UNIT_FLOWS:
        raise a.HarnessError('子模块 ' + key + ' 只能选择 collab、classic 或 infinity')
    return selected


def unit_ids(unit):
    """未启用独立 scope 的子线只能识别 IDENT。保留源 ID，仅为不兼容的批准编号建立映射。"""
    return [key if scope.IDENT.fullmatch(key) else 'UNIT-SPEC-' + str(int(a.digest(key)[:16], 16))
            for key in unit['requirements']]


def _table_rows(text):
    """导出的 Markdown 经常把整张表放在一行。仅首格编号表示条款声明。"""
    for row in re.findall(r'<tr\b[^>]*>.*?</tr\s*>', text, re.I):
        cell = re.search(r'<td\b[^>]*>(.*?)</td\s*>', row, re.I)
        if cell:
            yield re.sub(r'<[^>]+>', '', cell[1]).strip(), row


def _plain_spec(lines):
    """正文中的声明优先于交叉引用。非标准编号允许显式选取，不把所有引用都当成必验项。"""
    declared, mentions = defaultdict(list), defaultdict(list)
    required = set()
    active = None
    in_code = False
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if text.startswith(('~~~', '\x60\x60\x60')):
            in_code = not in_code
            continue
        if in_code or not text or text.startswith(('>', '<!--')):
            continue
        rows = list(_table_rows(text))
        if rows:
            active = None
            for key in set(scope.IDENT.findall(line)):
                mentions[key].append(number)
            for key, _ in rows:
                if scope.IDENT.fullmatch(key):
                    declared[key].append(number)
                    if scope.DECLARED.match(key + ' '):
                        required.add(key)
            continue
        if text.startswith('#'):
            active = None
        # 支持标题、列表、首列带序号的表格和粗体/行内代码标示的编号。
        start = re.sub(r'^(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|\|\s*(?:\d+\s*\|\s*)?)', '', text)
        start = start.lstrip('*\x60')
        first = scope.IDENT.match(start)
        body = start[first.end():] if first else start
        if re.match(r'[\s：:*\x60|-]*(?:示例|例子|引用|参考|Example\b)', body, re.I):
            active = None
            continue
        for key in set(scope.IDENT.findall(line)):
            mentions[key].append(number)
        if first:
            active = first[0]
            if scope.DECLARED.match(active + ' '):
                required.add(active)
        if active:
            declared[active].append(number)
    return {**mentions, **declared}, required


def _spec(block, state):
    lines = a.Store(block).get(state['baseline']['inputs']['spec']).decode().splitlines()
    approved = scope.approved(block, state)
    if approved:
        positions = {row['id']: row['lines'] for row in approved['requirements']
                     if row['source'] == 'spec' and row['kind'] == 'required'}
        return lines, positions, set(positions)
    positions, required = _plain_spec(lines)
    return lines, positions, required


def _checked(block, state, plan):
    a.validate(plan, a.read_json(SCHEMA))
    workflow = state['baseline']['configs'].get('workflow', {})
    missing = set(workflow.get('unit_flows', {})) - {unit['id'] for unit in plan['units']}
    if missing:
        raise a.HarnessError('unit_flows 指定的模块未出现在拆分计划中 ' + str(sorted(missing)))
    lines, positions, required = _spec(block, state)
    names = {a.identifier(plan['top']).casefold()}
    assigned = set()

    def assign(owner, keys):
        if len(keys) != len(set(keys)):
            raise a.HarnessError(owner + ' 重复分配同一 SPEC 条款')
        unknown = set(keys) - positions.keys()
        if unknown:
            raise a.HarnessError(owner + ' 引用了非必验或不存在的 SPEC 条款 ' + str(sorted(unknown)))
        assigned.update(keys)

    for unit in plan['units']:
        key = a.identifier(unit['id'])
        selected_flow(unit, workflow)
        if key.casefold() in names:
            raise a.HarnessError('模块名与顶层或同级模块重复 ' + key)
        names.add(key.casefold())
        assign(key, unit['requirements'])
        if len(set(unit_ids(unit))) != len(unit['requirements']):
            raise a.HarnessError('子模块条款编号映射冲突 ' + key)
    assign(plan['top'], plan['integration_requirements'])
    if required - assigned:
        raise a.HarnessError('模块与顶层集成遗漏必验 SPEC 条款 ' + str(sorted(required - assigned)))
    return lines, positions


def validate(block, state, value):
    _checked(block, state, value)


def unit_spec(block, state, plan, unit):
    """生成独立 BlockSPEC.md。顶层场景、私有验证材料和未分配条款不转发。"""
    lines, positions = _checked(block, state, plan)
    if unit not in plan['units']:
        raise a.HarnessError('未在拆分计划中找到该模块')
    parts = ['# 子模块 ' + unit['id'],
             '本模块是 ' + plan['top'] + ' 的独立验证单元。以 ' + unit['id'] + ' 为本工程 DUT 顶层。',
             '## 功能与覆盖边界', unit['summary'], '## 接口与时序约定', unit['interface'],
             '## 本模块必验条款',
             '按各条开头的编号建立本模块验收矩阵。引用保留父 BlockSPEC.md 原始行号和原文。'
             '只验证分配给本模块的行为，跨模块端到端检查由父工程承担。']
    for original, local in zip(unit['requirements'], unit_ids(unit)):
        excerpt = [local + ' 对应原始条款 ' + original]
        for number in sorted(set(positions[original])):
            line = lines[number - 1]
            rows = [row for key, row in _table_rows(line) if key == original]
            excerpt.extend(f'> L{number} {text}' for text in (rows or [line]))
        parts.append('\n'.join(excerpt))
    return '\n\n'.join(parts) + '\n'
