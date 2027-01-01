"""Stage 2 pattern finalizer: production validation, parameter reshaping and the round-trip PoC."""

from .reshape import ReshapeError, apply_parameters
from .validate import Issue, errors, validate

__all__ = ["Issue", "ReshapeError", "apply_parameters", "errors", "validate"]
