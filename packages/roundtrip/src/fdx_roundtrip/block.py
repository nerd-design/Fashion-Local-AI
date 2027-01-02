"""Measurement-driven bodice block (M5): FRONT with a side bust dart, BACK and SLEEVE.

Width, armhole, shoulder, neck and sleeve follow the body measurements plus ease; the neckline
is round or V. All formulas are in ``dims``; see ``packages/roundtrip/BLOCK.md``. The pieces are
halves (cut 2, mirrored): a half width is a quarter of the garment girth.

Outlines are counter-clockwise; a corner is named by the edge that starts there. Inner points
that parameters move (``VertexMove.at``):

    FRONT side: 0 hem corner, 1 waist, 2 dart leg A (lower), 3 dart leg B
    BACK  side: 0 underarm, 1 point level with the front dart, 2 waist
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from fdx_schema import (
    Contour,
    CubicSeg,
    EdgeRef,
    GarmentSpec,
    Girth,
    GirthRef,
    GrainLine,
    InternalKind,
    InternalLine,
    Label,
    LineSeg,
    MeasurementName,
    Neckline,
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
from fdx_schema import darts as D

from .sample import CAP_EASE_MM, CAP_EASE_TOLERANCE_MM, FRONT_ARMHOLE, PIECE_GAP_MM

M = MeasurementName
Pt = tuple[float, float]

EASE_DEFAULTS = {"bust": 100.0, "waist": 100.0, "hip": 60.0}
BICEP_EASE_MM = 60.0
WRIST_EASE_MM = 80.0
SHOULDER_DROP_MM = 40.0
BACK_NECK_DROP_MM = 20.0
# Per neckline: front drop, back drop, and neck width added to the body neck (shoulder point
# stays where it is, so a wider neck shortens the shoulder seam).
FRONT_NECK_DROP_MM = {
    Neckline.ROUND: 80.0,
    Neckline.V: 160.0,
    Neckline.SQUARE: 110.0,
    Neckline.BOAT: 35.0,
}
NECK_WIDER_MM = {Neckline.ROUND: 0.0, Neckline.V: 0.0, Neckline.SQUARE: 15.0, Neckline.BOAT: 50.0}
DART_BELOW_UNDERARM_MM = 60.0  # lower leg end, below the back underarm
DART_POINT_SHORT_MM = 20.0  # dart point stops this far from the bust point
DRILL_INSIDE_MM = 10.0
DART_MIN_MM = 5.0
DART_MAX_MM = 60.0
DART_FACTOR = 0.6  # half-front intake per mm of (bust - high bust)
FRONT_ARMHOLE_NOTCH_MM = 90.0
BACK_ARMHOLE_NOTCH_MM = 100.0
NECK_CURVE_K = 0.4  # handle length per chord
NECK_HANDLE_DROP = 0.6  # the neck-point handle stays above the centre-line end (shallow necks)
MIN_BELOW_WAIST_MM = 30.0
HEM_UP_MM = 30.0  # hem_delta_mm may raise the hem this far


class BlockError(ValueError):
    pass


def measurements(spec: GarmentSpec) -> dict[MeasurementName, float]:
    """The spec's measurements, with the missing ones derived from the bust (M: 900 mm)."""
    m = dict(spec.size.measurements)
    b = m.get(M.BUST, 900.0)
    defaults = {
        M.BUST: b,
        M.WAIST: b - 180.0,
        M.HIP: b + 60.0,
        M.HIGH_BUST: b - 50.0,
        M.NECK: 0.4 * b,
        M.SHOULDER: 125.0 + (b - 900.0) / 8.0,
        M.BACK_LENGTH: 420.0 + (b - 900.0) / 4.0,
        M.FRONT_LENGTH: 600.0,
        M.BICEP: 0.322 * b,
        M.WRIST: 160.0 + (b - 900.0) / 16.0,
        M.SLEEVE_LENGTH: 450.0,
    }
    return {**defaults, **m}


