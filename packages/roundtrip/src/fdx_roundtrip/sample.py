"""Deterministic proof-of-concept garment: bodice FRONT, BACK and SLEEVE.

The default draft has curved armholes (two cubics each) and an S-curve sleeve cap (two cubics per
side) with ``CAP_EASE_MM`` of ease per side. ``curved=False`` gives the straight M2 draft.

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
    CubicSeg,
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
from fdx_schema import curves as K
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

CAP_EASE_MM = 15.0
CAP_EASE_TOLERANCE_MM = 2.0
FRONT_ARMHOLE_NOTCH_MM = 90.0  # from the underarm
BACK_ARMHOLE_NOTCH_MM = 100.0  # from the underarm

# Front armhole from the underarm (0, 0) to the shoulder (-ARMHOLE_W, ARMHOLE_D), x toward the
# side seam. Back armhole = mirror image, drawn shoulder -> underarm.
_LEAN = (-0.0995037, 0.9950372)
_ARM_MID = (-88.0, 80.0)
FRONT_ARMHOLE: tuple[K.Cubic, K.Cubic] = (
    (
        (0.0, 0.0),
        (-45.0, 0.0),
        (_ARM_MID[0] - 45 * _LEAN[0], _ARM_MID[1] - 45 * _LEAN[1]),
        _ARM_MID,
    ),
    (
        _ARM_MID,
        (_ARM_MID[0] + 40 * _LEAN[0], _ARM_MID[1] + 40 * _LEAN[1]),
        (-ARMHOLE_W_MM - 40 * _LEAN[0], ARMHOLE_D_MM - 40 * _LEAN[1]),
        (-ARMHOLE_W_MM, ARMHOLE_D_MM),
    ),
)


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


Edge = tuple[str, list[K.Seg]]


def _curved(piece: str, edges: list[Edge], sa: float) -> tuple[Contour, Contour]:
    """Outline from ``(edge name, segments)`` and its cut line (curve offset)."""
    segs: list[LineSeg | CubicSeg] = []
    for name, chain in edges:
        eid = f"{piece.lower()}.{name}"
        for q in chain:
            pts = [_p(*xy) for xy in q]
            if len(pts) == 2:
                segs.append(LineSeg(start=pts[0], end=pts[1], edge_id=eid))
            else:
                segs.append(CubicSeg(start=pts[0], c1=pts[1], c2=pts[2], end=pts[3], edge_id=eid))
    outline = Contour(segments=segs)
    return outline, outline.offset(sa)


def _place(curve: tuple[K.Cubic, ...], at: G.Pt, mirror: bool = False) -> list[K.Seg]:
    """Move a curve drawn at the origin to ``at``; ``mirror`` flips x and reverses it."""
    sx = -1.0 if mirror else 1.0
    out = [tuple((at[0] + sx * x, at[1] + y) for x, y in c) for c in curve]
    if mirror:
        out = [tuple(reversed(c)) for c in reversed(out)]
    return out  # type: ignore[return-value]


def _cap_side(height: float) -> tuple[K.Cubic, K.Cubic]:
    """Back half of the sleeve cap, from the back underarm (0, 0) to the peak
    (-BICEP_HALF, height): an S-curve, concave near the underarm, arriving flat at the peak."""
    b = BICEP_HALF_MM
    mid = (-0.5 * b, 0.42 * height)
    t = (-0.6, 0.8)
    return (
        ((0.0, 0.0), (-0.22 * b, 0.02 * height), (mid[0] - 30 * t[0], mid[1] - 30 * t[1]), mid),
        (mid, (mid[0] + 30 * t[0], mid[1] + 30 * t[1]), (-0.8 * b, height), (-b, height)),
    )


def armhole_length() -> float:
    return K.edge_length(FRONT_ARMHOLE)


def cap_height() -> float:
    """Cap height that makes each cap side ``CAP_EASE_MM`` longer than its armhole."""
    want = armhole_length() + CAP_EASE_MM
    lo, hi = 10.0, 400.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if K.edge_length(_cap_side(mid)) < want:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2, 6)


def _notch_at(edge: list[K.Seg], s: float, edge_id: str, kind: NotchKind = NotchKind.SINGLE):
    return Notch(position=_p(*K.point_at(edge, s)), edge_id=edge_id, kind=kind)


def _at(a: G.Pt, b: G.Pt, t: float) -> Point:
    return _p(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def _length(spec: GarmentSpec) -> float:
    return spec.size.measurements.get(MeasurementName.FRONT_LENGTH, DEFAULT_LENGTH_MM)


def _sleeve_length(spec: GarmentSpec) -> float:
    return spec.size.measurements.get(MeasurementName.SLEEVE_LENGTH, DEFAULT_SLEEVE_LEN_MM)


def _label(name: str, at: Point) -> Label:
    return Label(text=f"{name} - CUT 2 - MIRRORED", position=at, height_mm=10)


def _front(spec: GarmentSpec, armhole: bool, curved: bool = True) -> Piece:
    """Cut line lower-left at (0, 0). Side seam on the right, centre front on the left."""
    sa = spec.seam_allowance_mm
    x0, y0 = sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    dart_x = x0 + WIDTH_MM * 0.75
    if armhole and curved:
        underarm, shoulder = (x1, y1 - ARMHOLE_D_MM), (x1 - ARMHOLE_W_MM, y1)
        arm = _place(FRONT_ARMHOLE, underarm)
        outline, cut = _curved(
            "FRONT",
            [
                ("hem", [((x0, y0), (x1, y0))]),
                ("side", [((x1, y0), underarm)]),
                ("armhole", arm),
                ("top", [(shoulder, (x0, y1))]),
                ("cf", [((x0, y1), (x0, y0))]),
            ],
            sa,
        )
        side_notches = ARMHOLE_SIDE_NOTCHES_MM
        top_notch = _p(shoulder[0] - SHOULDER_NOTCH_FROM_ARMHOLE_MM, y1)
        extra = [_notch_at(arm, FRONT_ARMHOLE_NOTCH_MM, "front.armhole")]
    elif armhole:
        underarm, shoulder = (x1, y1 - ARMHOLE_D_MM), (x1 - ARMHOLE_W_MM, y1)
        pts = [(x0, y0), (x1, y0), underarm, shoulder, (x0, y1)]
        names = ["hem", "side", "armhole", "top", "cf"]
        side_notches = ARMHOLE_SIDE_NOTCHES_MM
        top_notch = _p(shoulder[0] - SHOULDER_NOTCH_FROM_ARMHOLE_MM, y1)
        extra = [Notch(position=_at(underarm, shoulder, 0.5), edge_id="front.armhole")]
        outline, cut = _outlines("FRONT", pts, names, sa)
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


def _back(spec: GarmentSpec, left_mm: float, curved: bool = True) -> Piece:
    """Right of FRONT. Side seam on the left (facing FRONT.side), centre back on the right."""
    sa = spec.seam_allowance_mm
    x0, y0 = left_mm + sa, sa
    x1, y1 = x0 + WIDTH_MM, y0 + _length(spec)
    cx = (x0 + x1) / 2
    shoulder, underarm = (x0 + ARMHOLE_W_MM, y1), (x0, y1 - ARMHOLE_D_MM)
    if curved:
        arm = _place(FRONT_ARMHOLE, underarm, mirror=True)
        outline, cut = _curved(
            "BACK",
            [
                ("hem", [((x0, y0), (x1, y0))]),
                ("cb", [((x1, y0), (x1, y1))]),
                ("top", [((x1, y1), shoulder)]),
                ("armhole", arm),
                ("side", [(underarm, (x0, y0))]),
            ],
            sa,
        )
        arm_notch = _notch_at(
            arm, K.edge_length(arm) - BACK_ARMHOLE_NOTCH_MM, "back.armhole", NotchKind.DOUBLE
        )
    else:
        outline, cut = _outlines(
            "BACK",
            [(x0, y0), (x1, y0), (x1, y1), shoulder, underarm],
            ["hem", "cb", "top", "armhole", "side"],
            sa,
        )
        arm_notch = Notch(
            position=_at(shoulder, underarm, 0.5), edge_id="back.armhole", kind=NotchKind.DOUBLE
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
            arm_notch,
        ],
        labels=[_label("BACK", _p(cx - 80, y0 + 300))],
    )


def _sleeve(spec: GarmentSpec, left_mm: float, curved: bool = True) -> Piece:
    """Right of BACK. Wrist at the bottom, cap peak at the top; the underarm seam closes it."""
    sa = spec.seam_allowance_mm
    cx, y0 = left_mm + sa + BICEP_HALF_MM, sa
    ya = y0 + _sleeve_length(spec)
    wl, wr = (cx - WRIST_MM / 2, y0), (cx + WRIST_MM / 2, y0)
    if curved:
        h = cap_height()
        ar, peak, al = (cx + BICEP_HALF_MM, ya), (cx, ya + h), (cx - BICEP_HALF_MM, ya)
        side = _cap_side(h)
        cap_b = _place(side, ar)
        cap_f = _place(side, al, mirror=True)
        outline, cut = _curved(
            "SLEEVE",
            [
                ("hem", [(wl, wr)]),
                ("underarm_b", [(wr, ar)]),
                ("cap_back", cap_b),
                ("cap_front", cap_f),
                ("underarm_f", [(al, wl)]),
            ],
            sa,
        )
        arm, cap = armhole_length(), K.edge_length(side)
        k = cap / arm
        cap_notches = [
            _notch_at(cap_b, BACK_ARMHOLE_NOTCH_MM * k, "sleeve.cap_back", NotchKind.DOUBLE),
            _notch_at(cap_f, cap - FRONT_ARMHOLE_NOTCH_MM * k, "sleeve.cap_front"),
        ]
    else:
        ar, peak, al = (cx + BICEP_HALF_MM, ya), (cx, ya + CAP_HEIGHT_MM), (cx - BICEP_HALF_MM, ya)
        outline, cut = _outlines(
            "SLEEVE",
            [wl, wr, ar, peak, al],
            ["hem", "underarm_b", "cap_back", "cap_front", "underarm_f"],
            sa,
        )
        cap_notches = [
            Notch(position=_at(ar, peak, 0.5), edge_id="sleeve.cap_back", kind=NotchKind.DOUBLE),
            Notch(position=_at(peak, al, 0.5), edge_id="sleeve.cap_front"),
        ]
    return Piece(
        name="SLEEVE",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=cut,
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(cx, y0 + 50), end=_p(cx, ya - 50)),
        notches=cap_notches,
        labels=[_label("SLEEVE", _p(cx - 90, y0 + 200))],
    )


def _seam(a: str, b: str, ease: float = 0.0, tolerance: float = 1.0) -> Seam:
    def ref(edge: str) -> EdgeRef:
        return EdgeRef(piece=edge.split(".")[0].upper(), edge_id=edge)

    return Seam(a=ref(a), b=ref(b), ease_mm=ease, tolerance_mm=tolerance)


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
            min=150.0,
            max=650.0,
            description="Underarm length from wrist to armpit; the sleeve cap moves up",
            moves=[_mv(v, dy=1.0) for v in cap],
        ),
    ]


def front_from_spec(spec: GarmentSpec) -> PatternIR:
    """The one-piece M1 draft (the Affinity fixtures were made from it)."""
    return PatternIR(design_id=spec.design_id, pieces=[_front(spec, armhole=False)])


def bodice_from_spec(spec: GarmentSpec, curved: bool = True) -> PatternIR:
    """FRONT + BACK + SLEEVE with side, shoulder, armhole and underarm seams.

    ``curved`` (default): curved armholes and sleeve cap, with cap ease on the armhole seams.

    Layout starts at (0, 0): the FRONT cut line's lower-left corner is the IR origin, which places
    the RTVC calibration square in its fixed slot below-left of the artwork.
    """
    sa = spec.seam_allowance_mm
    back_left = WIDTH_MM + 2 * sa + PIECE_GAP_MM
    sleeve_left = back_left + WIDTH_MM + 2 * sa + PIECE_GAP_MM
    ease = (CAP_EASE_MM, CAP_EASE_TOLERANCE_MM) if curved else (0.0, 1.0)
    return PatternIR(
        design_id=spec.design_id,
        pieces=[
            _front(spec, armhole=True, curved=curved),
            _back(spec, back_left, curved=curved),
            _sleeve(spec, sleeve_left, curved=curved),
        ],
        seams=[
            _seam("front.side", "back.side"),
            _seam("front.top", "back.top"),
            _seam("front.armhole", "sleeve.cap_front", *ease),
            _seam("back.armhole", "sleeve.cap_back", *ease),
            _seam("sleeve.underarm_b", "sleeve.underarm_f"),
        ],
        parameters=_parameters(_length(spec), _sleeve_length(spec)),
    )
