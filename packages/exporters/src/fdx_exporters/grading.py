"""Graded production output (rules: ``packages/exporters/AAMA.md``, "Grading").

- Grade points: every cut-line and sew-line vertex (layer 2 at a segment joint, layer 3 on a
  curve) and every internal-line vertex, each with ``# <rule>`` TEXT on layer 5. Notches get the
  TEXT on layer 4 at the cut-line end; drill points (layer 13) get it on layer 5.
- ``.rul``: ASTM D6673 rule table, metric, each rule's ``dx, dy`` per size measured from the
  sample. Every vertex has a rule, so a CAD regrade gives our graded IR, not a CAD guess.
- ASTM graded nest: one block per piece per size, sample geometry order, no grade layers.

Vertices match across sizes because every size is flattened at the same curve parameters.
"""

from __future__ import annotations

import bisect
import io
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ezdxf.entities.insert import Insert
from ezdxf.filemanagement import read
from fdx_roundtrip import geom as G
from fdx_schema import Contour, GarmentSpec, PatternIR, Piece
from fdx_schema import curves as K
from fdx_schema import rtvc as C

from . import aama as A

RUL_VERSION = "ASTM/D13 Proposal 1 Version: D 6673-04"
RUL_DATE = ("01-01-2000", "00:00")  # fixed, like the DXF header, so the bytes are repeatable
PAIRS_PER_LINE = 4
L_TURN, L_CURVE, L_RULE = "2", "3", "5"
GRADE_LAYERS = A.GRADE_LAYERS
SAME_XY_MM = 1e-4
SHARE_MM = 0.05  # curve points share a rule this close; + 0.05 flattening = the 0.1 mm limit
RULE_TEXT = re.compile(r"^#\s*(\d+)")


class GradeExportError(ValueError):
    """The graded sizes cannot be written as one rule table (their structure differs)."""


# ---------------------------------------------------------------- rule table


@dataclass
class GradePoint:
    xy: G.Pt
    rule: int
    layer: str | None  # POINT layer (2 or 3); None: the point is a notch or drill
    text_layer: str = L_RULE


@dataclass
class GradedPiece:
    name: str
    sizes: list[str]
    cut: dict[str, list[G.Pt]]
    sew: dict[str, list[G.Pt]]
    cut_joints: set[int]
    sew_joints: set[int]
    notches: dict[str, list[tuple[G.Pt, G.Pt]]]
    internals: dict[str, list[list[G.Pt]]]
    drills: dict[str, list[G.Pt]]
    points: list[GradePoint] = field(default_factory=list)


@dataclass
class GradeTable:
    name: str
    sizes: list[str]
    sample: str
    rules: list[list[G.Pt]]  # rule id i + 1 -> one (dx, dy) per size
    pieces: dict[str, GradedPiece]

    def rule_of(self, deltas: Sequence[G.Pt]) -> list[G.Pt]:
        return self.rules[self._ids[_key(deltas)] - 1]

    def __post_init__(self) -> None:
        self._ids = {_key(r): i + 1 for i, r in enumerate(self.rules)}


def _r2(v: float) -> float:
    return round(v, 2) + 0.0  # + 0.0 turns -0.0 into 0.0


def _key(deltas: Sequence[G.Pt]) -> tuple[G.Pt, ...]:
    return tuple((_r2(x), _r2(y)) for x, y in deltas)


def _shared(name: str, what: str, contours: Sequence[Contour]) -> tuple[list[list[G.Pt]], set]:
    try:
        rings, joints = K.flatten_shared([[s.pts() for s in c.segments] for c in contours])
    except ValueError as e:
        raise GradeExportError(f"piece {name}: the {what} has a different shape per size") from e
    n = len(rings[0]) - 1
    return [r[:-1] for r in rings], {j % n for j in joints}


# The cut line is an offset, so its segments differ per size. Its points are matched instead:
# corners (a turn over CORNER_DEG, measured over CORNER_SPAN_MM of arc) in ring order, and
# between two corners by the fraction of arc length. Every size's own vertices are used.
DENSE_TOL_MM = 0.005
CORNER_DEG = 20.0
CORNER_SPAN_MM = 1.0
MERGE_MM = 0.2


