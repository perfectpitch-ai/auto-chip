"""Read only the existing approved mounts. Live messages have their own journal."""
from capabilities import artifacts as a


def files(block, mounts):
    for area, root in mounts.items():
        a.safe_file(block, root.relative_to(block), must_exist=False)
        if not root.is_dir():
            raise a.NeedsHuman('缺少只读输入区 '+area)
        for path in sorted(root.rglob('*')):
            name = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise a.NeedsHuman('输入包不接受符号链接')
            if path.is_dir() or (area, name) == ('input', 'live.json'):
                continue
            yield area, name, a.safe_file(block, path.relative_to(block)).read_bytes()


def verify(block, mounts, manifest):
    expected = {(row['area'], row['name']): row['ref'] for row in manifest['files']
                if (row['area'], row['name']) != ('job', 'request.json')}
    actual = {(area, name): a.digest(raw) for area, name, raw in files(block, mounts)}
    if expected != actual:
        raise a.NeedsHuman('只读输入区与已登记的作业包不一致')
