# Affinity SPLINE round-trip (task M3.0)

`original_r2018.dxf` is made by `make_original.py` (run with `uv run python make_original.py <dir>`).
It has an S-curve (2 cubic spans) and a circle (4 spans) as degree-3 SPLINEs with triple knots, the
same curves as polylines on layer LINES, and a 50 mm square on layer REFERENCE.

`affinity_edited_r2018.dxf`: opened in Affinity, the middle node of the S-curve moved, exported as
DXF with default settings.

| Check | Result |
|---|---|
| SPLINE import | True curves: S-curve 3 nodes, circle 4 nodes |
| Export form | Same: degree 3, triple interior knots, no fit points, no weights |
| Edit | Middle node and its two handles moved by (+6.689, −3.302) mm; other points exact |
| Scale | Square 50.000 × 50.000 mm |
| Position | Whole drawing moved by (+26.388, +119.651) mm (page placement) |
| Line endings | Mixed CR / CRLF, as in the M1 fixtures |
| Text | Converted to SPLINE / LWPOLYLINE outlines |

`affinity_edited.svg`: the same edited document exported as SVG from Affinity.

| Check | Result |
|---|---|
| Curves | Path `C` commands: S-curve 2 cubics, circle 4 cubics (`…Z`). Same edited node as the DXF: (86.689, 56.698) mm |
| Polylines | Path `L` commands (many nodes) |
| Units | **300 DPI** (11.811 px/mm), no per-layer matrix scale (the M1 export used 72 DPI). Known ratio `px@300` |
| Y axis | Flipped (SVG y-down); one translate per layer |
| Square | `<rect>` 590.551 × 590.551 px = 50.000 mm |
| Text | Kept as `<text>` (the DXF converts text to outlines) |