@dataclass
class _Dense:
    pts: list[G.Pt]  # closed: last point is the first
    arc: list[float]
    joints: list[int]
    index: dict[G.Pt, int]

    @property
    def length(self) -> float:
        return self.arc[-1]

    def at(self, s: float) -> G.Pt:
        s %= self.length
        i = max(bisect.bisect_right(self.arc, s) - 1, 0)
        i = min(i, len(self.pts) - 2)
        a, b = self.pts[i], self.pts[i + 1]
        span = self.arc[i + 1] - self.arc[i]
        u = 0.0 if span <= 0 else (s - self.arc[i]) / span
        return (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]))


def _dense(c: Contour) -> _Dense:
    segs = [q.pts() for q in c.segments]
    pts: list[G.Pt] = [segs[0][0]]
    joints = []
    for q in segs:
        joints.append(len(pts) - 1)
        pts += [q[1]] if len(q) == 2 else K.flatten_cubic(q, DENSE_TOL_MM)  # type: ignore[arg-type]
    arc = [0.0]
    for a, b in zip(pts, pts[1:], strict=False):
        arc.append(arc[-1] + G.dist(a, b))
    index: dict[G.Pt, int] = {}
    for i, q in enumerate(pts[:-1]):
        index.setdefault(q, i)
    return _Dense(pts, arc, joints, index)


def _turn(d: _Dense, s: float) -> float:
    a, p, b = d.at(s - CORNER_SPAN_MM), d.at(s), d.at(s + CORNER_SPAN_MM)
    u, v = (p[0] - a[0], p[1] - a[1]), (b[0] - p[0], b[1] - p[1])
    return math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]))


def _corners(d: _Dense) -> list[float]:
    """Arc positions of the corners, the first one nearest the ring start."""
    found: list[tuple[float, float]] = []
    for i in d.joints:
        t = _turn(d, d.arc[i])
        if abs(t) < CORNER_DEG:
            continue
        if found and d.arc[i] - found[-1][0] < CORNER_SPAN_MM:
            if abs(t) > abs(found[-1][1]):
                found[-1] = (d.arc[i], t)
            continue
        found.append((d.arc[i], t))
    if len(found) > 1 and found[0][0] + d.length - found[-1][0] < CORNER_SPAN_MM:
        found.pop() if abs(found[-1][1]) <= abs(found[0][1]) else found.pop(0)
    out = [a for a, _ in found]
    if out:
        k = min(range(len(out)), key=lambda j: min(out[j], d.length - out[j]))
        out = out[k:] + out[:k]
    return out


def _matched_cut(
    name: str, contours: Sequence[Contour], ref: int
) -> tuple[list[list[G.Pt]], set[int]]:
    dense = [_dense(c) for c in contours]
    corners = [_corners(d) for d in dense]
    if len({len(c) for c in corners}) > 1 or not corners[ref]:
        counts = ", ".join(str(len(c)) for c in corners)
        raise GradeExportError(
            f"piece {name}: the cut line has a different number of corners per size ({counts})"
        )
    n = len(corners[ref])

    def run_of(d: _Dense, cs: list[float], s: float) -> tuple[int, float]:
        for j in range(n):
            a, b = cs[j], cs[(j + 1) % n]
            span = (b - a) % d.length or d.length
            off = (s - a) % d.length
            if off < span:
                return j, off / span
        return 0, 0.0

    fractions: list[set[float]] = [set() for _ in range(n)]
    for d, cs, c in zip(dense, corners, contours, strict=True):
        coarse = K.flatten([q.pts() for q in c.segments])[:-1]
        for q in coarse:
            i = d.index.get(q)
            if i is not None:
                j, f = run_of(d, cs, d.arc[i])
                fractions[j].add(f)
    d0, c0 = dense[ref], corners[ref]
    turns_at = {d0.arc[i] for i in d0.joints}
    rings: list[list[G.Pt]] = [[] for _ in dense]
    joints: set[int] = set()
    for j in range(n):
        span0 = (c0[(j + 1) % n] - c0[j]) % d0.length or d0.length
        kept: list[float] = []
        for f in sorted(fractions[j] | {0.0}):
            if f == 0.0 or (f - kept[-1]) * span0 >= MERGE_MM:
                kept.append(f)
        if len(kept) > 1 and (1.0 - kept[-1]) * span0 < MERGE_MM:
            kept.pop()
        for f in kept:
            if f == 0.0 or any(abs((c0[j] + f * span0) % d0.length - t) < 1e-6 for t in turns_at):
                joints.add(len(rings[0]))
            for r, d, cs in zip(rings, dense, corners, strict=True):
                span = (cs[(j + 1) % n] - cs[j]) % d.length or d.length
                r.append(d.at(cs[j] + f * span))
    return rings, joints


