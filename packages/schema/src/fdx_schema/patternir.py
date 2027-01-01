"""PatternIR: pattern geometry in millimetres, origin bottom-left, Y up."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ._base import NonNegativeMm, PositiveMm, StrictModel
from .design_id import DesignId
from .rtvc import CONTOUR_CLOSE_TOLERANCE_MM, ReservedLayer

PATTERNIR_VERSION = "patternir/0.1"
MIN_SEGMENT_MM = 0.001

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


class CubicSeg(StrictModel):
    kind: Literal["cubic"] = "cubic"
    start: Point
    c1: Point
    c2: Point
    end: Point
    edge_id: EdgeId | None = None

    def length_estimate(self) -> float:
        return self.start.dist(self.c1) + self.c1.dist(self.c2) + self.c2.dist(self.end)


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
        return [s.edge_id for s in self.segments if s.edge_id is not None]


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
        if len(ids) != len(set(ids)):
            raise ValueError(f"piece {self.name}: duplicate edge_id")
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


class Parameter(StrictModel):
    """A named, adjustable dimension with safe bounds, e.g. ``hem_delta_mm``.

    ``edges`` lists every edge the parameter moves. If it moves one edge of a seam it must also
    move the partner edge, so changing it inside its bounds keeps the seam pair matched.
    """

    name: ParamName
    value: float
    min: float
    max: float
    unit: ParamUnit = ParamUnit.MM
    description: str = ""
    edges: list[EdgeRef] = Field(default_factory=list)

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
        return self

    def _check_parameters(self, edges: set[tuple[str, str]]) -> None:
        names = [p.name for p in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("parameter names must be unique")
        partner = {}
        for s in self.seams:
            a, b = (s.a.piece, s.a.edge_id), (s.b.piece, s.b.edge_id)
            partner[a], partner[b] = b, a
        for p in self.parameters:
            moved = {(r.piece, r.edge_id) for r in p.edges}
            if unknown := sorted(moved - edges):
                raise ValueError(f"parameter {p.name} references unknown edges {unknown}")
            for e in sorted(moved):
                if e in partner and partner[e] not in moved:
                    raise ValueError(
                        f"parameter {p.name} moves {e[0]}/{e[1]} but not its seam partner "
                        f"{partner[e][0]}/{partner[e][1]}"
                    )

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
