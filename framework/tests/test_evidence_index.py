"""Secondary metadata index, rebuild, privacy and corrupt object detection."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capabilities import artifacts as a, evidence
from engine.controller import Controller


class Index(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()/'block'
        self.ctl = Controller(self.block, ROOT)
        self.ctl.initialize('synthetic', flow='classic')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-01 offline')
        self.ctl.start()
        self.db = self.block/'state/evidence.sqlite'
        self.path = 'evidence/raw/3.4-a1/simulate-c-1/tool.stdout.log'
        task = self.ctl.state['tasks']['3.4']
        task['result'] = dict(reports=[dict(tool='simulate', evidence_prefix=self.path.rsplit('/',1)[0]+'/',
                                            result=dict(status='FAIL', seed=1, config='c', reason='private-reason'))])
        self.sha = self.ctl.artifact(self.path, b'private-raw-line', task)['sha256']
        self.ctl.save('task_boundary:3.4')

    def test_identity_filters_recovery_and_verification(self):
        record = evidence.query(self.block, tool='simulate', task_id='3.4', status='FAIL', verify=True)
        self.assertTrue(record['current'])
        self.assertEqual(record['verified'], 1)
        self.assertEqual(record['records'][0]['attrs']['seed'], 1)
        self.assertEqual(evidence.query(self.block, seed=1, config='c', verify=True), record)
        self.assertEqual(evidence.query(self.block, seed=2)['records'], [])
        self.assertEqual(record['records'][0]['kind'], 'log')
        self.assertEqual(evidence.query(self.block, tool="x' OR '1'='1")['records'], [])
        self.assertNotIn(b'private-', self.db.read_bytes())
        before = evidence.query(self.block, verify=True)
        self.ctl._publish_checkpoint()
        self.assertEqual(evidence.query(self.block, verify=True), before)
        self.db.unlink()
        evidence.rebuild(self.block)
        self.assertEqual(evidence.query(self.block, verify=True), before)
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        path = a.Store(self.block).base/self.sha[:2]/self.sha
        a.atomic_write(path, b'tampered')
        self.assertEqual(evidence.query(self.block, sha256=self.sha, verify=True)['corrupt'], [self.path])

    def test_verification_streams_large_logs_without_loading_entire_object(self):
        entry = self.ctl.artifact('evidence/large.log', b'1234' * 600000, self.ctl.state['tasks']['3.4'])
        self.ctl.save('task_boundary:3.4')
        with patch.object(a.Store, 'get', side_effect=AssertionError('whole file read')):
            record = evidence.query(self.block, sha256=entry['sha256'], verify=True)
        self.assertEqual((record['verified'], record['corrupt']), (1, []))

    def test_changed_attempt_and_rebase_keep_old_refs(self):
        task = self.ctl.state['tasks']['3.4']
        task.update(attempt=2)
        self.ctl.artifact(self.path, 'second', task)
        self.ctl.save('task_boundary:3.4')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-02 revised')
        self.ctl.resume('private-resolution', accept_changes=True)
        before = evidence.query(self.block)
        self.assertTrue(before['current'])
        self.assertTrue(any(r['name']=='human_resolution' for r in before['records']))
        self.assertEqual([r['attempt'] for r in evidence.query(self.block, kind='log')['records']], [2,1])
        self.assertNotIn(b'private-resolution', self.db.read_bytes())
        evidence.rebuild(self.block)
        self.assertEqual(evidence.query(self.block), before)

    def test_secondary_failure_and_interrupted_rebuild_never_destroy_authority(self):
        previous = self.db.read_bytes()
        with patch.object(evidence, '_connect', side_effect=sqlite3.OperationalError('test')), \
                self.assertWarns(RuntimeWarning):
            self.ctl.save('paused')
        self.assertFalse(evidence.query(self.block)['current'])
        self.assertEqual(Controller(self.block, ROOT).state, self.ctl.state)
        path = self.block/'state/checkpoints/00000001.json'
        a.write_json(path, dict(a.read_json(path), run_id='wrong'))
        with self.assertRaises(a.HarnessError):
            evidence.rebuild(self.block)
        self.assertEqual(self.db.read_bytes(), previous)

    def test_absent_index_rebuilds_automatically_from_prior_snapshots(self):
        self.db.unlink()
        self.ctl.save('paused')
        self.assertTrue(evidence.query(self.block)['current'])
        self.assertEqual(evidence.query(self.block, sha256=self.sha, verify=True)['verified'], 1)
        before = self.db.read_bytes()
        a.write_json(self.block/'state/checkpoints/00000001.json', {})
        with self.assertRaises(a.HarnessError):
            evidence.rebuild(self.block)
        self.assertEqual(self.db.read_bytes(), before)

    def test_read_only_and_symlink_guard(self):
        before = self.db.read_bytes()
        evidence.query(self.block)
        self.assertEqual(self.db.read_bytes(), before)
        self.db.unlink()
        self.db.symlink_to(self.block/'state/state.json')
        with self.assertRaises(a.HarnessError):
            evidence.query(self.block)
        with self.assertRaises(a.HarnessError):
            evidence.rebuild(self.block)