def grade_table(
    sample: PatternIR, graded: Mapping[str, PatternIR], name: str, sizes: Sequence[str]
) -> GradeTable:
    """Rules for every grade point of the sample, from the graded IR of each size."""
    if sample.grading is None:
        raise GradeExportError("the pattern has no grade rules")
    sizes = list(sizes)
    ref = sample.grading.sample
    if missing := [s for s in sizes if s not in graded]:
        raise GradeExportError(f"no graded pattern for sizes {missing}")
    rules: dict[tuple[G.Pt, ...], int] = {_key([(0.0, 0.0)] * len(sizes)): 1}
    pieces: dict[str, GradedPiece] = {}

    def rule(positions: Sequence[G.Pt], share: bool = False) -> int:
        base = positions[sizes.index(ref)]
        key = _key([(p[0] - base[0], p[1] - base[1]) for p in positions])
        if key in rules:
            return rules[key]
        if share:
            # A curve point may take a rule that is off by at most SHARE_MM in every size.
            for other, rid in rules.items():
                if all(G.dist(a, b) <= SHARE_MM for a, b in zip(key, other, strict=True)):
                    return rid
        rules[key] = len(rules) + 1
        return rules[key]

    for p in sample.pieces:
        per = {s: next((q for q in graded[s].pieces if q.name == p.name), None) for s in sizes}
        if lost := [s for s, q in per.items() if q is None]:
            raise GradeExportError(f"piece {p.name} is missing at sizes {lost}")
        ps: dict[str, Piece] = {s: q for s, q in per.items() if q is not None}
        sew, sew_j = _shared(p.name, "sew line", [ps[s].outline for s in sizes])
        cut, cut_j = (
            _matched_cut(p.name, [ps[s].cut_line or ps[s].outline for s in sizes], sizes.index(ref))
            if p.cut_line is not None
            else (sew, sew_j)
        )
        notches = {
            s: A.notch_lines(ps[s], cut[i] if p.cut_line else None) for i, s in enumerate(sizes)
        }
        internals = {
            s: [[(v.x, v.y) for v in il.line.points] for il in ps[s].internal_lines] for s in sizes
        }
        drills = {s: [(d.x, d.y) for d in ps[s].drill_holes] for s in sizes}
        for what, counts in (
            ("notches", {len(v) for v in notches.values()}),
            ("internal lines", {tuple(len(x) for x in v) for v in internals.values()}),
            ("drill holes", {len(v) for v in drills.values()}),
        ):
            if len(counts) > 1:
                raise GradeExportError(f"piece {p.name}: the {what} differ between sizes")
        gp = GradedPiece(
            p.name,
            sizes,
            dict(zip(sizes, cut, strict=True)),
            dict(zip(sizes, sew, strict=True)),
            cut_j,
            sew_j,
            notches,
            internals,
            drills,
        )
        k = sizes.index(ref)
        # Without a seam allowance the sew line is the cut line: one set of points.
        for ring, joints in [(cut, cut_j)] + ([(sew, sew_j)] if p.cut_line else []):
            for i in range(len(ring[0])):
                layer = L_TURN if i in joints else L_CURVE
                rid = rule([r[i] for r in ring], share=layer == L_CURVE)
                gp.points.append(GradePoint(ring[k][i], rid, layer))
        for j in range(len(notches[ref])):
            gp.points.append(
                GradePoint(
                    notches[ref][j][0], rule([notches[s][j][0] for s in sizes]), None, A.L_NOTCH
                )
            )
        for j, line in enumerate(internals[ref]):
            for i, xy in enumerate(line):
                gp.points.append(GradePoint(xy, rule([internals[s][j][i] for s in sizes]), L_TURN))
        for j, xy in enumerate(drills[ref]):
            gp.points.append(GradePoint(xy, rule([drills[s][j] for s in sizes]), None))
        pieces[p.name] = gp
    ordered = sorted(rules.items(), key=lambda kv: kv[1])
    return GradeTable(name, sizes, ref, [list(k) for k, _ in ordered], pieces)


