"""``fdx`` command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fdx_roundtrip.store import LocalDraftStore

from .poc import default_out_dir, run_poc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fdx")
    sub = parser.add_subparsers(dest="cmd", required=True)
    poc = sub.add_parser("poc", help="run the round-trip proof of concept")
    poc.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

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
