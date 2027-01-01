"""Damage simulator (test-only): rewrites files the way Affinity, Illustrator, Inkscape and CAD
exporters do. Every scenario is ``bytes -> bytes`` and scenarios compose left to right."""

from __future__ import annotations

import math
import random
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from typing import Any

from ezdxf.disassemble import recursive_decompose
from ezdxf.document import Drawing
from ezdxf.filemanagement import new
from ezdxf.math import Matrix44
from fdx_schema import curves as K
from fdx_schema import rtvc as C
from svgelements import Close, CubicBezier, Matrix, Move, Path

from . import geom as G
from .dxf_io import load_dxf, to_bytes
from .svg_io import INK, SERIF, SVG, fmt

Scenario = Callable[[bytes], bytes]
SEED = 20261231

# ---------------------------------------------------------------- SVG helpers

_NUM = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _svg(fn: Callable[[ET.Element], None]) -> Scenario:
    def run(data: bytes) -> bytes:
        root = ET.fromstring(data)
        fn(root)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    return run


def _parents(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in parent}


def _viewbox(root: ET.Element) -> tuple[float, float, float, float]:
    x, y, w, h = (float(n) for n in _NUM.findall(root.get("viewBox", "")))
    return x, y, w, h


def _matrix(transform: str | None) -> G.Affine:
    if not transform:
        return G.IDENTITY
    m = Matrix(transform)
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _bake(root: ET.Element, extra: G.Affine) -> None:
    """Apply ``extra`` and every element transform to the geometry; drop all transforms."""
    scale = math.sqrt(abs(extra[0] * extra[3] - extra[1] * extra[2]))

    def walk(el: ET.Element, ctm: G.Affine) -> None:
        ctm = G.compose(ctm, _matrix(el.attrib.pop("transform", None)))
        tag = _local(el.tag)
        if tag == "path":
            p = Path(el.get("d", ""))
            p *= Matrix(*ctm)
            p.reify()
            el.set("d", p.d())
        elif tag == "text":
            x, y = G.apply(ctm, (float(el.get("x", 0)), float(el.get("y", 0))))
            el.set("x", fmt(x))
            el.set("y", fmt(y))
            if fs := el.get("font-size"):
                el.set("font-size", fmt(float(fs) * scale))
        if (sw := el.get("stroke-width")) is not None:
            el.set("stroke-width", fmt(float(sw) * scale))
        for child in el:
            walk(child, ctm)

    for child in root:
        walk(child, extra)


def _rescale(k: float, unit: str | None) -> Scenario:
    def fn(root: ET.Element) -> None:
        _, _, w, h = _viewbox(root)
        _bake(root, (k, 0, 0, k, 0, 0))
        root.set("viewBox", f"0 0 {fmt(w * k)} {fmt(h * k)}")
        if unit is None:
            root.attrib.pop("width", None)
            root.attrib.pop("height", None)
        else:
            root.set("width", f"{fmt(w * k)}{unit}")
            root.set("height", f"{fmt(h * k)}{unit}")

    return _svg(fn)


def _strip_metadata(root: ET.Element) -> None:
    parents = _parents(root)
    for el in [e for e in root.iter() if _local(e.tag) == "metadata"]:
        parents[el].remove(el)
    for el in root.iter():
        for k in [k for k in el.attrib if k.startswith("data-")]:
            del el.attrib[k]


def _illustrator_ids(root: ET.Element) -> None:
    counter = 0
    for el in root.iter():
        for k in (f"{{{INK}}}label", f"{{{INK}}}groupmode"):
            el.attrib.pop(k, None)
        if (i := el.get("id")) is not None:
            counter += 1
            el.set("id", f"_x5F_{i}_{counter}_")


def _flatten_groups(root: ET.Element) -> None:
    _bake(root, G.IDENTITY)
    leaves = [e for e in root.iter() if _local(e.tag) in ("path", "text")]
    keep = [e for e in root if _local(e.tag) == "metadata"]
    for child in list(root):
        root.remove(child)
    for el in keep + leaves:
        for k in ("id", f"{{{INK}}}label"):
            el.attrib.pop(k, None)
        root.append(el)


