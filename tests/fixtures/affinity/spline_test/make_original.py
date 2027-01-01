import sys

from ezdxf.filemanagement import new
from fdx_schema import curves as K

out = sys.argv[1]
# Armhole-like S-curve: two cubic spans (mm, y up)
s_curve = [((0, 0), (40, 0), (70, 20), (80, 60)), ((80, 60), (88, 92), (88, 130), (95, 170))]
# Circle r=25 as 4 cubics
k = 0.5522847498 * 25
cx, cy = 200, 85
circle = [
    ((cx + 25, cy), (cx + 25, cy + k), (cx + k, cy + 25), (cx, cy + 25)),
    ((cx, cy + 25), (cx - k, cy + 25), (cx - 25, cy + k), (cx - 25, cy)),
    ((cx - 25, cy), (cx - 25, cy - k), (cx - k, cy - 25), (cx, cy - 25)),
    ((cx, cy - 25), (cx + k, cy - 25), (cx + 25, cy - k), (cx + 25, cy)),
]


def bezier_spline(msp, spans, layer):
    ctrl = [spans[0][0]]
    for s in spans:
        ctrl += [s[1], s[2], s[3]]
    n = len(spans)
    knots = [0.0] * 4 + [float(i) for i in range(1, n) for _ in range(3)] + [float(n)] * 4
    sp = msp.add_spline(dxfattribs={"layer": layer, "degree": 3})
    sp.control_points = [(x, y, 0) for x, y in ctrl]
    sp.knots = knots
    if spans[0][0] == spans[-1][3]:
        sp.closed = False  # clamped, ends meet
    return sp


for version, name in (("R2018", "spline_test_r2018.dxf"), ("R2000", "spline_test_r2000.dxf")):
    doc = new(version, setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    for layer, color in (("CURVES", 5), ("LINES", 1), ("REFERENCE", 7)):
        doc.layers.add(layer, color=color)
    msp = doc.modelspace()
    bezier_spline(msp, s_curve, "CURVES")
    bezier_spline(msp, circle, "CURVES")
    # Same shapes as short lines, shifted 300 mm right, for comparison
    for spans in (s_curve, circle):
        pts = K.flatten(spans)
        msp.add_lwpolyline([(x + 300, y) for x, y in pts], dxfattribs={"layer": "LINES"})
    # 50 mm reference square
    msp.add_lwpolyline(
        [(0, -80), (50, -80), (50, -30), (0, -30)], close=True, dxfattribs={"layer": "REFERENCE"}
    )
    msp.add_text("50 mm square", dxfattribs={"layer": "REFERENCE", "height": 5}).set_placement(
        (0, -92)
    )
    msp.add_text("CURVES: SPLINE", dxfattribs={"layer": "CURVES", "height": 5}).set_placement(
        (0, 190)
    )
    msp.add_text("LINES: polyline", dxfattribs={"layer": "LINES", "height": 5}).set_placement(
        (300, 190)
    )
    doc.saveas(f"{out}/{name}")
    print(name, len(list(msp.query("SPLINE"))), "splines")
