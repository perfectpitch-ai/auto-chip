"""两个 runner 的隔离参数与恢复协议测试。

这里模拟容器运行时，不宣称真实容器边界已验收；真实验证使用 isolation-probe。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

F=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(F))
from capabilities.agents import agent_runner
from capabilities.eda import eda_runner
from capabilities.artifacts import HarnessError, NeedsHuman, read_json, write_json


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.cfg={'runtime':'docker','image':'example@sha256:'+'a'*64,'network':'none',
                  'memory':'1g','cpus':'1','pids_limit':32}
        (self.root/'input').mkdir();(self.root/'work').mkdir()

    def tearDown(self):self.tmp.cleanup()

    def patches(self,module):
        return (patch.object(module.shutil,'which',return_value='/usr/bin/docker'),
                patch.object(module.os,'getuid',return_value=1000),
                patch.object(module.os,'getgid',return_value=1000))

    def test_both_runners_apply_readonly_mounts_and_resource_limits(self):
        for module in (agent_runner,eda_runner):
            with self.subTest(runner=module.JOB_KIND):
                one,two,three=self.patches(module)
                with one,two,three:
                    args=module.container_args(self.cfg,'job',[(self.root/'input','/input',True),
                                                              (self.root/'work','/work',False)],['python3','-V'])
                for flag in ('--read-only','--cap-drop','--security-opt','--memory','--cpus','--pids-limit','--user'):
                    self.assertIn(flag,args)
                self.assertTrue(any('dst=/input,readonly' in a for a in args))
                self.assertFalse(any('docker.sock' in a or 'privileged' in a for a in args))

    def test_runners_have_separate_isolation_implementations(self):
        self.assertIsNot(agent_runner.execute,eda_runner.execute)
        self.assertEqual(agent_runner.execute.__module__,'capabilities.agents.agent_runner')
        self.assertEqual(eda_runner.execute.__module__,'capabilities.eda.eda_runner')

    def test_forbidden_networks_and_unpinned_images_are_rejected(self):
        for module in (agent_runner,eda_runner):
            with patch.object(module.shutil,'which',return_value='/usr/bin/docker'):
                for network in ('host','bridge','default','container:another'):
                    cfg=dict(self.cfg,network=network)
                    self.assertTrue(module.preflight(cfg))
                self.assertTrue(module.preflight(dict(self.cfg,image='image:latest')))
                self.assertTrue(module.preflight(dict(self.cfg,network='private',network_reviewed=False)))

    def test_symlink_mount_and_root_user_rejected(self):
        link=self.root/'link';link.symlink_to(self.root/'input')
        for module in (agent_runner,eda_runner):
            one,two,three=self.patches(module)
            with one,two,three:
                with self.assertRaises(HarnessError):module.container_args(self.cfg,'job',[(link,'/input',True)],['true'])
            with patch.object(module.shutil,'which',return_value='/usr/bin/docker'),patch.object(module.os,'getuid',return_value=0):
                with self.assertRaises(NeedsHuman):module.container_args(self.cfg,'job',[],['true'])

    def test_resume_exited_container_never_creates_duplicate(self):
        for module in (agent_runner,eda_runner):
            commands=[]
            def run(args,**kwargs):
                commands.append(args)
                return subprocess.CompletedProcess(args,0,b'job log' if args[1]=='logs' else '',b'' if args[1]=='logs' else '')
            one,two,three=self.patches(module)
            record=self.root/(module.JOB_KIND+'.json')
            mounts=[(self.root/'input','/input',True),(self.root/'work','/work',False)]
            with one,two,three,patch.object(module,'inspect',side_effect=[None,{'State':{'Status':'created'}},{'State':{'Status':'exited','ExitCode':0}},{'State':{'Status':'exited','ExitCode':0}},{'State':{'Status':'exited','ExitCode':0}}]),patch.object(module.subprocess,'run',side_effect=run):
                module.execute(self.cfg,record,mounts,['true'],60)
                module.execute(self.cfg,record,mounts,['true'],60)
            self.assertEqual(sum(a[1]=='create' for a in commands),1)
            self.assertEqual(sum(a[1]=='start' for a in commands),1)
            self.assertIn(module.JOB_KIND,read_json(record)['name'])

    def test_missing_old_container_is_not_silently_restarted(self):
        for module in (agent_runner,eda_runner):
            record=self.root/(module.JOB_KIND+'-missing.json')
            one,two,three=self.patches(module)
            with one,two,three,patch.object(module,'inspect',return_value=None),patch.object(module.subprocess,'run') as run:
                args=module.container_args(self.cfg,'block-harness-'+module.JOB_KIND+'-'+module.digest({'record':str(record.resolve())})[:24],[],['true'])
                write_json(record,{'signature':module.digest(args),'state':'RUNNING'})
                with self.assertRaises(NeedsHuman):module.execute(self.cfg,record,[],['true'],60)
                run.assert_not_called()

    def test_key_only_on_stdin_and_not_resent_on_recovery(self):
        secret = b"synthetic-pipeline-key"
        record = self.root/"agent.json"
        cid = "c"*64
        created = {"Id": cid, "State": {"Status": "created"}}
        exited = {"Id": cid, "State": {"Status": "exited", "ExitCode": 0}}
        starts = []

        def run(args, **kwargs):
            self.assertNotIn(secret.decode(), " ".join(args))
            if args[1] == "create":
                self.assertIn("--interactive", args)
                self.assertEqual(args[args.index("--entrypoint")+1], "python3")
                return subprocess.CompletedProcess(args, 0, cid+"\n", "")
            if args[1] == "start":
                self.assertEqual(args[2:], ["--attach", "--interactive", cid])
                starts.append(kwargs["input"])
                return subprocess.CompletedProcess(args, 0)
            self.assertEqual(args[1], "logs")
            return subprocess.CompletedProcess(args, 0, b"event "+secret, b"error "+secret)

        a,b,c = self.patches(agent_runner)
        with a,b,c,patch.object(agent_runner, "inspect", side_effect=[None, created, exited, exited, exited]), \
                patch.object(subprocess, "run", side_effect=run):
            for _ in range(2):
                agent_runner.execute(self.cfg, record, [], ["codex"], 60, api_key=secret.decode())
        self.assertEqual(starts, [secret+b"\n"])
        for path in self.root.glob("agent.*"):
            self.assertNotIn(secret, path.read_bytes())
        self.assertIn("[REDACTED]", record.with_suffix(".stderr").read_text())
        # 同名容器已被替换，即使作业参数相同也不得向它传递凭据。
        with patch.object(agent_runner, "inspect", return_value=dict(created, Id="d"*64)), \
                patch.object(agent_runner.shutil, "which", return_value="/bin/docker"), \
                patch.object(agent_runner.os, "getuid", return_value=1000), \
                patch.object(subprocess, "run") as call:
            with self.assertRaises(NeedsHuman):
                agent_runner.execute(self.cfg, record, [], ["codex"], 60, api_key="rotated-key")
            call.assert_not_called()

    def test_bootstrap_delivers_one_key_and_closes_stdin(self):
        check = ("import os,sys; assert not sys.stdin.buffer.read(); "
                 "print(os.environ['HARNESS_SESSION_KEY'] == 'test-' + 'key')")
        cmd = [sys.executable, "-I", "-c", agent_runner._KEY_BOOTSTRAP, sys.executable, "-I", "-c", check]
        result = subprocess.run(cmd, input=b"test-key\nother\n", capture_output=True, env={}, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"True")
        bad = subprocess.run(cmd, input=b"", capture_output=True, env={}, timeout=10)
        self.assertNotEqual(bad.returncode, 0)

    def test_tool_collection_preserves_reference_integrity(self):
        work=self.root/'tool';work.mkdir()
        for name in ('tool.stdout.log','tool.stderr.log'):(work/name).write_text('')
        write_json(work/'result.json',{'status':'PASS','reason':'claimed without proof',
                   'checks':[{'id':'CHK-1','status':'PASS','evidence':['missing.log']}],'coverage':[],'selftests':[]})
        with self.assertRaises(HarnessError):eda_runner.collect_tool(work,F,10000)


if __name__=='__main__':unittest.main(verbosity=2)
