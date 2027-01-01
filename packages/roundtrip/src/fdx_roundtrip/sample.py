"""Deterministic proof-of-concept garment: bodice FRONT, BACK and SLEEVE with straight edges.

Outlines are counter-clockwise. A corner is named by the edge that starts there.

    FRONT            BACK             SLEEVE
    cf  top          top  cb              cap_front / cap_back
    +-----.          .-----+                  /\\
    |      \\ armhole/      |    underarm_f  /  \\  underarm_b
    |  side |      | side  |               |    |
    +-------+      +-------+               +----+  hem
       hem            hem
"""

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
    NotchKind,
    Parameter,
    PatternIR,
    Piece,
    Point,
    Polyline,
    Seam,
    VertexMove,
)
from fdx_schema.garmentspec import MeasurementName

from . import geom as G

WIDTH_MM = 450.0
DEFAULT_LENGTH_MM = 600.0
PIECE_GAP_MM = 50.0
SIDE_NOTCHES_MM = (150.0, 450.0)
SHOULDER_NOTCH_FROM_SIDE_MM = 350.0

ARMHOLE_W_MM = 100.0
ARMHOLE_D_MM = 200.0
ARMHOLE_SIDE_NOTCHES_MM = (100.0, 300.0)
SHOULDER_NOTCH_FROM_ARMHOLE_MM = 100.0

DEFAULT_SLEEVE_LEN_MM = 450.0
BICEP_HALF_MM = 200.0  # with the cap height, gives a cap edge as long as the armhole
CAP_HEIGHT_MM = 100.0
WRIST_MM = 240.0


def _p(x: float, y: float) -> Point:
    return Point(x=x, y=y)


def _contour(piece: str, pts: list[G.Pt], edge_names: list[str] | None) -> Contour:
    segs = []
    for i, (a, b) in enumerate(zip(pts, pts[1:] + pts[:1], strict=True)):
        edge = f"{piece.lower()}.{edge_names[i]}" if edge_names else None
        segs.append(LineSeg(start=_p(*a), end=_p(*b), edge_id=edge))
    return Contour(segments=segs)


def _outlines(piece: str, pts: list[G.Pt], names: list[str], sa: float) -> tuple[Contour, Contour]:
    return _contour(piece, pts, names), _contour(piece, G.offset_ring(pts, sa), None)


def _at(a: G.Pt, b: G.Pt, t: float) -> Point:
    return _p(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def _length(spec: GarmentSpec) -> float:
    return spec.size.measurements.get(MeasurementName.FRONT_LENGTH, DEFAULT_LENGTH_MM)


def _sleeve_length(spec: GarmentSpec) -> float:
    return spec.size.measurements.get(MeasurementName.SLEEVE_LENGTH, DEFAULT_SLEEVE_LEN_MM)


def _label(name: str, at: Point) -> Label:
    return Label(text=f"{name} - CUT 2 - MIRRORED", position=at, height_mm=10)


def _front(spec: GarmentSpec, armhole: bool) -> Piece:
    """Cut line lower-left at (0, 0). Side seam on the right, centre front on the left."""
    sa = spec.seam_allowance_mm
    x0, y0 = sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    dart_x = x0 + WIDTH_MM * 0.75
    if armhole:
        underarm, shoulder = (x1, y1 - ARMHOLE_D_MM), (x1 - ARMHOLE_W_MM, y1)
        pts = [(x0, y0), (x1, y0), underarm, shoulder, (x0, y1)]
        names = ["hem", "side", "armhole", "top", "cf"]
        side_notches = ARMHOLE_SIDE_NOTCHES_MM
        top_notch = _p(shoulder[0] - SHOULDER_NOTCH_FROM_ARMHOLE_MM, y1)
        extra = [Notch(position=_at(underarm, shoulder, 0.5), edge_id="front.armhole")]
    else:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        names = ["hem", "side", "top", "cf"]
        side_notches = SIDE_NOTCHES_MM
        top_notch = _p(x1 - SHOULDER_NOTCH_FROM_SIDE_MM, y1)
        extra = []
    outline, cut = _outlines("FRONT", pts, names, sa)
    return Piece(
        name="FRONT",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=cut,
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 100), end=_p(cx, y0 + 500)),
        notches=[
            *(Notch(position=_p(x1, y0 + d), edge_id="front.side") for d in side_notches),
            Notch(position=_p(x0, y0 + 150), edge_id="front.cf"),
            Notch(position=_p(x0, y0 + 450), edge_id="front.cf"),
            Notch(position=top_notch, edge_id="front.top"),
            *extra,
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
        labels=[_label("FRONT", _p(cx - 80, y0 + 300))],
    )


