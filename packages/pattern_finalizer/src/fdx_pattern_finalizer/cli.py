"""``fdx`` command line."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.store import DraftNotFound, LocalDraftStore
from fdx_roundtrip.svg_io import write_svg

from .finalize import PROFILES, finalize
from .grade import GradeError, grade_rules, with_grading
from .poc import REPO_ROOT, SLUG, default_out_dir, run_poc
from .reshape import ReshapeError, apply_parameters


def _assignment(text: str) -> tuple[str, float]:
    name, sep, value = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError(f"expected name=value, got {text!r}")
    try:
        return name.strip(), float(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"{name}: {value!r} is not a number") from e


def _csv(text: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in text.split(",") if v.strip())


def run_finalize(
    path: Path,
    reference: Path | None,
    out: Path | None,
    profiles: tuple[str, ...],
    papers: tuple[str, ...],
) -> int:
    from fdx_exporters import DEFAULT_PAPERS
    from fdx_schema import PatternIR

    if bad := [p for p in profiles if p not in PROFILES]:
        print(f"error: unknown profile(s) {bad}; use {', '.join(PROFILES)}", file=sys.stderr)
        return 2
    ref = PatternIR.model_validate_json(reference.read_text()) if reference else None
    out = out or REPO_ROOT / "artifacts" / "finalize" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    result = finalize(
        path.read_bytes(),
        path.name,
        out,
        reference=ref,
        store=LocalDraftStore.default(),
        profiles=profiles,
        papers=papers or DEFAULT_PAPERS,
    )
    r = result.report
    print(f"{result.status.upper()}  {path.name}  (reference: {r.get('reference', 'none')})")
    for issue in r.get("validation", []) + r.get("grading", {}).get("issues", []):
        print(f"  {issue['level']}: {issue['message']}")
    if "grading" in r:
        print(f"  graded: {', '.join(r['grading']['sizes'])} (sample {r['grading']['sample']})")
    if "error" in r:
        print(f"  error: {r['error']}")
    for name, chk in r.get("checks", {}).items():
        print(f"  {'ok  ' if chk['ok'] else 'FAIL'} {name}")
    print(f"report: {out / 'report.json'}")
    return result.exit_code


def reshape(design_id: str, values: dict[str, float], out: Path | None) -> int:
    store = LocalDraftStore.default()
    try:
        draft = store.load(design_id)
    except DraftNotFound:
        print(f"no draft {design_id} in {store.dir}", file=sys.stderr)
        return 1
    if not values:
        for p in draft.ir.parameters:
            print(f"{p.name:<20} {p.value:>9.2f} {p.unit}  [{p.min}, {p.max}]  {p.description}")
        return 0
    current = {p.name: p.value for p in draft.ir.parameters}
    try:
        ir = apply_parameters(draft.base, current | values)
        if draft.spec is not None and draft.spec.size_chart:  # the grade follows the new values
            ir = with_grading(ir, grade_rules(draft.spec, current | values)[0])
    except (ReshapeError, GradeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    store.save_reshaped(ir)
    out = out or REPO_ROOT / "artifacts" / "reshape" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    for ext, data in (("svg", write_svg(ir)), ("dxf", write_dxf(ir))):
        (out / f"{ir.design_id}__{SLUG}.{ext}").write_bytes(data)
    for name, v in values.items():
        print(f"{name}: {draft.ir.parameter(name).value:g} -> {v:g}")
    print(f"draft updated in {store.dir}; new vectors in {out}")
    return 0


def _image(text: str) -> tuple[Path, str]:
    path, _, role = text.rpartition(":") if ":" in text else (text, "", "mood")
    return Path(path), role or "mood"


def _color(text: str) -> dict[str, str]:
    hx, _, rest = text.partition(":")
    role, _, name = rest.partition(":")
    return {k: v for k, v in (("hex", hx), ("role", role), ("name", name)) if v}


def run_draft_cmd(args: argparse.Namespace) -> int:
    from fdx_intake import (
        ClaudeIntake,
        IntakeError,
        IntakeModel,
        RecordingIntake,
        ReplayIntake,
        brief_from_data,
        normalize_brief,
        read_brief_data,
        read_size_chart,
    )

    from .draft import run_draft

    notes: list[str] = []
    try:
        data: dict = {}
        if args.brief:
            data, notes = normalize_brief(read_brief_data(args.brief))
            if not isinstance(data, dict):
                raise IntakeError(f"brief {args.brief}: expected a JSON object")
            for img in data.get("images", []):  # brief images are relative to the brief file
                if isinstance(img, dict) and isinstance(img.get("path"), str):
                    img["path"] = str(args.brief.parent / img["path"])
        text = args.text_file.read_text() if args.text_file else args.text
        if text:
            data["text"] = text
        if args.size:
            data["size"] = args.size
        if args.garment:
            data["garment_type"] = args.garment
        if args.size_chart:
            data["size_chart"] = read_size_chart(args.size_chart)
        data["colors"] = [*data.get("colors", []), *(_color(c) for c in args.color)]
        data["materials"] = [*data.get("materials", []), *({"name": m} for m in args.material)]
        data["images"] = [
            *data.get("images", []),
            *({"path": str(p), "role": r} for p, r in args.image),
        ]
        brief, images = brief_from_data(data, Path.cwd(), notes)
        model: IntakeModel = (
            ReplayIntake(args.replay) if args.replay else ClaudeIntake(args.model, args.effort)
        )
        if args.record:
            model = RecordingIntake(model, args.record)
        out = args.out or REPO_ROOT / "artifacts" / "draft" / datetime.now(UTC).strftime(
            "%Y%m%dT%H%M%SZ"
        )
        result = run_draft(brief, images, model, out, LocalDraftStore.default(), notes)
    except (IntakeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    r, b = result.response, result.build
    cost = f"${r.cost_usd:.4f}" if r.cost_usd is not None else "cost unknown"
    print(f"DRAFT  {b.spec.name}  {b.spec.design_id}  ({r.served_model}, {cost})")
    for c in b.choices:
        print(f"  {c['name']:<16} {c['value']:>8g}  {c['source']:<7} {c['reason']}")
    for u in b.unsupported:
        print(f"  not supported yet: {u}")
    for n in result.notes:
        print(f"  {n.level}: {n.text}")
    print(f"report: {result.files['report']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fdx")
    sub = parser.add_subparsers(dest="cmd", required=True)
    poc = sub.add_parser("poc", help="run the round-trip proof of concept")
    poc.add_argument("--out", type=Path, default=None)
    rs = sub.add_parser("reshape", help="change parameter values of a stored draft")
    rs.add_argument("design_id")
    rs.add_argument("values", nargs="*", type=_assignment, help="name=value; none lists them")
    rs.add_argument("--out", type=Path, default=None)
    fin = sub.add_parser("finalize", help="Stage 2: hand-edited SVG/DXF to production files")
    fin.add_argument("file", type=Path)
    fin.add_argument("--reference", type=Path, default=None, help="reference PatternIR JSON")
    fin.add_argument("--out", type=Path, default=None)
    fin.add_argument("--profile", type=_csv, default=PROFILES, help="aama,astm")
    fin.add_argument("--paper", type=_csv, default=(), help="a4,letter,a0,roll:914")
    dr = sub.add_parser("draft", help="Stage 1: design brief to editable draft files (uses AI)")
    dr.add_argument("brief", type=Path, nargs="?", help="brief JSON (designbrief/0.1)")
    dr.add_argument("--text", help="brief text (instead of or over the brief file)")
    dr.add_argument("--text-file", type=Path, help="read the brief text from a file")
    dr.add_argument("--image", type=_image, action="append", default=[], help="path[:role]")
    dr.add_argument("--color", action="append", default=[], help="#RRGGBB[:role[:name]]")
    dr.add_argument("--material", action="append", default=[], help="material name")
    dr.add_argument("--size", help="size label (XS, S, M, L, XL)")
    dr.add_argument("--garment", help="garment type (bodice, top)")
    dr.add_argument(
        "--size-chart", type=Path, help="CSV: size column + one column per measurement (mm)"
    )
    dr.add_argument("--replay", type=Path, help="use a recorded answer; no API call")
    dr.add_argument("--record", type=Path, help="save the answer for later --replay")
    dr.add_argument("--model", help="Claude model id (default: $FDX_INTAKE_MODEL or Sonnet 5.5)")
    dr.add_argument("--effort", default="medium", choices=["low", "medium", "high"])
    dr.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.cmd == "draft":
        return run_draft_cmd(args)

    if args.cmd == "finalize":
        return run_finalize(args.file, args.reference, args.out, args.profile, args.paper)
    if args.cmd == "reshape":
        return reshape(args.design_id, dict(args.values), args.out)

    if args.cmd == "poc":
        out = args.out or default_out_dir()
        report = run_poc(out, store=LocalDraftStore.default())
        s = report["summary"]
        for case in report["cases"]:
            mark = "PASS" if case["passed"] else "FAIL"
            dev = case.get("max_dev_mm")
            detail = f"{dev:.6f} mm" if dev is not None else case.get("error", "")
            print(f"{mark}  {case['id']:<28} {detail}")
            for f in case.get("failures", []):
                print(f"      - {f}")
        print(f"\n{s['passed']}/{s['cases']} passed, worst deviation {s['worst_dev_mm']:.6f} mm")
        print(f"artifacts: {out}")
        return 0 if s["failed"] == 0 else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
