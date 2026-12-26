"""Chat 评审转换使用合成 JSON，不请求模型或运行任何命令。"""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities.agents import reviewer_chat as bridge

MODEL = "gemini-4-neon"


def tool(name):
    return dict(type="function", name=name, description="fixture", parameters=dict(type="object"), strict=False)


def completion(content='{"status":"COMPLETE"}', calls=None, reason="stop"):
    msg = dict(role="assistant", content=content, tool_calls=calls, reasoning_content="private reasoning")
    return dict(id="chatcmpl-test", object="chat.completion", model=MODEL, created=123,
                choices=[dict(index=0, message=msg, finish_reason=reason)])


def call(i, name="exec_command", args='{"cmd":"cat /input/task.json"}'):
    return dict(id=f"call_{i}", type="function", function=dict(name=name, arguments=args))


class ReviewerChatTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(model=MODEL, stream=True, instructions="Review.",
                         tools=[tool("exec_command"), tool("write_stdin"), tool("request_user_input"),
                                tool("view_image"), dict(type="custom", name="apply_patch")],
                         text=dict(format=dict(type="json_schema", name="review", strict=True,
                                               schema=dict(type="object", required=["task_id"]))),
                         input=[dict(type="message", id=f"m{i}", role=role,
                                     content=[dict(type="input_text", text=f"part-{i}")])
                                for i, role in enumerate(("developer", "user", "user"))])

    def test_codex_request_and_schema(self):
        before = copy.deepcopy(self.data)
        chat = bridge.request(self.data)
        self.assertEqual(self.data, before)
        self.assertFalse(chat["stream"])
        self.assertEqual(chat["model"], MODEL)
        self.assertEqual([t["function"]["name"] for t in chat["tools"]], ["exec_command", "write_stdin"])
        self.assertEqual([m["role"] for m in chat["messages"]], ["system", "system", "user", "user"])
        self.assertEqual([m["content"] for m in chat["messages"][1:]], ["part-0", "part-1", "part-2"])
        self.assertIn("Review.", chat["messages"][0]["content"])
        self.assertIn('"required":["task_id"]', chat["messages"][0]["content"])
        self.assertNotIn("tools", bridge.request(dict(input="text", model=MODEL)))

    def test_image_input_never_fetches_urls(self):
        parts = self.data["input"][-1]["content"]
        image = dict(type="input_image", image_url="data:image/png;base64,iVBORw0KGgo=")
        parts.append(image)
        content = bridge.request(self.data)["messages"][-1]["content"]
        self.assertEqual(content[0], dict(type="text", text="part-2"))
        self.assertEqual(content[1]["image_url"]["url"], image["image_url"])
        for url in ("https://example.invalid/a.jpg", "file:///tmp/x", "data:image/png;base64,***", None):
            image["image_url"] = url
            with self.assertRaises(ValueError):
                bridge.request(self.data)

    def test_round_trip_parallel_tool_calls_and_history(self):
        calls = [call(7), call(8, "write_stdin", '{"session_id":1,"chars":""}')]
        data = completion(None, calls=calls, reason="tool_calls")
        events, usage = bridge.response(data)
        self.assertIsNone(usage)
        self.assertNotIn("private reasoning", json.dumps(events))
        output = events[-1]["response"]["output"]
        self.assertEqual(len({o["id"] for o in output}), 2)
        for i, item in enumerate(output):
            added, delta, done, final = events[1+4*i:5+4*i]
            self.assertEqual(added["item"]["arguments"], "")
            self.assertEqual(delta["delta"], calls[i]["function"]["arguments"])
            self.assertEqual(done["arguments"], delta["delta"])
            self.assertEqual(final["item"], item)
            self.assertEqual(item["call_id"], calls[i]["id"])
            self.assertEqual(item["id"], delta["item_id"])
        self.data["input"] += [dict(type="reasoning", summary=["private"])] + output
        for i in (8, 7):
            self.data["input"].append(dict(type="function_call_output", call_id=f"call_{i}", output=f"result{i}"))
        chat = bridge.request(self.data)
        self.assertNotIn("private", json.dumps(chat))
        assistant, first, second = chat["messages"][-3:]
        self.assertEqual(assistant["tool_calls"], calls)
        self.assertEqual(first, dict(role="tool", tool_call_id="call_8", content="result8"))
        self.assertEqual(second["tool_call_id"], "call_7")

    def test_reject_incomplete_or_unsupported_history(self):
        fn = dict(type="function_call", name="exec_command", call_id="a", arguments="{}")
        result = dict(type="function_call_output", call_id="a", output="result")
        for extra in ([fn], [result], [fn, fn], [fn, result, fn, result], [fn, dict(result, call_id="b")],
                      [dict(fn, name="shell"), result], [dict(type="item_reference", id="old")],
                      [dict(role="user", content=[dict(type="input_file", file_id="id")])]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                bridge.request(dict(self.data, input=self.data["input"] + extra))
        for extra in (dict(previous_response_id="x"), dict(text=dict(format=dict(type="image"))),
                      dict(tool_choice="required"), dict(input=[]), dict(input=[None])):
            with self.assertRaises(ValueError):
                bridge.request(dict(self.data, **extra))

    def test_final_text_identity_and_usage(self):
        data = completion('```json\n{"内容":42}\n```')
        data.update(model_version="v1", usage=dict(prompt_tokens=4, completion_tokens=3, total_tokens=7,
                                                   cost_usd=0.01, reasoning_tokens=2))
        events, usage = bridge.response(data)
        self.assertEqual(usage, dict(input_tokens=4, output_tokens=3, total_tokens=7, cost_usd=0.01))
        self.assertEqual([e["sequence_number"] for e in events], list(range(len(events))))
        self.assertEqual([e["type"] for e in events], ["response." + s for s in (
            "created", "output_item.added", "content_part.added", "output_text.delta", "output_text.done",
            "content_part.done", "output_item.done", "completed")])
        self.assertNotIn("reasoning", json.dumps(events))
        self.assertEqual(events[0]["response"]["output"], [])
        final = events[-1]["response"]
        self.assertEqual((final["model"], final["status"], final["model_version"]), (MODEL, "completed", "v1"))
        self.assertEqual(final["usage"], usage)
        self.assertEqual(final["output"], [events[-2]["item"]])
        self.assertEqual(final["output"][0]["content"][0]["text"], events[3]["delta"])
        self.assertEqual(events[3]["delta"], '{"内容":42}')
        self.assertEqual(bridge.response(dict(data, usage={"prompt_tokens": 0}))[1], dict(input_tokens=0))
        self.assertIsNone(bridge.response(completion())[1])

    def test_reject_errors_ambiguous_calls_and_truncation(self):
        valid = completion()
        bad = [None, {}, dict(valid, choices=[]), dict(valid, model=None), dict(valid, error={"code": 401}),
               dict(valid, choices=valid["choices"] * 2), completion(""), completion(reason="tool_calls"),
               completion(reason="length"), completion(reason="content_filter"), completion(calls=[call(1)]),
               dict(valid, usage=dict(prompt_tokens=True)), dict(valid, usage=dict(completion_tokens=-1))]
        for calls in ([call(1), call(1)], [call(1, name="apply_patch")], [dict(call(1), id=None)],
                      [call(1, args="[]")], [call(1, args='{"x":2,"x":3}')], [call(1, args='{')]):
            bad.append(completion(None, calls, "tool_calls"))
        for example in bad:
            with self.subTest(data=example), self.assertRaises(ValueError):
                bridge.response(example)


if __name__ == "__main__":
    unittest.main()
