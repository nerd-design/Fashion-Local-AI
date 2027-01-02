"""Format-independent recovery: raw shapes in file units -> calibrated PatternIR.

Readers (SVG, DXF) only extract :class:`RawItem` s and :class:`SourceInfo`. Everything that the
RTVC promises (calibration, design_id recovery, layer fallback, contour rebuild, piece and edge
matching) happens here, once, for both formats.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from fdx_schema import (
    CalibrationResult,
    Contour,
    CubicSeg,
    Girth,
    Grading,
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
    Provenance,
    Seam,
)
from fdx_schema import curves as K
from fdx_schema import rtvc as C
from fdx_schema.design_id import find_design_ids, from_layer_name
from fdx_schema.rtvc import ReservedLayer as L
from pydantic import ValidationError

from . import geom as G
from .colors import RGB, layer_for_aci, nearest_layer
from .names import ID_LAYER

Kind = Literal["poly", "text", "point", "circle"]
IdCarrier = Literal["metadata", "attribute", "id_layer", "visible_text", "file_name"]


class IngestError(ValueError):
    pass


@dataclass
class RawItem:
    kind: Kind
    points: list[G.Pt] = field(default_factory=list)
    closed: bool = False
    text: str | None = None
    radius: float | None = None
    layer: str | None = None
    piece: str | None = None
    rgb: RGB | None = None
    aci: int | None = None
    segs: list[K.Seg] | None = None  # exact lines and cubics, same units as ``points``

    def anchor(self) -> G.Pt:
        return G.centroid(self.points)


@dataclass
class SourceInfo:
    format: Literal["svg", "dxf"]
    file_name: str
    y_down: bool = False
    id_candidates: list[tuple[IdCarrier, str]] = field(default_factory=list)
    layer_names: list[str] = field(default_factory=list)
    declared_mm_per_unit: float | None = None
    contract_version: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class IngestReport:
    design_id: str
    design_id_source: IdCarrier
    calibration: CalibrationResult
    warnings: list[str]
    layer_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "design_id": self.design_id,
            "design_id_source": self.design_id_source,
            "calibration": self.calibration.model_dump(mode="json"),
            "warnings": self.warnings,
            "layer_counts": dict(sorted(self.layer_counts.items())),
        }


@dataclass
class IngestResult:
    ir: PatternIR
    report: IngestReport


@dataclass
class _Shape:
    """One geometric shape in IR millimetres after chaining and calibration."""

    layer: str
    piece: str | None
    kind: Kind
    points: list[G.Pt]
    closed: bool
    text: str | None = None
    radius: float | None = None
    segs: list[K.Seg] | None = None


# ---------------------------------------------------------------- classification + chaining


def _classify(item: RawItem) -> str | None:
    if item.layer is not None:
        return item.layer
    layer = nearest_layer(item.rgb)
    if layer is None and item.aci is not None:
        layer = layer_for_aci(item.aci)
    return layer.value if layer else None


def _path_of(it: RawItem, tol: float) -> list[K.Seg]:
    segs = it.segs if it.segs is not None else G.lines_path(G.dedupe(it.points, tol), it.closed)
    return [q for q in segs if G.dist(q[0], q[-1]) > tol or (len(q) == 4 and K.seg_length(q) > tol)]


def _chain(items: list[RawItem], tol: float) -> list[RawItem]:
    out: list[RawItem] = []
    loose: dict[tuple[str | None, str | None], list[tuple[RawItem, list[K.Seg]]]] = defaultdict(
        list
    )
    for it in items:
        if it.kind != "poly":
            out.append(it)
            continue
        segs = _path_of(it, tol)
        if not segs:
            continue
        ends_meet = G.dist(segs[0][0], segs[-1][-1]) <= tol
        if it.closed or (ends_meet and (len(segs) > 2 or any(len(q) == 4 for q in segs))):
            if not ends_meet:
                segs.append((segs[-1][-1], segs[0][0]))
            out.append(_with_path(it, segs, closed=True))
        else:
            loose[(it.layer, it.piece)].append((it, segs))
    for group in loose.values():
        rings, lines = G.chain_paths([g[1] for g in group], tol)
        proto = group[0][0]
        out += [_with_path(proto, r, closed=True) for r in rings]
        out += [_with_path(proto, ln, closed=False) for ln in lines]
    return out


def _with_path(it: RawItem, segs: list[K.Seg], closed: bool) -> RawItem:
    pts = K.flatten(segs)
    if closed:
        pts = pts[:-1]
    out = _with_points(it, pts, closed)
    out.segs = segs
    return out


def _with_points(it: RawItem, pts: list[G.Pt], closed: bool) -> RawItem:
    return RawItem(
        kind=it.kind, points=pts, closed=closed, text=it.text, radius=it.radius,
        layer=it.layer, piece=it.piece, rgb=it.rgb, aci=it.aci, segs=it.segs,
    )  # fmt: skip


# ---------------------------------------------------------------- calibration

_RIGHT_ANGLES = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))
_TICK_MAX_DEVIATION_DEG = 20.0
_ANGLE_GRID_DEG = 0.1


@dataclass
class _Square:
    corners: list[G.Pt]
    center: G.Pt
    w: float
    h: float
    skew: float
    phi: float
    """Rotation modulo 90 degrees, in radians, from the four edge directions."""


def _square(ring: list[G.Pt]) -> _Square | None:
    """Any-orientation square: 4 corners, near-equal sides, near-equal diagonals."""
    pts = G.simplify_collinear(ring, 1e-6)
    if len(pts) != 4:
        return None
    sides = [G.dist(pts[i], pts[(i + 1) % 4]) for i in range(4)]
    if min(sides) <= 0 or max(sides) / min(sides) > 1.05:
        return None
    d1, d2 = G.dist(pts[0], pts[2]), G.dist(pts[1], pts[3])
    skew = abs(d1 - d2) / ((d1 + d2) / 2)
    if skew > 0.05:
        return None
    s4 = c4 = 0.0
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        s4 += math.sin(4 * ang)
        c4 += math.cos(4 * ang)
    phi = math.atan2(s4, c4) / 4
    w, h = (sides[0] + sides[2]) / 2, (sides[1] + sides[3]) / 2
    center = G.centroid(pts)
    return _Square(pts, center, w, h, skew, _snap_angle(phi, pts, center, (w + h) / 2))


def _quantum(points: list[G.Pt]) -> float:
    """Coarsest decimal step all coordinates sit on (a tool that writes 2 decimals -> 0.01)."""
    values = [v for p in points for v in p]
    for k in range(10):
        q = 10.0**-k
        if all(abs(v / q - round(v / q)) < 1e-6 for v in values):
            return q
    return 0.0


def _snap_angle(phi: float, corners: list[G.Pt], center: G.Pt, side: float) -> float:
    """Snap to the 0.1 degree grid only when the grid value lies within the corner noise."""
    cs, sn = math.cos(phi), math.sin(phi)
    ideal = [
        (center[0] + cs * x - sn * y, center[1] + sn * x + cs * y)
        for x, y in (
            (-side / 2, -side / 2),
            (side / 2, -side / 2),
            (side / 2, side / 2),
            (-side / 2, side / 2),
        )
    ]
    noise = max(min(G.dist(c, i) for i in ideal) for c in corners)
    uncertainty_deg = math.degrees(max(2 * noise, math.sqrt(2) * _quantum(corners)) / side)
    deg = math.degrees(phi)
    grid = round(deg / _ANGLE_GRID_DEG) * _ANGLE_GRID_DEG
    if abs(deg - grid) <= max(uncertainty_deg, 1e-9):
        return math.radians(grid) if grid else 0.0
    return phi


def _find_tick(candidates: list[RawItem], sq: _Square) -> tuple[G.Pt, G.Pt] | None:
    """``(corner, unit direction)`` of the 5 mm tick touching a corner of ``sq``."""
    side = (sq.w + sq.h) / 2
    for it in candidates:
        if it.closed or len(it.points) < 2:
            continue
        a, b = it.points[0], it.points[-1]
        length = G.dist(a, b)
        if not 0.05 * side <= length <= 0.15 * side:
            continue
        for c in sq.corners:
            for near, far in ((a, b), (b, a)):
                if G.dist(near, c) <= 0.02 * side:
                    return c, ((far[0] - near[0]) / length, (far[1] - near[1]) / length)
    return None


def _orientation(
    sq: _Square, tick: tuple[G.Pt, G.Pt] | None, warnings: list[str]
) -> tuple[float, float, float]:
    """``(theta, cos, sin)``: rotation that takes the contract orientation to the file's."""
    k = 0
    if tick is None:
        warnings.append("orientation tick not found; rotation and mirroring not verified")
    else:
        corner, (dx, dy) = tick

        def miss(q: int) -> float:
            t = sq.phi + q * math.pi / 2
            ux, uy = -math.sin(t), math.cos(t)
            return math.degrees(math.acos(max(-1.0, min(1.0, ux * dx + uy * dy))))

        k = min(range(4), key=miss)
        if miss(k) > _TICK_MAX_DEVIATION_DEG:
            raise IngestError("orientation tick is not parallel to the calibration square")
    theta = sq.phi + k * math.pi / 2
    if sq.phi == 0.0:
        cs, sn = _RIGHT_ANGLES[k]
    else:
        cs, sn = math.cos(theta), math.sin(theta)
    if tick is not None:
        cx, cy = tick[0][0] - sq.center[0], tick[0][1] - sq.center[1]
        qx, qy = cs * cx + sn * cy, -sn * cx + cs * cy
        if qx > 0 and qy > 0:
            raise IngestError("artwork is mirrored (orientation tick on the wrong side); not fixed")
        if not (qx < 0 and qy > 0):
            raise IngestError("orientation tick is not at the top-left corner of the square")
    return theta, cs, sn


