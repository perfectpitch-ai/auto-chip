"""使用本地 Unix socket 和模拟网关，不连接网络，不使用真实凭据。"""
from contextlib import redirect_stderr
import http.client
import io
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities.agents import model_proxy

KEY = "synthetic-only-key"
URL = "https://gateway.example.invalid:8443/team"
BODY = b'{"model":"test","input":"private text"}'


class ModelProxyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "model.sock"
        mock = patch.object(http.client, "HTTPSConnection")
        self.https = mock.start()
        self.addCleanup(mock.stop)
        self.upstream = self.https.return_value

    def request(self, body=BODY, route=b"POST /v1/responses", extra=b""):
        client = socket.socket(socket.AF_UNIX)
        self.addCleanup(client.close)
        client.settimeout(3)
        client.connect(str(self.path))
        client.sendall(route + b" HTTP/1.1\r\nHost: untrusted.invalid\r\n"
                       b"Content-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
                       + extra + b"\r\n" + body)
        response = http.client.HTTPResponse(client)
        self.addCleanup(response.close)
        response.begin()
        return response

    def upstream_response(self, raw):
        reader, writer = socket.socketpair()
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        writer.sendall(raw)
        reply = http.client.HTTPResponse(reader)
        reply.begin()
        self.upstream.getresponse.return_value = reply
        return writer

    def test_fixed_tls_target_and_filtered_headers(self):
        self.upstream_response(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                               b"Set-Cookie: private\r\nContent-Length: 2\r\n\r\n{}")
        with model_proxy.serve(self.path, URL, KEY, "test", 10):
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            reply = self.request(extra=b"Authorization: Bearer local\r\nCookie: untrusted\r\n")
            self.assertEqual((reply.status, reply.read()), (200, b"{}"))
            self.assertNotIn("Set-Cookie", reply.headers)
        self.assertFalse(self.path.exists())
        args, kwargs = self.https.call_args
        self.assertEqual(args, ("gateway.example.invalid", 8443))
        self.assertEqual(kwargs["timeout"], 10)
        self.assertTrue(kwargs["context"].check_hostname)
        self.assertEqual(kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
        self.upstream.request.assert_called_once_with("POST", "/team/v1/responses", BODY, {
            "Authorization": "Bearer " + KEY, "Content-Type": "application/json",
            "Accept": "application/json",
        })

    def test_stream_first_event_before_end(self):
        writer = self.upstream_response(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8"
                                        b"\r\n\r\ndata: first\n\n")
        with model_proxy.serve(self.path, URL, KEY, "test", 10):
            reply = self.request(body=b'{"model":"test","stream":true}')
            self.assertEqual(reply.readline(), b"data: first\n")
            writer.sendall(b"data: second\n\n")
            writer.shutdown(socket.SHUT_WR)
            self.assertEqual(reply.read(), b"\ndata: second\n\n")

    def chat(self, completion):
        raw = json.dumps(completion).encode()
        self.upstream_response(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                               + str(len(raw)).encode() + b"\r\n\r\n" + raw)
        audit = model_proxy.new_audit("test", wire_api="chat_completions")
        with model_proxy.serve(self.path, URL, KEY, "test", 10, audit=audit):
            reply = self.request(body=b'{"model":"test","stream":true,"input":"review fixture"}')
            data = reply.read()
        return reply.status, data, audit

    def test_chat_audits_the_upstream_reply_before_sending_events(self):
        choice = dict(finish_reason="stop", message=dict(role="assistant", content='{"ok":true}'))
        completion = dict(id="chatcmpl-1", model="test", choices=[choice],
                          usage=dict(prompt_tokens=109, completion_tokens=12, total_tokens=121))
        status, data, audit = self.chat(completion)
        self.assertEqual(status, 200)
        self.assertEqual(audit["source"], "gateway_https_chat_completions")
        self.assertEqual((audit["requests"], audit["completed"], audit["error"]), (1, 1, None))
        self.assertEqual((audit["input_tokens"], audit["output_tokens"]), (109, 12))
        self.assertEqual(self.upstream.request.call_args.args[:2], ("POST", "/team/v1/chat/completions"))
        self.assertFalse(json.loads(self.upstream.request.call_args.args[2])["stream"])
        self.assertIn(b"response.completed", data)
        for bad in (dict(completion, model="other"), dict(completion, choices=[dict(choice, finish_reason="length")]),
                    dict(completion, error={"message":KEY}), dict(completion, choices=[dict(
                        finish_reason="tool_calls", message=dict(role="assistant", tool_calls=[
                            dict(id="call_1", type="function", function=dict(name="exec_command", arguments="{}"))]))])):
            status, data, audit = self.chat(bad)
            self.assertEqual((status, data), (502, b""))
            self.assertTrue(audit["error"])
            self.assertNotIn(KEY, str(audit))

    def test_reject_before_connect(self):
        with model_proxy.serve(self.path, URL, KEY, "test", 10):
            for request in (dict(route=b"GET /v1/responses"), dict(route=b"POST //v1/responses"),
                            dict(route=b"POST /v1/responses?other"), dict(route=b"POST /v1/files"),
                            dict(body=b'{"model":"other"}'), dict(body=b'{}'),
                            dict(body=b'{"model":"other","model":"test"}'),
                            dict(extra=b"Content-Encoding: zstd\r\n"),
                            dict(extra=b"Transfer-Encoding: chunked\r\n"),
                            dict(extra=b"Content-Length: 3\r\n")):
                with self.subTest(request=request):
                    reply = self.request(**request)
                    self.assertGreaterEqual(reply.status, 400)
                    self.assertEqual(reply.read(), b"")
            with patch.object(model_proxy, "_MAX_INPUT", 4):
                self.assertEqual(self.request().status, 413)
        self.https.assert_not_called()

    def test_no_redirect_or_upstream_error_details(self):
        with redirect_stderr(io.StringIO()) as log, model_proxy.serve(self.path, URL, KEY, "test", 10):
            for status in (302, 403, 200):
                raw = (b"HTTP/1.1 %d Error\r\nContent-Type: application/json\r\n"
                       b"Location: https://other.invalid/\r\nContent-Length: %d\r\n\r\n"
                       % (status, len(KEY))) + KEY.encode()
                self.upstream_response(raw)
                reply = self.request()
                self.assertGreaterEqual(reply.status, 400)
                self.assertNotIn("Location", reply.headers)
                self.assertEqual(reply.read(), b"")
            self.upstream.connect.side_effect = OSError(KEY)
            self.assertEqual(self.request().status, 502)
        self.assertEqual(log.getvalue(), "")
        self.assertEqual(self.upstream.request.call_count, 3)

    def test_invalid_config_or_public_directory(self):
        for base, model in ((URL, ""), ("http://gateway.invalid", "test")):
            with self.assertRaises(ValueError), model_proxy.serve(self.path, base, KEY, model, 10):
                self.fail("unexpected startup")
        os.chmod(self.path.parent, 0o755)
        with self.assertRaises(ValueError), model_proxy.serve(self.path, URL, KEY, "test", 10):
            self.fail("unexpected startup")


if __name__ == "__main__":
    unittest.main()
