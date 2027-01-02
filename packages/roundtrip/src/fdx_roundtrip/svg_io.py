"""RTVC SVG writer and reader."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fdx_schema import CubicSeg, PatternIR, Piece
from fdx_schema import curves as K
from fdx_schema import rtvc as C
from fdx_schema.design_id import to_layer_name
from fdx_schema.rtvc import ReservedLayer as L
from svgelements import Arc, Close, CubicBezier, Line, Matrix, Move, Path, QuadraticBezier

from . import geom as G
from .colors import parse_css_color
from .layout import arrowheads, cut_or_outline, frame, notch_segment
from .names import normalize, parse_name
from .recover import IngestResult, RawItem, SourceInfo, recover

SVG = "http://www.w3.org/2000/svg"
INK = "http://www.inkscape.org/namespaces/inkscape"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
SERIF = "http://www.serif.com/"
AFFINITY = "https://www.affinity.studio/"
RTVC = C.CONTRACT_NAMESPACE
NAMESPACES = {"": SVG, "inkscape": INK, "rdf": RDF, "serif": SERIF, "rtvc": RTVC}
for _p, _u in NAMESPACES.items():
    ET.register_namespace(_p, _u)

FONT = "Helvetica, Arial, sans-serif"
DRILL_RADIUS_MM = 1.5
DESIGN_LAYER = "DESIGN"  # colour only; the reader ignores this group
PIECE_FILL_OPACITY = 0.4  # keeps CUT/SEW lines and labels readable on dark fills


@dataclass(frozen=True)
class Swatch:
    id: str
    hex: str  # exact, written as given
    label: str


@dataclass(frozen=True)
class DesignFills:
    """Exact design colours for the draft SVG: ``<pattern>`` tiles, piece fills, legend."""

    swatches: Sequence[Swatch]
    piece_fill: Mapping[str, str] = field(default_factory=dict)  # piece -> swatch id
    tile_mm: float = 10.0


def fmt(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# ---------------------------------------------------------------- writer


_LEGEND_MM = 16.0
_LEGEND_WIDTH_MM = 110.0


class _Writer:
    def __init__(self, ir: PatternIR, design: DesignFills | None = None) -> None:
        self.ir = ir
        self.design = design
        self.x0, self.y0, self.x1, self.y1 = frame(ir)
        self.width = self.x1 - self.x0 + (_LEGEND_WIDTH_MM if design else 0.0)

    def xy(self, p: G.Pt) -> str:
        return f"{fmt(p[0] - self.x0)},{fmt(self.y1 - p[1])}"

    def ring_d(self, ring: list[G.Pt]) -> str:
        return "M " + " L ".join(self.xy(p) for p in ring) + " Z"

    def line_d(self, pts: list[G.Pt]) -> str:
        return "M " + " L ".join(self.xy(p) for p in pts)

    def circle_d(self, c: G.Pt, r: float) -> str:
        a, b = self.xy((c[0] + r, c[1])), self.xy((c[0] - r, c[1]))
        rr = fmt(r)
        return f"M {a} A {rr},{rr} 0 1 0 {b} A {rr},{rr} 0 1 0 {a} Z"

    def contour_d(self, piece: Piece, which: str) -> str:
        contour = piece.outline if which == "sew" else cut_or_outline(piece)
        parts = [f"M {self.xy((contour.segments[0].start.x, contour.segments[0].start.y))}"]
        for s in contour.segments:
            if isinstance(s, CubicSeg):
                pts = [(s.c1.x, s.c1.y), (s.c2.x, s.c2.y), (s.end.x, s.end.y)]
                parts.append("C " + " ".join(self.xy(p) for p in pts))
            else:
                parts.append(f"L {self.xy((s.end.x, s.end.y))}")
        return " ".join(parts[:-1]) + " Z"

    def path(self, parent: ET.Element, d: str, hex_: str, id_: str | None = None) -> None:
        attrs = {"d": d, "fill": "none", "stroke": hex_, "stroke-width": fmt(C.STROKE_WIDTH_MM)}
        if id_:
            attrs["id"] = id_
        ET.SubElement(parent, f"{{{SVG}}}path", attrs)

    def text(self, parent: ET.Element, s: str, p: G.Pt, size: float, hex_: str) -> None:
        x, y = self.xy(p).split(",")
        attrs = {"x": x, "y": y, "font-family": FONT, "font-size": fmt(size), "fill": hex_}
        el = ET.SubElement(parent, f"{{{SVG}}}text", attrs)
        el.text = s

    def layer(self, root: ET.Element, name: str) -> ET.Element:
        return ET.SubElement(
            root,
            f"{{{SVG}}}g",
            {"id": name, f"{{{INK}}}label": name, f"{{{INK}}}groupmode": "layer"},
        )

    def piece_group(self, layer: ET.Element, layer_name: str, piece: str) -> ET.Element:
        return ET.SubElement(
            layer,
            f"{{{SVG}}}g",
            {
                "id": f"{layer_name}{C.PIECE_GROUP_PREFIX}{piece}",
                f"{{{INK}}}label": f"PIECE{piece}",
            },
        )

    def build(self) -> bytes:
        ir = self.ir
        w, h = self.width, self.y1 - self.y0
        root = ET.Element(
            f"{{{SVG}}}svg",
            {
                "version": "1.1",
                "width": f"{fmt(w)}mm",
                "height": f"{fmt(h)}mm",
                "viewBox": f"0 0 {fmt(w)} {fmt(h)}",
                "data-design-id": ir.design_id,
            },
        )
        meta = ET.SubElement(root, f"{{{SVG}}}metadata")
        rdf = ET.SubElement(meta, f"{{{RDF}}}RDF")
        ET.SubElement(
            rdf,
            f"{{{RDF}}}Description",
            {f"{{{RTVC}}}designId": ir.design_id, f"{{{RTVC}}}contractVersion": C.CONTRACT_VERSION},
        )

        if self.design:
            self.design_layer(root, self.design)
        style = C.LAYER_STYLES
        ox, oy = C.CALIBRATION_ORIGIN_MM
        side = C.CALIBRATION_SIDE_MM
        cal = self.layer(root, L.CALIBRATION)
        hx = style[L.CALIBRATION].hex
        square = [(ox, oy), (ox + side, oy), (ox + side, oy + side), (ox, oy + side)]
        self.path(cal, self.ring_d(square), hx, "CALIBRATIONSQUARE")
        tick = [(ox, oy + side), (ox, oy + side + C.CALIBRATION_TICK_MM)]
        self.path(cal, self.line_d(tick), hx, "CALIBRATIONTICK")
        self.text(cal, C.CALIBRATION_LABEL, (ox, oy - 7), C.META_TEXT_HEIGHT_MM, hx)

        for lyr in (L.CUT, L.SEW, L.INTERNAL, L.GRAIN, L.NOTCH, L.DRILL, L.ANNOTATION):
            g = self.layer(root, lyr)
            hx = style[lyr].hex
            for piece in ir.pieces:
                pg = self.piece_group(g, lyr, piece.name)
                if lyr is L.CUT:
                    self.path(pg, self.contour_d(piece, "cut"), hx, f"CUT{piece.name}")
                elif lyr is L.SEW:
                    self.path(pg, self.contour_d(piece, "sew"), hx, f"SEW{piece.name}")
                elif lyr is L.INTERNAL:
                    for il in piece.internal_lines:
                        pts = [(p.x, p.y) for p in il.line.points]
                        self.path(pg, self.ring_d(pts) if il.line.closed else self.line_d(pts), hx)
                elif lyr is L.GRAIN:
                    a = (piece.grainline.start.x, piece.grainline.start.y)
                    b = (piece.grainline.end.x, piece.grainline.end.y)
                    d = " ".join([self.line_d([a, b])] + [self.line_d(h) for h in arrowheads(a, b)])
                    self.path(pg, d, hx, f"GRAIN{piece.name}")
                elif lyr is L.NOTCH:
                    for n in piece.notches:
                        self.path(pg, self.line_d(list(notch_segment(piece, n))), hx)
                elif lyr is L.DRILL and piece.drill_holes:
                    d = " ".join(
                        self.circle_d((p.x, p.y), DRILL_RADIUS_MM) for p in piece.drill_holes
                    )
                    self.path(pg, d, hx)
                elif lyr is L.ANNOTATION:
                    for lb in piece.labels:
                        self.text(pg, lb.text, (lb.position.x, lb.position.y), lb.height_mm, hx)

        meta_layer = self.layer(root, L.META)
        self.text(
            meta_layer,
            C.META_TEXT_PREFIX + ir.design_id,
            (ox, oy - 15),
            C.META_TEXT_HEIGHT_MM,
            style[L.META].hex,
        )
        id_layer = self.layer(root, to_layer_name(ir.design_id))
        self.path(
            id_layer, self.circle_d((ox - 5, oy - 14), C.ID_LAYER_DOT_MM / 2), C.ID_LAYER_STYLE.hex
        )

        ET.indent(root)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    def design_layer(self, root: ET.Element, design: DesignFills) -> None:
        """Below the pattern lines, so Affinity shows filled pieces under CUT and SEW."""
        defs = ET.SubElement(root, f"{{{SVG}}}defs")
        fills: dict[str, str] = {}
        t = fmt(design.tile_mm)
        for sw in design.swatches:
            pid = f"{DESIGN_LAYER}-{sw.id}"
            pat = ET.SubElement(
                defs,
                f"{{{SVG}}}pattern",
                {"id": pid, "patternUnits": "userSpaceOnUse", "width": t, "height": t},
            )
            ET.SubElement(
                pat, f"{{{SVG}}}rect", {"width": t, "height": t, "fill": sw.hex, "stroke": "none"}
            )
            fills[sw.id] = f"url(#{pid}) {sw.hex}"  # plain hex when patterns are not supported
        g = self.layer(root, DESIGN_LAYER)
        for piece in self.ir.pieces:
            if (sid := design.piece_fill.get(piece.name)) in fills:
                attrs = {
                    "d": self.contour_d(piece, "cut"),
                    "fill": fills[sid],
                    "fill-opacity": fmt(PIECE_FILL_OPACITY),
                    "stroke": "none",
                }
                ET.SubElement(g, f"{{{SVG}}}path", {**attrs, "id": f"{DESIGN_LAYER}{piece.name}"})
        x = self.x1 - self.x0 + 5.0
        top = self.y1 - self.y0  # SVG y of the frame top is 0; list from the top
        for i, sw in enumerate(design.swatches):
            y = 10.0 + i * (_LEGEND_MM + 6.0)
            if y + _LEGEND_MM > top:
                break
            side = fmt(_LEGEND_MM)
            attrs = {"x": fmt(x), "y": fmt(y), "width": side, "height": side}
            ET.SubElement(
                g,
                f"{{{SVG}}}rect",
                {**attrs, "fill": fills[sw.id], "stroke": "#808080", "stroke-width": "0.2"},
            )
            el = ET.SubElement(
                g,
                f"{{{SVG}}}text",
                {
                    "x": fmt(x + _LEGEND_MM + 4.0),
                    "y": fmt(y + _LEGEND_MM / 2 + 1.5),
                    "font-family": FONT,
                    "font-size": "4",
                    "fill": "#000000",
                },
            )
            el.text = f"{sw.label} {sw.hex}"


def write_svg(ir: PatternIR, design: DesignFills | None = None) -> bytes:
    return _Writer(ir, design).build()


# ---------------------------------------------------------------- reader

_LEN = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(mm|cm|in|pt|pc|px|%)?\s*$")
_UNIT_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72,
    "pc": 25.4 / 6,
    "px": 25.4 / 96,
    None: 25.4 / 96,
}
_SKIP = {
    "metadata",
    "defs",
    "title",
    "desc",
    "style",
    "symbol",
    "clipPath",
    "mask",
    "namedview",
    "script",
    "pattern",
}
_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _length_mm(value: str | None) -> float | None:
    if not value or not (m := _LEN.match(value)) or m.group(2) == "%":
        return None
    return float(m.group(1)) * _UNIT_MM[m.group(2)]


def _num(value: str | None, default: float = 0.0) -> float:
    if value is None or not (m := _NUM.search(value)):
        return default
    return float(m.group(0))


def _matrix(transform: str | None) -> G.Affine:
    if not transform:
        return G.IDENTITY
    m = Matrix(transform)
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _style(el: ET.Element, inherited: dict[str, str]) -> dict[str, str]:
    out = dict(inherited)
    for key in ("stroke", "fill"):
        if (v := el.get(key)) is not None:
            out[key] = v
    for decl in (el.get("style") or "").split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            if k.strip() in ("stroke", "fill"):
                out[k.strip()] = v.strip()
    return out


def _xy(p: Any) -> G.Pt:
    return (float(p.x), float(p.y))


Shape = tuple[list[G.Pt], bool, list[K.Seg]]
_KAPPA = 0.5522847498307936


def _path_segs(d: str) -> Iterator[tuple[list[K.Seg], bool]]:
    """Subpaths as exact lines and cubics (quadratics raised, arcs as cubics)."""
    for sub in Path(d).as_subpaths():
        segs: list[K.Seg] = []
        closed = False
        start: G.Pt | None = None
        for seg in sub:
            if isinstance(seg, Move):
                start = _xy(seg.end)
            elif isinstance(seg, Close):
                closed = True
                if segs and G.dist(segs[-1][-1], segs[0][0]) > 0:
                    segs.append((segs[-1][-1], segs[0][0]))
            elif isinstance(seg, Line):
                segs.append((_xy(seg.start), _xy(seg.end)))
            elif isinstance(seg, CubicBezier):
                segs.append((_xy(seg.start), _xy(seg.control1), _xy(seg.control2), _xy(seg.end)))
            elif isinstance(seg, QuadraticBezier):
                a, c, b = _xy(seg.start), _xy(seg.control), _xy(seg.end)
                segs.append(
                    (
                        a,
                        (a[0] + 2 / 3 * (c[0] - a[0]), a[1] + 2 / 3 * (c[1] - a[1])),
                        (b[0] + 2 / 3 * (c[0] - b[0]), b[1] + 2 / 3 * (c[1] - b[1])),
                        b,
                    )
                )
            elif isinstance(seg, Arc):
                for cb in seg.as_cubic_curves():
                    segs.append((_xy(cb.start), _xy(cb.control1), _xy(cb.control2), _xy(cb.end)))
        segs = [q for q in segs if G.dist(q[0], q[-1]) > 0 or len(q) == 4]
        if segs:
            yield segs, closed
        elif start is not None:
            yield [(start, start)], False


def _ellipse(cx: float, cy: float, rx: float, ry: float) -> list[K.Seg]:
    kx, ky = _KAPPA * rx, _KAPPA * ry
    e, n, w, s_ = (cx + rx, cy), (cx, cy + ry), (cx - rx, cy), (cx, cy - ry)
    return [
        (e, (cx + rx, cy + ky), (cx + kx, cy + ry), n),
        (n, (cx - kx, cy + ry), (cx - rx, cy + ky), w),
        (w, (cx - rx, cy - ky), (cx - kx, cy - ry), s_),
        (s_, (cx + kx, cy - ry), (cx + rx, cy - ky), e),
    ]


def _shape_points(el: ET.Element, tag: str) -> list[Shape]:
    g = el.get
    paths: list[tuple[list[K.Seg], bool]] = []
    if tag == "path":
        paths = list(_path_segs(g("d") or ""))
    elif tag == "rect":
        x, y, w, h = _num(g("x")), _num(g("y")), _num(g("width")), _num(g("height"))
        paths = [(G.lines_path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True), True)]
    elif tag == "line":
        a, b = (_num(g("x1")), _num(g("y1"))), (_num(g("x2")), _num(g("y2")))
        paths = [([(a, b)], False)]
    elif tag in ("polyline", "polygon"):
        nums = [float(n) for n in _NUM.findall(g("points") or "")]
        pts = list(zip(nums[0::2], nums[1::2], strict=False))
        paths = [(G.lines_path(pts, tag == "polygon"), tag == "polygon")]
    elif tag in ("circle", "ellipse"):
        cx, cy = _num(g("cx")), _num(g("cy"))
        rx = _num(g("r")) if tag == "circle" else _num(g("rx"))
        ry = _num(g("r")) if tag == "circle" else _num(g("ry"))
        paths = [(_ellipse(cx, cy, rx, ry), True)]
    out: list[Shape] = []
    for segs, closed in paths:
        if not segs:
            continue
        pts = K.flatten(segs)
        if closed and len(pts) > 1 and G.dist(pts[0], pts[-1]) == 0:
            pts = pts[:-1]
        out.append((pts, closed, segs))
    return out


def extract_svg(data: bytes, file_name: str) -> tuple[list[RawItem], SourceInfo]:
    root = ET.fromstring(data)
    info = SourceInfo(format="svg", file_name=file_name, y_down=True)

    width = _length_mm(root.get("width"))
    vb = [float(n) for n in _NUM.findall(root.get("viewBox") or "")]
    if width and len(vb) == 4 and vb[2] > 0:
        info.declared_mm_per_unit = width / vb[2]
    elif root.get("width"):
        info.declared_mm_per_unit = 25.4 / 96

    for el in root.iter():
        if _local(el.tag) != "metadata":
            continue
        for sub in el.iter():
            for k, v in sub.attrib.items():
                if k.endswith("designId"):
                    info.id_candidates.append(("metadata", v))
                elif k.endswith("contractVersion"):
                    info.contract_version = v
            if sub.text and sub.text.strip():
                info.id_candidates.append(("metadata", sub.text))
    for k, v in root.attrib.items():
        if k.endswith("design-id"):
            info.id_candidates.append(("attribute", v))

    items: list[RawItem] = []
    skipped: dict[str, int] = {}

    def walk(
        el: ET.Element, ctm: G.Affine, layer: str | None, piece: str | None, style: dict[str, str]
    ) -> None:
        tag = _local(el.tag)
        if tag in _SKIP:
            return
        if tag == "g" and any(
            parse_name(el.get(k)).layer is None
            and normalize(el.get(k) or "").startswith(DESIGN_LAYER)
            for k in (f"{{{AFFINITY}}}id", f"{{{SERIF}}}id", f"{{{INK}}}label", "id")
        ):
            return
        ctm = G.compose(ctm, _matrix(el.get("transform")))
        for key in (f"{{{AFFINITY}}}id", f"{{{SERIF}}}id", f"{{{INK}}}label", "id"):
            raw = el.get(key)
            if not raw:
                continue
            info.layer_names.append(raw)
            parsed = parse_name(raw)
            if parsed.layer and (layer is None or tag == "g"):
                layer = parsed.layer
            if parsed.piece and layer != L.CALIBRATION.value:
                piece = parsed.piece
            if parsed.layer or parsed.piece:
                break
        style = _style(el, style)
        rgb = parse_css_color(style.get("stroke")) or parse_css_color(style.get("fill"))

        if tag in ("svg", "g", "a", "switch"):
            for child in el:
                walk(child, ctm, layer, piece, style)
            return
        if tag == "text":
            content = "".join(el.itertext()).strip()
            if not content:
                return
            x, y = el.get("x"), el.get("y")
            if x is None:
                tspan = next((c for c in el if _local(c.tag) == "tspan" and c.get("x")), None)
                if tspan is not None:
                    x, y = tspan.get("x"), tspan.get("y")
            pos = G.apply(ctm, (_num(x), _num(y)))
            text_rgb = parse_css_color(style.get("fill")) or rgb
            items.append(
                RawItem(
                    kind="text", points=[pos], text=content, layer=layer, piece=piece, rgb=text_rgb
                )
            )
            return
        shapes = _shape_points(el, tag)
        if not shapes:
            skipped[tag] = skipped.get(tag, 0) + 1
            return
        for pts, closed, segs in shapes:
            items.append(
                RawItem(
                    kind="poly",
                    points=[G.apply(ctm, p) for p in pts],
                    closed=closed,
                    layer=layer,
                    piece=piece,
                    rgb=rgb,
                    segs=G.apply_path(ctm, segs),
                )
            )

    walk(root, G.IDENTITY, None, None, {})
    for tag, n in sorted(skipped.items()):
        info.warnings.append(f"{n} unsupported <{tag}> element(s) ignored")
    return items, info


def read_svg(data: bytes, file_name: str, reference: PatternIR | None = None) -> IngestResult:
    items, info = extract_svg(data, file_name)
    return recover(items, info, reference)
