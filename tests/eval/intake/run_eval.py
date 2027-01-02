"""Intake quality check: run each brief through `fdx draft`'s pipeline and grade the result.

    uv run python tests/eval/intake/run_eval.py            # live: costs about 2 US cents a brief
    uv run python tests/eval/intake/run_eval.py --replay   # regrade the committed recordings

Grading is rule-based (cases.json), not model-graded. Live runs write artifacts/eval/intake/<time>/
(drafts, report.md, report.json); --save copies the recordings and grades here for CI replay.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fdx_intake import (
    ClaudeIntake,
    IntakeError,
    IntakeModel,
    RecordingIntake,
    ReplayIntake,
    load_brief,
)
from fdx_pattern_finalizer.draft import run_draft

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RECORDINGS = HERE / "recordings"
PASS_NEEDED = 14


@dataclass
class Grade:
    id: str
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    cost_usd: float | None = None
    values: dict[str, float] = field(default_factory=dict)
    unsupported: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(ok for _, ok, _ in self.checks)

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.checks.append((name, ok, detail))


def grade_case(case: dict[str, Any], model: IntakeModel, out: Path) -> Grade:
    g = Grade(case["id"])
    brief, images = load_brief(HERE / case["brief"])
    try:
        result = run_draft(brief, images, model, out)
    except IntakeError as e:
        want = case.get("error")
        g.check("error", bool(want) and want in str(e), str(e))
        return g
    if "error" in case:
        g.check("error", False, f"expected an error containing {case['error']!r}; got a draft")
        return g
    g.cost_usd = result.response.cost_usd
    g.values = {str(c["name"]): float(c["value"]) for c in result.build.choices}  # type: ignore[arg-type]
    g.unsupported = list(result.build.unsupported)
    for name, (lo, hi) in case.get("params", {}).items():
        v = g.values[name]
        g.check(name, lo <= v <= hi, f"{v:g} (want {lo:g}–{hi:g})")
    text = [u.casefold() for u in g.unsupported]
    for group in case.get("flag", []):
        g.check(
            "flag " + "/".join(group),
            any(w in u for u in text for w in group),
            "; ".join(g.unsupported) or "none",
        )
    for word in case.get("no_flag", []):
        bad = [u for u in g.unsupported if word.casefold() in u.casefold()]
        label = f"no flag {word!r}" if word else "no flags"
        g.check(label, not bad, "; ".join(bad) or "ok")
    if "neckline" in case:
        got_neck = result.build.spec.style.neckline.value
        g.check("neckline", got_neck == case["neckline"], got_neck)
    if "measurements" in case:
        m = {k.value: v for k, v in result.build.spec.size.measurements.items()}
        g.check(
            "measurements",
            all(m.get(k) == v for k, v in case["measurements"].items()),
            json.dumps({k: m.get(k) for k in case["measurements"]}),
        )
    if "colors" in case:
        got = [[c.spec.hex, c.spec.name, c.spec.role.value] for c in result.build.colors]
        g.check("colours exact", got == case["colors"], json.dumps(got))
    return g


def report_md(grades: list[Grade], model: str, when: str) -> str:
    passed = sum(g.passed for g in grades)
    costs = [g.cost_usd for g in grades if g.cost_usd is not None]
    lines = [
        f"# Intake quality check — {when}",
        "",
        f"Model `{model}` · **{passed}/{len(grades)} briefs pass** (needed: {PASS_NEEDED}) · "
        f"cost ${sum(costs):.4f}",
        "",
        "| Brief | Result | Values (body / hem / ease bust, waist, hip / sleeve / neck drop) "
        "| Failed checks |",
        "|---|---|---|---|",
    ]
    order = (
        "body_length_mm",
        "hem_delta_mm",
        "bust_ease_mm",
        "waist_ease_mm",
        "hip_ease_mm",
        "sleeve_len_mm",
        "front_neck_drop_mm",
    )
    for g in grades:
        vals = " / ".join(f"{g.values[k]:g}" for k in order) if g.values else "–"
        failed = "; ".join(f"{n}: {d}" for n, ok, d in g.checks if not ok) or "–"
        lines.append(f"| `{g.id}` | {'PASS' if g.passed else 'FAIL'} | {vals} | {failed} |")
    lines += ["", "## Unsupported features reported", ""]
    lines += [f"- `{g.id}`: {'; '.join(g.unsupported) or 'none'}" for g in grades if g.values]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--replay", action="store_true", help="grade the committed recordings")
    ap.add_argument("--save", action="store_true", help="copy recordings + grades here (live run)")
    ap.add_argument("--only", nargs="*", default=None, help="case ids")
    args = ap.parse_args(argv)

    cases = json.loads((HERE / "cases.json").read_text())["cases"]
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    when = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "artifacts" / "eval" / "intake" / (when + ("-replay" if args.replay else ""))
    live = ClaudeIntake()
    grades = []
    for case in cases:
        rec = out / case["id"] / "recording.json"
        model: IntakeModel = (
            ReplayIntake(RECORDINGS / f"{case['id']}.json")
            if args.replay
            else RecordingIntake(live, rec)
        )
        g = grade_case(case, model, out / case["id"])
        grades.append(g)
        print(
            f"{'PASS' if g.passed else 'FAIL'}  {g.id:<20} "
            + "; ".join(f"{n}: {d}" for n, ok, d in g.checks if not ok)
        )
    text = report_md(grades, "replay" if args.replay else live.model, when)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(text)
    summary = {
        g.id: {
            "passed": g.passed,
            "checks": g.checks,
            "values": g.values,
            "unsupported": g.unsupported,
            "cost_usd": g.cost_usd,
        }
        for g in grades
    }
    (out / "report.json").write_text(json.dumps(summary, indent=2) + "\n")
    if args.save and not args.replay:
        RECORDINGS.mkdir(exist_ok=True)
        for case in cases:
            src = out / case["id"] / "recording.json"
            if src.is_file():
                shutil.copy(src, RECORDINGS / f"{case['id']}.json")
        (RECORDINGS / "grades.json").write_text(
            json.dumps({k: v["passed"] for k, v in summary.items()}, indent=2) + "\n"
        )
        results = HERE / "RESULTS.md"
        old = results.read_text() if results.is_file() else ""
        history = old[old.index("## History") :] if "## History" in old else ""
        results.write_text(text + ("\n" + history if history else ""))
    passed = sum(g.passed for g in grades)
    print(f"\n{passed}/{len(grades)} pass · report: {out / 'report.md'}")
    return 0 if passed >= min(PASS_NEEDED, len(grades)) else 1


if __name__ == "__main__":
    sys.exit(main())