def _calibrate(
    items: list[RawItem], info: SourceInfo, warnings: list[str]
) -> tuple[CalibrationResult, G.Affine]:
    """Find the square and return the affine that maps file units to IR millimetres."""
    cal = [it for it in items if it.layer == L.CALIBRATION.value and it.kind == "poly"]
    found: tuple[_Square, list[RawItem]] | None = None
    squares = [sq for it in cal if it.closed and (sq := _square(it.points))]
    if squares:
        found = (max(squares, key=lambda q: q.w + q.h), cal)
    if found is None:
        polys = [it for it in items if it.kind == "poly"]
        for it in polys:
            if it.closed and (sq := _square(it.points)) and _find_tick(polys, sq):
                found = (sq, polys)
                warnings.append("calibration square found by shape, not by layer or color")
                break
    if found is None:
        raise IngestError("calibration square not found (layer CALIBRATION, 50 mm)")
    sq, tick_pool = found
    anisotropy = max(abs(sq.w - sq.h) / ((sq.w + sq.h) / 2), sq.skew)
    if anisotropy > C.CALIBRATION_MAX_ANISOTROPY:
        raise IngestError(
            f"non-uniform scale: calibration square is {sq.w:.4f} x {sq.h:.4f} units, "
            f"diagonal skew {sq.skew:.3%} (limit {C.CALIBRATION_MAX_ANISOTROPY:.1%})"
        )
    theta, cs, sn = _orientation(sq, _find_tick(tick_pool, sq), warnings)
    rotation_deg = (math.degrees(theta) + 180) % 360 - 180
    if rotation_deg != 0:
        warnings.append(f"artwork was rotated {rotation_deg:.4f} degrees; corrected")

    measured = C.CALIBRATION_SIDE_MM / ((sq.w + sq.h) / 2)
    snapped = C.snap_ratio(measured)
    if snapped is None:
        warnings.append(f"scale {measured:.6f} mm/unit is not a known ratio; using measured value")
    mpu = snapped.mm_per_unit if snapped else measured
    if info.declared_mm_per_unit and abs(info.declared_mm_per_unit / mpu - 1) > 0.002:
        warnings.append(
            f"declared units ({info.declared_mm_per_unit:.6f} mm/unit) disagree with calibration "
            f"({mpu:.6f} mm/unit); calibration wins"
        )
    result = CalibrationResult(
        measured_side_u=(sq.w, sq.h),
        mm_per_unit=mpu,
        snapped_ratio=snapped.name if snapped else None,
        inferred_source=snapped.name if snapped else None,
        anisotropy=anisotropy,
        rotation_deg=rotation_deg,
        declared_mm_per_unit=info.declared_mm_per_unit,
    )
    half = C.CALIBRATION_SIDE_MM / 2
    ex, ey = C.CALIBRATION_ORIGIN_MM[0] + half, C.CALIBRATION_ORIGIN_MM[1] + half
    a, c, b, d = mpu * cs, mpu * sn, -mpu * sn, mpu * cs
    cx, cy = sq.center
    return result, (a, b, c, d, ex - a * cx - c * cy, ey - b * cx - d * cy)