def _round(decimals: int) -> Scenario:
    def r(m: re.Match[str]) -> str:
        return fmt(round(float(m.group(0)), decimals))

    def fn(root: ET.Element) -> None:
        for el in root.iter():
            if "d" in el.attrib:
                el.set("d", _NUM.sub(r, el.get("d", "")))
            for k in ("x", "y"):
                if k in el.attrib:
                    el.set(k, _NUM.sub(r, el.get(k, "")))

    return _svg(fn)


def _wrap(root: ET.Element) -> None:
    g = ET.Element(f"{{{SVG}}}g", {"transform": "translate(123.4 -56.7) scale(1.25)"})
    for child in [c for c in root if _local(c.tag) != "metadata"]:
        root.remove(child)
        g.append(child)
    root.append(g)


def _delete_ids(root: ET.Element) -> None:
    _strip_metadata(root)
    parents = _parents(root)
    for el in list(root.iter()):
        tag = _local(el.tag)
        doomed = (tag == "text" and "DESIGN_ID" in "".join(el.itertext())) or (
            tag == "g" and (el.get("id") or "").upper().startswith("IDFD")
        )
        if doomed and el in parents:
            parents[el].remove(el)


def _mirror(root: ET.Element) -> None:
    _, _, w, _ = _viewbox(root)
    _bake(root, (-1, 0, 0, 1, w, 0))


def _rotation(deg: float) -> tuple[float, float]:
    exact = {0.0: (1.0, 0.0), 90.0: (0.0, 1.0), 180.0: (-1.0, 0.0), 270.0: (0.0, -1.0)}
    return exact.get(deg % 360, (math.cos(math.radians(deg)), math.sin(math.radians(deg))))


def _rotate(deg: float) -> Scenario:
    """Rotate the artwork about the page centre, as when a designer turns the artboard."""

    def fn(root: ET.Element) -> None:
        _, _, w, h = _viewbox(root)
        cs, sn = _rotation(deg)
        cx, cy = w / 2, h / 2
        _bake(root, (cs, sn, -sn, cs, cx - cs * cx + sn * cy, cy - sn * cx - cs * cy))

    return _svg(fn)


def _affinity(root: ET.Element) -> None:
    _strip_metadata(root)
    n = 0
    for el in root.iter():
        label = el.attrib.pop(f"{{{INK}}}label", None)
        el.attrib.pop(f"{{{INK}}}groupmode", None)
        if _local(el.tag) == "g":
            n += 1
            if label:
                el.set(f"{{{SERIF}}}id", label)
            el.set("id", f"Layer{n}")
        else:
            el.attrib.pop("id", None)


def _text_to_curves(root: ET.Element) -> None:
    parents = _parents(root)
    for el in [e for e in root.iter() if _local(e.tag) == "text"]:
        x, y = float(el.get("x", 0)), float(el.get("y", 0))
        size = float(el.get("font-size", 3))
        width = 0.6 * size * len("".join(el.itertext()))
        d = f"M {fmt(x)},{fmt(y)} h {fmt(width)} v {fmt(-size)} h {fmt(-width)} Z"
        path = ET.Element(
            f"{{{SVG}}}path", {"d": d, "fill": el.get("fill", "#000"), "stroke": "none"}
        )
        parent = parents[el]
        parent.insert(list(parent).index(el), path)
        parent.remove(el)


def _xy(p: Any) -> G.Pt:
    return (float(p.x), float(p.y))


