"""Load a design brief, correct forgiving input, and prepare its images."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fdx_schema import DesignBrief
from pydantic import ValidationError

from .errors import IntakeError
from .images import PreparedImage, prepare_image
from .normalize import normalize_brief


def strip_jsonc(text: str) -> str:
    """JSON with comments (``//``, ``#``, ``/* */``) and trailing commas -> plain JSON.

    Comments become spaces (newlines kept), so JSON error line numbers still match the file.
    Text inside strings is never changed.
    """
    out: list[str] = []
    i, n = 0, len(text)
    pending_comma: int | None = None  # index in ``out`` of a comma that may be trailing
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            pending_comma = None
            i = j + 1
        elif text.startswith("//", i) or ch == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(c if c == "\n" else " " for c in text[i:j]))
            i = j
        elif ch == ",":
            pending_comma = len(out)
            out.append(ch)
            i += 1
        elif ch in "}]":
            if pending_comma is not None:
                out[pending_comma] = " "
            pending_comma = None
            out.append(ch)
            i += 1
        else:
            if not ch.isspace():
                pending_comma = None
            out.append(ch)
            i += 1
    return "".join(out)


def read_brief_data(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise IntakeError(f"brief {path}: cannot read ({e.strerror})") from e
    try:
        return json.loads(strip_jsonc(text))
    except json.JSONDecodeError as e:
        raise IntakeError(f"brief {path}: not valid JSON ({e.msg} at line {e.lineno})") from e


def _problems(e: ValidationError) -> str:
    return "\n".join(
        f"  {'.'.join(str(p) for p in err['loc']) or 'brief'}: {err['msg']}" for err in e.errors()
    )


def brief_from_data(
    data: Any, base: Path, notes: list[str] | None = None
) -> tuple[DesignBrief, list[PreparedImage]]:
    """``data`` as read from JSON or flags; image paths are relative to ``base``."""
    data, fixes = normalize_brief(data)
    if notes is not None:
        notes.extend(fixes)
    try:
        brief = DesignBrief.model_validate(data)
    except ValidationError as e:
        raise IntakeError(f"not a valid design brief:\n{_problems(e)}") from e
    images = [prepare_image(base / img.path, img.role) for img in brief.images]
    return brief, images


def load_brief(
    path: Path, notes: list[str] | None = None
) -> tuple[DesignBrief, list[PreparedImage]]:
    """Image paths in the brief are relative to the brief file."""
    try:
        return brief_from_data(read_brief_data(path), path.parent, notes)
    except IntakeError as e:
        if str(e).startswith("brief "):
            raise
        raise IntakeError(f"brief {path}: {e}") from e


def read_size_chart(path: Path) -> list[dict[str, Any]]:
    """A size chart CSV: a ``size`` column, then one column per measurement name, in mm; one
    row per size, small to large. Returns rows in the brief's ``size_chart`` form."""
    import csv

    try:
        with path.open(newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError as e:
        raise IntakeError(f"size chart {path}: cannot read ({e.strerror})") from e
    out = []
    for i, row in enumerate(rows, start=2):
        label = (row.pop("size", None) or "").strip()
        if not label:
            raise IntakeError(f"size chart {path}: line {i} has no size label")
        try:
            values = {k.strip(): float(v) for k, v in row.items() if k and v and v.strip()}
        except ValueError as e:
            raise IntakeError(f"size chart {path}: line {i}: {e}") from e
        out.append({"label": label, "measurements": values})
    return out
