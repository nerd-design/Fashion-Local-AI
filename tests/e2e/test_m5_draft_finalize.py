"""M5.5: `fdx draft` -> `fdx finalize` on the measured block, at three sizes and every neckline.

Replays the recorded eval answers (no network). Artifacts: ``artifacts/m5-e2e/<timestamp>/``
(draft and finalize files per size and neckline, plus ``summary.json``).
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_pattern_finalizer.cli import main
from fdx_roundtrip.store import LocalDraftStore
from fdx_schema import PatternIR

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "tests/eval/intake"
OUT = ROOT / "artifacts" / "m5-e2e" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
SUMMARY: dict[str, dict[str, object]] = {}
# Recorded answers, one per neckline the model chose.
NECKLINES = {"round": "plain", "v": "v_neck", "square": "square_neck", "boat": "boat_neck"}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalDraftStore:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    return LocalDraftStore.default()


def run_draft(
    case: str, size: str, tmp_path: Path, home: LocalDraftStore
) -> tuple[Path, PatternIR]:
    brief = json.loads((EVAL / "briefs" / f"{case}.json").read_text())
    brief["size"] = size
    (tmp_path / "brief.json").write_text(json.dumps(brief))
    out = tmp_path / "draft"
    replay = EVAL / "recordings" / f"{case}.json"
    code = main(["draft", str(tmp_path / "brief.json"), "--replay", str(replay), "--out", str(out)])
    assert code == 0
    did = json.loads((out / "intake.json").read_text())["design_id"]
    return out, home.load(did).ir


def _front_width(ir: PatternIR) -> float:
    xs = [x for x, _ in ir.piece("FRONT").outline.ring()]
    return max(xs) - min(xs)


def _front_neck_depth(ir: PatternIR) -> float:
    """Centre-front neck depth below the top of the front piece."""
    front = ir.piece("FRONT").outline
    return max(y for _, y in front.ring()) - front.edge("front.cf")[0].start.y


@pytest.mark.parametrize("neck", sorted(NECKLINES))
@pytest.mark.parametrize("size", ["XS", "M", "XL"])
def test_draft_then_finalize(size: str, neck: str, tmp_path: Path, home: LocalDraftStore) -> None:
    out, ir = run_draft(NECKLINES[neck], size, tmp_path, home)
    spec = json.loads((out / "garmentspec.json").read_text())
    assert spec["style"]["neckline"] == neck and spec["size"]["label"] == size
    svg = next(out.glob("*__bodice.svg"))
    fin = tmp_path / "fin"
    assert main(["finalize", str(svg), "--out", str(fin), "--paper", "a4"]) == 0

    dest = OUT / f"{size}-{neck}"
    shutil.copytree(out, dest / "draft", dirs_exist_ok=True)
    shutil.copytree(fin, dest / "finalize", dirs_exist_ok=True)
    SUMMARY[f"{size}-{neck}"] = {
        "front_width_mm": round(_front_width(ir), 3),
        "front_neck_depth_mm": round(_front_neck_depth(ir), 3),
        "parameters": {p.name: p.value for p in ir.parameters},
        "finalize_files": sorted(p.name for p in fin.iterdir()),
    }
    (OUT / "summary.json").write_text(json.dumps(SUMMARY, indent=2, sort_keys=True))


def test_fit_and_neckline_briefs_differ(tmp_path: Path, home: LocalDraftStore) -> None:
    """Acceptance 2: boxy, fitted and V-neck briefs give visibly different patterns."""
    drafts = {}
    for case in ("crop_boxy", "fitted_office", "v_neck"):
        (tmp_path / case).mkdir()
        out, drafts[case] = run_draft(case, "M", tmp_path / case, home)
        report = (out / "intake-report.md").read_text()
        section = report.split("## Not supported yet", 1)[1].split("##", 1)[0]
        assert section.strip() == "None.", section
    boxy, fitted, v = drafts["crop_boxy"], drafts["fitted_office"], drafts["v_neck"]
    assert _front_width(boxy) - _front_width(fitted) > 30.0
    assert _front_neck_depth(v) - _front_neck_depth(fitted) > 60.0
