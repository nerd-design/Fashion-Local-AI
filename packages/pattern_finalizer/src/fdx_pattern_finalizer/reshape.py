"""Reshape a pattern from new parameter values.

1. Each parameter moves sewing-line corners linearly: ``(new - old) * (dx, dy)`` per corner.
2. Notches keep their relative position along their edge, so matched seams stay matched.
3. Interior marks (drill holes, darts, labels) follow the corners by mean value coordinates
   over the original sewing line (exact for any affine change of the piece).
   Each run between two nodes (corners, or inner points that a parameter moves) follows them by
   a similarity transform. A dart with its mouth on the outline moves rigidly with the mouth.
   The grainline moves with its midpoint but keeps its direction (straight of grain).
4. The cut line is rebuilt as the new sewing line offset by the seam allowance (curves too),
   with the folded-dart peak at dart mouths.
5. The result must not add validation errors; otherwise ``ReshapeError``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence

from fdx_schema import Contour, CubicSeg, InternalLine, LineSeg, PatternIR, Piece, Point
from fdx_schema import curves as K
from fdx_schema import darts as D
from fdx_schema.patternir import Node
from pydantic import ValidationError

from .validate import Issue, errors, validate

Pt = tuple[float, float]
ON_EDGE_MM = 1e-9
MIN_EDGE_MM = 1.0


class ReshapeError(ValueError):
    def __init__(self, message: str, issues: Sequence[Issue] = ()) -> None:
        super().__init__(message)
        self.issues = list(issues)


def _area(ring: Sequence[Pt]) -> float:
    return 0.5 * sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, list(ring[1:]) + [ring[0]], strict=True)
    )


def _project(p: Pt, a: Pt, b: Pt) -> tuple[float, float]:
    """``(t, distance)`` of ``p`` to segment ``a-b``."""
    ex, ey = b[0] - a[0], b[1] - a[1]
    n2 = ex * ex + ey * ey
    t = 0.0 if n2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ex + (p[1] - a[1]) * ey) / n2))
    return t, math.dist(p, (a[0] + t * ex, a[1] + t * ey))


def _lerp(a: Pt, b: Pt, t: float) -> Pt:
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def mean_value_map(ring: Sequence[Pt], disp: Sequence[Pt]) -> Callable[[Pt], Pt]:
    """Point map that moves ring vertex ``i`` by ``disp[i]`` and interpolates everything else."""
    n = len(ring)

    def f(p: Pt) -> Pt:
        for i in range(n):
            t, d = _project(p, ring[i], ring[(i + 1) % n])
            if d < ON_EDGE_MM:
                dx, dy = _lerp(disp[i], disp[(i + 1) % n], t)
                return (p[0] + dx, p[1] + dy)
        r = [(v[0] - p[0], v[1] - p[1]) for v in ring]
        lengths = [math.hypot(*v) for v in r]
        half_tan = []
        for i in range(n):
            a, b = r[i], r[(i + 1) % n]
            angle = math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1])
            half_tan.append(math.tan(angle / 2))
        w = [(half_tan[i - 1] + half_tan[i]) / lengths[i] for i in range(n)]
        total = sum(w)
        dx = sum(wi * d[0] for wi, d in zip(w, disp, strict=True)) / total
        dy = sum(wi * d[1] for wi, d in zip(w, disp, strict=True)) / total
        return (p[0] + dx, p[1] + dy)

    return f


def _pt(p: Pt) -> Point:
    return Point(x=p[0], y=p[1])


def _xy(p: Point) -> Pt:
    return (p.x, p.y)


def _map_seg(s: LineSeg | CubicSeg, f: Callable[[Pt], Pt], a: Point, b: Point):
    if isinstance(s, CubicSeg):
        return s.model_copy(
            update={"start": a, "end": b, "c1": _pt(f(_xy(s.c1))), "c2": _pt(f(_xy(s.c2)))}
        )
    return s.model_copy(update={"start": a, "end": b})


def _reshape_piece(
    piece: Piece,
    moved: Mapping[Node, Pt],
    nodes: set[Node],
    dart_points: Mapping[str, Pt] | None = None,
) -> Piece:
    """Nodes move by ``moved[(edge_id, at)]``; each run of the outline between two nodes follows
    them by a similarity transform, so curves keep their shape and notches keep their relative
    position. Darts with a mouth on the outline move rigidly with their mouth, unless
    ``dart_points`` moves the dart point (grading): then the legs end on the moved mouth and the
    point, and marks in the dart, move by that offset."""
    dart_points = dart_points or {}
    edges = piece.outline.edges()
    flat = [(e, k, sg) for e, chain in edges for k, sg in enumerate(chain)]
    cuts = [i for i, (e, k, _) in enumerate(flat) if (e, k) in nodes]
    if cuts[0] != 0:
        raise ReshapeError(f"{piece.name}: the outline does not start at a corner")
    old = [_xy(flat[i][2].start) for i in cuts]
    disp = [moved.get((flat[i][0], flat[i][1]), (0.0, 0.0)) for i in cuts]
    new = [(p[0] + d[0], p[1] + d[1]) for p, d in zip(old, disp, strict=True)]
    n = len(cuts)
    short = min(math.dist(a, b) for a, b in zip(new, new[1:] + new[:1], strict=True))
    segs: list[LineSeg | CubicSeg] = []
    dense_old: list[Pt] = []
    dense_new: list[Pt] = []
    run_maps: list[tuple[str, list[K.Seg], Callable[[Pt], Pt]]] = []
    for r in range(n):
        lo, hi = cuts[r], cuts[r + 1] if r + 1 < n else len(flat)
        f = K.similarity(old[r], old[(r + 1) % n], new[r], new[(r + 1) % n])
        run = flat[lo:hi]
        for j, (_, _, sg) in enumerate(run):
            a = _pt(new[r]) if j == 0 else segs[-1].end
            b = _pt(new[(r + 1) % n]) if j == len(run) - 1 else _pt(f(_xy(sg.end)))
            segs.append(_map_seg(sg, f, a, b))
        pts = K.flatten([sg.pts() for _, _, sg in run])[:-1]
        dense_old += pts
        dense_new += [f(q) for q in pts]
        run_maps.append((run[0][0], [sg.pts() for _, _, sg in run], f))
    if short < MIN_EDGE_MM or _area(dense_new) * _area(dense_old) <= 0:
        raise ReshapeError(
            f"{piece.name}: reshape collapses the sewing line or turns it inside out"
        )
    f = mean_value_map(
        dense_old, [(b[0] - a[0], b[1] - a[1]) for a, b in zip(dense_old, dense_new, strict=True)]
    )
    outline = Contour(segments=segs)

    def notch_pos(edge_id: str, p: Point) -> Point:
        q = _xy(p)
        runs = [(K.project(chain, q)[1], g) for e, chain, g in run_maps if e == edge_id]
        return _pt(min(runs, key=lambda r: r[0])[1](q)) if runs else _pt(f(q))

    rigid: dict[str, Pt] = {}
    for m in D.mouths(piece.outline, piece.internal_lines):
        a2, b2 = f(m.a), f(m.b)
        rigid[m.name] = dart_points.get(m.name) or (
            (a2[0] - m.a[0] + b2[0] - m.b[0]) / 2,
            (a2[1] - m.a[1] + b2[1] - m.b[1]) / 2,
        )

    def in_dart(q: Pt) -> Pt | None:
        for m in D.mouths(piece.outline, piece.internal_lines):
            tri = [m.a, m.apex, m.b]
            if math.dist(q, m.apex) <= 20.0 or _inside(q, tri):
                return rigid[m.name]
        return None

    def move_mark(q: Pt) -> Pt:
        d = in_dart(q)
        return (q[0] + d[0], q[1] + d[1]) if d else f(q)

    def move_line(il: InternalLine) -> InternalLine:
        d = rigid.get(il.name)
        pts = [_xy(q) for q in il.line.points]
        if il.name in dart_points and d:  # legs end on the moved mouth
            moved_pts = [f(pts[0]), (pts[1][0] + d[0], pts[1][1] + d[1]), f(pts[2])]
        elif d:
            moved_pts = [(q[0] + d[0], q[1] + d[1]) for q in pts]
        else:
            moved_pts = [f(q) for q in pts]
        return il.model_copy(
            update={"line": il.line.model_copy(update={"points": [_pt(q) for q in moved_pts]})}
        )

    internal = [move_line(il) for il in piece.internal_lines]
    cut_line = (
        D.cut_line(outline, piece.seam_allowance_mm, internal)
        if piece.cut_line is not None
        else None
    )

    # The grainline keeps its direction; its length follows the piece (a shorter sleeve gets a
    # shorter grainline, so it stays inside).
    g = piece.grainline
    s0, e0 = _xy(g.start), _xy(g.end)
    mid = f(((s0[0] + e0[0]) / 2, (s0[1] + e0[1]) / 2))
    length0 = math.dist(s0, e0)
    scale = math.dist(f(s0), f(e0)) / length0 if length0 > 0 else 1.0
    half = ((e0[0] - s0[0]) / 2 * scale, (e0[1] - s0[1]) / 2 * scale)
    grain = ((mid[0] - half[0], mid[1] - half[1]), (mid[0] + half[0], mid[1] + half[1]))
    return piece.model_copy(
        update={
            "outline": outline,
            "cut_line": cut_line,
            "grainline": g.model_copy(update={"start": _pt(grain[0]), "end": _pt(grain[1])}),
            "notches": [
                nt.model_copy(update={"position": notch_pos(nt.edge_id, nt.position)})
                for nt in piece.notches
            ],
            "drill_holes": [_pt(move_mark(_xy(d))) for d in piece.drill_holes],
            "internal_lines": internal,
            "labels": [
                lb.model_copy(update={"position": _pt(f(_xy(lb.position)))}) for lb in piece.labels
            ],
        }
    )


def _inside(p: Pt, tri: Sequence[Pt]) -> bool:
    def cross(a: Pt, b: Pt) -> float:
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    c = [cross(tri[i], tri[(i + 1) % 3]) for i in range(3)]
    return all(x >= 0 for x in c) or all(x <= 0 for x in c)


def _key(i: Issue) -> tuple[str, str | None, str | None, str | None]:
    return (i.code, i.piece, i.edge, i.seam)


def apply_parameters(ir: PatternIR, values: Mapping[str, float]) -> PatternIR:
    """New PatternIR with the given parameter values and the geometry reshaped to match."""
    known = {p.name: p for p in ir.parameters}
    if unknown := sorted(set(values) - set(known)):
        raise ReshapeError(f"unknown parameters {unknown}; known: {sorted(known)}")
    for name, v in values.items():
        p = known[name]
        if not p.min <= v <= p.max:
            raise ReshapeError(f"{name} = {v} is outside its safe range [{p.min}, {p.max}]")

    disp: dict[str, dict[Node, Pt]] = {}
    for name, v in values.items():
        p = known[name]
        delta = v - p.value
        for m in p.moves:
            d = disp.setdefault(m.piece, {}).get((m.edge_id, m.at), (0.0, 0.0))
            disp[m.piece][(m.edge_id, m.at)] = (d[0] + delta * m.dx, d[1] + delta * m.dy)

    pieces = []
    for piece in ir.pieces:
        moved = disp.get(piece.name)
        if not moved or all(d == (0.0, 0.0) for d in moved.values()):
            pieces.append(piece)
            continue
        pieces.append(_reshape_piece(piece, moved, ir.nodes(piece.name)))
    params = [
        p.model_copy(update={"value": values[p.name]}) if p.name in values else p
        for p in ir.parameters
    ]
    try:
        out = PatternIR.model_validate(
            ir.model_copy(update={"pieces": pieces, "parameters": params}).model_dump()
        )
    except ValidationError as e:
        raise ReshapeError(f"reshape makes an invalid pattern: {e}") from e
    before = {_key(i) for i in errors(validate(ir))}
    if new := [i for i in errors(validate(out)) if _key(i) not in before]:
        raise ReshapeError("reshape breaks the pattern: " + "; ".join(i.message for i in new), new)
    return out