# ---------------------------------------------------------------- .rul


def write_rul(table: GradeTable, author: str = "FASHION-LOCAL-AI") -> bytes:
    lines = [
        RUL_VERSION,
        f"AUTHOR: {author}",
        "PRODUCT: FDX",
        "VERSION: 1",
        f"CREATION DATE: {RUL_DATE[0]}",
        f"CREATION TIME: {RUL_DATE[1]}",
        "UNITS: METRIC",
        f"GRADE RULE TABLE: {table.name}",
        f"NUMBER OF SIZES: {len(table.sizes)}",
        f"SIZE LIST: {' '.join(table.sizes)}",
        f"SAMPLE SIZE: {table.sample}",
    ]
    for i, deltas in enumerate(table.rules, start=1):
        lines.append(f"RULE: DELTA {i}")
        pairs = [f"{dx:10.2f},{dy:9.2f}" for dx, dy in deltas]
        for j in range(0, len(pairs), PAIRS_PER_LINE):
            lines.append("".join(pairs[j : j + PAIRS_PER_LINE]))
    lines.append("END")
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


@dataclass
class RuleFile:
    fields: dict[str, str]
    sizes: list[str]
    sample: str
    metric: bool
    rules: dict[int, list[G.Pt]]


def read_rul(data: bytes) -> RuleFile:
    """Tolerant reader: any of comma, space, tab or newline between numbers."""
    text = data.decode("ascii", errors="replace")
    fields: dict[str, str] = {}
    rules: dict[int, list[float]] = {}
    current: list[float] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if m := re.match(r"RULE:\s*DELTA\s+(\d+)", line, re.I):
            current = rules.setdefault(int(m.group(1)), [])
        elif line.upper() == "END":
            break
        elif current is not None:
            current += [float(v) for v in re.split(r"[,\s]+", line) if v]
        elif ":" in line:
            key, _, value = line.partition(":")
            fields[key.strip().upper()] = value.strip()
    sizes = fields.get("SIZE LIST", "").split()
    if not sizes:
        raise ValueError("rule file has no SIZE LIST")
    if (n := fields.get("NUMBER OF SIZES")) and int(n) != len(sizes):
        raise ValueError(f"rule file says {n} sizes but lists {len(sizes)}")
    pairs: dict[int, list[G.Pt]] = {}
    for rid, vals in rules.items():
        if len(vals) != 2 * len(sizes):
            raise ValueError(f"rule {rid} has {len(vals) // 2} pairs, expected {len(sizes)}")
        pairs[rid] = [(vals[i], vals[i + 1]) for i in range(0, len(vals), 2)]
    return RuleFile(
        fields,
        sizes,
        fields.get("SAMPLE SIZE", ""),
        fields.get("UNITS", "METRIC").upper().startswith("METRIC"),
        pairs,
    )


# ---------------------------------------------------------------- graded DXF


def draw_grade_points(blk: Any, gp: GradedPiece, sample: str) -> None:
    for q in gp.points:
        if q.layer is not None:
            blk.add_point(q.xy, dxfattribs={"layer": q.layer})
        e = blk.add_text(
            f"# {q.rule}", height=A.TEXT_HEIGHT_MM / 2, dxfattribs={"layer": q.text_layer}
        )
        e.set_placement(q.xy)
    xs = [x for x, _ in gp.cut[sample]]
    y = min(y for _, y in gp.cut[sample])
    blk.add_line((min(xs), y), (max(xs), y), dxfattribs={"layer": L_RULE})


@dataclass
class GradeInfo:
    points: list[tuple[G.Pt, str]] = field(default_factory=list)  # POINT xy, layer
    rules: list[tuple[G.Pt, str, int]] = field(default_factory=list)  # TEXT xy, layer, id
    reference_lines: int = 0


def _read_grade_info(blk: Any, m: Any) -> GradeInfo:
    info = GradeInfo()
    for e in blk:
        layer, kind = e.dxf.layer, e.dxftype()
        if kind == "POINT" and layer in (L_TURN, L_CURVE):
            info.points.append((A._xy(m, e.dxf.location), layer))
        elif kind == "TEXT" and layer in (L_RULE, A.L_NOTCH) and (r := RULE_TEXT.match(e.dxf.text)):
            info.rules.append((A._xy(m, e.dxf.insert), layer, int(r.group(1))))
        elif kind == "LINE" and layer == L_RULE:
            info.reference_lines += 1
    return info