@dataclass(frozen=True)
class Dims:
    """Half-piece numbers in mm. Heights are above the hem (back); the front above the dart is
    ``dart`` higher."""

    length: float  # hem to back high shoulder point (body_length_mm)
    bust_w: float
    waist_w: float
    hip_w: float
    waist_y: float
    underarm_y: float
    neck_w: float  # body neck: places the shoulder point
    neck_open: float  # drafted half neck width (neck_w + NECK_WIDER_MM)
    shoulder_h: float  # horizontal run of the shoulder seam
    shoulder_drop: float
    front_drop: float
    back_drop: float
    dart: float  # intake at the mouth (0 = no dart)
    dart_y: float  # lower leg end
    bust_point_x: float  # from centre front
    bicep_half: float
    wrist: float
    sleeve_len: float

    @property
    def armhole_w(self) -> float:
        return self.bust_w - self.neck_w - self.shoulder_h

    @property
    def armhole_h(self) -> float:
        return self.length - self.shoulder_drop - self.underarm_y

    @property
    def dart_f(self) -> float:
        """Where the dart sits between waist (0) and underarm (1)."""
        return (self.dart_y - self.waist_y) / (self.underarm_y - self.waist_y)

    def side_x(self, y: float) -> float:
        """Side seam half width at height ``y`` between waist and underarm."""
        f = (y - self.waist_y) / (self.underarm_y - self.waist_y)
        return self.waist_w + f * (self.bust_w - self.waist_w)


def dims(spec: GarmentSpec) -> Dims:
    m = measurements(spec)
    bust, waist, hip = m[M.BUST], m[M.WAIST], m[M.HIP]
    length = m[M.FRONT_LENGTH]
    back_length = m[M.BACK_LENGTH]
    armhole_depth = bust / 10.0 + 110.0
    shoulder = m[M.SHOULDER]
    if shoulder <= SHOULDER_DROP_MM:
        raise BlockError(f"shoulder {shoulder} mm is too short for the block")
    neckline = spec.style.neckline
    d = Dims(
        length=length,
        bust_w=(bust + EASE_DEFAULTS["bust"]) / 4.0,
        waist_w=(waist + EASE_DEFAULTS["waist"]) / 4.0,
        hip_w=(hip + EASE_DEFAULTS["hip"]) / 4.0,
        waist_y=length - back_length,
        underarm_y=length - armhole_depth,
        neck_w=m[M.NECK] / 6.0 + 5.0,
        neck_open=m[M.NECK] / 6.0 + 5.0 + NECK_WIDER_MM[neckline],
        shoulder_h=math.sqrt(shoulder**2 - SHOULDER_DROP_MM**2),
        shoulder_drop=SHOULDER_DROP_MM,
        front_drop=FRONT_NECK_DROP_MM[neckline],
        back_drop=BACK_NECK_DROP_MM,
        dart=_dart(m[M.BUST] - m[M.HIGH_BUST]),
        dart_y=length - armhole_depth - DART_BELOW_UNDERARM_MM,
        bust_point_x=bust / 10.0 - 5.0,
        bicep_half=(m[M.BICEP] + BICEP_EASE_MM) / 2.0,
        wrist=m[M.WRIST] + WRIST_EASE_MM,
        sleeve_len=m[M.SLEEVE_LENGTH],
    )
    if d.waist_y < MIN_BELOW_WAIST_MM:
        raise BlockError(
            f"body length {length} mm ends above the waist (back length {back_length} mm)"
        )
    if d.dart_y - d.waist_y < 20.0 or d.armhole_w < 20.0 or d.armhole_h < 50.0:
        raise BlockError("measurements give no room for the armhole or the bust dart")
    return d


def _dart(bust_minus_high_bust: float) -> float:
    intake = DART_FACTOR * bust_minus_high_bust
    return 0.0 if intake < DART_MIN_MM else min(intake, DART_MAX_MM)


# ---------------------------------------------------------------- geometry helpers


def _p(x: float, y: float) -> Point:
    return Point(x=x, y=y)


