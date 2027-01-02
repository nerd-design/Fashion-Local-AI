"""Grading: one hand-edited sample size becomes every size of the designer's size chart.

1. Grade rules come from the block. Each size is drafted with the same design values (a
   parameter keeps the sample's offset from its default), and every node's offset from the
   sample is its rule. Dart points get their own offset.
2. ``grade`` applies the rules to any sample with the same nodes, also a hand-edited one: runs
   between nodes follow by a similarity and marks by the mean-value map, as in reshape.
3. ``check_sizes`` runs the Stage 2 checks on every size and adds the nest checks (sizes in
   order, no node moving back, no run crossing the next size's). Nothing is fixed silently.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace

from fdx_roundtrip import BlockError, block_from_spec
from fdx_schema import (
    DartMove,
    GarmentSpec,
    GradeSize,
    Grading,
    MeasurementName,
    NotchMove,
    PatternIR,
    Piece,
    Size,
    VertexMove,
)
from fdx_schema import Point as Point_
from fdx_schema import curves as K
from fdx_schema import darts as D
from fdx_schema.patternir import Node
from pydantic import ValidationError
from shapely.geometry import LineString, Point

from .reshape import ReshapeError, _reshape_piece, apply_parameters
from .validate import Issue, validate

Pt = tuple[float, float]
M = MeasurementName

REQUIRED = (
    M.BUST,
    M.HIGH_BUST,
    M.WAIST,
    M.HIP,
    M.FRONT_LENGTH,
    M.BACK_LENGTH,
    M.SHOULDER,
    M.NECK,
    M.BICEP,
    M.WRIST,
    M.SLEEVE_LENGTH,
)
# Sane bounds per measurement (mm); outside them the chart is refused.
BOUNDS: dict[MeasurementName, tuple[float, float]] = {
    M.BUST: (600, 1800),
    M.HIGH_BUST: (550, 1700),
    M.WAIST: (450, 1700),
    M.HIP: (650, 1900),
    M.FRONT_LENGTH: (350, 1100),
    M.BACK_LENGTH: (300, 600),
    M.SHOULDER: (80, 220),
    M.NECK: (250, 600),
    M.BICEP: (180, 600),
    M.WRIST: (120, 280),
    M.SLEEVE_LENGTH: (250, 800),
}
GIRTHS = (M.BUST, M.WAIST, M.HIP)
MAX_STEP_MM = 100.0  # a bigger bust step between neighbouring sizes is a warning
MOVE_EPS_MM = 1e-9
NEST_TOLERANCE_MM = 0.1


class GradeError(ValueError):
    pass


# ---------------------------------------------------------------- size chart


def check_chart(chart: Sequence[Size]) -> list[str]:
    """Refuse a chart the block cannot grade (names, bounds, order); return warnings."""
    warnings: list[str] = []
    for s in chart:
        if missing := [m.value for m in REQUIRED if m not in s.measurements]:
            raise GradeError(f"size {s.label!r}: the size chart has no {', '.join(missing)}")
        for m, (lo, hi) in BOUNDS.items():
            v = s.measurements[m]
            if not lo <= v <= hi:
                raise GradeError(
                    f"size {s.label!r}: {m.value} {v:g} mm is outside {lo:g}-{hi:g} mm"
                )
    for a, b in zip(chart, chart[1:], strict=False):
        bust_a, bust_b = a.measurements[M.BUST], b.measurements[M.BUST]
        if bust_b <= bust_a:
            raise GradeError(
                f"sizes are not small to large: bust of {b.label!r} ({bust_b:g} mm) is not "
                f"larger than {a.label!r} ({bust_a:g} mm)"
            )
        if bust_b - bust_a > MAX_STEP_MM:
            warnings.append(
                f"bust grows {bust_b - bust_a:g} mm from {a.label!r} to {b.label!r} "
                f"(more than {MAX_STEP_MM:g})"
            )
        for m in GIRTHS[1:]:
            if b.measurements[m] < a.measurements[m]:
                warnings.append(
                    f"{m.value} gets smaller from {a.label!r} ({a.measurements[m]:g} mm) to "
                    f"{b.label!r} ({b.measurements[m]:g} mm)"
                )
    return warnings


# ---------------------------------------------------------------- grade rules


def _node_pos(ir: PatternIR, piece: str, node: Node) -> Pt:
    q = ir.piece(piece).outline.edge(node[0])[node[1]].start
    return (q.x, q.y)


def _notch_order(piece: Piece) -> dict[str, list[int]]:
    """Per edge, the indices into ``piece.notches`` in order along the edge."""
    edges = dict(piece.outline.edges())
    out: dict[str, list[tuple[float, int]]] = {}
    for i, n in enumerate(piece.notches):
        chain = [s.pts() for s in edges[n.edge_id]]
        out.setdefault(n.edge_id, []).append((K.project(chain, (n.position.x, n.position.y))[0], i))
    return {e: [i for _, i in sorted(v)] for e, v in out.items()}


def anchor(piece: Piece) -> Node:
    """The grade reference of a piece: the corner where the hem meets the centre edge (cf or
    cb), else the highest node (a sleeve-cap peak). Grade rules are relative to it, so the
    layout of the pieces on the sheet does not enter the rules."""
    ids = piece.outline.edge_ids()
    for i, e in enumerate(ids):
        nxt = ids[(i + 1) % len(ids)]
        pair = {e.rsplit(".", 1)[-1], nxt.rsplit(".", 1)[-1]}
        if "hem" in pair and pair & {"cf", "cb"}:
            return (nxt, 0)
    corners = [(e, 0) for e in ids]
    return max(corners, key=lambda n: piece.outline.edge(n[0])[0].start.y)


def _apexes(piece: Piece) -> dict[str, Pt]:
    return {m.name: m.apex for m in D.mouths(piece.outline, piece.internal_lines)}


def _size_values(
    base: PatternIR, sample: PatternIR, values: Mapping[str, float], label: str
) -> tuple[dict[str, float], list[str]]:
    """Each parameter keeps the sample's offset from its default (ease stays the same)."""
    out: dict[str, float] = {}
    warnings: list[str] = []
    for p in base.parameters:
        p0 = sample.parameter(p.name)
        v = values.get(p.name, p0.value) + (p.value - p0.value)
        clamped = min(p.max, max(p.min, v))
        if clamped != v:
            warnings.append(
                f"size {label!r}: {p.name} {v:g} is outside [{p.min:g}, {p.max:g}]; "
                f"clamped to {clamped:g}"
            )
        out[p.name] = clamped
    return out, warnings


