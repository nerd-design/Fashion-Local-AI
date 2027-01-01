"""Deviation metrics between two PatternIRs (original vs recovered), in millimetres."""

from __future__ import annotations

import statistics
from typing import Any

import shapely
from fdx_schema import Contour, PatternIR, Piece
from fdx_schema import curves as K
from shapely.geometry import LinearRing, LineString

from . import geom as G

DENSIFY = 0.05


def _ring(c: Contour) -> list[G.Pt]:
    return c.ring(0.005)


def _hd(a: Any, b: Any) -> float:
    return float(shapely.hausdorff_distance(a, b, densify=DENSIFY))


def _bbox_wh(ring: list[G.Pt]) -> tuple[float, float]:
    x0, y0, x1, y1 = G.bbox(ring)
    return x1 - x0, y1 - y0


def _perimeter(c: Contour) -> float:
    return K.edge_length([s.pts() for s in c.segments])


def _seam_allowance(p: Piece) -> float:
    sew = _ring(p.outline)
    cut = _ring(p.cut_line) if p.cut_line else sew
    mids = [
        ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(sew, sew[1:] + sew[:1], strict=True)
    ]
    return statistics.median(G.dist_point_ring(m, cut) for m in mids)


def _match_points(a: list[G.Pt], b: list[G.Pt]) -> float:
    if not a and not b:
        return 0.0
    if len(a) != len(b):
        return float("inf")
    return max(min(G.dist(p, q) for q in b) for p in a)


def compare_piece(a: Piece, b: Piece) -> tuple[dict[str, float], list[str]]:
    problems: list[str] = []
    sa, sb = _ring(a.outline), _ring(b.outline)
    m: dict[str, float] = {}
    m["outline_hausdorff"] = _hd(LinearRing(sa), LinearRing(sb))
    if a.cut_line and b.cut_line:
        m["cut_hausdorff"] = _hd(LinearRing(_ring(a.cut_line)), LinearRing(_ring(b.cut_line)))
    (wa, ha), (wb, hb) = _bbox_wh(sa), _bbox_wh(sb)
    m["bbox_width_diff"] = abs(wa - wb)
    m["bbox_height_diff"] = abs(ha - hb)
    m["perimeter_diff"] = abs(_perimeter(a.outline) - _perimeter(b.outline))
    ca, cb = dict(a.outline.corners()), dict(b.outline.corners())
    m["corner_max"] = max(
        (G.dist((p.x, p.y), (cb[e].x, cb[e].y)) for e, p in ca.items() if e in cb), default=0.0
    )
    m["edge_max"] = max(
        (
            _hd(
                LineString(K.flatten(a.outline.edge_pts(e), 0.005)),
                LineString(K.flatten(b.outline.edge_pts(e), 0.005)),
            )
            for e in ca
            if e in cb
        ),
        default=0.0,
    )
    la = {e: K.edge_length(a.outline.edge_pts(e)) for e in ca}
    m["edge_length_diff"] = max(
        (abs(la[e] - K.edge_length(b.outline.edge_pts(e))) for e in ca if e in cb), default=0.0
    )
    m["seam_allowance_diff"] = abs(_seam_allowance(a) - _seam_allowance(b))

    na = [(n.position.x, n.position.y) for n in a.notches]
    nb = [(n.position.x, n.position.y) for n in b.notches]
    m["notch_max"] = _match_points(na, nb)
    if len(na) != len(nb):
        problems.append(f"{a.name}: {len(na)} notches vs {len(nb)}")
    edges_a = sorted(n.edge_id for n in a.notches)
    edges_b = sorted(n.edge_id for n in b.notches)
    if edges_a != edges_b:
        problems.append(f"{a.name}: notch edges differ {edges_a} vs {edges_b}")

    def key(n: Any) -> tuple[str, float, float]:
        return (n.edge_id, round(n.position.x, 1), round(n.position.y, 1))

    pairs = zip(sorted(a.notches, key=key), sorted(b.notches, key=key), strict=False)
    m["notch_depth_max"] = max((abs(x.depth_mm - y.depth_mm) for x, y in pairs), default=0.0)

    da = [(p.x, p.y) for p in a.drill_holes]
    db = [(p.x, p.y) for p in b.drill_holes]
    m["drill_max"] = _match_points(da, db)
    if len(da) != len(db):
        problems.append(f"{a.name}: {len(da)} drill holes vs {len(db)}")

    ga = [(a.grainline.start.x, a.grainline.start.y), (a.grainline.end.x, a.grainline.end.y)]
    gb = [(b.grainline.start.x, b.grainline.start.y), (b.grainline.end.x, b.grainline.end.y)]
    m["grain_max"] = max(G.dist(ga[0], gb[0]), G.dist(ga[1], gb[1]))

    worst = 0.0
    for il in a.internal_lines:
        other = next((x for x in b.internal_lines if x.name == il.name), None)
        if other is None:
            problems.append(f"{a.name}: internal line {il.name!r} missing")
            continue
        la = LineString([(p.x, p.y) for p in il.line.points])
        lb = LineString([(p.x, p.y) for p in other.line.points])
        worst = max(worst, _hd(la, lb))
    m["internal_max"] = worst
    if len(a.internal_lines) != len(b.internal_lines):
        problems.append(f"{a.name}: internal line count differs")

    if a.outline.edge_ids() != b.outline.edge_ids():
        problems.append(
            f"{a.name}: edge ids differ {a.outline.edge_ids()} vs {b.outline.edge_ids()}"
        )
    return m, problems


def compare_ir(a: PatternIR, b: PatternIR) -> dict[str, Any]:
    pieces: dict[str, dict[str, float]] = {}
    problems: list[str] = []
    if a.design_id != b.design_id:
        problems.append(f"design_id {a.design_id} vs {b.design_id}")
    names_b = {p.name for p in b.pieces}
    for pa in a.pieces:
        if pa.name not in names_b:
            problems.append(f"piece {pa.name} missing")
            continue
        metrics, probs = compare_piece(pa, b.piece(pa.name))
        pieces[pa.name] = metrics
        problems += probs
    if len(a.pieces) != len(b.pieces):
        problems.append(f"{len(a.pieces)} pieces vs {len(b.pieces)}")
    max_dev = max((v for m in pieces.values() for v in m.values()), default=float("inf"))
    return {"max_dev_mm": max_dev, "pieces": pieces, "problems": problems}
