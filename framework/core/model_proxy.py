"""每个 Agent 独占一个 Unix socket。仅宿主向固定的 Responses 网关提供凭据。"""
from contextlib import closing, contextmanager, suppress
import http.client
from http.server import BaseHTTPRequestHandler
import json
import math
import os
from pathlib import Path
import re
import socket
import socketserver
import ssl
import threading
from urllib.parse import urlsplit

from . import agent_auth

_MAX_INPUT = 8 * 1024 * 1024
_MAX_OUTPUT = 32 * 1024 * 1024


def new_audit(model, *, prefix=""):
    """宿主独占。只保留规范 ID、次数和计量值，不记录响应正文、请求头或错误消息。"""
    return dict(source="gateway_https_responses", requested_model=model, expected_model=prefix+model, actual_model=None,
                model_version=None, requests=0, completed=0, error=None,
                input_tokens=None, output_tokens=None, cost=None)


def _completion(audit, payload, header_model, key, *, stream):
    """只从 TLS 上游的完整结束事件取身份。拒绝重复字段及流内重复结束事件。"""
    try:
        data = json.loads(payload, object_pairs_hook=agent_auth._unique_fields)
    except (ValueError, RecursionError):
        audit["error"] = "malformed_response"
        return
    if stream:
        if not isinstance(data, dict):
            audit["error"] = "malformed_response"
            return
        if data.get("type") in ("error", "response.failed", "response.incomplete"):
            audit["error"] = "upstream_failure"
            return
        metadata = data.get("response")
        if isinstance(metadata, dict) and metadata.get("model", audit["expected_model"]) != audit["expected_model"]:
            audit["error"] = "unexpected_model"
        if data.get("type") != "response.completed":
            return
        data = metadata
    if not isinstance(data, dict) or data.get("status") != "completed":
        audit["error"] = "incomplete_response"
        return
    model, version = data.get("model"), data.get("model_version")
    if not agent_auth.model_id(model) or key in model:
        audit["error"] = "missing_model"
        return
    if version is not None and (not agent_auth.model_id(version) or key in version):
        audit["error"] = "invalid_model_version"
        return
    if header_model and header_model != [model]:
        audit["error"] = "conflicting_model_header"
    if audit["completed"] and (model, version) != (audit["actual_model"], audit["model_version"]):
        audit["error"] = "model_changed"
    if model != audit["expected_model"]:
        audit["error"] = "unexpected_model"
    audit.update(actual_model=model, model_version=version, completed=audit["completed"] + 1)
    usage = data.get("usage")
    for name in ("input_tokens", "output_tokens"):
        value = usage.get(name) if isinstance(usage, dict) else None
        total = 0 if audit["completed"] == 1 else audit[name]
        audit[name] = total + value if total is not None and type(value) is int and 0 <= value < 2**63 else None
    # 仅累计网关明示的美元用量。任一轮缺失时不估价，也不把未知记作零。
    usd = usage.get("cost_usd") if isinstance(usage, dict) else None
    prior = 0 if audit["completed"] == 1 else (audit["cost"] or {}).get("value")
    audit["cost"] = ({"currency": "USD", "value": prior + usd}
                     if prior is not None and type(usd) in (int, float) and 0 <= usd < 2**63 else None)


class _Server(socketserver.UnixStreamServer):
    # 单路、单请求连接，避免容器耗尽宿主线程。退出时中断正在等待的读写。
    incoming = outgoing = None
    timeout = 0.1

    def run(self):
        while not self.stopped.is_set():
            self.handle_request()

    def process_request(self, request, client_address):
        self.incoming = request
        try:
            request.settimeout(min(self.limit, 15))
            if not self.stopped.is_set():
                super().process_request(request, client_address)
        finally:
            self.incoming = self.outgoing = None

    def handle_error(self, request, client_address):
        # 禁止 socketserver 输出带请求或网关内容的异常。
        pass


