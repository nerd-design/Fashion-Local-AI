"""Deterministic proof-of-concept garment: one rectangular bodice-like front panel."""

from __future__ import annotations

from fdx_schema import (
    Contour,
    GarmentSpec,
    GrainLine,
    InternalKind,
    InternalLine,
    Label,
    LineSeg,
    Notch,
    PatternIR,
    Piece,
    Point,
    Polyline,
)
from fdx_schema.garmentspec import MeasurementName

PIECE = "FRONT"
WIDTH_MM = 450.0
DEFAULT_LENGTH_MM = 600.0


def _rect(x0: float, y0: float, x1: float, y1: float, edge_names: list[str] | None) -> Contour:
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    segs = []
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1], strict=True)):
        edge = f"{PIECE.lower()}.{edge_names[i]}" if edge_names else None
        segs.append(LineSeg(start=Point(x=a[0], y=a[1]), end=Point(x=b[0], y=b[1]), edge_id=edge))
    return Contour(segments=segs)


def bodice_from_spec(spec: GarmentSpec) -> PatternIR:
    """Sewing line ``450 x front_length`` mm, cut line = sewing line + seam allowance.

    Layout starts at (0, 0): the cut line's lower-left corner is the IR origin, which places the
    RTVC calibration square in its fixed slot below-left of the artwork.
    """
    sa = spec.seam_allowance_mm
    length = spec.size.measurements.get(MeasurementName.FRONT_LENGTH, DEFAULT_LENGTH_MM)
    x0, y0 = sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + length
    cx = (x0 + x1) / 2

    def p(x: float, y: float) -> Point:
        return Point(x=x, y=y)

    dart_x = x0 + WIDTH_MM * 0.75
    piece = Piece(
        name=PIECE,
        cut_count=2,
        mirrored=True,
        outline=_rect(x0, y0, x1, y1, ["hem", "side", "top", "cf"]),
        cut_line=_rect(0.0, 0.0, x1 + sa, y1 + sa, None),
        seam_allowance_mm=sa,
        grainline=GrainLine(start=p(cx, y0 + 100), end=p(cx, y0 + 500)),
        notches=[
            Notch(position=p(x1, y0 + 150), edge_id="front.side"),
            Notch(position=p(x1, y0 + 450), edge_id="front.side"),
            Notch(position=p(x0, y0 + 150), edge_id="front.cf"),
            Notch(position=p(x0, y0 + 450), edge_id="front.cf"),
            Notch(position=p(x0 + 100, y1), edge_id="front.top"),
        ],
        drill_holes=[p(dart_x, y0 + 130)],
        internal_lines=[
            InternalLine(
                name="waist_dart",
                kind=InternalKind.DART,
                line=Polyline(
                    points=[p(dart_x - 22.5, y0), p(dart_x, y0 + 140), p(dart_x + 22.5, y0)]
                ),
            )
        ],
        labels=[
            Label(text=f"{PIECE} - CUT 2 - MIRRORED", position=p(cx - 80, y0 + 300), height_mm=10)
        ],
    )
    return PatternIR(design_id=spec.design_id, pieces=[piece])
