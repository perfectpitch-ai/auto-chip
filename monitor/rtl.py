"""只读提取已发布 Verilog/SystemVerilog 的模块声明与例化，不运行编译器或预处理器。"""
from collections import Counter
import hashlib
import re

MAX_FILES = 64
MAX_FILE_BYTES = 256 * 1024  # 与源文件预览的范围一致，不截断后解析
MAX_BYTES = 2 * 1024 * 1024
MAX_TOKENS = 80000
MAX_ITEMS = 12000  # 限制一次响应中的模块、端口、实例及连接数量

_IDENT = re.compile(r"[a-zA-Z_][a-zA-Z_0-9$]*|\\\S+")
_DIRECTIONS = {"input", "output", "inout"}
_CLOSE = {"(": ")", "[": "]", "{": "}"}
_SKIP = {"function": "endfunction", "task": "endtask", "class": "endclass", "specify": "endspecify",
         "property": "endproperty", "sequence": "endsequence", "covergroup": "endgroup"}
_KEYWORDS = set("""
always always_ff always_comb always_latch initial final begin end fork join join_any join_none
if else case casex casez endcase default return generate endgenerate for foreach while do repeat
wait forever assign force release disable assert assume cover restrict property expect bind
automatic static localparam parameter const wire tri logic integer bit byte int shortint longint
signed unsigned reg var real string time typedef struct enum union import export virtual
input output inout ref module and nand or nor xor xnor not buf bufif0 bufif1 notif0 notif1
""".split())

# 注释、字符串和属性均作为独立 token，不能把其中的 module、括号等误当成代码。
_LEX = re.compile(
    r'(?P<skip>\s+|//[^\n]*|/\*.*?(?:\*/|\Z)|\(\*(?!\s*\)).*?(?:\*\)|\Z))'
    r'|(?P<directive>`(?:timescale|default_nettype|include|define|undef|ifdef|ifndef|else|elsif|endif|'
    r'line|resetall|celldefine|endcelldefine)\b(?:\\\n|[^\n])*)'
    r'|"(?:\\.|[^"\\])*(?:"|\Z)|\\\S+|`?[A-Za-z_$][A-Za-z_0-9$]*|[0-9][A-Za-z_0-9]*|.',
    re.DOTALL)


def _tokens(text, warnings):
    values, lines, close, stack = [], [], {}, []
    line = 1
    for match in _LEX.finditer(text):
        token = match.group()
        if match.lastgroup == "directive":
            if token.split()[0] in ("`include", "`define", "`ifdef", "`ifndef", "`elsif"):
                warnings.add("未展开宏和 include，也未判定条件编译分支。")
        elif not match.lastgroup:
            if token.startswith("`"):
                warnings.add("未展开宏和 include，也未判定条件编译分支。")
            i = len(values)
            if i >= MAX_TOKENS or len(token) > 4096 or (len(token) > 512 and _IDENT.fullmatch(token)):
                raise ValueError
            if token in _CLOSE:
                stack.append(i)
            elif token in (")", "]", "}"):
                if not stack or _CLOSE[values[stack[-1]]] != token:
                    raise ValueError
                close[stack.pop()] = i
            values.append(token)
            lines.append(line)
        line += token.count("\n")
    if stack:
        raise ValueError
    return values, lines, close


def _parts(tokens, close, start, stop):
    """仅按同层逗号切分，保留空接线。"""
    if start == stop:
        return
    pos = start
    while pos < stop:
        if tokens[pos] == ",":
            yield start, pos
            start = pos + 1
        pos = close.get(pos, pos) + 1
    yield start, stop