def _segs(piece: str, edges: Sequence[tuple[str, Sequence[K.Seg]]]) -> Contour:
    out: list[LineSeg | CubicSeg] = []
    for name, chain in edges:
        eid = f"{piece.lower()}.{name}"
        for q in chain:
            pts = [_p(*xy) for xy in q]
            if len(pts) == 2:
                out.append(LineSeg(start=pts[0], end=pts[1], edge_id=eid))
            else:
                out.append(CubicSeg(start=pts[0], c1=pts[1], c2=pts[2], end=pts[3], edge_id=eid))
    return Contour(segments=out)


def _armhole(at: Pt, w: float, h: float, mirror: bool = False) -> list[K.Seg]:
    """Front armhole template scaled to ``w`` x ``h``, from the underarm ``at`` to the shoulder
    (mirrored for the back, drawn shoulder -> underarm)."""
    sx = (-1.0 if mirror else 1.0) * w / 100.0
    sy = h / 200.0
    out = [tuple((at[0] + sx * x, at[1] + sy * y) for x, y in c) for c in FRONT_ARMHOLE]
    if mirror:
        out = [tuple(reversed(c)) for c in reversed(out)]
    return out  # type: ignore[return-value]


def armhole_length(d: Dims) -> float:
    return K.edge_length(_armhole((0.0, 0.0), d.armhole_w, d.armhole_h))


def _cap_side(b: float, height: float) -> tuple[K.Cubic, K.Cubic]:
    """Back half of the cap from the back underarm (0, 0) to the peak (-b, height)."""
    mid = (-0.5 * b, 0.42 * height)
    t = (-0.6, 0.8)
    return (
        ((0.0, 0.0), (-0.22 * b, 0.02 * height), (mid[0] - 30 * t[0], mid[1] - 30 * t[1]), mid),
        (mid, (mid[0] + 30 * t[0], mid[1] + 30 * t[1]), (-0.8 * b, height), (-b, height)),
    )


def cap_height(d: Dims) -> float:
    want = armhole_length(d) + CAP_EASE_MM
    lo, hi = 10.0, 500.0
    if K.edge_length(_cap_side(d.bicep_half, lo)) >= want:
        raise BlockError("the bicep is too wide for the armhole: no sleeve cap fits")
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if K.edge_length(_cap_side(d.bicep_half, mid)) < want else (lo, mid)
    return round((lo + hi) / 2, 6)


def _place(curve: tuple[K.Cubic, ...], at: Pt, mirror: bool = False) -> list[K.Seg]:
    sx = -1.0 if mirror else 1.0
    out = [tuple((at[0] + sx * x, at[1] + y) for x, y in c) for c in curve]
    if mirror:
        out = [tuple(reversed(c)) for c in reversed(out)]
    return out  # type: ignore[return-value]


def _notch(edge: list[K.Seg], s: float, edge_id: str, kind: NotchKind = NotchKind.SINGLE) -> Notch:
    return Notch(position=_p(*K.point_at(edge, s)), edge_id=edge_id, kind=kind)


def _at(a: Pt, b: Pt, t: float) -> Pt:
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def _label(name: str, at: Pt) -> Label:
    return Label(text=f"{name} - CUT 2 - MIRRORED", position=_p(*at), height_mm=10)


def _neck(start: Pt, end: Pt, shape: Neckline, shoulder: Pt, from_shoulder: bool) -> list[K.Seg]:
    """Neckline between the neck point and the centre line. A round neck leaves the neck point
    square to the shoulder seam (toward ``shoulder``) and meets the centre line square."""
    if shape is Neckline.V:
        return [(start, end)]
    n, c = (start, end) if from_shoulder else (end, start)
    if shape is Neckline.SQUARE:  # straight down from the neck point, then across
        corner = (n[0], c[1])
        return [(n, corner), (corner, c)] if from_shoulder else [(c, corner), (corner, n)]
    ux, uy = shoulder[0] - n[0], shoulder[1] - n[1]
    norm = math.hypot(ux, uy)
    perp = (-uy / norm, ux / norm)
    if perp[1] > 0:  # point down, away from the shoulder line
        perp = (-perp[0], -perp[1])
    k = NECK_CURVE_K * math.dist(n, c)
    kn = k
    if from_shoulder:  # a shallow front neck (boat) keeps its handle above the centre front
        kn = min(k, NECK_HANDLE_DROP * abs(n[1] - c[1]) / max(abs(perp[1]), 1e-9))
    hn = (n[0] + kn * perp[0], n[1] + kn * perp[1])
    hc = (c[0] + math.copysign(k, n[0] - c[0]), c[1])
    return [(n, hn, hc, c)] if from_shoulder else [(c, hc, hn, n)]


