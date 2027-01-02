"""Design edits (test-only): changes a designer could make by hand that break a seam.

Unlike damage scenarios (file bytes), edits change the pattern itself; Stage 2 must catch them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fdx_schema import Contour, CubicSeg, LineSeg, PatternIR, Point
from fdx_schema import curves as K
from fdx_schema import darts as D

Edit = Callable[[PatternIR], PatternIR]
SHIFT_MM = 5.0


def _replace_piece(ir: PatternIR, name: str, fn: Callable[[dict[str, Any]], None]) -> PatternIR:
    data = ir.model_dump(mode="json")
    fn(next(p for p in data["pieces"] if p["name"] == name))
    return PatternIR.model_validate(data)


def _walk_points(node: Any, fn: Callable[[dict[str, Any]], None]) -> None:
    if isinstance(node, dict):
        if set(node) == {"x", "y"}:
            fn(node)
            return
        for v in node.values():
            _walk_points(v, fn)
    elif isinstance(node, list):
        for v in node:
            _walk_points(v, fn)


def _lengthen_back(ir: PatternIR) -> PatternIR:
    """V1: move everything from the BACK underarm up (armhole, shoulder, their notches) 5 mm
    higher, lengthening the side seam only."""
    side = next(s for s in ir.piece("BACK").outline.segments if s.edge_id == "back.side")
    top = max(side.start.y, side.end.y)

    def move(pt: dict[str, Any]) -> None:
        if pt["y"] >= top - 1e-6:
            pt["y"] += SHIFT_MM

    return _replace_piece(ir, "BACK", lambda p: _walk_points(p, move))


def _drop_back_side_notch(ir: PatternIR) -> PatternIR:
    """V2: delete the upper BACK side notch."""

    def drop(p: dict[str, Any]) -> None:
        side = [n for n in p["notches"] if n["edge_id"] == "back.side"]
        p["notches"].remove(max(side, key=lambda n: n["position"]["y"]))

    return _replace_piece(ir, "BACK", drop)


def _move_front_side_notch(ir: PatternIR) -> PatternIR:
    """V3: slide the upper FRONT side notch 5 mm along the seam."""

    def move(p: dict[str, Any]) -> None:
        side = [n for n in p["notches"] if n["edge_id"] == "front.side"]
        max(side, key=lambda n: n["position"]["y"])["position"]["y"] += SHIFT_MM

    return _replace_piece(ir, "FRONT", move)


DEEPEN_MM = 8.0
NOTCH_SLIDE_MM = 4.0


def _model(q: K.Seg, edge_id: str) -> LineSeg | CubicSeg:
    pts = [Point(x=x, y=y) for x, y in q]
    if len(pts) == 2:
        return LineSeg(start=pts[0], end=pts[1], edge_id=edge_id)
    return CubicSeg(start=pts[0], c1=pts[1], c2=pts[2], end=pts[3], edge_id=edge_id)


def _redraw_edge(
    ir: PatternIR, piece: str, edge_id: str, fn: Callable[[list[K.Seg]], list[K.Seg]]
) -> PatternIR:
    """Replace one edge's segments; its notches stay at the same arc distance (the designer
    moves them with the curve) and the cut line is redrawn."""
    p = ir.piece(piece)
    old = p.outline.edge_pts(edge_id)
    new = fn(old)
    segs = []
    for e, chain in p.outline.edges():
        segs += [_model(q, e) for q in new] if e == edge_id else chain
    outline = Contour(segments=segs)
    notches = []
    for n in p.notches:
        if n.edge_id == edge_id:
            s = K.project(old, (n.position.x, n.position.y))[0]
            x, y = K.point_at(new, s)
            n = n.model_copy(update={"position": Point(x=x, y=y)})
        notches.append(n)
    cut = D.cut_line(outline, p.seam_allowance_mm, p.internal_lines) if p.cut_line else None
    piece_new = p.model_copy(update={"outline": outline, "cut_line": cut, "notches": notches})
    pieces = [piece_new if q.name == piece else q for q in ir.pieces]
    return PatternIR.model_validate(ir.model_copy(update={"pieces": pieces}).model_dump())


def _move_joint(chain: list[K.Seg], k: int, d: K.Pt) -> list[K.Seg]:
    """Move the node between cubic ``k`` and ``k + 1`` with both its handles (stays smooth)."""
    out = [list(q) for q in chain]

    def mv(p: K.Pt) -> K.Pt:
        return (p[0] + d[0], p[1] + d[1])

    out[k][2], out[k][3] = mv(out[k][2]), mv(out[k][3])
    out[k + 1][0], out[k + 1][1] = mv(out[k + 1][0]), mv(out[k + 1][1])
    return [tuple(q) for q in out]  # type: ignore[misc]


def _deepen_front_armhole(ir: PatternIR) -> PatternIR:
    """V4: scoop the FRONT armhole 8 mm deeper (toward centre front): the armhole gets longer,
    so the sleeve cap no longer has its planned ease."""
    return _redraw_edge(
        ir, "FRONT", "front.armhole", lambda c: _move_joint(c, 0, (-DEEPEN_MM, 0.0))
    )


def _slide_cap_notch(ir: PatternIR) -> PatternIR:
    """V5: slide the front sleeve-cap notch 4 mm along the curve."""
    p = ir.piece("SLEEVE")
    edge = p.outline.edge_pts("sleeve.cap_front")

    def move(data: dict[str, Any]) -> None:
        n = next(n for n in data["notches"] if n["edge_id"] == "sleeve.cap_front")
        s = K.project(edge, (n["position"]["x"], n["position"]["y"]))[0]
        n["position"]["x"], n["position"]["y"] = K.point_at(edge, s + NOTCH_SLIDE_MM)

    return _replace_piece(ir, "SLEEVE", move)


def _reshape_cap_same_length(ir: PatternIR) -> PatternIR:
    """V6: make the back sleeve cap fuller (its middle node moves out) and shorten the underarm
    handle so the cap keeps its length: a valid edit that must finalize."""

    def redraw(chain: list[K.Seg]) -> list[K.Seg]:
        want = K.edge_length(chain)
        moved = _move_joint(chain, 0, (6.0, 4.0))
        a = moved[0]

        def with_handle(f: float) -> list[K.Seg]:
            c1 = (a[0][0] + f * (a[1][0] - a[0][0]), a[0][1] + f * (a[1][1] - a[0][1]))
            return [(a[0], c1, a[2], a[3]), *moved[1:]]  # type: ignore[misc]

        lo, hi = 0.05, 3.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if K.edge_length(with_handle(mid)) < want else (lo, mid)
        return with_handle((lo + hi) / 2)

    return _redraw_edge(ir, "SLEEVE", "sleeve.cap_back", redraw)


NECK_SHIFT_MM = 6.0
DART_POINT_SHIFT_MM = 10.0


def _move_corner(ir: PatternIR, piece: str, edge_id: str, d: K.Pt) -> PatternIR:
    """Move the corner where ``edge_id`` starts by ``d``, with the curve handles next to it
    (the rest of each curve keeps its shape); the cut line is redrawn."""
    p = ir.piece(piece)
    segs = list(p.outline.segments)
    i = next(k for k, s in enumerate(segs) if s.edge_id == edge_id)
    prev = segs[i - 1]

    def mv(q: Point) -> Point:
        return Point(x=q.x + d[0], y=q.y + d[1])

    up: dict[str, Point] = {"end": mv(prev.end)}
    if isinstance(prev, CubicSeg):
        up["c2"] = mv(prev.c2)
    segs[i - 1] = prev.model_copy(update=up)
    cur = segs[i]
    up = {"start": mv(cur.start)}
    if isinstance(cur, CubicSeg):
        up["c1"] = mv(cur.c1)
    segs[i] = cur.model_copy(update=up)
    outline = Contour(segments=segs)
    cut = D.cut_line(outline, p.seam_allowance_mm, p.internal_lines) if p.cut_line else None
    new = p.model_copy(update={"outline": outline, "cut_line": cut})
    pieces = [new if q.name == piece else q for q in ir.pieces]
    return PatternIR.model_validate(ir.model_copy(update={"pieces": pieces}).model_dump())


def _narrow_front_shoulder(ir: PatternIR) -> PatternIR:
    """V7: slide the FRONT neck point 6 mm along the shoulder (the BACK is not changed): the
    shoulder seam no longer matches."""
    top = ir.piece("FRONT").outline.edge("front.top")
    a, b = top[0].start, top[-1].end
    n = ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5
    d = ((a.x - b.x) / n * NECK_SHIFT_MM, (a.y - b.y) / n * NECK_SHIFT_MM)
    return _move_corner(ir, "FRONT", "front.neck", d)


def _neck_past_bust(ir: PatternIR) -> PatternIR:
    """V8: drop the centre-front neck point to the bust dart's height (a V far too deep)."""
    p = ir.piece("FRONT")
    apex = D.mouths(p.outline, p.internal_lines)[0].apex
    neck = p.outline.edge("front.cf")[0].start
    return _move_corner(ir, "FRONT", "front.cf", (0.0, apex[1] - neck.y))


def _uneven_dart(ir: PatternIR) -> PatternIR:
    """V9: move the bust dart point 10 mm up: its legs are no longer the same length."""

    def move(p: dict[str, Any]) -> None:
        dart = next(il for il in p["internal_lines"] if il["name"] == "bust_dart")
        dart["line"]["points"][1]["y"] += DART_POINT_SHIFT_MM

    return _replace_piece(ir, "FRONT", move)


EDITS: dict[str, Edit] = {
    "V1": _lengthen_back,
    "V2": _drop_back_side_notch,
    "V3": _move_front_side_notch,
    "V4": _deepen_front_armhole,
    "V5": _slide_cap_notch,
    "V6": _reshape_cap_same_length,
    "V7": _narrow_front_shoulder,
    "V8": _neck_past_bust,
    "V9": _uneven_dart,
}