# ---------------------------------------------------------------- design_id


def _resolve_design_id(
    shapes: list[_Shape], info: SourceInfo, warnings: list[str]
) -> tuple[str, IdCarrier]:
    found: list[tuple[str, IdCarrier]] = []

    def add(text: str, carrier: IdCarrier) -> None:
        for d in find_design_ids(text):
            found.append((d, carrier))

    for carrier, text in info.id_candidates:
        add(text, carrier)
    for name in info.layer_names:
        if d := from_layer_name(name):
            found.append((d, "id_layer"))
    texts = sorted((s for s in shapes if s.kind == "text"), key=lambda s: s.layer != L.META.value)
    for s in texts:
        add(s.text or "", "visible_text")
    add(info.file_name, "file_name")
    if not found:
        raise IngestError("design_id not found; pass --design-id")
    if len({d for d, _ in found}) > 1:
        warnings.append(f"conflicting design_ids {sorted({d for d, _ in found})}; using first")
    return found[0]


# ---------------------------------------------------------------- piece assembly


SHARP_DEG = 15.0
CORNER_SNAP_MM = 1.0
CORNER_SEARCH_MM = 25.0
FIT_TOLERANCE_MM = 0.01


def _pt(p: G.Pt) -> Point:
    return Point(x=p[0], y=p[1])


def _tuple(p: Point) -> G.Pt:
    return (p.x, p.y)


def _contour_ring(c: Contour) -> list[G.Pt]:
    return c.ring()