# ---------------------------------------------------------------- pieces


def _front(spec: GarmentSpec, d: Dims) -> Piece:
    sa = spec.seam_allowance_mm
    x0, y0 = sa, sa
    m = d.dart

    def up(v: float) -> float:  # front height: above the dart, lifted by the intake
        return y0 + v + (m if v > d.dart_y else 0.0)

    hem_side = (x0 + d.hip_w, y0)
    waist = (x0 + d.waist_w, y0 + d.waist_y)
    xa = x0 + d.side_x(d.dart_y)
    a, b = (xa, y0 + d.dart_y), (xa, y0 + d.dart_y + m)
    underarm = (x0 + d.bust_w, up(d.underarm_y))
    hps = up(d.length)
    shoulder = (x0 + d.neck_w + d.shoulder_h, hps - d.shoulder_drop)
    neck = (x0 + d.neck_open, hps)
    cf_neck = (x0, hps - d.front_drop)
    side = (
        [(hem_side, waist), (waist, a), (a, b), (b, underarm)]
        if m
        else [
            (hem_side, waist),
            (waist, underarm),
        ]
    )
    arm = _armhole(underarm, d.armhole_w, d.armhole_h)
    outline = _segs(
        "FRONT",
        [
            ("hem", [((x0, y0), hem_side)]),
            ("side", side),
            ("armhole", arm),
            ("top", [(shoulder, neck)]),
            ("neck", _neck(neck, cf_neck, spec.style.neckline, shoulder, from_shoulder=True)),
            ("cf", [(cf_neck, (x0, y0))]),
        ],
    )
    internal: list[InternalLine] = []
    drills: list[Point] = []
    notches = [
        Notch(position=_p(*waist), edge_id="front.side"),
        Notch(position=_p(*_at(hem_side, waist, 0.5)), edge_id="front.side"),
        Notch(position=_p(*_at(b if m else waist, underarm, 0.5)), edge_id="front.side"),
        Notch(position=_p(*_at(shoulder, neck, 0.5)), edge_id="front.top"),
        _notch(arm, FRONT_ARMHOLE_NOTCH_MM, "front.armhole"),
    ]
    if m:
        apex = (x0 + d.bust_point_x + DART_POINT_SHORT_MM, y0 + d.dart_y + m / 2)
        internal.append(
            InternalLine(
                name="bust_dart",
                kind=InternalKind.DART,
                line=Polyline(points=[_p(*a), _p(*apex), _p(*b)]),
            )
        )
        drills.append(_p(apex[0] + DRILL_INSIDE_MM, apex[1]))
        notches += [
            Notch(position=_p(*a), edge_id="front.side"),
            Notch(position=_p(*b), edge_id="front.side"),
        ]
    gx = x0 + 0.45 * d.bust_w
    return Piece(
        name="FRONT",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=D.cut_line(outline, sa, internal),
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(gx, y0 + 60), end=_p(gx, y0 + 0.75 * d.underarm_y)),
        notches=notches,
        drill_holes=drills,
        internal_lines=internal,
        labels=[_label("FRONT", (x0 + 0.15 * d.bust_w, y0 + 0.5 * d.underarm_y))],
    )


