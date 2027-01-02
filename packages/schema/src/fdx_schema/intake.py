"""Stage 1 AI intake contracts.

``DesignBrief`` is what the designer gives. ``IntakeResult`` is what the model must return (it is
sent to the model as a structured-output schema, so every field is required and nullable fields
say so). The model never draws geometry: it picks values for named parameters, which are checked
and clamped afterwards.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AnyUrl, Field, model_validator

from ._base import HexColor, NonNegativeMm, PositiveMm, StrictModel
from .garmentspec import (
    ColorRole,
    GarmentType,
    ImageRole,
    MeasurementName,
    Neckline,
    Size,
    check_chart,
)

DESIGNBRIEF_VERSION = "designbrief/0.1"
MAX_BRIEF_IMAGES = 8


class BriefImage(StrictModel):
    path: str = Field(min_length=1, description="Image file, relative to the brief file")
    role: ImageRole = ImageRole.MOOD


class BriefColor(StrictModel):
    hex: HexColor
    name: str | None = None
    role: ColorRole | None = Field(default=None, description="None: the model proposes a role")


class BriefMaterial(StrictModel):
    name: str = Field(min_length=1)
    url: AnyUrl | None = None
    image: str | None = Field(default=None, description="Image file, relative to the brief file")
    fiber: str | None = None
    weight_gsm: Annotated[float, Field(gt=0)] | None = None
    stretch_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    shrinkage_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    color: str | None = Field(default=None, description="BriefColor.name or hex")


class DesignBrief(StrictModel):
    schema_version: Literal["designbrief/0.1"] = DESIGNBRIEF_VERSION
    text: str = Field(min_length=1, description="The designer's brief in free text")
    images: list[BriefImage] = Field(default_factory=list, max_length=MAX_BRIEF_IMAGES)
    colors: list[BriefColor] = Field(default_factory=list)
    materials: list[BriefMaterial] = Field(default_factory=list)
    size: str = Field(default="M", min_length=1)
    measurements: dict[MeasurementName, PositiveMm] = Field(
        default_factory=dict, description="Overrides the size table; never guessed by the model"
    )
    size_chart: list[Size] = Field(
        default_factory=list,
        description="Size run for grading, small to large; ``size`` names the sample. Replaces "
        "the size table and ``measurements``; never guessed by the model",
    )
    garment_type: GarmentType | None = Field(default=None, description="None: the model decides")
    seam_allowance_mm: Annotated[NonNegativeMm, Field(le=50)] = 10.0

    @model_validator(mode="after")
    def _check_chart(self) -> DesignBrief:
        if self.size_chart:
            if self.measurements:
                raise ValueError("give either measurements or a size chart, not both")
            check_chart(self.size_chart)
            if self.size not in [s.label for s in self.size_chart]:
                raise ValueError(f"sample size {self.size!r} is not in the size chart")
        return self

    @model_validator(mode="after")
    def _unique_colors(self) -> DesignBrief:
        hexes = [c.hex for c in self.colors]
        if len(hexes) != len(set(hexes)):
            raise ValueError("brief colors must be unique")
        return self


# ------------------------------------------------------------------------- model output


class ChoiceSource(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    DEFAULT = "default"


class ParameterChoice(StrictModel):
    name: str = Field(description="A parameter name from the parameter table")
    value: float = Field(description="In the parameter's unit, inside its min and max")
    reason: str = Field(description="One short sentence: what in the brief led to this value")
    source: ChoiceSource


class ColorChoice(StrictModel):
    id: str = Field(description="A colour id from the colour list, e.g. c1")
    role: ColorRole
    name: str = Field(description="A short colour name, e.g. navy")


class MaterialFacts(StrictModel):
    name: str
    fiber: str | None = Field(description="Only if the brief states it, else null")
    weight_gsm: float | None = Field(description="Only if the brief states it, else null")
    stretch_pct: float | None = Field(description="Only if the brief states it, else null")
    shrinkage_pct: float | None = Field(description="Only if the brief states it, else null")
    color_id: str | None = Field(description="Colour id of this material, or null")


class IntakeResult(StrictModel):
    name: str = Field(description="Short design name")
    description: str = Field(description="Two or three sentences about the design")
    garment_type: GarmentType
    neckline: Neckline = Field(description="Neckline shape of the block: round, v, square or boat")
    choices: list[ParameterChoice] = Field(description="One entry per parameter in the table")
    colors: list[ColorChoice] = Field(description="One entry per colour in the colour list")
    materials: list[MaterialFacts]
    unsupported: list[str] = Field(
        description="Features the brief asks for that the block cannot give, e.g. 'a collar'"
    )
