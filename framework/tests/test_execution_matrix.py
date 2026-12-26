"""Offline execution-boundary tests. No VCS binary, container, or licensed environment required."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from adapters import vcs_adapter as vcs
from capabilities import artifacts as a
from capabilities.eda import eda_runner as runner, execution_matrix as matrix
from tools.tool_driver import normalize


class ExecutionMatrixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = a.Store(self.root)
        tools = {t: dict(command=["python3", "/adapters/vcs_adapter.py"], enabled=True, timeout_seconds=30)
                 for t in vcs.TOOLS}
        self.state = dict(run_id="unit", artifacts={}, baseline=dict(inputs={"spec": self.store.put("SPEC-001")},
                          configs=dict(project=dict(max_evidence_bytes=100000), tools=dict(tools=tools))))
        self.spec = dict(
            requirements=[dict(id="SPEC-001", source="spec", checks=["CHK"])], required_checks=["CHK"],
            required_tools=["simulate", "coverage"],
            required_selftests=[dict(id=m, mode=m, expected_checker="CHK") for m in vcs.MODES],
            regression_matrix=[dict(config="default", seeds=[1, 2]), dict(config="wide", seeds=[1])],
            coverage_targets=[dict(id=c+"-"+k, kind=k, config=c, threshold=90, requirement_id="SPEC-001")
                              for c in ("default", "wide") for k in ("code", "functional")])
        self.put("contracts/acceptance.json", self.spec)
        self.put("engineering/verification/vcs.json", dict(
            top="tb", sources=["design/dut.sv", "verification/tb.sv"], dut_modules=["dut"],
            config_tops=dict(default="tb", wide="tb_wide")))
        self.put("engineering/design/dut.sv", "module dut; endmodule")
        self.put("engineering/verification/tb.sv", "module tb; endmodule\nmodule tb_wide; endmodule")
        self.jobs = []
        self.case = ""

    def put(self, name, data):
        sha = self.store.put(data if isinstance(data, str) else json.dumps(data))
        self.state["artifacts"].setdefault(name, {"name": name})["sha256"] = sha
        path = a.artifact_path(self.root / "runs/unit", name)
        self.store.materialize(sha, path)

    def load(self, name):
        return json.loads(self.store.get(self.state["artifacts"][name]["sha256"]))

    def fake_process(self, argv, cwd, stdout, **kwargs):
        job = self.jobs[-1]
        tool = argv[0]
        if self.case == "timeout":
            raise subprocess.TimeoutExpired(argv, 30)
        if self.case in ("license", "compile", "crash"):
            stdout.write({"license": b"Error-[LIC] License checkout failed",
                          "compile": b"Error-[SE] Syntax error in src_0000.sv",
                          "crash": b"process crashed"}[self.case])
            return subprocess.CompletedProcess(argv, 17)
        if tool == "vcs":
            if "config" in job:
                self.assertEqual(argv[argv.index("-top")+1], "tb" if job["config"] == "default" else "tb_wide")
            (cwd / "simv").write_bytes(b"offline")
            (cwd / "simv").chmod(0o700)
            if "-cm" in argv:
                (cwd / "simv.vdb").mkdir()
                (cwd / "simv.vdb/db").write_text("build")
            stdout.write(b"compiled")
        elif tool == "urg":
            db = Path(argv[argv.index("-dir")+1])
            self.assertEqual((db / "db").read_text(), job["config"] + str(job["seed"]))
            (cwd / "urgReport").mkdir()
            low = self.case == "low" and job["seed"] == 2
            (cwd / "urgReport/dashboard.txt").write_text(
                "Total Coverage Summary\nSCORE LINE GROUP\n99 %d 100\n" % (84 if low else 96))
            stdout.write(b"reported")
        else:
            mode = next(x.split("=")[1] for x in argv if x.startswith("+HARNESS_MODE="))
            if mode == "simulate":
                config, seed = job["config"], job["seed"]
                self.assertIn("+HARNESS_CONFIG=" + config, argv)
                self.assertIn("+HARNESS_SEED=" + str(seed), argv)
                self.assertIn("+ntb_random_seed=" + str(seed), argv)
                (cwd / "simv.vdb/db").write_text(config + str(seed))
                stdout.write(f"clock {seed*100}\nHARNESS_RUN {config} {seed}\n".encode())
                stdout.write(f"HARNESS_WITNESS SPEC-001 CHK {seed+1}\n".encode())
                if self.case != "no_stimulus":
                    sampled = "00A" if seed == 1 else ("a" if self.case == "same" else "b")
                    stdout.write(f"HARNESS_STIMULUS {sampled}\n".encode())
            if mode in ("simulate", "positive"):
                stdout.write(b"HARNESS_CHECK CHK FAIL\n" if mode == "simulate" and self.case == "mismatch"
                             else b"HARNESS_CHECK CHK PASS\n")
            else:
                stdout.write(f"HARNESS_INJECT {mode}\nHARNESS_DETECTED CHK\n".encode())
            stdout.write(f"HARNESS_DONE {mode}\n".encode())
        return subprocess.CompletedProcess(argv, 0)

    def execute(self, config, record_path, mounts, command, timeout, env):
        paths = {dst: Path(src) for src, dst, ro in mounts}
        job = a.read_json(paths["/job"] / "job.json")
        self.jobs.append(job)
        work = paths["/work"]
        with patch.object(vcs.subprocess, "run", side_effect=self.fake_process):
            result = vcs.Adapter(work).execute(job, paths["/source"], paths.get("/upstream/simulate"))
        a.write_json(work / "result.json", normalize(result, int(result["status"] != "PASS")))
        for suffix in ("stdout", "stderr"):
            (work / f"tool.{suffix}.log").touch()
        return {"exit_code": 0}

    def stage(self, task, attempt=1, **kwargs):
        item = dict(id=task, attempt=attempt, basis_hash="0"*64, sources=["engineering:*"])
        with patch.object(runner, "preflight", return_value=[]), patch.object(runner, "execute", self.execute):
            result, entries = runner.run(self.root, FRAMEWORK, self.state, item, **kwargs)
        self.state["artifacts"].update(entries)
        return result

    def gate(self):
        return runner.acceptance_gate(self.root, self.state)

    def both(self):
        self.assertEqual(self.stage("3.3")["status"], "PASS")
        self.stage("3.4")
        return self.gate()

    def test_resume_cannot_pick_up_untracked_design_modules(self):
        key = 'engineering/verification/vcs.json'
        self.put(key, dict(self.load(key), sources=['design/*.sv', 'verification/tb.sv']))
        path = self.root / 'workspaces/eda/unit/3.3-a1/source/engineering/design/stale.sv'
        a.atomic_write(path, 'module stale; endmodule')
        result = self.stage('3.3')
        self.assertEqual(result['status'], 'INFRA_ERROR')
        self.assertIn('冻结清单之外', result['reason'])
        self.assertFalse(self.jobs)

    def test_complete_matrix_binds_distinct_tops_seeds_and_coverage_databases(self):
        gate = self.both()
        self.assertTrue(gate["passed"], gate)
        self.assertEqual(len(self.jobs), 8)
        self.assertEqual(len(gate["matrix_results"]), 3)
        self.assertEqual(len(gate["coverage_results"]), 6)
        self.assertEqual(gate["measures"]["default-code"], 96)
        self.state["additional_seeds"] = {"wide": [7]}
        self.assertFalse(self.gate()["passed"])
        self.stage("3.4", 2, combinations=[("wide", 7)])
        self.assertEqual([(j["tool"], j["seed"]) for j in self.jobs[-2:]], [("simulate", 7), ("coverage", 7)])
        self.assertFalse(self.gate()["passed"], "incremental output alone must not cover old combinations")

    def test_declared_combinations_must_be_complete_and_unique(self):
        for seeds in ([1, 1], [], [True], [0], [2**31]):
            spec = copy.deepcopy(self.spec)
            spec["regression_matrix"][0]["seeds"] = seeds
            with self.assertRaises(a.HarnessError):
                matrix.validate_matrix(spec)
        for key in ("regression_matrix", "coverage_targets"):
            spec = copy.deepcopy(self.spec)
            spec[key].pop()
            with self.assertRaises(a.HarnessError):
                matrix.validate_matrix(spec)

    def test_run_extension_reuses_prior_evidence_and_rechecks_duplicate_stimuli(self):
        self.assertTrue(self.both()["passed"])
        self.state["baseline"].update(hash="baseline", framework_hash="framework")
        artifacts = self.state["artifacts"]
        for attempt, seed in ((2, 7), (3, 8)):
            prior = {k: artifacts.pop(k) for k in list(artifacts) if k.startswith("evidence/raw/3.4-")}
            self.state["additional_seeds"] = {"wide": list(range(7, seed+1))}
            self.state["seed_extension"] = dict(
                baseline="baseline", framework="framework", prior_evidence=prior,
                fingerprint=runner.source_fingerprint(self.state), previous_attempt=attempt-1,
                prior_report=artifacts.pop("evidence/regression.json")["sha256"],
                integration=artifacts["evidence/integration.json"]["sha256"], config="wide", seeds=[seed])
            result = self.stage("3.4", attempt)
            a.validate(result, a.read_json(FRAMEWORK / "schemas/tool-result.schema.json")["anyOf"][1])
            self.assertEqual(len(self.jobs), 8 + (attempt-1)*2)
            self.assertEqual(len(result["reports"]), 6 + (attempt-1)*2)
            self.assertEqual(result["status"], "PASS" if attempt == 2 else "INFRA_ERROR")
            self.assertEqual(self.gate()["passed"], attempt == 2)
        self.assertIn("duplicate_stimulus:wide:7,8", self.gate()["failures"])

    def test_witness_counts_are_distinct_from_completion_checks(self):
        log = self.root / "simulate.log"
        good = "HARNESS_WITNESS SPEC-001 CHK 2\n"
        for record in (good, good+good, good.replace(" 2", " 0"), good.replace(" CHK ", " OTHER ")):
            log.write_text(record + "HARNESS_CHECK CHK PASS\nHARNESS_DONE simulate\n")
            if record == good:
                self.assertEqual(vcs.check_results(log, ["CHK"]), {"CHK": "PASS"})
            else:
                with self.assertRaises(vcs.Failure):
                    vcs.check_results(log, ["CHK"])

    def test_seed_or_log_labels_alone_do_not_count_as_new_stimuli(self):
        self.case = "same"
        gate = self.both()
        self.assertIn("duplicate_stimulus:default:1,2", gate["failures"])
        self.assertTrue(gate["infra_error"])

    def test_missing_stimulus_cannot_pass(self):
        self.case = "no_stimulus"
        gate = self.both()
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["execution_errors"][0]["kind"], "INSUFFICIENT_EVIDENCE")

    def test_missing_swapped_or_modified_proof_fails_frozen_recomputation(self):
        self.assertTrue(self.both()["passed"])
        key = "evidence/regression.json"
        original = self.load(key)
        for mutation in ("omit", "wrong_seed", "wrong_prefix", "wrong_digest", "wrong_coverage"):
            with self.subTest(mutation=mutation):
                report = copy.deepcopy(original)
                rows = report["reports"]
                if mutation == "omit":
                    rows.pop(2)
                elif mutation == "wrong_seed":
                    rows[0]["result"]["seed"] = 2
                elif mutation == "wrong_prefix":
                    rows[0]["evidence_prefix"] = rows[2]["evidence_prefix"]
                elif mutation == "wrong_digest":
                    rows[1]["result"]["stimulus_sha256"] = "a"*64
                else:
                    rows[-1]["result"]["coverage"][0]["config"] = "default"
                self.put(key, report)
                self.assertFalse(self.gate()["passed"])
                self.assertTrue(self.gate()["infra_error"])

    def test_swapped_vcs_receipts_or_altered_commands_are_invalid(self):
        self.assertTrue(self.both()["passed"])
        base = "evidence/raw/3.4-a1/"
        entries = self.state["artifacts"]
        for path in ("coverage-default-1/vcs/upstream.json", "simulate-default-1/vcs/commands.json"):
            key = base + path
            original = entries[key]["sha256"]
            entries[key]["sha256"] = entries[base + path.replace("default-1", "wide-1")]["sha256"]
            self.assertFalse(self.gate()["passed"])
            entries[key]["sha256"] = original
        self.assertTrue(self.gate()["passed"])

    def test_matrix_requires_distinct_top_bindings_and_an_authorized_job_seed(self):
        manifest = "engineering/verification/vcs.json"
        data = self.load(manifest)
        data["config_tops"]["wide"] = "tb"
        self.put(manifest, data)
        self.assertEqual(self.stage("3.3")["error_kind"], "INVALID_EVIDENCE")
        data["config_tops"]["wide"] = "tb_wide"
        self.put(manifest, data)
        work = self.root / "work"
        work.mkdir()
        with patch.object(vcs.Adapter, "compile", side_effect=AssertionError("unauthorized job")):
            result = vcs.Adapter(work).execute(
                dict(tool="simulate", config="wide", seed=9, acceptance=self.spec, source_fingerprint="a"*64,
                     timeout_seconds=30), self.root / "runs/unit", None)
        self.assertEqual(result["error_kind"], "INVALID_EVIDENCE")
        self.assertIn("regression profile", result["reason"])

    def test_behavior_and_coverage_failures_retain_source_review(self):
        self.case = "mismatch"
        gate = self.both()
        self.assertFalse(gate["passed"])
        self.assertFalse(gate["infra_error"], gate)
        self.assertEqual(gate["execution_errors"][0]["kind"], "BEHAVIOR_FAILURE")
        self.case = "low"
        self.stage("3.4", 2)
        gate = self.gate()
        self.assertFalse(gate["passed"])
        self.assertFalse(gate["infra_error"], gate)
        self.assertEqual(gate["measures"]["default-code"], 84)

    def test_local_syntax_error_routes_to_source_owner_only_with_bound_evidence(self):
        from capabilities.review import collab_debug
        self.case = 'compile'
        build = self.stage('3.3')
        self.state['tasks'] = {'3.3': dict(attempt=1, result=build), '3.4': dict(status='SKIPPED')}
        gate = self.gate()
        batch = collab_debug.syntax_batch(self.root, self.state, gate)
        self.assertIsNotNone(batch, gate)
        self.assertEqual(batch['issues'][0]['suggested_side'], 'design')
        log = batch['issues'][0]['evidence_refs'][0]
        collab_debug.validate(self.state, dict(id='3.5.debug',gate=gate), batch, {log})
        self.assertIsNone(collab_debug.syntax_batch(self.root, self.state, dict(gate, infra_error=True)))
        self.put(log, 'Error-[SE] Syntax error in src_0000.sv and src_0001.sv')
        self.assertIsNone(collab_debug.syntax_batch(self.root, self.state, gate))
        self.put(log, 'Error-[SE] Syntax error in src_0001.sv')
        self.assertEqual(collab_debug.syntax_batch(self.root, self.state, gate)['issues'][0]['suggested_side'], 'verification')
        self.state['tasks']['3.3']['attempt'] = 2
        self.assertIsNone(collab_debug.syntax_batch(self.root, self.state, gate))

    def test_nonzero_ambiguous_exit_license_timeout_and_compile_are_distinct(self):
        for attempt, (case, kind) in enumerate([("license", "LICENSE_ERROR"), ("compile", "COMPILE_ERROR"),
                                                ("crash", "TOOL_ERROR"), ("timeout", "TIMEOUT")], 1):
            with self.subTest(case=case):
                self.case = case
                result = self.stage("3.3", attempt)
                self.assertEqual(result["error_kind"], kind)
                gate = self.gate()
                self.assertFalse(gate["passed"])
                self.assertEqual(gate["infra_error"], case != "compile", gate)
                self.assertEqual(gate["execution_errors"][0]["kind"], kind)
                self.assertTrue(gate["execution_errors"][0]["reason"])

    def test_legacy_matrix_does_not_borrow_checks_or_selftests_from_other_jobs(self):
        self.spec.pop("regression_matrix")
        self.spec["coverage_targets"] = self.spec["coverage_targets"][:2]
        self.put("contracts/acceptance.json", self.spec)
        self.stage("3.3")
        source = self.load("evidence/integration.json")
        self.put("evidence/fixture/tool.log", "synthetic results")
        for row in source["reports"]:
            row["evidence_prefix"] = "evidence/fixture/"
            for item in row["result"]["checks"] + row["result"]["selftests"]:
                item["evidence"] = ["tool.log"]
        # The legacy regression has unrelated checks. Even if build has CHK, simulation did not execute it.
        source["reports"][0]["result"]["checks"][0]["id"] = "CHK"
        self.put("evidence/integration.json", source)
        sim = copy.deepcopy(source["reports"][0])
        sim["tool"] = "simulate"
        sim["result"]["checks"][0]["id"] = "UNRELATED"
        cov = copy.deepcopy(sim)
        cov["tool"] = "coverage"
        cov["result"]["coverage"] = [dict(id=t["id"], kind=t["kind"], config="default",
                                           value=99, evidence=["tool.log"]) for t in self.spec["coverage_targets"]]
        reg = dict(source, task_id="3.4", reports=[sim, cov])
        self.put("evidence/regression.json", reg)
        self.assertIn("missing_check:CHK", self.gate()["failures"])
        sim["result"]["checks"][0]["id"] = "CHK"
        self.put("evidence/regression.json", reg)
        self.assertTrue(self.gate()["passed"])
        sim["evidence_prefix"] = "evidence/raw/3.3-a1/build/"
        self.put("evidence/regression.json", reg)
        self.assertFalse(self.gate()["passed"])
        sim["evidence_prefix"] = "evidence/fixture/"
        sim["result"]["selftests"] = source["reports"][1]["result"].pop("selftests")
        source["reports"][1]["result"]["selftests"] = []
        self.put("evidence/integration.json", source)
        self.put("evidence/regression.json", reg)
        self.assertFalse(self.gate()["passed"])

    def test_driver_nonzero_or_legacy_license_failure_cannot_be_success_or_rtl_failure(self):
        for result in (dict(status="PASS", reason="already green"), dict(status="FAIL", reason="license denied"),
                       dict(status="FAIL", reason="process exited 17")):
            self.assertEqual(normalize(result, 5)["status"], "INFRA_ERROR")