def _straight(q: K.Seg) -> bool:
    """A cubic whose control points lie on its chord (as lines written as cubics)."""
    if len(q) == 2:
        return True
    a, d = q[0], q[3]
    n = G.dist(a, d)
    if n == 0:
        return False
    for c in (q[1], q[2]):
        cross = (d[0] - a[0]) * (c[1] - a[1]) - (d[1] - a[1]) * (c[0] - a[0])
        dot = (d[0] - a[0]) * (c[0] - a[0]) + (d[1] - a[1]) * (c[1] - a[1])
        if abs(cross) / n > 1e-6 * max(n, 1.0) or not -1e-9 <= dot <= n * n * (1 + 1e-9):
            return False
    return True


def _turn(a: K.Seg, b: K.Seg) -> float:
    """Tangent change in degrees where ``a`` ends and ``b`` starts."""
    u, v = K.tangent_out(a), K.tangent_in(b)
    return abs(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))


def _clean_ring(segs: list[K.Seg]) -> list[K.Seg]:
    """Closed path, counter-clockwise, straight cubics as lines, collinear lines merged."""
    ring: list[K.Seg] = [(q[0], q[3]) if len(q) == 4 and _straight(q) else q for q in segs]
    if K.signed_area(K.flatten(ring)[:-1]) < 0:
        ring = G.reverse_path(ring)
    merged = True
    while merged and len(ring) > 3:
        merged = False
        for i in range(len(ring)):
            a, b = ring[i - 1], ring[i]
            if len(a) == 2 and len(b) == 2 and _turn(a, b) < 1e-5:
                ring[i - 1] = (a[0], b[1])
                del ring[i]
                merged = True
                break
    return ring


def _sharp(ring: list[K.Seg]) -> list[int]:
    return [i for i in range(len(ring)) if _turn(ring[i - 1], ring[i]) > SHARP_DEG]


def _fit_run(run: list[K.Seg]) -> list[K.Seg]:
    """A smooth run of many short lines (a flattened curve) becomes cubics."""
    if len(run) < 4 or any(len(q) == 4 for q in run):
        return run
    if any(_turn(a, b) > SHARP_DEG for a, b in zip(run, run[1:], strict=False)):
        return run
    pts = [q[0] for q in run] + [run[-1][1]]
    fit: list[K.Seg] = list(K.fit_cubics(pts, FIT_TOLERANCE_MM))
    # Chords of a flattened curve lie on it; long lines that only turn a little (a dart peak)
    # do not, so they stay lines.
    for q in run:
        a, b = q[0], q[-1]
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if K.project(fit, mid)[1] > C.TOLERANCE_MM:
            return run
    return fit


def _split_at(ring: list[K.Seg], p: G.Pt) -> tuple[list[K.Seg], float]:
    """Insert a node at the ring point nearest ``p``; returns the new ring and the distance."""
    best = min(range(len(ring)), key=lambda i: K.project([ring[i]], p)[1])
    q = ring[best]
    along, d, x = K.project([q], p)
    if len(q) == 2:
        parts: list[K.Seg] = [(q[0], x), (x, q[1])]
    else:
        t = K.cubic_t_near(q, p)
        left, right = K.split(q, t)
        parts = [left, right]
    parts = [r for r in parts if K.seg_length(r) > 1e-9]
    return ring[:best] + parts + ring[best + 1 :], d


def _corner_nodes(ring: list[K.Seg], ref: Piece, name: str) -> tuple[list[K.Seg], list[int]]:
    """Node index for each reference corner, in order: a node within ``CORNER_SNAP_MM``, else
    the nearest matching node within ``CORNER_SEARCH_MM``, else a new node on the outline."""
    ref_segs = [q.pts() for q in ref.outline.segments]
    ref_sharp = {
        q.edge_id: _turn(ref_segs[k - 1], ref_segs[k]) > SHARP_DEG
        for k, q in enumerate(ref.outline.segments)
        if q.edge_id != ref.outline.segments[k - 1].edge_id
    }
    for _ in range(len(ref.outline.corners()) + 1):
        nodes = [q[0] for q in ring]
        sharp = _sharp(ring)
        chosen: list[int | None] = []
        missing: dict[int, str] = {}
        split_at: G.Pt | None = None
        for eid, c in ref.outline.corners():
            p = _tuple(c)
            i = min(range(len(nodes)), key=lambda k: G.dist(nodes[k], p))
            if G.dist(nodes[i], p) > CORNER_SNAP_MM:
                # A sharp corner goes to the nearest sharp node; a smooth one (e.g. the
                # sleeve-cap peak) to the nearest node.
                pool = sharp if ref_sharp.get(eid, True) else range(len(nodes))
                near = min(pool, key=lambda k: G.dist(nodes[k], p), default=None)
                if near is not None and G.dist(nodes[near], p) <= CORNER_SEARCH_MM:
                    i = near
                elif K.project(ring, p)[1] <= CORNER_SNAP_MM:
                    split_at = p
                    break
                else:
                    missing[len(chosen)] = (
                        f"piece {name}: corner at the start of {eid} not found "
                        f"(nearest node {G.dist(nodes[i], p):.1f} mm away)"
                    )
                    chosen.append(None)
                    continue
            chosen.append(i)
        if split_at is not None:
            ring, _ = _split_at(ring, split_at)
            continue
        found = _between_neighbours(chosen, sharp, len(ring), missing)
        k0 = found[0]
        order = [(i - k0) % len(ring) for i in found]
        if any(b <= a for a, b in zip(order, order[1:], strict=False)):
            raise IngestError(f"piece {name}: corners are out of order or merged")
        return ring, found
    raise IngestError(f"piece {name}: corners not found")


