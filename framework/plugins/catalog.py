"""Discover release-owned bundles. Discovery never imports or executes plugin code."""
from dataclasses import dataclass
from pathlib import Path
import re

from capabilities import artifacts as a
from capabilities.config_yaml import loads

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile('[a-z][a-z0-9_-]{0,63}')
COMMAND = ['python3', '-I', '-B', '/job/plugin/adapter.py']


@dataclass(frozen=True)
class Bundle:
    manifest: dict
    digest: str
    knowledge: str
    runtime: dict
    workflows: dict

    def describe(self):
        return dict(self.manifest, sha256=self.digest, workflows=sorted(self.workflows))


def names(framework=ROOT):
    root = Path(framework) / 'extensions'
    if root.is_symlink():
        raise a.HarnessError('插件目录不得是符号链接')
    return sorted(p.name for p in root.glob('*') if NAME.fullmatch(p.name)
                  and not p.is_symlink() and (p/'plugin.yaml').is_file())


def flows(name, framework=ROOT):
    folder = Path(framework) / 'extensions' / name / 'workflows'
    if folder.is_symlink():
        raise a.HarnessError('插件工作流目录不得是符号链接')
    return sorted(p.stem for p in folder.glob('*.yaml')
                  if NAME.fullmatch(p.stem) and p.is_file() and not p.is_symlink())


def load(name, framework=ROOT, *, expected=None):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise a.HarnessError('插件名称无效')
    prefix = Path('extensions')/name

    def read(path):
        src = a.safe_file(framework, prefix/path)
        if src.stat().st_size > 512 * 1024:
            raise a.HarnessError('插件文件过大 ' + str(src.name))
        return src.read_bytes()

    if not (Path(framework)/prefix/'plugin.yaml').is_file():
        raise a.HarnessError('缺少插件 ' + name + '，请安装对应目录或在新基线禁用依赖')
    raw = read('plugin.yaml')
    doc = loads(raw.decode())
    fields = {'api', 'id', 'version', 'summary', 'methods'}
    if (not isinstance(doc, dict) or not fields <= doc.keys() <= fields | {'tool', 'runtime'}
            or type(doc['api']) is not int or doc['api'] != 1 or doc['id'] != name
            or not isinstance(doc['version'], str) or not re.fullmatch(r'\d+\.\d+\.\d+', doc['version'])
            or not isinstance(doc['summary'], str) or not doc['summary'].strip()
            or not isinstance(doc['methods'], list) or not doc['methods']
            or any(m not in ('contract', 'design', 'verification', 'debug', 'optimization', 'closure')
                   for m in doc['methods']) or len(set(doc['methods'])) != len(doc['methods'])):
        raise a.HarnessError('插件清单字段、版本或目录名无效 ' + name)
    files = doc.get('runtime', [])
    if 'tool' in doc or 'runtime' in doc:
        tools = a.config_schema()['properties']['tools']['properties']['tools']['propertyNames']['enum']
        if (doc.get('tool') not in tools or not doc['tool'].startswith('check_')
                or not isinstance(files, list) or 'adapter.py' not in files
                or len(files) > 16 or any(not isinstance(f, str) or not re.fullmatch(
                    r'[a-zA-Z][a-zA-Z0-9_-]*\.(py|tcl|json)', f) for f in files)
                or len(set(files)) != len(files)):
            raise a.HarnessError('插件工具或执行文件清单无效 ' + name)
    runtime = {f: read(f) for f in files}
    knowledge = read('KNOWLEDGE.md')
    if not knowledge.strip():
        raise a.HarnessError('插件缺少使用知识 ' + name)
    assets = {**runtime, 'plugin.yaml': raw, 'KNOWLEDGE.md': knowledge}
    workflows = {}
    for flow in flows(name, framework):
        path = 'workflows/' + flow + '.yaml'
        assets[path] = read(path)
        workflows[flow] = loads(assets[path].decode(), workflow=True)
    hashes = {f: a.digest(b) for f, b in assets.items()}
    sha = a.digest(hashes)
    if expected is not None and expected != sha:
        raise a.HarnessError('插件内容与冻结摘要不一致 ' + name)
    return Bundle(doc, sha, knowledge.decode(), runtime, workflows)


def bind(configs, framework=ROOT):
    """Only an enabled deployment slot may select an adapter. Pin its complete bundle."""
    requested = configs['workflow'].get('plugins', [])
    if len(requested) != len(set(requested)):
        raise a.HarnessError('重复插件')
    pins = {name: load(name, framework).digest for name in requested}
    for tool, slot in configs['tools']['tools'].items():
        if 'plugin_sha256' in slot and 'plugin' not in slot:
            raise a.HarnessError('插件摘要缺少对应插件')
        if not slot['enabled'] or 'plugin' not in slot:
            continue
        bundle = load(slot['plugin'], framework, expected=slot.get('plugin_sha256'))
        if bundle.manifest.get('tool') != tool or slot['command'] not in ([], COMMAND):
            raise a.HarnessError('插件插槽或命令冲突 ' + tool)
        slot.update(plugin_sha256=bundle.digest, command=list(COMMAND))
        pins[slot['plugin']] = bundle.digest
    if pins:
        configs['plugin_pins'] = pins


def pinned(slot, framework=ROOT):
    if slot.get('enabled') and 'plugin' in slot:
        if not slot.get('plugin_sha256') or slot.get('command') != COMMAND:
            raise a.HarnessError('插件没有固定版本或入口')
        return load(slot['plugin'], framework, expected=slot['plugin_sha256'])
    return None


def stage(slot, framework, directory, *, verify=False):
    """Use the existing read-only job mount, so Base hashes the adapter with the request."""
    package = pinned(slot, framework)
    if not package:
        return
    target = a.safe_file(directory, 'plugin', must_exist=False)
    if target.exists() and (not target.is_dir() or any(
            p.name not in package.runtime for p in target.iterdir())):
        raise a.HarnessError('插件目录包含未登记的文件')
    for name, raw in package.runtime.items():
        path = a.safe_file(directory, 'plugin/'+name, must_exist=verify)
        if verify:
            if path.read_bytes() != raw:
                raise a.HarnessError('插件执行文件已改变 ' + name)
        else:
            a.atomic_write(path, raw)
