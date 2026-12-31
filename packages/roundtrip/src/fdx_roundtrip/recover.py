"""Format-independent recovery: raw shapes in file units -> calibrated PatternIR.

Readers (SVG, DXF) only extract :class:`RawItem` s and :class:`SourceInfo`. Everything that the
RTVC promises (calibration, design_id recovery, layer fallback, contour rebuild, piece and edge
matching) happens here, once, for both formats.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from fdx_schema import (
    CalibrationResult,
    Contour,
    GrainLine,
    InternalKind,
    InternalLine,
    Label,
    LineSeg,
    Notch,
    NotchKind,
    PatternIR,
    Piece,
    Point,
    Polyline,
    Provenance,
    Seam,
)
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


# ---------------------------------------------------------------- classification + chaining


def _classify(item: RawItem) -> str | None:
    if item.layer is not None:
        return item.layer
    layer = nearest_layer(item.rgb)
    if layer is None and item.aci is not None:
        layer = layer_for_aci(item.aci)
    return layer.value if layer else None


def _chain(items: list[RawItem], tol: float) -> list[RawItem]:
    out: list[RawItem] = []
    loose: dict[tuple[str | None, str | None], list[RawItem]] = defaultdict(list)
    for it in items:
        if it.kind != "poly":
            out.append(it)
            continue
        pts = G.dedupe(it.points, tol)
        if len(pts) < 2:
            continue
        if it.closed or (len(pts) > 2 and G.dist(pts[0], pts[-1]) <= tol):
            out.append(_with_points(it, G.open_ring(pts, tol), closed=True))
        else:
            loose[(it.layer, it.piece)].append(_with_points(it, pts, closed=False))
    for group in loose.values():
        rings, lines = G.chain_polylines([g.points for g in group], tol)
        proto = group[0]
        out += [_with_points(proto, r, closed=True) for r in rings]
        out += [_with_points(proto, ln, closed=False) for ln in lines]
    return out


def _with_points(it: RawItem, pts: list[G.Pt], closed: bool) -> RawItem:
    return RawItem(
        kind=it.kind, points=pts, closed=closed, text=it.text, radius=it.radius,
        layer=it.layer, piece=it.piece, rgb=it.rgb, aci=it.aci,
    )  # fmt: skip


# ---------------------------------------------------------------- calibration


def _square(ring: list[G.Pt]) -> tuple[float, float, float, float] | None:
    pts = G.simplify_collinear(ring, 1e-6)
    if len(pts) != 4:
        return None
    x0, y0, x1, y1 = G.bbox(pts)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0 or abs(w - h) / max(w, h) > 0.05:
        return None
    if abs(abs(G.signed_area(pts)) - w * h) > 0.01 * w * h:
        return None
    return x0, y0, x1, y1


def _find_tick(
    candidates: list[RawItem], sq: tuple[float, float, float, float]
) -> tuple[str, G.Pt] | None:
    x0, y0, x1, y1 = sq
    side = ((x1 - x0) + (y1 - y0)) / 2
    corners = {"TL": (x0, y1), "TR": (x1, y1), "BL": (x0, y0), "BR": (x1, y0)}
    for it in candidates:
        if it.closed or len(it.points) < 2:
            continue
        a, b = it.points[0], it.points[-1]
        length = G.dist(a, b)
        if not 0.05 * side <= length <= 0.15 * side:
            continue
        for name, c in corners.items():
            for near, far in ((a, b), (b, a)):
                if G.dist(near, c) <= 0.02 * side:
                    return name, ((far[0] - near[0]) / length, (far[1] - near[1]) / length)
    return None


def _calibrate(
    items: list[RawItem], info: SourceInfo, warnings: list[str]
) -> tuple[CalibrationResult, tuple[float, float]]:
    cal = [it for it in items if it.layer == L.CALIBRATION.value and it.kind == "poly"]
    found: tuple[tuple[float, float, float, float], list[RawItem]] | None = None
    for it in cal:
        if it.closed and (sq := _square(it.points)):
            found = (sq, cal)
            break
    if found is None:
        polys = [it for it in items if it.kind == "poly"]
        for it in polys:
            if it.closed and (sq := _square(it.points)) and _find_tick(polys, sq):
                found = (sq, polys)
                warnings.append("calibration square found by shape, not by layer or color")
                break
    if found is None:
        raise IngestError("calibration square not found (layer CALIBRATION, 50 mm)")
    (x0, y0, x1, y1), tick_pool = found
    w, h = x1 - x0, y1 - y0
    anisotropy = abs(w - h) / ((w + h) / 2)
    if anisotropy > C.CALIBRATION_MAX_ANISOTROPY:
        raise IngestError(
            f"non-uniform scale: calibration square is {w:.4f} x {h:.4f} units "
            f"({anisotropy:.3%} > {C.CALIBRATION_MAX_ANISOTROPY:.1%})"
        )
    tick = _find_tick(tick_pool, (x0, y0, x1, y1))
    mirrored = False
    if tick is None:
        warnings.append("orientation tick not found; mirroring not verified")
    else:
        corner, (dx, dy) = tick
        upward = dy > 0.99
        downward = dy < -0.99
        if corner == "TL" and upward:
            pass
        elif (corner == "TR" and upward) or (corner == "BL" and downward):
            mirrored = True
        else:
            raise IngestError(
                f"artwork is rotated (orientation tick at {corner}, dir {dx:.2f},{dy:.2f})"
            )
    measured = C.CALIBRATION_SIDE_MM / ((w + h) / 2)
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
        measured_side_u=(w, h),
        mm_per_unit=mpu,
        snapped_ratio=snapped.name if snapped else None,
        inferred_source=snapped.name if snapped else None,
        anisotropy=anisotropy,
        mirrored=mirrored,
        declared_mm_per_unit=info.declared_mm_per_unit,
    )
    if mirrored:
        raise IngestError("artwork is mirrored (orientation tick on the wrong side); not fixed")
    return result, (x0, y0)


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


def _ccw(ring: list[G.Pt]) -> list[G.Pt]:
    return ring if G.signed_area(ring) > 0 else ring[::-1]


def _rotate_to(ring: list[G.Pt], target: G.Pt | None) -> list[G.Pt]:
    if target is None:
        i = min(range(len(ring)), key=lambda k: (round(ring[k][0] + ring[k][1], 6), ring[k][0]))
    else:
        i = min(range(len(ring)), key=lambda k: G.dist(ring[k], target))
    return ring[i:] + ring[:i]


def _pt(p: G.Pt) -> Point:
    return Point(x=p[0], y=p[1])


def _tuple(p: Point) -> G.Pt:
    return (p.x, p.y)


def _contour_ring(c: Contour) -> list[G.Pt]:
    return [_tuple(s.start) for s in c.segments]


def _contour(ring: list[G.Pt], edge_ids: list[str] | None) -> Contour:
    segs = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        segs.append(LineSeg(start=_pt(a), end=_pt(b), edge_id=edge_ids[i] if edge_ids else None))
    return Contour(segments=segs)


def _edge_ids(ring: list[G.Pt], piece: str, ref: Piece | None) -> list[str]:
    if ref is None:
        return [f"{piece.lower()}.e{i}" for i in range(len(ring))]
    ref_segs = [(_tuple(s.start), _tuple(s.end), s.edge_id) for s in ref.outline.segments]
    ids: list[str] = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        best = min(ref_segs, key=lambda s: G.dist_point_segment(mid, s[0], s[1]))
        eid = best[2] or f"{piece.lower()}.e{i}"
        n, base = 2, eid
        while eid in ids:
            eid, n = f"{base}_{n}", n + 1
        ids.append(eid)
    return ids


def _nearest_edge(p: G.Pt, ring: list[G.Pt], ids: list[str]) -> str:
    i = min(
        range(len(ring)),
        key=lambda k: G.dist_point_segment(p, ring[k], ring[(k + 1) % len(ring)]),
    )
    return ids[i]


def _line_distance(a: list[G.Pt], b: list[G.Pt]) -> float:
    return statistics.fmean(min(G.dist(p, q) for q in b) for p in a)


def _build_piece(name: str, cut: list[G.Pt], shapes: list[_Shape], ref: Piece | None) -> Piece:
    by_layer: dict[str, list[_Shape]] = defaultdict(list)
    for s in shapes:
        by_layer[s.layer].append(s)

    sews = [s for s in by_layer[L.SEW.value] if s.closed and s.kind == "poly"]
    if not sews:
        raise IngestError(f"piece {name}: no SEW contour")
    sew_ring = max(sews, key=lambda s: abs(G.signed_area(s.points))).points
    sew_ring = G.simplify_collinear(_ccw(G.open_ring(sew_ring, 1e-6)))
    sew_ring = _rotate_to(sew_ring, _tuple(ref.outline.segments[0].start) if ref else None)
    ids = _edge_ids(sew_ring, name, ref)

    cut_ring = G.simplify_collinear(_ccw(G.open_ring(cut, 1e-6)))
    ref_cut_start = _tuple(ref.cut_line.segments[0].start) if ref and ref.cut_line else None
    cut_ring = _rotate_to(cut_ring, ref_cut_start)

    notches: list[Notch] = []
    for s in by_layer[L.NOTCH.value]:
        if s.closed or s.kind != "poly":
            continue
        a, b = s.points[0], s.points[-1]
        pos = a if G.dist_point_ring(a, sew_ring) <= G.dist_point_ring(b, sew_ring) else b
        kind = NotchKind.SINGLE
        if ref and ref.notches:
            near = min(ref.notches, key=lambda n: G.dist(_tuple(n.position), pos))
            if G.dist(_tuple(near.position), pos) <= 5.0:
                kind = near.kind
        notches.append(
            Notch(
                position=_pt(pos),
                edge_id=_nearest_edge(pos, sew_ring, ids),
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
        outline=_contour(sew_ring, ids),
        cut_line=_contour(cut_ring, None),
        seam_allowance_mm=ref.seam_allowance_mm if ref else round(measured_sa, 3),
        grainline=GrainLine(start=_pt(ga), end=_pt(gb)),
        notches=notches,
        drill_holes=[_pt(d) for d in drills],
        internal_lines=internals,
        labels=labels,
    )


# ---------------------------------------------------------------- entry point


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
        items = [_with_points(it, [(x, -y) for x, y in it.points], it.closed) for it in items]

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

    cal, (sx0, sy0) = _calibrate(items, info, warnings)
    mpu = cal.mm_per_unit
    ox, oy = C.CALIBRATION_ORIGIN_MM

    def to_mm(p: G.Pt) -> G.Pt:
        return ((p[0] - sx0) * mpu + ox, (p[1] - sy0) * mpu + oy)

    shapes = [
        _Shape(
            layer=it.layer or C.UNCLASSIFIED,
            piece=it.piece,
            kind=it.kind,
            points=[to_mm(p) for p in it.points],
            closed=it.closed,
            text=it.text,
            radius=it.radius * mpu if it.radius else None,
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
    stray = 0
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
            stray += 1
            continue
        members[owner].append(s)
    if stray:
        warnings.append(f"{stray} element(s) outside every CUT contour were ignored")

    pieces = []
    for name, c in zip(names, cuts, strict=True):
        ref_piece = (
            next((p for p in reference.pieces if p.name == name), None) if reference else None
        )
        try:
            pieces.append(_build_piece(name, c.points, members[name], ref_piece))
        except ValidationError as e:
            raise IngestError(f"piece {name}: {e}") from e

    edges = {(p.name, e) for p in pieces for e in p.outline.edge_ids()}
    seams: list[Seam] = []
    if reference:
        seams = [
            s
            for s in reference.seams
            if (s.a.piece, s.a.edge_id) in edges and (s.b.piece, s.b.edge_id) in edges
        ]
    try:
        ir = PatternIR(
            design_id=design_id,
            pieces=pieces,
            seams=seams,
            provenance=Provenance(source="reingested", source_file=info.file_name, calibration=cal),
        )
    except ValidationError as e:
        raise IngestError(str(e)) from e

    counts: dict[str, int] = defaultdict(int)
    for s in shapes:
        counts[s.layer] += 1
    report = IngestReport(design_id, id_source, cal, warnings, dict(counts))
    return IngestResult(ir, report)


__all__ = [
    "ID_LAYER",
    "IngestError",
    "IngestReport",
    "IngestResult",
    "RawItem",
    "SourceInfo",
    "recover",
]
