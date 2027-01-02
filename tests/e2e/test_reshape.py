"""Changing a parameter value reshapes the pattern and keeps it production-valid.

Artifacts: ``artifacts/reshape-e2e/<timestamp>/`` (reshaped SVG, DXF and DXF-AAMA).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_exporters import check_production_dxf, write_production_dxf
from fdx_pattern_finalizer import ReshapeError, apply_parameters, errors, validate
from fdx_pattern_finalizer.cli import main
from fdx_roundtrip import LocalDraftStore, bodice_from_spec, compare_ir, read_dxf, read_svg
from fdx_roundtrip import geom as G
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.sample import CAP_EASE_MM, cap_height
from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec, PatternIR, Piece
from fdx_schema import curves as K

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "reshape-e2e" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
NEW = {"body_length_mm": 650.0, "hem_delta_mm": 20.0, "waist_ease_mm": 20.0, "sleeve_len_mm": 520.0}


@pytest.fixture(scope="module")
def spec() -> GarmentSpec:
    return GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )


@pytest.fixture(scope="module")
def ir(spec: GarmentSpec) -> PatternIR:
    return bodice_from_spec(spec)


def _bbox(p: Piece) -> tuple[float, float, float, float]:
    return G.bbox([(s.start.x, s.start.y) for s in p.outline.segments])


def _edge_len(p: Piece, edge: str) -> float:
    return K.edge_length(p.outline.edge_pts(edge))


def test_reshape_all_parameters(ir: PatternIR, spec: GarmentSpec) -> None:
    out = apply_parameters(ir, NEW)
    assert {p.name: p.value for p in out.parameters} == NEW
    assert errors(validate(out)) == []
    front, back, sleeve = out.piece("FRONT"), out.piece("BACK"), out.piece("SLEEVE")
    for p in (front, back):
        x0, y0, x1, y1 = _bbox(p)
        assert y1 - y0 == pytest.approx(650.0 + 20.0)
        assert y0 == pytest.approx(10.0 - 20.0)
        assert x1 - x0 == pytest.approx(450.0 + 5.0)
    assert _edge_len(front, "front.side") == pytest.approx(_edge_len(back, "back.side"))
    assert _edge_len(front, "front.top") == pytest.approx(350.0)

    _, sy0, _, sy1 = _bbox(sleeve)
    assert sy1 - sy0 == pytest.approx(520.0 + cap_height())
    assert _edge_len(sleeve, "sleeve.underarm_b") == pytest.approx(
        _edge_len(sleeve, "sleeve.underarm_f")
    )
    for cap, armhole in (
        ("sleeve.cap_front", "front.armhole"),
        ("sleeve.cap_back", "back.armhole"),
    ):
        assert _edge_len(sleeve, cap) == pytest.approx(
            _edge_len(front if "front" in armhole else back, armhole) + CAP_EASE_MM
        )

    side = next(s for s in front.outline.segments if s.edge_id == "front.side")
    notches = sorted(
        (n.position for n in front.notches if n.edge_id == "front.side"), key=lambda q: q.y
    )
    for q, t in zip(notches, (0.25, 0.75), strict=True):  # 100 and 300 mm of 400
        assert q.x == pytest.approx(side.start.x + t * (side.end.x - side.start.x))
        assert q.y == pytest.approx(side.start.y + t * (side.end.y - side.start.y))
    for new_p, old_p in ((front, ir.piece("FRONT")), (back, ir.piece("BACK"))):
        g, g0 = new_p.grainline, old_p.grainline  # same direction; length follows the piece
        v, v0 = (
            (g.end.x - g.start.x, g.end.y - g.start.y),
            (g0.end.x - g0.start.x, g0.end.y - g0.start.y),
        )
        assert v[0] * v0[1] - v[1] * v0[0] == pytest.approx(0, abs=1e-6)
        assert v[0] * v0[0] + v[1] * v0[1] > 0
    dart = front.internal_lines[0].line.points
    assert dart[0].y == pytest.approx(y0) and dart[2].y == pytest.approx(y0)

    OUT.mkdir(parents=True, exist_ok=True)
    stem = f"{out.design_id}__bodice-reshaped"
    vectors = {"svg": write_svg(out), "dxf": write_dxf(out)}
    for ext, data in vectors.items():
        (OUT / f"{stem}.{ext}").write_bytes(data)
    for ext, reader in (("svg", read_svg), ("dxf", read_dxf)):
        rec = reader(vectors[ext], f"{stem}.{ext}", reference=out).ir
        assert compare_ir(out, rec)["max_dev_mm"] <= 0.1
    aama = write_production_dxf(out, "aama", spec)
    (OUT / f"{stem}.aama.dxf").write_bytes(aama)
    report = check_production_dxf(aama, out)
    assert report["ok"], report["issues"]


def test_chained_reshape_drift_is_small(ir: PatternIR) -> None:
    """Reshaping a reshape is not exact for interior marks (the mean value map is exact only for
    affine changes); the CLI therefore always reshapes from the stored base."""
    back = apply_parameters(apply_parameters(ir, NEW), {p.name: p.value for p in ir.parameters})
    assert compare_ir(ir, back)["max_dev_mm"] <= 1.0


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"hem_delta_mm": 60.0}, "outside its safe range"),
        ({"collar_mm": 10.0}, "unknown parameters"),
    ],
)
def test_reshape_refuses(ir: PatternIR, values: dict[str, float], match: str) -> None:
    with pytest.raises(ReshapeError, match=match):
        apply_parameters(ir, values)


def test_reshape_refuses_collapsed_piece(ir: PatternIR) -> None:
    """Bounds too wide: raising the hem to the shoulder collapses the pieces."""
    data = ir.model_dump(mode="json")
    data["parameters"][1]["min"] = -1000.0
    loose = PatternIR.model_validate(data)
    with pytest.raises(ReshapeError, match="collapses"):
        apply_parameters(loose, {"hem_delta_mm": -600.0})


def test_cli_reshape_updates_draft(
    ir: PatternIR, spec: GarmentSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    store = LocalDraftStore.default()
    store.save(ir, spec)
    assert main(["reshape", ir.design_id, "hem_delta_mm=25", "--out", str(tmp_path / "v")]) == 0
    assert store.load(ir.design_id).ir.parameter("hem_delta_mm").value == 25.0
    assert sorted(f.suffix for f in (tmp_path / "v").iterdir()) == [".dxf", ".svg"]
    assert main(["reshape", ir.design_id, "hem_delta_mm=99"]) == 1
    assert store.load(ir.design_id).ir.parameter("hem_delta_mm").value == 25.0

    assert main(["reshape", ir.design_id, "sleeve_len_mm=600", "--out", str(tmp_path / "v")]) == 0
    draft = store.load(ir.design_id)
    assert draft.ir == apply_parameters(ir, {"hem_delta_mm": 25.0, "sleeve_len_mm": 600.0})
    assert main(["reshape", ir.design_id, "hem_delta_mm=0", "sleeve_len_mm=450"]) == 0
    assert store.load(ir.design_id).ir == ir
