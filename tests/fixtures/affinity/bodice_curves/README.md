# Real Affinity curve edits of the curved bodice (task M3.6)

`original/`: the M3 draft (`bodice_from_spec`, curved), opened in Affinity and edited by hand.

| File | Edit in Affinity | Stage 2 result |
|---|---|---|
| `…__bodice.dxf` | Sleeve-cap peak (a smooth node) raised 6.44 mm (and 0.51 mm toward the front); cap sides 265.78 → 270.71 / 270.03 mm; cut line not moved | Rejected: `ease_out_of_range` on both cap seams (+19.93 / +19.25 mm, planned +15 ± 2), `notch_match`, SLEEVE `seam_allowance` 3.96 mm |
| `…__bodice.svg` | Same sleeve edit, plus the FRONT armhole reshaped: 250.78 → 279.76 mm; its notch left 19 mm off the curve | Rejected: as above, plus `ease_out_of_range` −9.74 mm on the front cap seam and FRONT `seam_allowance` 32.5 mm |

Findings:

1. Curves come back exactly (2 cubics per edge, as drawn).
2. Affinity exported this SVG at **150 DPI** (known ratio `px@150`); the spline test was 300 DPI, M1 was 72 DPI.
3. A smooth corner (the cap peak) can move: the reader now matches a smooth reference corner to the nearest node within 25 mm (it needed a node within 1 mm before).
4. Designers edit the sewing line but not the cut line, so the cut line no longer matches.