def _find(xy: G.Pt, items: Sequence[tuple[Any, ...]], layer: str) -> Any:
    for it in items:
        if it[1] == layer and G.dist(it[0], xy) <= SAME_XY_MM:
            return it
    return None


@dataclass
class _Regrade:
    """Moves written points by their rule, as a CAD tool does, for one piece and size."""

    piece: str
    info: GradeInfo
    rules: dict[int, list[G.Pt]]
    k: int
    issues: list[str]

    def move(self, xy: G.Pt, text_layer: str = L_RULE, point: bool = True) -> G.Pt | None:
        if point and not any(G.dist(q, xy) <= SAME_XY_MM for q, _ in self.info.points):
            self.issues.append(f"{self.piece}: no grade point at {_fmt(xy)}")
            return None
        hit = _find(xy, self.info.rules, text_layer)
        if hit is None or hit[2] not in self.rules:
            what = "no rule" if hit is None else f"unknown rule {hit[2]}"
            self.issues.append(f"{self.piece}: {what} at {_fmt(xy)}")
            return None
        dx, dy = self.rules[hit[2]][self.k]
        return (xy[0] + dx, xy[1] + dy)

    def all(self, pts: Sequence[G.Pt], point: bool = True) -> list[G.Pt] | None:
        out = [self.move(q, point=point) for q in pts]
        return [q for q in out if q is not None] if all(out) else None


def _regrade_devs(fp: A.AamaPiece, p: Piece, r: _Regrade, size: str) -> list[float]:
    cut, sew = r.all(fp.boundaries[0]), r.all(fp.sew_lines[0])
    if cut is None or sew is None:
        return []
    devs = [
        A._ring_dev(cut, A._ring(p.cut_line or p.outline)),
        A._ring_dev(sew, A._ring(p.outline)),
    ]
    # A notch is placed by its point on the cut line; CAD tools redraw its direction.
    got = []
    for line in fp.notches:
        start = min(line, key=lambda q: G.dist_point_ring(q, fp.boundaries[0]))
        if (q := r.move(start, A.L_NOTCH, point=False)) is not None:
            got.append(q)
    want = [a for a, _ in A.notch_lines(p, cut if p.cut_line else None)]
    if len(got) != len(want):
        r.issues.append(f"{size} {p.name}: {len(got)} graded notches, expected {len(want)}")
    elif want:
        devs.append(A._nearest_dev(got, want))
    for got_line, il in zip(fp.internals, p.internal_lines, strict=False):
        if (got := r.all(got_line)) is not None:
            devs.append(A._ring_dev(got, [(v.x, v.y) for v in il.line.points]))
    if fp.drills and (drills := r.all(fp.drills, point=False)) is not None:
        devs.append(A._nearest_dev(drills, [(d.x, d.y) for d in p.drill_holes]))
    return devs


