"""design_id: ``FD-<ULID>-<check>``.

The body is a 26-char Crockford base32 ULID. The check char is Luhn mod 36 over
``0-9A-Z`` so the whole id is upper-case letters, digits and hyphens only.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import Annotated

from pydantic import AfterValidator

PREFIX = "FD"
LAYER_PREFIX = "ID"

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CHECK_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_N = len(_CHECK_ALPHABET)

_BODY = r"[0-7][0-9A-HJKMNP-TV-Z]{25}"
_CANONICAL_RE = re.compile(rf"^{PREFIX}-({_BODY})-([0-9A-Z])$")
_SEARCH_RE = re.compile(
    rf"(?<![0-9A-Z]){PREFIX}[-_ ]?({_BODY})[-_ ]?([0-9A-Z])(?![0-9A-Z])", re.IGNORECASE
)


class DesignIdError(ValueError):
    pass


def _luhn_sum(chars: str, start_factor: int) -> int:
    factor = start_factor
    total = 0
    for ch in reversed(chars):
        addend = factor * _CHECK_ALPHABET.index(ch)
        factor = 1 if factor == 2 else 2
        total += addend // _N + addend % _N
    return total


def check_char(body: str) -> str:
    return _CHECK_ALPHABET[(_N - _luhn_sum(body, 2) % _N) % _N]


def new_ulid(timestamp_ms: int | None = None, randomness: bytes | None = None) -> str:
    ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    if not 0 <= ts < 2**48:
        raise DesignIdError("ULID timestamp out of range")
    rnd = secrets.token_bytes(10) if randomness is None else randomness
    if len(rnd) != 10:
        raise DesignIdError("ULID randomness must be 10 bytes")
    value = (ts << 80) | int.from_bytes(rnd, "big")
    return "".join(_CROCKFORD[(value >> (5 * i)) & 31] for i in reversed(range(26)))


def new_design_id(timestamp_ms: int | None = None, randomness: bytes | None = None) -> str:
    body = new_ulid(timestamp_ms, randomness)
    return f"{PREFIX}-{body}-{check_char(body)}"


def validate_design_id(value: str) -> str:
    m = _CANONICAL_RE.match(value)
    if not m:
        raise DesignIdError(f"not a design_id: {value!r} (expected {PREFIX}-<ULID>-<check>)")
    body, check = m.groups()
    if check_char(body) != check:
        raise DesignIdError(f"design_id check char mismatch: {value!r}")
    return value


def find_design_ids(text: str) -> list[str]:
    """Valid design_ids found in free text, file names or layer names, in order, deduplicated."""
    found: list[str] = []
    for m in _SEARCH_RE.finditer(text):
        body, check = m.group(1).upper(), m.group(2).upper()
        if check_char(body) == check:
            did = f"{PREFIX}-{body}-{check}"
            if did not in found:
                found.append(did)
    return found


def to_layer_name(design_id: str) -> str:
    return LAYER_PREFIX + validate_design_id(design_id).replace("-", "")


def from_layer_name(name: str) -> str | None:
    if not name.upper().startswith(LAYER_PREFIX + PREFIX):
        return None
    ids = find_design_ids(name[len(LAYER_PREFIX) :])
    return ids[0] if ids else None


DesignId = Annotated[str, AfterValidator(validate_design_id)]
