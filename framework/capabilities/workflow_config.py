"""Read only data from the workflow directory in the selected release."""
from pathlib import Path
import re

from capabilities import artifacts as a

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / 'workflows'
DEFAULT_FLOW = 'collab-direct'
FLOWS = ('classic', 'collab', 'hierarchical')
UNIT_FLOWS = ('classic', 'collab', 'infinity')
NAME = re.compile(r'[a-z][a-z0-9_-]{0,63}')
FIELDS = {'profile', 'phases', 'repair_from', 'sequence', 'handoffs', 'on_failure', 'checkpoints', 'planner'}


def require(condition, message):
    if not condition:
        raise a.HarnessError('工作流配置错误，' + message)


def unit_problems(cfg, flow):
    """Report prerequisites without starting a tool or reading credentials."""
    from capabilities.agents import agent_runner
    from capabilities.infinity import problems
    require(flow in UNIT_FLOWS, '不允许的子模块流程')
    issues = problems(cfg) if flow == 'infinity' else []
    try:
        agent_runner.check_review_models(cfg, flow, paired_reviews=flow == 'infinity')
    except a.HarnessError as exc:
        issues.append(str(exc))
    return issues


def ids(framework=ROOT):
    directory = Path(framework) / 'workflows'
    require(directory.is_dir() and not directory.is_symlink(), '缺少受信的 workflows 目录')
    return tuple(sorted(p.stem for p in directory.glob('*.yaml') if NAME.fullmatch(p.stem)
                        and p.is_file() and not p.is_symlink()))


def _read(name, framework):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise a.HarnessError('未知流程，请使用有效的 YAML 工作流名')
    directory = Path(framework) / 'workflows'
    path = directory / (name + '.yaml')
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise a.HarnessError('未知流程 ' + name)
    doc = a.read_config(path)
    require(isinstance(doc, dict) and set(doc) <= FIELDS and doc.get('profile') in FLOWS,
            name + ' 需声明受支持的 profile 且不得使用未知字段')
    if name in FLOWS:
        require(doc['profile'] == name, '内置工作流不能变更授权类型')
    if name == 'infinity' or 'planner' in doc:
        require(name == 'infinity' and doc == {'profile': 'collab', 'planner': 'infinity'},
                'infinity 使用固定的协作验收合同和动态规划器')
    require('sequence' not in doc or 'phases' not in doc, '工作流只能声明一份编排，请保留 phases')
    if 'phases' in doc:
        phases = doc['phases']
        require(isinstance(phases, dict) and phases and all(
            title.strip() and isinstance(steps, list) and steps for title, steps in phases.items()),
            name + ' 的 phases 须为非空的阶段名和操作列表')
    if 'repair_from' in doc:
        require(isinstance(doc['repair_from'], str), 'repair_from 需要操作名称')
    for key in ('handoffs', 'sequence'):
        if key in doc:
            require(isinstance(doc[key], list), name + ' 的 ' + key + ' 需要数组')
    for key in ('on_failure', 'checkpoints'):
        require(isinstance(doc.get(key, {}), dict), name + ' 的 ' + key + ' 需要映射')
    return doc


def profile(name, framework=ROOT):
    return _read(name, framework)['profile']
