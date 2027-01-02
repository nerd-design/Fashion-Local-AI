"""Curve maths shared by every package: arc length, point at distance, projection,
adaptive flattening, cubic fit and offset. Pure Python, millimetres.

An *edge* is a chain of consecutive segments (lines and cubic Béziers) with one edge_id.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

type Pt = tuple[float, float]
type Cubic = tuple[Pt, Pt, Pt, Pt]
type Seg = tuple[Pt, Pt] | Cubic

FLATTEN_TOLERANCE_MM = 0.05
LENGTH_TOLERANCE_MM = 1e-6

# 5-point Gauss-Legendre nodes and weights on [-1, 1]
_GL = (
    (0.0, 0.5688888888888889),
    (-0.5384693101056831, 0.47862867049936647),
    (0.5384693101056831, 0.47862867049936647),
    (-0.906179845938664, 0.23692688505618908),
    (0.906179845938664, 0.23692688505618908),
)


def _sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def _dist(a: Pt, b: Pt) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def bezier(c: Cubic, t: float) -> Pt:
    u = 1.0 - t
    a, b, cc, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
    return (
        a * c[0][0] + b * c[1][0] + cc * c[2][0] + d * c[3][0],
        a * c[0][1] + b * c[1][1] + cc * c[2][1] + d * c[3][1],
    )


def bezier_d(c: Cubic, t: float) -> Pt:
    u = 1.0 - t
    a, b, cc = 3 * u * u, 6 * u * t, 3 * t * t
    return (
        a * (c[1][0] - c[0][0]) + b * (c[2][0] - c[1][0]) + cc * (c[3][0] - c[2][0]),
        a * (c[1][1] - c[0][1]) + b * (c[2][1] - c[1][1]) + cc * (c[3][1] - c[2][1]),
    )


def split(c: Cubic, t: float) -> tuple[Cubic, Cubic]:
    def lerp(p: Pt, q: Pt) -> Pt:
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)

    ab, bc, cd = lerp(c[0], c[1]), lerp(c[1], c[2]), lerp(c[2], c[3])
    abc, bcd = lerp(ab, bc), lerp(bc, cd)
    m = lerp(abc, bcd)
    return (c[0], ab, abc, m), (m, bcd, cd, c[3])


def _gl(c: Cubic, t0: float, t1: float) -> float:
    h = (t1 - t0) / 2
    total = 0.0
    for x, w in _GL:
        dx, dy = bezier_d(c, t0 + h * (x + 1))
        total += w * math.hypot(dx, dy)
    return total * h


def cubic_length(c: Cubic, t0: float = 0.0, t1: float = 1.0, depth: int = 0) -> float:
    whole = _gl(c, t0, t1)
    m = (t0 + t1) / 2
    halves = _gl(c, t0, m) + _gl(c, m, t1)
    if abs(whole - halves) < LENGTH_TOLERANCE_MM or depth > 20:
        return halves
    return cubic_length(c, t0, m, depth + 1) + cubic_length(c, m, t1, depth + 1)


def seg_length(s: Seg) -> float:
    return _dist(s[0], s[1]) if len(s) == 2 else cubic_length(s)  # type: ignore[arg-type]


def edge_length(segs: Sequence[Seg]) -> float:
    return sum(seg_length(s) for s in segs)


def _cubic_t_at(c: Cubic, s: float) -> float:
    total = cubic_length(c)
    if s <= 0:
        return 0.0
    if s >= total:
        return 1.0
    lo, hi, t = 0.0, 1.0, s / total
    for _ in range(50):
        f = cubic_length(c, 0.0, t) - s
        if abs(f) < 1e-7:
            break
        if f > 0:
            hi = t
        else:
            lo = t
        dx, dy = bezier_d(c, t)
        speed = math.hypot(dx, dy)
        nt = t - f / speed if speed > 1e-12 else (lo + hi) / 2
        t = nt if lo < nt < hi else (lo + hi) / 2
    return t


def point_at(segs: Sequence[Seg], s: float) -> Pt:
    """Point at arc distance ``s`` from the edge start (clamped to the edge)."""
    for seg in segs:
        n = seg_length(seg)
        if s <= n or seg is segs[-1]:
            if len(seg) == 2:
                a, b = seg[0], seg[1]
                f = min(max(s / n, 0.0), 1.0) if n > 0 else 0.0
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            return bezier(seg, _cubic_t_at(seg, s))  # type: ignore[arg-type]
        s -= n
    raise ValueError("empty edge")


def _project_line(a: Pt, b: Pt, p: Pt) -> tuple[float, Pt]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n2 = dx * dx + dy * dy
    t = 0.0 if n2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n2))
    return t, (a[0] + t * dx, a[1] + t * dy)


def _project_cubic(c: Cubic, p: Pt) -> float:
    n = 32
    best = min(range(n + 1), key=lambda i: _dist(bezier(c, i / n), p)) / n
    lo, hi = max(0.0, best - 1 / n), min(1.0, best + 1 / n)
    for _ in range(60):
        a, b = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if _dist(bezier(c, a), p) < _dist(bezier(c, b), p):
            hi = b
        else:
            lo = a
    return (lo + hi) / 2


def distance(segs: Sequence[Seg], p: Pt, near: float = math.inf) -> float:
    """Distance from ``p`` to the edge (no arc length: fast). Segments whose control box is
    farther than ``near`` are skipped."""
    best = math.inf
    for seg in segs:
        xs, ys = [q[0] for q in seg], [q[1] for q in seg]
        lim = min(best, near)
        if (
            p[0] < min(xs) - lim
            or p[0] > max(xs) + lim
            or p[1] < min(ys) - lim
            or p[1] > max(ys) + lim
        ):
            continue
        if len(seg) == 2:
            d = _dist(p, _project_line(seg[0], seg[1], p)[1])
        else:
            d = _dist(p, bezier(seg, _project_cubic(seg, p)))  # type: ignore[arg-type]
        best = min(best, d)
    return best


def project(segs: Sequence[Seg], p: Pt) -> tuple[float, float, Pt]:
    """Closest point on the edge: ``(arc distance from start, distance to p, point)``."""
    best: tuple[float, float, Pt] | None = None
    offset = 0.0
    for seg in segs:
        if len(seg) == 2:
            t, q = _project_line(seg[0], seg[1], p)
            along = offset + t * _dist(seg[0], seg[1])
        else:
            t = _project_cubic(seg, p)  # type: ignore[arg-type]
            q = bezier(seg, t)  # type: ignore[arg-type]
            along = offset + cubic_length(seg, 0.0, t)  # type: ignore[arg-type]
        d = _dist(p, q)
        if best is None or d < best[1]:
            best = (along, d, q)
        offset += seg_length(seg)
    if best is None:
        raise ValueError("empty edge")
    return best


def _flat_enough(c: Cubic, tol: float) -> bool:
    a, d = c[0], c[3]
    dx, dy = d[0] - a[0], d[1] - a[1]
    n = math.hypot(dx, dy)
    for q in (c[1], c[2]):
        off = _dist(q, a) if n < 1e-12 else abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) / n
        if off * 0.75 > tol:
            return False
    return True


def flatten_cubic(c: Cubic, tol: float = FLATTEN_TOLERANCE_MM, depth: int = 0) -> list[Pt]:
    """Points after the start, ending at the cubic end; chord error <= ``tol``."""
    if depth >= 16 or _flat_enough(c, tol):
        return [c[3]]
    a, b = split(c, 0.5)
    return flatten_cubic(a, tol, depth + 1) + flatten_cubic(b, tol, depth + 1)


def flatten(segs: Sequence[Seg], tol: float = FLATTEN_TOLERANCE_MM) -> list[Pt]:
    """Polyline from the first start to the last end."""
    if not segs:
        return []
    pts: list[Pt] = [segs[0][0]]
    for seg in segs:
        pts += [seg[1]] if len(seg) == 2 else flatten_cubic(seg, tol)  # type: ignore[arg-type]
    return pts


def _flatten_together(cs: Sequence[Cubic], tol: float, depth: int = 0) -> list[list[Pt]]:
    if depth >= 16 or all(_flat_enough(c, tol) for c in cs):
        return [[c[3]] for c in cs]
    halves = [split(c, 0.5) for c in cs]
    a = _flatten_together([h[0] for h in halves], tol, depth + 1)
    b = _flatten_together([h[1] for h in halves], tol, depth + 1)
    return [x + y for x, y in zip(a, b, strict=True)]


def flatten_shared(
    shapes: Sequence[Sequence[Seg]], tol: float = FLATTEN_TOLERANCE_MM
) -> tuple[list[list[Pt]], list[int]]:
    """One polyline per shape at the same curve parameters, so vertex ``i`` matches in every
    shape: a cubic is split until it is flat in all of them. The shapes must have the same
    segment kinds. Also returns the vertex index of each segment start and of the last end."""
    if not shapes or not shapes[0]:
        return [[] for _ in shapes], []
    kinds = [len(s) for s in shapes[0]]
    if any([len(s) for s in shape] != kinds for shape in shapes):
        raise ValueError("the shapes have different segments")
    out: list[list[Pt]] = [[shape[0][0]] for shape in shapes]
    joints = [0]
    for k in range(len(kinds)):
        group = [shape[k] for shape in shapes]
        parts = (
            [[g[1]] for g in group] if kinds[k] == 2 else _flatten_together(group, tol)  # type: ignore[arg-type]
        )
        for o, part in zip(out, parts, strict=True):
            o += part
        joints.append(len(out[0]) - 1)
    return out, joints


def similarity(a0: Pt, b0: Pt, a1: Pt, b1: Pt):
    """Map that takes segment a0→b0 onto a1→b1 (rotation, uniform scale, translation)."""
    v0, v1 = _sub(b0, a0), _sub(b1, a1)
    n0 = v0[0] ** 2 + v0[1] ** 2
    if n0 < 1e-18:
        t = _sub(a1, a0)
        return lambda p: (p[0] + t[0], p[1] + t[1])
    cr = (v1[0] * v0[0] + v1[1] * v0[1]) / n0
    sr = (v1[1] * v0[0] - v1[0] * v0[1]) / n0

    def f(p: Pt) -> Pt:
        x, y = p[0] - a0[0], p[1] - a0[1]
        return (a1[0] + cr * x - sr * y, a1[1] + sr * x + cr * y)

    return f


# ---- cubic fit (Schneider, "An algorithm for automatically fitting digitized curves") ----


def _norm(v: Pt) -> Pt:
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def _chord_params(pts: Sequence[Pt]) -> list[float]:
    u = [0.0]
    for i in range(1, len(pts)):
        u.append(u[-1] + _dist(pts[i], pts[i - 1]))
    total = u[-1] or 1.0
    return [x / total for x in u]


def _fit_one(pts: Sequence[Pt], u: Sequence[float], t1: Pt, t2: Pt) -> Cubic:
    p0, p3 = pts[0], pts[-1]
    c00 = c01 = c11 = x0 = x1 = 0.0
    for p, t in zip(pts, u, strict=True):
        s = 1 - t
        b0, b1, b2, b3 = s**3, 3 * s * s * t, 3 * s * t * t, t**3
        a1 = (t1[0] * b1, t1[1] * b1)
        a2 = (t2[0] * b2, t2[1] * b2)
        c00 += a1[0] * a1[0] + a1[1] * a1[1]
        c01 += a1[0] * a2[0] + a1[1] * a2[1]
        c11 += a2[0] * a2[0] + a2[1] * a2[1]
        tx = p[0] - (p0[0] * (b0 + b1) + p3[0] * (b2 + b3))
        ty = p[1] - (p0[1] * (b0 + b1) + p3[1] * (b2 + b3))
        x0 += a1[0] * tx + a1[1] * ty
        x1 += a2[0] * tx + a2[1] * ty
    det = c00 * c11 - c01 * c01
    seg = _dist(p0, p3)
    if abs(det) > 1e-12:
        al, ar = (x0 * c11 - c01 * x1) / det, (c00 * x1 - c01 * x0) / det
    else:
        al = ar = seg / 3
    if al < 1e-6 * seg or ar < 1e-6 * seg:
        al = ar = seg / 3
    return (
        p0,
        (p0[0] + t1[0] * al, p0[1] + t1[1] * al),
        (p3[0] + t2[0] * ar, p3[1] + t2[1] * ar),
        p3,
    )


def _max_error(c: Cubic, pts: Sequence[Pt], u: Sequence[float]) -> tuple[float, int]:
    worst, at = 0.0, len(pts) // 2
    for i, (p, t) in enumerate(zip(pts, u, strict=True)):
        d = _dist(bezier(c, t), p)
        if d > worst:
            worst, at = d, i
    return worst, at


def _reparam(c: Cubic, pts: Sequence[Pt], u: Sequence[float]) -> list[float]:
    out = []
    for p, t in zip(pts, u, strict=True):
        q = bezier(c, t)
        d1 = bezier_d(c, t)
        s = 1 - t
        d2 = (
            6 * s * (c[2][0] - 2 * c[1][0] + c[0][0]) + 6 * t * (c[3][0] - 2 * c[2][0] + c[1][0]),
            6 * s * (c[2][1] - 2 * c[1][1] + c[0][1]) + 6 * t * (c[3][1] - 2 * c[2][1] + c[1][1]),
        )
        num = (q[0] - p[0]) * d1[0] + (q[1] - p[1]) * d1[1]
        den = d1[0] ** 2 + d1[1] ** 2 + (q[0] - p[0]) * d2[0] + (q[1] - p[1]) * d2[1]
        out.append(min(1.0, max(0.0, t - num / den)) if abs(den) > 1e-12 else t)
    return out


def fit_cubics(
    pts: Sequence[Pt],
    tol: float = FLATTEN_TOLERANCE_MM,
    t1: Pt | None = None,
    t2: Pt | None = None,
) -> list[Cubic]:
    """Fit a smooth chain of cubics through ``pts`` (max deviation <= ``tol`` at the points).

    ``t1``/``t2`` are the unit tangents at the start (pointing forward) and at the end (pointing
    backward); by default they come from the end points.
    """
    pts = [p for i, p in enumerate(pts) if i == 0 or _dist(p, pts[i - 1]) > 1e-9]
    if len(pts) < 2:
        raise ValueError("need two distinct points")
    t1 = t1 or _norm(_sub(pts[1], pts[0]))
    t2 = t2 or _norm(_sub(pts[-2], pts[-1]))
    if len(pts) == 2:
        d = _dist(pts[0], pts[1]) / 3
        a, b = pts
        return [(a, (a[0] + t1[0] * d, a[1] + t1[1] * d), (b[0] + t2[0] * d, b[1] + t2[1] * d), b)]
    u = _chord_params(pts)
    c = _fit_one(pts, u, t1, t2)
    err, at = _max_error(c, pts, u)
    if err <= tol:
        return [c]
    if err <= tol * 16:
        for _ in range(8):
            u = _reparam(c, pts, u)
            c = _fit_one(pts, u, t1, t2)
            err, at = _max_error(c, pts, u)
            if err <= tol:
                return [c]
    at = min(max(at, 1), len(pts) - 2)
    tc = _norm(_sub(pts[at - 1], pts[at + 1]))
    left = fit_cubics(pts[: at + 1], tol, t1, tc)
    right = fit_cubics(pts[at:], tol, (-tc[0], -tc[1]), t2)
    return left + right


def offset_cubic(c: Cubic, d: float, tol: float = FLATTEN_TOLERANCE_MM) -> list[Cubic]:
    """Offset of a cubic by ``d`` to its left (positive) as a chain of cubics."""
    n = 24
    pts: list[Pt] = []
    for i in range(n + 1):
        t = i / n
        p, v = bezier(c, t), _norm(bezier_d(c, t))
        if v == (0.0, 0.0):
            v = _norm(_sub(c[3], c[0]))
        pts.append((p[0] - v[1] * d, p[1] + v[0] * d))
    t1 = _norm(bezier_d(c, 0.0)) if _norm(bezier_d(c, 0.0)) != (0.0, 0.0) else None
    e = _norm(bezier_d(c, 1.0))
    t2 = (-e[0], -e[1]) if e != (0.0, 0.0) else None
    out = fit_cubics(pts, tol / 2, t1, t2)
    worst = max(
        abs(_dist(q, project_cubic_point(c, q)) - abs(d))
        for k in out
        for q in (bezier(k, 0.25), bezier(k, 0.5), bezier(k, 0.75))
    )
    if worst > tol and _dist(c[0], c[3]) > 1.0:
        a, b = split(c, 0.5)
        return offset_cubic(a, d, tol) + offset_cubic(b, d, tol)
    return out


def cubic_t_near(c: Cubic, p: Pt) -> float:
    """Curve parameter of the cubic point nearest ``p``."""
    return _project_cubic(c, p)


def project_cubic_point(c: Cubic, p: Pt) -> Pt:
    return bezier(c, _project_cubic(c, p))


def tangent_in(s: Seg) -> Pt:
    """Unit direction at the segment start."""
    if len(s) == 2:
        return _norm(_sub(s[1], s[0]))
    for q in (s[1], s[2], s[3]):  # type: ignore[misc]
        v = _norm(_sub(q, s[0]))
        if v != (0.0, 0.0):
            return v
    return (0.0, 0.0)


def tangent_out(s: Seg) -> Pt:
    """Unit direction at the segment end."""
    if len(s) == 2:
        return _norm(_sub(s[1], s[0]))
    for q in (s[2], s[1], s[0]):  # type: ignore[misc]
        v = _norm(_sub(s[3], q))  # type: ignore[misc]
        if v != (0.0, 0.0):
            return v
    return (0.0, 0.0)


# ---- closed contour offset ----


def signed_area(ring: Sequence[Pt]) -> float:
    return 0.5 * sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, list(ring[1:]) + [ring[0]], strict=True)
    )


def _line_hit(p: Pt, d: Pt, q: Pt, e: Pt) -> float | None:
    """``t`` where ``p + t*d`` meets the line ``q + s*e``."""
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-12:
        return None
    return ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den


def _seg_hits(a: Sequence[Seg], b: Sequence[Seg]) -> tuple[Pt, int, int] | None:
    """First crossing of two open chains (flattened): point, segment index in ``a`` and ``b``."""
    best: tuple[float, Pt, int, int] | None = None
    for i, sa in enumerate(a):
        pa = flatten([sa], FLATTEN_TOLERANCE_MM / 10)
        for j, sb in enumerate(b):
            pb = flatten([sb], FLATTEN_TOLERANCE_MM / 10)
            for k in range(len(pa) - 1):
                for m in range(len(pb) - 1):
                    d = _sub(pa[k + 1], pa[k])
                    e = _sub(pb[m + 1], pb[m])
                    t = _line_hit(pa[k], d, pb[m], e)
                    if t is None or not 0 <= t <= 1:
                        continue
                    x = (pa[k][0] + t * d[0], pa[k][1] + t * d[1])
                    u = _line_hit(pb[m], e, pa[k], d)
                    if u is None or not 0 <= u <= 1:
                        continue
                    score = -(i + (k + t) / len(pa))
                    if best is None or score < best[0]:
                        best = (score, x, i, j)
    return None if best is None else (best[1], best[2], best[3])


def _trim_end(s: Seg, x: Pt) -> Seg:
    if len(s) == 2:
        return (s[0], x)
    t = _project_cubic(s, x)
    left, _ = split(s, t)
    return (left[0], left[1], left[2], x)


def _trim_start(s: Seg, x: Pt) -> Seg:
    if len(s) == 2:
        return (x, s[1])
    t = _project_cubic(s, x)
    _, right = split(s, t)
    return (x, right[1], right[2], right[3])


def offset_contour(segs: Sequence[Seg], d: float, tol: float = FLATTEN_TOLERANCE_MM) -> list[Seg]:
    """Outward offset of a closed chain of lines and cubics with mitre corners."""
    side = -1.0 if signed_area(flatten(segs, tol)[:-1]) > 0 else 1.0
    parts: list[list[Seg]] = []
    for s in segs:
        if len(s) == 2:
            v = _norm(_sub(s[1], s[0]))
            o = (-v[1] * d * side, v[0] * d * side)
            parts.append([((s[0][0] + o[0], s[0][1] + o[1]), (s[1][0] + o[0], s[1][1] + o[1]))])
        else:
            parts.append(list(offset_cubic(s, d * side, tol)))
    n = len(parts)
    for i in range(n):
        a, b = parts[i], parts[(i + 1) % n]
        p, q = a[-1][-1], b[0][0]
        if _dist(p, q) < 1e-9:
            continue
        tp, tq = tangent_out(a[-1]), tangent_in(b[0])
        cross = tp[0] * tq[1] - tp[1] * tq[0]
        turn_out = cross * -side > 0
        if abs(cross) < 1e-9 or turn_out:
            t = _line_hit(p, tp, q, tq)
            if t is None or t < 0:
                x = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
            else:
                x = (p[0] + t * tp[0], p[1] + t * tp[1])
            if len(a[-1]) == 2:
                a[-1] = (a[-1][0], x)
            elif _dist(p, x) > 1e-9:
                a.append((p, x))
            if len(b[0]) == 2:
                b[0] = (x, b[0][1])
            elif _dist(q, x) > 1e-9:
                b.insert(0, (x, q))
        else:
            hit = _seg_hits(a, b)
            if hit is None:
                x = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                a.append((p, x))
                b.insert(0, (x, q))
                continue
            x, ia, ib = hit
            del a[ia + 1 :]
            a[ia] = _trim_end(a[ia], x)
            del b[:ib]
            b[0] = _trim_start(b[0], x)
    return [s for part in parts for s in part if _dist(s[0], s[-1]) > 1e-9 or len(s) == 4]
