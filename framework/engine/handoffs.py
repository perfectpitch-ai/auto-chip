"""Compile required handoffs without changing dependency edges or role permissions."""
from copy import deepcopy
import fnmatch
import re

from contracts import loads
from capabilities import artifacts as a


class HandoffError(a.HarnessError):
    def __init__(self, source, target, path, problem):
        self.source = source
        super().__init__(f'交接失败 {source} → {target}，{path}，{problem}')


def _require(ok, message):
    if not ok:
        raise a.HarnessError('工作流交接配置错误，' + message)


def _can_read(task, path):
    for key in task['sources']:
        name = key.lstrip('?')
        if name == path or name.endswith(':*') and path.startswith(name[:-2]+'/'):
            return True
        if name == 'diagnostic-evidence:*' and path in ('evidence/integration.json', 'evidence/regression.json'):
            return True
    return False


def _file(framework, path, spec):
    _require(isinstance(path, str) and path and not re.search(r'[\\?\[\]\x00-\x1f:]', path)
             and all(p not in ('', '.', '..') for p in path.split('/'))
             and '*' not in path.rpartition('/')[0] and path.count('*') <= 1
             and isinstance(spec, dict), '非法逻辑文件名或格式 '+str(path))
    kind = spec.get('format')
    fields = {'json': {'schema', 'required_keys'}, 'markdown': {'sections'}, 'text': set(), 'nonempty': set()}
    _require(isinstance(kind, str) and kind in fields
             and set(spec) <= fields[kind] | {'format'}, '不支持的文件格式或选项 '+path)
    for field in ('sections', 'required_keys'):
        if field in spec:
            names = spec[field]
            _require(isinstance(names, list) and names
                     and all(isinstance(s, str) and s.strip() and '\n' not in s for s in names)
                     and len(set(names)) == len(names), path+' 的 '+field+' 需要非空且不重复的字符串列表')
    if 'schema' in spec:
        name = spec['schema']
        _require(isinstance(name, str) and re.fullmatch(r'[a-z][a-z0-9_-]*', name), '非法 Schema 名 '+path)
        schema = a.read_json(a.safe_file(framework, 'schemas/'+name+'.schema.json'))
        _require(isinstance(schema, dict) and schema, '无效的 Schema '+name)
        if name == 'acceptance' and path == 'contracts/acceptance.json':
            # Only the matrix variant is valid on this edge.
            return schema['anyOf'][0]
        return schema
    return None


def _validate(raw, spec, schema):
    if not raw.strip():
        raise a.HarnessError('文件为空')
    kind = spec['format']
    if kind == 'nonempty':
        return
    text = raw.decode('utf-8')
    if '\x00' in text or not text.strip():
        raise a.HarnessError('需要非空 UTF-8 文本')
    if kind == 'json':
        value = loads(text)
        if schema:
            a.validate(value, schema)
        for key in spec.get('required_keys', ()):
            if not isinstance(value, dict) or key not in value:
                raise a.HarnessError('JSON 缺少字段 '+key)
    if kind == 'markdown':
        if not re.search(r'^#{1,6}[ \t]+\S', text, re.M):
            raise a.HarnessError('Markdown 缺少标题')
        for title in spec.get('sections', ()):
            match = re.search(r'^##[ \t]+'+re.escape(title)+r'[ \t]*\r?\n(.*?)(?=^##[ \t]|\Z)', text, re.M | re.S)
            if not match or not match.group(1).strip():
                raise a.HarnessError('Markdown 缺少必填章节正文 '+title)


