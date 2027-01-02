"""Reshape a pattern from new parameter values.

1. Each parameter moves sewing-line corners linearly: ``(new - old) * (dx, dy)`` per corner.
2. Notches keep their relative position along their edge, so matched seams stay matched.
3. Interior marks (drill holes, darts, labels) follow the corners by mean value coordinates
   over the original sewing line (exact for any affine change of the piece).
   Each edge (lines or curves) follows its two corners by a similarity transform. The grainline
   moves with its midpoint but keeps its direction and length (straight of grain).
4. The cut line is rebuilt as the new sewing line offset by the seam allowance (curves too).
5. The result must not add validation errors; otherwise ``ReshapeError``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence

from fdx_schema import Contour, CubicSeg, LineSeg, PatternIR, Piece, Point
from fdx_schema import curves as K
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


def _reshape_piece(piece: Piece, moved: Mapping[str, Pt]) -> Piece:
    """Corners move by ``moved[edge_id]``; each edge follows its two corners by a similarity
    transform, so curves keep their shape and notches keep their relative position."""
    edges = piece.outline.edges()
    n = len(edges)
    old = [_xy(segs[0].start) for _, segs in edges]
    disp = [moved.get(e, (0.0, 0.0)) for e, _ in edges]
    new = [(p[0] + d[0], p[1] + d[1]) for p, d in zip(old, disp, strict=True)]
    short = min(math.dist(a, b) for a, b in zip(new, new[1:] + new[:1], strict=True))
    maps = {
        e: K.similarity(old[i], old[(i + 1) % n], new[i], new[(i + 1) % n])
        for i, (e, _) in enumerate(edges)
    }
    segs: list[LineSeg | CubicSeg] = []
    dense_old: list[Pt] = []
    dense_new: list[Pt] = []
    for i, (e, chain) in enumerate(edges):
        f = maps[e]
        for k, sg in enumerate(chain):
            a = _pt(new[i]) if k == 0 else segs[-1].end
            b = _pt(new[(i + 1) % n]) if k == len(chain) - 1 else _pt(f(_xy(sg.end)))
            segs.append(_map_seg(sg, f, a, b))
        pts = K.flatten([sg.pts() for sg in chain])[:-1]
        dense_old += pts
        dense_new += [f(q) for q in pts]
    if short < MIN_EDGE_MM or _area(dense_new) * _area(dense_old) <= 0:
        raise ReshapeError(
            f"{piece.name}: reshape collapses the sewing line or turns it inside out"
        )
    f = mean_value_map(
        dense_old, [(b[0] - a[0], b[1] - a[1]) for a, b in zip(dense_old, dense_new, strict=True)]
    )
    outline = Contour(segments=segs)
    cut_line = outline.offset(piece.seam_allowance_mm) if piece.cut_line is not None else None

    def notch_pos(edge_id: str, p: Point) -> Point:
        return _pt(maps[edge_id](_xy(p)))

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
            "drill_holes": [_pt(f(_xy(d))) for d in piece.drill_holes],
            "internal_lines": [
                il.model_copy(
                    update={
                        "line": il.line.model_copy(
                            update={
                                "points": [_pt(f(_xy(q))) for q in il.line.points],
                            }
                        )
                    }
                )
                for il in piece.internal_lines
            ],
            "labels": [
                lb.model_copy(update={"position": _pt(f(_xy(lb.position)))}) for lb in piece.labels
            ],
        }
    )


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

    disp: dict[str, dict[str, Pt]] = {}
    for name, v in values.items():
        p = known[name]
        delta = v - p.value
        for m in p.moves:
            d = disp.setdefault(m.piece, {}).get(m.edge_id, (0.0, 0.0))
            disp[m.piece][m.edge_id] = (d[0] + delta * m.dx, d[1] + delta * m.dy)

    pieces = []
    for piece in ir.pieces:
        moved = disp.get(piece.name)
        if not moved or all(d == (0.0, 0.0) for d in moved.values()):
            pieces.append(piece)
            continue
        pieces.append(_reshape_piece(piece, moved))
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
