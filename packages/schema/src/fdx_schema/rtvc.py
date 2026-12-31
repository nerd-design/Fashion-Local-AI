"""Round-Trip Vector Contract (RTVC) constants. Single source of truth; RTVC.md refers here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from itertools import permutations

CONTRACT_VERSION = "0.1"
CONTRACT_NAMESPACE = "https://fdx.local/rtvc/0.1"

TOLERANCE_MM = 0.1


class ReservedLayer(StrEnum):
    CALIBRATION = "CALIBRATION"
    CUT = "CUT"
    SEW = "SEW"
    GRAIN = "GRAIN"
    NOTCH = "NOTCH"
    DRILL = "DRILL"
    INTERNAL = "INTERNAL"
    ANNOTATION = "ANNOTATION"
    META = "META"


UNCLASSIFIED = "UNCLASSIFIED"
PIECE_GROUP_PREFIX = "PIECE"


@dataclass(frozen=True)
class LayerStyle:
    hex: str
    aci: int
    editable: bool


LAYER_STYLES: dict[ReservedLayer, LayerStyle] = {
    ReservedLayer.CALIBRATION: LayerStyle("#FF00FF", 6, editable=False),
    ReservedLayer.CUT: LayerStyle("#FF0000", 1, editable=True),
    ReservedLayer.SEW: LayerStyle("#0000FF", 5, editable=True),
    ReservedLayer.GRAIN: LayerStyle("#00FF00", 3, editable=True),
    ReservedLayer.NOTCH: LayerStyle("#FF7F00", 30, editable=True),
    ReservedLayer.DRILL: LayerStyle("#7F00FF", 190, editable=True),
    ReservedLayer.INTERNAL: LayerStyle("#00FFFF", 4, editable=True),
    ReservedLayer.ANNOTATION: LayerStyle("#000000", 7, editable=True),
    ReservedLayer.META: LayerStyle("#808080", 8, editable=False),
}
ID_LAYER_STYLE = LayerStyle("#808080", 8, editable=False)
ID_LAYER_DOT_MM = 1.0

STROKE_WIDTH_MM = 0.25
COLOR_MATCH_MAX_DELTA_E = 10.0

CALIBRATION_SIDE_MM = 50.0
CALIBRATION_OFFSET_MM = 20.0
CALIBRATION_ORIGIN_MM = (-70.0, -70.0)
"""Lower-left corner of the square in IR coordinates. IR layouts start at (0, 0)."""
CALIBRATION_TICK_MM = 5.0
CALIBRATION_LABEL = "CALIBRATION 50 mm - DO NOT SCALE OR EDIT"
CALIBRATION_MAX_ANISOTROPY = 0.001
CALIBRATION_SNAP_TOLERANCE = 0.002

META_TEXT_PREFIX = "DESIGN_ID "
META_TEXT_HEIGHT_MM = 3.0

CONTOUR_CHAIN_TOLERANCE_MM = 0.02
CONTOUR_CLOSE_TOLERANCE_MM = 0.01
SPLINE_FLATTEN_CHORD_MM = 0.005

DXF_VERSION = "R2013"
DXF_VERSION_COMPAT = "R2000"
DXF_INSUNITS_MM = 4
DXF_XDATA_APPID = "RTVC"

KNOWN_DPI: tuple[int, ...] = (72, 96, 150, 300)
MM_PER_INCH = 25.4


@dataclass(frozen=True)
class KnownRatio:
    """A known mm-per-user-unit value. ``name`` describes the inferred source."""

    name: str
    mm_per_unit: float


def _build_known_ratios() -> tuple[KnownRatio, ...]:
    base: dict[str, float] = {
        "mm": 1.0,
        "cm": 10.0,
        "0.1mm": 0.1,
        "inch": MM_PER_INCH,
        "per-inch": 1 / MM_PER_INCH,
    }
    for n in KNOWN_DPI:
        base[f"px@{n}"] = MM_PER_INCH / n
        base[f"per-px@{n}"] = n / MM_PER_INCH
    mismatch: dict[str, float] = {"": 1.0}
    for a, b in permutations(KNOWN_DPI, 2):
        mismatch[f" x{a}/{b}"] = a / b

    out: list[KnownRatio] = []
    for mname, mval in mismatch.items():
        for bname, bval in base.items():
            v = bval * mval
            if all(abs(v - r.mm_per_unit) / r.mm_per_unit > 1e-9 for r in out):
                out.append(KnownRatio(bname + mname, v))
    out.sort(key=lambda r: r.mm_per_unit)
    for lo, hi in zip(out, out[1:], strict=False):
        gap = (hi.mm_per_unit - lo.mm_per_unit) / lo.mm_per_unit
        if gap <= 2 * CALIBRATION_SNAP_TOLERANCE:
            raise RuntimeError(f"ambiguous known ratios: {lo} vs {hi}")
    return tuple(out)


KNOWN_RATIOS: tuple[KnownRatio, ...] = _build_known_ratios()


def snap_ratio(mm_per_unit: float) -> KnownRatio | None:
    best = min(KNOWN_RATIOS, key=lambda r: abs(mm_per_unit / r.mm_per_unit - 1))
    if abs(mm_per_unit / best.mm_per_unit - 1) <= CALIBRATION_SNAP_TOLERANCE:
        return best
    return None
