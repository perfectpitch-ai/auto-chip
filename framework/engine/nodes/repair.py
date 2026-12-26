"""Route an unambiguous finding to one author without inventing a new peer submission."""
import re
from capabilities import artifacts as a
from capabilities.verification import quality
from capabilities.review import collab_review
from capabilities.agents.collab_submission import AUTHORS, sync_name


def owner(issues):
    """Mixed responsibility and requirements conflicts always reopen both sides."""
    sides = {i.get('suggested_side') for i in issues}
    if len(sides) == 1 and not any(i.get('category') == 'spec_conflict' for i in issues):
        side = sides.pop()
        if side in AUTHORS.values():
            return side


def review_owner(result):
    return owner([issue for issue in result['issues'] if collab_review.blocking(issue)])


def _version(state, task):
    # Feedback changes every round. Bind only immutable prerequisites and actual
    # published outputs, not a recomputed task_basis containing the new feedback.
    return a.digest(dict(epoch=state['epoch'], baseline=state['baseline']['hash'],
                         dependencies={k: state['tasks'][k].get('submission_hash') for k in task['deps']},
                         submission=task['submission_hash'], basis=task['basis_hash'],
                         outputs=task['output_map'], attempt=task['attempt']))


def freeze(state):
    state['collab']['author_versions'] = {k: _version(state, state['tasks'][k]) for k in AUTHORS}


def verify(ctx, state, key):
    """Verify the locked receipt, full side snapshot and current input contracts."""
    task = state['tasks'][key]
    side = AUTHORS[key]
    record = task.get('record', {})
    outputs = task.get('output_map', {})
    prefix = 'engineering/' + side + '/'
    current = {n for n in state['artifacts'] if n.startswith(prefix)}
    if (task['status'] != 'DONE' or task.get('outcome') != 'COMPLETE'
            or not current or current != {n for n in outputs if n.startswith(prefix)}
            or record.get('packet', {}).get('status') != 'COMPLETE'
            or record.get('artifacts') != outputs or record.get('sha256') != task.get('submission_hash')
            or record.get('packet', {}).get('basis_hash') != task.get('basis_hash')
            or a.read_json(a.task_directory(ctx.block, state, task) / 'submission.json') != record
            or state['collab']['author_versions'][key] != _version(state, task)
            or any(state['artifacts'].get(n) != e for n, e in outputs.items())):
        raise a.HarnessError('作者版本、依赖或原始提交已改变 ' + side)
    ctx.program.handoffs.verify(ctx, key, state=state)
    store = a.Store(ctx.block)
    for name, entry in outputs.items():
        path = a.artifact_path(ctx.run_dir, name)
        if path.is_symlink() or path.read_bytes() != store.get(entry['sha256']):
            raise a.HarnessError('已提交文件与锁定版本不一致 ' + name)
    sync = a.read_json(a.artifact_path(ctx.run_dir, sync_name(side)))
    if not sync['ready']:
        raise a.HarnessError('未就绪的作者不能复用 ' + side)


def interface(ctx):
    """Only reuse a peer across an unchanged, readable RTL interface and VCS file list."""
    headers = {}
    modules = 0
    store = a.Store(ctx.block)
    for path, entry in ctx.state['artifacts'].items():
        if path == 'engineering/verification/vcs.json':
            headers[path] = entry['sha256']
        elif path.startswith('engineering/design/') and path.endswith(('.sv', '.v')):
            text = quality.uncomment(store.get(entry['sha256']).decode(errors='replace'))
            ports = re.findall(r'\bmodule\s+[^;]+;', text)
            if not ports or any(not re.search(r'\b(input|output|inout)\b', h) for h in ports):
                return None
            modules += len(ports)
            headers[path] = ports
        elif path.startswith('engineering/design/') and not path.endswith(('.md', '.json')):
            return None
    return a.digest(headers) if modules else None


def select(ctx, side, origin):
    """A stale discussion or an inconclusive first repair falls back to both."""
    state = ctx.state
    data = state['collab']
    data.pop('reuse', None)
    roots = ctx.program.nodes['authors']
    if (not ctx.program.paired_reviews or side not in AUTHORS.values()
            or state['tasks']['3.sync']['status'] != 'DONE' or not data.get('author_versions')
            or data['workspace']['blocked'] or not data['messages']):
        return roots
    previous = data['messages'][-1].get('reuse', {})
    if previous.get('origin') == origin and previous.get('owner') == side:
        return roots
    peer = next(k for k in roots if AUTHORS[k] != side)
    verify(ctx, state, peer)
    contract = interface(ctx)
    if not contract:
        return roots
    data['reuse'] = dict(peer=peer, owner=side, origin=origin, round=data['round']+1, interface=contract,
                         attempt=state['tasks'][peer]['attempt'], version=data['author_versions'][peer])
    return [k for k in roots if k != peer]
