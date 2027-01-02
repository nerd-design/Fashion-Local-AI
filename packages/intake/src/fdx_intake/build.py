"""Deterministic checks after the model: colours, clamps, size table, GarmentSpec."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fdx_schema import (
    ColorRole,
    ColorSpec,
    DesignBrief,
    GarmentSpec,
    GarmentType,
    ImageRef,
    ImageRole,
    ImageSource,
    IntakeResult,
    MaterialSpec,
    MeasurementName,
    Parameter,
    Size,
    Style,
    TextSource,
    UrlSource,
    new_design_id,
)
from fdx_schema.intake import BriefMaterial

from .colors import extract_colors
from .errors import IntakeError
from .images import PreparedImage
from .prompt import ColorEntry, colors_from_brief

SUPPORTED_GARMENTS = frozenset({GarmentType.BODICE, GarmentType.TOP})

M = MeasurementName
# A simple size table for the block (not a graded standard); see packages/roundtrip/BLOCK.md.
SIZE_TABLE: dict[str, dict[MeasurementName, float]] = {
    label: {
        M.BUST: 900.0 + 40.0 * step,
        M.WAIST: 720.0 + 40.0 * step,
        M.HIP: 960.0 + 40.0 * step,
        M.FRONT_LENGTH: 600.0 + 15.0 * step,
        M.BACK_LENGTH: 420.0 + 10.0 * step,
        M.SHOULDER: 125.0 + 5.0 * step,
        M.SLEEVE_LENGTH: 450.0 + 10.0 * step,
        M.HIGH_BUST: 850.0 + 40.0 * step,
        M.NECK: 360.0 + 10.0 * step,
        M.BICEP: 290.0 + 10.0 * step,
        M.WRIST: 160.0 + 5.0 * step,
    }
    for label, step in (("XS", -2), ("S", -1), ("M", 0), ("L", 1), ("XL", 2))
}


@dataclass(frozen=True)
class Note:
    level: Literal["info", "warning"]
    text: str


@dataclass(frozen=True)
class ColorOut:
    spec: ColorSpec
    origin: Literal["brief", "image"]
    share: float | None = None


@dataclass
class IntakeBuild:
    spec: GarmentSpec
    values: dict[str, float]
    choices: list[dict[str, object]]
    colors: list[ColorOut]
    unsupported: list[str]
    notes: list[Note] = field(default_factory=list)


def check_garment(brief: DesignBrief) -> None:
    """Fail before the model call when the designer already named an unsupported garment."""
    if brief.garment_type is not None and brief.garment_type not in SUPPORTED_GARMENTS:
        raise IntakeError(_unsupported_garment(brief.garment_type))


def _unsupported_garment(g: GarmentType) -> str:
    return (
        f"garment type {g.value!r} is not supported yet; this version drafts a bodice with sleeves"
    )


def size_measurements(brief: DesignBrief) -> dict[MeasurementName, float]:
    if brief.size_chart:  # the designer's own table: nothing from the size table
        return dict(next(s for s in brief.size_chart if s.label == brief.size).measurements)
    base = SIZE_TABLE.get(brief.size.upper())
    if base is None and not brief.measurements:
        raise IntakeError(
            f"size {brief.size!r} is not in the size table ({', '.join(SIZE_TABLE)}); "
            "give measurements instead"
        )
    return {**(base or SIZE_TABLE["M"]), **brief.measurements}


def base_spec(brief: DesignBrief, design_id: str | None = None) -> GarmentSpec:
    """The spec the draft's parameter table comes from, before the model has named the design."""
    check_garment(brief)
    return GarmentSpec(
        design_id=design_id or new_design_id(),
        name="Draft",
        garment_type=brief.garment_type or GarmentType.BODICE,
        size=Size(label=brief.size, measurements=size_measurements(brief)),
        size_chart=brief.size_chart,
        seam_allowance_mm=brief.seam_allowance_mm,
    )


def intake_colors(
    brief: DesignBrief, images: Sequence[PreparedImage]
) -> tuple[list[ColorEntry], dict[str, float]]:
    """The designer's colours when given (exact); else colours measured from the images."""
    if brief.colors:
        return colors_from_brief(brief), {}
    found = extract_colors(images)
    entries = [
        ColorEntry(id=f"c{i}", hex=hx, name=None, role=None, origin="image")
        for i, (hx, _) in enumerate(found, start=1)
    ]
    return entries, {e.id: share for e, (_, share) in zip(entries, found, strict=True)}


def _unique(name: str, used: set[str]) -> str:
    out, n = name, 2
    while out in used:
        out, n = f"{name} {n}", n + 1
    used.add(out)
    return out


