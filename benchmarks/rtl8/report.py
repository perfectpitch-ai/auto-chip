"""Portable, offline report. No JavaScript, fonts or remote assets required."""
from html import escape
from statistics import mean

from judge import WEIGHTS, LABELS


def summarize(rows, expected=8):
    if len(rows) != expected:
        raise ValueError(f"总分固定按 {expected} 题计算")
    upstream = [r["upstream"] for r in rows if "upstream" in r]
    outcomes = [m["status"] for u in upstream for m in u.get("mutations", [])]
    acceptance = [r for r in rows if r["harness"].get("acceptance") == "PASS"]
    tb = [r["tb"] for r in rows if r.get("tb", {}).get("score") is not None]
    return dict(
        score=mean(r["score"] for r in rows),
        passed=sum(r["status"] == "pass" for r in rows),
        dimensions={k: mean(r["dimensions"][k] for r in rows if k in r["dimensions"]) for k in WEIGHTS},
        levels={str(i): mean(r["score"] for r in rows if r["level"] == i)
                for i in sorted(set(r["level"] for r in rows))},
        golden_pass=sum(u.get("golden", {}).get("status") == "pass" for u in upstream),
        directed_pass=sum(t["status"] == "pass" for u in upstream for t in u["tests"]),
        directed_valid=sum(s in ("killed","survived") for s in outcomes),
        directed_kills=outcomes.count("killed"),
        cycles=sum(g["cycles"] for r in rows for g in r["groups"]),
        detected=sum(m["status"] == "mismatch" for r in rows for m in r.get("calibration", [])),
        accepted=len(acceptance), verified=sum(r["status"] == "pass" for r in acceptance),
        false_pass=sum(r["status"] == "mismatch" for r in acceptance),
        tb_valid=len(tb), tb_killed=sum(t["killed"] for t in tb),
        lint_clean=sum(r.get("lint", {}).get("clean", False) for r in rows),
        tb_score=100 * sum(t["killed"] for t in tb) / (3*expected) if len(tb) == expected else None,
        workflow_count=sum("acceptance" in r["harness"] for r in rows),
        **{key: sum(r["harness"][key] for r in rows)
           if all(r["harness"].get(key) is not None for r in rows) else None
           for key in ("calls", "tokens", "seconds", "builds", "human_resolutions")})


STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#192f3d;background:#f3f6f7;font:14px/1.6 system-ui,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1200px;margin:auto;padding:32px 24px 60px}
header{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
header b{font-size:14px;letter-spacing:2px;color:#006c63}
header small{margin-left:auto}
h1{font-size:30px;line-height:1.25;margin:16px 0 8px;letter-spacing:-.5px;overflow-wrap:anywhere}
h2{font-size:18px;margin:28px 0 12px}h3{font-size:15px}
p,small{color:#526976}p{margin:7px 0 16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.card,details,.panel{background:white;border:1px solid #d9e2e7;border-radius:12px}
.card{padding:16px 19px;color:#466172}
.card b{display:block;color:#183949;font-size:27px;line-height:1.45}
.card:first-child{color:#a5ddd8;background:#103c42;border-color:#103c42}
.card:first-child b,.card:first-child small{color:white}
.panel{margin:14px 0;overflow:auto}
table{width:100%;white-space:nowrap;border-collapse:collapse;text-align:right}
th,td{padding:11px 13px;border-bottom:1px solid #e6edf1}
tr:last-child td{border:0}th{background:#f9fafb;color:#436070;font-weight:550}
td:first-child,th:first-child{text-align:left;padding-left:18px}
.summary td{background:#f6f9fb;font-weight:650}
.good{color:#007467}.bad{color:#b13a29}.dim{color:#647785}
td.bad{background:#fff4ee}td.good{background:#effaf6}
a{text-decoration:none;color:#1f5667}a:hover{text-decoration:underline}
.bars{display:grid;grid-template-columns:repeat(auto-fit,minmax(288px,1fr));gap:20px 32px;padding:22px}
.bars b{float:right} .bar{height:7px;background:#e2ebee;border-radius:4px;overflow:hidden;margin-top:8px}
.bar div{height:100%;background:#178578}
details{padding:14px 18px;margin-bottom:8px}summary{cursor:pointer;font-weight:600}
summary span{float:right}pre,code{font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere}
pre{background:#f3f6f7;padding:12px;border-radius:8px}
li{margin:6px 0}.note{border-left:3px solid #207770;padding-left:14px}
@media(max-width:640px){main{padding:20px 12px}h1{font-size:25px}.grid{grid-template-columns:1fr 1fr}
.card{padding:10px}.card b{font-size:22px}.bars{grid-template-columns:1fr}.bar{height:5px}}
@media print{body{background:#fff}main{padding:0}.panel{overflow:visible}th,td{padding:5px;font-size:11px}details{break-inside:avoid}}
"""

STATUS = {"missing":"未交付", "compile":"编译失败", "runtime":"运行异常", "interface":"端口不符",
          "timeout":"超时", "pass":"全过", "mismatch":"功能差异", "invalid":"输入异常", "incomplete":"记录不全"}
GROUP = dict(LABELS, exhaustive="全枚举", lanes="通道映射", saturation="饱和")


def num(value):
    return "—" if value is None else f"{value:.2f}".rstrip("0").rstrip(".")


def delta(a, b):
    if a is None or b is None:
        return ""
    d = b - a
    css = "good" if d > 0 else "bad" if d < 0 else "dim"
    return f'<span class="{css}">{d:+.2f}</span>'


def table(headers, rows):
    return ('<div class="panel"><table><thead><tr>' +
            "".join(f"<th>{x}</th>" for x in headers) +
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def tr(values):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def card(title, value, caption):
    return f'<div class="card">{title}<b>{value}</b><small>{caption}</small></div>'


def first(row):
    hit = row["first"]
    group = GROUP[row["group"]] + (f' / seed {row["seed"]}' if row["group"] == "stress" else "")
    mismatch = "，".join(f"{key} 预期 {a}，实际 {b}" for key, (a, b) in hit["diff"].items())
    pins = " ".join(f"{k}={v}" for k, v in hit["inputs"].items())
    position = "个向量" if hit["phase"] == "组合" else "拍" + hit["phase"]
    return escape(f'{group} 第 {hit["cycle"]} {position}，{mismatch}') + f'<br><code>{escape(pins)}</code>'


def detail(row):
    label = escape(row["name"] + " · " + row["title"])
    h = row["harness"]
    body = [f'<details id="{row["name"]}"><summary><span>{num(row["score"])} 分</span>{label}</summary>']
    if "source" in row:
        src = row["source"]
        body.append(f'<p>上游 {escape(src["problem"])} · {escape(src["ref"][:10])} · '
                    f'参考等级 {src["level"]} · {src["classification"]}</p>')
    if "lanes" in row["dimensions"]:
        body.append(f'<p>纯组合题另计通道映射 {num(row["dimensions"]["lanes"])} 分，'
                    f'饱和 {num(row["dimensions"]["saturation"])} 分。两项各按百分制显示。</p>')
    if "upstream" in row:
        replay = row["upstream"]
        for t in replay["tests"]:
            body.append(f'<p>{escape(t["name"])} · {escape(t["status"])}　'
                        + escape(t.get("adaptation", "")) + "　" + escape(" ".join(t.get("evidence", []))) + "</p>")
            if t.get("detail"):
                body.append("<pre>" + escape(t["detail"]) + "</pre>")
        if "golden" in replay and replay["golden"]["status"] != "pass":
            body.append("<pre>上游参考未通过 " + escape(str(replay["golden"])) + "</pre>")
    if row["detail"]:
        body.append(f'<pre>{escape(row["detail"])}</pre>')
    if "lint" in row:
        body.append("<p>Verilator -Wall 通过</p>" if row["lint"]["clean"]
                    else f'<pre>Lint 未通过\n{escape(row["lint"]["detail"])}</pre>')
    if row["groups"]:
        body.append("<p>" + "　".join(
            f'{GROUP[g["group"]]}{"/"+str(g["seed"]) if g["group"]=="stress" else ""} '
            f'{g["failed_cycles"]}/{g["cycles"]}' for g in row["groups"]) + "　（差异数 / 样本数）</p>")
        body.extend(f'<p class="note">{first(g)}</p>' for g in row["groups"] if g["first"])
    if "calibration" in row:
        body.append("<h3>外测对故障版本的首次检出</h3>")
        upstream = {x["label"]:x["status"] for x in row.get("upstream",{}).get("mutations",[])}
        for m in row["calibration"]:
            ok = m["status"] == "mismatch"
            outcome = first(m["first"]) if ok else "未有效检出 " + escape(m["detail"])
            tag = {"killed":" · 上游检出", "survived":" · 上游漏检", "incomplete":" · 上游缺证据"}
            body.append(f'<p class="note"><b>{escape(m["label"])}</b>{tag.get(upstream.get(m["label"]), "")}'
                        f' · 故障版 {num(m["score"])} 分<br>{outcome}</p>')
    if "tb" in row:
        tb = row["tb"]
        body.append(f'<h3>交付 TB 回放 · {escape(tb["detail"])}</h3>')
        for item in tb["mutations"]:
            desc = {"killed": "检出", "survived": "漏检", "incomplete": "无有效证据"}[item["status"]]
            extra = item.get("detail") or ", ".join(item.get("failed_checks", []))
            body.append(f'<p>{desc}　{escape(item["label"])}　{escape(extra)}</p>')
    if h.get("run_id"):
        binding = "题面基线已核对" if h.get("spec_verified") else "仅有交付包，题面基线未核对"
        body.append(f'<p>{escape(str(h["run_id"]))} · {binding}</p>')
        if "reported_acceptance" in h:
            body.append(f'<p>包内验收 {escape(h["reported_acceptance"])}，未计入正式验收统计。</p>')
        for target in h.get("coverage", []):
            body.append("<small>" + escape(f'{target.get("id")} 实测 {target.get("actual")}%'
                                           f'，门槛 {target.get("threshold")}%　') + "</small>")
    body.append("</details>")
    return "".join(body)


def render(out, data, old=None):
    n = len(data["cases"])
    heading = {8:"RTL8", 5:"PPT5", 6:"PPT6", 13:"RTL8 + PPT5", 14:"RTL8 + PPT6"}[n]
    s = data["summary"]
    before = old["summary"] if old else None
    calibration = data["mode"] == "selftest"
    workflow = any("run_id" in row["harness"] or "tb" in row for row in data["cases"])
    title = escape(data["label"])
    if old:
        title = escape(old["label"]) + " → " + title
    note = ("这里测的是评分器。参考 RTL 与独立模型逐个样本核对，再为每题植入 3 个单独故障。未运行 AI。"
            if calibration else "逐题比较外部端口行为。缺交付计零，未取得的流程和验证数据标为 —。")
    if not calibration and not workflow:
        note = "本报告只评 RTL，未取得 Harness 验收及 TB 回放结果。缺题计零。"
    if old:
        up, down = [], []
        for a, b in zip(old["cases"], data["cases"]):
            change = b["score"] - a["score"]
            if change:
                (up if change > 0 else down).append(escape(b["name"][:2]))
        note += f' 均分变化 {delta(before["score"], s["score"])}，{len(up)} 题提高，{len(down)} 题下降。'
        if down:
            note += '<b class="bad">请复查第 ' + "、".join(down) + ' 题。</b>'
    html = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width,initial-scale=1">',
            f'<title>{heading} · {title}</title><style>{STYLE}</style><main>',
            f'<header><b>{heading}</b> / {"评分器校准" if calibration else "独立回归"}'
            f'<small>基准 {escape(data["suite"][:12])}　·　种子 {escape(" / ".join(map(str,data["seeds"])))}</small></header>',
            f'<h1>{title}</h1><p>{note}</p><div class="grid">',
            card("RTL 均分", f'{s["score"]:.2f}', f'原 {before["score"]:.2f} 分' if old else f"{n} 题等权，满分 100"),
            card("外测全过", f'{s["passed"]} / {n}', f'原版 {before["passed"]} / {n}' if old else "所有场景无差异")]
    if calibration:
        html.extend([card("比对样本", f'{s["cycles"]:,}', "周期和组合向量，未含变异"),
                     card("故障检出", f'{s["detected"]} / {3*n}', "必须运行并出现输出差异")])
    elif workflow:
        known = s["workflow_count"]
        html.extend([card("交付 PASS 且外测全过", f'{s["verified"]} / {n}' if known else "—",
                          f'收到 {known} 份验收结果，PASS {s["accepted"]} 份'),
                     card("PASS 中发现功能差异", s["false_pass"] if known else "—", "仅统计实际比对不符"),
                     card("交付 TB 检错分", num(s["tb_score"]), f'{s["tb_valid"]} 题有效，检出 {s["tb_killed"]} 个故障')])
    elif old:
        html.extend([card("得分提高", f'{len(up)} 题', "第 " + "、".join(up) + " 题" if up else "无"),
                     card("得分下降", f'{len(down)} 题', "第 " + "、".join(down) + " 题" if down else "无")])
    if data.get("verilator"):
        caption = f'原版 {before["lint_clean"]} / {n}' if old else "Verilator -Wall"
        html.append(card("Lint 通过", f'{s["lint_clean"]} / {n}', caption))
    html.append("</div>")
    if data.get("subsets"):
        html.append(table(["题集", "原版均分", "均分", "全过", "交付与外测均过"], [
            tr([label, num(old["subsets"][key]["score"]) if old else "—", num(part["score"]),
                f'{part["passed"]} / {count}', num(part["verified"]) if part["workflow_count"] else "—"])
            for key, label, count in [("rtl8","原 8 题",8), (f"ppt{n-8}","PPTBench 扩展",n-8)]
            for part in [data["subsets"][key]]]))
    if data.get("replay_upstream"):
        html.append(f'<h2>上游定向回放</h2><p>本地 Icarus 运行题包测试，{s["directed_pass"]} / {data["directed_total"]} 项通过。'
                    '第 14 题仅调整波形导出。此处单列，不计入本地 RTL 均分。</p>')
        if calibration:
            selected = [r for r in data["cases"] if "source" in r]
            local = sum(m["status"] == "mismatch" for r in selected for m in r["calibration"])
            total = 3 * len(selected)
            html.append(f'<p>上游参考通过独立模型 {s["golden_pass"]} / {len(selected)} 题。'
                        f'同一组 {total} 个故障中，本地外测检出 {local} 个，上游定向检出 {s["directed_kills"]} 个，'
                        f'漏检 {s["directed_valid"]-s["directed_kills"]} 个，缺证据 {total-s["directed_valid"]} 个。'
                        '这些故障由本地题库预设，检出率只适用于这组样本。</p>')
            rows = []
            for row in selected:
                replay = row["upstream"]
                tests, faults = replay["tests"], replay.get("mutations", [])
                missed = "、".join(escape(m["label"]) for m in faults if m["status"] == "survived")
                rows.append(tr([row["name"][:2] + "　" + escape(row["title"]),
                                f'{sum(t["status"]=="pass" for t in tests)} / {len(tests)}',
                                f'{sum(m["status"]=="killed" for m in faults)} / 3',
                                f'{sum(m["status"]=="mismatch" for m in row["calibration"])} / 3',
                                missed or "—"]))
            html.append(table(["扩展题", "上游定向通过", "上游检出", "本地检出", "上游定向漏检"], rows))
    html.append('<h2>维度得分</h2>')
    if data.get("comb_weights"):
        html.append('<p>组合逻辑采用单独的维度权重。时序、复位均分只统计适用题目。</p>')
    html.append('<div class="panel bars">')
    for k, w in WEIGHTS.items():
        score = s["dimensions"][k]
        diff = delta(before["dimensions"][k], score) if old else ""
        html.append(f'<div><b>{num(score)}　{diff}</b>{LABELS[k]} <small>权重 {w}%</small>'
                    f'<div class="bar"><div style="width:{score}%"></div></div></div>')
    html.append("</div><h2>逐题结果</h2>")
    headers = ["题目", "难度"] + (["原分", "变化"] if old else []) + ["RTL 分", "结论", *LABELS.values()]
    rows = []
    for i, row in enumerate(data["cases"]):
        cells = [f'<a href="#{row["name"]}">{row["name"][:2]}　{escape(row["title"])}</a>', f'L{row["level"]}']
        if old:
            a = old["cases"][i]["score"]
            cells += [num(a), delta(a, row["score"])]
        cells += [f'<b>{num(row["score"])}</b>', STATUS[row["status"]]]
        values = "".join('<td class="dim">—</td>' if x is None else
                         f'<td class="{"good" if x == 100 else "bad"}">{num(x)}</td>'
                         for x in (row["dimensions"].get(k) for k in WEIGHTS))
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + values + "</tr>")
    html.append(table(headers, rows))
    html.append("<p>" + "　 · 　".join(f"L{k} 均分 {num(v)}" for k, v in s["levels"].items()) + "</p>")
    if not calibration and workflow:
        html.append("<h2>流程与验证</h2>")
        if old:
            fields = dict(passed="外测全过题数", accepted="验收 PASS 题数", verified="两项均过题数",
                          false_pass="PASS 中功能差异", tb_score="TB 检错分", calls="Agent 调用总数",
                          tokens="输入与输出 Token 合计", seconds="各题历时之和（秒）",
                          builds="3.3 调度总数", human_resolutions="人工决策总数")
            html.append(table(["观察项", "原版", "新版"], [
                tr([label, num(before[k]), num(s[k])]) for k, label in fields.items()
                if any(x[k] is not None for x in (before,s)) and
                (k not in ("accepted","verified","false_pass") or before["workflow_count"] or s["workflow_count"])]))
        rows = []
        for row in data["cases"]:
            h, tb = row["harness"], row.get("tb", {})
            values = [row["name"][:2], escape(str(h.get("workflow_id") or h.get("flow", "—"))), escape(str(h.get("acceptance","—"))),
                      num(tb.get("score")), *[num(h.get(k)) for k in ("calls","tokens","seconds","builds","human_resolutions")]]
            rows.append(tr(values))
        html.append(table(["题号","流程","验收","TB 分","调用次数","Token","历时（秒）","3.3 调度","人工决策"], rows))
    html.append("<h2>逐题证据</h2><p>展开查看各组错拍数与首次差异。输入和输出按原始位型显示。</p>")
    html.extend(detail(row) for row in data["cases"])
    html.append('<h2>计分口径</h2><p>每组需逐样本核对题面规定的有效输出。压力组按通过种子占比计分。'
                + ('第 1 题边界分由定向与全枚举平分。' if n >= 8 else '') +
                '场景分按权重相加，任何功能差异都会取消该题的全过标记。'
                '交付 TB、覆盖率和运行成本独立观察。有限向量通过不能证明形式等价、可综合性或时序收敛。</p>')
    html.append(f'<small>{escape(data["iverilog"])}　·　{heading}</small></main></html>')
    (out / "index.html").write_text("".join(html), encoding="utf-8")
