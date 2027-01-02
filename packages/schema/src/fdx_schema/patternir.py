"""PatternIR: pattern geometry in millimetres, origin bottom-left, Y up."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import curves as C
from ._base import NonNegativeMm, PositiveMm, StrictModel
from .design_id import DesignId
from .rtvc import CONTOUR_CLOSE_TOLERANCE_MM, ReservedLayer

PATTERNIR_VERSION = "patternir/0.1"
MIN_SEGMENT_MM = 0.001
SEAM_RATE_TOLERANCE = 1e-3  # mm of length difference per parameter unit
# Hand edits to slanted runs change their rates to second order; validate reports the result.
SEAM_RATE_RELATIVE = 0.1

PieceName = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]*$")]
EdgeId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")]


class Point(StrictModel):
    x: float
    y: float

    def dist(self, other: Point) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


class LineSeg(StrictModel):
    kind: Literal["line"] = "line"
    start: Point
    end: Point
    edge_id: EdgeId | None = None

    def length_estimate(self) -> float:
        return self.start.dist(self.end)

    def pts(self) -> tuple[C.Pt, C.Pt]:
        return ((self.start.x, self.start.y), (self.end.x, self.end.y))


class CubicSeg(StrictModel):
    kind: Literal["cubic"] = "cubic"
    start: Point
    c1: Point
    c2: Point
    end: Point
    edge_id: EdgeId | None = None

    def length_estimate(self) -> float:
        return self.start.dist(self.c1) + self.c1.dist(self.c2) + self.c2.dist(self.end)

    def pts(self) -> C.Cubic:
        return (
            (self.start.x, self.start.y),
            (self.c1.x, self.c1.y),
            (self.c2.x, self.c2.y),
            (self.end.x, self.end.y),
        )


Segment = Annotated[LineSeg | CubicSeg, Field(discriminator="kind")]


class Contour(StrictModel):
    """Closed chain of segments; each segment starts where the previous one ends."""

    segments: list[Segment] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_closed(self) -> Contour:
        segs = self.segments
        for i, seg in enumerate(segs):
            if seg.length_estimate() < MIN_SEGMENT_MM:
                raise ValueError(f"segment {i} has zero length")
            nxt = segs[(i + 1) % len(segs)]
            gap = seg.end.dist(nxt.start)
            if gap > CONTOUR_CLOSE_TOLERANCE_MM:
                where = "contour is not closed" if i == len(segs) - 1 else f"gap after segment {i}"
                raise ValueError(f"{where}: {gap:.4f} mm")
        return self

    def vertices(self) -> list[Point]:
        return [s.start for s in self.segments]

    def edge_ids(self) -> list[str]:
        """Edge ids in order, one per run of segments."""
        out: list[str] = []
        for s in self.segments:
            if s.edge_id is not None and (not out or out[-1] != s.edge_id):
                out.append(s.edge_id)
        return out

    def edges(self) -> list[tuple[str, list[LineSeg | CubicSeg]]]:
        """``(edge_id, segments)`` per edge, in order."""
        out: list[tuple[str, list[LineSeg | CubicSeg]]] = []
        for s in self.segments:
            if out and out[-1][0] == s.edge_id:
                out[-1][1].append(s)
            else:
                out.append((s.edge_id or "", [s]))
        return out

    def edge(self, edge_id: str) -> list[LineSeg | CubicSeg]:
        for e, segs in self.edges():
            if e == edge_id:
                return segs
        raise KeyError(edge_id)

    def edge_pts(self, edge_id: str) -> list[C.Seg]:
        return [s.pts() for s in self.edge(edge_id)]

    def ring(self, tol: float = C.FLATTEN_TOLERANCE_MM) -> list[C.Pt]:
        """Flattened closed ring (last point not repeated), chord error <= ``tol``."""
        return C.flatten([s.pts() for s in self.segments], tol)[:-1]

    def offset(self, distance: float) -> Contour:
        """Outward offset (the cut line for a seam allowance), mitre corners, no edge ids."""
        raw = C.offset_contour([s.pts() for s in self.segments], distance)
        # Smooth joins can give a zero-length join segment; drop it.
        raw = [q for q in raw if max(math.dist(q[0], x) for x in q[1:]) >= MIN_SEGMENT_MM] or raw
        out: list[LineSeg | CubicSeg] = []
        for i, q in enumerate(raw):
            pts = [Point(x=x, y=y) for x, y in (raw[i - 1][-1], *q[1:])]
            if len(pts) == 2:
                out.append(LineSeg(start=pts[0], end=pts[1]))
            else:
                out.append(CubicSeg(start=pts[0], c1=pts[1], c2=pts[2], end=pts[3]))
        return Contour(segments=out)

    def corners(self) -> list[tuple[str, Point]]:
        """``(edge_id, start point)`` for every edge: the contour's corners."""
        return [(e, segs[0].start) for e, segs in self.edges()]


