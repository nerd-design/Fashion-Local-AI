"""The model interface, the stored response, and the replay / recording back ends."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from fdx_schema import IntakeResult
from pydantic import BaseModel, ConfigDict, ValidationError

from .errors import IntakeError
from .prompt import IntakeRequest


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
        )


class IntakeResponse(BaseModel):
    """One completed intake call, as stored in ``intake.json`` and in replay recordings."""

    model_config = ConfigDict(extra="forbid")

    result: IntakeResult
    requested_model: str
    served_model: str
    fallback_used: bool = False
    attempts: int = 1
    usage: TokenUsage = TokenUsage()
    cost_usd: float | None = None
    request_id: str | None = None
    digest: str


class IntakeModel(Protocol):
    def run(self, request: IntakeRequest) -> IntakeResponse: ...


class ReplayIntake:
    """Returns a recorded response. CI uses this; it makes no network call."""

    def __init__(self, path: Path, strict: bool = False) -> None:
        self.path = path
        self.strict = strict

    def run(self, request: IntakeRequest) -> IntakeResponse:
        try:
            response = IntakeResponse.model_validate_json(self.path.read_text())
        except (OSError, ValidationError) as e:
            raise IntakeError(f"recording {self.path}: cannot load ({e})") from e
        if self.strict and response.digest != request.digest:
            raise IntakeError(f"recording {self.path} was made for a different brief or prompt")
        return response


class RecordingIntake:
    """Runs another back end and saves its response for later replay."""

    def __init__(self, inner: IntakeModel, path: Path) -> None:
        self.inner = inner
        self.path = path

    def run(self, request: IntakeRequest) -> IntakeResponse:
        response = self.inner.run(request)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(response.model_dump_json(indent=2) + "\n")
        return response
