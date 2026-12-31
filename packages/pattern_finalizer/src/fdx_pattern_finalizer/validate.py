"""Minimal Stage 2 geometry validation."""

from __future__ import annotations

import shapely
from fdx_schema import PatternIR
from fdx_schema import rtvc as C
from shapely.geometry import Point, Polygon


def validate(ir: PatternIR) -> list[str]:
    issues: list[str] = []
    for p in ir.pieces:
        sew = Polygon([(s.start.x, s.start.y) for s in p.outline.segments])
        if not sew.is_valid:
            issues.append(f"{p.name}: sewing line is self-intersecting or invalid")
            continue
        if sew.area <= 0:
            issues.append(f"{p.name}: sewing line has no area")
        if p.cut_line is None:
            if p.seam_allowance_mm > 0:
                issues.append(f"{p.name}: no cut line but seam allowance {p.seam_allowance_mm} mm")
            continue
        cut = Polygon([(s.start.x, s.start.y) for s in p.cut_line.segments])
        if not cut.is_valid:
            issues.append(f"{p.name}: cut line is self-intersecting or invalid")
            continue
        if not cut.buffer(1e-6).contains(sew):
            issues.append(f"{p.name}: cut line does not contain the sewing line")
        expected = sew.buffer(p.seam_allowance_mm, join_style="mitre", mitre_limit=10)
        dev = float(shapely.hausdorff_distance(expected.exterior, cut.exterior, densify=0.05))
        if dev > C.TOLERANCE_MM:
            issues.append(
                f"{p.name}: cut line deviates {dev:.3f} mm from sewing line + "
                f"{p.seam_allowance_mm} mm allowance"
            )
        for n in p.notches:
            d = sew.exterior.distance(Point(n.position.x, n.position.y))
            if d > C.TOLERANCE_MM:
                issues.append(f"{p.name}: notch {n.edge_id} is {d:.3f} mm off the sewing line")
        for end in (p.grainline.start, p.grainline.end):
            if not cut.contains(Point(end.x, end.y)):
                issues.append(f"{p.name}: grainline leaves the piece")
                break
    return issues
