"""Real Affinity re-exports (tests/fixtures/affinity) re-ingest with the designer's edit intact.

The designer moved the NOTCH layer sideways. Expected outcome: everything else matches the draft
within 0.1 mm, notches pushed off the seam snap back onto it, and the notch that slid along its
edge (front.top) keeps the designer's move.
Artifacts: ``artifacts/affinity/<timestamp>/``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_exporters import export_all
from fdx_pattern_finalizer import validate
from fdx_roundtrip import bodice_from_spec, compare_ir, read_dxf, read_svg
from fdx_schema import GarmentSpec, PatternIR
from fdx_schema import rtvc as C

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/affinity"
STEM = "FD-01MB78QN00000G40R40M30E209-R__front-bodice"
OUT = ROOT / "artifacts" / "affinity" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

CASES = {
    "svg": (read_svg, "px@72", 38 * 25.4 / 72),
    "dxf": (read_dxf, "mm", 2.4553),
}


@pytest.fixture(scope="module")
def reference() -> PatternIR:
    spec = GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )
    return bodice_from_spec(spec)


@pytest.mark.parametrize("ext", sorted(CASES))
def test_affinity_round_trip(ext: str, reference: PatternIR) -> None:
    reader, source, shift = CASES[ext]
    path = FIXTURES / f"{STEM}.{ext}"
    result = reader(path.read_bytes(), path.name, reference=reference)
    report = result.report.to_dict()
    rec = result.ir

    assert rec.design_id == reference.design_id
    assert report["design_id_source"] == "id_layer"
    assert report["calibration"]["inferred_source"] == source
    assert report["calibration"]["rotation_deg"] == 0

    cmp = compare_ir(reference, rec)
    assert cmp["problems"] == []
    metrics = cmp["pieces"]["FRONT"]
    assert {k: v for k, v in metrics.items() if k != "notch_max" and v > C.TOLERANCE_MM} == {}

    ref_notches = {(n.edge_id, n.position.x, n.position.y) for n in reference.pieces[0].notches}
    moved = []
    for n in rec.pieces[0].notches:
        d = min(
            ((n.position.x - x) ** 2 + (n.position.y - y) ** 2) ** 0.5
            for e, x, y in ref_notches
            if e == n.edge_id
        )
        if d > C.TOLERANCE_MM:
            moved.append((n.edge_id, d))
    assert len(moved) == 1 and moved[0][0] == "front.top"
    assert moved[0][1] == pytest.approx(shift, abs=0.01)
    assert any("snapped" in w for w in report["warnings"])

    assert validate(rec) == []
    exported = export_all(rec, OUT / ext, rec.design_id)
    assert all(chk["ok"] for chk in exported["checks"].values()), exported["checks"]
    (OUT / ext / "recovered.patternir.json").write_text(rec.model_dump_json(indent=2))