def _split_cubics(root: ET.Element) -> None:
    """Affinity-style node insertion: every cubic becomes three (exact, de Casteljau)."""
    for el in root.iter():
        if _local(el.tag) != "path" or "C" not in (el.get("d") or "").upper():
            continue
        out = []
        for seg in Path(el.get("d", "")):
            if isinstance(seg, CubicBezier):
                c = tuple(_xy(p) for p in (seg.start, seg.control1, seg.control2, seg.end))
                a, rest = K.split(c, 1 / 3)  # type: ignore[arg-type]
                b, d = K.split(rest, 0.5)
                for q in (a, b, d):
                    out.append("C " + " ".join(f"{fmt(x)},{fmt(y)}" for x, y in q[1:]))
            elif isinstance(seg, Move):
                out.append("M {},{}".format(*map(fmt, _xy(seg.end))))
            elif isinstance(seg, Close):
                out.append("Z")
            else:
                out.append("L {},{}".format(*map(fmt, _xy(seg.end))))
        el.set("d", " ".join(out))


def _seq(*steps: Scenario) -> Scenario:
    def run(data: bytes) -> bytes:
        for s in steps:
            data = s(data)
        return data

    return run


SVG_SCENARIOS: dict[str, Scenario] = {
    "S0": lambda d: d,
    "S1": _svg(_strip_metadata),
    "S2": _rescale(72 / 96, "px"),
    "S3": _rescale(96 / 72, "px"),
    "S4": _rescale(72 / 25.4, None),
    "S5": _svg(_illustrator_ids),
    "S6": _svg(_flatten_groups),
    "S7": _round(2),
    "S7x3": _round(3),
    "S8": _svg(_wrap),
    "S9": _svg(_delete_ids),
    "S10": _svg(_mirror),
    "S11": _seq(_svg(_affinity), _rescale(300 / 25.4, "px")),
    "S12": _seq(_svg(_strip_metadata), _svg(_text_to_curves)),
    "S13": _svg(lambda root: _bake(root, G.IDENTITY)),
    "S14": _rotate(90),
    "S15": _rotate(180),
    "S16": _rotate(270),
    "S17": _rotate(7.5),
    "S18": _rotate(12.3456),
    "S19": _svg(_split_cubics),
}

# ---------------------------------------------------------------- DXF


def _dxf(fn: Callable[[Drawing], Drawing | None]) -> Scenario:
    def run(data: bytes) -> bytes:
        doc = load_dxf(data)
        return to_bytes(fn(doc) or doc)

    return run


def _scale_all(doc: Drawing, k: float) -> None:
    m = Matrix44.scale(k, k, k)
    for e in doc.modelspace():
        e.transform(m)


def _copy_attribs(e: object) -> dict[str, object]:
    out: dict[str, object] = {"layer": e.dxf.layer}  # type: ignore[attr-defined]
    for key in ("color", "true_color"):
        if e.dxf.hasattr(key):  # type: ignore[attr-defined]
            out[key] = e.dxf.get(key)  # type: ignore[attr-defined]
    return out


def _d1(doc: Drawing) -> None:
    doc.header["$INSUNITS"] = 0
    _scale_all(doc, 1 / 25.4)


def _d2(doc: Drawing) -> None:
    _scale_all(doc, 72 / 96)
    for i, e in enumerate(doc.modelspace()):
        name = e.dxf.layer
        new = name.capitalize() if i % 2 else name.lower()
        if not doc.layers.has_entry(new):
            doc.layers.add(new)
        e.dxf.layer = new


def _d3(doc: Drawing) -> None:
    doc.header["$INSUNITS"] = 1


def _d4(doc: Drawing) -> None:
    rng = random.Random(SEED)
    msp = doc.modelspace()
    lines: list[tuple[G.Pt, G.Pt, dict[str, object]]] = []
    for e in list(msp.query("LWPOLYLINE")):
        if not e.closed:
            continue
        pts = [(x, y) for x, y in e.get_points("xy")]
        attrs = _copy_attribs(e)
        for a, b in zip(pts, pts[1:] + pts[:1], strict=True):
            lines.append((b, a, attrs) if rng.random() < 0.5 else (a, b, attrs))
        msp.delete_entity(e)
    rng.shuffle(lines)
    for a, b, attrs in lines:
        msp.add_line(a, b, dxfattribs=attrs)


