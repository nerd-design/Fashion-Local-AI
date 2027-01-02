"""Stage 2: hand-edited SVG / DXF -> re-ingest -> production validation -> production files.

Validation errors stop before any production file is written; ``report.json`` says why.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fdx_exporters import (
    DEFAULT_PAPERS,
    GradeExportError,
    check_graded_dxf,
    check_graded_nest,
    check_nested_pdf,
    check_pdf,
    check_print_pdf,
    check_production_dxf,
    grade_table,
    write_graded_nest,
    write_nested_pdf,
    write_pdf,
    write_print_pdf,
    write_production_dxf,
    write_rul,
)
from fdx_roundtrip import IngestError, read_dxf, read_svg
from fdx_roundtrip.store import DraftNotFound, DraftStore
from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec, PatternIR
from fdx_schema import rtvc as C
from fdx_schema.design_id import find_design_ids

from .grade import check_sizes
from .validate import errors, validate

PROFILES = ("aama", "astm")
READERS = {".svg": read_svg, ".dxf": read_dxf}


@dataclass
class FinalizeResult:
    ok: bool
    status: str  # "finalized" | "rejected" | "ingest_failed" | "export_failed"
    report: dict[str, Any]
    out: Path

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1


def _design_ids(data: bytes, file_name: str) -> list[str]:
    return find_design_ids(file_name + "\n" + data.decode("latin-1"))


def _size_spec(spec: GarmentSpec | None, label: str) -> GarmentSpec | None:
    """The spec with ``label`` as its size, for the labels on a graded size's print."""
    if spec is None:
        return None
    size = next((s for s in spec.size_chart if s.label == label), None)
    size = size or spec.size.model_copy(update={"label": label})
    return spec.model_copy(update={"size": size})


def _slug(file_name: str) -> str:
    stem = Path(file_name).stem
    return stem.split("__", 1)[1] if "__" in stem else "pattern"


def _write_report(out: Path, report: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")


def finalize(
    data: bytes,
    file_name: str,
    out: Path,
    *,
    reference: PatternIR | None = None,
    spec: GarmentSpec | None = None,
    store: DraftStore | None = None,
    profiles: tuple[str, ...] = PROFILES,
    papers: tuple[str, ...] = DEFAULT_PAPERS,
) -> FinalizeResult:
    """Finalize one hand-edited vector file into ``out``.

    The reference draft comes from ``reference`` or, by the design_id found in the file, from
    ``store``. On success the recovered pattern becomes the stored base draft.
    """
    report: dict[str, Any] = {
        "run": {"timestamp": datetime.now(UTC).isoformat(timespec="seconds")},
        "contract_version": C.CONTRACT_VERSION,
        "input": {"file": file_name, "sha256": hashlib.sha256(data).hexdigest()},
    }

    def done(status: str, ok: bool) -> FinalizeResult:
        report["status"] = status
        _write_report(out, report)
        return FinalizeResult(ok, status, report, out)

    reader = READERS.get(Path(file_name).suffix.lower())
    if reader is None:
        report["error"] = f"unsupported file type {Path(file_name).suffix!r}; use .svg or .dxf"
        return done("ingest_failed", False)

    ref_source = "argument" if reference is not None else None
    if reference is None and store is not None:
        for did in _design_ids(data, file_name):
            try:
                draft = store.load(did)
            except DraftNotFound:
                continue
            # The current draft is what the designer was given (after any reshape).
            reference, spec, ref_source = draft.ir, spec or draft.spec, "draft_store"
            break
    report["reference"] = ref_source or "none"

    try:
        ingested = reader(data, file_name, reference=reference)
    except IngestError as e:
        report["error"] = str(e)
        return done("ingest_failed", False)
    ir = ingested.ir
    ingest = ingested.report.to_dict()
    report["design_id"] = ir.design_id
    report["ingest"] = ingest
    report["pieces"] = [p.name for p in ir.pieces]
    report["seams"] = len(ir.seams)

    issues = validate(ir, ingest["warnings"])
    report["validation"] = [i.to_dict() for i in issues]
    if reference is None:
        report["validation"].append(
            {
                "level": "warning",
                "code": "no_reference",
                "message": "no reference draft: seams and notch kinds are not checked",
            }
        )
    graded, grade_issues = check_sizes(ir)
    if ir.grading is not None:
        report["grading"] = {
            "sample": ir.grading.sample,
            "sizes": ir.grading.labels(),
            "issues": [i.to_dict() for i in grade_issues],
        }
    if errors(issues) or errors(grade_issues):
        return done("rejected", False)

    stem = f"{ir.design_id}__{_slug(file_name)}"
    files: dict[str, bytes] = {}
    checks: dict[str, dict[str, Any]] = {}
    table = None
    if ir.grading is not None:
        try:
            table = grade_table(ir, graded, stem, ir.grading.labels())
        except GradeExportError as e:
            report["error"] = str(e)
            return done("export_failed", False)
        files[f"{stem}.rul"] = write_rul(table)
        name = f"{stem}.astm-nest.dxf"
        files[name] = write_graded_nest(table, graded, spec)
        checks[name] = check_graded_nest(files[name], table, graded)
    for profile in profiles:
        name = f"{stem}.{profile}.dxf"
        files[name] = write_production_dxf(ir, profile, spec, table)  # type: ignore[arg-type]
        checks[name] = check_production_dxf(files[name], ir, profile)  # type: ignore[arg-type]
        if table is not None:
            regrade = check_graded_dxf(files[name], files[f"{stem}.rul"], graded, profile)  # type: ignore[arg-type]
            checks[name]["grading"] = regrade
            checks[name]["issues"] += regrade["issues"]
            checks[name]["ok"] = checks[name]["ok"] and regrade["ok"]
    for paper in papers:
        tag = paper.replace(":", "")
        name = f"{stem}.print-{tag}.pdf"
        files[name] = write_print_pdf(ir, paper, spec)
        checks[name] = check_print_pdf(files[name], ir, paper)
        if table is None:
            continue
        name = f"{stem}.nested-{tag}.pdf"
        files[name] = write_nested_pdf(ir, graded, paper, spec)
        checks[name] = check_nested_pdf(files[name], ir, graded, paper)
        if paper != "a0":
            continue  # one print per size is enough; tiled pages would multiply by sizes
        for label, g in graded.items():
            name = f"{stem}.{label}.print-{tag}.pdf"
            files[name] = write_print_pdf(g, paper, _size_spec(spec, label))
            checks[name] = check_print_pdf(files[name], g, paper)
    files[f"{stem}.svg"] = write_svg(ir)
    pdf = write_pdf(ir)
    files[f"{stem}.ai"] = pdf
    checks[f"{stem}.ai"] = check_pdf(pdf, ir)
    files[f"{stem}.patternir.json"] = (ir.model_dump_json(indent=2) + "\n").encode()
    for label, g in graded.items():
        files[f"{stem}.{label}.patternir.json"] = (g.model_dump_json(indent=2) + "\n").encode()

    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_bytes(content)
    report["files"] = {
        name: {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        for name, content in files.items()
    }
    report["checks"] = checks
    if not all(c["ok"] for c in checks.values()):
        return done("export_failed", False)
    if store is not None:
        store.save(ir, spec)
    return done("finalized", True)
