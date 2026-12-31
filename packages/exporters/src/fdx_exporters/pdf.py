"""Minimal true-scale vector PDF writer with one Optional Content Group (layer) per RTVC layer.

The same bytes saved as ``.ai`` open in Illustrator and Affinity as an editable, layered document.
"""

from __future__ import annotations

import io
import math
from typing import Any

from fdx_roundtrip import geom as G
from fdx_roundtrip.colors import hex_to_rgb
from fdx_roundtrip.layout import arrowheads, cut_or_outline, frame, notch_segment
from fdx_schema import CubicSeg, PatternIR
from fdx_schema import rtvc as C
from fdx_schema.design_id import to_layer_name
from fdx_schema.rtvc import ReservedLayer as L
from pypdf import PdfReader

PT_PER_MM = 72 / 25.4
DRILL_RADIUS_MM = 1.5
_KAPPA = 4 * (math.sqrt(2) - 1) / 3


def _n(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _pdf_text(s: str) -> str:
    raw = s.encode("cp1252", errors="replace").decode("latin-1")
    return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _Content:
    def __init__(self) -> None:
        self.ops: list[str] = []

    def color(self, hex_: str, stroke: bool = True) -> None:
        r, g, b = (c / 255 for c in hex_to_rgb(hex_))
        self.ops.append(f"{_n(r)} {_n(g)} {_n(b)} {'RG' if stroke else 'rg'}")

    def polyline(self, pts: list[G.Pt], closed: bool) -> None:
        self.ops.append(f"{_n(pts[0][0])} {_n(pts[0][1])} m")
        self.ops += [f"{_n(x)} {_n(y)} l" for x, y in pts[1:]]
        self.ops.append("h S" if closed else "S")

    def circle(self, c: G.Pt, r: float) -> None:
        k = _KAPPA * r
        x, y = c
        self.ops.append(f"{_n(x + r)} {_n(y)} m")
        for (x1, y1), (x2, y2), (x3, y3) in (
            ((x + r, y + k), (x + k, y + r), (x, y + r)),
            ((x - k, y + r), (x - r, y + k), (x - r, y)),
            ((x - r, y - k), (x - k, y - r), (x, y - r)),
            ((x + k, y - r), (x + r, y - k), (x + r, y)),
        ):
            self.ops.append(f"{_n(x1)} {_n(y1)} {_n(x2)} {_n(y2)} {_n(x3)} {_n(y3)} c")
        self.ops.append("h S")

    def text(self, s: str, p: G.Pt, size: float, hex_: str) -> None:
        self.color(hex_, stroke=False)
        self.ops.append(f"BT /F1 {_n(size)} Tf {_n(p[0])} {_n(p[1])} Td ({_pdf_text(s)}) Tj ET")


def _contour_ops(c: _Content, contour: Any) -> None:
    s0 = contour.segments[0].start
    c.ops.append(f"{_n(s0.x)} {_n(s0.y)} m")
    for s in contour.segments:
        if isinstance(s, CubicSeg):
            c.ops.append(
                " ".join(_n(v) for v in (s.c1.x, s.c1.y, s.c2.x, s.c2.y, s.end.x, s.end.y)) + " c"
            )
        else:
            c.ops.append(f"{_n(s.end.x)} {_n(s.end.y)} l")
    c.ops.append("h S")


def _layers(ir: PatternIR) -> list[tuple[str, str]]:
    names = [(lyr.value, s.hex) for lyr, s in C.LAYER_STYLES.items()]
    return names + [(to_layer_name(ir.design_id), C.ID_LAYER_STYLE.hex)]


def write_pdf(ir: PatternIR) -> bytes:
    x0, y0, x1, y1 = frame(ir)
    layers = _layers(ir)
    c = _Content()
    c.ops.append(
        f"q {_n(PT_PER_MM)} 0 0 {_n(PT_PER_MM)} {_n(-x0 * PT_PER_MM)} {_n(-y0 * PT_PER_MM)} cm"
    )
    c.ops.append(f"{_n(C.STROKE_WIDTH_MM)} w 1 J 1 j")
    ox, oy = C.CALIBRATION_ORIGIN_MM
    side = C.CALIBRATION_SIDE_MM

    for i, (name, hex_) in enumerate(layers):
        c.ops.append(f"/OC /OC{i + 1} BDC")
        c.color(hex_)
        if name == L.CALIBRATION.value:
            c.polyline([(ox, oy), (ox + side, oy), (ox + side, oy + side), (ox, oy + side)], True)
            c.polyline([(ox, oy + side), (ox, oy + side + C.CALIBRATION_TICK_MM)], False)
            c.text(C.CALIBRATION_LABEL, (ox, oy - 7), C.META_TEXT_HEIGHT_MM, hex_)
        elif name == L.META.value:
            c.text(C.META_TEXT_PREFIX + ir.design_id, (ox, oy - 15), C.META_TEXT_HEIGHT_MM, hex_)
        elif name.startswith("ID"):
            c.circle((ox - 5, oy - 14), C.ID_LAYER_DOT_MM / 2)
        for p in ir.pieces:
            if name == L.CUT.value:
                _contour_ops(c, cut_or_outline(p))
            elif name == L.SEW.value:
                _contour_ops(c, p.outline)
            elif name == L.INTERNAL.value:
                for il in p.internal_lines:
                    c.polyline([(q.x, q.y) for q in il.line.points], il.line.closed)
            elif name == L.GRAIN.value:
                a = (p.grainline.start.x, p.grainline.start.y)
                b = (p.grainline.end.x, p.grainline.end.y)
                c.polyline([a, b], False)
                for h in arrowheads(a, b):
                    c.polyline(h, False)
            elif name == L.NOTCH.value:
                for nt in p.notches:
                    c.polyline(list(notch_segment(p, nt)), False)
            elif name == L.DRILL.value:
                for d in p.drill_holes:
                    c.circle((d.x, d.y), DRILL_RADIUS_MM)
            elif name == L.ANNOTATION.value:
                for lb in p.labels:
                    c.text(lb.text, (lb.position.x, lb.position.y), lb.height_mm, hex_)
        c.ops.append("EMC")
    c.ops.append("Q")
    content = ("\n".join(c.ops) + "\n").encode("latin-1")

    w_pt, h_pt = (x1 - x0) * PT_PER_MM, (y1 - y0) * PT_PER_MM
    first_ocg = 7
    ocg_refs = " ".join(f"{first_ocg + i} 0 R" for i in range(len(layers)))
    props = " ".join(f"/OC{i + 1} {first_ocg + i} 0 R" for i in range(len(layers)))
    objects: list[bytes] = [
        f"<< /Type /Catalog /Pages 2 0 R /OCProperties << /OCGs [{ocg_refs}] "
        f"/D << /Name (RTVC) /Order [{ocg_refs}] /ON [{ocg_refs}] >> >> >>".encode(),
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(w_pt)} {_n(h_pt)}] /Contents 4 0 R "
        f"/Resources << /Font << /F1 5 0 R >> /Properties << {props} >> >> >>".encode(),
        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Title ({ir.design_id}) /Subject (RTVC {C.CONTRACT_VERSION}) "
        f"/Keywords ({ir.design_id}) /Producer (fdx) >>".encode(),
    ]
    objects += [f"<< /Type /OCG /Name ({_pdf_text(name)}) >>".encode() for name, _ in layers]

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
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 6 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def check_pdf(data: bytes, ir: PatternIR) -> dict[str, Any]:
    reader = PdfReader(io.BytesIO(data), strict=True)
    page = reader.pages[0]
    w_mm = float(page.mediabox.width) / PT_PER_MM
    h_mm = float(page.mediabox.height) / PT_PER_MM
    x0, y0, x1, y1 = frame(ir)
    root: Any = reader.trailer["/Root"]
    ocgs = [str(o.get_object()["/Name"]) for o in root["/OCProperties"]["/OCGs"]]
    expected = [name for name, _ in _layers(ir)]
    size_ok = abs(w_mm - (x1 - x0)) <= C.TOLERANCE_MM and abs(h_mm - (y1 - y0)) <= C.TOLERANCE_MM
    return {
        "pages": len(reader.pages),
        "mediabox_mm": [round(w_mm, 4), round(h_mm, 4)],
        "ocgs": ocgs,
        "ok": len(reader.pages) == 1 and size_ok and ocgs == expected,
    }
