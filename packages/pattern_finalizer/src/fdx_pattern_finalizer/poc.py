"""Round-trip proof of concept: generate, store, damage, re-ingest, compare, validate, export."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fdx_exporters import export_all
from fdx_roundtrip import IngestError, block_from_spec, compare_ir, read_dxf, read_svg
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.edits import EDITS
from fdx_roundtrip.simulate import apply_scenarios
from fdx_roundtrip.store import DraftStore, LocalDraftStore
from fdx_roundtrip.svg_io import write_svg
from fdx_schema import GarmentSpec, PatternIR
from fdx_schema import rtvc as C

from .validate import errors, validate

REPO_ROOT = Path(__file__).resolve().parents[4]
FIXTURE = REPO_ROOT / "tests/fixtures/bodice_basic.garmentspec.json"
SLUG = "bodice"
REEXPORT_TOLERANCE_MM = 1e-3


@dataclass(frozen=True)
class Case:
    id: str
    scenarios: tuple[str, ...]
    expect_error: str | None = None
    expect_source: str | None = None
    expect_id_source: str | None = None
    check_source: bool = False
    edit: str | None = None
    expect_valid: bool = False
    expect_issue: tuple[str, str] | None = None

    @property
    def format(self) -> str:
        return "dxf" if self.scenarios[0].startswith("D") else "svg"


def _c(
    *scenarios: str,
    error: str | None = None,
    source: str | None = None,
    id_source: str | None = None,
    check_source: bool = True,
) -> Case:
    return Case("+".join(scenarios), scenarios, error, source, id_source, check_source)


MATRIX: tuple[Case, ...] = (
    _c("S0", source="mm", id_source="metadata"),
    _c("S1", source="mm", id_source="id_layer"),
    _c("S2", source="mm x96/72"),
    _c("S3", source="mm x72/96"),
    _c("S4", source="px@72"),
    _c("S5", source="mm"),
    _c("S6", source="mm"),
    _c("S7", source="mm"),
    _c("S7x3", source="mm"),
    _c("S8", source=None),
    _c("S9", source="mm", id_source="file_name"),
    _c("S10", error="mirrored", check_source=False),
    _c("S11", source="px@300", id_source="id_layer"),
    _c("S12", source="mm", id_source="id_layer"),
    _c("S13", source="mm"),
    _c("S1", "S2", "S7", source="mm x96/72"),
    _c("S1", "S3", "S5", "S7", source="mm x72/96"),
    _c("S2", "S6", "S7", source="mm x96/72"),
    _c("S4", "S8", source=None),
    _c("S11", "S7", "S13", source="px@300"),
    _c("S14", source="mm"),
    _c("S15", source="mm"),
    _c("S16", source="mm"),
    _c("S17", source="mm"),
    _c("S18", source="mm"),
    _c("S2", "S17", "S7", source="mm x96/72"),
    _c("S10", "S14", error="mirrored", check_source=False),
    _c("D0", source="mm", id_source="metadata"),
    _c("D1", source="inch"),
    _c("D2", source="mm x96/72"),
    _c("D3", source="mm"),
    _c("D4", source="mm"),
    _c("D5", source="mm"),
    _c("D6", source="mm", id_source="id_layer"),
    _c("D7", source=None),
    _c("D8", source="mm", id_source="id_layer"),
    _c("D9", source="mm", id_source="file_name"),
    _c("D3", "D4", "D6", source="mm", id_source="id_layer"),
    _c("D2", "D5", "D7", source=None),
    _c("D3", "D4", "D5", "D6", "D7", "D8", source=None, id_source="id_layer"),
    _c("D10", source="mm"),
    _c("D11", source="mm"),
    _c("D3", "D4", "D11", source="mm"),
    # Curves: extra nodes, curves as polylines, fit-point splines.
    _c("S19", source="mm"),
    _c("S11", "S19", "S7", source="px@300", id_source="id_layer"),
    _c("D12", source="mm"),
    _c("D13", source="mm"),
    _c("D12", "D11", source="mm"),
    # Design edits that break a seam: Stage 2 must stop with an error naming the seam.
    Case("V1+S0", ("S0",), edit="V1", expect_issue=("seam_length", "front.side<->back.side")),
    Case("V2+S4", ("S4",), edit="V2", expect_issue=("notch_count", "front.side<->back.side")),
    Case("V3+D0", ("D0",), edit="V3", expect_issue=("notch_match", "front.side<->back.side")),
    Case(
        "V4+S0",
        ("S0",),
        edit="V4",
        expect_issue=("ease_out_of_range", "front.armhole<->sleeve.cap_front"),
    ),
    Case(
        "V5+D0",
        ("D0",),
        edit="V5",
        expect_issue=("notch_match", "front.armhole<->sleeve.cap_front"),
    ),
    # Neckline and bust dart edits (M5).
    Case("V7+S0", ("S0",), edit="V7", expect_issue=("seam_length", "front.top<->back.top")),
    Case("V8+D0", ("D0",), edit="V8", expect_issue=("neck_depth", "front.cf")),
    Case("V9+S4", ("S4",), edit="V9", expect_issue=("dart_legs", "front.side")),
    # A valid curve edit (cap reshaped, same length): Stage 2 must accept it.
    Case("V6+S11", ("S11",), edit="V6", expect_valid=True),
    Case("V6+D12", ("D12",), edit="V6", expect_valid=True),
)


def _clean(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_clean(x) for x in v]
    return v


def file_name(ir: PatternIR, ext: str) -> str:
    return f"{ir.design_id}__{SLUG}.{ext}"


def _source(case: Case, ir: PatternIR, originals: dict[str, bytes]) -> bytes:
    if case.edit is None:
        return originals[case.format]
    edited = EDITS[case.edit](ir)
    return write_dxf(edited) if case.format == "dxf" else write_svg(edited)


def run_case(
    case: Case,
    ir: PatternIR,
    originals: dict[str, bytes],
    out: Path,
    spec: GarmentSpec | None = None,
) -> dict[str, Any]:
    case_dir = out / "cases" / case.id
    case_dir.mkdir(parents=True, exist_ok=True)
    name = file_name(ir, case.format)
    damaged = apply_scenarios(_source(case, ir, originals), case.scenarios)
    (case_dir / name).write_bytes(damaged)
    reader = read_dxf if case.format == "dxf" else read_svg
    result: dict[str, Any] = {
        "id": case.id,
        "format": case.format,
        "scenarios": list(case.scenarios),
    }
    failures: list[str] = []
    try:
        ingested = reader(damaged, name, reference=ir)
    except IngestError as e:
        result["error"] = str(e)
        if case.expect_error and case.expect_error in str(e):
            result["passed"] = True
        else:
            result["passed"] = False
            result["failures"] = [f"ingest failed: {e}"]
        return result
    if case.expect_error:
        failures.append(f"expected error containing {case.expect_error!r}")

    rec = ingested.ir
    (case_dir / "recovered.patternir.json").write_text(rec.model_dump_json(indent=2))
    report = ingested.report.to_dict()
    issues = validate(rec, report["warnings"])
    result["validation_issues"] = [i.to_dict() for i in issues]
    if case.expect_issue:
        code, where = case.expect_issue
        hit = [i for i in errors(issues) if i.code == code and where in (i.seam, i.edge)]
        result["passed"] = bool(hit)
        if not hit:
            result["failures"] = [f"expected a {code} error on {where}"]
        return result
    if case.expect_valid:
        errs = errors(issues)
        result["passed"] = not errs
        if errs:
            result["failures"] = [f"validation: {i}" for i in errs]
        return result
    cmp = compare_ir(ir, rec)
    if cmp["max_dev_mm"] > C.TOLERANCE_MM:
        failures.append(f"max deviation {cmp['max_dev_mm']:.4f} mm > {C.TOLERANCE_MM} mm")
    failures += cmp["problems"]
    if rec.design_id != ir.design_id:
        failures.append("design_id not recovered")
    if case.expect_id_source and report["design_id_source"] != case.expect_id_source:
        failures.append(
            f"design_id from {report['design_id_source']}, expected {case.expect_id_source}"
        )
    got_source = report["calibration"]["inferred_source"]
    if case.check_source and got_source != case.expect_source:
        failures.append(f"inferred source {got_source!r}, expected {case.expect_source!r}")
    failures += [f"validation: {i}" for i in errors(issues)]

    exported = export_all(rec, case_dir / "export", ir.design_id, spec)
    checks = exported["checks"]
    for fmt, chk in checks.items():
        if not chk["ok"]:
            failures.append(f"{fmt} export check failed: {chk}")
    again = read_svg(exported["bytes"]["svg"], file_name(rec, "svg"), reference=rec)
    re_dev = compare_ir(rec, again.ir)["max_dev_mm"]
    if re_dev > REEXPORT_TOLERANCE_MM:
        failures.append(f"exported SVG re-ingest deviates {re_dev:.6f} mm")

    result |= {
        "passed": not failures,
        "failures": failures,
        "max_dev_mm": cmp["max_dev_mm"],
        "metrics": cmp["pieces"],
        "ingest": report,
        "exports": {"files": exported["files"], "checks": checks, "svg_reingest_dev_mm": re_dev},
    }
    return result


def run_poc(
    out: Path,
    fixture: Path = FIXTURE,
    matrix: tuple[Case, ...] = MATRIX,
    store: DraftStore | None = None,
) -> dict[str, Any]:
    """Stage 1 saves the draft to ``store``; every case re-ingests against the stored reference."""
    out.mkdir(parents=True, exist_ok=True)
    store = store if store is not None else LocalDraftStore(out / ".fdx")
    spec = GarmentSpec.model_validate_json(fixture.read_text())
    store.save(block_from_spec(spec), spec)
    ir = store.load(spec.design_id).ir
    originals = {"svg": write_svg(ir), "dxf": write_dxf(ir)}
    orig_dir = out / "original"
    orig_dir.mkdir(exist_ok=True)
    (orig_dir / "original.patternir.json").write_text(ir.model_dump_json(indent=2))
    for ext, data in originals.items():
        (orig_dir / file_name(ir, ext)).write_bytes(data)

    cases = [_clean(run_case(c, ir, originals, out, spec)) for c in matrix]
    passed = sum(1 for c in cases if c["passed"])
    worst = max((c.get("max_dev_mm", 0.0) for c in cases), default=0.0)
    report = {
        "run": {"timestamp": datetime.now(UTC).isoformat(timespec="seconds")},
        "contract_version": C.CONTRACT_VERSION,
        "design_id": ir.design_id,
        "tolerance_mm": C.TOLERANCE_MM,
        "summary": {
            "cases": len(cases),
            "passed": passed,
            "failed": len(cases) - passed,
            "worst_dev_mm": worst,
        },
        "cases": cases,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def default_out_dir() -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPO_ROOT / "artifacts" / "poc" / stamp
