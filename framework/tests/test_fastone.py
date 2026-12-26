"""只使用临时文件、模拟进程和本地 Unix socket，不需要 Fastone、容器或站点凭据。"""
from contextlib import ExitStack, nullcontext, redirect_stderr
import io
import json
import os
from pathlib import Path
import resource
import signal
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities.agents import agent_runner, model_proxy
from capabilities.eda import eda_runner
from capabilities import fastone, fastone_bridge as bridge
from capabilities.artifacts import NeedsHuman, digest, read_json, write_json

MARKER = "offline-stdin-marker"


class FastoneTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        enter = self.stack.enter_context
        self.root = Path(enter(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.image, self.cli = self.root / "test.sif", self.root / "codex-bin"
        self.image.write_bytes(b"image")
        self.cli.write_bytes(b"binary")
        cfg = dict(runtime="singularity", image=str(self.image) + "@sha256:" + digest(b"image"),
                   cpus="2", memory="4g", pids_limit=128)
        self.agent = dict(cfg, auth_mode="config", model="offline-model", network="fastone-model",
                          api_base_url="https://gateway.example.invalid/v1", codex_sha256=digest(b"binary"))
        self.eda = dict(cfg, network="fastone-license", license_vendor_port=3051)
        self.path = self.root / "run.json"
        self.mounts = []
        for dest, ro in [("/input", True), ("/work", False), ("/codex", False)]:
            src = self.root / dest[1:]
            src.mkdir()
            self.mounts.append((src, dest, ro))
        enter(patch.dict(os.environ, {"HOME": str(self.root), "SINGULARITY_BIND": "forbidden",
                                     "SINGULARITYENV_TEST": "forbidden"}, clear=True))
        enter(patch.object(os, "getuid", return_value=1000))
        enter(patch.object(fastone.pwd, "getpwuid", return_value=SimpleNamespace(pw_name="tester")))
        enter(patch.object(os, "access", return_value=True))
        enter(patch.object(fastone, "CODEX", str(self.cli)))
        self.proxy = enter(patch.object(model_proxy, "serve", return_value=nullcontext()))
        self.relay = enter(patch.object(fastone, "relay", side_effect=lambda *args: nullcontext()))
        self.license = enter(patch.object(fastone, "_license", return_value=("192.0.2.1", 3050)))
        self.launch = enter(patch.object(subprocess, "run", side_effect=self.launch_worker))
        self.popen = enter(patch.object(subprocess, "Popen"))
        self.proc = self.popen.return_value.__enter__.return_value
        self.proc.wait.return_value = 0
        self.proc.pid = 12345
        self.kill = enter(patch.object(os, "killpg"))

    def launch_worker(self, argv, **kwargs):
        # 在模拟的启动器中实际运行调度记录读写、摘要验证和参数构造。
        self.assertEqual(read_json(self.path)["state"], "CREATING")
        env = dict(kwargs["env"])
        if argv[0] == "/usr/bin/srun":
            env["SLURM_JOB_ID"] = "789"
        with patch.dict(os.environ, env, clear=True), \
                patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(kwargs["input"]))):
            code = fastone._worker(self.path)
        return subprocess.CompletedProcess(argv, code)

    def run_agent(self, marker=MARKER):
        return agent_runner.execute(self.agent, self.path, self.mounts,
                                    agent_runner.codex_command(self.agent), 61, api_key=marker)

    def container(self):
        args, kwargs = self.popen.call_args
        argv = args[0]
        self.assertEqual(argv[:2], [fastone.SINGULARITY, "exec"])
        for flag in ("--containall", "--cleanenv", "--no-privs", "--net", "--no-home"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["cwd"], "/")
        self.assertNotIn("forbidden", str(kwargs["env"]))
        return argv, json.loads(argv[argv.index("/harness-bridge.py") + 1])

    def test_agent_proxy_gets_stdin_once_and_resume_reuses_result(self):
        result = self.run_agent()
        self.assertEqual((result["state"], result["exit_code"]), ("EXITED", 0))
        self.assertNotIn("request", result)
        for suffix in (".stdout", ".stderr", ".json"):
            self.assertEqual(self.path.with_suffix(suffix).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_agent("replacement-marker"), result)
        self.launch.assert_called_once()
        launch, kwargs = self.launch.call_args
        self.assertEqual(launch[0][0], fastone.PYTHON)
        self.assertEqual(kwargs["input"], MARKER.encode() + b"\n")
        self.assertNotIn("forbidden", str(kwargs["env"]))
        self.assertNotIn(MARKER, str((launch, kwargs["env"], self.popen.call_args, result)))
        for file in self.root.glob("run.*"):
            self.assertNotIn(MARKER.encode(), file.read_bytes())
        self.proxy.assert_called_once()
        target, url, marker, model, timeout = self.proxy.call_args.args
        self.assertEqual((target.name, url, marker, model, timeout),
                         (f"{fastone.PORT}.sock", self.agent["api_base_url"], MARKER, self.agent["model"], 61))
        argv, spec = self.container()
        self.assertIn(f'model_providers.harness.base_url="http://127.0.0.1:{fastone.PORT}/v1"', argv)
        self.assertNotIn(self.agent["api_base_url"], str(argv))
        self.assertIn(str(self.root / "input") + ":/input:ro", argv)
        self.assertIn(str(self.root / "work") + ":/work:rw", argv)
        self.assertEqual(spec["ports"], [fastone.PORT])
        self.assertIn("/input", spec["readonly"])
        self.assertIn(f"{self.cli}:/usr/local/bin/apply_patch:ro", argv)
        self.assertIn("/usr/local/bin/apply_patch", spec["readonly"])
        self.assertEqual(spec["env"]["HARNESS_SESSION_KEY"], "local-only")
        self.license.assert_not_called()
        self.agent["model"] = "changed"
        with self.assertRaises(NeedsHuman):
            self.run_agent()
        self.launch.assert_called_once()

    def test_worker_pins_the_selected_models_namespace(self):
        self.agent.update(response_model_prefixes={"offline-model": "global."})
        result = self.run_agent()
        audit = self.proxy.call_args.kwargs["audit"]
        self.assertEqual(audit["expected_model"], "global.offline-model")
        self.assertEqual(result["model_audit"], audit)

    def test_slurm_resources_and_fixed_license_targets(self):
        # 不依赖测试机是否安装 Linux 目录或 EDA 软件。
        mounts = [(self.root / "input", "/job", True), self.mounts[1]]
        with patch.object(fastone, "_bind", return_value=[]):
            result = eda_runner.execute(self.eda, self.path, mounts, ["offline-tool"], 61)
        self.assertEqual((result["slurm_id"], result["exit_code"]), ("789", 0))
        argv = self.launch.call_args.args[0]
        self.assertEqual(argv[0], "/usr/bin/srun")
        self.assertEqual(argv[argv.index("-c") + 1], "2")
        for arg in ("--mem=4G", "--time=3", "--immediate=300", "--export=NONE",
                    "--input=none", "--kill-on-bad-exit=1"):
            self.assertIn(arg, argv)
        self.assertEqual(self.launch.call_args.kwargs["input"], b"")
        container, spec = self.container()
        self.assertEqual(spec["ports"], [3050, 3051])
        self.assertEqual(spec["env"]["SNPSLMD_LICENSE_FILE"], "3050@127.0.0.1")
        self.assertNotIn("192.0.2.1", str(container))
        self.assertEqual([c.args[1] for c in self.relay.call_args_list], [("192.0.2.1", p) for p in (3050, 3051)])
        self.proxy.assert_not_called()

    def test_eda_outside_allocation_stops_before_license_lookup(self):
        request = dict(kind="eda", config=self.eda, mounts=[(self.root / "input", "/job", True)],
                       command=["offline-tool"], timeout=60, probe=False)
        with self.assertRaisesRegex(NeedsHuman, "Slurm"):
            fastone._run(request, None, self.root, self.stack)
        self.popen.assert_not_called()
        self.license.assert_not_called()
        self.relay.assert_not_called()

    def test_agent_must_have_one_gateway_and_supported_entrypoint(self):
        command = agent_runner.codex_command(self.agent)
        for args in (["codex", "exec"], ["other"] + command[1:],
                     command + ["-c", 'model_providers.harness.base_url="http://other.invalid"']):
            with self.assertRaises(NeedsHuman):
                fastone._agent_command(self.agent, args, self.root, MARKER, self.stack, 60)
        self.popen.assert_not_called()

    def test_probe_has_no_credentials_or_proxy(self):
        self.mounts.pop()
        self.assertEqual(agent_runner.execute(self.agent, self.path, self.mounts, ["python3", "-V"], 60)["exit_code"], 0)
        self.assertEqual(self.container()[1]["ports"], [])
        self.proxy.assert_not_called()
        self.license.assert_not_called()

    def test_refuse_unsafe_configuration_and_mounts(self):
        for changes in (dict(network="host"), dict(cpus="0"), dict(memory="1.5g"),
                        dict(auth_mode="auth_file"), dict(codex_sha256="unverified"), dict(image="latest")):
            self.assertTrue(fastone.preflight(dict(self.agent, **changes), "agent"))
        for changes in (dict(environment={"PATH": "/tmp"}), dict(license_vendor_port=22)):
            self.assertTrue(fastone.preflight(dict(self.eda, **changes), "eda"))
        for kind, cfg, marker in (("agent", dict(self.agent, api_key=MARKER), None), ("eda", self.eda, MARKER)):
            with self.assertRaises(NeedsHuman):
                fastone.execute(kind, cfg, self.path, self.mounts, ["tool"], 61, marker)
        link = self.root / "link"
        link.symlink_to(self.root / "input")
        for src, dst in ((link, "/input"), (self.root, "/input:rw"), (self.root, "/input,/other")):
            with self.assertRaises(NeedsHuman):
                fastone._bind(src, dst, True)
        self.assertFalse(self.path.exists())
        self.launch.assert_not_called()

    def test_changed_image_or_cli_rejected_before_start(self):
        for file in (self.image, self.cli):
            with self.subTest(file=file.name), redirect_stderr(io.StringIO()):
                original = file.read_bytes()
                self.path = self.root / (file.name + ".json")
                file.write_bytes(b"changed")
                self.assertEqual(self.run_agent()["exit_code"], 125)
                file.write_bytes(original)
        self.popen.assert_not_called()
        self.proxy.assert_not_called()

    def test_external_mode_only_passed_to_bridge_with_complete_mounts(self):
        self.agent["agent_isolation"] = "singularity"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_agent()["exit_code"], 125)
        self.popen.assert_not_called()
        self.path = self.root / "all-mounts.json"
        outbox = self.root / "outbox"
        outbox.mkdir()
        self.mounts.append((outbox, "/outbox", False))
        self.assertEqual(self.run_agent()["exit_code"], 0)
        args, spec = self.container()
        self.assertTrue(spec["external_sandbox"])
        self.assertIn("--no-init", args)
        self.assertIn("workspace-write", args)
        self.assertNotIn("danger-full-access", args)

    def test_unknown_state_blocks_duplicate_and_worker_checks_signature(self):
        self.launch.side_effect = None
        self.launch.return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaises(NeedsHuman):
            self.run_agent()
        record = read_json(self.path)
        for state in ("CREATING", "RUNNING"):
            write_json(self.path, dict(record, state=state))
            with self.assertRaises(NeedsHuman):
                self.run_agent()
        self.launch.assert_called_once()
        with self.assertRaises(NeedsHuman):
            fastone._worker(self.path)
        record["request"]["command"] = ["unexpected-command"]
        write_json(self.path, record)
        with self.assertRaises(NeedsHuman):
            fastone._worker(self.path)
        self.popen.assert_not_called()

    def test_retry_waits_for_old_job_in_either_runner(self):
        for runner in (agent_runner, eda_runner):
            path = self.root / "state/jobs" / runner.JOB_KIND / "run-1.json"
            job = dict(name="previous", runtime="singularity", state="RUNNING")
            write_json(path, job)
            with self.assertRaises(NeedsHuman):
                runner.require_quiet_jobs(self.root, "run")
            write_json(path, dict(job, state="EXITED"))
            runner.require_quiet_jobs(self.root, "run")
        self.launch.assert_not_called()

    def test_timeout_terminates_process_group_and_never_relaunches(self):
        expired = subprocess.TimeoutExpired("runtime", 61)
        self.proc.wait.side_effect = [expired, expired, -9]
        for _ in range(2):
            with self.assertRaises(NeedsHuman):
                self.run_agent()
        self.assertEqual(self.kill.call_args_list, [call(12345, signal.SIGTERM), call(12345, signal.SIGKILL)])
        self.assertEqual(read_json(self.path)["state"], "TIMEOUT")
        self.launch.assert_called_once()


