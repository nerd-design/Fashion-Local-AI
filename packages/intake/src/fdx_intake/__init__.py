"""Stage 1 AI intake: a design brief becomes GarmentSpec fields and parameter choices.

The model never draws geometry; it picks values for named parameters, which are checked after.
"""

from .brief import brief_from_data, load_brief, read_brief_data, read_size_chart
from .claude import DEFAULT_MODEL, MODEL_ENV, ClaudeIntake
from .errors import IntakeError, IntakeInvalidOutput, IntakeRefused
from .images import PreparedImage, prepare_image
from .model import IntakeModel, IntakeResponse, RecordingIntake, ReplayIntake, TokenUsage
from .normalize import normalize_brief
from .prompt import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    ColorEntry,
    IntakeRequest,
    build_request,
    colors_from_brief,
    parameter_table,
)

__all__ = [
    "DEFAULT_MODEL",
    "MODEL_ENV",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "ClaudeIntake",
    "ColorEntry",
    "IntakeError",
    "IntakeInvalidOutput",
    "IntakeModel",
    "IntakeRefused",
    "IntakeRequest",
    "IntakeResponse",
    "PreparedImage",
    "RecordingIntake",
    "ReplayIntake",
    "TokenUsage",
    "build_request",
    "colors_from_brief",
    "brief_from_data",
    "load_brief",
    "normalize_brief",
    "read_brief_data",
    "read_size_chart",
    "parameter_table",
    "prepare_image",
]

from .build import (  # noqa: E402
    SIZE_TABLE,
    SUPPORTED_GARMENTS,
    ColorOut,
    IntakeBuild,
    Note,
    base_spec,
    build_spec,
    check_garment,
    intake_colors,
    size_measurements,
)
from .colors import extract_colors  # noqa: E402

__all__ += [
    "SIZE_TABLE",
    "SUPPORTED_GARMENTS",
    "ColorOut",
    "IntakeBuild",
    "Note",
    "base_spec",
    "build_spec",
    "check_garment",
    "extract_colors",
    "intake_colors",
    "size_measurements",
]
