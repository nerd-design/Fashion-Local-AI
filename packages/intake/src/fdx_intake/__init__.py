"""Stage 1 AI intake: a design brief becomes GarmentSpec fields and parameter choices.

The model never draws geometry; it picks values for named parameters, which are checked after.
"""

from .brief import load_brief
from .claude import DEFAULT_MODEL, MODEL_ENV, ClaudeIntake
from .errors import IntakeError, IntakeInvalidOutput, IntakeRefused
from .images import PreparedImage, prepare_image
from .model import IntakeModel, IntakeResponse, RecordingIntake, ReplayIntake, TokenUsage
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
    "load_brief",
    "parameter_table",
    "prepare_image",
]
