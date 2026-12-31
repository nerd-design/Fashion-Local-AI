"""Generic DXF export (R2013, mm) with audit self-check."""

from __future__ import annotations

import io
from typing import Any

from ezdxf.filemanagement import read
from fdx_roundtrip.dxf_io import write_dxf
from fdx_schema import PatternIR
from fdx_schema import rtvc as C


def export_dxf(ir: PatternIR, version: str = C.DXF_VERSION) -> bytes:
    return write_dxf(ir, version)


def check_dxf(data: bytes) -> dict[str, Any]:
    doc = read(io.StringIO(data.decode("utf-8")))
    auditor = doc.audit()
    result = {
        "dxfversion": doc.dxfversion,
        "insunits": doc.header.get("$INSUNITS", 0),
        "audit_errors": len(auditor.errors),
        "audit_fixes": len(auditor.fixes),
    }
    result["ok"] = (
        result["audit_errors"] == 0
        and result["audit_fixes"] == 0
        and result["insunits"] == C.DXF_INSUNITS_MM
    )
    return result
