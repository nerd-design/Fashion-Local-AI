"""Claude back end: one Messages API call per brief, with structured output."""

from __future__ import annotations

import os
from typing import Any, Literal

import anthropic
from fdx_schema import IntakeResult
from pydantic import ValidationError

from .errors import IntakeError, IntakeInvalidOutput, IntakeRefused
from .model import IntakeResponse, TokenUsage
from .prompt import IntakeRequest

DEFAULT_MODEL = "claude-sonnet-5-5"
MODEL_ENV = "FDX_INTAKE_MODEL"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_ATTEMPTS = 2

Effort = Literal["low", "medium", "high", "xhigh", "max"]

# USD per 1M tokens: input, output, cache read. Cache writes (5 min) cost 1.25 x input.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}

SIGN_IN_HINT = "run `ant auth login` (or set ANTHROPIC_API_KEY)"


def _cost(model: str, u: TokenUsage) -> float | None:
    price = PRICES.get(model)
    if price is None:
        return None
    p_in, p_out, p_read = price
    return (
        u.input_tokens * p_in
        + u.cache_write_tokens * p_in * 1.25
        + u.cache_read_tokens * p_read
        + u.output_tokens * p_out
    ) / 1e6


def _usage(u: Any) -> TokenUsage:
    return TokenUsage(
        input_tokens=u.input_tokens or 0,
        output_tokens=u.output_tokens or 0,
        cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
    )


def _message_cost(msg: Any) -> tuple[float | None, bool]:
    """Cost of one response, per model when a server-side fallback ran; and whether one ran."""
    iterations = [
        it
        for it in (getattr(msg.usage, "iterations", None) or [])
        if it.type in ("message", "fallback_message")
    ]
    fallback = any(it.type == "fallback_message" for it in iterations)
    if not iterations:
        return _cost(msg.model, _usage(msg.usage)), fallback
    total = 0.0
    for it in iterations:
        c = _cost(getattr(it, "model", None) or msg.model, _usage(it))
        if c is None:
            return None, fallback
        total += c
    return total, fallback


class ClaudeIntake:
    def __init__(
        self,
        model: str | None = None,
        effort: Effort = "medium",
        client: Any = None,
        max_tokens: int = 16000,
    ) -> None:
        self.model = model or os.environ.get(MODEL_ENV) or DEFAULT_MODEL
        self.effort: Effort = effort
        self.max_tokens = max_tokens
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def _params(self, request: IntakeRequest, messages: list[dict[str, Any]]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {
                    "type": "json_schema",
                    "schema": anthropic.transform_schema(IntakeResult),
                },
            },
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": messages,
        }
        if not self.model.startswith("claude-haiku"):  # Haiku has no server-side fallback
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def _call(self, params: dict[str, Any]) -> Any:
        try:
            return self.client.beta.messages.create(**params)
        except anthropic.AuthenticationError as e:
            raise IntakeError(f"Claude API sign-in missing or rejected: {SIGN_IN_HINT}") from e
        except anthropic.PermissionDeniedError as e:
            raise IntakeError(f"Claude API refused access: {e.message}") from e
        except anthropic.NotFoundError as e:
            raise IntakeError(f"Claude API: model {self.model!r} not found ({e.message})") from e
        except anthropic.RateLimitError as e:
            raise IntakeError("Claude API rate limit reached; try again in a minute") from e
        except anthropic.BadRequestError as e:
            if "credit balance" in e.message:
                raise IntakeError(
                    "Claude API: the Console organization has no credits; add them under "
                    "Billing at https://platform.claude.com"
                ) from e
            raise IntakeError(f"Claude API rejected the request: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise IntakeError(f"Claude API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise IntakeError("cannot reach the Claude API; check the network") from e
        except anthropic.AnthropicError as e:
            raise IntakeError(f"Claude API client error: {e} ({SIGN_IN_HINT})") from e

    def run(self, request: IntakeRequest) -> IntakeResponse:
        messages: list[dict[str, Any]] = [{"role": "user", "content": request.content}]
        usage = TokenUsage()
        cost: float | None = 0.0
        fallback = False
        problem = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            msg = self._call(self._params(request, messages))
            usage = usage + _usage(msg.usage)
            c, fb = _message_cost(msg)
            cost = None if cost is None or c is None else cost + c
            fallback = fallback or fb
            if msg.stop_reason == "refusal":
                d = msg.stop_details
                raise IntakeRefused(getattr(d, "category", None), getattr(d, "explanation", None))
            text = "".join(b.text for b in msg.content if b.type == "text")
            if msg.stop_reason == "max_tokens":
                problem = "the answer was cut off (max_tokens)"
                continue
            try:
                result = IntakeResult.model_validate_json(text)
            except ValidationError as e:
                problem = f"the answer did not match the schema ({e.error_count()} errors)"
                continue
            return IntakeResponse(
                result=result,
                requested_model=self.model,
                served_model=msg.model,
                fallback_used=fallback,
                attempts=attempt,
                usage=usage,
                cost_usd=None if cost is None else round(cost, 6),
                request_id=getattr(msg, "_request_id", None),
                digest=request.digest,
            )
        raise IntakeInvalidOutput(f"no valid intake result after {MAX_ATTEMPTS} tries: {problem}")