class BridgeTests(unittest.TestCase):
    def test_container_privilege_mount_and_network_checks_before_execution(self):
        spec = dict(env={"NAME": "safe"}, cpus=2, memory=4096, pids=128, readonly=["/input"], ports=[16881])
        with ExitStack() as stack:
            enter = stack.enter_context
            enter(patch.object(sys, "argv", ["bridge", json.dumps(spec), "offline-tool"]))
            uid = enter(patch.object(os, "getuid", return_value=1000))
            interfaces = enter(patch.object(socket, "if_nameindex", return_value=[(1, "lo")]))
            status = enter(patch.object(Path, "read_text", return_value="NoNewPrivs: 1\nCapEff: 0\n"))
            readonly = enter(patch.object(os, "statvfs", return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
            enter(patch.object(os, "sched_getaffinity", create=True, return_value={5, 8, 9}))
            affinity = enter(patch.object(os, "sched_setaffinity", create=True))
            limits = enter(patch.object(resource, "setrlimit"))
            relay = enter(patch.object(bridge, "relay", return_value=nullcontext()))
            run = enter(patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 7)))
            for check, bad in ((uid, 0), (interfaces, [(1, "lo"), (2, "eth0")]),
                               (status, "NoNewPrivs: 0\nCapEff: 0"), (status, "NoNewPrivs: 1\nCapEff: 1"),
                               (readonly, SimpleNamespace(f_flag=0))):
                previous, check.return_value = check.return_value, bad
                with self.assertRaises(SystemExit):
                    bridge.main()
                check.return_value = previous
            run.assert_not_called()
            relay.assert_not_called()
            self.assertEqual(bridge.main(), 7)
            affinity.assert_called_once_with(0, [5, 8])
            for kind, cap in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, 128), (resource.RLIMIT_AS, 4096)):
                limits.assert_any_call(kind, (cap, cap))
            relay.assert_called_once_with(("127.0.0.1", 16881), "/run/harness/16881.sock")
            self.assertEqual(run.call_args.kwargs["env"]["NAME"], "safe")
            self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_codex_needs_pid_namespace_and_only_declared_mounts(self):
        command = ["codex", "exec", "--strict-config", "--sandbox", "workspace-write"]
        mounts = ["/", "/input", "/work", "/codex", "/outbox", "/run/harness", "/usr/local/bin/codex"]
        rows = "".join("1 2 3 4 " + path + " ro\n" for path in mounts)
        with patch.object(os, "getpid", return_value=42) as pid, patch.object(Path, "read_text", return_value=rows) as read:
            with self.assertRaises(SystemExit):
                bridge.isolated_codex(command)
            pid.return_value = 1
            for bad in [rows + "1 2 3 4 /home rw", rows.replace("/input", "/work")]:
                read.return_value = bad
                with self.assertRaises(SystemExit):
                    bridge.isolated_codex(command)
            read.return_value = rows
            self.assertEqual(bridge.isolated_codex(command)[-1], "danger-full-access")
            self.assertEqual(command[-1], "workspace-write")

    def test_local_relay_keeps_response_after_client_half_close(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as peer:
            target, source = str(Path(tmp) / "target"), str(Path(tmp) / "source")
            peer.bind(target)
            peer.listen()
            peer.settimeout(3)
            with bridge.relay(source, target), socket.socket(socket.AF_UNIX) as client:
                client.settimeout(3)
                client.connect(source)
                client.sendall(b"request")
                client.shutdown(socket.SHUT_WR)
                with peer.accept()[0] as endpoint:
                    endpoint.settimeout(3)
                    with endpoint.makefile("rb") as stream:
                        self.assertEqual(stream.read(), b"request")
                    endpoint.sendall(b"response")
                    endpoint.shutdown(socket.SHUT_WR)
                    with client.makefile("rb") as stream:
                        self.assertEqual(stream.read(), b"response")


if __name__ == "__main__":
    unittest.main()