def check_graded_dxf(
    data: bytes,
    rul: bytes,
    graded: Mapping[str, PatternIR],
    profile: A.Profile = "aama",
) -> dict[str, Any]:
    """Read the grade points and the rule file back, regrade every size the way a CAD tool
    would, and compare it with the graded IR."""
    issues: list[str] = []
    try:
        rf = read_rul(rul)
    except ValueError as e:
        return {"issues": [f"rule file: {e}"], "ok": False}
    if not rf.metric:
        issues.append("rule file is not METRIC")
    if set(rf.sizes) != set(graded):
        issues.append(f"rule file sizes {rf.sizes} do not match graded sizes {sorted(graded)}")
    if rf.sample not in rf.sizes:
        issues.append(f"sample size {rf.sample!r} is not in the size list")
    f = A.read_production_dxf(data)
    if f.audit_errors:
        issues.append(f"ezdxf audit: {f.audit_errors} error(s)")
    table_name = rf.fields.get("GRADE RULE TABLE")
    if table_name and f"Grade Rule Table: {table_name}" not in f.file_texts:
        issues.append(f"missing file text 'Grade Rule Table: {table_name}'")
    doc = read(io.StringIO(data.decode(A.ENCODING)))
    infos = {
        e.dxf.name: _read_grade_info(doc.blocks.get(e.dxf.name), e.matrix44())
        for e in doc.modelspace()
        if isinstance(e, Insert)
    }
    per_size: dict[str, float] = {}
    for k, size in enumerate(rf.sizes):
        if size not in graded:
            continue
        devs: list[float] = []
        for p in graded[size].pieces:
            fp, info = f.pieces.get(p.name), infos.get(p.name)
            if fp is None or info is None or len(fp.boundaries) != 1 or len(fp.sew_lines) != 1:
                issues.append(f"{p.name}: no block with one boundary and one sew line")
                continue
            if info.reference_lines != 1:
                issues.append(f"{p.name}: needs one layer-5 grade reference line")
            devs += _regrade_devs(fp, p, _Regrade(p.name, info, rf.rules, k, issues), size)
        per_size[size] = round(max(devs, default=0.0), 6)
    max_dev = max(per_size.values(), default=0.0)
    if max_dev > C.TOLERANCE_MM:
        issues.append(f"regraded sizes deviate {max_dev:.4f} mm > {C.TOLERANCE_MM} mm")
    issues = list(dict.fromkeys(issues))
    return {
        "profile": profile,
        "sizes": rf.sizes,
        "sample": rf.sample,
        "rules": len(rf.rules),
        "max_dev_mm": max_dev,
        "per_size_mm": per_size,
        "issues": issues,
        "ok": not issues,
    }


def _fmt(xy: G.Pt) -> str:
    return f"({xy[0]:.2f}, {xy[1]:.2f})"


# ---------------------------------------------------------------- ASTM graded nest


def nest_block(piece: str, size: str) -> str:
    return f"{piece}_{size}"


def write_graded_nest(
    table: GradeTable, graded: Mapping[str, PatternIR], spec: GarmentSpec | None = None
) -> bytes:
    """ASTM graded nest: a block per piece per size, named ``<piece>_<size>``, with
    ``Size Name:`` text, all inserted at (0, 0). Sizes other than the sample carry no notches
    (ASTM D6673: graded blocks have no layers 2-5)."""
    doc = A.new_doc("astm")
    for size in table.sizes:
        for p in graded[size].pieces:
            gp = table.pieces[p.name]
            A.draw_piece(
                doc,
                p,
                graded[size].design_id,
                spec,
                lw=True,
                block=nest_block(p.name, size),
                cut=gp.cut[size],
                sew=gp.sew[size],
                notches=size == table.sample,
                extra_text=[f"Size Name: {size}"],
            )
    A.draw_file_text(doc, graded[table.sample], spec, table.name)
    return A.write_doc(doc)


def check_graded_nest(data: bytes, table: GradeTable, graded: Mapping[str, PatternIR]) -> dict:
    f = A.read_production_dxf(data)
    issues: list[str] = []
    if f.dxfversion != A.VERSIONS["astm"][1]:
        issues.append(f"DXF version {f.dxfversion}, expected {A.VERSIONS['astm'][1]}")
    if f.audit_errors:
        issues.append(f"ezdxf audit: {f.audit_errors} error(s)")
    per_size: dict[str, float] = {}
    for size in table.sizes:
        devs: list[float] = []
        for p in graded[size].pieces:
            block = f.pieces.get(nest_block(p.name, size))
            if block is None:
                issues.append(f"no nest block for {p.name} at {size}")
                continue
            if f"Size Name: {size}" not in block.texts:
                issues.append(f"{p.name} {size}: missing text 'Size Name: {size}'")
            if size != table.sample and (bad := sorted(set(block.layers) & {*GRADE_LAYERS, "4"})):
                issues.append(f"{p.name} {size}: graded block has layers {bad}")
            want = p if size == table.sample else p.model_copy(update={"notches": []})
            sub: list[str] = []
            dev = A._check_piece(block, want, sub, [])
            issues += [f"{size} {m}" for m in sub]
            devs += list(dev.values())
        per_size[size] = round(max(devs, default=0.0), 6)
    max_dev = max(per_size.values(), default=0.0)
    if max_dev > C.TOLERANCE_MM:
        issues.append(f"nest deviates {max_dev:.4f} mm > {C.TOLERANCE_MM} mm")
    return {"max_dev_mm": max_dev, "per_size_mm": per_size, "issues": issues, "ok": not issues}