def _ports(tokens, lines, close, start, stop):
    # ANSI 端口与传统声明共用。遇到新方向时重置位宽，逗号后的同类端口继承位宽。
    direction, width = None, ""
    for a, b in _parts(tokens, close, start, stop):
        if a < b and tokens[a] in _DIRECTIONS:
            direction, width = tokens[a], ""
            a += 1
        pos, name, ranges = a, None, []
        while pos < b and tokens[pos] != "=":
            if tokens[pos] == "[":
                ranges.append((pos, "".join(tokens[pos:close[pos]+1])))
            elif tokens[pos] in (".", "ref", "interface"):
                raise ValueError
            elif _IDENT.fullmatch(tokens[pos]):
                name = pos
            pos = close.get(pos, pos) + 1
        if name is None or not direction or tokens[name] in _KEYWORDS:
            raise ValueError
        # 非打包数组的维度只属于本端口，不能传给逗号之后的同类端口。
        if name > a:
            width = "".join(r for p, r in ranges if p < name)
        declared = width + "".join(r for p, r in ranges if p > name)
        if len(declared) > 256:
            raise ValueError
        yield dict(name=tokens[name], direction=direction, width=declared, line=lines[name], uses=[])


def _connections(tokens, close, start, stop, warnings):
    for n, (a, b) in enumerate(_parts(tokens, close, start, stop), 1):
        port = "#" + str(n)
        if a < b and tokens[a] == ".":
            if a + 1 == b:
                raise ValueError
            port = tokens[a+1]
            if port == "*":
                warnings.add("通配端口 .* 按原文显示，未推断隐式接线。")
            elif not _IDENT.fullmatch(port):
                raise ValueError
            if a + 2 == b:
                a += 1  # .clk 与 .clk(clk) 等价
            elif tokens[a+2] == "(" and close[a+2] == b-1:
                a, b = a+3, b-1
            else:
                raise ValueError
        value = "".join(tokens[a:b])
        if len(value) > 512:
            warnings.add("较长的连接表达式已缩略。")
            value = value[:511] + "…"
        yield dict(port=port, signal=value)


def _instances(tokens, lines, close, start, stop, warnings):
    """匹配 type [#(...)] name [(数组维度)] (...) [, name2 (...)] ;。"""
    module = tokens[start]
    pos = start+1
    if tokens[pos:pos+2] == ["#", "("]:
        pos = close[pos+1]+1
    items = []
    while pos < stop and _IDENT.fullmatch(tokens[pos]) and tokens[pos] not in _KEYWORDS:
        name = pos
        pos += 1
        while pos < stop and tokens[pos] == "[":
            pos = close[pos]+1
        if pos >= stop or tokens[pos] != "(":
            break
        end = close[pos]
        if end+1 >= stop or tokens[end+1] not in (";", ","):
            break
        if name+1 != pos:
            warnings.add("实例数组和生成循环仅列源码中的声明，未展开。")
        items.append(dict(name=tokens[name], module=module, line=lines[name],
                          connections=list(_connections(tokens, close, pos+1, end, warnings))))
        if tokens[end+1] == ";":
            return end+2, items
        pos = end+2
    return start+1, []


def _module(tokens, lines, close, start, end, file_id, warnings):
    pos = start+1
    if tokens[pos] in ("automatic", "static"):
        pos += 1
    name = tokens[pos]
    if not _IDENT.fullmatch(name):
        raise ValueError
    pos += 1
    if tokens[pos:pos+2] == ["#", "("]:
        pos = close[pos+1]+1
    legacy, ports, instances = [], [], []
    if tokens[pos] == "(":
        last = close[pos]
        if tokens[pos+1] in _DIRECTIONS:
            ports.extend(_ports(tokens, lines, close, pos+1, last))
        else:
            for a, b in _parts(tokens, close, pos+1, last):
                if b-a != 1 or not _IDENT.fullmatch(tokens[a]):
                    raise ValueError
                legacy.append(tokens[a])
        pos = last+1
    if tokens[pos] != ";" or pos >= end:
        raise ValueError
    pos += 1
    begin = pos
    declaration = set()
    generated = False
    while pos < end:
        word = tokens[pos]
        if word in _SKIP and tokens[pos-1] not in ("assert", "assume", "cover", "restrict"):
            pos = tokens.index(_SKIP[word], pos+1, end)+1
        elif word in _DIRECTIONS and legacy:
            last = tokens.index(";", pos, end)
            ports.extend(_ports(tokens, lines, close, pos, last))
            declaration.update(range(pos, last+1))
            pos = last+1
        elif word in ("generate", "genvar") or (word == "for" and tokens[pos+2:pos+3] == ["genvar"]):
            generated = True
            pos += 1
        elif _IDENT.fullmatch(word) and word not in _KEYWORDS and tokens[pos-1] not in (".", "bind"):
            pos, items = _instances(tokens, lines, close, pos, end, warnings)
            if items and generated:
                warnings.add("实例数组和生成循环仅列源码中的声明，未展开。")
            instances.extend(items)
        else:
            pos = close.get(pos, pos)+1
    by_name = {p["name"]: p for p in ports}
    if len(by_name) != len(ports):
        raise ValueError
    if legacy:
        if set(legacy) != set(by_name) or len(legacy) != len(ports):
            raise ValueError
        ports = [by_name[k] for k in legacy]
    for i in range(begin, end):
        if i in declaration or tokens[i] not in by_name:
            continue
        if tokens[i-1] == "." and tokens[i+1] not in (",", ")"):
            continue  # .formal(actual) 的 formal 属于子模块
        uses = by_name[tokens[i]]["uses"]
        if len(uses) < 20 and (not uses or uses[-1] != lines[i]):
            uses.append(lines[i])
    return dict(name=name, line=lines[start], end_line=lines[end], file_id=file_id, ports=ports, instances=instances)


