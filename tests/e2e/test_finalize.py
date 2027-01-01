"""Milestone 2 Stage 2 E2E: ``fdx finalize`` from a hand-edited file to production files.

1. The real Affinity SVG and DXF re-exports finalize into DXF-AAMA, DXF-ASTM, A0 / roll / A4 /
   Letter PDFs, SVG, AI and report.json, using the draft found by design_id in the store.
2. Seam-breaking edits (V1-V3) are rejected: exit 1, report.json only, no production files.
Artifacts: ``artifacts/finalize/<timestamp>/``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_pattern_finalizer.cli import main
from fdx_roundtrip import LocalDraftStore, bodice_from_spec, front_from_spec
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.edits import EDITS
from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec

ROOT = Path(__file__).resolve().parents[2]
AFFINITY = ROOT / "tests/fixtures/affinity"
OUT = ROOT / "artifacts" / "finalize" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
PRODUCTION = (
    ".aama.dxf",
    ".astm.dxf",
    ".print-a0.pdf",
    ".print-roll914.pdf",
    ".print-a4.pdf",
    ".print-letter.pdf",
    ".svg",
    ".ai",
)


@pytest.fixture
def spec() -> GarmentSpec:
    return GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalDraftStore:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "fdx"))
    return LocalDraftStore.default()


@pytest.mark.parametrize("ext", ["svg", "dxf"])
def test_finalize_affinity_fixture(ext: str, spec: GarmentSpec, store: LocalDraftStore) -> None:
    store.save(front_from_spec(spec), spec)
    src = next(AFFINITY.glob(f"*.{ext}"))
    out = OUT / f"affinity-{ext}"
    assert main(["finalize", str(src), "--out", str(out)]) == 0

    report = json.loads((out / "report.json").read_text())
    assert report["status"] == "finalized"
    assert report["reference"] == "draft_store"
    assert report["design_id"] == spec.design_id
    assert not [i for i in report["validation"] if i["level"] == "error"]
    assert all(c["ok"] for c in report["checks"].values()), report["checks"]
    stem = src.stem
    for suffix in PRODUCTION:
        assert (out / f"{stem}{suffix}").stat().st_size > 0, suffix
    assert set(report["files"]) == {p.name for p in out.iterdir()} - {"report.json"}
    assert store.load(spec.design_id).base.provenance.source == "reingested"


SIDE, CAP_FRONT = "front.side<->back.side", "front.armhole<->sleeve.cap_front"


@pytest.mark.parametrize(
    ("edit", "ext", "code", "seam"),
    [
        ("V1", "svg", "seam_length", SIDE),
        ("V2", "dxf", "notch_count", SIDE),
        ("V3", "svg", "notch_match", SIDE),
        ("V4", "dxf", "ease_out_of_range", CAP_FRONT),
        ("V5", "svg", "notch_match", CAP_FRONT),
    ],
)
def test_finalize_rejects_broken_seams(
    edit: str,
    ext: str,
    code: str,
    seam: str,
    spec: GarmentSpec,
    store: LocalDraftStore,
    tmp_path: Path,
) -> None:
    draft = bodice_from_spec(spec)
    store.save(draft, spec)
    edited = EDITS[edit](draft)
    src = tmp_path / f"{draft.design_id}__bodice.{ext}"
    src.write_bytes(write_svg(edited) if ext == "svg" else write_dxf(edited))
    out = OUT / f"rejected-{edit}"
    assert main(["finalize", str(src), "--out", str(out)]) == 1

    report = json.loads((out / "report.json").read_text())
    assert report["status"] == "rejected"
    hits = [i for i in report["validation"] if i["level"] == "error" and i["code"] == code]
    assert hits and hits[0]["seam"] == seam
    assert [p.name for p in out.iterdir()] == ["report.json"]
    assert store.load(draft.design_id).base == draft


def test_finalize_accepts_curve_edit(
    spec: GarmentSpec, store: LocalDraftStore, tmp_path: Path
) -> None:
    """V6: the designer makes the back cap fuller but keeps its length; Stage 2 accepts it."""
    draft = bodice_from_spec(spec)
    store.save(draft, spec)
    edited = EDITS["V6"](draft)
    src = tmp_path / f"{draft.design_id}__bodice.dxf"
    src.write_bytes(write_dxf(edited))
    out = OUT / "accepted-V6"
    assert main(["finalize", str(src), "--out", str(out), "--paper", "a0"]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["status"] == "finalized"
    assert not [i for i in report["validation"] if i["level"] == "error"]
    assert all(c["ok"] for c in report["checks"].values()), report["checks"]
    cap = store.load(draft.design_id).base.piece("SLEEVE").outline.edge("sleeve.cap_back")
    assert [(q.start.x, q.start.y) for q in cap] != [
        (q.start.x, q.start.y) for q in draft.piece("SLEEVE").outline.edge("sleeve.cap_back")
    ]


def test_finalize_bodice_with_sleeve(
    spec: GarmentSpec, store: LocalDraftStore, tmp_path: Path
) -> None:
    draft = bodice_from_spec(spec)
    store.save(draft, spec)
    src = tmp_path / f"{draft.design_id}__bodice.dxf"
    src.write_bytes(write_dxf(draft))
    out = OUT / "bodice-dxf"
    assert main(["finalize", str(src), "--out", str(out), "--paper", "a4,roll:914"]) == 0
    report = json.loads((out / "report.json").read_text())
    assert sorted(report["pieces"]) == ["BACK", "FRONT", "SLEEVE"] and report["seams"] == 5
    assert sorted(p.name.split(".", 1)[1] for p in out.iterdir() if ".print-" in p.name) == [
        "print-a4.pdf",
        "print-roll914.pdf",
    ]


def test_finalize_unsupported_file(store: LocalDraftStore, tmp_path: Path) -> None:
    src = tmp_path / "pattern.png"
    src.write_bytes(b"\x89PNG")
    assert main(["finalize", str(src), "--out", str(tmp_path / "o")]) == 1
    report = json.loads((tmp_path / "o" / "report.json").read_text())
    assert report["status"] == "ingest_failed" and "unsupported" in report["error"]
