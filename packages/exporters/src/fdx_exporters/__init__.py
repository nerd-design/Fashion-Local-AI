"""Exporters from PatternIR: SVG, PDF, PDF-compatible AI, generic DXF and production DXF-AAMA /
ASTM. Each has a self-check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec, PatternIR

from .aama import check_production_dxf, read_production_dxf, write_production_dxf
from .dxf import check_dxf, export_dxf
from .grading import (
    GradeExportError,
    GradeTable,
    check_graded_dxf,
    check_graded_nest,
    grade_table,
    read_rul,
    write_graded_nest,
    write_rul,
)
from .pdf import check_pdf, write_pdf
from .print_pdf import (
    DEFAULT_PAPERS,
    check_nested_pdf,
    check_print_pdf,
    plan_print,
    write_nested_pdf,
    write_print_pdf,
)


def export_ai(ir: PatternIR) -> bytes:
    """PDF-compatible Illustrator file: a layered PDF 1.5 saved with the ``.ai`` extension."""
    return write_pdf(ir)


NAMES = {"aama": "aama.dxf", "astm": "astm.dxf"}


def _print_key(paper: str) -> str:
    return "print_" + paper.replace(":", "")


def export_all(
    ir: PatternIR, out_dir: Path, stem: str, spec: GarmentSpec | None = None
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "svg": write_svg(ir),
        "pdf": write_pdf(ir),
        "ai": export_ai(ir),
        "dxf": export_dxf(ir),
        "aama": write_production_dxf(ir, "aama", spec),
        "astm": write_production_dxf(ir, "astm", spec),
    }
    for paper in DEFAULT_PAPERS:
        files[_print_key(paper)] = write_print_pdf(ir, paper, spec)
    names = {k: f"{stem}.{NAMES.get(k, k)}" for k in files}
    names |= {_print_key(p): f"{stem}.print-{p.replace(':', '')}.pdf" for p in DEFAULT_PAPERS}
    for k, data in files.items():
        (out_dir / names[k]).write_bytes(data)
    checks = {
        "pdf": check_pdf(files["pdf"], ir),
        "ai": check_pdf(files["ai"], ir),
        "dxf": check_dxf(files["dxf"]),
        "aama": check_production_dxf(files["aama"], ir, "aama"),
        "astm": check_production_dxf(files["astm"], ir, "astm"),
    }
    for paper in DEFAULT_PAPERS:
        checks[_print_key(paper)] = check_print_pdf(files[_print_key(paper)], ir, paper)
    return {"files": names, "checks": checks, "bytes": files}


__all__ = [
    "DEFAULT_PAPERS",
    "GradeExportError",
    "GradeTable",
    "check_graded_dxf",
    "check_graded_nest",
    "check_nested_pdf",
    "grade_table",
    "read_rul",
    "write_graded_nest",
    "write_nested_pdf",
    "write_rul",
    "check_dxf",
    "check_pdf",
    "check_print_pdf",
    "check_production_dxf",
    "export_ai",
    "export_all",
    "export_dxf",
    "plan_print",
    "read_production_dxf",
    "write_pdf",
    "write_print_pdf",
    "write_production_dxf",
]
