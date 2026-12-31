"""Milestone 0 contracts: fixtures, rejection rules, JSON Schema freshness, RTVC doc sync."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fdx_schema import GarmentSpec, PatternIR, find_design_ids, new_design_id, rtvc
from fdx_schema._export import DEFAULT_DIR, render
from fdx_schema.design_id import from_layer_name, to_layer_name
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/bodice_basic.garmentspec.json"
DID = "FD-01MB78QN00000G40R40M30E209-R"


def _spec() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text())


def _rect(piece: str, w: float, h: float) -> dict[str, Any]:
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    names = ["hem", "side", "neck", "cf"]
    segs = [
        {
            "kind": "line",
            "start": {"x": a[0], "y": a[1]},
            "end": {"x": b[0], "y": b[1]},
            "edge_id": f"{piece.lower()}.{n}",
        }
        for a, b, n in zip(pts, pts[1:] + pts[:1], names, strict=True)
    ]
    return {
        "name": piece,
        "outline": {"segments": segs},
        "grainline": {"start": {"x": w / 2, "y": 100}, "end": {"x": w / 2, "y": 500}},
        "notches": [{"position": {"x": w, "y": 150}, "edge_id": f"{piece.lower()}.side"}],
    }


def _ir() -> dict[str, Any]:
    return {"design_id": DID, "pieces": [_rect("FRONT", 450, 600)]}


def test_fixture_validates_and_round_trips() -> None:
    spec = GarmentSpec.model_validate(_spec())
    assert spec.colors[0].hex == "#1F3A5F"
    assert GarmentSpec.model_validate_json(spec.model_dump_json()) == spec
    ir = PatternIR.model_validate(_ir())
    assert PatternIR.model_validate_json(ir.model_dump_json()) == ir


def _set(d: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    *head, last = path.split(".")
    cur: Any = d
    for k in head:
        cur = cur[int(k)] if isinstance(cur, list) else cur[k]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value
    return d


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("colors.0.hex", "#12345"),
        ("colors.0.hex", "navy"),
        ("size.measurements.bust", -1.0),
        ("size.measurements.not_a_measurement", 10.0),
        ("design_id", DID[:-1] + ("S" if DID[-1] != "S" else "T")),
        ("design_id", "FD-01MB78QN00000G40R40M30E209"),
        ("materials.0.color_ref", "missing"),
        ("seam_allowance_mm", -5.0),
        ("unexpected_field", 1),
    ],
)
def test_garmentspec_rejects(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        GarmentSpec.model_validate(_set(_spec(), path, value))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("pieces.0.outline.segments.3.end", {"x": 0, "y": 5}),
        ("pieces.0.outline.segments.1.edge_id", "front.hem"),
        ("pieces.0.outline.segments.1.edge_id", "back.side"),
        ("pieces.0.notches.0.edge_id", "front.armhole"),
        ("pieces.0.name", "front"),
        ("pieces.0.grainline.end", {"x": 225, "y": 100}),
        ("units", "in"),
    ],
)
def test_patternir_rejects(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        PatternIR.model_validate(_set(_ir(), path, value))


def test_patternir_rejects_duplicate_pieces_and_bad_seams() -> None:
    dup = _ir()
    dup["pieces"].append(_rect("FRONT", 100, 100))
    with pytest.raises(ValidationError):
        PatternIR.model_validate(dup)
    bad_seam = _ir()
    bad_seam["seams"] = [
        {
            "a": {"piece": "FRONT", "edge_id": "front.side"},
            "b": {"piece": "BACK", "edge_id": "back.side"},
        }
    ]
    with pytest.raises(ValidationError):
        PatternIR.model_validate(bad_seam)


def test_design_id_carriers_recover_id() -> None:
    did = new_design_id()
    assert find_design_ids(f"{did}__front-bodice.svg") == [did]
    assert find_design_ids(f"DESIGN_ID {did.lower()}") == [did]
    assert from_layer_name(to_layer_name(did)) == did
    corrupted = did[:5] + ("0" if did[5] != "0" else "1") + did[6:]
    assert find_design_ids(corrupted) == []


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        (1.0, "mm"),
        (25.4 / 72 * 1.0005, "px@72"),
        (25.4 / 96, "px@96"),
        (25.4, "inch"),
        (25.4 / 300, "px@300"),
        (96 / 72, "mm x96/72"),
    ],
)
def test_known_ratio_snapping(measured: float, expected: str) -> None:
    snapped = rtvc.snap_ratio(measured)
    assert snapped is not None and snapped.name == expected


def test_unknown_ratio_is_not_snapped() -> None:
    assert rtvc.snap_ratio(1.01) is None


def test_json_schema_is_fresh() -> None:
    for filename, text in render().items():
        assert (DEFAULT_DIR / filename).read_text() == text, "run `uv run fdx-schema-export`"


def test_rtvc_doc_layer_table_matches_constants() -> None:
    doc = (ROOT / "packages/roundtrip/RTVC.md").read_text()
    rows = re.findall(
        r"^\| `([A-Z]+)` \| [^|]+ \| `(#[0-9A-F]{6})` \| (\d+) \| (yes|no) \|$", doc, re.MULTILINE
    )
    documented = {name: (hexc, int(aci), editable == "yes") for name, hexc, aci, editable in rows}
    expected = {layer.value: (s.hex, s.aci, s.editable) for layer, s in rtvc.LAYER_STYLES.items()}
    assert documented == expected
