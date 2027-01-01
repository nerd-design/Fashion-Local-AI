"""Load a design brief file and prepare its images."""

from __future__ import annotations

from pathlib import Path

from fdx_schema import DesignBrief
from pydantic import ValidationError

from .errors import IntakeError
from .images import PreparedImage, prepare_image


def load_brief(path: Path) -> tuple[DesignBrief, list[PreparedImage]]:
    """Image paths in the brief are relative to the brief file."""
    try:
        brief = DesignBrief.model_validate_json(path.read_bytes())
    except OSError as e:
        raise IntakeError(f"brief {path}: cannot read ({e.strerror})") from e
    except ValidationError as e:
        raise IntakeError(f"brief {path}: not a valid design brief\n{e}") from e
    images = [prepare_image(path.parent / img.path, img.role) for img in brief.images]
    return brief, images
