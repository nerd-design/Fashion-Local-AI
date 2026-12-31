from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _hex_color(value: str) -> str:
    if not _HEX_RE.match(value):
        raise ValueError(f"color must be #RRGGBB, got {value!r}")
    return value.upper()


HexColor = Annotated[str, AfterValidator(_hex_color)]
PositiveMm = Annotated[float, Field(gt=0)]
NonNegativeMm = Annotated[float, Field(ge=0)]
