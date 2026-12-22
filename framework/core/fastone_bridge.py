"""Fastone 容器入口和定向转发。容器仅有 loopback，目标由宿主固定。"""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import resource
import selectors
import signal
import socket
import socketserver
import subprocess
import sys
import threading


@contextmanager
def relay(listen, destination):
    """仅连接固定的本地 socket 或许可服务器，不接收用户指定的转发目标。"""
    slots = threading.BoundedSemaphore(24)

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            if not slots.acquire(blocking=False):
                return
            try:
                upstream = socket.socket(socket.AF_UNIX if isinstance(destination, str) else socket.AF_INET)
                with upstream, selectors.DefaultSelector() as selector:
                    upstream.settimeout(12)
                    upstream.connect(destination)
                    self.request.settimeout(60)
                    upstream.settimeout(60)
                    selector.register(self.request, selectors.EVENT_READ, upstream)
                    selector.register(upstream, selectors.EVENT_READ, self.request)
                    while selector.get_map():
                        events = selector.select(300)
                        if not events:
                            break
                        for key, _ in events:
                            data = key.fileobj.recv(65536)
                            if data:
                                key.data.sendall(data)
                            else:
                                selector.unregister(key.fileobj)
                                key.data.shutdown(socket.SHUT_WR)
            except OSError:
                return
            finally:
                slots.release()

    server_type = socketserver.ThreadingUnixStreamServer if isinstance(listen, str) else socketserver.ThreadingTCPServer
    with server_type(listen, Handler) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


def isolated_codex(command):
    """只有站点明确选用外部沙箱且完成边界核验，才将隔离交给 Singularity。"""
    if os.getpid() != 1 or command[:5] != ["codex", "exec", "--strict-config", "--sandbox", "workspace-write"]:
        raise SystemExit("Expected isolated Codex PID namespace")
    allowed = {"/", "/sys", "/proc", "/dev", "/tmp", "/var/tmp", "/etc/resolv.conf",
               "/etc/passwd", "/etc/group", "/etc/hosts", "/.singularity.d/actions",
               "/input", "/work", "/codex", "/outbox", "/run/harness",
               "/usr/local/bin/codex", "/usr/local/bin/apply_patch", "/harness-bridge.py"}
    mounts = {row.split()[4] for row in Path("/proc/self/mountinfo").read_text().splitlines()}
    if (not {"/input", "/work", "/codex", "/outbox", "/run/harness", "/usr/local/bin/codex"} <= mounts
            or any(m not in allowed and not m.startswith(("/dev/", "/proc/", "/sys/")) for m in mounts)):
        raise SystemExit("Unexpected mounts in Codex sandbox")
    # 站点旧内核无法嵌套 bubblewrap。该参数只在已隔离的 PID 1 内产生，不在宿主执行。
    return command[:4] + ["danger-full-access"] + command[5:]


def main():
    spec = json.loads(sys.argv[1])
    if os.getuid() == 0 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Fastone requires non-root execution with only a loopback interface")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    if int(status["NoNewPrivs"]) != 1 or int(status["CapEff"], 16) != 0:
        raise SystemExit("Unexpected process privileges")
    for target in spec["readonly"]:
        if not os.statvfs(target).f_flag & os.ST_RDONLY:
            raise SystemExit("Expected read-only mount: " + target)
    command = sys.argv[2:]
    if spec.get("external_sandbox"):
        command = isolated_codex(command)
    if os.getpid() == 1:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    env = dict(HOME="/tmp", TMPDIR="/tmp", PATH="/usr/local/bin:/usr/bin:/bin", LANG="C.UTF-8")
    env.update(spec["env"])
    cores = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, cores[:spec["cpus"]])
    for key, value in [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_AS, spec["memory"]),
                       (resource.RLIMIT_NPROC, spec["pids"])]:
        resource.setrlimit(key, (value, value))
    with ExitStack() as stack:
        for port in spec["ports"]:
            stack.enter_context(relay(("127.0.0.1", port), "/run/harness/%d.sock" % port))
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
