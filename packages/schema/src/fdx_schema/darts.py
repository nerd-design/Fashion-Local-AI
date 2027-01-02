"""Darts whose mouth is on the sewing line (for example a side bust dart).

A dart is an ``InternalLine`` of kind ``dart`` with three points ``leg end, apex, leg end``.
Its mouth is the outline run between the two leg ends; both ends are segment joints of one
edge. The mouth is not sewn: seam lengths and notch distances are measured with the dart
closed, and the cut line gets the folded-dart peak (the dart is pressed toward the first leg
end in edge order).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import curves as C

if TYPE_CHECKING:
    from .patternir import Contour, InternalLine, Piece

Pt = tuple[float, float]
ON_OUTLINE_MM = 0.5


@dataclass(frozen=True)
class Mouth:
    name: str
    edge_id: str
    k0: int  # first mouth segment inside the edge
    k1: int  # one past the last mouth segment
    a: Pt  # leg end first in edge order (the dart is pressed toward it)
    b: Pt
    apex: Pt

    @property
    def legs(self) -> tuple[float, float]:
        return math.dist(self.apex, self.a), math.dist(self.apex, self.b)


def _xy(p) -> Pt:  # noqa: ANN001
    return (p.x, p.y)


def mouths(outline: Contour, internal_lines: list[InternalLine]) -> list[Mouth]:
    from .patternir import InternalKind

    out = []
    for il in internal_lines:
        pts = il.line.points
        if il.kind is not InternalKind.DART or len(pts) != 3:
            continue
        ends = (_xy(pts[0]), _xy(pts[2]))
        for e, chain in outline.edges():
            joints = [_xy(s.start) for s in chain] + [_xy(chain[-1].end)]
            hits = []
            for end in ends:
                k = min(range(len(joints)), key=lambda i: math.dist(joints[i], end))
                if math.dist(joints[k], end) <= ON_OUTLINE_MM:
                    hits.append(k)
            if len(hits) == 2 and hits[0] != hits[1]:
                k0, k1 = sorted(hits)
                first = ends[hits.index(k0)]
                second = ends[hits.index(k1)]
                out.append(Mouth(il.name, e, k0, k1, first, second, _xy(pts[1])))
                break
    return out


def mouth_segments(piece: Piece, edge_id: str) -> list[tuple[int, int]]:
    return [
        (m.k0, m.k1) for m in mouths(piece.outline, piece.internal_lines) if m.edge_id == edge_id
    ]


def closed_length(piece: Piece, edge_id: str) -> float:
    """Arc length of the edge with its darts closed."""
    chain = piece.outline.edge_pts(edge_id)
    total = C.edge_length(chain)
    return total - sum(C.edge_length(chain[k0:k1]) for k0, k1 in mouth_segments(piece, edge_id))


def closed_distance(piece: Piece, edge_id: str, s: float) -> float:
    """Arc distance ``s`` from the edge start, with the darts before it closed."""
    chain = piece.outline.edge_pts(edge_id)
    out = s
    for k0, k1 in mouth_segments(piece, edge_id):
        start = C.edge_length(chain[:k0])
        span = C.edge_length(chain[k0:k1])
        out -= min(max(s - start, 0.0), span)
    return out


def _line_x(p: Pt, u: Pt, q: Pt, v: Pt) -> Pt | None:
    """Intersection of lines ``p + t u`` and ``q + s v``."""
    den = u[0] * v[1] - u[1] * v[0]
    if abs(den) < 1e-12:
        return None
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
    return (p[0] + t * u[0], p[1] + t * u[1])


def _reflect(p: Pt, a: Pt, u: Pt) -> Pt:
    """Mirror ``p`` in the line ``a + t u``."""
    n = math.hypot(*u)
    ux, uy = u[0] / n, u[1] / n
    dx, dy = p[0] - a[0], p[1] - a[1]
    d = dx * ux + dy * uy
    return (2 * (a[0] + d * ux) - p[0], 2 * (a[1] + d * uy) - p[1])


def _sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


@dataclass(frozen=True)
class Cap:
    q1: Pt  # cut line meets the first leg (extended)
    peak: Pt
    q2: Pt
    mouth: Mouth

    def zone(self) -> list[Pt]:
        return [self.mouth.a, self.q1, self.peak, self.q2, self.mouth.b, self.mouth.apex]


def _cap(m: Mouth, before: tuple[Pt, Pt], after: tuple[Pt, Pt]) -> Cap | None:
    """``before`` / ``after``: cut-line segments next to the mouth (as point pairs)."""
    leg1, leg2 = _sub(m.a, m.apex), _sub(m.b, m.apex)
    q1 = _line_x(before[0], _sub(before[1], before[0]), m.apex, leg1)
    q2 = _line_x(after[0], _sub(after[1], after[0]), m.apex, leg2)
    if q1 is None or q2 is None:
        return None
    # Closed and pressed toward leg 1, the allowance line continues straight; unfolded, the part
    # on the dart is that line mirrored in leg 1, up to the dart's centre line.
    far = _reflect(before[0], m.apex, leg1)
    mid = ((m.a[0] + m.b[0]) / 2, (m.a[1] + m.b[1]) / 2)
    peak = _line_x(q1, _sub(far, q1), m.apex, _sub(mid, m.apex))
    if peak is None:
        return None
    return Cap(q1, peak, q2, m)


def caps(outline: Contour, internal_lines: list[InternalLine], sa: float) -> list[Cap]:
    return _with_caps(outline, internal_lines, sa, need_cut=False)[1]


def cut_line(outline: Contour, sa: float, internal_lines: list[InternalLine]) -> Contour:
    """Sewing line offset by ``sa``, with a folded-dart peak at every dart mouth."""
    cut = _with_caps(outline, internal_lines, sa)[0]
    assert cut is not None
    return cut


def _with_caps(  # noqa: ANN202
    outline: Contour, internal_lines: list[InternalLine], sa: float, need_cut: bool = True
):
    from .patternir import Contour, LineSeg, Point

    ms = mouths(outline, internal_lines)
    if not ms or sa <= 0:
        return (outline.offset(sa) if need_cut else None), []
    cut = outline.offset(sa)
    start: dict[str, int] = {}
    i = 0
    for e, chain in outline.edges():
        start[e] = i
        i += len(chain)
    segs = list(cut.segments)
    n = len(segs)
    found: list[tuple[int, int, Cap]] = []
    for m in ms:
        i0, i1 = start[m.edge_id] + m.k0, start[m.edge_id] + m.k1
        before, after = segs[(i0 - 1) % n], segs[i1 % n]
        cap = _cap(m, (_xy(before.start), _xy(before.end)), (_xy(after.start), _xy(after.end)))
        if cap is not None:
            found.append((i0, i1, cap))
    for i0, i1, cap in sorted(found, key=lambda f: -f[0]):
        p = [Point(x=x, y=y) for x, y in (cap.q1, cap.peak, cap.q2)]
        b, a = segs[(i0 - 1) % n], segs[i1 % n]
        segs[(i0 - 1) % n] = b.model_copy(update={"end": p[0]})
        segs[i1 % n] = a.model_copy(update={"start": p[2]})
        segs[i0:i1] = [LineSeg(start=p[0], end=p[1]), LineSeg(start=p[1], end=p[2])]
    return Contour(segments=segs), [c for _, _, c in found]