def _d5(doc: Drawing) -> None:
    msp = doc.modelspace()
    for i, e in enumerate(list(msp.query("LWPOLYLINE"))):
        pts = [(x, y) for x, y in e.get_points("xy")]
        if e.closed:
            pts = pts + pts[:1]
        attrs = _copy_attribs(e)
        if i % 2 == 0 and len(pts) >= 2:
            msp.add_open_spline(pts, degree=1, dxfattribs=attrs)
        else:
            msp.add_polyline2d(pts, dxfattribs=attrs)
        msp.delete_entity(e)
    for e in list(msp.query("CIRCLE")):
        if e.dxf.layer.upper() != "DRILL":
            continue
        attrs = _copy_attribs(e)
        for start in (0, 90, 180, 270):
            msp.add_arc(e.dxf.center, e.dxf.radius, start, start + 90, dxfattribs=attrs)
        msp.delete_entity(e)


def _text_box(e: object) -> list[G.Pt]:
    p = e.dxf.insert  # type: ignore[attr-defined]
    h = e.dxf.height  # type: ignore[attr-defined]
    w = 0.6 * h * len(e.dxf.text)  # type: ignore[attr-defined]
    return [(p.x, p.y), (p.x + w, p.y), (p.x + w, p.y + h), (p.x, p.y + h)]


def _d6(doc: Drawing) -> None:
    msp = doc.modelspace()
    doc.header["$PROJECTNAME"] = ""
    for e in list(msp):
        e.discard_xdata(C.DXF_XDATA_APPID)
    for e in list(msp.query("TEXT")):
        msp.add_lwpolyline(_text_box(e), close=True, dxfattribs=_copy_attribs(e))
        msp.delete_entity(e)


def _d7(doc: Drawing) -> None:
    msp = doc.modelspace()
    blk = doc.blocks.new("ARTWORK")
    for e in list(msp):
        msp.move_to_layout(e, blk)
        e.dxf.layer = "0"
    msp.add_blockref(
        "ARTWORK", (1000, 500), dxfattribs={"xscale": 1.5, "yscale": 1.5, "layer": "0"}
    )


def _d8(doc: Drawing) -> Drawing:
    out = new(C.DXF_VERSION_COMPAT, setup=False)
    out.header["$INSUNITS"] = doc.header.get("$INSUNITS", 0)
    for layer in doc.layers:
        if not out.layers.has_entry(layer.dxf.name):
            out.layers.add(layer.dxf.name, color=abs(layer.color))
    msp = out.modelspace()
    off = (10_000.0, 10_000.0)

    def mv(p: object) -> G.Pt:
        return (p[0] + off[0], p[1] + off[1])  # type: ignore[index]

    entities: Iterable[Any] = recursive_decompose(doc.modelspace())
    for e in entities:
        attrs: dict[str, object] = {"layer": e.dxf.layer, "color": e.dxf.get("color", 256)}
        if not out.layers.has_entry(e.dxf.layer):
            out.layers.add(e.dxf.layer)
        t = e.dxftype()
        if t == "LINE":
            msp.add_line(mv(e.dxf.start), mv(e.dxf.end), dxfattribs=attrs)
        elif t == "LWPOLYLINE":
            msp.add_lwpolyline(
                [mv(p) for p in e.get_points("xy")], close=e.closed, dxfattribs=attrs
            )
        elif t == "POLYLINE":
            pts = [mv(v.dxf.location) for v in e.vertices]
            msp.add_polyline2d(pts, close=e.is_closed, dxfattribs=attrs)
        elif t == "SPLINE":
            sp = msp.add_spline(degree=e.dxf.degree, dxfattribs=attrs)
            sp.control_points = [(*mv(p), 0.0) for p in e.control_points]
            sp.knots = list(e.knots)
        elif t == "ARC":
            msp.add_arc(
                mv(e.dxf.center), e.dxf.radius, e.dxf.start_angle, e.dxf.end_angle, dxfattribs=attrs
            )
        elif t == "CIRCLE":
            msp.add_circle(mv(e.dxf.center), e.dxf.radius, dxfattribs=attrs)
        elif t == "POINT":
            msp.add_point(mv(e.dxf.location), dxfattribs=attrs)
        elif t == "TEXT":
            msp.add_text(e.dxf.text, height=e.dxf.height, dxfattribs=attrs).set_placement(
                mv(e.dxf.insert)
            )
    return out