def _back(spec: GarmentSpec, d: Dims, left: float) -> Piece:
    sa = spec.seam_allowance_mm
    widest = max(d.bust_w, d.waist_w, d.hip_w, d.neck_w + d.shoulder_h)
    xcb, y0 = left + sa + widest, sa

    def at(w: float, v: float) -> Pt:
        return (xcb - w, y0 + v)

    hem_side, waist = at(d.hip_w, 0.0), at(d.waist_w, d.waist_y)
    level = at(d.side_x(d.dart_y), d.dart_y)
    underarm = at(d.bust_w, d.underarm_y)
    shoulder = at(d.neck_w + d.shoulder_h, d.length - d.shoulder_drop)
    neck = at(d.neck_open, d.length)
    cb_neck = at(0.0, d.length - d.back_drop)
    side = (
        [(underarm, level), (level, waist), (waist, hem_side)]
        if d.dart
        else [
            (underarm, waist),
            (waist, hem_side),
        ]
    )
    arm = _armhole(underarm, d.armhole_w, d.armhole_h, mirror=True)
    outline = _segs(
        "BACK",
        [
            ("hem", [(hem_side, at(0.0, 0.0))]),
            ("cb", [(at(0.0, 0.0), cb_neck)]),
            ("neck", _neck(cb_neck, neck, Neckline.ROUND, shoulder, from_shoulder=False)),
            ("top", [(neck, shoulder)]),
            ("armhole", arm),
            ("side", side),
        ],
    )
    gx = xcb - 0.45 * d.bust_w
    return Piece(
        name="BACK",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=outline.offset(sa),
        seam_allowance_mm=sa,
        grainline=GrainLine(start=_p(gx, y0 + 60), end=_p(gx, y0 + 0.75 * d.underarm_y)),
        notches=[
            Notch(position=_p(*waist), edge_id="back.side"),
            Notch(position=_p(*_at(hem_side, waist, 0.5)), edge_id="back.side"),
            Notch(
                position=_p(*_at(level if d.dart else waist, underarm, 0.5)), edge_id="back.side"
            ),
            Notch(position=_p(*_at(neck, shoulder, 0.5)), edge_id="back.top"),
            _notch(
                arm, K.edge_length(arm) - BACK_ARMHOLE_NOTCH_MM, "back.armhole", NotchKind.DOUBLE
            ),
        ],
        labels=[_label("BACK", (xcb - 0.85 * d.bust_w, y0 + 0.5 * d.underarm_y))],
    )


def _sleeve(spec: GarmentSpec, d: Dims, left: float) -> Piece:
    sa = spec.seam_allowance_mm
    b = d.bicep_half
    cx, y0 = left + sa + b, sa
    ya = y0 + d.sleeve_len
    wl, wr = (cx - d.wrist / 2, y0), (cx + d.wrist / 2, y0)
    h = cap_height(d)
    ar, al = (cx + b, ya), (cx - b, ya)
    side = _cap_side(b, h)
    cap_b, cap_f = _place(side, ar), _place(side, al, mirror=True)
    outline = _segs(
        "SLEEVE",
        [
            ("hem", [(wl, wr)]),
            ("underarm_b", [(wr, ar)]),
            ("cap_back", cap_b),
            ("cap_front", cap_f),
            ("underarm_f", [(al, wl)]),
        ],
    )
    arm, cap = armhole_length(d), K.edge_length(side)
    k = cap / arm
    return Piece(
        name="SLEEVE",
        cut_count=2,
        mirrored=True,
        outline=outline,
        cut_line=outline.offset(sa),
        seam_allowance_mm=sa,
        grainline=GrainLine(
            start=_p(cx, y0 + 0.1 * d.sleeve_len), end=_p(cx, ya - 0.1 * d.sleeve_len)
        ),
        notches=[
            _notch(cap_b, BACK_ARMHOLE_NOTCH_MM * k, "sleeve.cap_back", NotchKind.DOUBLE),
            _notch(cap_f, cap - FRONT_ARMHOLE_NOTCH_MM * k, "sleeve.cap_front"),
        ],
        labels=[_label("SLEEVE", (cx - 90, y0 + 0.45 * d.sleeve_len))],
    )


# ---------------------------------------------------------------- pattern