class _Responses(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self._headers(code, length=0)

    def _headers(self, code, content_type=None, length=None):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Connection", "close")
        if content_type:
            self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_POST(self):
        # BaseHTTPRequestHandler 会把 // 开头的路径规范化，同时检查原始请求行。
        if self.requestline not in ("POST /v1/responses HTTP/1.1", "POST /v1/responses HTTP/1.0"):
            return self.send_error(404)
        if ("Transfer-Encoding" in self.headers or "Content-Encoding" in self.headers
                or len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(415)
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,10}", sizes[0]):
            return self.send_error(400)
        size = int(sizes[0])
        if size > _MAX_INPUT:
            return self.send_error(413)
        body = self.rfile.read(size)
        if len(body) != size:
            return self.send_error(400)
        try:
            data = json.loads(body.decode("utf-8"), object_pairs_hook=agent_auth._unique_fields)
        except (ValueError, RecursionError):
            return self.send_error(400)
        if not isinstance(data, dict) or data.get("model") != self.server.model:
            self.server.audit["error"] = "unexpected_request_model"
            return self.send_error(403)
        streaming = data.get("stream", False)
        if not isinstance(streaming, bool):
            return self.send_error(400)
        self._forward(body, "text/event-stream" if streaming else "application/json")

    def _forward(self, body, mime):
        server = self.server
        audit = server.audit
        audit["requests"] += 1
        previous = audit["completed"]
        target = server.target
        started = False
        try:
            # HTTPSConnection 直接连接配置的网关，不继承代理，也不跟随重定向。
            with closing(http.client.HTTPSConnection(
                    target.hostname, target.port, timeout=min(120, server.limit),
                    context=server.tls)) as upstream:
                upstream.connect()
                server.outgoing = upstream.sock
                if server.stopped.is_set():
                    return
                upstream.request("POST", target.path + "/responses", body, {
                    "Authorization": "Bearer " + server.key,
                    "Content-Type": "application/json", "Accept": mime,
                })
                with upstream.getresponse() as reply:
                    if reply.status != 200:
                        audit["error"] = "gateway_http_%d" % reply.status
                        return self.send_error(reply.status if 400 <= reply.status < 600 else 502)
                    if (reply.headers.get_content_type() != mime
                            or "Content-Encoding" in reply.headers
                            or (reply.length or 0) > _MAX_OUTPUT):
                        return self.send_error(502)
                    secret = server.key.encode("ascii")
                    header_model = reply.headers.get_all("OpenAI-Model", [])
                    if mime == "application/json":
                        payload = reply.read(_MAX_OUTPUT + 1)
                        if len(payload) > _MAX_OUTPUT or reply.length or secret in payload:
                            return self.send_error(502)
                        _completion(audit, payload, header_model, server.key, stream=False)
                        started = True
                        self._headers(200, mime, len(payload))
                        return self.wfile.write(payload)
                    # 按行转发 SSE，避免等待整个响应；凭据不含换行。
                    remaining = _MAX_OUTPUT
                    while not server.stopped.is_set():
                        line = reply.readline(min(remaining, _MAX_INPUT) + 1)
                        if not line or len(line) > min(remaining, _MAX_INPUT) or secret in line:
                            if not started:
                                self.send_error(502)
                            return
                        if not started:
                            started = True
                            self._headers(200, mime)
                        if line.startswith(b"data:"):
                            payload = line[5:].strip()
                            if payload and payload != b"[DONE]":
                                _completion(audit, payload, header_model, server.key, stream=True)
                        self.wfile.write(line)
                        remaining -= len(line)
        except (OSError, http.client.HTTPException, ValueError):
            if not started:
                self.send_error(502)
        finally:
            if audit["completed"] != previous + 1 and not audit["error"]:
                audit["error"] = "missing_or_duplicate_completion"


@contextmanager
def serve(socket_path, base_url, key, model, timeout, *, audit=None):
    """调用方为本任务新建私有临时目录，容器只读挂载该目录。"""
    path = Path(socket_path)
    parent = path.parent.stat()
    if (not path.is_absolute() or path.parent.is_symlink()
            or parent.st_uid != os.getuid() or parent.st_mode & 0o077):
        raise ValueError("模型代理须使用当前用户的私有目录")
    target = urlsplit(agent_auth.base_url(base_url))
    agent_auth._check_key(key)
    if not isinstance(model, str) or not model.strip() or not model.isprintable():
        raise ValueError("模型代理需要明确的模型 ID")
    if not isinstance(timeout, (float, int)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("模型代理需要正数超时")
    # 保留系统信任库与主机名验证，不从环境启用 SSLKEYLOGFILE 会话密钥日志。
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_default_certs()
    with _Server(str(path), _Responses) as server:
        try:
            path.chmod(0o600)
            server.target, server.key, server.model = target, key, model
            server.audit = audit if audit is not None else new_audit(model)
            server.limit, server.tls = timeout, tls
            server.stopped = threading.Event()
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                yield path
            finally:
                server.stopped.set()
                for sock in (server.incoming, server.outgoing):
                    if sock is not None:
                        with suppress(OSError):
                            sock.shutdown(socket.SHUT_RDWR)
                thread.join(timeout=1)
                if thread.is_alive():
                    server.audit["error"] = "proxy_not_stopped"
        finally:
            path.unlink(missing_ok=True)
