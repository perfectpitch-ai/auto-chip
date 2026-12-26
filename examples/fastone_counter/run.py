#!/usr/bin/env python3
"""Run the fixed counter fixture through the real EDA runner and its machine gate."""
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

HERE = Path(__file__).resolve().parent
FRAMEWORK = HERE.parents[1] / "framework"
sys.dont_write_bytecode = True
sys.path.insert(0, str(FRAMEWORK))
from capabilities import artifacts as a
from capabilities.eda import eda_runner


def acceptance():
    checks = [f"COUNT-{n}" for n in range(1, 11)]
    cases = {"RESET": [1, 10], "STEP": [2, 6, 7, 8, 9], "HOLD": [3, 4, 5], "TEST": [2]}
    return {
        "requirements": [
            {"source": "spec", "id": "SPEC-" + name, "checks": [checks[i-1] for i in indices]}
            for name, indices in cases.items()
        ],
        "required_checks": checks,
        "required_tools": ["simulate", "coverage"],
        "coverage_targets": [
            {"id": column, "kind": kind, "config": "default", "threshold": 100,
             "requirement_id": "SPEC-TEST"}
            for column, kind in (("LINE", "code"), ("GROUP", "functional"))
        ],
        "required_selftests": [
            {"id": name, "mode": mode, "expected_checker": "COUNT-2"}
            for name, mode in (("CLEAN", "positive"), ("SAMPLE", "negative"), ("DROP", "end_to_end"))
        ],
    }


def run(block, deployment, report):
    # Do not call configs(deployment), which also loads the Agent configuration.
    tools = a.read_config(a.safe_file(deployment, "config/tools.yaml"))
    project = {"inputs": {"spec": "inputs/BlockSPEC.md"}, "max_evidence_bytes": 268435456}
    a.atomic_write(block / project["inputs"]["spec"], (HERE / "BlockSPEC.md").read_bytes())
    baseline = a.snapshot(block, {"agents": {}, "project": project, "tools": tools})
    state = {"run_id": report["run_id"], "epoch": 0, "baseline": baseline, "tasks": {}, "artifacts": {}}
    run_dir = block / "runs" / state["run_id"]
    store = a.Store(block)

    def publish(entries):
        state["artifacts"].update(entries)
        for name, entry in entries.items():
            store.materialize(entry["sha256"], a.artifact_path(run_dir, name))
        # Save evidence pointers and digests only. No deployment settings in the checkpoint.
        a.write_json(block / "state/demo.json", {
            **state, "baseline": {k: v for k, v in baseline.items() if k != "configs"}
        })

    matrix = acceptance()
    a.check_contract("contracts/acceptance.json", matrix, FRAMEWORK, block, state)
    sources = {
        "engineering/design/counter.sv": (HERE / "counter.sv").read_bytes(),
        "engineering/verification/tb.sv": (HERE / "tb.sv").read_bytes(),
        "engineering/verification/vcs.json": (HERE / "vcs.json").read_bytes(),
        "contracts/acceptance.json": json.dumps(matrix, indent=2).encode(),
    }
    publish({name: dict(name=name, sha256=store.put(data), task_id="fixture", attempt=1)
             for name, data in sources.items()})
    report["evidence"] = str(run_dir / "evidence")
    report["source_fingerprint"] = eda_runner.source_fingerprint(state)
    for step, deps in (("3.3", []), ("3.4", ["3.3"])):
        task = {"id": step, "attempt": 1, "deps": deps, "sources": ["engineering:*", "contracts/acceptance.json"]}
        state["tasks"][step] = task
        task["basis_hash"] = a.task_basis(state, task)
        print(f"Running EDA {step}", flush=True)
        result, entries = eda_runner.run(block, FRAMEWORK, state, task)
        task.update(status=result["status"], submission_hash=a.digest(entries))
        publish(entries)
        report["stages"][step] = result["status"]
        for item in result["reports"]:
            report["tools"][item["tool"]] = item["result"]["status"]
        if result["status"] != "PASS":
            break
    gate = eda_runner.acceptance_gate(block, state)
    report["gate"] = gate
    if gate["passed"] and report["stages"] == {"3.3": "PASS", "3.4": "PASS"}:
        report["status"] = "PASS"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True, help="Directory containing config/tools.yaml")
    parser.add_argument("--block", type=Path, required=True, help="A new, unused output directory")
    args = parser.parse_args()
    os.umask(0o077)
    block = args.block.expanduser().absolute()
    try:
        block.mkdir(mode=0o700, parents=True, exist_ok=False)
    except OSError as exc:
        parser.error(f"cannot create a new Block directory: {exc}")
    block = block.resolve()
    report = {"scope": "synthetic_counter_eda_only", "status": "FAIL",
              "run_id": "counter-" + uuid.uuid4().hex[:16],
              "stages": {"3.3": "NOT_RUN", "3.4": "NOT_RUN"}, "tools": {}}
    try:
        run(block, args.deployment.expanduser().resolve(), report)
    except (OSError, ValueError, KeyError, TypeError, a.HarnessError) as exc:
        report["error"] = str(exc)
    finally:
        a.write_json(block / "report.json", report)
        print(f"Counter EDA {report['status']}  {block / 'report.json'}", flush=True)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
