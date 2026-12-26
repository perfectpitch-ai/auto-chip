"""无状态评审协议转换。只处理已挂载的输入、工具历史和完整的单选回复。"""
import base64
import json
import re

from capabilities.agents.agent_auth import _unique_fields, model_id

_TOOLS = ("exec_command", "write_stdin", "shell")


def _require(test):
    if not test:
        raise ValueError("unsupported reviewer payload")


def _content(content, *, images=False):
    if isinstance(content, str):
        return content
    _require(isinstance(content, list) and content)
    parts = []
    for part in content:
        _require(isinstance(part, dict))
        if part.get("type") in ("input_text", "output_text", "text"):
            _require(isinstance(part.get("text"), str))
            parts.append(dict(type="text", text=part["text"]))
        else:
            # 不让上游解析文件引用或从任意网址取图。
            url = part.get("image_url")
            _require(images and part.get("type") == "input_image" and isinstance(url, str))
            header, _, encoded = url.partition(",")
            _require(header in ("data:image/png;base64", "data:image/jpeg;base64") and encoded)
            base64.b64decode(encoded, validate=True)
            parts.append(dict(type="image_url", image_url=dict(url=url)))
    if all(p["type"] == "text" for p in parts):
        return "\n".join(p["text"] for p in parts)
    return parts


def _call(call_id, function):
    _require(model_id(call_id) and isinstance(function, dict) and function.get("name") in _TOOLS)
    arguments = function.get("arguments")
    _require(isinstance(arguments, str))
    parsed = json.loads(arguments, object_pairs_hook=_unique_fields)
    _require(isinstance(parsed, dict))
    json.dumps(parsed, allow_nan=False)
    return dict(id=call_id, type="function", function=dict(name=function["name"], arguments=arguments))


def _history(items, available):
    if isinstance(items, str):
        return [dict(role="user", content=items)]
    _require(isinstance(items, list))
    messages, pending, seen = [], set(), set()
    for item in items:
        _require(isinstance(item, dict))
        kind = item.get("type", "message")
        if kind == "reasoning":
            continue
        if kind == "function_call":
            cid = item.get("call_id")
            call = _call(cid, item)
            _require(cid not in seen and item["name"] in available)
            if not pending:
                messages.append(dict(role="assistant", content=None, tool_calls=[]))
            _require(messages[-1]["role"] == "assistant")
            messages[-1]["tool_calls"].append(call)
            pending.add(cid)
            seen.add(cid)
        elif kind == "function_call_output":
            cid = item.get("call_id")
            _require(isinstance(cid, str) and cid in pending)
            messages.append(dict(role="tool", tool_call_id=cid, content=_content(item.get("output"))))
            pending.remove(cid)
        else:
            role = item.get("role")
            _require(not pending and kind == "message" and role in ("system", "developer", "user", "assistant"))
            messages.append(dict(role="system" if role == "developer" else role,
                                 content=_content(item.get("content"), images=role == "user")))
    _require(messages and not pending)
    return messages


