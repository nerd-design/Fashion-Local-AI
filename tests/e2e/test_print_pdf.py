"""Milestone 2 E2E: true-scale print PDFs (A0, 914 mm roll, tiled A4 and US Letter).

Artifacts: ``artifacts/print/<timestamp>/`` (one PDF per paper and report.json).
"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fdx_exporters import DEFAULT_PAPERS, check_print_pdf, plan_print, write_print_pdf
from fdx_exporters.print_pdf import OVERLAP_MM, PT, _hits, _item_polys
from fdx_roundtrip import bodice_from_spec
from fdx_schema import GarmentSpec, PatternIR
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "print" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


@pytest.fixture(scope="module")
def spec() -> GarmentSpec:
    return GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )


@pytest.fixture(scope="module")
def ir(spec: GarmentSpec) -> PatternIR:
    return bodice_from_spec(spec)


@pytest.mark.parametrize("paper", DEFAULT_PAPERS)
def test_print_pdf(ir: PatternIR, spec: GarmentSpec, paper: str) -> None:
    data = write_print_pdf(ir, paper, spec)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{ir.design_id}__bodice.print-{paper.replace(':', '')}.pdf").write_bytes(data)
    report = check_print_pdf(data, ir, paper)
    (OUT / f"report-{paper.replace(':', '')}.json").write_text(json.dumps(report, indent=2))
    assert report["ok"], report["issues"]
    assert report["curve_dev_mm"] <= 1e-3  # native curves: polylines would be ~0.05 mm off
    assert write_print_pdf(ir, paper, spec) == data


def test_paper_modes(ir: PatternIR) -> None:
    roll = plan_print(ir, "roll:914")
    assert not roll.tiled and roll.page_mm[0] == 914.0
    a0 = plan_print(ir, "a0")
    assert a0.tiled and {a0.page_mm} <= {(841.0, 1189.0)}
    a4 = plan_print(ir, "a4")
    assert a4.tiled and len(a4.tiles) + len(a4.skipped) == a4.rows * a4.cols
    polys = _item_polys(ir, a4)
    assert not any(_hits(p, t.window) for t in a4.skipped for p in polys)
    letter = plan_print(ir, "letter")
    assert letter.page_mm == (215.9, 279.4)


def test_roll_turns_pieces_to_save_paper(ir: PatternIR) -> None:
    import math

    from fdx_exporters.print_pdf import _pack, _upright

    plan = plan_print(ir, "roll:914")
    upright_len = _pack(ir, 914 - 20)[2][1]
    assert plan.size_mm[1] < upright_len - 100, (plan.size_mm, upright_len)
    turned = [
        pl.name
        for pl in plan.placements
        if abs(abs(pl.angle - _upright(ir.piece(pl.name))) - math.pi / 2) < 1e-9
    ]
    assert turned, "at least one piece lies sideways"
    assert plan.size_mm[0] <= 894 + 1e-9


def _upright_tiles(ir: PatternIR, paper: str) -> int:
    from fdx_exporters import print_pdf as P

    sheet = P.PAPERS[paper]
    printable = (sheet[0] - 2 * P.MARGIN_MM, sheet[1] - 2 * P.MARGIN_MM)
    step = printable[0] - OVERLAP_MM
    counts = []
    for cols in range(1, P.MAX_TILE_COLS + 1):
        packed = P._try_pack(ir, cols * step + OVERLAP_MM, frozenset())
        if packed is not None:
            plan = P.PrintPlan(paper, sheet, packed[2], packed[0], packed[1])
            counts.append(len(P._tiles(ir, plan, printable)[0]))
    return min(counts)


@pytest.mark.parametrize("paper", ["a4", "letter"])
def test_tiles_never_worse_with_turning(ir: PatternIR, paper: str) -> None:
    assert len(plan_print(ir, paper).tiles) <= _upright_tiles(ir, paper)


def test_letter_turns_pieces_to_save_tiles(ir: PatternIR) -> None:
    assert len(plan_print(ir, "letter").tiles) < _upright_tiles(ir, "letter")


def test_sheet_fits_only_with_turning(ir: PatternIR) -> None:
    from fdx_exporters.print_pdf import _pack, _plan_sheet

    sheet = (940.0, 1160.0)
    assert all(_pack(ir, page[0] - 20)[2][1] > page[1] - 20 for page in (sheet, sheet[::-1]))
    plan = _plan_sheet(ir, "custom", sheet)
    assert plan is not None and plan.size_mm[1] <= plan.page_mm[1] - 20


def test_tile_geometry(ir: PatternIR, spec: GarmentSpec) -> None:
    plan = plan_print(ir, "a4")
    reader = PdfReader(io.BytesIO(write_print_pdf(ir, "a4", spec)))
    assert len(reader.pages) == 1 + len(plan.tiles)
    first = reader.pages[1]
    assert float(first.mediabox.width) / PT == pytest.approx(210.0)
    row = sorted((t for t in plan.tiles if t.row == 0), key=lambda t: t.col)
    for a, b in zip(row, row[1:], strict=False):
        if b.col == a.col + 1:
            assert a.window[2] - b.window[0] == pytest.approx(OVERLAP_MM)


def test_single_sheet_when_it_fits(ir: PatternIR, spec: GarmentSpec) -> None:
    one = ir.model_copy(update={"pieces": [ir.piece("SLEEVE")], "seams": [], "parameters": []})
    plan = plan_print(one, "a0")
    assert not plan.tiled
    data = write_print_pdf(one, "a0", spec)
    assert check_print_pdf(data, one, "a0")["ok"]
    assert len(PdfReader(io.BytesIO(data)).pages) == 1
