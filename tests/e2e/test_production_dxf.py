"""Milestone 2 E2E: production DXF-AAMA / ASTM and PatternIR parameters.

1. Our reader understands real AAMA files (Seamly2D references in tests/fixtures/aama).
2. The bodice draft writes AAMA (R12) and ASTM (R2000) files that pass the structure checker,
   read back within 0.1 mm and are byte-identical across runs.
3. Parameters keep their bounds and seam-pair constraints.
Artifacts: ``artifacts/production/<timestamp>/``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_exporters import check_production_dxf, read_production_dxf, write_production_dxf
from fdx_roundtrip import bodice_from_spec
from fdx_roundtrip import geom as G
from fdx_schema import GarmentSpec, PatternIR
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
AAMA = ROOT / "tests/fixtures/aama"
OUT = ROOT / "artifacts" / "production" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


@pytest.fixture(scope="module")
def spec() -> GarmentSpec:
    return GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )


@pytest.fixture(scope="module")
def ir(spec: GarmentSpec) -> PatternIR:
    return bodice_from_spec(spec)


@pytest.mark.parametrize("name", ["seamly2d_aama_r12.dxf", "seamly2d_aama_r14.dxf"])
def test_reads_seamly2d_reference(name: str) -> None:
    f = read_production_dxf((AAMA / name).read_bytes())
    assert f.audit_errors == 0
    assert sorted(f.pieces) == ["BACK", "FRONT"]
    front = f.pieces["FRONT"]
    assert len(front.boundaries) == 1 and len(front.sew_lines) == 1
    x0, y0, x1, y1 = G.bbox(front.boundaries[0])
    assert (x1 - x0, y1 - y0) == pytest.approx((220.0, 320.0), abs=1e-6)
    assert len(front.grain) == 1 and len(front.internals) == 1
    ring = front.boundaries[0]
    assert any(min(G.dist_point_ring(q, ring) for q in line) < 0.01 for line in front.notches)
    assert "Piece Name: FRONT" in front.texts


@pytest.mark.parametrize("profile", ["aama", "astm"])
def test_production_dxf(ir: PatternIR, spec: GarmentSpec, profile: str) -> None:
    data = write_production_dxf(ir, profile, spec)  # type: ignore[arg-type]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{ir.design_id}__bodice.{profile}.dxf").write_bytes(data)
    report = check_production_dxf(data, ir, profile)  # type: ignore[arg-type]
    assert report["ok"], report["issues"]
    assert 0 < report["curve_chord_mm"] <= 0.05  # curves as polylines, chord error bounded
    assert report["max_dev_mm"] <= 1e-5
    assert set(report["metrics"]["FRONT"]) == {
        "boundary",
        "sew",
        "notches",
        "grain",
        "drill",
        "internal",
    }
    assert write_production_dxf(ir, profile, spec) == data  # type: ignore[arg-type]
    texts = read_production_dxf(data).pieces["BACK"].texts
    assert f"Annotation: {ir.design_id}" in texts and f"Size: {spec.size.label}" in texts


def test_checker_rejects_misplaced_notch(ir: PatternIR) -> None:
    data = write_production_dxf(ir).decode("cp1252")
    bad = data.replace("\n  8\n4\n", "\n  8\n7\n", 1)  # a notch line moved to the grain layer
    assert not check_production_dxf(bad.encode("cp1252"), ir)["ok"]


def test_parameters_bounds_and_seam_pairs(ir: PatternIR) -> None:
    assert ir.parameter("hem_delta_mm").value == 0.0
    data = ir.model_dump(mode="json")
    data["parameters"][0]["value"] = 900.0
    with pytest.raises(ValidationError, match="outside"):
        PatternIR.model_validate(data)
    data = ir.model_dump(mode="json")
    data["parameters"][2]["moves"].append(
        {"piece": "FRONT", "edge_id": "front.armhole", "dx": 0.0, "dy": 1.0}
    )
    with pytest.raises(ValidationError, match="breaks seam front.side<->back.side"):
        PatternIR.model_validate(data)
