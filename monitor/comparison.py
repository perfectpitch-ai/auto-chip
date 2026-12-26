"""按调度器的回退路径比较两次裁决。历史文件仅按本轮变更清单按需读取。"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

if __package__:
    from . import collab, filediff, interactions, loops, metrics as metering
else:
    import collab, filediff, interactions, loops, metrics as metering

VERSION_LIMIT = 2 * 1024 * 1024
ISSUE_ID = re.compile(r"(?<![A-Za-z0-9_-])ISSUE-(?:[0-9a-f]{16}|[0-9a-f]{12})(?![A-Za-z0-9_-])")
ISSUE_STATES = {"confirmed", "disputed", "rejected", "verified", "awaiting_evidence"}
RECORD = re.compile(r"documents/(?:设计|验证)(?:修复记录|实现问题清单|方案问题清单)\.md"
                    r"|documents/(?:详细设计方案|验证方案|接口对接问题清单)\.md")


def _reason(loop, dual=False):
    kind = loop.row["kind"]
    if loop.row.get("origin") == "scenarios":
        return "必测场景未全部执行并完成判定"
    if loop.row.get("origin") == "mutation":
        return "回归未检出全部指定变异"
    if loop.row.get("origin") in ("plan", "exit"):
        title = collab.REVIEW_GATES["3." + loop.row["origin"]]
        return f"{title}未通过，双方收到合并反馈"
    if "batch_id" in loop.row:
        issues = {key for ids in loop.origins["3.5"]["batches"].values() for key in ids}
        label = "审查批次" if loop.row.get("origin") == "audit" else "批次"
        if ["3.5", "2.units"] in loop.row["edges"]:
            return f"{label} {loop.row['batch_id']} · 先回派子模块，再重新集成"
        return f"{label} {loop.row['batch_id']} · 同一批 {len(issues)} 项问题发给设计和验证双方"
    general = {"manual": "人工处理后重新派发", "seeds": "追加种子，补充验证",
               "recheck": "验证侧需要复核" if dual else "原评审组需要复核", "repair": "实现或验证需要修复",
               "revise": "方案或接口需要修订", "supplement": "当前证据不足，需要补证"}
    statuses = {"disputed"} if kind == "recheck" else {"confirmed"}
    if dual and kind == "recheck":
        statuses.update(("confirmed", "awaiting_evidence"))
    issues = [i for d in loop.origins.values() for i in d.get("issue_decisions", [])
              if i.get("status") in statuses]
    if not issues:
        return general[kind]
    tags = {i.get("target", {}).get("feedback", {}).get("symptom") for i in issues}
    names = [v for k, v in interactions.SYMPTOMS.items() if k in tags]
    label = "项问题已确认"
    if kind == "recheck":
        label = "项问题待复核" if dual else "项争议待复核"
    return f"{len(issues)} {label}" + (" · " + "、".join(names[:3]) if names else "")


def _verdict(entries, dual=False):
    parts = []
    for source, entry in entries.items():
        action = entry.get("action")
        if not action:
            title = "等待人工处理" if source != "3.4" else "追加种子"
        elif action == "reuse":
            title = "复用批准结论"
        elif action == "advance" and source in loops.AUTHORS | {"1", "3.1", "3.2"}:
            title = "提交通过"
        elif source in loops.ASSURANCE_GATES and action in ("repair", "advance"):
            title = ("场景实测" if source == "3.4" else "变异测试") + ("未通过" if action == "repair" else "通过")
        elif source == "3.4":
            title = "回归结果已提交"
        else:
            title = interactions._decision(entry, dual) or ("进入验证侧归因" if dual else "进入评审")
        counts = entry.get("counts") or {}
        if not dual and counts and source in loops.REVIEWS and source not in collab.REVIEW_GATES:
            passed = counts.get("ready" if source == "3.5" else "approve", 0)
            title += f" · 通过票 {passed}/{sum(counts.values())}"
        parts.append((source + " " if len(entries) > 1 else "") + title)
    return " / ".join(parts) or None


def _issue_delta(before, after):
    # 按问题 ID 对照，不能用两次未结总数相减来推测新增和关闭。
    if before is None or after is None or before.keys() - after.keys():
        return None
    pending = {k for k in before if not before[k]}
    remaining = {k for k in after if not after[k]}
    return dict(before=len(pending), added=len(after.keys() - before.keys()),
                resolved=len(pending - remaining), remaining=len(remaining))


def _changes(run, ordinal, before, after, tasks):
    if before is None or after is None:
        return None
    rows = []
    paths = before.keys() | after.keys()
    for path in sorted(paths, key=lambda p: (not p.startswith("engineering/"), p)):
        old, new = before.get(path), after.get(path)
        # 只比较本轮各实际产出者的已发布成果，不把其他并发任务的改动算进来。
        if (new or old)[0] not in tasks or (new and old and new[1] == old[1]):
            continue
        change = "新增" if old is None else "移除" if new is None else "修改"
        name = path.split("/", 2)[-1] if path.startswith("engineering/") else Path(path).name
        left, right = old and old[1], new and new[1]
        identity = json.dumps([run, ordinal, path, left, right]).encode()
        summary = dict(id=hashlib.sha256(identity).hexdigest(), name=name, path=path, change=change)
        rows.append((summary, path, left, right))
    return rows


def _dispatch(state, event):
    """只在对应任务启动的检查点中按具体作业匹配。旧版批量派发仅在账本内记全每项。"""
    task_id = event.partition(":")[2]
    task = state.get("tasks", {}).get(task_id, {})
    if type(task.get("attempt")) is not int:
        return None
    job = f"{task_id}-a{task['attempt']}"
    keys = set(task.get("pool_ids", task.get("issue_ids", [])))
    if task.get("issue_id"):
        keys.add(task["issue_id"])
    if state.get("flow") == "hierarchical" and task_id == "2.units":
        book = state.get("collab", {})
        batch_id = collab.identifier(book.get("active_batch"))
        remanded = {r.get("issue_id") for r in state["hierarchy"].get("routes", [])
                    if r.get("batch_id") == batch_id and r.get("route") == "module"}
        for batch in book.get("batches", []):
            if batch.get("batch_id") == batch_id:
                for issue in batch["issues"]:
                    if issue["issue_id"] in remanded:
                        keys.update(issue.get("ledger_ids") or [issue["issue_id"]])
        return job, keys, batch_id
    if state.get("flow") in collab.FLOWS:
        return job, keys, collab.identifier(task.get("repair_origin"))
    keys.update(k for k, issue in state.get("issues", {}).items() if job in issue.get("dispatches", []))
    return job, keys


def _usage_jobs(starts, selected, tasks):
    # 重叠回路可能共享一次启动，跨轮次按同一运行内的事件序号去重。
    jobs = []
    for index, task in zip(starts, selected):
        row = tasks.get(task)
        if row is None:
            jobs.append(dict(key=index, total=None, partial=True))
        elif row["agent"]:
            usage = metering._usage([row])
            jobs.append(dict(key=index, total=usage["total"], partial=usage["partial"]))
    return jobs


class Comparisons:
    def __init__(self, read, metrics, public_path):
        self.read = read
        self.metrics = metrics
        self.public_path = public_path
        self.snapshot = lru_cache(maxsize=192)(self._snapshot)

    def _snapshot(self, run, index, event, at):
        state = interactions.checkpoint(self.read, run, index, event, at)
        # 仅缓存公开文件清单、摘要、问题状态及派发编号。原始检查点可能包括私有配置。
        files = {}
        for name, entry in state["artifacts"].items():
            path = self.public_path(name)
            if path and entry["task_id"] != "system" and loops._step(entry["task_id"]) not in loops.REVIEWS:
                if not re.fullmatch("[0-9a-f]{64}", entry["sha256"]):
                    raise ValueError
                files[path] = (entry["task_id"], entry["sha256"])
        issues = state.get("issues")
        ledger = None
        if issues is not None and all(type(i.get("resolved")) is bool for i in issues.values()):
            ledger = {k: i["resolved"] for k, i in issues.items()}
        return files, ledger, _dispatch(state, event)

    def _rounds(self, state, *, for_diff=False):
        events = state.get("events", [])
        run = state["run_id"]
        # 点击对比时重新验证检查点，不凭旧缓存授权读取历史对象。
        snapshot = self._snapshot if for_diff else self.snapshot

        def at(index):
            if index:
                event = events[index - 1]
                try:
                    return snapshot(run, index, event["event"], event["at"])
                except interactions.ERRORS:
                    pass
            return None, None, None

        def previous(decision):
            # 退回时调度器会立即使旧版本失效。文件基线必须取裁决启动快照。
            name = "task_started:" + decision["stage"] if "stage" in decision else "human_required"
            if decision.get("event") == "seed_extension_scheduled":
                name = "task_boundary:3.4"
            return next((i for i in range(len(events), 0, -1) if events[i-1]["event"] == name
                         and events[i-1]["at"] <= decision["at"]), None)

        # 跨多轮沿用的问题定位只属于首次提出该问题的评审材料。
        first = {}
        if not for_diff:
            for decision in state.get("decisions", []):
                for row in decision.get("issue_decisions", []):
                    first.setdefault((decision["stage"], row.get("issue_id")), (decision, row))

        for ordinal, loop in enumerate(loops.traces(state, self.read), 1):
            start = loop.starts[0]
            began = events[start-1]["at"]
            closed = loop.row["closed"]
            end = max(loop.returns.values(), key=lambda d: d["at"]) if closed else None
            finished = end["at"] if end else None
            selected = [(events[i-1]["event"].split(":", 1)[1], events[i-1]["at"]) for i in loop.starts]
            changes = issues = initial = ledger = None
            if closed:
                # 问题在裁决后才有开闭状态，文件则取两次失效传播前的版本。
                origin = min(loop.origins.values(), key=lambda d: d["at"])
                baseline = at(previous(origin))[0]
                boundary = next((i for i in range(start, len(events)+1) if events[i-1]["at"] >= finished), None)
                final, ledger, _ = at(boundary)
                if end["action"] in ("revise", "repair", "supplement"):
                    final = at(previous(end))[0]
                changes = _changes(run, ordinal, baseline, final, {k for k, _ in selected})
                if not for_diff:
                    initial = at(start)[1]
                    issues = _issue_delta(initial, ledger)
            links = [] if for_diff else self._issue_links(
                loop, first, changes, initial, ledger, at, previous, selected)
            yield loop, began, finished, selected, changes, issues, links

    def _issue_links(self, loop, first, changes, initial, ledger, at, previous, selected):
        # 限定在本轮起点和同组返回裁决。全局账本变化只说明开闭，不能决定归属。
        links = {}
        batch = loop.row.get("batch_id")
        if batch and "3.5" in loop.origins:
            # 账本 dispatches 存批次号。实际接收任务以各次启动快照中的批次号和问题号为准。
            label = "功能点审查问题" if loop.row.get("origin") == "audit" else "批次问题"
            for ids in loop.origins["3.5"]["batches"].values():
                for key in ids:
                    if collab.identifier(key):
                        links[key] = dict(id=key, stage="3.5", origin="confirmed", result=None, summary=label,
                                          records=[], location=None, dispatches=[], dispatched=None,
                                          added=None, closed=None)
        for side, entries in (("origin", loop.origins), ("result", loop.returns)):
            for stage, decision in entries.items():
                if batch or stage not in loops.REVIEWS:
                    continue
                for row in decision.get("issue_decisions", []):
                    key, status = row.get("issue_id"), row.get("status")
                    if not isinstance(key, str) or not ISSUE_ID.fullmatch(key) or status not in ISSUE_STATES:
                        continue
                    if side == "origin":
                        # 双 Agent 复核全部未决问题；经典流程仅复核未形成多数的争议项。
                        if loop.row["kind"] == "recheck" and status != "disputed" and "diagnosis" not in row:
                            continue
                        if status in ("rejected", "verified"):
                            continue
                    elif row.get("carried"):
                        continue  # 复核沿用的票不能算作这次的裁决
                    symptom = ((row.get("target") or {}).get("feedback") or {}).get("symptom")
                    link = links.setdefault(key, dict(id=key, stage=stage, origin=None, result=None,
                                                      summary=interactions.SYMPTOMS.get(symptom, "诊断问题" if "diagnosis" in row else "评审问题"),
                                                      records=[], location=None, dispatches=[], dispatched=None,
                                                      added=None, closed=None))
                    link[side] = status
        if not links:
            return []

        targets = {target for _, target in loop.row["edges"] if target not in loops.REVIEWS}
        if "2.units" in targets:
            targets.update(collab.AUTHORS)  # 子线返修后，顶层双方也会实际收到该批。
        jobs = [at(index)[2] for index, (task, _) in zip(loop.starts, selected)
                if loops._step(task) in targets]
        by_path = {path: (f["id"], left) for f, path, left, _ in changes or [] if left}
        widths = {}
        for key, link in links.items():
            if initial is not None and ledger is not None and key in ledger:
                link["added"] = key not in initial
                link["closed"] = initial.get(key) is False and ledger[key]
            link["dispatches"] = [job[0] for job in jobs if job and key in job[1]
                                  and (not batch or job[2] == batch)]
            if link["dispatches"] or all(jobs):
                link["dispatched"] = bool(link["dispatches"])
            if batch or not link["origin"] or not by_path:
                continue
            decision, row = first[link["stage"], key]
            loc = row.get("target", {}).get("location") or {}
            path = self.public_path(loc.get("path", "")) if isinstance(loc.get("path"), str) else None
            if path not in by_path or not all(type(loc.get(k)) is int and loc[k] > 0 for k in ("line", "column")):
                continue
            original = at(previous(decision))[0] or {}
            file_id, digest = by_path[path]
            if path not in original or original[path][1] != digest:
                continue
            if digest not in widths:
                try:
                    lines = filediff._lines(self._text(digest, "变更前"))
                    widths[digest] = [max(1, len(line.rstrip("\r\n"))) for line in lines]
                except interactions.ERRORS:
                    widths[digest] = []
            if loc["line"] <= len(widths[digest]) and loc["column"] <= widths[digest][loc["line"]-1]:
                link["location"] = dict(id=file_id, line=loc["line"], column=loc["column"])
        self._records(links, changes)
        return list(links.values())

    def _records(self, links, changes):
        """只引用本轮公开文档新增或改写的行。问题编号须完整匹配，不按需求号猜测。"""
        pattern = ISSUE_ID
        if links and any(not ISSUE_ID.fullmatch(k) for k in links):
            pattern = re.compile(r"(?<![A-Za-z0-9_.:-])(?:" + "|".join(map(re.escape, links)) + r")(?![A-Za-z0-9_.:-])")
        for info, path, left, right in changes or []:
            if not right or not RECORD.fullmatch(path):
                continue
            try:
                new = filediff._lines(self._text(right, "变更后"))
                old = filediff._lines(self._text(left, "变更前"))
            except interactions.ERRORS:
                continue
            existing = {line.strip() for line in old}
            for number, raw in enumerate(new, 1):
                text = raw.strip()
                if text in existing:
                    continue
                for key in dict.fromkeys(pattern.findall(text)):
                    if key not in links:
                        continue
                    records = links[key]["records"]
                    # 优先展示以问题号起头的修复条目，保留变更后原文行号。
                    offset = max(0, text.find(key) - 32)
                    excerpt = ("…" if offset else "") + text[offset:offset+240]
                    records.append(dict(id=info["id"], name=info["name"], line=number,
                                        text=excerpt + ("…" if len(text) > offset+240 else "")))
        for link in links.values():
            link["records"].sort(key=lambda r: ("修复记录" not in r["name"], r["text"].find(link["id"])))
            del link["records"][6:]

    def _text(self, sha, side):
        if sha is None:
            return None
        try:
            raw = self.read(f"history/objects/sha256/{sha[:2]}/{sha}", VERSION_LIMIT + 1)
        except (OSError, ValueError):
            raise ValueError(side + "文件缺失或不可读取。") from None
        if len(raw) > VERSION_LIMIT:
            raise ValueError(side + "文件超过 2 MiB，无法在线对比。")
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError(side + "文件校验失败。")
        try:
            if b"\0" not in raw:
                return raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
        raise ValueError(side + "文件不是可显示的 UTF-8 文本。")

    def versions(self, state, file_id):
        """只允许从当前运行已闭合的回路选择文件，客户端不能提交路径或对象哈希。"""
        if isinstance(file_id, str) and re.fullmatch("[0-9a-f]{64}", file_id):
            for ordinal, row in enumerate(self._rounds(state, for_diff=True), 1):
                for info, path, left, right in row[4] or ():
                    if info["id"] == file_id:
                        return dict(round=ordinal, path=path, name=info["name"], change=info["change"],
                                    before=self._text(left, "变更前"), after=self._text(right, "变更后"))
        raise FileNotFoundError("本轮文件记录不存在或已更新。")

    def collect(self, state):
        events = state.get("events", [])
        dual = state.get("flow") in ("dual", *collab.FLOWS)
        items = []
        data = None
        for loop, began, finished, selected, changes, issues, links in self._rounds(state):
            if data is None:
                data = self.metrics.collect(state)
                tasks = {(task["task"], task["started_at"]): task for stage in data["stages"]
                         for step in stage["steps"] for task in step["tasks"]}
            elapsed = metering._ms(metering._timestamp(began), metering._timestamp(finished or data["as_of"]))
            rows = [tasks[k] for k in selected if k in tasks]
            usage = metering._usage(rows)
            if len(rows) != len(selected):
                usage["partial"] = True
            files = [entry[0] for entry in changes] if changes is not None else None
            closed = loop.row["closed"]
            items.append(dict(**loop.row, reason=_reason(loop, dual), before=_verdict(loop.origins, dual),
                              after=_verdict(loop.returns, dual) if closed else None, files=files, issues=issues,
                              issue_links=links, usage_jobs=_usage_jobs(loop.starts, selected, tasks),
                              started_at=began, finished_at=finished, elapsed_ms=elapsed, usage=usage,
                              incomplete=elapsed is None or len(rows) != len(selected) or
                              (closed and (files is None or issues is None))))
        return dict(run_id=state["run_id"], updated=events[-1]["at"] if events else None, items=items)
