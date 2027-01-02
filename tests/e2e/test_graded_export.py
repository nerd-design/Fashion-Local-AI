"""M6.3: graded production files. A hand-edited, graded block is written as AAMA and ASTM DXF
with grade points, a ``.rul`` rule table and an ASTM graded nest; the checker regrades every size
from the files, as a CAD tool would, and compares it with the graded IR.

Artifacts: ``artifacts/graded-export/<timestamp>/`` (the files and ``summary.json``).
"""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ezdxf.filemanagement import read
from fdx_exporters import (
    check_graded_dxf,
    check_graded_nest,
    check_nested_pdf,
    check_print_pdf,
    check_production_dxf,
    grade_table,
    read_rul,
    write_graded_nest,
    write_nested_pdf,
    write_print_pdf,
    write_production_dxf,
    write_rul,
)
from fdx_exporters.aama import read_production_dxf
from fdx_pattern_finalizer.grade import check_sizes
from fdx_schema import GarmentSpec, PatternIR
from test_grading import FIX, _edit_neck, _graded_draft, _spec

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "graded-export" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
SIZES = ["XS", "S", "M", "L", "XL"]


def _write(ir: PatternIR, graded: dict[str, PatternIR], spec: GarmentSpec):
    table = grade_table(ir, graded, "BODICE", SIZES)
    return table, {
        "bodice.rul": write_rul(table),
        "bodice.aama.dxf": write_production_dxf(ir, "aama", spec, table),
        "bodice.astm.dxf": write_production_dxf(ir, "astm", spec, table),
        "bodice.astm-nest.dxf": write_graded_nest(table, graded, spec),
    }


def _files():
    spec = _spec()
    ir, _ = _graded_draft(spec)
    ir = _edit_neck(ir, -12.0)
    graded, issues = check_sizes(ir)
    assert [i for i in issues if i.level == "error"] == []
    table, files = _write(ir, graded, spec)
    return ir, graded, table, files, spec


def test_graded_files_regrade_to_every_size() -> None:
    ir, graded, table, files, spec = _files()
    rul = files["bodice.rul"]
    rf = read_rul(rul)
    assert rf.sizes == SIZES and rf.sample == "M" and rf.metric
    assert rf.rules[1] == [(0.0, 0.0)] * 5
    assert all(r[2] == (0.0, 0.0) for r in rf.rules.values())  # measured from the sample
    summary: dict[str, object] = {"rules": len(rf.rules)}
    for profile in ("aama", "astm"):
        data = files[f"bodice.{profile}.dxf"]
        assert len(read(io.StringIO(data.decode("cp1252"))).audit().errors) == 0
        sample = check_production_dxf(data, ir, profile)
        assert sample["ok"], sample["issues"]
        regrade = check_graded_dxf(data, rul, graded, profile)
        assert regrade["ok"], regrade["issues"]
        assert regrade["max_dev_mm"] <= 0.1
        summary[profile] = regrade["per_size_mm"]
        f = read_production_dxf(data)
        assert "Grade Rule Table: BODICE" in f.file_texts and "Sample Size: M" in f.file_texts
    nest = check_graded_nest(files["bodice.astm-nest.dxf"], table, graded)
    assert nest["ok"], nest["issues"]
    summary["nest"] = nest["per_size_mm"]
    # Bytes repeat: same input, same files.
    assert _write(ir, graded, spec)[1] == files
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))


def test_checker_catches_a_wrong_or_missing_rule() -> None:
    _, graded, _, files, _ = _files()
    dxf, rul = files["bodice.aama.dxf"], files["bodice.rul"]
    text = rul.decode()
    # Shift every XL x delta of rule 2 by 1 mm.
    block = re.search(r"RULE: DELTA 2\r\n(.*?)\r\nRULE", text, re.S)
    assert block is not None
    nums = block.group(1).split()
    nums[-2] = f"{float(nums[-2].rstrip(',')) + 1.0:.2f},"
    wrong = text.replace(block.group(1), " ".join(nums)).encode()
    bad = check_graded_dxf(dxf, wrong, graded)
    assert not bad["ok"] and bad["per_size_mm"]["XL"] > 0.9
    assert bad["per_size_mm"]["M"] < 0.1
    # Drop one rule number from the DXF.
    first = re.search(rb"\r?\n  1\r?\n# (\d+)\r?\n", dxf)
    assert first is not None
    missing = dxf.replace(first.group(0), first.group(0).replace(b"# ", b"X "), 1)
    bad = check_graded_dxf(missing, rul, graded)
    assert any("no rule at" in m for m in bad["issues"]), bad["issues"]


def test_rule_reader_takes_any_separator() -> None:
    gerber = read_rul((FIX / "gerber_example.rul").read_bytes())
    assert gerber.sizes == ["34", "36", "38", "40", "42", "44", "46", "48"]
    assert gerber.sample == "36" and gerber.rules[3143][4] == (20.0, 0.0)
    square = (FIX / "square.rul").read_bytes()
    loose = re.sub(rb"[ ,]+", b"\t", square.split(b"RULE:", 1)[1])
    loose = square.split(b"RULE:", 1)[0] + b"RULE:" + loose.replace(b"\tDELTA\t", b" DELTA ")
    assert read_rul(loose).rules == read_rul(square).rules
    assert read_rul(square).rules[3] == [(-10.0, -15.0), (0.0, 0.0), (10.0, 15.0)]
    with pytest.raises(ValueError, match="rule 2 has 2 pairs, expected 3"):
        read_rul(square.replace(b"     10.00,     0.00", b"", 1))


@pytest.mark.parametrize("paper", ["a0", "a4"])
def test_nested_and_per_size_prints(paper: str) -> None:
    ir, graded, _, _, spec = _files()
    nested = write_nested_pdf(ir, graded, paper, spec)
    report = check_nested_pdf(nested, ir, graded, paper)
    assert report["ok"], report["issues"]
    assert report["sizes"] == SIZES and report["curve_dev_mm"] <= 0.05
    text = nested.decode("latin-1")
    assert "(M \\(sample\\)) Tj" in text and "(Size XS-XL nested) Tj" in text
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"nested-{paper}.pdf").write_bytes(nested)
    for size in ("XS", "XL"):
        data = write_print_pdf(graded[size], paper, spec)
        single = check_print_pdf(data, graded[size], paper)
        assert single["ok"], single["issues"]
        (OUT / f"{size}-{paper}.pdf").write_bytes(data)
