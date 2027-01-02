"""M6.5: brief + custom 5-size chart -> `fdx draft` -> hand edit saved by an editor -> `fdx
finalize` -> every size's production and print files.

The hand edit (front neck 12 mm deeper at the sample) is saved the way Affinity does: SVG in px
with a layer matrix (S11), DXF with every curve as a fit-point SPLINE (D13). Replays the
recorded intake answer (no network).

Artifacts: ``artifacts/m6-e2e/<timestamp>/<fmt>/`` (the finalize files per size) and
``summary.json`` (per size: the front neck sag before and after the edit, the regrade deviation
of the DXF + rule file, the print check of each size, and the file hashes).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_pattern_finalizer.cli import main
from fdx_pattern_finalizer.grade import grade
from fdx_roundtrip import read_svg, write_svg
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.simulate import apply_scenarios
from fdx_roundtrip.store import LocalDraftStore
from fdx_schema import PatternIR
from fdx_schema import curves as K
from fdx_schema import darts as D
from test_grading import EVAL, FIX, _edit_neck

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "m6-e2e" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
SIZES = ["XS", "S", "M", "L", "XL"]
EDITOR = {"svg": ("S11",), "dxf": ("D13",)}
SUMMARY: dict[str, object] = {}


def _neck_sag(ir: PatternIR) -> float:
    """How far the middle of the front neck curve lies below its chord (the edit pulls it
    down); independent of where the piece sits."""
    segs = [q.pts() for q in ir.piece("FRONT").outline.edge("front.neck")]
    mid = K.point_at(segs, K.edge_length(segs) / 2)
    return (segs[0][0][1] + segs[-1][-1][1]) / 2 - mid[1]


def _designer_edit(ir: PatternIR) -> PatternIR:
    """Front neck 12 mm deeper, with the cut line redrawn around it (as a designer does)."""
    edited = _edit_neck(ir, -12.0)
    front = edited.piece("FRONT")
    cut = D.cut_line(front.outline, front.seam_allowance_mm, front.internal_lines)
    pieces = [p.model_copy(update={"cut_line": cut}) if p is front else p for p in edited.pieces]
    return PatternIR.model_validate(
        {**edited.model_dump(), "pieces": [p.model_dump() for p in pieces]}
    )


def _finalize(path: Path, out: Path) -> dict:
    assert main(["finalize", str(path), "--out", str(out)]) == 0
    return json.loads((out / "report.json").read_text())


@pytest.mark.parametrize("fmt", ["svg", "dxf"])
def test_chart_draft_edit_finalize_every_size(
    fmt: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    draft_dir = tmp_path / "draft"
    code = main(
        [
            "draft",
            str(EVAL / "briefs/plain.json"),
            "--size-chart",
            str(FIX / "chart_5.csv"),
            "--replay",
            str(EVAL / "recordings/plain.json"),
            "--out",
            str(draft_dir),
        ]
    )
    assert code == 0
    did = json.loads((draft_dir / "intake.json").read_text())["design_id"]
    plain = LocalDraftStore.default().load(did).ir
    assert plain.grading is not None and plain.grading.labels() == SIZES

    # The designer deepens the front neck and saves from the editor.
    svg = next(draft_dir.glob("*__bodice.svg"))
    as_drawn = read_svg(svg.read_bytes(), svg.name, plain).ir  # the file's frame
    edited = _designer_edit(as_drawn)
    raw = write_svg(edited) if fmt == "svg" else write_dxf(edited)
    saved = tmp_path / svg.with_suffix(f".{fmt}").name
    saved.write_bytes(apply_scenarios(raw, EDITOR[fmt]))

    fin = tmp_path / "fin"
    report = _finalize(saved, fin)
    assert report["status"] == "finalized", report.get("error")
    assert report["grading"] == {"sample": "M", "sizes": SIZES, "issues": []}
    checks = report["checks"]
    assert all(c["ok"] for c in checks.values()), {k: c["issues"] for k, c in checks.items()}

    sizes: dict[str, dict[str, object]] = {}
    for label in SIZES:
        g = PatternIR.model_validate_json(next(fin.glob(f"*.{label}.patternir.json")).read_text())
        before, after = _neck_sag(grade(as_drawn, label)), _neck_sag(g)
        assert after > before + 3.0, label  # the edit shows in every size
        print_a0 = next(k for k in checks if k.endswith(f".{label}.print-a0.pdf"))
        sizes[label] = {
            "neck_sag_mm": {"plain": round(before, 2), "edited": round(after, 2)},
            "print_a0_pages": checks[print_a0]["pages"],
        }
    for profile in ("aama", "astm"):
        regrade = next(c for k, c in checks.items() if k.endswith(f".{profile}.dxf"))["grading"]
        assert regrade["max_dev_mm"] <= 0.1
        for label in SIZES:
            sizes[label][f"{profile}_regrade_mm"] = regrade["per_size_mm"][label]
    nested = next(c for k, c in checks.items() if k.endswith(".nested-a0.pdf"))
    assert nested["sizes"] == SIZES

    # Repeatable: the same saved file finalizes to the same bytes.
    again = _finalize(saved, tmp_path / "again")
    assert {k: v["sha256"] for k, v in again["files"].items()} == {
        k: v["sha256"] for k, v in report["files"].items()
    }

    dest = OUT / fmt
    shutil.copytree(fin, dest)
    shutil.copy(saved, dest / f"edited.{fmt}")
    SUMMARY[fmt] = {
        "sizes": sizes,
        "files": {k: v["sha256"] for k, v in sorted(report["files"].items())},
        "edited_sha256": hashlib.sha256(saved.read_bytes()).hexdigest(),
    }
    (OUT / "summary.json").write_text(json.dumps(SUMMARY, indent=2, sort_keys=True))