def _between_neighbours(
    chosen: list[int | None], sharp: list[int], n: int, missing: dict[int, str]
) -> list[int]:
    """Fill each unmatched corner (moved far by a hand edit) with the one sharp node strictly
    between its matched neighbours on the ring; raise if there is not exactly one."""
    known = [k for k, i in enumerate(chosen) if i is not None]
    if not known:
        raise IngestError(next(iter(missing.values())))
    out = list(chosen)
    for k, msg in missing.items():
        prev = next(
            chosen[j % len(chosen)]
            for j in range(k - 1, k - len(chosen), -1)
            if chosen[j % len(chosen)] is not None
        )
        nxt = next(
            chosen[j % len(chosen)]
            for j in range(k + 1, k + len(chosen))
            if chosen[j % len(chosen)] is not None
        )
        assert prev is not None and nxt is not None
        gap = (nxt - prev) % n
        between = [i for i in sharp if 0 < (i - prev) % n < gap and i not in chosen]
        if len(between) != 1:
            raise IngestError(msg)
        out[k] = between[0]
    return [i for i in out if i is not None]


def _edges(ring: list[K.Seg], name: str, ref: Piece | None) -> list[tuple[str, list[K.Seg]]]:
    if ref is not None:
        ring, starts = _corner_nodes(ring, ref, name)
        ids = ref.outline.edge_ids()
    else:
        starts = _sharp(ring) or [0]
        first = min(
            range(len(starts)),
            key=lambda k: (round(ring[starts[k]][0][0] + ring[starts[k]][0][1], 6), k),
        )
        starts = starts[first:] + starts[:first]
        ids = [f"{name.lower()}.e{i}" for i in range(len(starts))]
    n = len(ring)
    out = []
    for k, (eid, a) in enumerate(zip(ids, starts, strict=True)):
        b = starts[(k + 1) % len(starts)]
        span = (b - a) % n or n
        run = [ring[(a + m) % n] for m in range(span)]
        out.append((eid, _fit_run(run)))
    return out


def _runs(ring: list[K.Seg], start: G.Pt | None) -> list[K.Seg]:
    """Cut line: rotate to ``start`` (or the lowest-left node) and fit smooth runs."""
    nodes = [q[0] for q in ring]
    if start is None:
        k0 = min(range(len(nodes)), key=lambda k: (round(nodes[k][0] + nodes[k][1], 6), k))
    else:
        k0 = min(range(len(nodes)), key=lambda k: G.dist(nodes[k], start))
    ring = ring[k0:] + ring[:k0]
    cuts = sorted(set([0] + _sharp(ring)))
    out: list[K.Seg] = []
    for a, b in zip(cuts, cuts[1:] + [len(ring)], strict=True):
        out += _fit_run(ring[a:b])
    return out


def _model(q: K.Seg, edge_id: str | None) -> LineSeg | CubicSeg:
    if len(q) == 2:
        return LineSeg(start=_pt(q[0]), end=_pt(q[1]), edge_id=edge_id)
    return CubicSeg(start=_pt(q[0]), c1=_pt(q[1]), c2=_pt(q[2]), end=_pt(q[3]), edge_id=edge_id)


def _contour_of(edges: list[tuple[str | None, list[K.Seg]]]) -> Contour:
    flat = [(eid, q) for eid, chain in edges for q in chain]
    segs = []
    for i, (eid, q) in enumerate(flat):
        prev_end = flat[i - 1][1][-1]
        segs.append(_model((prev_end, *q[1:]), eid))  # type: ignore[arg-type]
    return Contour(segments=segs)


def _shape_path(s: _Shape) -> list[K.Seg]:
    return s.segs if s.segs is not None else G.lines_path(s.points, s.closed)


def _line_distance(a: list[G.Pt], b: list[G.Pt]) -> float:
    return statistics.fmean(min(G.dist(p, q) for q in b) for p in a)