def grade_rules(spec: GarmentSpec, values: Mapping[str, float]) -> tuple[Grading, list[str]]:
    """Grade rules for the spec's size chart, with the sample drafted at ``values``."""
    if not spec.size_chart:
        raise GradeError("the spec has no size chart")
    warnings = check_chart(spec.size_chart)

    def drafted(size: Size) -> PatternIR:
        try:
            return block_from_spec(spec.model_copy(update={"size": size}))
        except BlockError as e:
            raise GradeError(f"size {size.label!r}: {e}") from e

    sample_size = next(s for s in spec.size_chart if s.label == spec.size.label)
    base0 = drafted(sample_size)
    try:
        sample = apply_parameters(base0, values)
    except ReshapeError as e:
        raise GradeError(f"sample size {sample_size.label!r}: {e}") from e
    sizes = []
    for size in spec.size_chart:
        base = drafted(size)
        vals, w = _size_values(base, base0, values, size.label)
        warnings += w
        try:
            r = apply_parameters(base, vals)
        except ReshapeError as e:
            raise GradeError(f"size {size.label!r}: {e}") from e
        moves: list[VertexMove] = []
        darts: list[DartMove] = []
        notches: list[NotchMove] = []
        for piece in sample.pieces:
            other = r.piece(piece.name)
            shape = [(e, len(c)) for e, c in piece.outline.edges()]
            if (
                [(e, len(c)) for e, c in other.outline.edges()] != shape
                or r.nodes(piece.name) != sample.nodes(piece.name)
                or set(_apexes(piece)) != set(_apexes(other))
            ):
                raise GradeError(
                    f"size {size.label!r}: piece {piece.name} has a different structure than "
                    f"the sample (for example a bust dart in one size and none in another)"
                )
            ref = anchor(piece)
            a0, b0 = _node_pos(sample, piece.name, ref), _node_pos(r, piece.name, ref)
            t = (b0[0] - a0[0], b0[1] - a0[1])  # the layout shift of this piece
            for e, n in shape:  # every segment joint is a grade point
                for k in range(n):
                    a, b = _node_pos(sample, piece.name, (e, k)), _node_pos(r, piece.name, (e, k))
                    b = (b[0] - t[0], b[1] - t[1])
                    moves.append(
                        VertexMove(
                            piece=piece.name, edge_id=e, at=k, dx=b[0] - a[0], dy=b[1] - a[1]
                        )
                    )
            order, order_r = _notch_order(piece), _notch_order(other)
            if {e: len(v) for e, v in order.items()} != {e: len(v) for e, v in order_r.items()}:
                raise GradeError(
                    f"size {size.label!r}: piece {piece.name} has other notches than the sample"
                )
            for e, idx in order.items():
                for k, (i, j) in enumerate(zip(idx, order_r[e], strict=True)):
                    a, b = piece.notches[i].position, other.notches[j].position
                    dx, dy = b.x - t[0] - a.x, b.y - t[1] - a.y
                    notches.append(NotchMove(piece=piece.name, edge_id=e, k=k, dx=dx, dy=dy))
            after = _apexes(r.piece(piece.name))
            for name, a in _apexes(piece).items():
                b = (after[name][0] - t[0], after[name][1] - t[1])
                if math.dist(a, b) > MOVE_EPS_MM:
                    darts.append(
                        DartMove(piece=piece.name, name=name, dx=b[0] - a[0], dy=b[1] - a[1])
                    )
        if size.label == sample_size.label:
            moves, darts, notches = [], [], []
        sizes.append(
            GradeSize(
                size=size.label,
                moves=moves,
                darts=darts,
                notches=notches,
                girths={g.name: g.body_mm for g in r.girths},
            )
        )
    return Grading(sample=sample_size.label, sizes=sizes), warnings


