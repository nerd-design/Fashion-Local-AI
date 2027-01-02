"""Production DXF in the AAMA / ASTM D6673 layer convention (rules: ``packages/exporters/AAMA.md``).

One BLOCK per piece, geometry in IR millimetres, one INSERT per block at (0, 0). Numeric layers:
1 cut line + piece text, 2 / 3 grade points, 4 notches (LINE from the cut line inward), 5 rule
numbers and grade reference line, 7 grain, 8 internal lines, 13 drill points, 14 sew line,
19 file text.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from ezdxf._options import options as ezdxf_options
from ezdxf.document import CREATED_BY_EZDXF, Drawing
from ezdxf.entities.insert import Insert
from ezdxf.filemanagement import read
from ezdxf.layouts.blocklayout import BlockLayout
from ezdxf.math import Matrix44
from fdx_roundtrip import geom as G
from fdx_roundtrip.layout import frame, notch_segment
from fdx_schema import Contour, GarmentSpec, PatternIR, Piece
from fdx_schema import curves as K
from fdx_schema import rtvc as C

if TYPE_CHECKING:
    from .grading import GradeTable

Profile = Literal["aama", "astm"]
VERSIONS: dict[Profile, tuple[str, str]] = {"aama": ("R12", "AC1009"), "astm": ("R2000", "AC1015")}

L_CUT, L_NOTCH, L_GRAIN, L_INTERNAL, L_DRILL, L_SEW, L_TEXT = "1", "4", "7", "8", "13", "14", "19"
PIECE_LAYERS = {L_CUT, L_NOTCH, "6", L_GRAIN, L_INTERNAL, "11", L_DRILL, L_SEW, "15"}
GRADE_LAYERS = {"2", "3", "5"}  # grade points (turn, curve) and rule numbers
TEXT_HEIGHT_MM = 2.5
LINE_PITCH_MM = 4.0
ON_BOUNDARY_MM = 0.01
ENCODING = "cp1252"


# ---------------------------------------------------------------- writer


def _ring(c: Contour) -> list[G.Pt]:
    return c.ring()


def _ray_hit(p: G.Pt, d: G.Pt, ring: Sequence[G.Pt]) -> G.Pt | None:
    """Nearest intersection of the ray ``p + t*d`` (t > 0) with a closed ring."""
    best: float | None = None
    for a, b in zip(ring, list(ring[1:]) + [ring[0]], strict=True):
        ex, ey = b[0] - a[0], b[1] - a[1]
        den = d[0] * ey - d[1] * ex
        if abs(den) < 1e-12:
            continue
        wx, wy = a[0] - p[0], a[1] - p[1]
        t = (wx * ey - wy * ex) / den
        u = (wx * d[1] - wy * d[0]) / den
        if t > 1e-9 and -1e-9 <= u <= 1 + 1e-9 and (best is None or t < best):
            best = t
    return None if best is None else (p[0] + best * d[0], p[1] + best * d[1])


def notch_lines(piece: Piece, boundary: Sequence[G.Pt] | None = None) -> list[tuple[G.Pt, G.Pt]]:
    """Each IR notch (on the sew line) projected outward to the cut line (or the written
    ``boundary``), then drawn inward."""
    if boundary is None and piece.cut_line:
        boundary = _ring(piece.cut_line)
    out = []
    for n in piece.notches:
        p, q = notch_segment(piece, n)
        d = ((q[0] - p[0]) / n.depth_mm, (q[1] - p[1]) / n.depth_mm)
        start = (_ray_hit(p, d, boundary) if boundary else None) or p
        out.append((start, (start[0] - d[0] * n.depth_mm, start[1] - d[1] * n.depth_mm)))
    return out


def piece_text(piece: Piece, design_id: str, spec: GarmentSpec | None) -> list[str]:
    lines = [f"Piece Name: {piece.name}"]
    if spec is not None:
        lines.append(f"Size: {spec.size.label}")
    lines.append(f"Quantity: {piece.cut_count}")
    if spec is not None and spec.materials:
        lines.append(f"Material: {spec.materials[0].name}")
    lines.append(f"Annotation: {design_id}")
    if piece.mirrored:
        lines.append("Annotation: MIRRORED PAIR")
    return lines


def file_text(ir: PatternIR, spec: GarmentSpec | None, rule_table: str | None = None) -> list[str]:
    lines = []
    if spec is not None:
        lines += [f"Style Name: {spec.name}", f"Sample Size: {spec.size.label}"]
    elif ir.grading is not None:
        lines.append(f"Sample Size: {ir.grading.sample}")
    if rule_table is not None:
        lines.append(f"Grade Rule Table: {rule_table}")
    return lines + ["Units: METRIC", f"Annotation: {ir.design_id}", "Author: fdx"]


def _poly(blk: Any, pts: Sequence[G.Pt], closed: bool, layer: str, lw: bool) -> None:
    attribs = {"layer": layer}
    if lw:
        blk.add_lwpolyline(pts, format="xy", close=closed, dxfattribs=attribs)
    else:
        blk.add_polyline2d(pts, close=closed, dxfattribs=attribs)


def _texts(blk: Any, lines: Iterable[str], at: G.Pt, layer: str) -> None:
    for i, t in enumerate(lines):
        e = blk.add_text(t, height=TEXT_HEIGHT_MM, dxfattribs={"layer": layer})
        e.set_placement((at[0], at[1] - i * LINE_PITCH_MM))


def new_doc(profile: Profile, graded: bool = False) -> Drawing:
    doc = Drawing.new(VERSIONS[profile][0])  # unlike ezdxf.new(): no $INSUNITS, R12 lacks it
    doc.ezdxf_metadata()[CREATED_BY_EZDXF] = "fdx"
    if profile != "aama":
        doc.header["$INSUNITS"] = C.DXF_INSUNITS_MM
        doc.header["$MEASUREMENT"] = 1
    for name in sorted({*PIECE_LAYERS, *(GRADE_LAYERS if graded else ()), L_TEXT}, key=int):
        doc.layers.add(name, color=7)
    doc.header["$CLAYER"] = L_CUT
    return doc


def draw_piece(
    doc: Drawing,
    p: Piece,
    design_id: str,
    spec: GarmentSpec | None,
    lw: bool,
    block: str | None = None,
    cut: Sequence[G.Pt] | None = None,
    sew: Sequence[G.Pt] | None = None,
    notches: bool = True,
    extra_text: Sequence[str] = (),
) -> BlockLayout:
    """One piece block and its INSERT at (0, 0). ``cut`` / ``sew`` override the flattened
    rings (graded output uses vertices shared by every size)."""
    name = block or p.name
    blk = doc.blocks.new(name, base_point=(0, 0))
    _poly(blk, cut or _ring(p.cut_line or p.outline), True, L_CUT, lw)
    _poly(blk, sew or _ring(p.outline), True, L_SEW, lw)
    for il in p.internal_lines:
        _poly(blk, [(q.x, q.y) for q in il.line.points], il.line.closed, L_INTERNAL, lw)
    if notches:
        for a, b in notch_lines(p, cut if p.cut_line else None):
            blk.add_line(a, b, dxfattribs={"layer": L_NOTCH})
    g = p.grainline
    blk.add_line((g.start.x, g.start.y), (g.end.x, g.end.y), dxfattribs={"layer": L_GRAIN})
    for d in p.drill_holes:
        blk.add_point((d.x, d.y), dxfattribs={"layer": L_DRILL})
    at = (
        (p.labels[0].position.x, p.labels[0].position.y - 20)
        if p.labels
        else G.centroid(_ring(p.outline))
    )
    text = piece_text(p, design_id, spec)
    _texts(blk, text[:1] + list(extra_text) + text[1:], at, L_CUT)
    doc.modelspace().add_blockref(name, (0, 0), dxfattribs={"layer": L_CUT})
    return blk


def draw_file_text(
    doc: Drawing, ir: PatternIR, spec: GarmentSpec | None, rule_table: str | None = None
) -> None:
    x0, _, _, y1 = frame(ir)
    lines = file_text(ir, spec, rule_table)
    _texts(doc.modelspace(), lines, (x0, y1 + LINE_PITCH_MM * len(lines)), L_TEXT)


def build_production_dxf(
    ir: PatternIR,
    profile: Profile = "aama",
    spec: GarmentSpec | None = None,
    table: GradeTable | None = None,
) -> Drawing:
    """With a grade table: grade points and rule numbers on every vertex (see ``grading``)."""
    from .grading import draw_grade_points

    doc = new_doc(profile, table is not None)
    for p in ir.pieces:
        gp = table.pieces[p.name] if table is not None else None
        sample = table.sample if table is not None else ""
        blk = draw_piece(
            doc,
            p,
            ir.design_id,
            spec,
            profile != "aama",
            cut=gp.cut[sample] if gp else None,
            sew=gp.sew[sample] if gp else None,
        )
        if gp is not None:
            draw_grade_points(blk, gp, sample)
    draw_file_text(doc, ir, spec, table.name if table is not None else None)
    return doc


def write_doc(doc: Drawing) -> bytes:
    """Deterministic bytes: fixed header timestamps and GUIDs."""
    stream = io.StringIO()
    previous = ezdxf_options.write_fixed_meta_data_for_testing
    ezdxf_options.write_fixed_meta_data_for_testing = True
    try:
        doc.write(stream)
    finally:
        ezdxf_options.write_fixed_meta_data_for_testing = previous
    return stream.getvalue().encode(ENCODING, errors="dxfreplace")


def write_production_dxf(
    ir: PatternIR,
    profile: Profile = "aama",
    spec: GarmentSpec | None = None,
    table: GradeTable | None = None,
) -> bytes:
    return write_doc(build_production_dxf(ir, profile, spec, table))


# ---------------------------------------------------------------- reader


@dataclass
class AamaPiece:
    name: str
    boundaries: list[list[G.Pt]] = field(default_factory=list)
    sew_lines: list[list[G.Pt]] = field(default_factory=list)
    notches: list[tuple[G.Pt, G.Pt]] = field(default_factory=list)
    grain: list[tuple[G.Pt, G.Pt]] = field(default_factory=list)
    internals: list[list[G.Pt]] = field(default_factory=list)
    drills: list[G.Pt] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    layers: dict[str, int] = field(default_factory=dict)
    open_boundaries: int = 0


@dataclass
class AamaFile:
    dxfversion: str
    pieces: dict[str, AamaPiece]
    file_texts: list[str]
    modelspace_other: list[str]
    layer_names: list[str]
    audit_errors: int


def _poly_points(e: Any) -> tuple[list[G.Pt], bool]:
    if e.dxftype() == "LWPOLYLINE":
        pts = [(x, y) for x, y in e.get_points("xy")]
        closed = bool(e.closed)
    else:
        pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
        closed = bool(e.is_closed)
    if len(pts) > 2 and G.dist(pts[0], pts[-1]) < 1e-9:
        pts, closed = pts[:-1], True
    return pts, closed


def _xy(m: Matrix44, v: Any) -> G.Pt:
    p = m.transform(v)
    return (p.x, p.y)


def _read_block(name: str, blk: BlockLayout, m: Matrix44) -> AamaPiece:
    piece = AamaPiece(name)
    for e in blk:
        layer, kind = e.dxf.layer, e.dxftype()
        piece.layers[layer] = piece.layers.get(layer, 0) + 1
        if kind in ("POLYLINE", "LWPOLYLINE"):
            raw, closed = _poly_points(e)
            pts = [_xy(m, (x, y, 0)) for x, y in raw]
            if layer == L_CUT:
                if closed:
                    piece.boundaries.append(pts)
                else:
                    piece.open_boundaries += 1
            elif layer == L_SEW and closed:
                piece.sew_lines.append(pts)
            elif layer == L_INTERNAL:
                piece.internals.append(pts)
        elif kind == "LINE":
            seg = (_xy(m, e.dxf.start), _xy(m, e.dxf.end))
            if layer == L_NOTCH:
                piece.notches.append(seg)
            elif layer == L_GRAIN:
                piece.grain.append(seg)
        elif kind == "POINT" and layer == L_DRILL:
            piece.drills.append(_xy(m, e.dxf.location))
        elif kind == "TEXT":
            piece.texts.append(e.dxf.text)
    return piece


def read_production_dxf(data: bytes) -> AamaFile:
    doc = read(io.StringIO(data.decode(ENCODING)))
    audit_errors = len(doc.audit().errors)
    pieces: dict[str, AamaPiece] = {}
    file_texts: list[str] = []
    other: list[str] = []
    for e in doc.modelspace():
        if isinstance(e, Insert):
            pieces[e.dxf.name] = _read_block(e.dxf.name, doc.blocks.get(e.dxf.name), e.matrix44())
        elif e.dxftype() == "TEXT" and e.dxf.layer == L_TEXT:
            file_texts.append(e.dxf.text)
        else:
            other.append(f"{e.dxftype()} on layer {e.dxf.layer}")
    return AamaFile(
        doc.dxfversion, pieces, file_texts, other, [la.dxf.name for la in doc.layers], audit_errors
    )


# ---------------------------------------------------------------- checker


def _ring_dev(a: Sequence[G.Pt], b: Sequence[G.Pt]) -> float:
    return max(
        max(G.dist_point_ring(p, b) for p in a),
        max(G.dist_point_ring(p, a) for p in b),
    )


def curve_chord_dev(found: Sequence[G.Pt], contour: Contour) -> float:
    """Largest distance from a written polyline ring (vertices and chord midpoints, where a
    chord is farthest from its arc) to the exact IR curves."""
    segs = [q.pts() for q in contour.segments]
    ring = list(found)
    probes = ring + [
        ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for a, b in zip(ring, ring[1:] + ring[:1], strict=True)
    ]
    return max(K.distance(segs, q, near=1.0) for q in probes)


def _nearest_dev(found: Sequence[G.Pt], want: Sequence[G.Pt]) -> float:
    return max((min(G.dist(w, f) for f in found) for w in want), default=0.0)


def _check_piece(
    f: AamaPiece, p: Piece, issues: list[str], chords: list[float]
) -> dict[str, float]:
    dev: dict[str, float] = {}
    name = p.name
    if bad := sorted(set(f.layers) - PIECE_LAYERS - GRADE_LAYERS):
        issues.append(f"{name}: entities on layers {bad}")
    if len(f.boundaries) != 1 or f.open_boundaries:
        issues.append(f"{name}: needs exactly one closed layer-1 boundary")
        return dev
    boundary = f.boundaries[0]
    dev["boundary"] = _ring_dev(boundary, _ring(p.cut_line or p.outline))
    chord = curve_chord_dev(boundary, p.cut_line or p.outline)
    if chord > K.FLATTEN_TOLERANCE_MM + 1e-6:
        issues.append(f"{name}: cut line is {chord:.4f} mm from the true curve")
    if len(f.sew_lines) != 1:
        issues.append(f"{name}: needs exactly one closed layer-14 sew line")
    else:
        dev["sew"] = _ring_dev(f.sew_lines[0], _ring(p.outline))
        chord = max(chord, curve_chord_dev(f.sew_lines[0], p.outline))
    chords.append(chord)
    if len(f.notches) != len(p.notches):
        issues.append(f"{name}: {len(f.notches)} notch lines, expected {len(p.notches)}")
    on_sew: list[G.Pt] = []
    outline = [q.pts() for q in p.outline.segments]
    for line in f.notches:
        a, b = sorted(line, key=lambda q: G.dist_point_ring(q, boundary))
        if G.dist_point_ring(a, boundary) > ON_BOUNDARY_MM:
            issues.append(f"{name}: notch line has no end on the boundary near {a}")
        elif not G.point_in_polygon(b, boundary):
            issues.append(f"{name}: notch line points outward at {a}")
        # Follow the notch inward to the sew line, as the writer projected it outward.
        hit = _ray_hit(a, (b[0] - a[0], b[1] - a[1]), _ring(p.outline))
        on_sew.append(K.project(outline, hit if hit is not None else a)[2])
    if on_sew and p.notches:
        dev["notches"] = _nearest_dev(on_sew, [(n.position.x, n.position.y) for n in p.notches])
    if len(f.grain) != 1:
        issues.append(f"{name}: needs exactly one layer-7 grain line")
    else:
        (a, b), g = f.grain[0], p.grainline
        want = ((g.start.x, g.start.y), (g.end.x, g.end.y))
        dev["grain"] = min(
            max(G.dist(a, want[0]), G.dist(b, want[1])), max(G.dist(a, want[1]), G.dist(b, want[0]))
        )
    if len(f.drills) != len(p.drill_holes):
        issues.append(f"{name}: {len(f.drills)} drill points, expected {len(p.drill_holes)}")
    elif f.drills:
        dev["drill"] = _nearest_dev(f.drills, [(d.x, d.y) for d in p.drill_holes])
    if len(f.internals) != len(p.internal_lines):
        issues.append(
            f"{name}: {len(f.internals)} internal lines, expected {len(p.internal_lines)}"
        )
    elif f.internals:
        dev["internal"] = max(
            min(_ring_dev(got, [(q.x, q.y) for q in il.line.points]) for got in f.internals)
            for il in p.internal_lines
        )
    for required in (f"Piece Name: {name}", f"Quantity: {p.cut_count}"):
        if required not in f.texts:
            issues.append(f"{name}: missing text {required!r}")
    return dev


def _closest_on_ring(p: G.Pt, ring: Sequence[G.Pt]) -> G.Pt:
    cands = [
        G.closest_point_segment(p, a, b)
        for a, b in zip(ring, list(ring[1:]) + [ring[0]], strict=True)
    ]
    return min(cands, key=lambda q: G.dist(p, q))


def check_production_dxf(data: bytes, ir: PatternIR, profile: Profile = "aama") -> dict[str, Any]:
    """Structure rules plus read-back of every piece against the IR."""
    f = read_production_dxf(data)
    issues: list[str] = []
    want_version = VERSIONS[profile][1]
    if f.dxfversion != want_version:
        issues.append(f"DXF version {f.dxfversion}, expected {want_version}")
    if f.audit_errors:
        issues.append(f"ezdxf audit: {f.audit_errors} error(s)")
    if bad := [n for n in f.layer_names if not n.isdigit() and n not in ("0", "Defpoints")]:
        issues.append(f"non-numeric layers {bad}")
    if f.modelspace_other:
        issues.append(f"unexpected modelspace entities {f.modelspace_other}")
    if "Units: METRIC" not in f.file_texts:
        issues.append("missing file text 'Units: METRIC'")
    if set(f.pieces) != {p.name for p in ir.pieces}:
        issues.append(
            f"blocks {sorted(f.pieces)} do not match pieces {[p.name for p in ir.pieces]}"
        )
    devs: dict[str, dict[str, float]] = {}
    chords: list[float] = []
    for p in ir.pieces:
        if p.name in f.pieces:
            devs[p.name] = _check_piece(f.pieces[p.name], p, issues, chords)
    max_dev = max((v for d in devs.values() for v in d.values()), default=math.inf)
    if max_dev > C.TOLERANCE_MM:
        issues.append(f"read-back deviates {max_dev:.4f} mm > {C.TOLERANCE_MM} mm")
    return {
        "profile": profile,
        "dxfversion": f.dxfversion,
        "audit_errors": f.audit_errors,
        "max_dev_mm": max_dev,
        "curve_chord_mm": round(max(chords, default=0.0), 6),
        "metrics": devs,
        "issues": issues,
        "ok": not issues,
    }