def _seam(a: str, b: str, ease: float = 0.0, tolerance: float = 1.0) -> Seam:
    def ref(edge: str) -> EdgeRef:
        return EdgeRef(piece=edge.split(".")[0].upper(), edge_id=edge)

    return Seam(a=ref(a), b=ref(b), ease_mm=ease, tolerance_mm=tolerance)


def _mv(vertex: str, at: int = 0, dx: float = 0.0, dy: float = 0.0) -> VertexMove:
    return VertexMove(piece=vertex.split(".")[0].upper(), edge_id=vertex, at=at, dx=dx, dy=dy)


def _parameters(d: Dims, neckline: Neckline) -> list[Parameter]:
    dart = d.dart > 0

    def square(dx: float = 0.0, dy: float = 0.0) -> list[VertexMove]:
        """The square neck's corner (front.neck segment 1)."""
        return [_mv("front.neck", 1, dx, dy)] if neckline is Neckline.SQUARE else []

    f = d.dart_f if dart else 0.0
    fa = [("front.side", 2), ("front.side", 3)] if dart else []  # front dart leg ends
    bl = [("back.side", 1)] if dart else []  # back point level with the dart
    bw = ("back.side", 2) if dart else ("back.side", 1)  # back waist
    above_hem = [
        ("front.side", 1),
        *fa,
        ("front.armhole", 0),
        ("front.top", 0),
        ("front.neck", 0),
        *([("front.neck", 1)] if neckline is Neckline.SQUARE else []),
        ("front.cf", 0),
        ("back.neck", 0),
        ("back.top", 0),
        ("back.armhole", 0),
        ("back.side", 0),
        *bl,
        bw,
    ]

    def out(v: tuple[str, int], k: float) -> VertexMove:
        """Outward at the side seam: +x on FRONT, -x on BACK."""
        return _mv(v[0], v[1], dx=k if v[0].startswith("front") else -k)

    return [
        Parameter(
            name="body_length_mm",
            value=d.length,
            min=max(450.0, d.length - d.waist_y + MIN_BELOW_WAIST_MM + HEM_UP_MM),
            max=850.0,
            description="Back length from hem to the high shoulder point; everything above the "
            "hem moves up",
            moves=[_mv(e, k, dy=1.0) for e, k in above_hem],
        ),
        Parameter(
            name="hem_delta_mm",
            value=0.0,
            min=-HEM_UP_MM,
            max=50.0,
            description="Hem moved down (+) or up (-) from the drafted hem",
            moves=[_mv(e, 0, dy=-1.0) for e in ("front.hem", "front.side", "back.hem", "back.cb")],
        ),
        Parameter(
            name="bust_ease_mm",
            value=EASE_DEFAULTS["bust"],
            min=0.0,
            max=250.0,
            description="Garment bust girth minus body bust; the side seam, armhole and shoulder "
            "point move out by a quarter each",
            moves=[
                out(("front.armhole", 0), 0.25),
                out(("front.top", 0), 0.25),
                *(out(v, 0.25 * f) for v in fa),
                out(("back.armhole", 0), 0.25),
                out(("back.side", 0), 0.25),
                *(out(v, 0.25 * f) for v in bl),
            ],
        ),
        Parameter(
            name="waist_ease_mm",
            value=EASE_DEFAULTS["waist"],
            min=0.0,
            max=300.0,
            description="Garment waist girth minus body waist; the side seam waist moves out by "
            "a quarter",
            moves=[
                out(("front.side", 1), 0.25),
                *(out(v, 0.25 * (1 - f)) for v in fa),
                out(bw, 0.25),
                *(out(v, 0.25 * (1 - f)) for v in bl),
            ],
        ),
        Parameter(
            name="hip_ease_mm",
            value=EASE_DEFAULTS["hip"],
            min=0.0,
            max=250.0,
            description="Garment girth at the hem minus body hip; the side seam hem corners move "
            "out by a quarter",
            moves=[out(("front.side", 0), 0.25), out(("back.hem", 0), 0.25)],
        ),
        Parameter(
            name="sleeve_len_mm",
            value=d.sleeve_len,
            min=150.0,
            max=650.0,
            description="Underarm length from wrist to armpit; the sleeve cap moves up",
            moves=[
                _mv(v, dy=1.0) for v in ("sleeve.cap_back", "sleeve.cap_front", "sleeve.underarm_f")
            ],
        ),
        Parameter(
            name="neck_width_mm",
            value=d.neck_open,
            min=round(d.neck_open - 20.0, 3),
            max=round(d.neck_w + 60.0, 3),
            description="Half neck width from the centre line to the shoulder point of the neck",
            moves=[_mv("front.neck", dx=1.0), *square(dx=1.0), _mv("back.top", dx=-1.0)],
        ),
        Parameter(
            name="front_neck_drop_mm",
            value=d.front_drop,
            min=20.0,
            max=_max_front_drop(d),
            description="Front neckline depth below the high shoulder point, at centre front",
            moves=[_mv("front.cf", dy=-1.0), *square(dy=-1.0)],
        ),
        Parameter(
            name="back_neck_drop_mm",
            value=d.back_drop,
            min=5.0,
            max=100.0,
            description="Back neckline depth below the high shoulder point, at centre back",
            moves=[_mv("back.neck", dy=-1.0)],
        ),
    ]


