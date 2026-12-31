"""Exporters from PatternIR: SVG, PDF, PDF-compatible AI, generic DXF. Each has a self-check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fdx_roundtrip.svg_io import write_svg
from fdx_schema import PatternIR

from .dxf import check_dxf, export_dxf
from .pdf import check_pdf, write_pdf


def export_ai(ir: PatternIR) -> bytes:
    """PDF-compatible Illustrator file: a layered PDF 1.5 saved with the ``.ai`` extension."""
    return write_pdf(ir)


def export_all(ir: PatternIR, out_dir: Path, stem: str) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "svg": write_svg(ir),
        "pdf": write_pdf(ir),
        "ai": export_ai(ir),
        "dxf": export_dxf(ir),
    }
    for ext, data in files.items():
        (out_dir / f"{stem}.{ext}").write_bytes(data)
    checks = {
        "pdf": check_pdf(files["pdf"], ir),
        "ai": check_pdf(files["ai"], ir),
        "dxf": check_dxf(files["dxf"]),
    }
    return {"files": {ext: f"{stem}.{ext}" for ext in files}, "checks": checks, "bytes": files}


__all__ = ["check_dxf", "check_pdf", "export_ai", "export_all", "export_dxf", "write_pdf"]
