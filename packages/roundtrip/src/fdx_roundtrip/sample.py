"""Deterministic proof-of-concept garment: a rectangular bodice FRONT and BACK, straight edges."""

from __future__ import annotations

from fdx_schema import (
    Contour,
    EdgeRef,
    GarmentSpec,
    GrainLine,
    InternalKind,
    InternalLine,
    Label,
    LineSeg,
    Notch,
    Parameter,
    PatternIR,
    Piece,
    Point,
    Polyline,
    Seam,
    VertexMove,
)
from fdx_schema.garmentspec import MeasurementName

WIDTH_MM = 450.0
DEFAULT_LENGTH_MM = 600.0
PIECE_GAP_MM = 50.0
SIDE_NOTCHES_MM = (150.0, 450.0)
SHOULDER_NOTCH_FROM_SIDE_MM = 350.0


def _p(x: float, y: float) -> Point:
    return Point(x=x, y=y)


def _rect(
    piece: str, x0: float, y0: float, x1: float, y1: float, edge_names: list[str] | None
) -> Contour:
    """Counter-clockwise from the lower-left corner: bottom, right, top, left."""
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    segs = []
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1], strict=True)):
        edge = f"{piece.lower()}.{edge_names[i]}" if edge_names else None
        segs.append(LineSeg(start=_p(*a), end=_p(*b), edge_id=edge))
    return Contour(segments=segs)


def _length(spec: GarmentSpec) -> float:
    return spec.size.measurements.get(MeasurementName.FRONT_LENGTH, DEFAULT_LENGTH_MM)


def _front(spec: GarmentSpec) -> Piece:
    """Cut line lower-left at (0, 0). Side seam on the right, centre front on the left."""
    sa = spec.seam_allowance_mm
    x0, y0 = sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    dart_x = x0 + WIDTH_MM * 0.75
    return Piece(
        name="FRONT",
        cut_count=2,
        mirrored=True,
        outline=_rect("FRONT", x0, y0, x1, y1, ["hem", "side", "top", "cf"]),
        cut_line=_rect("FRONT", 0.0, 0.0, x1 + sa, y1 + sa, None),
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 100), end=_p(cx, y0 + 500)),
        notches=[
            *(Notch(position=_p(x1, y0 + d), edge_id="front.side") for d in SIDE_NOTCHES_MM),
            Notch(position=_p(x0, y0 + 150), edge_id="front.cf"),
            Notch(position=_p(x0, y0 + 450), edge_id="front.cf"),
            Notch(position=_p(x1 - SHOULDER_NOTCH_FROM_SIDE_MM, y1), edge_id="front.top"),
        ],
        drill_holes=[_p(dart_x, y0 + 130)],
        internal_lines=[
            InternalLine(
                name="waist_dart",
                kind=InternalKind.DART,
                line=Polyline(
                    points=[_p(dart_x - 22.5, y0), _p(dart_x, y0 + 140), _p(dart_x + 22.5, y0)]
                ),
            )
        ],
        labels=[
            Label(text="FRONT - CUT 2 - MIRRORED", position=_p(cx - 80, y0 + 300), height_mm=10)
        ],
    )


def _back(spec: GarmentSpec, left_mm: float) -> Piece:
    """Right of FRONT. Side seam on the left (facing FRONT.side), centre back on the right."""
    sa = spec.seam_allowance_mm
    x0, y0 = left_mm + sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    return Piece(
        name="BACK",
        cut_count=2,
        mirrored=True,
        outline=_rect("BACK", x0, y0, x1, y1, ["hem", "cb", "top", "side"]),
        cut_line=_rect("BACK", left_mm, 0.0, x1 + sa, y1 + sa, None),
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 100), end=_p(cx, y0 + 500)),
        notches=[
            *(Notch(position=_p(x0, y0 + d), edge_id="back.side") for d in SIDE_NOTCHES_MM),
            Notch(position=_p(x0 + SHOULDER_NOTCH_FROM_SIDE_MM, y1), edge_id="back.top"),
        ],
        labels=[
            Label(text="BACK - CUT 2 - MIRRORED", position=_p(cx - 80, y0 + 300), height_mm=10)
        ],
    )


def _seam(front_edge: str, back_edge: str) -> Seam:
    return Seam(
        a=EdgeRef(piece="FRONT", edge_id=f"front.{front_edge}"),
        b=EdgeRef(piece="BACK", edge_id=f"back.{back_edge}"),
    )


def _parameters(length_mm: float) -> list[Parameter]:
    """Corners are named by the edge that starts there (counter-clockwise outlines)."""

    def mv(vertex: str, dx: float = 0.0, dy: float = 0.0) -> VertexMove:
        return VertexMove(piece=vertex.split(".")[0].upper(), edge_id=vertex, dx=dx, dy=dy)

    top = ("front.top", "front.cf", "back.top", "back.side")
    hem = ("front.hem", "front.side", "back.hem", "back.cb")
    return [
        Parameter(
            name="body_length_mm",
            value=length_mm,
            min=450.0,
            max=800.0,
            description="Sewing-line length from hem to shoulder; the shoulder line moves",
            moves=[mv(v, dy=1.0) for v in top],
        ),
        Parameter(
            name="hem_delta_mm",
            value=0.0,
            min=-30.0,
            max=50.0,
            description="Hem moved down (+) or up (-) from the drafted hem",
            moves=[mv(v, dy=-1.0) for v in hem],
        ),
        Parameter(
            name="waist_ease_mm",
            value=0.0,
            min=0.0,
            max=40.0,
            description="Extra garment width at the hem; each of the 4 side-seam hem corners "
            "moves out by a quarter",
            moves=[mv("front.side", dx=0.25), mv("back.hem", dx=-0.25)],
        ),
    ]


def front_from_spec(spec: GarmentSpec) -> PatternIR:
    """The one-piece M1 draft (the Affinity fixtures were made from it)."""
    return PatternIR(design_id=spec.design_id, pieces=[_front(spec)])


def bodice_from_spec(spec: GarmentSpec) -> PatternIR:
    """FRONT + BACK with side and shoulder seams and matching notches.

    Layout starts at (0, 0): the FRONT cut line's lower-left corner is the IR origin, which places
    the RTVC calibration square in its fixed slot below-left of the artwork.
    """
    left = WIDTH_MM + 2 * spec.seam_allowance_mm + PIECE_GAP_MM
    return PatternIR(
        design_id=spec.design_id,
        pieces=[_front(spec), _back(spec, left)],
        seams=[_seam("side", "side"), _seam("top", "top")],
        parameters=_parameters(_length(spec)),
    )
