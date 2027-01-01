"""Round-trip E2E on the two-piece bodice: every damage scenario round-trips within 0.1 mm and
exports cleanly; the reference comes from the draft store.

Artifacts: ``artifacts/poc/<timestamp>/`` (inputs, recovered PatternIR, exports, report.json).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fdx_pattern_finalizer.poc import MATRIX, default_out_dir, run_poc
from fdx_roundtrip import LocalDraftStore
from fdx_schema import PatternIR

CASE_IDS = [c.id for c in MATRIX]


@pytest.fixture(scope="session")
def poc() -> tuple[Path, dict[str, Any]]:
    out = default_out_dir()
    return out, run_poc(out)


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_case(poc: tuple[Path, dict[str, Any]], case_id: str) -> None:
    case = next(c for c in poc[1]["cases"] if c["id"] == case_id)
    assert case["passed"], case.get("failures") or case.get("error")


def test_artifacts_written(poc: tuple[Path, dict[str, Any]]) -> None:
    out, report = poc
    assert (out / "report.json").is_file()
    assert report["summary"]["failed"] == 0
    s0 = out / "cases" / "S0" / "export"
    for ext in ("svg", "pdf", "ai", "dxf"):
        assert (s0 / f"{report['design_id']}.{ext}").stat().st_size > 0


def test_pieces_and_seams_from_draft_store(poc: tuple[Path, dict[str, Any]]) -> None:
    out, report = poc
    draft = LocalDraftStore(out / ".fdx").load(report["design_id"])
    assert [p.name for p in draft.ir.pieces] == ["FRONT", "BACK", "SLEEVE"]
    assert draft.spec is not None and draft.spec.design_id == report["design_id"]
    for cid in ("S0", "D0"):
        case = next(c for c in report["cases"] if c["id"] == cid)
        assert set(case["metrics"]) == {"FRONT", "BACK", "SLEEVE"}
        rec = PatternIR.model_validate_json(
            (out / "cases" / cid / "recovered.patternir.json").read_text()
        )
        assert rec.seams == draft.ir.seams


def test_baseline_is_exact(poc: tuple[Path, dict[str, Any]]) -> None:
    for cid in ("S0", "D0"):
        case = next(c for c in poc[1]["cases"] if c["id"] == cid)
        assert case["max_dev_mm"] <= 1e-5


def test_report_is_deterministic(poc: tuple[Path, dict[str, Any]], tmp_path: Path) -> None:
    again = run_poc(tmp_path / "again")
    first = {k: v for k, v in poc[1].items() if k != "run"}
    second = {k: v for k, v in again.items() if k != "run"}
    assert first == second
