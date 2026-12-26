#!/usr/bin/env python3
"""独立的 Agent 大楼与办公室。只读取显式登记的 Block 的当前进度。Python 3.9+。"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socketserver
import stat
import sys
from urllib.parse import parse_qs, urlsplit

from progress import Progress

ROOT = Path(__file__).resolve().parent
STATIC = {
    "/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
    "/tower.css": ("tower.css", "text/css"), "/base.css": ("base.css", "text/css"),
    **{"/" + name + ".js": (name + ".js", "text/javascript")
       for name in ("demo", "office", "skyline", "tower", "app")},
}


def open_file(block, relative):
    """逐级打开，目录与文件均不跟随软链接。只接受单链接普通文件。"""
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("非法文件路径")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(block, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], flags, dir_fd=directory)
    finally:
        os.close(directory)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        raise ValueError("不是单链接普通文件")
    return os.fdopen(fd, "rb")


def cli_activity(stream):
    """只使用当前作业 JSONL 尾部完整事件的类型，不向页面转发日志或模型内容。"""
    start = max(0, os.fstat(stream.fileno()).st_size - 65536)
    stream.seek(start)
    lines = stream.read(65536).split(b"\n")
    # 第一行和末行可能正在被截断或追加。
    for line in reversed(lines[int(start > 0):-1]):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "item.started" and isinstance(event.get("item"), dict):
            return {"reasoning": "thinking", "command_execution": "tool",
                    "file_change": "writing", "agent_message": "output"}.get(
                        event["item"].get("type"), "processing")
        if kind == "turn.completed":
            return "collecting"
        if kind == "turn.failed":
            return "error"
        if kind in ("item.completed", "turn.started", "thread.started"):
            break
    return "processing"


def job_activity(block, run, key, attempt, prefix=""):
    job = f'{prefix}state/jobs/agent/{run}-{key}-{attempt}'
    try:
        with open_file(block, job + ".json") as stream:
            record = json.loads(stream.read(128 * 1024))
        status = record.get("state")
        if status == "EXITED":
            return "collecting" if record.get("exit_code") == 0 else "error"
        if status in ("TIMEOUT", "STOP_UNCONFIRMED"):
            return "error"
        # Docker 在整个作业期都可能保留 CREATING，且退出后才写日志。
        if record.get("runtime") == "singularity":
            if status == "CREATING":
                return "dispatched"
            if status == "RUNNING":
                with open_file(block, job + ".stdout") as stream:
                    return cli_activity(stream)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass  # 单个作业没有实时信号时，仍显示调度器的检查点。
    return "processing"


class Handler(BaseHTTPRequestHandler):
    def address_string(self):
        return super().address_string() if isinstance(self.client_address, tuple) else "local"

    def respond(self, code, value, mime="application/json"):
        content = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d+)?", self.headers.get("Host", "")):
            return self.respond(403, {"error": "请通过本机地址访问"})
        path = urlsplit(self.path).path
        if path in STATIC:
            filename, mime = STATIC[path]
            return self.respond(200, (ROOT / filename).read_bytes(), mime)
        if path != "/api/progress":
            return self.respond(404, {"error": "未找到"})
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        focus = tuple(query.get(k, [""])[0] for k in ("focus", "unit", "task"))
        if focus[0] and focus[0] not in self.server.progress.blocks:
            return self.respond(404, {"error": "未登记的 Block"})
        return self.respond(200, self.server.progress.collect(focus))

    def log_request(self, code="-", size="-"):
        pass


def block_paths(paths, listing=None, projects=None):
    """清单每行一个目录，相对路径以清单所在目录为准。只接受显式指定的目录。"""
    items = list(paths)
    if listing is not None:
        group = ""
        for line in listing.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]") and not (listing.parent / line).is_dir():
                group = line[1:-1].strip()
                if len(group) > 48 or any(c in group for c in "/\\"):
                    raise ValueError("项目名限 48 个字符，不能包含路径分隔符")
                continue
            path = listing.parent / line
            if group and projects is not None and projects.setdefault(path.resolve(), group) != group:
                raise ValueError("同一个 Block 不能同时属于两个项目")
            items.append(path)
    blocks = list(dict.fromkeys(Path(item).resolve() for item in items))
    if not blocks:
        raise ValueError("请用 --block 或 --blocks-file 指定至少一个 Block")
    for block in blocks:
        if not (block / "state").is_dir() or (block / "state").is_symlink():
            raise ValueError(f"{block} 需要指向已初始化的 Block 目录（含 state/）")
    return blocks


def create_server(blocks, port=8766, *, socket_path=None, projects=None):
    paths = block_paths(blocks)
    sources = {hashlib.sha256(os.fsencode(path)).hexdigest()[:20]: path for path in paths}
    if socket_path is None:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    else:
        # 共享服务器上只允许通过本人私有目录里的套接字访问进度。
        parent = Path(socket_path).parent.stat()
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("--socket 所在目录须归当前用户所有且权限为 0700")
        server = socketserver.ThreadingUnixStreamServer(str(socket_path), Handler)
        server.daemon_threads = True
    server.progress = Progress(sources, open_file, job_activity, projects)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", action="append", default=[], type=Path, help="已初始化的 Block 目录，可重复")
    parser.add_argument("--blocks-file", type=Path, help="UTF-8 清单，每行一个 Block 目录")
    listen = parser.add_mutually_exclusive_group()
    listen.add_argument("--port", type=int, default=8766, help="本地端口，默认 8766")
    listen.add_argument("--socket", type=Path, help="共享主机上供 SSH 转发的私有 Unix 套接字")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    try:
        projects = {}
        blocks = block_paths(args.block, args.blocks_file, projects)
        with create_server(blocks, args.port, socket_path=args.socket, projects=projects) as server:
            address = args.socket or f"http://127.0.0.1:{server.server_port}/"
            print(f"Agent 大楼 · {len(blocks)} 条流  {address}  (Ctrl+C 停止)", flush=True)
            try:
                server.serve_forever()
            finally:
                if args.socket:
                    args.socket.unlink(missing_ok=True)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