def _material(
    m: BriefMaterial, facts: dict[str, object], color_name: str | None, notes: list[Note]
) -> MaterialSpec:
    if m.url is not None:
        source: ImageSource | UrlSource | TextSource = UrlSource(url=m.url)
    elif m.image is not None:
        source = ImageSource(image=ImageRef(uri=m.image, role=ImageRole.MATERIAL))
    else:
        source = TextSource()
    values: dict[str, object] = {}
    for key in ("fiber", "weight_gsm", "stretch_pct", "shrinkage_pct"):
        given = getattr(m, key)
        if given is not None:
            values[key] = given
        elif facts.get(key) is not None:
            values[key] = facts[key]
            notes.append(
                Note("info", f"material {m.name!r}: {key} = {facts[key]} from the brief text")
            )
    return MaterialSpec(name=m.name, source=source, color_ref=color_name, **values)  # type: ignore[arg-type]


def build_spec(
    brief: DesignBrief,
    result: IntakeResult,
    colors: Sequence[ColorEntry],
    parameters: Sequence[Parameter],
    images: Sequence[PreparedImage] = (),
    shares: dict[str, float] | None = None,
    design_id: str | None = None,
) -> IntakeBuild:
    """GarmentSpec + parameter values from the model result. Nothing here trusts the model:
    values are clamped, unknown names dropped, colours copied from the colour list."""
    notes: list[Note] = []
    garment = brief.garment_type or result.garment_type
    if garment not in SUPPORTED_GARMENTS:
        raise IntakeError(_unsupported_garment(garment))

    # parameters
    known = {p.name: p for p in parameters}
    values: dict[str, float] = {}
    choices: list[dict[str, object]] = []
    for c in result.choices:
        p = known.get(c.name)
        if p is None:
            notes.append(
                Note("warning", f"the model named an unknown parameter {c.name!r}; ignored")
            )
            continue
        if c.name in values:
            notes.append(Note("warning", f"{c.name}: more than one value; the first is used"))
            continue
        v = min(p.max, max(p.min, c.value))
        if v != c.value:
            notes.append(
                Note(
                    "warning",
                    f"{c.name}: {c.value:g} is outside [{p.min:g}, {p.max:g}]; clamped to {v:g}",
                )
            )
        values[c.name] = v
        choices.append(
            {
                "name": c.name,
                "value": v,
                "asked": c.value,
                "min": p.min,
                "max": p.max,
                "default": p.value,
                "source": c.source.value,
                "reason": c.reason,
            }
        )
    for name, p in known.items():
        if name not in values:
            notes.append(
                Note("warning", f"{name}: no value from the model; default {p.value:g} used")
            )
            choices.append(
                {
                    "name": name,
                    "value": p.value,
                    "asked": None,
                    "min": p.min,
                    "max": p.max,
                    "default": p.value,
                    "source": "default",
                    "reason": "not given by the model",
                }
            )

    # colours: hex always from the colour list
    by_id = {c.id: c for c in result.colors}
    if unknown := sorted(set(by_id) - {c.id for c in colors}):
        notes.append(Note("warning", f"the model named unknown colour ids {unknown}; ignored"))
    used: set[str] = set()
    out_colors: list[ColorOut] = []
    name_of: dict[str, str] = {}
    for i, entry in enumerate(colors):
        choice = by_id.get(entry.id)
        role = entry.role or (choice.role if choice else None)
        if role is None:
            role = ColorRole.MAIN if i == 0 else ColorRole.ACCENT
            notes.append(
                Note("warning", f"colour {entry.hex}: no role from the model; {role.value} used")
            )
        name = _unique(entry.name or (choice.name if choice else None) or entry.hex, used)
        name_of[entry.id] = name
        name_of[entry.hex] = name
        if entry.name:
            name_of[entry.name] = name
        out_colors.append(
            ColorOut(
                ColorSpec(hex=entry.hex, name=name, role=role),
                entry.origin,
                (shares or {}).get(entry.id),
            )
        )

    # materials: the brief's list is the truth; the model only fills facts stated in the text
    facts = {f.name.casefold(): f for f in result.materials}
    materials = []
    for m in brief.materials:
        f = facts.get(m.name.casefold())
        color = name_of.get(m.color) if m.color else None
        if m.color and color is None:
            notes.append(
                Note("warning", f"material {m.name!r}: colour {m.color!r} not in the list")
            )
        if color is None and f is not None and f.color_id is not None:
            color = name_of.get(f.color_id)
        materials.append(_material(m, f.model_dump() if f else {}, color, notes))

    spec = GarmentSpec(
        design_id=design_id or new_design_id(),
        name=result.name,
        description=result.description,
        garment_type=garment,
        size=Size(label=brief.size, measurements=size_measurements(brief)),
        colors=[c.spec for c in out_colors],
        materials=materials,
        reference_images=[
            ImageRef(uri=str(Path(img.path.name)), sha256=img.sha256, role=img.role)
            for img in images
        ],
        style=Style(neckline=result.neckline),
        size_chart=brief.size_chart,
        seam_allowance_mm=brief.seam_allowance_mm,
    )
    return IntakeBuild(spec, values, choices, out_colors, list(result.unsupported), notes)
