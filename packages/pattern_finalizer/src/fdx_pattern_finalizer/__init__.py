"""Stage 2 pattern finalizer: production validation, parameter reshaping and the round-trip PoC."""

from .finalize import FinalizeResult, finalize
from .reshape import ReshapeError, apply_parameters
from .validate import Issue, errors, validate

__all__ = [
    "FinalizeResult",
    "Issue",
    "ReshapeError",
    "apply_parameters",
    "errors",
    "finalize",
    "validate",
]