NECK_ABOVE_DART_MM = 20.0  # same limit as the Stage 2 neck_depth check


def _max_front_drop(d: Dims) -> float:
    """Deepest front neck that stays the checked distance above the bust dart point."""
    if not d.dart:
        return 250.0
    gap = (d.length + d.dart) - (d.dart_y + d.dart / 2) - NECK_ABOVE_DART_MM - 5.0
    return float(math.floor(min(250.0, gap)))


def _girths(spec: GarmentSpec, d: Dims) -> list[Girth]:
    m = measurements(spec)
    stretch = any((mat.stretch_pct or 0) > 0 for mat in spec.materials)
    bw = 2 if d.dart else 1

    def g(
        name: str, body: float, front: tuple[str, int], back: tuple[str, int], off: float
    ) -> Girth:
        return Girth(
            name=name,
            body_mm=body,
            allow_negative=stretch,
            refs=[
                GirthRef(
                    piece="FRONT",
                    edge_id=front[0],
                    at=front[1],
                    offset_mm=off,
                    centre_edge="front.cf",
                ),
                GirthRef(
                    piece="BACK", edge_id=back[0], at=back[1], offset_mm=off, centre_edge="back.cb"
                ),
            ],
        )

    return [
        g("bust", m[M.BUST], ("front.armhole", 0), ("back.side", 0), -0.01),
        g("waist", m[M.WAIST], ("front.side", 1), ("back.side", bw), 0.0),
        g("hip", m[M.HIP], ("front.side", 0), ("back.hem", 0), 0.01),
    ]


def block_from_spec(spec: GarmentSpec) -> PatternIR:
    """FRONT (side bust dart) + BACK + SLEEVE from the spec's measurements and style.

    The FRONT cut line's lower-left corner is the IR origin (RTVC calibration slot).
    """
    d = dims(spec)
    front = _front(spec, d)
    back_left = _right(front) + PIECE_GAP_MM
    back = _back(spec, d, back_left)
    sleeve = _sleeve(spec, d, _right(back) + PIECE_GAP_MM)
    return PatternIR(
        design_id=spec.design_id,
        pieces=[front, back, sleeve],
        seams=[
            _seam("front.side", "back.side"),
            _seam("front.top", "back.top"),
            _seam("front.armhole", "sleeve.cap_front", CAP_EASE_MM, CAP_EASE_TOLERANCE_MM),
            _seam("back.armhole", "sleeve.cap_back", CAP_EASE_MM, CAP_EASE_TOLERANCE_MM),
            _seam("sleeve.underarm_b", "sleeve.underarm_f"),
        ],
        parameters=_parameters(d, spec.style.neckline),
        girths=_girths(spec, d),
    )


def _right(p: Piece) -> float:
    c = p.cut_line or p.outline
    return max(x for x, _ in c.ring())
