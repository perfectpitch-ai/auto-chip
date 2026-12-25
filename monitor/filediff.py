"""为已核实的两份 UTF-8 文本生成可逆的左右对照行，不读取工作区。"""
from collections import Counter
from difflib import SequenceMatcher
from itertools import zip_longest
import re

# 限制单次请求的计算量。源码、表格和报告中通常有大量重复行。
MAX_LINES = 16000
PAIR_LIMIT = 4096
TOKEN = re.compile(r"[A-Za-z0-9_$]+|[ \t]+|.", re.DOTALL)

# 仅匹配 stage3_verify.execution_documents 生成的固定章节及独占整行的字段。
# 元数据标记只影响默认展示，原始行、行号和增删计数始终保留。
REPORTS = {
    "documents/构建与接口检查记录.md": ("工程版本与配置", "执行证据与交接"),
    "documents/验证环境自检记录.md": ("环境版本与范围", "执行证据与交接"),
    "documents/执行结果报告.md": ("版本与执行范围", "现有证据清单"),
    "documents/覆盖率报告.md": ("版本与配置", "采集状态与证据"),
}
FIELD = re.compile(r'( +)"([^"\\]+)": ("[^"\\]*"|[1-9][0-9]*)(,?)')
DIGEST = re.compile(r'"[a-f0-9]{64}"')
ATTEMPT = re.compile(r"^(evidence/raw/3\.[34]-a)[1-9][0-9]*(/.*)")
TIMESTAMP = re.compile(r'"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)"')


def _metadata(path, lines):
    """记录去除可折叠字段后仍须严格一致的内容，不跨章节、字段或测试项匹配。"""
    if path not in REPORTS:
        return {}
    version, evidence = REPORTS[path]
    chapter = None
    fenced = False
    result = {}
    for i, raw in enumerate(lines):
        text, ending = _split(raw)
        if text.startswith("## "):
            chapter, fenced = text[3:], False
        elif text.startswith("```"):
            fenced = text == "```json"
        elif fenced and (match := FIELD.fullmatch(text)):
            indent, key, value, comma = match.groups()
            label = None
            if chapter == version:
                if key == "attempt" and value.isdecimal():
                    label = "执行编号"
                elif key in ("basis_hash", "source_fingerprint") and DIGEST.fullmatch(value):
                    label = "版本摘要"
            elif chapter == "启动和结束状态" and key == "at" and TIMESTAMP.fullmatch(value):
                label = "记录时间"
            elif chapter == "构建结果" and key == "evidence_prefix":
                if attempt := ATTEMPT.fullmatch(value[1:-1]):
                    key = attempt.groups()
                    label = "证据路径"
            elif chapter == evidence and key.startswith("evidence/") and DIGEST.fullmatch(value):
                if attempt := ATTEMPT.fullmatch(key):
                    key = attempt.groups()
                label = "证据路径与摘要"
            if label:
                result[i] = (label, chapter, key, indent, comma, ending)
    return result


def _lines(text):
    if not text:
        return []
    if text.count("\n") + (not text.endswith("\n")) > MAX_LINES:
        raise ValueError("单侧超过 16,000 行，无法在网页中对比。")
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def _affinity(line):
    """用局部字符片段配对内容接近的行，避免插入行导致整段错位。"""
    text = line.strip()
    if len(text) > 192:
        text = text[:96] + text[-96:]
    return {text[i:i+3] for i in range(len(text)-2)} or {text}


def _align(left, right, a, b, c, d):
    m, n = b - a, d - c
    if not m or not n or m*n > PAIR_LIMIT or max(m, n) > 180:
        yield from zip_longest(range(a, b), range(c, d))
        return
    # 保持原始顺序，在相同总分时优先并排。优化对齐不会改变行的增删计数。
    x = [_affinity(s) for s in left[a:b]]
    y = [_affinity(s) for s in right[c:d]]
    scores = [[0.0] * (n+1) for _ in range(m+1)]
    for i in reversed(range(m)):
        for j in reversed(range(n)):
            match = 2 * len(x[i] & y[j]) / (len(x[i]) + len(y[j]))
            scores[i][j] = max(scores[i+1][j], scores[i][j+1], scores[i+1][j+1] + match + .05)
    i = j = 0
    while i < m and j < n:
        if scores[i][j] == scores[i+1][j]:
            yield a+i, None
            i += 1
        elif scores[i][j] == scores[i][j+1]:
            yield None, c+j
            j += 1
        else:
            yield a+i, c+j
            i += 1
            j += 1
    yield from zip_longest(range(a+i, b), range(c+j, d))


def _inline(old, new, budget):
    """偶数项为普通文本，奇数项为更改的内容。长行保留公共前后缀。"""
    if old == new:
        return [old], [new]
    if max(len(old), len(new)) <= 2048:
        a, b = TOKEN.findall(old), TOKEN.findall(new)
        work = len(a)*len(b)
        if work <= min(160000, budget[0]):
            budget[0] -= work
            l, r = [""], [""]
            for tag, i, j, k, p in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if tag == "equal":
                    l[-1] += "".join(a[i:j])
                    r[-1] += "".join(b[k:p])
                else:
                    l.extend(("".join(a[i:j]), ""))
                    r.extend(("".join(b[k:p]), ""))
            if len(l) <= 129:
                return l, r
    start = end = 0
    size = min(len(old), len(new))
    while start < size and old[start] == new[start]:
        start += 1
    while end < size-start and old[-1-end] == new[-1-end]:
        end += 1
    return tuple([s[:start], s[start:len(s)-end], s[len(s)-end:]] for s in (old, new))


def _split(line):
    if line.endswith("\r\n"):
        return line[:-2], "CRLF"
    if line.endswith("\n"):
        return line[:-1], "LF"
    return line, "末尾无换行"


def render(versions):
    left, right = _lines(versions["before"]), _lines(versions["after"])
    old_meta, new_meta = (_metadata(versions["path"], side) for side in (left, right))
    rows, budget = [], [4_000_000]
    added = removed = 0
    # 较小文件保留重复括号、空行等作为锚点，重复量过大时使用标准库的高频行过滤。
    a, b = Counter(left), Counter(right)
    frequent = sum(a[k]*b[k] for k in a) > 350000
    matcher = SequenceMatcher(None, left, right, autojunk=frequent)
    for tag, i, j, k, p in matcher.get_opcodes():
        if tag == "equal":
            for u, v in zip(range(i,j), range(k,p)):
                rows.append(dict(left=u+1, right=v+1, text=_split(left[u])[0]))
            continue
        added += p-k
        removed += j-i
        for u, v in _align(left, right, i, j, k, p):
            row = dict(left=None if u is None else u+1, right=None if v is None else v+1)
            old, oe = _split(left[u]) if u is not None else ("", None)
            new, ne = _split(right[v]) if v is not None else ("", None)
            if u is not None and v is not None:
                row["old"], row["new"] = _inline(old, new, budget)
                if u in old_meta and old_meta[u] == new_meta.get(v):
                    row["metadata"] = old_meta[u][0]
            else:
                row.update(old=[old], new=[new])
            if oe != ne:
                for key, ending in (("left_end", oe), ("right_end", ne)):
                    if ending and (u is not None and v is not None or ending != "LF"):
                        row[key] = ending
            rows.append(row)
    return {key: versions[key] for key in ("name","path","change","round")} | dict(
        added=added, removed=removed, rows=rows, before_lines=len(left), after_lines=len(right),
        metadata=sum("metadata" in row for row in rows))
