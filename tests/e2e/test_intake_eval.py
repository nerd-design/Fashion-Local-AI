"""M4.4: replay the recorded quality-check answers (no network) and the opt-in live smoke test."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from fdx_intake import ReplayIntake

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "tests/eval/intake"
_spec = importlib.util.spec_from_file_location("run_eval", EVAL / "run_eval.py")
assert _spec and _spec.loader
run_eval = importlib.util.module_from_spec(_spec)
sys.modules["run_eval"] = run_eval
_spec.loader.exec_module(run_eval)

CASES = json.loads((EVAL / "cases.json").read_text())["cases"]
GRADES = json.loads((EVAL / "recordings/grades.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_recorded_answers_grade_as_saved(case: dict, tmp_path: Path) -> None:
    """The pipeline and the grader give the saved verdict for each recorded live answer."""
    model = ReplayIntake(EVAL / "recordings" / f"{case['id']}.json")
    grade = run_eval.grade_case(case, model, tmp_path)
    failed = [f"{n}: {d}" for n, ok, d in grade.checks if not ok]
    assert grade.passed == GRADES[case["id"]], failed


@pytest.mark.skipif(os.environ.get("FDX_LIVE") != "1", reason="live API test; set FDX_LIVE=1")
def test_live_draft_and_finalize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One real Claude call (about 2 US cents): brief -> draft -> finalize."""
    from fdx_pattern_finalizer.cli import main

    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    shutil.copy(EVAL / "briefs/linen_blouse.json", tmp_path / "brief.json")
    out = tmp_path / "out"
    assert main(["draft", str(tmp_path / "brief.json"), "--out", str(out)]) == 0
    intake = json.loads((out / "intake.json").read_text())
    assert intake["response"]["served_model"] and intake["response"]["cost_usd"]
    svg = next(out.glob("*__bodice.svg"))
    assert main(["finalize", str(svg), "--out", str(tmp_path / "fin"), "--paper", "a4"]) == 0