def with_grading(ir: PatternIR, grading: Grading) -> PatternIR:
    try:
        return PatternIR.model_validate({**ir.model_dump(), "grading": grading.model_dump()})
    except ValidationError as e:
        raise GradeError(f"the grade rules do not fit this pattern: {e}") from e


# ---------------------------------------------------------------- grade a pattern


def grade(ir: PatternIR, size: str) -> PatternIR:
    """The pattern at ``size``: nodes moved by the grade rules, no parameters or grading."""
    if ir.grading is None:
        raise GradeError("the pattern has no grade rules")
    if size not in ir.grading.labels():
        raise GradeError(
            f"size {size!r} is not in the grade rules ({', '.join(ir.grading.labels())})"
        )
    gs = ir.grading.size(size)
    disp: dict[str, dict[Node, Pt]] = {}
    for m in gs.moves:
        disp.setdefault(m.piece, {})[(m.edge_id, m.at)] = (m.dx, m.dy)
    apex: dict[str, dict[str, Pt]] = {}
    for d in gs.darts:
        apex.setdefault(d.piece, {})[d.name] = (d.dx, d.dy)
    notch_moves: dict[tuple[str, str], dict[int, Pt]] = {}
    for n in gs.notches:
        notch_moves.setdefault((n.piece, n.edge_id), {})[n.k] = (n.dx, n.dy)
    pieces = []
    for piece in ir.pieces:
        moved, darts = disp.get(piece.name, {}), apex.get(piece.name, {})
        if not moved and not darts:
            pieces.append(piece)
            continue
        try:
            graded = _reshape_piece(piece, moved, ir.grade_nodes(piece.name), darts)
        except ReshapeError as e:
            raise GradeError(f"size {size!r}: {e}") from e
        pieces.append(_grade_notches(piece, graded, notch_moves))
    girths = [g.model_copy(update={"body_mm": gs.girths.get(g.name, g.body_mm)}) for g in ir.girths]
    data = ir.model_copy(
        update={"pieces": pieces, "parameters": [], "girths": girths, "grading": None}
    ).model_dump()
    try:
        return PatternIR.model_validate(data)
    except ValidationError as e:
        raise GradeError(f"size {size!r}: grading makes an invalid pattern: {e}") from e


def _grade_notches(
    sample: Piece, graded: Piece, moves: Mapping[tuple[str, str], Mapping[int, Pt]]
) -> Piece:
    """Each notch: sample position plus its rule, put back on its graded edge. An edge whose
    notch count differs from the rules (a notch added or deleted by hand) keeps the reshape map;
    the notch checks report it."""
    edges = dict(graded.outline.edges())
    notches = list(graded.notches)
    for e, idx in _notch_order(sample).items():
        rule = moves.get((sample.name, e), {})
        if len(rule) != len(idx):
            continue
        chain = [s.pts() for s in edges[e]]
        for k, i in enumerate(idx):
            p, d = sample.notches[i].position, rule[k]
            q = K.project(chain, (p.x + d[0], p.y + d[1]))[2]
            notches[i] = notches[i].model_copy(update={"position": Point_(x=q[0], y=q[1])})
    return graded.model_copy(update={"notches": notches})


