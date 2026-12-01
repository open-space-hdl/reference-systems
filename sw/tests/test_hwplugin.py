# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""Tests of the pytest framework of the hardware tests (sw/refsys/hwplugin.py, sw/refsys/steplog.py): pytest runs in
a subprocess against the system model of spfi_encrypt (the smallest system, sim profile), as the lab runs it, and
the tests check its outputs, its results and that it leaves the repository as it found it."""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from refsys import hwplugin, steplog

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "systems" / "spfi_encrypt" / "sw" / "hwtest"
# the test cases of spfi_encrypt in their order
ORDER = (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 19, 22, 23, 13, 17, 18)


def session(results: Path, *options: str, bytecode: bool = False,
            env: dict | None = None) -> subprocess.CompletedProcess:
    """python -B -m pytest of the hardware tests of spfi_encrypt against its model, sim profile; env: variables that
    replace those of this process."""
    env = dict(os.environ) | (env or {})
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    # -p plugins are imported before the pythonpath of pytest.ini applies: the fault plugin and refsys from the path
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "sw" / "tests"), str(ROOT / "sw")])
    command = [sys.executable] + ([] if bytecode else ["-B"]) + ["-m", "pytest", str(SUITE), "--target", "model",
                                                                    "--profile", "sim", "--results", str(results),
                                                                    *options]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, env=env, timeout=600, check=False)


def run_dir(results: Path) -> Path:
    runs = sorted(p for p in results.iterdir() if p.is_dir())
    assert len(runs) == 1, runs
    return runs[0]


def events(run: Path) -> list[dict]:
    return [json.loads(line) for line in (run / "steps.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.fixture(scope="module")
def passing(tmp_path_factory):
    """One complete run against the model, shared by the tests that read its outputs."""
    results = tmp_path_factory.mktemp("results")
    before = hwplugin.tree_state()
    done = session(results)
    return done, run_dir(results), before, hwplugin.tree_state()


def test_a_run_against_the_model_passes_and_writes_its_outputs(passing):
    done, run, _, _ = passing
    assert done.returncode == 0, done.stdout[-3000:]
    assert {p.name for p in run.iterdir()} >= {"steps.jsonl", "run.log", "junit.xml", "report_spfi_encrypt.md"}
    assert len(list(run.glob("records_spfi_encrypt_*.json"))) == 1
    suite = ET.parse(run / "junit.xml").getroot().find("testsuite")
    names = [case.get("name") for case in suite.iter("testcase")]
    assert names == [f"test_hardware[TC-RS-HW-{n:02d}]" for n in ORDER]
    properties = {p.get("name"): p.get("value") for p in suite.iter("property")}
    assert properties["system"] == "spfi_encrypt" and properties["target"] == "model" and properties["seed"] == "1"
    assert "hardware test" in done.stdout and "TC-RS-HW-18   Pass" in done.stdout


def test_the_run_leaves_the_repository_and_its_submodules_as_it_found_them(passing):
    _, run, before, after = passing
    assert after == before
    env = [e for e in events(run) if e["kind"] == "env" and "when" in e["data"]]
    assert [e["data"]["when"] for e in env] == ["start", "end"]
    assert env[0]["data"]["git_status"] == env[1]["data"]["git_status"]


def test_the_step_log_holds_the_events_of_the_run(passing):
    _, run, _, _ = passing
    log = events(run)
    kinds = {e["kind"] for e in log}
    assert kinds >= {"env", "step", "read", "write", "expect", "record", "packets", "result"}
    assert all(set(e) == {"time", "test", "n", "kind", "text", "result", "data"} for e in log)
    steps = [e for e in log if e["kind"] == "step" and e["n"] == 1]
    top = [e["test"] for e in steps if " " not in e["test"]]      # not the test cases that TC-RS-HW-18, 23 run
    assert top[:len(ORDER)] == [f"TC-RS-HW-{n:02d}" for n in ORDER]
    reads = [e for e in log if e["kind"] == "read" and e["data"]["name"] == "spp0.RX_PACKETS"]
    assert reads and all(e["data"]["address"] == reads[0]["data"]["address"] for e in reads)
    expects = [e for e in log
               if e["kind"] == "expect" and e["data"].get("what") == "RX_PACKETS of the Space Packet node"]
    assert expects and all(e["result"] == "pass" for e in expects)
    results = [e for e in log if e["kind"] == "result"]
    assert {e["test"]: e["result"] for e in results}["TC-RS-HW-07"] == "pass"
    text = (run / "run.log").read_text(encoding="utf-8")
    assert text.count(" result PASS: ") == len(ORDER) and " read: " not in text and " write: " not in text
    # a passing check makes no event; the result counts them
    assert not [e for e in log if e["kind"] == "check"]
    assert all(e["data"]["checks_passed"] > 0 for e in results) and " checks passed" in text


def test_the_report_has_the_results_and_the_records(passing):
    _, run, _, _ = passing
    report = (run / "report_spfi_encrypt.md").read_text(encoding="utf-8")
    assert "| TC-RS-HW-18 | Pass |  |" in report and "### Recorded values" in report
    assert "--stop-at-first-failure" not in report and "### Recovery after a failure" not in report


def test_a_results_directory_inside_the_repository_is_refused():
    done = session(ROOT / "sim_out" / "results")
    assert done.returncode != 0 and "lies inside the repository" in done.stderr
    assert not (ROOT / "sim_out" / "results").exists()


def test_the_hardware_tests_need_the_results_directory_and_refuse_k(tmp_path):
    command = [sys.executable, "-B", "-m", "pytest", str(SUITE), "--target", "model"]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode != 0 and "--results" in done.stderr
    done = session(tmp_path, "-k", "TC-RS-HW-01")
    assert done.returncode != 0 and "--tc selects" in done.stderr


def test_tc_selects_a_test_case_with_those_it_builds_on(tmp_path):
    done = session(tmp_path, "--tc", "TC-RS-HW-07")
    assert done.returncode == 0, done.stdout[-3000:]
    names = [c.get("name") for c in ET.parse(run_dir(tmp_path) / "junit.xml").getroot().iter("testcase")]
    assert names == ["test_hardware[TC-RS-HW-05]", "test_hardware[TC-RS-HW-06]", "test_hardware[TC-RS-HW-07]"]


def test_stop_at_first_failure_runs_no_later_test_case(tmp_path):
    # TC-RS-HW-02 fails (the plugin hwfaults of sw/tests)
    done = session(tmp_path, "-p", "hwfaults", "--fault", "TC-RS-HW-02", "--stop-at-first-failure")
    assert done.returncode == 1, done.stdout[-3000:]
    run = run_dir(tmp_path)
    records = json.loads(next(run.glob("records_*.json")).read_text(encoding="utf-8"))
    assert [(r["test"], r["pass"]) for r in records["results"]] == [("TC-RS-HW-01", True), ("TC-RS-HW-02", False)]
    assert [r["test"] for r in records["not_run"]] == [f"TC-RS-HW-{n:02d}" for n in ORDER[2:]]
    reason = "not run: TC-RS-HW-02 failed (--stop-at-first-failure)"
    assert all(r["reason"] == reason for r in records["not_run"]) and records["stop_at_first_failure"]
    # the result line of a failed test case in run.log carries its reason, as the report does
    log = (run / "run.log").read_text(encoding="utf-8")
    assert " result FAIL: TC-RS-HW-02 FAIL " in log
    assert " checks passed: TC-RS-HW-02: fault of the framework test\n" in log
    report = (run / "report_spfi_encrypt.md").read_text(encoding="utf-8")
    assert f"| TC-RS-HW-03 | Not run | {reason} |" in report
    assert "This run stopped at its first failure (--stop-at-first-failure)." in report


def test_after_a_failure_the_run_recovers_and_goes_on(tmp_path):
    # TC-RS-HW-06 fails after the configuration of TC-RS-HW-05: TC-RS-HW-07, which builds on it, is not run; the
    # recovery runs before TC-RS-HW-08 and every later test case passes
    done = session(tmp_path, "-p", "hwfaults", "--fault", "TC-RS-HW-06")
    assert done.returncode == 1, done.stdout[-3000:]
    run = run_dir(tmp_path)
    records = json.loads(next(run.glob("records_*.json")).read_text(encoding="utf-8"))
    results = {r["test"]: r["pass"] for r in records["results"]}
    assert results == {f"TC-RS-HW-{n:02d}": n != 6 for n in ORDER if n != 7}
    assert records["not_run"] == [{"test": "TC-RS-HW-07", "reason": "not run: TC-RS-HW-06 did not pass"}]
    steps = [r["text"] for r in records["recoveries"]]
    assert {(r["after"], r["test"]) for r in records["recoveries"]} == {("TC-RS-HW-06", "TC-RS-HW-08")}
    assert steps[0].startswith("channels read until quiet: ") and steps[1].startswith("health check passed")
    assert steps[2].startswith("error registers cleared: ") and steps[3].startswith("pipeline reset: prst0")
    assert steps[4] == "the system is configured again as after TC-RS-HW-05"
    report = (run / "report_spfi_encrypt.md").read_text(encoding="utf-8")
    assert "### Recovery after a failure" in report and "#### After TC-RS-HW-06, before TC-RS-HW-08" in report


def test_a_failure_before_the_configuration_recovers_without_configuring(tmp_path):
    done = session(tmp_path, "-p", "hwfaults", "--fault", "TC-RS-HW-02", "--tc", "TC-RS-HW-02", "--tc", "TC-RS-HW-03")
    assert done.returncode == 1, done.stdout[-3000:]
    records = json.loads(next(run_dir(tmp_path).glob("records_*.json")).read_text(encoding="utf-8"))
    # TC-RS-HW-03 builds on the baseline of the error registers of TC-RS-HW-01
    assert {r["test"]: r["pass"] for r in records["results"]} == {"TC-RS-HW-01": True, "TC-RS-HW-02": False,
                                                                  "TC-RS-HW-03": True}
    steps = [r["text"] for r in records["recoveries"]]
    assert steps[-1].startswith("pipeline reset: prst0") and len(steps) == 4


def test_no_pipeline_reset_skips_the_reset_of_the_run_and_marks_it_for_diagnosis(tmp_path):
    done = session(tmp_path, "--no-pipeline-reset", "--tc", "TC-RS-HW-01", "--tc", "TC-RS-HW-02")
    assert done.returncode == 0, done.stdout[-3000:]
    assert "--no-pipeline-reset: the run did not start with the pipeline reset" in done.stdout
    run = run_dir(tmp_path)
    records = json.loads(next(run.glob("records_*.json")).read_text(encoding="utf-8"))
    assert records["no_pipeline_reset"] and not records["stop_at_first_failure"]
    texts = [r["text"] for r in records["records"]]
    assert "pipeline reset at the start of the run: skipped" in texts
    # TC-RS-HW-02 knows no count of this run and records the one it reads
    assert "prst0 STATUS.COUNT 0, no pipeline reset in this run before TC-RS-HW-02" in texts
    assert "(--no-pipeline-reset): a run for diagnosis" in (run / "report_spfi_encrypt.md").read_text(encoding="utf-8")


def test_a_run_with_bytecode_warns(tmp_path):
    # the bytecode goes to a cache outside the repository (PYTHONPYCACHEPREFIX): the run writes it, the tree stays
    results, cache = tmp_path / "results", tmp_path / "pycache"
    results.mkdir()
    before = hwplugin.tree_state()
    done = session(results, "--tc", "TC-RS-HW-01", bytecode=True, env={"PYTHONPYCACHEPREFIX": str(cache)})
    assert done.returncode == 0
    warning = [e for e in events(run_dir(results)) if e["kind"] == "env" and e["data"].get("bytecode") is True]
    assert warning and "python -B -m pytest" in warning[0]["text"]
    assert any(cache.rglob("*.pyc")) and hwplugin.tree_state() == before


def test_the_step_log_writes_json_lines_and_text(tmp_path):
    log = steplog.StepLog()
    sinks = [steplog.JsonLines(tmp_path / "s.jsonl"), steplog.TextLines(tmp_path / "s.log")]
    log.sinks += sinks
    log.begin("TC-RS-HW-99")
    log.step("a step", ("OFB:LN-IF-01",))
    log.expect("a register", 5, 5)
    log.expect("another", 4, 5)
    log.check(True, "window 3 is not restored")
    log.check(False, "lane 3 is still Active")
    log.begin("")
    log.begin("TC-RS-HW-99")
    log.emit("result", "TC-RS-HW-99 FAIL")
    for sink in sinks:
        sink.close()
    lines = [json.loads(t) for t in (tmp_path / "s.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(e["n"], e["kind"], e["result"]) for e in lines] == [(1, "step", None), (2, "expect", "pass"),
                                                                  (3, "expect", "fail"), (4, "check", "fail"),
                                                                  (5, "result", None)]
    assert lines[0]["data"]["requirements"] == ["OFB:LN-IF-01"] and log.failed == 2
    # a passing check is counted, not written; a failing one is written with the text it fails with
    assert log.passed_checks("TC-RS-HW-99") == 1
    text = (tmp_path / "s.log").read_text(encoding="utf-8")
    assert "TC-RS-HW-99 #3 expect FAIL: another: 4, expected 5" in text
    assert "window 3 is not restored" not in text
    assert "TC-RS-HW-99 #4 check FAIL: lane 3 is still Active" in text


@pytest.mark.parametrize("how", ["git missing", "no git checkout"])
def test_without_git_the_state_of_the_tree_is_unknown_and_the_run_goes_on(tmp_path, how):
    env = {"PATH": str(Path(sys.executable).parent)} if how == "git missing" else {"GIT_DIR": str(tmp_path / "none")}
    done = session(tmp_path / "results", "--tc", "TC-RS-HW-01", env=env)
    assert done.returncode == 0, done.stdout[-2000:]
    unknown = [e for e in events(run_dir(tmp_path / "results"))
               if e["kind"] == "env" and "when" in e["data"] and e["data"]["git_status"] is None]
    assert [e["data"]["when"] for e in unknown] == ["start", "end"]
    assert "tree state unknown" in unknown[0]["text"] and "WARNING" in done.stdout