def _build_piece(
    name: str, cut: _Shape, shapes: list[_Shape], ref: Piece | None, warnings: list[str]
) -> Piece:
    by_layer: dict[str, list[_Shape]] = defaultdict(list)
    for s in shapes:
        by_layer[s.layer].append(s)

    sews = [s for s in by_layer[L.SEW.value] if s.closed and s.kind == "poly"]
    if not sews:
        raise IngestError(f"piece {name}: no SEW contour")
    sew_shape = max(sews, key=lambda s: abs(G.signed_area(s.points)))
    edges = _edges(_clean_ring(_shape_path(sew_shape)), name, ref)
    outline = _contour_of([(e, q) for e, q in edges])
    sew_ring = outline.ring()

    ref_cut_start = _tuple(ref.cut_line.segments[0].start) if ref and ref.cut_line else None
    cut_line = _contour_of([(None, _runs(_clean_ring(_shape_path(cut)), ref_cut_start))])
    cut_ring = cut_line.ring()

    notches: list[Notch] = []
    for s in by_layer[L.NOTCH.value]:
        if s.closed or s.kind != "poly":
            continue
        a, b = s.points[0], s.points[-1]
        near_end = a if G.dist_point_ring(a, sew_ring) <= G.dist_point_ring(b, sew_ring) else b
        edge, (_, off, pos) = min(
            ((e, K.project(chain, near_end)) for e, chain in edges), key=lambda t: t[1][1]
        )
        if off > C.TOLERANCE_MM:
            warnings.append(
                f"piece {name}: notch on {edge} was {off:.3f} mm off the sewing line; snapped"
            )
        kind = NotchKind.SINGLE
        if ref and ref.notches:
            near = min(ref.notches, key=lambda n: G.dist(_tuple(n.position), pos))
            if G.dist(_tuple(near.position), pos) <= 5.0:
                kind = near.kind
        notches.append(
            Notch(
                position=_pt(pos),
                edge_id=edge,
                kind=kind,
                depth_mm=G.polyline_length(s.points),
            )
        )
    notches.sort(key=lambda n: (n.edge_id, n.position.x, n.position.y))

    segments = [
        (s.points[i], s.points[i + 1])
        for s in by_layer[L.GRAIN.value]
        if s.kind == "poly"
        for i in range(len(s.points) - 1)
    ]
    if not segments:
        raise IngestError(f"piece {name}: no grainline")
    ga, gb = max(segments, key=lambda seg: G.dist(*seg))
    if ref:
        rs, re_ = _tuple(ref.grainline.start), _tuple(ref.grainline.end)
        if G.dist(ga, rs) + G.dist(gb, re_) > G.dist(gb, rs) + G.dist(ga, re_):
            ga, gb = gb, ga
    elif ga[1] > gb[1]:
        ga, gb = gb, ga

    drills: list[G.Pt] = []
    for s in by_layer[L.DRILL.value]:
        if s.kind in ("point", "circle") or (s.kind == "poly" and s.closed):
            if s.kind in ("point", "circle"):
                c = s.points[0]
            else:
                bx0, by0, bx1, by1 = G.bbox(s.points)
                c = ((bx0 + bx1) / 2, (by0 + by1) / 2)
            if all(G.dist(c, d) > 0.5 for d in drills):
                drills.append(c)
    drills.sort()

    internals: list[InternalLine] = []
    for i, s in enumerate(x for x in by_layer[L.INTERNAL.value] if x.kind == "poly"):
        pts = s.points
        iname, ikind = f"internal{i + 1}", InternalKind.OTHER
        if ref and ref.internal_lines:
            best = min(
                ref.internal_lines,
                key=lambda r: _line_distance(pts, [_tuple(p) for p in r.line.points]),
            )
            iname, ikind = best.name, best.kind
            rp = [_tuple(p) for p in best.line.points]
            if not s.closed and G.dist(pts[0], rp[0]) > G.dist(pts[-1], rp[0]):
                pts = pts[::-1]
        line = Polyline(points=[_pt(p) for p in pts], closed=s.closed)
        internals.append(InternalLine(name=iname, kind=ikind, line=line))

    labels: list[Label] = []
    for s in by_layer[L.ANNOTATION.value]:
        if s.kind != "text" or not s.text:
            continue
        height = 5.0
        if ref:
            same = [lb for lb in ref.labels if lb.text == s.text]
            if same:
                height = same[0].height_mm
        labels.append(Label(text=s.text, position=_pt(s.points[0]), height_mm=height))

    mids = [
        ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for a, b in zip(sew_ring, sew_ring[1:] + sew_ring[:1], strict=True)
    ]
    measured_sa = statistics.median(G.dist_point_ring(m, cut_ring) for m in mids)

    return Piece(
        name=name,
        cut_count=ref.cut_count if ref else 1,
        mirrored=ref.mirrored if ref else False,
        fabric_role=ref.fabric_role if ref else Piece.model_fields["fabric_role"].default,
        outline=outline,
        cut_line=cut_line,
        seam_allowance_mm=ref.seam_allowance_mm if ref else round(measured_sa, 3),
        grainline=GrainLine(start=_pt(ga), end=_pt(gb)),
        notches=notches,
        drill_holes=[_pt(d) for d in drills],
        internal_lines=internals,
        labels=labels,
    )


# ---------------------------------------------------------------- entry point


ATTACH_MM = 25.0
PIECE_LAYERS = {L.CUT, L.SEW, L.GRAIN, L.NOTCH, L.DRILL, L.INTERNAL, L.ANNOTATION}