def _runs(piece: Piece, nodes: set[Node]) -> list[tuple[Node, list[Pt]]]:
    """The sewing line cut at the nodes: (start node, flattened points)."""
    flat = [(e, k, sg) for e, chain in piece.outline.edges() for k, sg in enumerate(chain)]
    cuts = [i for i, (e, k, _) in enumerate(flat) if (e, k) in nodes]
    out = []
    for r, lo in enumerate(cuts):
        hi = cuts[r + 1] if r + 1 < len(cuts) else len(flat)
        segs = [sg.pts() for _, _, sg in flat[lo:hi]]
        out.append(((flat[lo][0], flat[lo][1]), K.flatten(segs)))
    return out


def _area(ring: Sequence[Pt]) -> float:
    return abs(
        0.5
        * sum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, list(ring[1:]) + [ring[0]], strict=True)
        )
    )


def _nest_issues(ir: PatternIR, graded: Mapping[str, PatternIR]) -> list[Issue]:
    assert ir.grading is not None
    labels = [s for s in ir.grading.labels() if s in graded]
    issues: list[Issue] = []
    for piece in ir.pieces:
        name = piece.name
        nodes = sorted(ir.nodes(name))
        for a, b in zip(labels, labels[1:], strict=False):
            pa, pb = graded[a].piece(name), graded[b].piece(name)
            area_a, area_b = _area(pa.outline.ring()), _area(pb.outline.ring())
            if area_b < area_a:
                issues.append(
                    Issue(
                        "error",
                        "grade_order",
                        f"{b}: {name} is smaller than in {a} ({area_b / 100:.1f} cm² < "
                        f"{area_a / 100:.1f} cm²)",
                        piece=name,
                        measured=area_b,
                        expected=area_a,
                    )
                )
            runs_a, runs_b = dict(_runs(pa, set(nodes))), dict(_runs(pb, set(nodes)))
            for node, line_a in runs_a.items():
                line_b = runs_b[node]
                la, lb = LineString(line_a), LineString(line_b)
                if la.hausdorff_distance(lb) <= NEST_TOLERANCE_MM:
                    continue
                ends = [Point(line_a[0]), Point(line_a[-1]), Point(line_b[0]), Point(line_b[-1])]
                hit = la.intersection(lb)
                pts = [hit] if isinstance(hit, Point) else list(getattr(hit, "geoms", []))
                gaps = [
                    min(q.distance(e) for e in ends)
                    for q in pts
                    if isinstance(q, Point) and min(q.distance(e) for e in ends) > NEST_TOLERANCE_MM
                ]
                # One crossing is normal growth (the run turns as it grows); two or more mean
                # the larger size folds back over the smaller one.
                if len(gaps) >= 2:
                    issues.append(
                        Issue(
                            "error",
                            "grade_crossing",
                            f"{b}: {name} {node[0]}#{node[1]} crosses size {a} {len(gaps)} times, "
                            f"up to {max(gaps):.1f} mm from the nodes",
                            piece=name,
                            edge=node[0],
                            measured=max(gaps),
                        )
                    )
        for node in nodes:
            pos = [_node_pos(graded[s], name, node) for s in labels]
            steps = [(q[0] - p[0], q[1] - p[1]) for p, q in zip(pos, pos[1:], strict=False)]
            for i in range(1, len(steps)):
                s0, s1 = steps[i - 1], steps[i]
                n0, n1 = math.hypot(*s0), math.hypot(*s1)
                if n0 <= NEST_TOLERANCE_MM or n1 <= NEST_TOLERANCE_MM:
                    continue
                back = -(s0[0] * s1[0] + s0[1] * s1[1]) / n0
                if back > NEST_TOLERANCE_MM:
                    issues.append(
                        Issue(
                            "error",
                            "grade_reversed",
                            f"{labels[i + 1]}: {name} {node[0]}#{node[1]} moves back "
                            f"{back:.1f} mm against the step from {labels[i - 1]} to {labels[i]}",
                            piece=name,
                            edge=node[0],
                            measured=back,
                        )
                    )
    return issues


def check_sizes(ir: PatternIR) -> tuple[dict[str, PatternIR], list[Issue]]:
    """Every size of the grade rules, and the issues: Stage 2 checks per size (messages start
    with the size) plus the nest checks."""
    if ir.grading is None:
        return {}, []
    graded: dict[str, PatternIR] = {}
    issues: list[Issue] = []
    for label in ir.grading.labels():
        try:
            graded[label] = grade(ir, label)
        except GradeError as e:
            issues.append(Issue("error", "grade_invalid", str(e)))
            continue
        if label == ir.grading.sample:
            continue
        issues += [replace(i, message=f"{label}: {i.message}") for i in validate(graded[label])]
    return graded, issues + _nest_issues(ir, graded)