class Polyline(StrictModel):
    points: list[Point] = Field(min_length=2)
    closed: bool = False


class GrainLine(StrictModel):
    start: Point
    end: Point

    @model_validator(mode="after")
    def _non_zero(self) -> GrainLine:
        if self.start.dist(self.end) < MIN_SEGMENT_MM:
            raise ValueError("grainline has zero length")
        return self


class NotchKind(StrEnum):
    SINGLE = "single"
    DOUBLE = "double"
    T = "t"


class Notch(StrictModel):
    position: Point
    edge_id: EdgeId
    kind: NotchKind = NotchKind.SINGLE
    depth_mm: PositiveMm = 6.0


class InternalKind(StrEnum):
    DART = "dart"
    PLACEMENT = "placement"
    FOLD = "fold"
    OTHER = "other"


class InternalLine(StrictModel):
    name: str = Field(min_length=1)
    kind: InternalKind = InternalKind.OTHER
    line: Polyline


class Label(StrictModel):
    text: str = Field(min_length=1)
    position: Point
    height_mm: PositiveMm = 5.0
    layer: Literal[ReservedLayer.ANNOTATION, ReservedLayer.META] = ReservedLayer.ANNOTATION


class FabricRole(StrEnum):
    MAIN = "main"
    LINING = "lining"
    INTERFACING = "interfacing"
    CONTRAST = "contrast"


class Piece(StrictModel):
    name: PieceName
    cut_count: Annotated[int, Field(ge=1)] = 1
    mirrored: bool = False
    fabric_role: FabricRole = FabricRole.MAIN
    outline: Contour = Field(description="Sewing line")
    cut_line: Contour | None = None
    seam_allowance_mm: NonNegativeMm = 10.0
    grainline: GrainLine
    notches: list[Notch] = Field(default_factory=list)
    drill_holes: list[Point] = Field(default_factory=list)
    internal_lines: list[InternalLine] = Field(default_factory=list)
    labels: list[Label] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_edges(self) -> Piece:
        if any(s.edge_id is None for s in self.outline.segments):
            raise ValueError(f"piece {self.name}: every outline segment needs an edge_id")
        ids = self.outline.edge_ids()
        segs = self.outline.segments
        if len(ids) != len(set(ids)) or (len(ids) > 1 and segs[0].edge_id == segs[-1].edge_id):
            raise ValueError(
                f"piece {self.name}: duplicate edge_id (the segments of one edge must be "
                "consecutive, and the outline must start at an edge start)"
            )
        prefix = self.name.lower() + "."
        if bad := [e for e in ids if not e.startswith(prefix)]:
            raise ValueError(f"piece {self.name}: edge_ids must start with {prefix!r}: {bad}")
        for n in self.notches:
            if n.edge_id not in ids:
                raise ValueError(f"piece {self.name}: notch on unknown edge {n.edge_id!r}")
        return self


class EdgeRef(StrictModel):
    piece: PieceName
    edge_id: EdgeId


class SeamKind(StrEnum):
    PLAIN = "plain"
    FRENCH = "french"
    FLAT_FELLED = "flat_felled"
    HEM = "hem"
    OTHER = "other"


