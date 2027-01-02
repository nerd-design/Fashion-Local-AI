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


def read_brief_data(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise IntakeError(f"brief {path}: cannot read ({e.strerror})") from e
    try:
        return json.loads(text)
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