def request(data):
    """将 Codex 携带的完整上下文转为一次非流式 Chat 请求。"""
    _require(isinstance(data, dict) and model_id(data.get("model")) and not data.get("previous_response_id"))
    instructions = data.get("instructions", "")
    text = data.get("text", {})
    _require(isinstance(instructions, str) and isinstance(text, dict))
    fmt = text.get("format", {"type": "text"})
    _require(isinstance(fmt, dict) and fmt.get("type") in ("text", "json_schema"))
    if fmt["type"] == "json_schema":
        schema = fmt.get("schema")
        _require(isinstance(schema, dict) and schema)
        instructions += ("\n你是独立评审。仅用提供的工具只读检查 /input 授权材料，不改写工程或输入。"
                         "若 /input/task.json 的 outputs 为空，严禁写文件。若指定交付报告，"
                         "用 exec_command 将报告写入 /outbox 下指定路径。"
                         "工具调用结束后，最终回复只输出符合以下 Schema 的 JSON 对象，"
                         "不加 Markdown 围栏、前后说明或思维过程。\n"
                         + json.dumps(schema, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    tools = {}
    _require(isinstance(data.get("tools", []), list))
    for tool in data.get("tools", []):
        _require(isinstance(tool, dict))
        name = tool.get("name")
        if tool.get("type") != "function" or name not in _TOOLS:
            continue
        _require(name not in tools and isinstance(tool.get("parameters"), dict)
                 and isinstance(tool.get("description", ""), str))
        allowed = {k: tool[k] for k in ("name", "description", "parameters") if k in tool}
        tools[name] = dict(type="function", function=allowed)
    messages = _history(data.get("input"), tools)
    if instructions:
        messages.insert(0, dict(role="system", content=instructions))
    chat = dict(model=data["model"], messages=messages, stream=False)
    choice = data.get("tool_choice", "auto")
    _require(choice in ("auto", "none"))
    if tools and choice == "auto":
        chat.update(tools=list(tools.values()), tool_choice="auto")
    return chat


def _usage(raw):
    if raw is None:
        return None
    _require(isinstance(raw, dict))
    usage = {}
    for src, dst in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"),
                     ("total_tokens", "total_tokens")):
        if src in raw:
            _require(type(raw[src]) is int and 0 <= raw[src] < 2**63)
            usage[dst] = raw[src]
    if "cost_usd" in raw:
        cost = raw["cost_usd"]
        _require(type(cost) in (int, float) and 0 <= cost < 2**63)
        usage["cost_usd"] = cost
    return usage or None


def response(data):
    """只转换完整的单条 Chat 回复。保留上游身份和明示用量，不转发推理字段。"""
    _require(isinstance(data, dict) and data.get("error") is None and model_id(data.get("model"))
             and model_id(data.get("id")) and data.get("object", "chat.completion") == "chat.completion")
    choices = data.get("choices")
    _require(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict))
    choice = choices[0]
    reason, message = choice.get("finish_reason"), choice.get("message")
    _require(choice.get("error") is None and isinstance(message, dict) and message.get("role") == "assistant"
             and message.get("error") is None and not message.get("refusal") and not message.get("function_call"))
    calls = message.get("tool_calls")
    content = message.get("content")
    usage = _usage(data.get("usage"))
    events, output = [], []
    envelope = dict(id="resp_" + data["id"], object="response", model=data["model"])
    if "model_version" in data:
        envelope["model_version"] = data["model_version"]
    if type(data.get("created")) is int:
        envelope["created_at"] = data["created"]

    def emit(event, **fields):
        events.append(dict(type="response." + event, sequence_number=len(events), **fields))

    emit("created", response=dict(envelope, status="in_progress", output=[]))
    if reason == "tool_calls":
        _require(isinstance(calls, list) and calls)
        seen = set()
        for index, raw in enumerate(calls):
            _require(isinstance(raw, dict) and raw.get("type") == "function")
            call = _call(raw.get("id"), raw.get("function"))
            _require(call["id"] not in seen)
            seen.add(call["id"])
            func = call["function"]
            item = dict(type="function_call", id=f'fc_{data["id"]}_{index}', call_id=call["id"],
                        name=func["name"], arguments="", status="in_progress")
            ref = dict(output_index=index, item_id=item["id"])
            emit("output_item.added", output_index=index, item=item)
            emit("function_call_arguments.delta", **ref, delta=func["arguments"])
            emit("function_call_arguments.done", **ref, name=func["name"], arguments=func["arguments"])
            output.append(dict(item, status="completed", arguments=func["arguments"]))
            emit("output_item.done", output_index=index, item=output[-1])
    else:
        _require(reason == "stop" and calls in (None, []) and isinstance(content, str) and content.strip())
        fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*)\r?\n```", content.strip(), re.I | re.S)
        if fenced:
            content = fenced[1].strip()
            _require(content)
        item = dict(type="message", id="msg_" + data["id"], role="assistant", status="in_progress", content=[])
        part = dict(type="output_text", text="", annotations=[])
        ref = dict(output_index=0, item_id=item["id"], content_index=0)
        emit("output_item.added", output_index=0, item=item)
        emit("content_part.added", **ref, part=part)
        emit("output_text.delta", **ref, delta=content)
        emit("output_text.done", **ref, text=content)
        emit("content_part.done", **ref, part=dict(part, text=content))
        output.append(dict(item, status="completed", content=[dict(part, text=content)]))
        emit("output_item.done", output_index=0, item=output[-1])
    emit("completed", response=dict(envelope, status="completed", output=output, usage=usage))
    return events, usage
