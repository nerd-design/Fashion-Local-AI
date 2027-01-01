"""Stage 2 production validation. Errors stop ``finalize``; warnings go to the report."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any, Literal

import numpy as np
import shapely
from fdx_schema import CubicSeg, PatternIR, Piece, Seam
from fdx_schema import curves as K
from fdx_schema import rtvc as C
from shapely.geometry import Point, Polygon

NOTCH_MATCH_TOL_MM = 1.0
AAMA_NAME_RE = re.compile(r"^[A-Z0-9_]{1,31}$")

Level = Literal["error", "warning"]
Pt = tuple[float, float]


@dataclass(frozen=True)
class Issue:
    level: Level
    code: str
    message: str
    piece: str | None = None
    edge: str | None = None
    seam: str | None = None
    measured: float | None = None
    expected: float | None = None

    def __str__(self) -> str:
        return f"{self.level}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def errors(issues: Iterable[Issue]) -> list[Issue]:
    return [i for i in issues if i.level == "error"]


def _notch_distances(piece: Piece, edge: list[K.Seg], edge_id: str) -> list[float]:
    return sorted(
        K.project(edge, (n.position.x, n.position.y))[0]
        for n in piece.notches
        if n.edge_id == edge_id
    )


def _allowance_dev(p: Piece, sew: Polygon, cut: Polygon) -> float:
    """How far the cut line is from "sewing line + allowance": every sewing-line point is
    ``sa`` from the cut line, and no cut-line point is nearer than ``sa`` or farther, except in
    the mitre zone of a corner."""
    sa = p.seam_allowance_mm
    sew_pts = shapely.points(shapely.get_coordinates(shapely.segmentize(sew.exterior, 0.5)))
    cut_pts = shapely.points(shapely.get_coordinates(shapely.segmentize(cut.exterior, 0.5)))
    dev = float(np.max(np.abs(shapely.distance(sew_pts, cut.exterior) - sa)))
    d_sew = shapely.distance(cut_pts, sew.exterior)
    corners = shapely.multipoints([(q.x, q.y) for _, q in p.outline.corners()])
    in_mitre = shapely.distance(cut_pts, corners) - d_sew < 1e-3
    near = np.maximum(sa - d_sew, 0.0)
    far = np.where(in_mitre, 0.0, np.maximum(d_sew - sa, 0.0))
    return max(dev, float(np.max(near)), float(np.max(far)))


def _seam_name(s: Seam) -> str:
    return f"{s.a.edge_id}<->{s.b.edge_id}"


def _check_seam(ir: PatternIR, s: Seam) -> list[Issue]:
    """Edges of two counter-clockwise pieces run in opposite directions when sewn:
    the start of ``a`` meets the end of ``b``. Ease on ``b`` is spread evenly along the seam,
    so a notch at ``d`` on ``a`` matches the notch at ``d * len(b) / len(a)`` on ``b``."""
    name = _seam_name(s)
    pa, pb = ir.piece(s.a.piece), ir.piece(s.b.piece)
    ea, eb = pa.outline.edge_pts(s.a.edge_id), pb.outline.edge_pts(s.b.edge_id)
    la, lb = K.edge_length(ea), K.edge_length(eb)
    out: list[Issue] = []
    if abs(lb - la - s.ease_mm) > s.tolerance_mm:
        eased = s.ease_mm != 0
        out.append(
            Issue(
                "error",
                "ease_out_of_range" if eased else "seam_length",
                (
                    f"seam {name}: {s.b.edge_id} has {lb - la:+.2f} mm of ease over "
                    f"{s.a.edge_id}, planned {s.ease_mm:+.2f} ± {s.tolerance_mm} mm "
                    f"({la:.2f} vs {lb:.2f} mm)"
                )
                if eased
                else f"seam {name}: {s.b.edge_id} is {lb - la:+.2f} mm longer than "
                f"{s.a.edge_id} ({la:.2f} vs {lb:.2f} mm; limit ± {s.tolerance_mm} mm)",
                seam=name,
                measured=round(lb - la, 6),
                expected=s.ease_mm,
            )
        )
    scale = lb / la if la > 0 else 1.0
    da = [d * scale for d in _notch_distances(pa, ea, s.a.edge_id)]
    db = sorted(lb - d for d in _notch_distances(pb, eb, s.b.edge_id))
    if len(da) != len(db):
        out.append(
            Issue(
                "error",
                "notch_count",
                f"seam {name}: {len(da)} notch(es) on {s.a.edge_id}, {len(db)} on {s.b.edge_id}",
                seam=name,
                measured=float(len(da)),
                expected=float(len(db)),
            )
        )
        return out
    for i, (x, y) in enumerate(zip(da, db, strict=True)):
        if abs(x - y) > NOTCH_MATCH_TOL_MM:
            out.append(
                Issue(
                    "error",
                    "notch_match",
                    f"seam {name}: notch {i + 1} on {s.b.edge_id} is {y:.2f} mm from the seam "
                    f"start but {x:.2f} mm is expected from {s.a.edge_id}"
                    + (f" with {s.ease_mm:+.1f} mm ease" if s.ease_mm else "")
                    + f" (limit {NOTCH_MATCH_TOL_MM} mm)",
                    seam=name,
                    measured=round(x - y, 6),
                    expected=0.0,
                )
            )
    return out


KINK_DEG = 10.0


def _kinks(p: Piece) -> list[Issue]:
    """Tangent breaks inside one edge (a cusp where a smooth curve was expected)."""
    out = []
    for e, chain in p.outline.edges():
        for a, b in zip(chain, chain[1:], strict=False):
            if not (isinstance(a, CubicSeg) or isinstance(b, CubicSeg)):
                continue
            u, v = K.tangent_out(a.pts()), K.tangent_in(b.pts())
            turn = math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]))
            if abs(turn) > KINK_DEG:
                out.append(
                    Issue(
                        "warning",
                        "curve_kink",
                        f"{p.name}: {e} has a {abs(turn):.1f}° kink at "
                        f"({b.start.x:.1f}, {b.start.y:.1f})",
                        piece=p.name,
                        edge=e,
                        measured=round(abs(turn), 3),
                        expected=0.0,
                    )
                )
    return out


def _check_piece(p: Piece) -> list[Issue]:
    out: list[Issue] = _kinks(p)

    def err(code: str, msg: str, **kw: Any) -> None:
        out.append(Issue("error", code, f"{p.name}: {msg}", piece=p.name, **kw))

    if not AAMA_NAME_RE.match(p.name):
        err("piece_name", f"name is not AAMA-safe ({AAMA_NAME_RE.pattern})")
    sew = Polygon(p.outline.ring())
    if not sew.is_valid:
        err("sew_invalid", "sewing line is self-intersecting or invalid")
        return out
    if sew.area <= 0:
        err("sew_invalid", "sewing line has no area")
    cut = sew
    if p.cut_line is None:
        if p.seam_allowance_mm > 0:
            err("cut_missing", f"no cut line but seam allowance {p.seam_allowance_mm} mm")
    else:
        cut = Polygon(p.cut_line.ring())
        if not cut.is_valid:
            err("cut_invalid", "cut line is self-intersecting or invalid")
            return out
        if not cut.buffer(1e-6).contains(sew):
            err("cut_contains", "cut line does not contain the sewing line")
        dev = _allowance_dev(p, sew, cut)
        if dev > C.TOLERANCE_MM:
            err(
                "seam_allowance",
                f"cut line deviates {dev:.3f} mm from sewing line + "
                f"{p.seam_allowance_mm} mm allowance",
                measured=round(dev, 6),
                expected=0.0,
            )
    for n in p.notches:
        d = sew.exterior.distance(Point(n.position.x, n.position.y))
        if d > C.TOLERANCE_MM:
            err(
                "notch_off_sew",
                f"notch {n.edge_id} is {d:.3f} mm off the sewing line",
                edge=n.edge_id,
                measured=round(d, 6),
                expected=0.0,
            )
    if not all(cut.contains(Point(q.x, q.y)) for q in (p.grainline.start, p.grainline.end)):
        err("grain_outside", "grainline leaves the piece")
    return out


_WARNING_CODES = (
    ("not a known ratio", "unknown_scale"),
    ("contract version missing", "missing_contract"),
    ("CUT contour", "stray_shapes"),
)


def _ingest_warning(text: str) -> Issue:
    code = next((c for key, c in _WARNING_CODES if key in text), "ingest")
    return Issue("warning", code, text)


def validate(ir: PatternIR, ingest_warnings: Iterable[str] = ()) -> list[Issue]:
    issues = [i for p in ir.pieces for i in _check_piece(p)]
    issues += [i for s in ir.seams for i in _check_seam(ir, s)]
    issues += [_ingest_warning(w) for w in ingest_warnings]
    return issues
