"""``fdx`` command line."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.store import DraftNotFound, LocalDraftStore
from fdx_roundtrip.svg_io import write_svg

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
    except ReshapeError as e:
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fdx")
    sub = parser.add_subparsers(dest="cmd", required=True)
    poc = sub.add_parser("poc", help="run the round-trip proof of concept")
    poc.add_argument("--out", type=Path, default=None)
    rs = sub.add_parser("reshape", help="change parameter values of a stored draft")
    rs.add_argument("design_id")
    rs.add_argument("values", nargs="*", type=_assignment, help="name=value; none lists them")
    rs.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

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