def _parse(text, file_id, warnings):
    tokens, lines, close = _tokens(text, warnings)
    i = 0
    while i < len(tokens):
        if tokens[i] != "module" or (i and tokens[i-1] == "extern"):
            i += 1
            continue
        end = tokens.index("endmodule", i+1)
        if "module" in tokens[i+1:end]:
            raise ValueError
        try:
            yield _module(tokens, lines, close, i, end, file_id, warnings)
        except (IndexError, KeyError, ValueError):
            warnings.add("部分模块语法不支持，已跳过相应声明。")
        i = end+1


def collect(state, files, read):
    """只信任当前运行的已发布文件清单，版本不一致时不使用工作区替代。"""
    run = state.get("run_id")
    events = state.get("events", [])
    modules, warnings = [], set()
    result = dict(run_id=run, updated=events[-1]["at"] if events else None, modules=modules, warnings=[])
    if not run or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", run):
        return result
    total = count = size = 0
    for item in files:
        path = item["path"]
        if (not re.fullmatch(r"engineering/design/(?:[^/.][^/]*/)*[^/.][^/]*\.(?:svh?|vh?)", path, re.I)
                or not path.startswith("engineering/design/") or "\\" in path or item.get("delivery")):
            continue
        if count >= MAX_FILES or total >= MAX_BYTES or size >= MAX_ITEMS:
            warnings.add("设计文件或结构数量超过读取上限，仅显示部分结果。")
            break
        limit = min(MAX_FILE_BYTES, MAX_BYTES-total)
        count += 1
        try:
            raw = read(f"runs/{run}/{path}", limit+1)
            total += len(raw)
            if len(raw) > limit:
                warnings.add("部分设计文件超过读取上限，已跳过。")
                continue
            if hashlib.sha256(raw).hexdigest() != item.get("sha"):
                warnings.add("部分设计文件与当前发布版本不符，已跳过。")
                continue
            if b"\x00" in raw:
                raise ValueError
            for module in _parse(raw.decode("utf-8-sig"), item["id"], warnings):
                size += 1 + len(module["ports"]) + sum(1+len(i["connections"]) for i in module["instances"])
                if size > MAX_ITEMS:
                    warnings.add("设计文件或结构数量超过读取上限，仅显示部分结果。")
                    break
                modules.append(module)
        except (OSError, ValueError):
            warnings.add("部分设计文件无法读取或解析，已跳过。")
    names = Counter(module["name"] for module in modules)
    if len(names) < len(modules):
        warnings.add("存在同名模块，已略过无法唯一确定的定义。")
        modules[:] = [m for m in modules if names[m["name"]] == 1]
    known = {module["name"]: module["ports"] for module in modules}
    for module in modules:
        for instance in module["instances"]:
            ports = known.get(instance["module"])
            if ports is None:
                warnings.add("部分实例未找到唯一的模块定义，位置端口以序号标注。")
            for n, connection in enumerate(instance["connections"]):
                if ports is not None and connection["port"].startswith("#") and n < len(ports):
                    connection["port"] = ports[n]["name"]
    result["warnings"] = sorted(warnings)
    return result