def recover(
    items: list[RawItem], info: SourceInfo, reference: PatternIR | None = None
) -> IngestResult:
    warnings = list(info.warnings)
    if info.contract_version is None:
        warnings.append("RTVC contract version missing")
    elif info.contract_version.split(".")[0] != C.CONTRACT_VERSION.split(".")[0]:
        raise IngestError(f"unsupported RTVC version {info.contract_version}")

    items = [it for it in items if it.points]
    if not items:
        raise IngestError("no geometry found")
    if info.y_down:
        flip: G.Affine = (1.0, 0.0, 0.0, -1.0, 0.0, 0.0)
        flipped = []
        for it in items:
            f = _with_points(it, [(x, -y) for x, y in it.points], it.closed)
            f.segs = G.apply_path(flip, it.segs) if it.segs is not None else None
            flipped.append(f)
        items = flipped

    x0, y0, x1, y1 = G.bbox(p for it in items for p in it.points)
    tol = 2e-5 * max(G.dist((x0, y0), (x1, y1)), 1e-9)

    unclassified = 0
    for it in items:
        it.layer = _classify(it)
        if it.layer is None:
            unclassified += 1
    if unclassified:
        warnings.append(f"{unclassified} element(s) UNCLASSIFIED (no layer name or palette color)")
    items = _chain([it for it in items if it.layer is not None], tol)

    cal, to_ir = _calibrate(items, info, warnings)
    mpu = cal.mm_per_unit

    def to_mm(p: G.Pt) -> G.Pt:
        return G.apply(to_ir, p)

    shapes = [
        _Shape(
            layer=it.layer or C.UNCLASSIFIED,
            piece=it.piece,
            kind=it.kind,
            points=[to_mm(p) for p in it.points],
            closed=it.closed,
            text=it.text,
            radius=it.radius * mpu if it.radius else None,
            segs=G.apply_path(to_ir, it.segs) if it.segs is not None else None,
        )
        for it in items
    ]
    design_id, id_source = _resolve_design_id(shapes, info, warnings)
    if reference is not None and reference.design_id != design_id:
        raise IngestError(f"reference is {reference.design_id}, file is {design_id}")

    cuts = [s for s in shapes if s.layer == L.CUT.value and s.closed and s.kind == "poly"]
    if not cuts:
        raise IngestError("no closed CUT contour found")
    cuts.sort(key=lambda s: -abs(G.signed_area(s.points)))

    names: list[str] = []
    for i, c in enumerate(cuts):
        name = c.piece
        if name is None and reference is not None:
            cc = G.centroid(c.points)
            name = min(
                (p for p in reference.pieces if p.cut_line),
                key=lambda p: G.dist(cc, G.centroid(_contour_ring(p.cut_line))),  # type: ignore[arg-type]
                default=None,
            )
            name = name.name if name else None
        if name is None or name in names:
            name = f"P{i + 1}"
        names.append(name)

    members: dict[str, list[_Shape]] = defaultdict(list)
    stray = attached = 0
    for s in shapes:
        if s.layer not in PIECE_LAYERS or any(s is c for c in cuts):
            continue
        owner = s.piece if s.piece in names else None
        if owner is None:
            anchor = G.centroid(s.points)
            owner = next(
                (
                    n
                    for n, c in zip(names, cuts, strict=True)
                    if G.point_in_polygon(anchor, c.points)
                ),
                None,
            )
        if owner is None:
            anchor = G.centroid(s.points)
            dist, near = min(
                (G.dist_point_ring(anchor, c.points), n) for n, c in zip(names, cuts, strict=True)
            )
            if dist <= ATTACH_MM:
                owner = near
                attached += 1
        if owner is None:
            stray += 1
            continue
        members[owner].append(s)
    if attached:
        warnings.append(
            f"{attached} element(s) just outside a CUT contour attached to the nearest piece"
        )
    if stray:
        warnings.append(f"{stray} element(s) outside every CUT contour were ignored")

    pieces = []
    for name, c in zip(names, cuts, strict=True):
        ref_piece = (
            next((p for p in reference.pieces if p.name == name), None) if reference else None
        )
        try:
            pieces.append(_build_piece(name, c, members[name], ref_piece, warnings))
        except ValidationError as e:
            raise IngestError(f"piece {name}: {e}") from e

    remap: dict[str, dict[tuple[str, int], int]] = {}
    if reference:
        for i, p in enumerate(pieces):
            ref_piece = next((q for q in reference.pieces if q.name == p.name), None)
            if ref_piece is not None:
                pieces[i], remap[p.name] = _anchor_nodes(
                    p, ref_piece, reference.grade_nodes(p.name)
                )
    edges = {(p.name, e) for p in pieces for e in p.outline.edge_ids()}
    seams: list[Seam] = []
    parameters: list[Parameter] = []
    if reference:
        seams = [
            s
            for s in reference.seams
            if (s.a.piece, s.a.edge_id) in edges and (s.b.piece, s.b.edge_id) in edges
        ]
        parameters = [
            p.model_copy(
                update={
                    "moves": [
                        m.model_copy(
                            update={"at": remap.get(m.piece, {}).get((m.edge_id, m.at), m.at)}
                        )
                        for m in p.moves
                    ]
                }
            )
            for p in reference.parameters
            if all((m.piece, m.edge_id) in edges for m in p.moves)
        ]
    girths: list[Girth] = []
    grading: Grading | None = None
    if reference:

        def at(piece: str, edge_id: str, k: int) -> int:
            return remap.get(piece, {}).get((edge_id, k), k)

        girths = [
            g.model_copy(
                update={
                    "refs": [
                        r.model_copy(update={"at": at(r.piece, r.edge_id, r.at)}) for r in g.refs
                    ]
                }
            )
            for g in reference.girths
            if all((r.piece, r.edge_id) in edges for r in g.refs)
        ]
        g0 = reference.grading
        if g0 is not None and all((m.piece, m.edge_id) in edges for s in g0.sizes for m in s.moves):
            grading = g0.model_copy(
                update={
                    "sizes": [
                        s.model_copy(
                            update={
                                "moves": [
                                    m.model_copy(update={"at": at(m.piece, m.edge_id, m.at)})
                                    for m in s.moves
                                ]
                            }
                        )
                        for s in g0.sizes
                    ]
                }
            )
        elif g0 is not None:
            warnings.append("the reference grade rules name edges this file lacks; not graded")
    try:
        ir = PatternIR(
            design_id=design_id,
            pieces=pieces,
            seams=seams,
            parameters=parameters,
            girths=girths,
            grading=grading,
            provenance=Provenance(source="reingested", source_file=info.file_name, calibration=cal),
        )
    except ValidationError as e:
        raise IngestError(str(e)) from e

    counts: dict[str, int] = defaultdict(int)
    for s in shapes:
        counts[s.layer] += 1
    report = IngestReport(design_id, id_source, cal, warnings, dict(counts))
    return IngestResult(ir, report)


