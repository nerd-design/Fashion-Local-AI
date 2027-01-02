"""M6.1 / M6.2: custom size chart -> grade rules from the block -> graded, hand-edited sizes.

Artifacts: ``artifacts/grading-e2e/<timestamp>/`` (sewing line SVG per size, plain and edited,
and ``summary.json`` with node and curve deviations per size).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_intake import IntakeError, base_spec, read_size_chart
from fdx_pattern_finalizer.cli import main
from fdx_pattern_finalizer.grade import (
    GradeError,
    anchor,
    check_chart,
    check_sizes,
    grade,
    grade_rules,
    with_grading,
)
from fdx_pattern_finalizer.reshape import apply_parameters
from fdx_roundtrip import block_from_spec, read_dxf, read_svg, write_svg
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.store import LocalDraftStore
from fdx_schema import DesignBrief, GarmentSpec, MeasurementName, PatternIR, Size
from shapely.geometry import LineString

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures/grading"
EVAL = ROOT / "tests/eval/intake"
OUT = ROOT / "artifacts" / "grading-e2e" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
SUMMARY: dict[str, object] = {}
DESIGN = {"bust_ease_mm": 150.0, "body_length_mm": 640.0, "sleeve_len_mm": 330.0}


def _chart() -> list[Size]:
    return [Size.model_validate(r) for r in read_size_chart(FIX / "chart_5.csv")]


def _spec(chart: list[Size] | None = None, sample: str = "M") -> GarmentSpec:
    rows = [r.model_dump(mode="json") for r in (chart or _chart())]
    brief = DesignBrief.model_validate({"text": "x", "size": sample, "size_chart": rows})
    return base_spec(brief)


def _graded_draft(spec: GarmentSpec) -> tuple[PatternIR, dict[str, float]]:
    base = block_from_spec(spec)
    values = {p.name: p.value for p in base.parameters} | DESIGN
    grading, warnings = grade_rules(spec, values)
    assert warnings == []
    return with_grading(apply_parameters(base, values), grading), values


def _nodes(ir: PatternIR, piece: str) -> dict[tuple[str, int], tuple[float, float]]:
    p = ir.piece(piece)
    return {
        (e, k): (p.outline.edge(e)[k].start.x, p.outline.edge(e)[k].start.y)
        for e, k in ir.nodes(piece)
    }


def _write(name: str, ir: PatternIR) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.svg").write_bytes(write_svg(ir))


def test_chart_is_checked() -> None:
    chart = _chart()
    assert check_chart(chart) == []
    no_neck = [
        s.model_copy(
            update={"measurements": {k: v for k, v in s.measurements.items() if k != "neck"}}
        )
        for s in chart
    ]
    with pytest.raises(GradeError, match="size 'XS': the size chart has no neck"):
        check_chart(no_neck)
    swapped = [chart[0], chart[2], chart[1], *chart[3:]]
    with pytest.raises(GradeError, match=r"bust of 'S' \(865 mm\) is not larger than 'M'"):
        check_chart(swapped)
    huge = chart[:-1] + [
        chart[-1].model_copy(update={"measurements": chart[-1].measurements | {"bust": 2000.0}})
    ]
    with pytest.raises(GradeError, match="'XL': bust 2000 mm is outside 600-1800 mm"):
        check_chart(huge)
    with pytest.raises(ValueError, match="does not give the same measurements"):
        DesignBrief.model_validate(
            {
                "text": "x",
                "size": "M",
                "size_chart": [r.model_dump(mode="json") for r in no_neck[:2]]
                + [chart[2].model_dump(mode="json")],
            }
        )
    with pytest.raises(ValueError, match="sample size 'XXL' is not in the size chart"):
        _spec(sample="XXL")


def test_grade_rules_match_the_block_at_every_size() -> None:
    spec = _spec()
    ir, values = _graded_draft(spec)
    assert ir.grading is not None and ir.grading.labels() == ["XS", "S", "M", "L", "XL"]
    assert ir.grading.size("M").moves == []
    base0 = block_from_spec(spec)
    dev: dict[str, dict[str, float]] = {}
    for size in _chart():
        graded = grade(ir, size.label)
        base = block_from_spec(spec.model_copy(update={"size": size}))
        vals = {
            p.name: values[p.name] + p.value - base0.parameter(p.name).value
            for p in base.parameters
        }
        redrafted = apply_parameters(base, vals)
        dev[size.label] = {}
        for piece in ("FRONT", "BACK", "SLEEVE"):
            a, b = _nodes(graded, piece), _nodes(redrafted, piece)
            ref = anchor(ir.piece(piece))  # rules are relative to the piece's grade anchor
            t = (b[ref][0] - a[ref][0], b[ref][1] - a[ref][1])
            assert max(math.dist(a[n], (b[n][0] - t[0], b[n][1] - t[1])) for n in a) < 1e-6
            ring_a = LineString(graded.piece(piece).outline.ring())
            ring_b = LineString(
                [(x - t[0], y - t[1]) for x, y in redrafted.piece(piece).outline.ring()]
            )
            dev[size.label][piece] = round(ring_a.hausdorff_distance(ring_b), 3)
        girth = {g.name: g.body_mm for g in graded.girths}
        assert girth["bust"] == size.measurements[MeasurementName.BUST]
        _write(f"plain-{size.label}", graded)
    _, issues = check_sizes(ir)
    assert issues == []
    SUMMARY["curve_dev_vs_redraft_mm"] = dev
    # Curves between nodes follow by a similarity, not by a redraft; the gap stays small.
    assert max(v for d in dev.values() for v in d.values()) < 1.5


def _edit_neck(ir: PatternIR, dy: float) -> PatternIR:
    """A hand edit: the front neck curve pulled down (both handles)."""
    data = ir.model_dump(mode="json")
    front = next(p for p in data["pieces"] if p["name"] == "FRONT")
    for seg in front["outline"]["segments"]:
        if seg["edge_id"] == "front.neck" and seg["kind"] == "cubic":
            seg["c1"]["y"] += dy
            seg["c2"]["y"] += dy
    return PatternIR.model_validate(data)


@pytest.mark.parametrize("fmt", ["svg", "dxf"])
def test_hand_edit_shows_in_every_size(fmt: str) -> None:
    ir, _ = _graded_draft(_spec())
    edited = _edit_neck(ir, -12.0)
    if fmt == "svg":
        back = read_svg(write_svg(edited), "edited.svg", ir).ir
    else:
        back = read_dxf(write_dxf(edited), "edited.dxf", ir).ir
    assert back.grading == ir.grading and back.girths == ir.girths
    graded, issues = check_sizes(back)
    assert [i for i in issues if i.level == "error"] == []
    for label, g in graded.items():
        plain = grade(ir, label).piece("FRONT").outline.edge("front.neck")[0]
        mine = g.piece("FRONT").outline.edge("front.neck")[0]
        assert mine.c1.y < plain.c1.y - 8.0, label  # type: ignore[union-attr]
        if fmt == "svg":
            _write(f"edited-{label}", g)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(SUMMARY, indent=2, sort_keys=True))


def _tampered(ir: PatternIR, size: str, edge: str, at: int, ddx: float) -> PatternIR:
    data = ir.model_dump(mode="json")
    rules = next(s for s in data["grading"]["sizes"] if s["size"] == size)
    move = next(m for m in rules["moves"] if m["edge_id"] == edge and m["at"] == at)
    move["dx"] += ddx
    return PatternIR.model_validate(data)


def test_nest_reports_reversed_and_crossing_sizes() -> None:
    ir, _ = _graded_draft(_spec())
    assert ir.grading is not None
    l_hem = next(m for m in ir.grading.size("L").moves if m.edge_id == "front.side" and m.at == 0)
    xl_hem = next(m for m in ir.grading.size("XL").moves if m.edge_id == "front.side" and m.at == 0)
    # XL hem corner 6 mm inside L's: the node moves back.
    _, issues = check_sizes(_tampered(ir, "XL", "front.side", 0, l_hem.dx - xl_hem.dx - 6.0))
    rev = [i for i in issues if i.code == "grade_reversed"]
    assert rev and rev[0].message.startswith("XL: FRONT front.side#0 moves back")
    assert rev[0].measured is not None and rev[0].measured > 5.0
    # A curve joint of the XL front armhole pulled 12 mm in: the run folds over L's.
    _, issues = check_sizes(_tampered(ir, "XL", "front.armhole", 1, -12.0))
    cross = [i for i in issues if i.code == "grade_crossing"]
    assert cross and cross[0].message.startswith("XL: FRONT front.armhole#0 crosses size L")


def test_dart_presence_must_match() -> None:
    chart = _chart()
    flat = chart[:1] + [
        s.model_copy(
            update={
                "measurements": s.measurements
                | {"high_bust": s.measurements[MeasurementName.BUST] - 2}
            }
        )
        if s.label == "S"
        else s
        for s in chart[1:]
    ]
    with pytest.raises(GradeError, match="'S': piece FRONT has a different structure"):
        _graded_draft(_spec(flat))


def test_draft_with_size_chart_then_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    out = tmp_path / "draft"
    code = main(
        [
            "draft",
            str(EVAL / "briefs/plain.json"),
            "--size-chart",
            str(FIX / "chart_5.csv"),
            "--replay",
            str(EVAL / "recordings/plain.json"),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    intake = json.loads((out / "intake.json").read_text())
    notes = [n["text"] for n in intake["notes"]]
    assert "graded sizes: XS, S, M, L, XL" in notes
    spec = GarmentSpec.model_validate_json((out / "garmentspec.json").read_text())
    assert [s.label for s in spec.size_chart] == ["XS", "S", "M", "L", "XL"]
    draft = LocalDraftStore.default().load(intake["design_id"])
    assert draft.ir.grading is not None

    fin = tmp_path / "fin"
    svg = next(out.glob("*__bodice.svg"))
    assert main(["finalize", str(svg), "--out", str(fin)]) == 0
    report = json.loads((fin / "report.json").read_text())
    assert report["grading"] == {"sample": "M", "sizes": ["XS", "S", "M", "L", "XL"], "issues": []}
    for label in ("XS", "S", "M", "L", "XL"):
        assert next(fin.glob(f"*.{label}.patternir.json"))
    assert next(fin.glob("*.rul")) and next(fin.glob("*.astm-nest.dxf"))
    assert next(fin.glob("*.nested-a0.pdf")) and next(fin.glob("*.XL.print-a0.pdf"))
    assert not list(fin.glob("*.XL.print-a4.pdf"))
    checks = report["checks"]
    assert all(c["ok"] for c in checks.values()), {k: c["issues"] for k, c in checks.items()}
    for profile in ("aama", "astm"):
        regrade = next(c for k, c in checks.items() if k.endswith(f".{profile}.dxf"))["grading"]
        assert regrade["sizes"] == ["XS", "S", "M", "L", "XL"] and regrade["max_dev_mm"] <= 0.1


def test_chart_and_measurements_are_exclusive(tmp_path: Path) -> None:
    rows = [r.model_dump(mode="json") for r in _chart()]
    with pytest.raises(ValueError, match="either measurements or a size chart"):
        DesignBrief.model_validate(
            {"text": "x", "size": "M", "size_chart": rows, "measurements": {"bust": 900}}
        )
    bad = tmp_path / "bad.csv"
    bad.write_text("size,bust\n,900\n")
    with pytest.raises(IntakeError, match="line 2 has no size label"):
        read_size_chart(bad)