class Seam(StrictModel):
    """Two edges sewn together. Length rule: ``len(b) - len(a) == ease_mm`` within
    ``tolerance_mm`` (ease > 0 when ``b`` is eased in, e.g. a sleeve cap)."""

    a: EdgeRef
    b: EdgeRef
    kind: SeamKind = SeamKind.PLAIN
    ease_mm: float = 0.0
    tolerance_mm: PositiveMm = 1.0


ParamName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


class ParamUnit(StrEnum):
    MM = "mm"
    DEG = "deg"
    PCT = "pct"


class VertexMove(StrictModel):
    """Moves a sewing-line vertex by ``(dx, dy)`` mm per unit of the parameter: where
    ``edge_id`` starts (``at = 0``), or the start of segment ``at`` inside that edge (a point
    such as the waist on a side seam)."""

    piece: PieceName
    edge_id: EdgeId
    at: Annotated[int, Field(ge=0)] = 0
    dx: float = 0.0
    dy: float = 0.0


Node = tuple[str, int]  # (edge_id, segment index inside the edge)


class GirthRef(StrictModel):
    """Width of one piece at the height of a sewing-line node, times ``count``."""

    piece: PieceName
    edge_id: EdgeId
    at: Annotated[int, Field(ge=0)] = 0
    offset_mm: float = Field(0.0, description="measure this far above (+) or below (-) the node")
    centre_edge: EdgeId | None = Field(
        None, description="width is measured from this straight centre edge (CF, CB)"
    )
    count: Annotated[int, Field(ge=1)] = 2