def _rotate_dxf(deg: float) -> Callable[[Drawing], None]:
    def fn(doc: Drawing) -> None:
        m = Matrix44.z_rotate(math.radians(deg))
        for e in doc.modelspace():
            e.transform(m)

    return fn


def _d9(doc: Drawing) -> None:
    _d6(doc)
    msp = doc.modelspace()
    for e in list(msp):
        if e.dxf.layer.upper().startswith("IDFD"):
            msp.delete_entity(e)
    for layer in list(doc.layers):
        if layer.dxf.name.upper().startswith("IDFD"):
            doc.layers.remove(layer.dxf.name)


def _d12(doc: Drawing) -> None:
    """Curves saved as polylines, as older CAD exporters and Seamly2D do (chord <= 0.05 mm)."""
    msp = doc.modelspace()
    for e in list(msp.query("SPLINE")):
        if e.dxf.degree == 1:
            continue
        pts = [(v.x, v.y) for v in e.flattening(0.05)]
        closed = G.dist(pts[0], pts[-1]) < 1e-9
        msp.add_lwpolyline(pts[:-1] if closed else pts, close=closed, dxfattribs=_copy_attribs(e))
        msp.delete_entity(e)


def _d13(doc: Drawing) -> None:
    """Each curve span saved as a SPLINE with fit points and end tangents, straight spans as
    LINEs, as CAD programs that store curves by fit points do."""
    msp = doc.modelspace()
    for e in list(msp.query("SPLINE")):
        if e.dxf.degree != 3:
            continue
        attrs = _copy_attribs(e)
        for span in e.construction_tool().bezier_decomposition():
            c = tuple((float(p[0]), float(p[1])) for p in span)
            if _straight_span(c):
                msp.add_line(c[0], c[3], dxfattribs=attrs)
                continue
            fit = [(*K.bezier(c, k / 8), 0.0) for k in range(9)]  # type: ignore[arg-type]
            sp = msp.add_spline(fit, degree=3, dxfattribs=attrs)
            t0, t1 = K.bezier_d(c, 0.0), K.bezier_d(c, 1.0)  # type: ignore[arg-type]
            sp.dxf.start_tangent = (*t0, 0.0)
            sp.dxf.end_tangent = (*t1, 0.0)
        msp.delete_entity(e)


def _straight_span(c: tuple[G.Pt, ...]) -> bool:
    a, d = c[0], c[3]
    n = G.dist(a, d)
    return n > 0 and all(
        abs((d[0] - a[0]) * (q[1] - a[1]) - (d[1] - a[1]) * (q[0] - a[0])) / n < 1e-6
        for q in (c[1], c[2])
    )


DXF_SCENARIOS: dict[str, Scenario] = {
    "D0": lambda d: d,
    "D1": _dxf(_d1),
    "D2": _dxf(_d2),
    "D3": _dxf(_d3),
    "D4": _dxf(_d4),
    "D5": _dxf(_d5),
    "D6": _dxf(_d6),
    "D7": _dxf(_d7),
    "D8": _dxf(_d8),
    "D9": _dxf(_d9),
    "D10": _dxf(_rotate_dxf(90)),
    "D11": _dxf(_rotate_dxf(33)),
    "D12": _dxf(_d12),
    "D13": _dxf(_d13),
}


def apply_scenarios(data: bytes, names: tuple[str, ...]) -> bytes:
    for n in names:
        data = (SVG_SCENARIOS | DXF_SCENARIOS)[n](data)
    return data
