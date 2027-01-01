"""RTVC DXF writer and defensive reader (spec 5.5)."""

from __future__ import annotations

import io
from collections.abc import Iterable
from typing import Any

from ezdxf import colors as dxf_colors
from ezdxf import recover as dxf_recover
from ezdxf.disassemble import recursive_decompose
from ezdxf.document import Drawing
from ezdxf.filemanagement import new
from ezdxf.path import make_path
from ezdxf.path.commands import Curve3To, Curve4To, LineTo, MoveTo
from fdx_schema import CubicSeg, PatternIR, Piece
from fdx_schema import curves as K
from fdx_schema import rtvc as C
from fdx_schema.design_id import to_layer_name
from fdx_schema.rtvc import ReservedLayer as L

from . import geom as G
from .colors import hex_to_rgb
from .layout import arrowheads, cut_or_outline, notch_segment
from .names import parse_name
from .recover import IdCarrier, IngestResult, RawItem, SourceInfo, recover

DRILL_RADIUS_MM = 1.5
_INSUNITS_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}


def _ring(piece: Piece, which: str) -> list[G.Pt]:
    contour = piece.outline if which == "sew" else cut_or_outline(piece)
    return contour.ring()


def bezier_spline(msp: Any, segs: list[K.Seg], attribs: dict[str, Any]) -> Any:
    """Closed chain of lines and cubics as one degree-3 SPLINE with triple interior knots: each
    span is one exact Bezier (lines as straight cubics). This is the form Affinity reads and
    writes."""
    ctrl: list[G.Pt] = [segs[0][0]]
    for q in segs:
        if len(q) == 2:
            a, b = q
            ctrl += [
                (a[0] + (b[0] - a[0]) / 3, a[1] + (b[1] - a[1]) / 3),
                (a[0] + 2 * (b[0] - a[0]) / 3, a[1] + 2 * (b[1] - a[1]) / 3),
                b,
            ]
        else:
            ctrl += [q[1], q[2], q[3]]
    n = len(segs)
    sp = msp.add_spline(dxfattribs={**attribs, "degree": 3})
    sp.control_points = [(x, y, 0.0) for x, y in ctrl]
    sp.knots = [0.0] * 4 + [float(i) for i in range(1, n) for _ in range(3)] + [float(n)] * 4
    return sp


def _contour_entity(msp: Any, piece: Piece, which: str, attribs: dict[str, Any]) -> Any:
    contour = piece.outline if which == "sew" else cut_or_outline(piece)
    if any(isinstance(s, CubicSeg) for s in contour.segments):
        return bezier_spline(msp, [s.pts() for s in contour.segments], attribs)
    return msp.add_lwpolyline(contour.ring(), close=True, dxfattribs=attribs)


def _entity_path(e: Any, closed: bool) -> list[K.Seg]:
    """Exact lines and cubics from an ezdxf path (Beziers for SPLINE, ARC, bulges)."""
    path = make_path(e)
    segs: list[K.Seg] = []
    cur = (path.start.x, path.start.y)
    for cmd in path.commands():
        end = (cmd.end.x, cmd.end.y)
        if isinstance(cmd, MoveTo):
            cur = end
            continue
        if isinstance(cmd, LineTo):
            segs.append((cur, end))
        elif isinstance(cmd, Curve3To):
            c = (cmd.ctrl.x, cmd.ctrl.y)
            segs.append(
                (
                    cur,
                    (cur[0] + 2 / 3 * (c[0] - cur[0]), cur[1] + 2 / 3 * (c[1] - cur[1])),
                    (end[0] + 2 / 3 * (c[0] - end[0]), end[1] + 2 / 3 * (c[1] - end[1])),
                    end,
                )
            )
        elif isinstance(cmd, Curve4To):
            segs.append((cur, (cmd.ctrl1.x, cmd.ctrl1.y), (cmd.ctrl2.x, cmd.ctrl2.y), end))
        cur = end
    if closed and segs and G.dist(segs[-1][-1], segs[0][0]) > 0:
        segs.append((segs[-1][-1], segs[0][0]))
    return segs


