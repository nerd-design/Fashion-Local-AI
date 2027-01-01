"""Small 2D helpers. Points are ``(x, y)`` tuples; affines are ``(a, b, c, d, e, f)`` as in SVG."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from fdx_schema import curves as K

Pt = tuple[float, float]
Affine = tuple[float, float, float, float, float, float]

IDENTITY: Affine = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def compose(outer: Affine, inner: Affine) -> Affine:
    """Affine that applies ``inner`` first, then ``outer``."""
    a1, b1, c1, d1, e1, f1 = outer
    a2, b2, c2, d2, e2, f2 = inner
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def apply(m: Affine, p: Pt) -> Pt:
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


def dist(p: Pt, q: Pt) -> float:
    return math.hypot(p[0] - q[0], p[1] - q[1])


def bbox(points: Iterable[Pt]) -> tuple[float, float, float, float]:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def signed_area(ring: Sequence[Pt]) -> float:
    s = 0.0
    for i, p in enumerate(ring):
        q = ring[(i + 1) % len(ring)]
        s += p[0] * q[1] - q[0] * p[1]
    return s / 2


def centroid(points: Sequence[Pt]) -> Pt:
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def point_in_polygon(p: Pt, ring: Sequence[Pt]) -> bool:
    x, y = p
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def dist_point_segment(p: Pt, a: Pt, b: Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    if ll == 0:
        return dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    return dist(p, (a[0] + t * dx, a[1] + t * dy))


def closest_point_segment(p: Pt, a: Pt, b: Pt) -> Pt:
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    return (a[0] + t * dx, a[1] + t * dy)


def dist_point_ring(p: Pt, ring: Sequence[Pt]) -> float:
    return min(dist_point_segment(p, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring)))


def polyline_length(points: Sequence[Pt]) -> float:
    return sum(dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def dedupe(points: Sequence[Pt], tol: float) -> list[Pt]:
    out: list[Pt] = []
    for p in points:
        if not out or dist(out[-1], p) > tol:
            out.append(p)
    return out


def open_ring(points: Sequence[Pt], tol: float) -> list[Pt]:
    """Closed ring without the repeated closing point."""
    pts = dedupe(points, tol)
    if len(pts) > 1 and dist(pts[0], pts[-1]) <= tol:
        pts = pts[:-1]
    return pts


def simplify_collinear(ring: Sequence[Pt], rel_tol: float = 1e-7) -> list[Pt]:
    """Drop ring vertices that lie on the straight line between their neighbours."""
    pts = list(ring)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            span = dist(a, c)
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if span > 0 and abs(cross) / span <= rel_tol * span:
                dot = (b[0] - a[0]) * (c[0] - a[0]) + (b[1] - a[1]) * (c[1] - a[1])
                if 0 <= dot <= span * span:
                    del pts[i]
                    changed = True
                    break
    return pts


def chain_polylines(lines: list[list[Pt]], tol: float) -> tuple[list[list[Pt]], list[list[Pt]]]:
    """Join loose polylines end-to-end. Returns ``(closed_rings, open_polylines)``.

    Longest pieces are chained first and, at a junction, the longest candidate wins, so a short
    tick touching a corner does not hijack the outline it touches.
    """
    pool = sorted((list(pl) for pl in lines if len(pl) >= 2), key=polyline_length, reverse=True)
    closed: list[list[Pt]] = []
    opened: list[list[Pt]] = []
    while pool:
        cur = pool.pop(0)
        while dist(cur[0], cur[-1]) > tol:
            best: tuple[float, int, list[Pt]] | None = None
            for i, other in enumerate(pool):
                if dist(cur[-1], other[0]) <= tol:
                    joined = cur + other[1:]
                elif dist(cur[-1], other[-1]) <= tol:
                    joined = cur + other[-2::-1]
                elif dist(cur[0], other[-1]) <= tol:
                    joined = other[:-1] + cur
                elif dist(cur[0], other[0]) <= tol:
                    joined = other[:0:-1] + cur
                else:
                    continue
                length = polyline_length(other)
                if best is None or length > best[0]:
                    best = (length, i, joined)
            if best is None:
                break
            pool.pop(best[1])
            cur = best[2]
        if len(cur) > 2 and dist(cur[0], cur[-1]) <= tol:
            closed.append(cur[:-1])
        else:
            opened.append(cur)
    return closed, opened


def offset_ring(ring: Sequence[Pt], distance: float) -> list[Pt]:
    """Outward mitre offset of a closed polygon; vertex ``i`` of the result belongs to ring
    vertex ``i``."""
    n = len(ring)
    sign = 1.0 if signed_area(ring) > 0 else -1.0
    lines = []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        length = math.hypot(ex, ey)
        nx, ny = sign * ey / length, -sign * ex / length
        lines.append(((a[0] + nx * distance, a[1] + ny * distance), (ex, ey), (nx, ny)))
    out = []
    for i in range(n):
        (p, d, nrm), (q, e, _) = lines[i - 1], lines[i]
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-12 * math.hypot(*d) * math.hypot(*e):
            out.append((ring[i][0] + nrm[0] * distance, ring[i][1] + nrm[1] * distance))
            continue
        t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
        out.append((p[0] + t * d[0], p[1] + t * d[1]))
    return out


def reverse_path(segs: Sequence[K.Seg]) -> list[K.Seg]:
    return [tuple(reversed(s)) for s in reversed(segs)]  # type: ignore[misc]


def path_length(segs: Sequence[K.Seg]) -> float:
    return sum(dist(s[0], s[-1]) for s in segs)


def chain_paths(
    paths: list[list[K.Seg]], tol: float
) -> tuple[list[list[K.Seg]], list[list[K.Seg]]]:
    """Like :func:`chain_polylines` for chains of line and cubic segments. Joined ends snap to
    one point. Returns ``(closed_paths, open_paths)``."""
    pool = sorted((list(p) for p in paths if p), key=path_length, reverse=True)
    closed: list[list[K.Seg]] = []
    opened: list[list[K.Seg]] = []

    def snap(seg: K.Seg, start: Pt | None = None, end: Pt | None = None) -> K.Seg:
        pts = list(seg)
        if start is not None:
            pts[0] = start
        if end is not None:
            pts[-1] = end
        return tuple(pts)  # type: ignore[return-value]

    while pool:
        cur = pool.pop(0)
        while dist(cur[0][0], cur[-1][-1]) > tol:
            best: tuple[float, int, list[K.Seg]] | None = None
            for i, other in enumerate(pool):
                if dist(cur[-1][-1], other[0][0]) <= tol:
                    nxt = other
                elif dist(cur[-1][-1], other[-1][-1]) <= tol:
                    nxt = reverse_path(other)
                else:
                    nxt = None
                if nxt is not None:
                    joined = cur + [snap(nxt[0], start=cur[-1][-1])] + nxt[1:]
                else:
                    if dist(cur[0][0], other[-1][-1]) <= tol:
                        prv = other
                    elif dist(cur[0][0], other[0][0]) <= tol:
                        prv = reverse_path(other)
                    else:
                        continue
                    joined = prv[:-1] + [snap(prv[-1], end=cur[0][0])] + cur
                length = path_length(other)
                if best is None or length > best[0]:
                    best = (length, i, joined)
            if best is None:
                break
            pool.pop(best[1])
            cur = best[2]
        if dist(cur[0][0], cur[-1][-1]) <= tol and (len(cur) > 2 or any(len(s) == 4 for s in cur)):
            cur[-1] = snap(cur[-1], end=cur[0][0])
            closed.append(cur)
        else:
            opened.append(cur)
    return closed, opened


def lines_path(points: Sequence[Pt], closed: bool) -> list[K.Seg]:
    pts = list(points)
    if closed and len(pts) > 1 and dist(pts[0], pts[-1]) > 0:
        pts.append(pts[0])
    return [(a, b) for a, b in zip(pts, pts[1:], strict=False) if dist(a, b) > 0]


def apply_path(m: Affine, segs: Sequence[K.Seg]) -> list[K.Seg]:
    return [tuple(apply(m, p) for p in s) for s in segs]  # type: ignore[misc]
