"""Stage 2 production validation. Errors stop ``finalize``; warnings go to the report."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any, Literal

import shapely
from fdx_schema import CubicSeg, PatternIR, Piece, Seam
from fdx_schema import rtvc as C
from shapely.geometry import Point, Polygon

NOTCH_MATCH_TOL_MM = 1.0
AAMA_NAME_RE = re.compile(r"^[A-Z0-9_]{1,31}$")
CUBIC_STEPS = 64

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


def _edge_points(piece: Piece, edge_id: str) -> list[Pt]:
    seg = next(s for s in piece.outline.segments if s.edge_id == edge_id)
    if isinstance(seg, CubicSeg):
        ctrl = [(p.x, p.y) for p in (seg.start, seg.c1, seg.c2, seg.end)]
        return [_bezier(ctrl, i / CUBIC_STEPS) for i in range(CUBIC_STEPS + 1)]
    return [(seg.start.x, seg.start.y), (seg.end.x, seg.end.y)]


def _bezier(c: list[Pt], t: float) -> Pt:
    u = 1 - t
    w = (u**3, 3 * u * u * t, 3 * u * t * t, t**3)
    return (
        sum(wi * p[0] for wi, p in zip(w, c, strict=True)),
        sum(wi * p[1] for wi, p in zip(w, c, strict=True)),
    )


def _length(points: list[Pt]) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))


def _distance_along(points: list[Pt], p: Pt) -> float:
    """Arc length from the edge start to the point of the edge nearest ``p``."""
    best, best_d, run = 0.0, math.inf, 0.0
    for a, b in zip(points, points[1:], strict=False):
        dx, dy = b[0] - a[0], b[1] - a[1]
        seg = math.hypot(dx, dy)
        t = (
            0.0
            if seg == 0
            else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / seg**2))
        )
        d = math.dist(p, (a[0] + t * dx, a[1] + t * dy))
        if d < best_d:
            best, best_d = run + t * seg, d
        run += seg
    return best


def _seam_name(s: Seam) -> str:
    return f"{s.a.edge_id}<->{s.b.edge_id}"


def _check_seam(ir: PatternIR, s: Seam) -> list[Issue]:
    """Edges of two counter-clockwise pieces run in opposite directions when sewn:
    the start of ``a`` meets the end of ``b``."""
    name = _seam_name(s)
    pa, pb = ir.piece(s.a.piece), ir.piece(s.b.piece)
    ea, eb = _edge_points(pa, s.a.edge_id), _edge_points(pb, s.b.edge_id)
    la, lb = _length(ea), _length(eb)
    out: list[Issue] = []
    if abs(lb - la - s.ease_mm) > s.tolerance_mm:
        out.append(
            Issue(
                "error",
                "seam_length",
                f"seam {name}: {s.b.edge_id} is {lb - la:+.2f} mm longer than {s.a.edge_id} "
                f"({la:.2f} vs {lb:.2f} mm; ease {s.ease_mm:+.2f} ± {s.tolerance_mm} mm)",
                seam=name,
                measured=round(lb - la, 6),
                expected=s.ease_mm,
            )
        )
    da = sorted(
        _distance_along(ea, (n.position.x, n.position.y))
        for n in pa.notches
        if n.edge_id == s.a.edge_id
    )
    db = sorted(
        lb - _distance_along(eb, (n.position.x, n.position.y))
        for n in pb.notches
        if n.edge_id == s.b.edge_id
    )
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
                    f"seam {name}: notch {i + 1} is {x:.2f} mm from the seam start on "
                    f"{s.a.edge_id} but {y:.2f} mm on {s.b.edge_id} "
                    f"(limit {NOTCH_MATCH_TOL_MM} mm)",
                    seam=name,
                    measured=round(x - y, 6),
                    expected=0.0,
                )
            )
    return out


def _check_piece(p: Piece) -> list[Issue]:
    out: list[Issue] = []

    def err(code: str, msg: str, **kw: Any) -> None:
        out.append(Issue("error", code, f"{p.name}: {msg}", piece=p.name, **kw))

    if not AAMA_NAME_RE.match(p.name):
        err("piece_name", f"name is not AAMA-safe ({AAMA_NAME_RE.pattern})")
    sew = Polygon([(s.start.x, s.start.y) for s in p.outline.segments])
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
        cut = Polygon([(s.start.x, s.start.y) for s in p.cut_line.segments])
        if not cut.is_valid:
            err("cut_invalid", "cut line is self-intersecting or invalid")
            return out
        if not cut.buffer(1e-6).contains(sew):
            err("cut_contains", "cut line does not contain the sewing line")
        expected = sew.buffer(p.seam_allowance_mm, join_style="mitre", mitre_limit=10)
        dev = float(shapely.hausdorff_distance(expected.exterior, cut.exterior, densify=0.05))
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