def _check_publisher(state, store, sender, path, entry):
    source = sender['id']
    original = sender['output_map'][path]
    if entry == original:
        if entry['task_id'] == source:
            if entry['attempt'] != sender['attempt']:
                raise a.HarnessError('交接文件属于旧尝试')
            return
        # carry_plans explicitly rebinds the unchanged plan to the latest
        # approved alignment output before restarting the other side.
        carried = {'2.1': '2.3.offer', '2.2': '2.3.confirm'}
        if source in carried and entry['task_id'] == carried[source]:
            return
    # apply_patch consumes the pending request. Only the committed sync receipt
    # can attest a replacement of this unit's author output.
    unit = state.get('unit_context')
    sync = state['tasks'].get('3.sync', {})
    published = sync.get('output_map', {})
    proof = published.get('integration/applied-patch.json')
    if (unit and source == '3.1' and path.startswith('engineering/design/') and proof
            and sync['status'] == 'DONE' and entry == published.get(path)
            and entry['task_id'] == proof['task_id'] == '3.sync'
            and entry['attempt'] == proof['attempt'] == sync['attempt']):
        receipt = loads(store.get(proof['sha256']))
        replacement = dict(path=path, base=original['sha256'], sha256=entry['sha256'])
        if receipt['parent'] == unit['parent'] and replacement in receipt['patches']:
            return
    raise a.HarnessError('文件与上游本轮发布版本不一致')


class Handoffs:
    def __init__(self, framework, tasks, rules):
        self.rules = deepcopy(rules)
        self.incoming = {}
        ancestors = {}
        for key, task in tasks.items():
            ancestors[key] = set(task['deps'])
            for parent in task['deps']:
                ancestors[key].update(ancestors[parent])
        for rule in self.rules:
            _require(isinstance(rule, dict) and set(rule) <= {'from','to','files','check_only'},
                     '交接仅支持 from、to、files 和 check_only')
            src, dst, files = (rule.get(k) for k in ('from', 'to', 'files'))
            _require(isinstance(src, str) and isinstance(dst, str) and dst in tasks and src in ancestors[dst],
                     f'{src} → {dst} 必须已有上游依赖关系')
            check = rule.get('check_only', False)
            _require(type(check) is bool and isinstance(files, dict) and files, 'files 必须是非空对象，check_only 如有填写应为布尔值')
            outputs = tasks[src]['outputs']
            if src in ('3.3', '3.4'):
                outputs = outputs + ['evidence/integration.json' if src == '3.3' else 'evidence/regression.json']
                if src == '3.4' and '2.criteria' in tasks:
                    outputs.append('evidence/scenarios.json')
            for path, spec in files.items():
                schema = _file(framework, path, spec)
                _require(any(fnmatch.fnmatchcase(path, name) for name in outputs),
                         f'{src} 无权产出 {path}')
                _require(check or _can_read(tasks[dst], path), f'{dst} 无权读取 {path}')
                self.incoming.setdefault(dst, []).append((src, path, spec, schema, check))
            if tasks[src]['kind'] == 'agent':
                tasks[src].setdefault('handoffs', []).append(dict(to=dst, files=deepcopy(files)))

    def verify(self, ctx, target, *, state=None):
        """Validate the actual handoff at dispatch, after the stage-specific preflight."""
        state = ctx.state if state is None else state
        store = a.Store(ctx.block)
        for source, pattern, spec, schema, check in self.incoming.get(target, ()):
            path = pattern
            try:
                sender = state['tasks'][source]
                if sender['status'] != 'DONE':
                    raise a.HarnessError('上游尚未完成')
                outputs = sender.get('output_map', {})
                names = [name for name in outputs if fnmatch.fnmatchcase(name, pattern)]
                if not names:
                    raise a.HarnessError('上游缺少必须交接的文件')
                for path in names:
                    entry = a.require_artifact(state, path)
                    _check_publisher(state, store, sender, path, entry)
                    if not check and not _can_read(state['tasks'][target], path):
                        raise a.HarnessError('当前任务无权读取此文件')
                    raw = store.get(entry['sha256'])
                    public = a.artifact_path(ctx.run_dir, path)
                    if not public.is_file() or public.read_bytes() != raw:
                        raise a.HarnessError('正式文件缺失或已被修改')
                    _validate(raw, spec, schema)
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError) as exc:
                raise HandoffError(source, target, path, str(exc)) from exc