def build_dxf(ir: PatternIR, version: str = C.DXF_VERSION) -> Drawing:
    doc = new(version, setup=False)
    true_color = doc.dxfversion >= "AC1018"
    doc.header["$INSUNITS"] = C.DXF_INSUNITS_MM
    doc.header["$MEASUREMENT"] = 1
    doc.header["$PROJECTNAME"] = ir.design_id
    doc.appids.add(C.DXF_XDATA_APPID)
    msp = doc.modelspace()

    id_layer = to_layer_name(ir.design_id)
    styles = {lyr.value: s for lyr, s in C.LAYER_STYLES.items()} | {id_layer: C.ID_LAYER_STYLE}
    for name, s in styles.items():
        layer = doc.layers.add(name, color=s.aci)
        if true_color:
            layer.rgb = hex_to_rgb(s.hex)

    def attrs(layer: str) -> dict[str, Any]:
        s = styles[layer]
        a: dict[str, Any] = {"layer": layer, "color": s.aci}
        if true_color:
            a["true_color"] = dxf_colors.rgb2int(hex_to_rgb(s.hex))
        return a

    def tag(entity: Any, *values: str) -> None:
        entity.set_xdata(C.DXF_XDATA_APPID, [(1000, v) for v in values])

    def text(s: str, p: G.Pt, height: float, layer: str) -> None:
        msp.add_text(s, height=height, dxfattribs=attrs(layer)).set_placement(p)

    ox, oy = C.CALIBRATION_ORIGIN_MM
    side = C.CALIBRATION_SIDE_MM
    cal = L.CALIBRATION.value
    sq = msp.add_lwpolyline(
        [(ox, oy), (ox + side, oy), (ox + side, oy + side), (ox, oy + side)],
        close=True,
        dxfattribs=attrs(cal),
    )
    tag(sq, ir.design_id, f"contract={C.CONTRACT_VERSION}")
    msp.add_line((ox, oy + side), (ox, oy + side + C.CALIBRATION_TICK_MM), dxfattribs=attrs(cal))
    text(C.CALIBRATION_LABEL, (ox, oy - 7), C.META_TEXT_HEIGHT_MM, cal)

    for piece in ir.pieces:
        pt = f"piece={piece.name}"
        tag(_contour_entity(msp, piece, "cut", attrs(L.CUT.value)), pt)
        tag(_contour_entity(msp, piece, "sew", attrs(L.SEW.value)), pt)
        for il in piece.internal_lines:
            pts = [(p.x, p.y) for p in il.line.points]
            e = msp.add_lwpolyline(pts, close=il.line.closed, dxfattribs=attrs(L.INTERNAL.value))
            tag(e, pt)
        a = (piece.grainline.start.x, piece.grainline.start.y)
        b = (piece.grainline.end.x, piece.grainline.end.y)
        tag(msp.add_line(a, b, dxfattribs=attrs(L.GRAIN.value)), pt)
        for head in arrowheads(a, b):
            tag(msp.add_lwpolyline(head, dxfattribs=attrs(L.GRAIN.value)), pt)
        for n in piece.notches:
            p, q = notch_segment(piece, n)
            tag(msp.add_line(p, q, dxfattribs=attrs(L.NOTCH.value)), pt)
        for h in piece.drill_holes:
            tag(msp.add_circle((h.x, h.y), DRILL_RADIUS_MM, dxfattribs=attrs(L.DRILL.value)), pt)
            tag(msp.add_point((h.x, h.y), dxfattribs=attrs(L.DRILL.value)), pt)
        for lb in piece.labels:
            text(lb.text, (lb.position.x, lb.position.y), lb.height_mm, L.ANNOTATION.value)

    text(C.META_TEXT_PREFIX + ir.design_id, (ox, oy - 15), C.META_TEXT_HEIGHT_MM, L.META.value)
    msp.add_circle((ox - 5, oy - 14), C.ID_LAYER_DOT_MM / 2, dxfattribs=attrs(id_layer))
    return doc


