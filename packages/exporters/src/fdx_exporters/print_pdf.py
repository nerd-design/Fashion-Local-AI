"""True-scale print PDFs: one A0 sheet, a plotter roll, or tiles for A4 / US Letter printers.

Draw once, place many: the packed pattern is one Form XObject (print layers inside). Every page
places it with a translation and a clip window, so each tile holds identical geometry.
Pieces may turn 90 degrees when that saves paper: a shorter roll, one A0 sheet instead of
several, or fewer printed tiles.
Tiled output starts with an overview map. ``/PrintScaling /None`` asks viewers for actual size.
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from fdx_roundtrip import geom as G
from fdx_roundtrip.layout import arrowheads
from fdx_schema import Contour, CubicSeg, GarmentSpec, LineSeg, PatternIR, Piece
from fdx_schema import curves as K
from pypdf import PdfReader

from .aama import notch_lines

PT = 72 / 25.4
MARGIN_MM = 10.0
OVERLAP_MM = 10.0
GAP_MM = 20.0
MAX_TILE_COLS = 12
MAX_TURN_SEARCH = 10
MAX_TILE_TURN_SEARCH = 6  # each combination also tries every column count
PAPERS: dict[str, tuple[float, float]] = {
    "a4": (210.0, 297.0),
    "letter": (215.9, 279.4),
    "a0": (841.0, 1189.0),
}
DEFAULT_PAPERS = ("a4", "letter", "a0", "roll:914")
PRINT_LAYERS = ("CUT", "SEW", "NOTCH", "GRAIN", "INTERNAL", "DRILL", "LABEL", "TEST")
CUT_W, SEW_W, THIN_W = 0.5, 0.25, 0.2
TEST_BLOCK = (86.0, 60.0)
INCH = 25.4
Box = tuple[float, float, float, float]
EPS_MM = 1e-3  # page coordinates are written to 0.0001 pt


# ---------------------------------------------------------------- plan


@dataclass(frozen=True)
class Placement:
    """Layout point = R(angle) * piece point + (tx, ty)."""

    name: str
    angle: float
    tx: float
    ty: float

    def apply(self, p: G.Pt) -> G.Pt:
        c, s = math.cos(self.angle), math.sin(self.angle)
        return (c * p[0] - s * p[1] + self.tx, s * p[0] + c * p[1] + self.ty)


@dataclass(frozen=True)
class Tile:
    row: int
    col: int
    window: Box

    @property
    def label(self) -> str:
        return f"{_row_name(self.row)}{self.col + 1}"


@dataclass
class PrintPlan:
    paper: str
    page_mm: tuple[float, float]
    size_mm: tuple[float, float]
    placements: list[Placement]
    test_at: G.Pt
    tiles: list[Tile] = field(default_factory=list)
    skipped: list[Tile] = field(default_factory=list)
    rows: int = 1
    cols: int = 1

    @property
    def tiled(self) -> bool:
        return bool(self.tiles) and (self.rows > 1 or self.cols > 1)


def _row_name(i: int) -> str:
    name = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        name = chr(65 + r) + name
    return name


def _ring(p: Piece) -> list[G.Pt]:
    c = p.cut_line or p.outline
    pts: list[G.Pt] = []
    for s in c.segments:
        pts.append((s.start.x, s.start.y))
        if isinstance(s, CubicSeg):
            pts += [(s.c1.x, s.c1.y), (s.c2.x, s.c2.y)]
    return pts


def _upright(p: Piece) -> float:
    g = p.grainline
    return math.pi / 2 - math.atan2(g.end.y - g.start.y, g.end.x - g.start.x)


def _rotated_box(p: Piece, angle: float) -> Box:
    c, s = math.cos(angle), math.sin(angle)
    return G.bbox([(c * x - s * y, s * x + c * y) for x, y in _ring(p)])


Packed = tuple[list[Placement], G.Pt, tuple[float, float]]


def _pack(ir: PatternIR, width: float, turned: frozenset[str] = frozenset()) -> Packed:
    """First-fit-decreasing shelves, grainlines vertical (horizontal for ``turned`` pieces),
    test squares packed like a piece."""
    items: list[tuple[str, float, float, float, Box]] = []
    for p in ir.pieces:
        a = _upright(p) + (math.pi / 2 if p.name in turned else 0.0)
        b = _rotated_box(p, a)
        if b[2] - b[0] > width + 1e-9:
            raise ValueError(f"{p.name} is {b[2] - b[0]:.1f} mm wide; paper is {width:.1f} mm")
        items.append((p.name, b[2] - b[0], b[3] - b[1], a, b))
    items.append(("", *TEST_BLOCK, 0.0, (0.0, 0.0, *TEST_BLOCK)))
    items.sort(key=lambda it: (-it[2], it[0]))
    shelves: list[list[Any]] = []  # [used_width, height, [(item, x)]]
    for it in items:
        for sh in shelves:
            if sh[0] + GAP_MM + it[1] <= width:
                sh[2].append((it, sh[0] + GAP_MM))
                sh[0] += GAP_MM + it[1]
                break
        else:
            shelves.append([it[1], it[2], [(it, 0.0)]])
    total_h = sum(sh[1] for sh in shelves) + GAP_MM * (len(shelves) - 1)
    total_w = max(sh[0] for sh in shelves)
    placements, test_at, top = [], (0.0, 0.0), total_h
    for sh in shelves:
        top -= sh[1]
        for (name, _w, _h, angle, box), x in sh[2]:
            if not name:
                test_at = (x, top)
                continue
            placements.append(Placement(name, angle, x - box[0], top - box[1]))
        top -= GAP_MM
    placements.sort(key=lambda pl: [p.name for p in ir.pieces].index(pl.name))
    return placements, test_at, (total_w, total_h)


def _search[T](
    names: list[str],
    score: Callable[[frozenset[str]], tuple[tuple[float, ...], T] | None],
    limit: int = MAX_TURN_SEARCH,
) -> T | None:
    """Best result over which pieces turn 90 degrees (grainline across the paper). Every
    combination for up to ``limit`` pieces, else one piece at a time while it helps. Lower keys
    win; put the number of turned pieces in the key to prefer fewer turns."""
    if len(names) <= limit:
        options = (
            score(frozenset(n for i, n in enumerate(names) if mask >> i & 1))
            for mask in range(1 << len(names))
        )
        found = [r for r in options if r is not None]
        return min(found, key=lambda r: r[0])[1] if found else None
    turned: frozenset[str] = frozenset()
    best = score(turned)
    for n in names:
        r = score(turned | {n})
        if r is not None and (best is None or r[0] < best[0]):
            best, turned = r, turned | {n}
    return best[1] if best else None


def _try_pack(ir: PatternIR, width: float, turned: frozenset[str]) -> Packed | None:
    try:
        return _pack(ir, width, turned)
    except ValueError:
        return None


def _names(ir: PatternIR) -> list[str]:
    return [p.name for p in ir.pieces]


def _item_polys(ir: PatternIR, plan: PrintPlan) -> list[list[G.Pt]]:
    polys = [[pl.apply(q) for q in _ring(ir.piece(pl.name))] for pl in plan.placements]
    x, y = plan.test_at
    w, h = TEST_BLOCK
    return polys + [[(x, y), (x + w, y), (x + w, y + h), (x, y + h)]]


def _hits(poly: Sequence[G.Pt], box: Box) -> bool:
    x0, y0, x1, y1 = box
    if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in poly):
        return True
    rect = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if any(G.point_in_polygon(c, poly) for c in rect):
        return True
    return any(
        _cross(a, b, c, d)
        for a, b in zip(poly, list(poly[1:]) + [poly[0]], strict=True)
        for c, d in zip(rect, rect[1:] + rect[:1], strict=True)
    )


def _cross(a: G.Pt, b: G.Pt, c: G.Pt, d: G.Pt) -> bool:
    def o(p: G.Pt, q: G.Pt, r: G.Pt) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _tiles(
    ir: PatternIR, plan: PrintPlan, printable: tuple[float, float]
) -> tuple[list[Tile], list[Tile], int, int]:
    (w, h), (pw, ph) = plan.size_mm, printable
    sx, sy = pw - OVERLAP_MM, ph - OVERLAP_MM
    cols = max(1, math.ceil((w - OVERLAP_MM) / sx))
    rows = max(1, math.ceil((h - OVERLAP_MM) / sy))
    polys = _item_polys(ir, plan)
    used, empty = [], []
    for r in range(rows):
        for c in range(cols):
            y1 = h - r * sy
            t = Tile(r, c, (c * sx, y1 - ph, c * sx + pw, y1))
            (used if any(_hits(p, t.window) for p in polys) else empty).append(t)
    return used, empty, rows, cols


def _paper(paper: str) -> tuple[float, float] | float:
    """Sheet size ``(w, h)`` in mm, or the roll width for ``roll:<mm>``."""
    if paper.startswith("roll:"):
        return float(paper.split(":", 1)[1])
    if paper not in PAPERS:
        raise ValueError(f"unknown paper {paper!r}; use {', '.join(DEFAULT_PAPERS)} or roll:<mm>")
    return PAPERS[paper]


def _plan_roll(ir: PatternIR, paper: str, roll_mm: float) -> PrintPlan:
    """Shortest roll."""
    width = roll_mm - 2 * MARGIN_MM

    def score(t: frozenset[str]) -> tuple[tuple[float, ...], Packed] | None:
        pk = _try_pack(ir, width, t)
        return None if pk is None else ((round(pk[2][1], 6), len(t), round(pk[2][0], 6)), pk)

    packed = _search(_names(ir), score)
    if packed is None:
        raise ValueError(f"a piece is wider than the {width:.1f} mm printable roll width")
    placements, test_at, (w, h) = packed
    plan = PrintPlan(paper, (roll_mm, h + 2 * MARGIN_MM), (w, h), placements, test_at)
    plan.tiles = [Tile(0, 0, (0.0, 0.0, width, h))]
    return plan


def _plan_sheet(ir: PatternIR, paper: str, sheet: tuple[float, float]) -> PrintPlan | None:
    """One sheet, portrait or landscape, if the layout fits; fewest turned pieces wins."""

    def score(t: frozenset[str]) -> tuple[tuple[float, ...], PrintPlan] | None:
        best: tuple[tuple[float, ...], PrintPlan] | None = None
        for i, page in enumerate((sheet, (sheet[1], sheet[0]))):
            pk = _try_pack(ir, page[0] - 2 * MARGIN_MM, t)
            if pk is None or pk[2][1] > page[1] - 2 * MARGIN_MM:
                continue
            placements, test_at, (w, h) = pk
            plan = PrintPlan(paper, page, (w, h), placements, test_at)
            plan.tiles = [
                Tile(0, 0, (0.0, h - (page[1] - 2 * MARGIN_MM), page[0] - 2 * MARGIN_MM, h))
            ]
            key = (len(t), i, round(h, 6))
            if best is None or key < best[0]:
                best = (key, plan)
        return best

    return _search(_names(ir), score)


def _plan_tiles(ir: PatternIR, paper: str, sheet: tuple[float, float]) -> PrintPlan:
    """Fewest printed tiles over turned pieces and column counts."""
    printable = (sheet[0] - 2 * MARGIN_MM, sheet[1] - 2 * MARGIN_MM)
    step = printable[0] - OVERLAP_MM

    def score(t: frozenset[str]) -> tuple[tuple[float, ...], PrintPlan] | None:
        boxes = [
            _rotated_box(p, _upright(p) + (math.pi / 2 if p.name in t else 0.0)) for p in ir.pieces
        ]
        widest = max([b[2] - b[0] for b in boxes] + [TEST_BLOCK[0]])
        first = max(1, math.ceil((widest - OVERLAP_MM) / step))
        best: tuple[tuple[float, ...], PrintPlan] | None = None
        for cols in range(first, max(first, MAX_TILE_COLS) + 1):
            pk = _try_pack(ir, cols * step + OVERLAP_MM, t)
            if pk is None:
                continue
            cand = PrintPlan(paper, sheet, pk[2], pk[0], pk[1])
            cand.tiles, cand.skipped, cand.rows, cand.cols = _tiles(ir, cand, printable)
            key = (len(cand.tiles), len(t), cols)
            if best is None or key < best[0]:
                best = (key, cand)
        return best

    plan = _search(_names(ir), score, MAX_TILE_TURN_SEARCH)
    assert plan is not None
    return plan


def plan_print(ir: PatternIR, paper: str) -> PrintPlan:
    size = _paper(paper)
    if not isinstance(size, tuple):
        return _plan_roll(ir, paper, size)
    if paper == "a0" and (plan := _plan_sheet(ir, paper, size)) is not None:
        return plan
    return _plan_tiles(ir, paper, size)


# ---------------------------------------------------------------- drawing


def _n(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _txt(s: str) -> str:
    raw = s.encode("cp1252", errors="replace").decode("latin-1")
    return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _Ops(list[str]):
    def line(self, pts: Sequence[G.Pt], closed: bool = False) -> None:
        self.append(f"{_n(pts[0][0])} {_n(pts[0][1])} m")
        self.extend(f"{_n(x)} {_n(y)} l" for x, y in pts[1:])
        self.append("h S" if closed else "S")

    def contour(self, c: Contour) -> None:
        """Closed path with native Bezier curves (``c`` operators)."""
        first = c.segments[0].start
        self.append(f"{_n(first.x)} {_n(first.y)} m")
        for s in c.segments[:-1] + ([] if isinstance(c.segments[-1], LineSeg) else c.segments[-1:]):
            if isinstance(s, CubicSeg):
                pts = (s.c1, s.c2, s.end)
                self.append(" ".join(f"{_n(q.x)} {_n(q.y)}" for q in pts) + " c")
            else:
                self.append(f"{_n(s.end.x)} {_n(s.end.y)} l")
        self.append("h S")

    def rect(self, x: float, y: float, w: float, h: float, op: str = "S") -> None:
        self.append(f"{_n(x)} {_n(y)} {_n(w)} {_n(h)} re {op}")

    def circle(self, c: G.Pt, r: float) -> None:
        k = 4 * (math.sqrt(2) - 1) / 3 * r
        x, y = c
        self.append(f"{_n(x + r)} {_n(y)} m")
        for (x1, y1), (x2, y2), (x3, y3) in (
            ((x + r, y + k), (x + k, y + r), (x, y + r)),
            ((x - k, y + r), (x - r, y + k), (x - r, y)),
            ((x - r, y - k), (x - k, y - r), (x, y - r)),
            ((x + k, y - r), (x + r, y - k), (x + r, y)),
        ):
            self.append(f"{_n(x1)} {_n(y1)} {_n(x2)} {_n(y2)} {_n(x3)} {_n(y3)} c")
        self.append("h S")

    def text(self, s: str, p: G.Pt, size: float) -> None:
        self.append(f"BT /F1 {_n(size)} Tf {_n(p[0])} {_n(p[1])} Td ({_txt(s)}) Tj ET")


def _label_lines(p: Piece, design_id: str, spec: GarmentSpec | None) -> list[str]:
    lines = [p.name]
    if spec is not None:
        lines.append(f"Size {spec.size.label}")
    lines.append(f"Cut {p.cut_count}" + (" (mirrored pair)" if p.mirrored else ""))
    return lines + [design_id]


def _piece_ops(p: Piece, layer: str, design_id: str, spec: GarmentSpec | None) -> _Ops:
    o = _Ops()
    if layer == "CUT":
        o.append(f"{_n(CUT_W)} w [] 0 d")
        o.contour(p.cut_line or p.outline)
    elif layer == "SEW":
        o.append(f"{_n(SEW_W)} w [3 1.5] 0 d")
        o.contour(p.outline)
    elif layer == "NOTCH":
        o.append(f"{_n(CUT_W)} w [] 0 d")
        for a, b in notch_lines(p):
            o.line([a, b])
    elif layer == "GRAIN":
        o.append(f"{_n(SEW_W)} w [] 0 d")
        a, b = (p.grainline.start.x, p.grainline.start.y), (p.grainline.end.x, p.grainline.end.y)
        o.line([a, b])
        for head in arrowheads(a, b):
            o.line(head)
    elif layer == "INTERNAL":
        o.append(f"{_n(SEW_W)} w [] 0 d")
        for il in p.internal_lines:
            o.line([(q.x, q.y) for q in il.line.points], il.line.closed)
    elif layer == "DRILL":
        o.append(f"{_n(SEW_W)} w [] 0 d")
        for d in p.drill_holes:
            o.circle((d.x, d.y), 1.5)
            o.line([(d.x - 3, d.y), (d.x + 3, d.y)])
            o.line([(d.x, d.y - 3), (d.x, d.y + 3)])
    elif layer == "LABEL":
        at = (
            (p.labels[0].position.x, p.labels[0].position.y)
            if p.labels
            else G.centroid(_ring_dense(p.outline))
        )
        for i, t in enumerate(_label_lines(p, design_id, spec)):
            o.text(t, (at[0], at[1] - i * 9), 7 if i == 0 else 5)
    return o


CURVE_TOL_MM = 0.05


def _ring_dense(c: Any) -> list[G.Pt]:
    return c.ring()


def _test_ops(at: G.Pt) -> _Ops:
    x, y = at
    o = _Ops()
    o.append(f"{_n(SEW_W)} w [] 0 d")
    o.rect(x, y + 10, 50, 50)
    o.rect(x + 60, y + 10, INCH, INCH)
    o.text("50 mm - measure me", (x, y + 4), 3.5)
    o.text("1 in", (x + 60, y + 4), 3.5)
    return o


def _form_content(ir: PatternIR, plan: PrintPlan, spec: GarmentSpec | None) -> bytes:
    o = _Ops([f"{_n(PT)} 0 0 {_n(PT)} 0 0 cm", "1 J 1 j 0 0 0 RG 0 0 0 rg"])
    for i, layer in enumerate(PRINT_LAYERS, start=1):
        o.append(f"/OC /OC{i} BDC")
        if layer == "TEST":
            o += _test_ops(plan.test_at)
        for pl in plan.placements:
            body = _piece_ops(ir.piece(pl.name), layer, ir.design_id, spec)
            if not body:
                continue
            c, s = math.cos(pl.angle), math.sin(pl.angle)
            o.append(f"q {_n(c)} {_n(s)} {_n(-s)} {_n(c)} {_n(pl.tx)} {_n(pl.ty)} cm")
            o += body
            o.append("Q")
        o.append("EMC")
    return ("\n".join(o) + "\n").encode("latin-1")


def _place(window: Box, at_mm: G.Pt) -> str:
    """Clip to the window (page mm at ``at_mm``) and show the pattern form inside it."""
    x0, y0, x1, y1 = window
    cx, cy = at_mm
    return (
        f"q {_n(cx * PT)} {_n(cy * PT)} {_n((x1 - x0) * PT)} {_n((y1 - y0) * PT)} re W n "
        f"1 0 0 1 {_n((cx - x0) * PT)} {_n((cy - y0) * PT)} cm /P Do Q"
    )


def _mm(o: _Ops) -> str:
    return f"q {_n(PT)} 0 0 {_n(PT)} 0 0 cm 0.6 0.6 0.6 RG\n" + "\n".join(o) + "\nQ"


def _tile_page(plan: PrintPlan, t: Tile, design_id: str, legend: str = "") -> bytes:
    pw, ph = plan.page_mm
    x0, y0, x1, y1 = t.window
    done = {(u.row, u.col) for u in plan.tiles}
    under = _Ops(["0.88 g"])
    if (t.row, t.col + 1) in done:
        under.rect(MARGIN_MM + (x1 - x0) - OVERLAP_MM, MARGIN_MM, OVERLAP_MM, y1 - y0, "f")
    if (t.row + 1, t.col) in done:
        under.rect(MARGIN_MM, MARGIN_MM, x1 - x0, OVERLAP_MM, "f")
    over = _Ops([f"{_n(THIN_W)} w"])
    over.rect(MARGIN_MM, MARGIN_MM, x1 - x0, y1 - y0)
    for px, py in _marks(plan):
        if x0 <= px <= x1 and y0 <= py <= y1:
            cx, cy = MARGIN_MM + px - x0, MARGIN_MM + py - y0
            over.circle((cx, cy), 3)
            over.line([(cx - 4, cy), (cx + 4, cy)])
            over.line([(cx, cy - 4), (cx, cy + 4)])
    over.append("0 g")
    over.text(
        f"row {_row_name(t.row)} col {t.col + 1}   ({t.label})   {design_id}",
        (MARGIN_MM, ph - MARGIN_MM + 3),
        3,
    )
    for dr, dc, at in (
        (-1, 0, (pw / 2, ph - MARGIN_MM + 3)),
        (1, 0, (pw / 2, 3)),
        (0, -1, (2, ph / 2)),
        (0, 1, (pw - MARGIN_MM + 2, ph / 2)),
    ):
        if (t.row + dr, t.col + dc) in done:
            over.text(Tile(t.row + dr, t.col + dc, t.window).label, at, 3)
    body = "\n".join([_mm(under), _place(t.window, (MARGIN_MM, MARGIN_MM)), _mm(over)])
    return (body + "\n" + legend).encode("latin-1")


def _marks(plan: PrintPlan) -> list[G.Pt]:
    """Alignment marks in layout mm, centred in every shared 10 mm strip, so both neighbours
    print them at the same place on the pattern."""
    x0, y0, x1, y1 = plan.tiles[0].window
    pw, ph = x1 - x0, y1 - y0
    sx, sy = pw - OVERLAP_MM, ph - OVERLAP_MM
    top = plan.size_mm[1]
    out = []
    for c in range(1, plan.cols):
        for r in range(plan.rows):
            lo = top - r * sy - ph
            out += [(c * sx + OVERLAP_MM / 2, lo + ph * f) for f in (0.25, 0.75)]
    for r in range(1, plan.rows):
        for c in range(plan.cols):
            out += [(c * sx + pw * f, top - r * sy - OVERLAP_MM / 2) for f in (0.25, 0.75)]
    return out


def _single_page(plan: PrintPlan, legend: str = "") -> bytes:
    body = _place(plan.tiles[0].window, (MARGIN_MM, MARGIN_MM)) + "\n" + legend
    return body.encode("latin-1")


def _map_page(plan: PrintPlan, ir: PatternIR, legend: str = "") -> bytes:
    pw, ph = plan.page_mm
    head = 50.0
    every = plan.tiles + plan.skipped
    bx0, by0 = min(t.window[0] for t in every), min(t.window[1] for t in every)
    bx1, by1 = max(t.window[2] for t in every), max(t.window[3] for t in every)
    s = min((pw - 2 * MARGIN_MM) / (bx1 - bx0), (ph - 2 * MARGIN_MM - head) / (by1 - by0))
    ox = MARGIN_MM - bx0 * s
    oy = ph - MARGIN_MM - head - (by1 - by0) * s - by0 * s
    o = _Ops(["0 g"])
    name = "A0 sheets" if plan.paper == "a0" else f"{plan.paper.upper()} pages"
    lines = [
        f"{ir.design_id}  -  {len(plan.tiles)} {name} ({plan.rows} rows x {plan.cols} cols)",
        "Print at 100 % / actual size. Do not use 'fit to page'.",
        "Check the 50 mm and 1 in squares with a ruler before you cut.",
        "Trim one edge, overlap the grey 10 mm strip, match the circle marks.",
        "Grey tiles are empty and are not printed.",
    ]
    for i, t in enumerate(lines):
        o.text(t, (MARGIN_MM, ph - MARGIN_MM - 6 - i * 7), 5 if i == 0 else 3.5)
    o.append(f"{_n(THIN_W)} w")
    for t in plan.skipped:
        x0, y0, x1, y1 = t.window
        o.append("0.85 g")
        o.rect(ox + x0 * s, oy + y0 * s, (x1 - x0) * s, (y1 - y0) * s, "f")
    o.append("0.3 G 0 g")
    for t in plan.tiles + plan.skipped:
        x0, y0, x1, y1 = t.window
        o.rect(ox + x0 * s, oy + y0 * s, (x1 - x0) * s, (y1 - y0) * s)
        o.text(t.label, (ox + x0 * s + 1.5, oy + y1 * s - 4.5), 3)
    form = f"q {_n(s)} 0 0 {_n(s)} {_n(ox * PT)} {_n(oy * PT)} cm /P Do Q"
    body = f"q {_n(PT)} 0 0 {_n(PT)} 0 0 cm\n" + "\n".join(o) + "\nQ\n" + form
    return (body + "\n" + legend).encode("latin-1")


def _stream(extra: str, content: bytes) -> bytes:
    return f"<< {extra}/Length {len(content)} >>\nstream\n".encode() + content + b"endstream"


def write_print_pdf(ir: PatternIR, paper: str = "a4", spec: GarmentSpec | None = None) -> bytes:
    plan = plan_print(ir, paper)
    return _write(ir, plan, paper, _form_content(ir, plan, spec))


def _write(ir: PatternIR, plan: PrintPlan, paper: str, form: bytes, legend: str = "") -> bytes:
    pages: list[tuple[tuple[float, float], bytes]] = []
    if plan.tiled:
        pages.append((plan.page_mm, _map_page(plan, ir, legend)))
        pages += [(plan.page_mm, _tile_page(plan, t, ir.design_id, legend)) for t in plan.tiles]
    else:
        pages.append((plan.page_mm, _single_page(plan, legend)))

    n_ocg = len(PRINT_LAYERS)
    first_ocg, first_page = 6, 6 + n_ocg
    ocg_refs = " ".join(f"{first_ocg + i} 0 R" for i in range(n_ocg))
    props = " ".join(f"/OC{i + 1} {first_ocg + i} 0 R" for i in range(n_ocg))
    kids = " ".join(f"{first_page + 2 * i} 0 R" for i in range(len(pages)))
    w, h = plan.size_mm
    objects: list[bytes] = [
        f"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> "
        f"/OCProperties << /OCGs [{ocg_refs}] /D << /Name (print) /Order [{ocg_refs}] "
        f"/ON [{ocg_refs}] >> >> >>".encode(),
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        _stream(
            f"/Type /XObject /Subtype /Form /BBox [0 0 {_n(w * PT)} {_n(h * PT)}] "
            f"/Resources << /Font << /F1 3 0 R >> /Properties << {props} >> >> ",
            form,
        ),
        f"<< /Title ({ir.design_id} {paper}) /Keywords ({ir.design_id}) "
        f"/Producer (fdx) >>".encode(),
    ]
    objects += [f"<< /Type /OCG /Name ({name}) >>".encode() for name in PRINT_LAYERS]
    for i, ((pw, ph), content) in enumerate(pages):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(pw * PT)} {_n(ph * PT)}] "
            f"/Contents {first_page + 2 * i + 1} 0 R /Resources << /Font << /F1 3 0 R >> "
            f"/XObject << /P 4 0 R >> >> >>".encode()
        )
        objects.append(_stream("", content))

    out = io.BytesIO()
    out.write(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


# ---------------------------------------------------------------- check

_PLACE_RE = re.compile(r"q (\S+) (\S+) (\S+) (\S+) re W n 1 0 0 1 (\S+) (\S+) cm /P Do Q")


def _windows(content: str) -> list[Box]:
    out = []
    for m in _PLACE_RE.finditer(content):
        cx, cy, w, h, tx, ty = (float(v) / PT for v in m.groups())
        out.append((cx - tx, cy - ty, cx - tx + w, cy - ty + h))
    return out


def _samples(poly: Sequence[G.Pt], step: float = 5.0) -> list[G.Pt]:
    pts = []
    for a, b in zip(poly, list(poly[1:]) + [poly[0]], strict=True):
        n = max(1, math.ceil(G.dist(a, b) / step))
        pts += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    return pts


def _layer_paths(form: str, layer: str) -> list[list[K.Seg]]:
    """Closed paths per placement block in one layer of the pattern form (piece mm)."""
    tag = f"/OC /OC{PRINT_LAYERS.index(layer) + 1} BDC"
    inside = False
    blocks: list[list[K.Seg]] = []
    start = pen = (0.0, 0.0)
    for ln in form.splitlines():
        if ln == tag:
            inside = True
            continue
        if not inside:
            continue
        if ln == "EMC":
            break
        t = ln.split()
        if ln.startswith("q ") and t[-1] == "cm":
            blocks.append([])
        elif t and t[-1] == "m":
            start = pen = (float(t[0]), float(t[1]))
        elif t and t[-1] == "l":
            q = (float(t[0]), float(t[1]))
            blocks[-1].append((pen, q))
            pen = q
        elif t and t[-1] == "c":
            v = [float(x) for x in t[:6]]
            q = (v[4], v[5])
            blocks[-1].append((pen, (v[0], v[1]), (v[2], v[3]), q))
            pen = q
        elif ln == "h S" and G.dist(pen, start) > 0:
            blocks[-1].append((pen, start))
    return blocks


def _curve_dev(found: list[K.Seg], want: Contour) -> float:
    """Largest control-point distance, segment by segment (a bound on the curve distance)."""
    segs = [q.pts() for q in want.segments]
    if len(found) != len(segs) or any(len(a) != len(b) for a, b in zip(found, segs, strict=True)):
        return math.inf
    return max(
        G.dist(p, q) for a, b in zip(found, segs, strict=True) for p, q in zip(a, b, strict=True)
    )


def check_print_pdf(data: bytes, ir: PatternIR, paper: str = "a4") -> dict[str, Any]:
    """Page sizes, coverage of every piece by the tile windows, 10 mm overlaps, layers and
    ``/PrintScaling /None``."""
    plan = plan_print(ir, paper)
    pieces = [ir.piece(pl.name) for pl in plan.placements]
    return _check(data, plan, paper, _item_polys(ir, plan), {"CUT": pieces, "SEW": pieces})


def _check(
    data: bytes,
    plan: PrintPlan,
    paper: str,
    polys: list[list[G.Pt]],
    expect: dict[str, list[Piece]],
) -> dict[str, Any]:
    reader = PdfReader(io.BytesIO(data), strict=True)
    root: Any = reader.trailer["/Root"]
    issues: list[str] = []
    if str(root.get("/ViewerPreferences", {}).get("/PrintScaling")) != "/None":
        issues.append("PrintScaling is not /None")
    ocgs = [str(o.get_object()["/Name"]) for o in root["/OCProperties"]["/OCGs"]]
    if ocgs != list(PRINT_LAYERS):
        issues.append(f"layers {ocgs}")
    size = _paper(paper)
    windows: list[Box] = []
    forms = set()
    for i, page in enumerate(reader.pages):
        w_mm, h_mm = float(page.mediabox.width) / PT, float(page.mediabox.height) / PT
        if not isinstance(size, tuple):
            ok = abs(w_mm - size) < 1e-3
        else:
            ok = {round(w_mm, 2), round(h_mm, 2)} == {round(size[0], 2), round(size[1], 2)}
        if not ok:
            issues.append(f"page {i + 1} is {w_mm:.2f} x {h_mm:.2f} mm")
        res: Any = page["/Resources"]
        xo: Any = res["/XObject"]
        forms.add(xo["/P"].indirect_reference.idnum)
        windows += _windows(page.get_contents().get_data().decode("latin-1"))  # type: ignore[union-attr]
    if len(forms) != 1:
        issues.append(f"{len(forms)} pattern forms; expected one shared form")
    expected_pages = len(plan.tiles) + (1 if plan.tiled else 0)
    if len(reader.pages) != expected_pages:
        issues.append(f"{len(reader.pages)} pages, expected {expected_pages}")
    uncovered = 0
    for poly in polys:
        for x, y in _samples(poly):
            if not any(
                a - EPS_MM <= x <= c + EPS_MM and b - EPS_MM <= y <= d + EPS_MM
                for a, b, c, d in windows
            ):
                uncovered += 1
    if uncovered:
        issues.append(f"{uncovered} pattern sample point(s) on no page")
    overlaps = set()
    for a in windows:
        for b in windows:
            if a == b:
                continue
            if abs(a[1] - b[1]) < EPS_MM and a[0] < b[0] < a[2]:
                overlaps.add(a[2] - b[0])
            if abs(a[0] - b[0]) < EPS_MM and b[1] < a[1] < b[3]:
                overlaps.add(b[3] - a[1])
    if any(abs(v - OVERLAP_MM) > EPS_MM for v in overlaps):
        issues.append(f"tile overlaps {sorted(overlaps)} mm, expected {OVERLAP_MM}")
    res0: Any = reader.pages[0]["/Resources"]
    form_obj: Any = res0["/XObject"]["/P"].get_object()
    form = form_obj.get_data().decode("latin-1")
    curve_dev = 0.0
    for layer, pieces in expect.items():
        blocks = _layer_paths(form, layer)
        if len(blocks) != len(pieces):
            issues.append(f"{layer}: {len(blocks)} piece paths, expected {len(pieces)}")
            continue
        for piece, found in zip(pieces, blocks, strict=True):
            want = piece.outline if layer == "SEW" else (piece.cut_line or piece.outline)
            curve_dev = max(curve_dev, _curve_dev(found, want))
    if curve_dev > CURVE_TOL_MM:
        issues.append(f"piece outlines deviate {curve_dev:.4f} mm from the IR curves")
    return {
        "paper": paper,
        "pages": len(reader.pages),
        "tiles": len(plan.tiles),
        "skipped": [t.label for t in plan.skipped],
        "grid": [plan.rows, plan.cols],
        "page_mm": [round(v, 2) for v in plan.page_mm],
        "curve_dev_mm": round(curve_dev, 6),
        "ok": not issues,
        "issues": issues,
    }


# ---------------------------------------------------------------- nested sizes

SIZE_COLOURS: tuple[tuple[float, float, float], ...] = (
    (0.298, 0.471, 0.659),
    (0.957, 0.522, 0.094),
    (0.329, 0.635, 0.294),
    (0.894, 0.341, 0.341),
    (0.447, 0.718, 0.698),
    (0.698, 0.475, 0.635),
    (0.616, 0.459, 0.376),
    (0.600, 0.600, 0.000),
)
NESTED_LAYERS = ("CUT", "NOTCH")  # every size; other layers show the sample only
NESTED_W = 0.35


def size_colours(sizes: Sequence[str], sample: str) -> dict[str, tuple[float, float, float]]:
    """Black for the sample, then a distinct colour per size (small to large)."""
    others = [s for s in sizes if s != sample]
    out = {s: SIZE_COLOURS[i % len(SIZE_COLOURS)] for i, s in enumerate(others)}
    return out | {sample: (0.0, 0.0, 0.0)}


def _hull(pts: Sequence[G.Pt]) -> list[G.Pt]:
    ps = sorted(set(pts))

    def half(seq: Sequence[G.Pt]) -> list[G.Pt]:
        h: list[G.Pt] = []
        for p in seq:
            while (
                len(h) >= 2
                and (
                    (h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                    - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])
                )
                <= 0
            ):
                h.pop()
            h.append(p)
        return h[:-1]

    return half(ps) + half(ps[::-1])


def _envelope(sample: PatternIR, graded: dict[str, PatternIR]) -> PatternIR:
    """The sample with each cut line replaced by the hull of every size, for layout only."""
    pieces = []
    for p in sample.pieces:
        pts = [q for g in graded.values() for q in _ring(g.piece(p.name))]
        hull = _hull(pts)
        segs = [
            {"kind": "line", "start": {"x": a[0], "y": a[1]}, "end": {"x": b[0], "y": b[1]}}
            for a, b in zip(hull, hull[1:] + hull[:1], strict=True)
        ]
        hull_line = Contour.model_validate({"segments": segs})
        pieces.append(p.model_copy(update={"cut_line": hull_line}))
    return sample.model_copy(update={"pieces": pieces})


def _legend(
    colours: dict[str, tuple[float, float, float]], sizes: Sequence[str], sample: str
) -> str:
    o = _Ops([f"{_n(SEW_W)} w"])
    x = MARGIN_MM
    o.append("0 g")
    o.text("Sizes:", (x, 3), 3)
    x += 11
    for s in sizes:
        r, g, b = colours[s]
        o.append(f"{_n(r)} {_n(g)} {_n(b)} RG {_n(r)} {_n(g)} {_n(b)} rg")
        o.append(f"{_n(CUT_W)} w")
        o.line([(x, 4), (x + 6, 4)])
        label = f"{s} (sample)" if s == sample else s
        o.text(label, (x + 7.5, 3), 3)
        x += 10 + 1.6 * len(label)
    return _mm(o) + "\n"


def _nested_form(
    sample: PatternIR,
    graded: dict[str, PatternIR],
    sizes: Sequence[str],
    ref: str,
    plan: PrintPlan,
    spec: GarmentSpec | None,
    colours: dict[str, tuple[float, float, float]],
) -> bytes:
    o = _Ops([f"{_n(PT)} 0 0 {_n(PT)} 0 0 cm", "1 J 1 j 0 0 0 RG 0 0 0 rg"])
    order = [s for s in sizes if s != ref] + [ref]  # the sample on top
    for i, layer in enumerate(PRINT_LAYERS, start=1):
        o.append(f"/OC /OC{i} BDC")
        if layer == "TEST":
            o += _test_ops(plan.test_at)
        for size in order if layer in NESTED_LAYERS else [ref]:
            r, g, b = colours[size]
            for pl in plan.placements:
                body = _piece_ops(graded[size].piece(pl.name), layer, sample.design_id, spec)
                if not body:
                    continue
                c, s = math.cos(pl.angle), math.sin(pl.angle)
                o.append(f"q {_n(c)} {_n(s)} {_n(-s)} {_n(c)} {_n(pl.tx)} {_n(pl.ty)} cm")
                o.append(body[0])
                if layer in NESTED_LAYERS:
                    o.append(f"{_n(r)} {_n(g)} {_n(b)} RG")
                    if size != ref:
                        o.append(f"{_n(NESTED_W)} w")
                o += body[1:]
                o.append("Q")
        o.append("EMC")
    return ("\n".join(o) + "\n").encode("latin-1")


def _nested_label(spec: GarmentSpec | None, sizes: Sequence[str]) -> GarmentSpec | None:
    if spec is None:
        return None
    label = f"{sizes[0]}-{sizes[-1]} nested"
    return spec.model_copy(update={"size": spec.size.model_copy(update={"label": label})})


def write_nested_pdf(
    sample: PatternIR,
    graded: dict[str, PatternIR],
    paper: str = "a0",
    spec: GarmentSpec | None = None,
) -> bytes:
    """Every size on one layout at true scale: the cut lines and notches of each size in its
    colour (sample black, on top), the other layers for the sample, a size legend per page."""
    if sample.grading is None:
        raise ValueError("the pattern has no grade rules")
    sizes, ref = sample.grading.labels(), sample.grading.sample
    plan = plan_print(_envelope(sample, graded), paper)
    colours = size_colours(sizes, ref)
    form = _nested_form(sample, graded, sizes, ref, plan, _nested_label(spec, sizes), colours)
    return _write(sample, plan, paper, form, _legend(colours, sizes, ref))


def check_nested_pdf(
    data: bytes, sample: PatternIR, graded: dict[str, PatternIR], paper: str = "a0"
) -> dict[str, Any]:
    """The print checks, with every size's cut line compared with its graded IR."""
    assert sample.grading is not None
    sizes, ref = sample.grading.labels(), sample.grading.sample
    env = _envelope(sample, graded)
    plan = plan_print(env, paper)
    order = [s for s in sizes if s != ref] + [ref]
    cut = [graded[s].piece(pl.name) for s in order for pl in plan.placements]
    sew = [graded[ref].piece(pl.name) for pl in plan.placements]
    report = _check(data, plan, paper, _item_polys(env, plan), {"CUT": cut, "SEW": sew})
    return report | {"sizes": sizes}
