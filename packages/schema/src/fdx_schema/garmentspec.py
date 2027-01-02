"""GarmentSpec: what the designer asks for (Stage 1 input)."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AnyUrl, Field, model_validator

from ._base import HexColor, NonNegativeMm, PositiveMm, StrictModel
from .design_id import DesignId

GARMENTSPEC_VERSION = "garmentspec/0.1"


class GarmentType(StrEnum):
    BODICE = "bodice"
    TOP = "top"
    DRESS = "dress"
    SKIRT = "skirt"
    TROUSERS = "trousers"
    JACKET = "jacket"
    OTHER = "other"


class MeasurementName(StrEnum):
    BUST = "bust"
    HIGH_BUST = "high_bust"
    UNDERBUST = "underbust"
    WAIST = "waist"
    HIGH_HIP = "high_hip"
    HIP = "hip"
    NECK = "neck"
    SHOULDER = "shoulder"
    ACROSS_BACK = "across_back"
    ACROSS_CHEST = "across_chest"
    BACK_LENGTH = "back_length"
    FRONT_LENGTH = "front_length"
    ARMHOLE = "armhole"
    BICEP = "bicep"
    WRIST = "wrist"
    SLEEVE_LENGTH = "sleeve_length"
    RISE = "rise"
    INSEAM = "inseam"
    OUTSEAM = "outseam"
    TOTAL_LENGTH = "total_length"


class Size(StrictModel):
    label: str = Field(min_length=1)
    measurements: dict[MeasurementName, PositiveMm] = Field(default_factory=dict)


def check_chart(chart: list[Size]) -> None:
    """Shape of a size chart: two or more sizes, unique labels, the same measurement names."""
    if len(chart) < 2:
        raise ValueError("a size chart needs at least two sizes")
    labels = [s.label for s in chart]
    if len(labels) != len(set(labels)):
        raise ValueError("size chart labels must be unique")
    names = set(chart[0].measurements)
    for s in chart[1:]:
        if set(s.measurements) != names:
            diff = sorted(m.value for m in names ^ set(s.measurements))
            raise ValueError(
                f"size {s.label!r} does not give the same measurements as {chart[0].label!r}: "
                + ", ".join(diff)
            )


class ColorRole(StrEnum):
    MAIN = "main"
    ACCENT = "accent"
    LINING = "lining"
    TRIM = "trim"
    THREAD = "thread"


class ColorSpec(StrictModel):
    hex: HexColor
    name: str | None = None
    role: ColorRole = ColorRole.MAIN


class ImageRole(StrEnum):
    FRONT = "front"
    BACK = "back"
    DETAIL = "detail"
    MOOD = "mood"
    MATERIAL = "material"


class ImageRef(StrictModel):
    uri: str = Field(min_length=1)
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    role: ImageRole = ImageRole.MOOD


class ImageSource(StrictModel):
    kind: Literal["image"] = "image"
    image: ImageRef


class UrlSource(StrictModel):
    kind: Literal["url"] = "url"
    url: AnyUrl


class TextSource(StrictModel):
    """Named in the brief text only (no image or link)."""

    kind: Literal["text"] = "text"


MaterialSource = Annotated[ImageSource | UrlSource | TextSource, Field(discriminator="kind")]


class MaterialSpec(StrictModel):
    name: str = Field(min_length=1)
    source: MaterialSource
    fiber: str | None = None
    weight_gsm: Annotated[float, Field(gt=0)] | None = None
    stretch_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    shrinkage_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    color_ref: str | None = Field(default=None, description="ColorSpec.name in the same spec")


class Neckline(StrEnum):
    ROUND = "round"
    V = "v"
    SQUARE = "square"
    BOAT = "boat"


class Style(StrictModel):
    """Drafting choices that are not measurements (set when the draft is made)."""

    neckline: Neckline = Neckline.ROUND


class GarmentSpec(StrictModel):
    schema_version: Literal["garmentspec/0.1"] = GARMENTSPEC_VERSION
    design_id: DesignId
    name: str = Field(min_length=1)
    description: str = ""
    garment_type: GarmentType
    size: Size
    colors: list[ColorSpec] = Field(default_factory=list)
    materials: list[MaterialSpec] = Field(default_factory=list)
    reference_images: list[ImageRef] = Field(default_factory=list)
    style: Style = Field(default_factory=Style)
    size_chart: list[Size] = Field(
        default_factory=list,
        description="Size run, small to large, one full measurement table per size; empty: the "
        "sample size only. ``size`` is the sample and must be one of them.",
    )
    seam_allowance_mm: Annotated[NonNegativeMm, Field(le=50)] = 10.0

    @model_validator(mode="after")
    def _check_chart(self) -> GarmentSpec:
        if not self.size_chart:
            return self
        check_chart(self.size_chart)
        sample = next((s for s in self.size_chart if s.label == self.size.label), None)
        if sample is None:
            raise ValueError(f"sample size {self.size.label!r} is not in the size chart")
        if sample.measurements != self.size.measurements:
            raise ValueError("the sample size's measurements differ from its size chart row")
        return self

    @model_validator(mode="after")
    def _check_refs(self) -> GarmentSpec:
        names = [c.name for c in self.colors if c.name is not None]
        if len(names) != len(set(names)):
            raise ValueError("color names must be unique")
        for m in self.materials:
            if m.color_ref is not None and m.color_ref not in names:
                raise ValueError(f"material {m.name!r}: unknown color_ref {m.color_ref!r}")
        return self