def _back(spec: GarmentSpec, left_mm: float) -> Piece:
    """Right of FRONT. Side seam on the left (facing FRONT.side), centre back on the right."""
    sa = spec.seam_allowance_mm
    x0, y0 = left_mm + sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    shoulder, underarm = (x0 + ARMHOLE_W_MM, y1), (x0, y1 - ARMHOLE_D_MM)
    outline, cut = _outlines(
        "BACK",
        [(x0, y0), (x1, y0), (x1, y1), shoulder, underarm],
        ["hem", "cb", "top", "armhole", "side"],
        sa,
    )
    return Piece(
        name="BACK",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=cut,
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 100), end=_p(cx, y0 + 500)),
        notches=[
            *(Notch(position=_p(x0, y0 + d), edge_id="back.side") for d in ARMHOLE_SIDE_NOTCHES_MM),
            Notch(
                position=_p(shoulder[0] + SHOULDER_NOTCH_FROM_ARMHOLE_MM, y1), edge_id="back.top"
            ),
            Notch(
                position=_at(shoulder, underarm, 0.5), edge_id="back.armhole", kind=NotchKind.DOUBLE
            ),
        ],
        labels=[_label("BACK", _p(cx - 80, y0 + 300))],
    )


def _sleeve(spec: GarmentSpec, left_mm: float) -> Piece:
    """Right of BACK. Wrist at the bottom, cap peak at the top; the underarm seam closes it."""
    sa = spec.seam_allowance_mm
    cx, y0 = left_mm + sa + BICEP_HALF_MM, sa
    ya = y0 + _sleeve_length(spec)
    wl, wr = (cx - WRIST_MM / 2, y0), (cx + WRIST_MM / 2, y0)
    ar, peak, al = (cx + BICEP_HALF_MM, ya), (cx, ya + CAP_HEIGHT_MM), (cx - BICEP_HALF_MM, ya)
    outline, cut = _outlines(
        "SLEEVE",
        [wl, wr, ar, peak, al],
        ["hem", "underarm_b", "cap_back", "cap_front", "underarm_f"],
        sa,
    )
    return Piece(
        name="SLEEVE",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=cut,
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 50), end=_p(cx, ya - 50)),
        notches=[
            Notch(position=_at(ar, peak, 0.5), edge_id="sleeve.cap_back", kind=NotchKind.DOUBLE),
            Notch(position=_at(peak, al, 0.5), edge_id="sleeve.cap_front"),
        ],
        labels=[_label("SLEEVE", _p(cx - 90, y0 + 200))],
    )


def _seam(a: str, b: str) -> Seam:
    def ref(edge: str) -> EdgeRef:
        return EdgeRef(piece=edge.split(".")[0].upper(), edge_id=edge)

    return Seam(a=ref(a), b=ref(b))


def _mv(vertex: str, dx: float = 0.0, dy: float = 0.0) -> VertexMove:
    return VertexMove(piece=vertex.split(".")[0].upper(), edge_id=vertex, dx=dx, dy=dy)


def _parameters(length_mm: float, sleeve_mm: float) -> list[Parameter]:
    top = ("front.armhole", "front.top", "front.cf", "back.top", "back.armhole", "back.side")
    hem = ("front.hem", "front.side", "back.hem", "back.cb")
    cap = ("sleeve.cap_back", "sleeve.cap_front", "sleeve.underarm_f")
    return [
        Parameter(
            name="body_length_mm",
            value=length_mm,
            min=450.0,
            max=800.0,
            description="Centre-front length from hem to shoulder; shoulder and armhole move up",
            moves=[_mv(v, dy=1.0) for v in top],
        ),
        Parameter(
            name="hem_delta_mm",
            value=0.0,
            min=-30.0,
            max=50.0,
            description="Hem moved down (+) or up (-) from the drafted hem",
            moves=[_mv(v, dy=-1.0) for v in hem],
        ),
        Parameter(
            name="waist_ease_mm",
            value=0.0,
            min=0.0,
            max=40.0,
            description="Extra garment width at the hem; each of the 4 side-seam hem corners "
            "moves out by a quarter",
            moves=[_mv("front.side", dx=0.25), _mv("back.hem", dx=-0.25)],
        ),
        Parameter(
            name="sleeve_len_mm",
            value=sleeve_mm,
            min=300.0,
            max=650.0,
            description="Underarm length from wrist to armpit; the sleeve cap moves up",
            moves=[_mv(v, dy=1.0) for v in cap],
        ),
    ]


def front_from_spec(spec: GarmentSpec) -> PatternIR:
    """The one-piece M1 draft (the Affinity fixtures were made from it)."""
    return PatternIR(design_id=spec.design_id, pieces=[_front(spec, armhole=False)])


def bodice_from_spec(spec: GarmentSpec) -> PatternIR:
    """FRONT + BACK + SLEEVE with side, shoulder, armhole and underarm seams.

    Layout starts at (0, 0): the FRONT cut line's lower-left corner is the IR origin, which places
    the RTVC calibration square in its fixed slot below-left of the artwork.
    """
    sa = spec.seam_allowance_mm
    back_left = WIDTH_MM + 2 * sa + PIECE_GAP_MM
    sleeve_left = back_left + WIDTH_MM + 2 * sa + PIECE_GAP_MM
    return PatternIR(
        design_id=spec.design_id,
        pieces=[_front(spec, armhole=True), _back(spec, back_left), _sleeve(spec, sleeve_left)],
        seams=[
            _seam("front.side", "back.side"),
            _seam("front.top", "back.top"),
            _seam("front.armhole", "sleeve.cap_front"),
            _seam("back.armhole", "sleeve.cap_back"),
            _seam("sleeve.underarm_b", "sleeve.underarm_f"),
        ],
        parameters=_parameters(_length(spec), _sleeve_length(spec)),
    )