NODE_JOINT_MM = 0.5


def _split_seg(seg: LineSeg | CubicSeg, q: K.Pt) -> list[LineSeg | CubicSeg]:
    pt = Point(x=q[0], y=q[1])
    if isinstance(seg, LineSeg):
        return [seg.model_copy(update={"end": pt}), seg.model_copy(update={"start": pt})]
    a, b = K.split(seg.pts(), K.cubic_t_near(seg.pts(), q))  # type: ignore[arg-type]
    mk = [Point(x=x, y=y) for x, y in (*a, *b[1:])]
    return [
        seg.model_copy(update={"start": mk[0], "c1": mk[1], "c2": mk[2], "end": pt}),
        seg.model_copy(update={"start": pt, "c1": mk[4], "c2": mk[5], "end": mk[6]}),
    ]


def _anchor_nodes(
    piece: Piece, ref: Piece, nodes: set[tuple[str, int]]
) -> tuple[Piece, dict[tuple[str, int], int]]:
    """Give the recovered outline a joint at every inner node of the draft (a reader may merge
    collinear lines); return the new segment index of each node."""
    wanted = sorted(
        (e, k)
        for e, k in nodes
        if k > 0 and e in piece.outline.edge_ids() and e in ref.outline.edge_ids()
    )
    segs = list(piece.outline.segments)
    for e, k in wanted:
        chain_ref = ref.outline.edge(e)
        if k >= len(chain_ref):
            continue
        q = (chain_ref[k].start.x, chain_ref[k].start.y)
        idx = [i for i, sg in enumerate(segs) if sg.edge_id == e]
        if any(math.dist((segs[i].start.x, segs[i].start.y), q) <= NODE_JOINT_MM for i in idx[1:]):
            continue
        best = min(idx, key=lambda i: K.project([segs[i].pts()], q)[1])
        _, _, on = K.project([segs[best].pts()], q)
        ends = ((segs[best].start.x, segs[best].start.y), (segs[best].end.x, segs[best].end.y))
        if min(math.dist(on, x) for x in ends) <= NODE_JOINT_MM:
            continue
        segs[best : best + 1] = _split_seg(segs[best], on)
    outline = piece.outline.model_copy(update={"segments": segs})
    out: dict[tuple[str, int], int] = {}
    for e, k in wanted:
        chain_ref = ref.outline.edge(e)
        if k >= len(chain_ref):
            continue
        q = (chain_ref[k].start.x, chain_ref[k].start.y)
        chain = outline.edge(e)
        out[(e, k)] = min(
            range(1, len(chain)),
            key=lambda j: math.dist((chain[j].start.x, chain[j].start.y), q),
            default=k,
        )
    return piece.model_copy(update={"outline": outline}), out


__all__ = [
    "ID_LAYER",
    "IngestError",
    "IngestReport",
    "IngestResult",
    "RawItem",
    "SourceInfo",
    "recover",
]