def to_bytes(doc: Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def write_dxf(ir: PatternIR, version: str = C.DXF_VERSION) -> bytes:
    return to_bytes(build_dxf(ir, version))


def normalize_newlines(data: bytes) -> bytes:
    """Affinity writes bare-CR line endings mixed with CRLF; ezdxf and many CAD tools need LF."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def load_dxf(data: bytes) -> Drawing:
    doc, _auditor = dxf_recover.read(io.BytesIO(normalize_newlines(data)))
    return doc


# ---------------------------------------------------------------- reader


def _entity_color(e: Any, doc: Drawing) -> tuple[tuple[int, int, int] | None, int | None]:
    if e.dxf.hasattr("true_color"):
        return dxf_colors.int2rgb(e.dxf.true_color), None
    aci = e.dxf.get("color", 256)
    if aci in (0, 256):
        layer = doc.layers.get(e.dxf.layer) if doc.layers.has_entry(e.dxf.layer) else None
        if layer is None:
            return None, None
        if layer.has_dxf_attrib("true_color"):
            return dxf_colors.int2rgb(layer.dxf.true_color), None
        aci = abs(layer.color)
    return None, aci


def extract_dxf(data: bytes, file_name: str) -> tuple[list[RawItem], SourceInfo]:
    doc = load_dxf(data)
    info = SourceInfo(format="dxf", file_name=file_name, y_down=False)
    units = doc.header.get("$INSUNITS", 0)
    info.declared_mm_per_unit = _INSUNITS_MM.get(units)
    if proj := doc.header.get("$PROJECTNAME", ""):
        info.id_candidates.append(("attribute", str(proj)))
    info.layer_names += [layer.dxf.name for layer in doc.layers]

    msp = doc.modelspace()

    items: list[RawItem] = []
    skipped: dict[str, int] = {}
    meta_ids: list[tuple[IdCarrier, str]] = []
    entities: Iterable[Any] = recursive_decompose(msp)
    for e in entities:
        t = e.dxftype()
        layer_name = e.dxf.get("layer", "0")
        parsed = parse_name(layer_name)
        piece = parsed.piece
        if e.has_xdata(C.DXF_XDATA_APPID):
            for _code, value in e.get_xdata(C.DXF_XDATA_APPID):
                v = str(value)
                if v.startswith("piece="):
                    piece = v.removeprefix("piece=")
                elif v.startswith("contract="):
                    info.contract_version = v.removeprefix("contract=")
                else:
                    meta_ids.append(("metadata", v))
        rgb, aci = _entity_color(e, doc)
        base: dict[str, Any] = {"layer": parsed.layer, "piece": piece, "rgb": rgb, "aci": aci}

        if t == "LINE":
            items.append(RawItem("poly", [e.dxf.start.vec2, e.dxf.end.vec2], **base))
        elif t == "LWPOLYLINE":
            if any(b[0] for b in e.get_points("b")):
                segs = _entity_path(e, bool(e.closed))
                pts = K.flatten(segs)
                items.append(RawItem("poly", pts, closed=bool(e.closed), segs=segs, **base))
            else:
                pts = [(x, y) for x, y in e.get_points("xy")]
                items.append(RawItem("poly", pts, closed=bool(e.closed), **base))
        elif t == "POLYLINE":
            pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
            items.append(RawItem("poly", pts, closed=bool(e.is_closed), **base))
        elif t == "SPLINE":
            if e.dxf.degree == 1:
                src = e.control_points if e.control_point_count() else e.fit_points
                pts = [(p[0], p[1]) for p in src]
                items.append(RawItem("poly", pts, closed=bool(e.closed), **base))
            else:
                segs = _entity_path(e, bool(e.closed))
                items.append(
                    RawItem("poly", K.flatten(segs), closed=bool(e.closed), segs=segs, **base)
                )
        elif t in ("ARC", "ELLIPSE"):
            segs = _entity_path(e, False)
            items.append(RawItem("poly", K.flatten(segs), segs=segs, **base))
        elif t == "CIRCLE":
            c = e.dxf.center
            items.append(RawItem("circle", [(c.x, c.y)], radius=e.dxf.radius, **base))
        elif t == "POINT":
            p = e.dxf.location
            items.append(RawItem("point", [(p.x, p.y)], **base))
        elif t == "TEXT":
            p = e.dxf.insert
            items.append(RawItem("text", [(p.x, p.y)], text=e.dxf.text, **base))
        elif t == "MTEXT":
            p = e.dxf.insert
            items.append(RawItem("text", [(p.x, p.y)], text=e.plain_text(), **base))
        else:
            skipped[t] = skipped.get(t, 0) + 1

    info.id_candidates = meta_ids + info.id_candidates
    for t, n in sorted(skipped.items()):
        info.warnings.append(f"{n} unsupported {t} entit{'y' if n == 1 else 'ies'} ignored")
    for it in items:
        it.points = [(float(p[0]), float(p[1])) for p in it.points]
        if it.segs is not None:
            it.segs = [tuple((float(p[0]), float(p[1])) for p in q) for q in it.segs]  # type: ignore[misc]
    return items, info


def read_dxf(data: bytes, file_name: str, reference: PatternIR | None = None) -> IngestResult:
    items, info = extract_dxf(data, file_name)
    return recover(items, info, reference)
