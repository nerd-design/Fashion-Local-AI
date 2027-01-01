"""Shared drawing layout for all writers (SVG, DXF, PDF): frame, notches, grain arrows."""

from __future__ import annotations

import math

from fdx_schema import Contour, Notch, PatternIR, Piece
from fdx_schema import curves as K
from fdx_schema import rtvc as C

from . import geom as G

FRAME_MARGIN_MM = 10.0
ARROW_MM = 8.0
ARROW_DEG = 25.0


def cut_or_outline(piece: Piece) -> Contour:
    return piece.cut_line or piece.outline


def _piece_points(piece: Piece) -> list[G.Pt]:
    pts: list[G.Pt] = []
    for c in (piece.outline, piece.cut_line):
        if c:
            for s in c.segments:
                pts += [(s.start.x, s.start.y), (s.end.x, s.end.y)]
    pts += [(piece.grainline.start.x, piece.grainline.start.y)]
    pts += [(piece.grainline.end.x, piece.grainline.end.y)]
    pts += [(p.x, p.y) for il in piece.internal_lines for p in il.line.points]
    pts += [(lb.position.x, lb.position.y) for lb in piece.labels]
    return pts


def frame(ir: PatternIR) -> tuple[float, float, float, float]:
    """Drawing frame in IR mm: the calibration block lives below-left of the origin."""
    ox, oy = C.CALIBRATION_ORIGIN_MM
    pts = [p for piece in ir.pieces for p in _piece_points(piece)]
    _, _, x1, y1 = G.bbox(pts + [(ox + C.CALIBRATION_SIDE_MM, oy + C.CALIBRATION_SIDE_MM)])
    return ox - FRAME_MARGIN_MM, oy - 25.0, x1 + FRAME_MARGIN_MM, y1 + FRAME_MARGIN_MM


def notch_segment(piece: Piece, notch: Notch) -> tuple[G.Pt, G.Pt]:
    """Notch drawn from its position on the sewing line outward, ``depth_mm`` long."""
    edge = piece.outline.edge_pts(notch.edge_id)
    p = (notch.position.x, notch.position.y)
    s = K.project(edge, p)[0]
    total = K.edge_length(edge)
    a = K.point_at(edge, max(s - 0.05, 0.0))
    b = K.point_at(edge, min(s + 0.05, total))
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    sign = 1.0 if G.signed_area(piece.outline.ring()) > 0 else -1.0
    nx, ny = sign * dy / n, -sign * dx / n
    return p, (p[0] + nx * notch.depth_mm, p[1] + ny * notch.depth_mm)


def arrowheads(a: G.Pt, b: G.Pt) -> list[list[G.Pt]]:
    out = []
    for tip, tail in ((b, a), (a, b)):
        ang = math.atan2(tail[1] - tip[1], tail[0] - tip[0])
        wings = [
            (
                tip[0] + ARROW_MM * math.cos(ang + s * math.radians(ARROW_DEG)),
                tip[1] + ARROW_MM * math.sin(ang + s * math.radians(ARROW_DEG)),
            )
            for s in (-1, 1)
        ]
        out.append([wings[0], tip, wings[1]])
    return out