class Girth(StrictModel):
    """Body girth the garment must cover (ease check): garment girth = sum of piece widths."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
    body_mm: PositiveMm
    refs: list[GirthRef] = Field(min_length=1)
    allow_negative: bool = Field(False, description="stretch fabric: negative ease is a warning")


class DartMove(StrictModel):
    """Move of a dart point (internal line point 1) in a graded size."""

    piece: PieceName
    name: str = Field(min_length=1, description="InternalLine.name of the dart")
    dx: float = 0.0
    dy: float = 0.0


class NotchMove(StrictModel):
    """Offset of the ``k``-th notch (in order along its edge) in a graded size."""

    piece: PieceName
    edge_id: EdgeId
    k: Annotated[int, Field(ge=0)]
    dx: float = 0.0
    dy: float = 0.0


class GradeSize(StrictModel):
    size: str = Field(min_length=1)
    moves: list[VertexMove] = Field(
        default_factory=list, description="Node offsets from the sample size (mm)"
    )
    darts: list[DartMove] = Field(default_factory=list)
    notches: list[NotchMove] = Field(default_factory=list)
    girths: dict[str, PositiveMm] = Field(
        default_factory=dict, description="Body girth per Girth.name at this size"
    )


class Grading(StrictModel):
    """Grade rules: each size is the sample with its grade points moved; the runs between grade
    points follow by a similarity, as in reshape. Grade points are every node plus every segment
    joint of the sample; each graded size lists a move (zero too) for every grade point. Sizes in
    chart order, small to large; the sample has no moves."""

    sample: str = Field(min_length=1)
    sizes: list[GradeSize] = Field(min_length=2)

    def size(self, label: str) -> GradeSize:
        return next(s for s in self.sizes if s.size == label)

    def labels(self) -> list[str]:
        return [s.size for s in self.sizes]


class Parameter(StrictModel):
    """A named, adjustable dimension with safe bounds, e.g. ``hem_delta_mm``.

    ``moves`` says how the sewing-line corners follow the value (linear, per unit). Everything
    else on the piece follows the corners (see ``fdx_pattern_finalizer.reshape``). Seam-pair
    constraint: both edges of every seam must change length at the same rate.
    """

    name: ParamName
    value: float
    min: float
    max: float
    unit: ParamUnit = ParamUnit.MM
    description: str = ""
    moves: list[VertexMove] = Field(min_length=1)

    @model_validator(mode="after")
    def _bounds(self) -> Parameter:
        if not self.min < self.max:
            raise ValueError(f"parameter {self.name}: min {self.min} must be < max {self.max}")
        if not self.min <= self.value <= self.max:
            raise ValueError(
                f"parameter {self.name}: value {self.value} outside [{self.min}, {self.max}]"
            )
        return self


class CalibrationResult(StrictModel):
    measured_side_u: tuple[float, float]
    mm_per_unit: PositiveMm
    snapped_ratio: str | None = None
    inferred_source: str | None = None
    anisotropy: NonNegativeMm
    rotation_deg: float = 0.0
    mirrored: bool = False
    declared_mm_per_unit: PositiveMm | None = None


class Provenance(StrictModel):
    source: Literal["generated", "reingested"] = "generated"
    source_file: str | None = None
    calibration: CalibrationResult | None = None


class PatternIR(StrictModel):
    schema_version: Literal["patternir/0.1"] = PATTERNIR_VERSION
    design_id: DesignId
    units: Literal["mm"] = "mm"
    pieces: list[Piece] = Field(min_length=1)
    seams: list[Seam] = Field(default_factory=list)
    parameters: list[Parameter] = Field(default_factory=list)
    girths: list[Girth] = Field(default_factory=list)
    grading: Grading | None = None
    provenance: Provenance = Field(default_factory=Provenance)

    @model_validator(mode="after")
    def _check_refs(self) -> PatternIR:
        names = [p.name for p in self.pieces]
        if len(names) != len(set(names)):
            raise ValueError("piece names must be unique")
        edges = {(p.name, e) for p in self.pieces for e in p.outline.edge_ids()}
        for s in self.seams:
            for ref in (s.a, s.b):
                if (ref.piece, ref.edge_id) not in edges:
                    raise ValueError(f"seam references unknown edge {ref.piece}/{ref.edge_id}")
        self._check_parameters(edges)
        self._check_grading()
        return self

    def _check_grading(self) -> None:
        g = self.grading
        if g is None:
            return
        labels = g.labels()
        if len(labels) != len(set(labels)):
            raise ValueError("grading sizes must be unique")
        if g.sample not in labels:
            raise ValueError(f"grading sample {g.sample!r} is not one of its sizes")
        s0 = g.size(g.sample)
        if s0.moves or s0.darts or s0.notches:
            raise ValueError("the grading sample size must not move")
        darts = {(p.name, il.name) for p in self.pieces for il in p.internal_lines}
        edges_of = {p.name: dict(p.outline.edges()) for p in self.pieces}
        girths = {gi.name for gi in self.girths}
        for s in g.sizes:
            keys = [(m.piece, m.edge_id, m.at) for m in s.moves]
            if len(keys) != len(set(keys)):
                raise ValueError(f"grading {s.size}: a node moves twice")
            for m in s.moves:
                if m.at >= len(edges_of.get(m.piece, {}).get(m.edge_id, [])):
                    raise ValueError(
                        f"grading {s.size}: {m.piece}/{m.edge_id}#{m.at} does not exist"
                    )
            for d in s.darts:
                if (d.piece, d.name) not in darts:
                    raise ValueError(f"grading {s.size}: unknown dart {d.piece}/{d.name}")
            if unknown := sorted(set(s.girths) - girths):
                raise ValueError(f"grading {s.size}: unknown girths {unknown}")

    def _check_parameters(self, edges: set[tuple[str, str]]) -> None:
        names = [p.name for p in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("parameter names must be unique")
        for p in self.parameters:
            keys = [(m.piece, m.edge_id, m.at) for m in p.moves]
            if unknown := sorted({k[:2] for k in keys} - edges):
                raise ValueError(f"parameter {p.name} moves unknown vertices {unknown}")
            if len(keys) != len(set(keys)):
                raise ValueError(f"parameter {p.name} moves a vertex twice")
            for m in p.moves:
                if m.at >= len(self.piece(m.piece).outline.edge(m.edge_id)):
                    raise ValueError(
                        f"parameter {p.name}: {m.edge_id} has no segment {m.at} to move"
                    )
            for s in self.seams:
                ra, rb = self.edge_rate(p, s.a), self.edge_rate(p, s.b)
                if abs(ra - rb) > SEAM_RATE_TOLERANCE + SEAM_RATE_RELATIVE * max(abs(ra), abs(rb)):
                    raise ValueError(
                        f"parameter {p.name} breaks seam {s.a.edge_id}<->{s.b.edge_id}: "
                        f"lengths change by {ra:+.4f} and {rb:+.4f} mm per unit"
                    )

    def grade_nodes(self, piece: str) -> set[Node]:
        """Grade points: the nodes plus every point the grade rules move."""
        out = self.nodes(piece)
        if self.grading is not None:
            out |= {
                (m.edge_id, m.at) for s in self.grading.sizes for m in s.moves if m.piece == piece
            }
        return out

    def nodes(self, piece: str) -> set[Node]:
        """Sewing-line vertices that parameters move: every corner, plus the inner points named
        by any parameter. Between two nodes the outline follows them by a similarity."""
        out: set[Node] = {(e, 0) for e in self.piece(piece).outline.edge_ids()}
        out |= {(m.edge_id, m.at) for p in self.parameters for m in p.moves if m.piece == piece}
        return out

    def edge_rate(self, param: Parameter, ref: EdgeRef) -> float:
        """Change of the edge's arc length per unit of ``param`` (first order).

        Each run between two nodes follows them by a similarity transform (see reshape), so its
        arc length scales with its chord: ``dL = L / chord * d(chord)``.
        """
        edges = self.piece(ref.piece).outline.edges()
        i = next(k for k, (e, _) in enumerate(edges) if e == ref.edge_id)
        end_id = edges[(i + 1) % len(edges)][0]
        segs = edges[i][1]
        nodes = self.nodes(ref.piece)
        d = {(m.edge_id, m.at): (m.dx, m.dy) for m in param.moves if m.piece == ref.piece}
        cuts = [k for k in range(len(segs)) if (ref.edge_id, k) in nodes] + [len(segs)]
        rate = 0.0
        for k0, k1 in zip(cuts, cuts[1:], strict=False):
            run = segs[k0:k1]
            ds = d.get((ref.edge_id, k0), (0.0, 0.0))
            de = d.get((end_id, 0) if k1 == len(segs) else (ref.edge_id, k1), (0.0, 0.0))
            a, b = run[0].start, run[-1].end
            ex, ey = b.x - a.x, b.y - a.y
            n = math.hypot(ex, ey)
            length = C.edge_length([s.pts() for s in run])
            rate += ((de[0] - ds[0]) * ex + (de[1] - ds[1]) * ey) / n * (length / n)
        return rate - sum(self._mouth_rate(param, ref, m) for m in _mouths(self, ref))

    def _mouth_rate(self, param: Parameter, ref: EdgeRef, mouth: tuple[int, int]) -> float:
        """Rate of a dart mouth (segment ``mouth``): it is not sewn, so the seam length excludes
        it. Both ends of a mouth are nodes."""
        segs = self.piece(ref.piece).outline.edge(ref.edge_id)
        d = {(m.edge_id, m.at): (m.dx, m.dy) for m in param.moves if m.piece == ref.piece}
        ds, de = (
            d.get((ref.edge_id, mouth[0]), (0.0, 0.0)),
            d.get((ref.edge_id, mouth[1]), (0.0, 0.0)),
        )
        a, b = segs[mouth[0]].start, segs[mouth[1] - 1].end
        ex, ey = b.x - a.x, b.y - a.y
        n = math.hypot(ex, ey)
        return ((de[0] - ds[0]) * ex + (de[1] - ds[1]) * ey) / n

    def parameter(self, name: str) -> Parameter:
        for p in self.parameters:
            if p.name == name:
                return p
        raise KeyError(name)

    def piece(self, name: str) -> Piece:
        for p in self.pieces:
            if p.name == name:
                return p
        raise KeyError(name)


def _mouths(ir: PatternIR, ref: EdgeRef) -> list[tuple[int, int]]:
    """Segment ranges ``(k0, k1)`` of the edge that are dart mouths (see ``fdx_schema.darts``)."""
    from .darts import mouth_segments

    return mouth_segments(ir.piece(ref.piece), ref.edge_id)
