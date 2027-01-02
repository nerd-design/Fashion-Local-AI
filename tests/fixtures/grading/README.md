# Graded reference files (M6.0)

Hand-made from the ASTM D6673 rules in `packages/exporters/AAMA.md` (no CAD export is available).

- `gerber_example.rul`: the Gerber AccuMark rule table quoted in the DH Patterns and Fit ePattern guide (8 sizes, sample 36).
- `square.dxf` + `square.rul`: one 100 × 100 mm square piece, sample M, sizes S M L. Corners (0,0) rule 1 (fixed), (100,0) rule 2 (±10 in x), (100,100) rule 3 (±10 x, ±15 y), (0,100) rule 4 (±15 y). Made by `make_square.py`.
- `chart_5.csv`: a custom five-size chart (not the built-in size table) for the grading tests.
