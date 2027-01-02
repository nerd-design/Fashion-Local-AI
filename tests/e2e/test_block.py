"""M5 measured block: sizes, necklines, bust dart, parameters and ease checks, end to end.

Artifacts: ``artifacts/block-e2e/<timestamp>/`` (draft SVG and DXF-AAMA per size and neckline,
plus ``summary.json``).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_exporters import check_production_dxf, write_production_dxf
from fdx_intake.build import SIZE_TABLE
from fdx_pattern_finalizer import ReshapeError, apply_parameters, errors, validate
from fdx_roundtrip import block_from_spec, compare_ir, read_dxf, read_svg
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec, Neckline, PatternIR
from fdx_schema import darts as D

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "block-e2e" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
SIZES = ("XS", "M", "XL")
SUMMARY: dict[str, dict[str, float]] = {}


def _spec(
    size: str = "M", neckline: Neckline = Neckline.ROUND, stretch: float = 0.0
) -> GarmentSpec:
    base = GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )
    materials = [m.model_copy(update={"stretch_pct": stretch}) for m in base.materials]
    return base.model_copy(
        update={
            "size": base.size.model_copy(
                update={"label": size, "measurements": dict(SIZE_TABLE[size])}
            ),
            "style": base.style.model_copy(update={"neckline": neckline}),
            "materials": materials,
        }
    )


def _sew_dev(a: PatternIR, b: PatternIR) -> float:
    out = 0.0
    for pa, pb in zip(a.pieces, b.pieces, strict=True):
        for sa, sb in zip(pa.outline.segments, pb.outline.segments, strict=True):
            out = max(out, *(math.dist(x, y) for x, y in zip(sa.pts(), sb.pts(), strict=True)))
    return out


def _half_width(ir: PatternIR, piece: str) -> float:
    xs = [x for x, _ in ir.piece(piece).outline.ring()]
    return max(xs) - min(xs)


@pytest.mark.parametrize("neckline", list(Neckline))
@pytest.mark.parametrize("size", SIZES)
def test_block_drafts_and_round_trips(size: str, neckline: Neckline) -> None:
    spec = _spec(size, neckline)
    ir = block_from_spec(spec)
    assert validate(ir) == []

    front = ir.piece("FRONT")
    (dart,) = D.mouths(front.outline, front.internal_lines)
    assert abs(dart.legs[0] - dart.legs[1]) < 1e-9
    assert D.closed_length(front, "front.side") == pytest.approx(
        D.closed_length(ir.piece("BACK"), "back.side"), abs=1e-6
    )
    neck = front.outline.edge("front.neck")
    shape = {Neckline.V: [2], Neckline.SQUARE: [2, 2]}.get(neckline, [4])
    assert [len(q.pts()) for q in neck] == shape

    stem = f"{size}-{neckline.value}"
    OUT.mkdir(parents=True, exist_ok=True)
    files = {"svg": write_svg(ir), "dxf": write_dxf(ir)}
    for ext, data in files.items():
        (OUT / f"{stem}.{ext}").write_bytes(data)
    for ext, reader in (("svg", read_svg), ("dxf", read_dxf)):
        rec = reader(files[ext], f"{ir.design_id}__{stem}.{ext}", reference=ir).ir
        assert compare_ir(ir, rec)["max_dev_mm"] <= 0.1
        assert errors(validate(rec)) == []
    aama = write_production_dxf(ir, "aama", spec)
    (OUT / f"{stem}.aama.dxf").write_bytes(aama)
    report = check_production_dxf(aama, ir)
    assert report["ok"], report["issues"]

    SUMMARY[stem] = {
        "front_half_width_mm": round(_half_width(ir, "FRONT"), 3),
        "dart_intake_mm": round(math.dist(dart.a, dart.b), 3),
        "front_neck_drop_mm": ir.parameter("front_neck_drop_mm").value,
    }
    (OUT / "summary.json").write_text(json.dumps(SUMMARY, indent=2, sort_keys=True))


def test_size_changes_the_shape() -> None:
    widths = [_half_width(block_from_spec(_spec(s)), "BACK") for s in SIZES]
    assert widths == sorted(widths) and widths[-1] - widths[0] >= 39.0  # 80 mm bust girth / 4 / 2


@pytest.mark.parametrize("neckline", list(Neckline))
@pytest.mark.parametrize("size", SIZES)
def test_every_parameter_over_its_range(size: str, neckline: Neckline) -> None:
    ir = block_from_spec(_spec(size, neckline))
    for p in ir.parameters:
        for v in (p.min, p.max):
            out = apply_parameters(ir, {p.name: v})
            assert errors(validate(out)) == [], (p.name, v)
            assert _sew_dev(ir, apply_parameters(out, {p.name: p.value})) <= 1e-6
    for pick in (min, max):
        apply_parameters(ir, {p.name: pick(p.min, p.max) for p in ir.parameters})


def _narrowed(ir: PatternIR, bust_ease: float) -> PatternIR:
    """The bust_ease parameter with its lower bound removed (as a hand edit could do)."""
    params = [
        p.model_copy(update={"min": -200.0}) if p.name == "bust_ease_mm" else p
        for p in ir.parameters
    ]
    ir = ir.model_copy(update={"parameters": params})
    return apply_parameters(ir, {"bust_ease_mm": bust_ease})


def test_negative_ease_is_an_error_for_woven_fabric() -> None:
    with pytest.raises(ReshapeError, match=r"bust: garment girth 860\.0 mm is 40\.0 mm smaller"):
        _narrowed(block_from_spec(_spec()), -40.0)


def test_negative_ease_is_a_warning_for_stretch_fabric() -> None:
    out = _narrowed(block_from_spec(_spec(stretch=20.0)), -40.0)
    (issue,) = [i for i in validate(out) if i.code == "negative_ease"]
    assert issue.level == "warning" and "stretch" in issue.message
