# DXF-AAMA / ASTM notes (task M2.0)

Reference: Seamly2D 2026.12.28.131 (`Seamly2D -b <name> -d <dir> -f <format> --exportOnlyDetails <file.sm2d>`).
Input: [`tests/fixtures/aama/seamly2d_ref.sm2d`](../../tests/fixtures/aama/seamly2d_ref.sm2d): two straight-edged
pieces (FRONT, BACK), 10 mm seam allowance, one slit notch per piece, a grainline, a dart (internal path),
a label and an anchor point on FRONT.

| Fixture | Seamly2D format | Header |
|---|---|---|
| `seamly2d_aama_r12.dxf` | `-f 20` "R11/12 AAMA" | AC1009, POLYLINE |
| `seamly2d_aama_r14.dxf` | `-f 21` "R13 AAMA" | AC1014, LWPOLYLINE |
| `seamly2d_aama_r2013.dxf` | `-f 27` "2013 AAMA" | AC1027, LWPOLYLINE, `$INSUNITS` 4 |

All three pass `ezdxf` audit with 0 errors. The writer is libdxfrw 0.6.3.

## Findings compared with the M2.2 assumptions

| Topic | M2.2 assumption | Seamly2D reference | Decision for our writer |
|---|---|---|---|
| Container | AAMA R12; ASTM R13 | R12 (AC1009). The "R13" option writes **AC1014**, not R13. Seamly2D has no ASTM option. | **Confirmed:** AAMA = R12. ASTM profile = same content in an **R2000** container (ezdxf cannot write R13; no reference tool writes true R13). |
| Piece | One BLOCK per piece + INSERT | **Confirmed.** Block name = piece name (spaces → `_` in R12). INSERT at (0, 0) on layer 1. Block base (0, 0). | Same. Geometry stays in IR coordinates (the draft layout already keeps pieces apart). |
| Layers | Numeric, layer 0 unused | **Confirmed.** Layers `1 4 6 7 8 11 13 14 15 19`. Layer 0 and Defpoints exist but hold nothing in blocks. `$CLAYER` = 1. | Same. |
| 1 boundary | Closed cut line | **Confirmed:** closed POLYLINE. Seamly2D repeats the first vertex at the end. | Closed flag, no repeated vertex. |
| 14 sew line | Closed sew line | **Confirmed:** closed POLYLINE. | Same. |
| 2 turn / 3 curve points | POINT per vertex | **Not used.** No layer 2 or 3 is declared. | **Omit** in M2 (straight edges). Revisit with curves in M3. |
| 4 notch | POINT on boundary (low confidence) | **Corrected:** a **LINE** (slit), the notch depth long (6 mm), with **one end on the cut line** and the other inside the piece. Seamly2D writes the inside point first. It adds a second LINE on the sew line (`showSecondNotch`). | LINE from the cut line inward (start on the cut line), depth from the IR notch. One LINE per notch. The checker accepts either end on the cut line. |
| 6 mirror | Fold / mirror line | Declared; used only for fold lines. | Emit only for pieces cut on the fold (none yet). |
| 7 grain | Grain LINE | **Confirmed:** one LINE, no arrowheads. | Same. |
| 8 internal | Internal lines | **Confirmed:** open POLYLINE (the dart). | Same. |
| 11 cutouts | Internal cutouts | Declared; cutout paths only. | Same, when the IR has cutouts. |
| 13 drill | Drill POINT | Layer declared but **Seamly2D exports no drill entities** (anchor points are not drills). | **Keep assumption:** POINT on layer 13 (public sources). Confirm in M2.6 with Gerber / CLO import. |
| 15 annotation | Annotation text | **Corrected:** layer 15 is a second **drill** layer in Seamly2D (`aama_layer_drill2`). | Do not put text on 15. |
| 19 text | — | Global (file-level) text layer. | File-level TEXT on layer 19. |
| Piece text | `Piece Name:`, `Size:`, `Quantity:`, `Material:`, `Annotation:` | Seamly2D writes the **user's label lines** as TEXT on **layer 1** inside the block, height 2.5 mm. It does not add fixed keys. | Write the keyed lines as TEXT on layer 1, height 2.5 mm. `Annotation:` carries the design_id. |
| Units | mm | R12 has no `$INSUNITS` (units are implied by the file). R2013 sets `$INSUNITS` 4 (mm). | Same: mm, `$INSUNITS` 4 where the version supports it. |
| Y axis | — | Seamly2D flips its y-down scene to DXF y-up. | Our IR is y-up already: no flip. |

## Open points for M2.6 (manual import checks)

1. Drill POINT on layer 13 is read as a drill hole by Gerber AccuMark and CLO 3D.
2. Keyed TEXT lines are read as piece attributes (name, quantity).
3. The R2000 ASTM profile imports in tools that ask for "ASTM".

## Curves (task M3.0)

Input: [`seamly2d_ref_curve.sm2d`](../../tests/fixtures/aama/seamly2d_ref_curve.sm2d) adds a piece CURVE with one
simple spline (C2 → C3, handles 55 mm) and a notch at the spline end. Output:
[`seamly2d_curve_aama_r12.dxf`](../../tests/fixtures/aama/seamly2d_curve_aama_r12.dxf) (`-f 20`).

| Topic | Seamly2D reference | Decision for our writer |
|---|---|---|
| Curve on cut line (1) and sew line (14) | **Dense POLYLINE** only. 33 points over 175 mm of curve, step ≈ 5.4 mm, chord error ≈ 0.03 mm. No SPLINE, no bulge. | Adaptive flattening, chord error ≤ 0.05 mm. |
| 2 turn / 3 curve points | **Not used**, also with curves. No layer 2 or 3. | **Omit.** Corners and curve points are not marked. |
| R2013 (`-f 27`) | Same points as LWPOLYLINE. | Same for ASTM (R2000). |
| Sew line on a curved piece | Open POLYLINE (last vertex does not meet the first). | Keep our closed sew line. |

## Affinity curves (task M3.0)

Source: the real Affinity export in [`tests/fixtures/affinity/`](../../tests/fixtures/affinity/).

| Topic | Affinity | Decision |
|---|---|---|
| DXF curve entity (export) | **SPLINE, degree 3, no fit points, no weights.** Knots `0 0 0 0 1 1 1 2 2 2 … n n n n`: every interior knot is triple, so each span is one exact cubic Bézier. | Reader: split a SPLINE at triple knots into Bézier spans (exact). Other SPLINEs: convert with ezdxf to Béziers. |
| DXF curve entity (import) | **Confirmed** ([`spline_test/`](../../tests/fixtures/affinity/spline_test/)): this SPLINE form opens as true curves (3 nodes for 2 spans, 4 nodes for a circle). An edited node comes back in the same form, other points exact. | Draft DXF writes cubics as this SPLINE form. No lines fallback needed. |
| SVG curves | Path `C` commands; circles as 4 cubics. | Reader keeps `C` segments. |

## Grading (task M6.0)

Sources: the ASTM D6673 ePattern guide by DH Patterns and Fit (2011–2012), which quotes the
standard and a Gerber AccuMark 8.4.1 rule table; the D6673-10 sample pages; Patro's layer table.
D6673-10 was withdrawn in 2019 with no successor, so CAD tools still use it as written.

| Topic | Rule | Decision for our writer |
|---|---|---|
| Grade point | A point that a rule moves. It is a turn point (layer 2) or curve point (3) on the boundary (1), internal lines (8), cutouts (11) or sew line (14); also mirror-line ends (6), drill holes (13). | Every node of the IR (corner or parameter node) is a grade point on layer 2, plus every flattened curve vertex on layer 3. |
| Rule number on a point | TEXT `# <id>` at the point's XY, on layer 5; for a notch, on layer 4. An optional alternate id: `# <id>,<id2>`. | `# n` TEXT on layer 5 at each grade point; notches get `# n` on layer 4. |
| Points without a rule | Graded in proportion between the neighbouring grade points (else zero). | Give every boundary vertex a rule, so a CAD regrade equals our graded IR (no CAD interpolation). |
| Grade axes | X axis along the grade reference line (layer 5 LINE) or an alternate one. | A horizontal layer 5 line through the piece origin, so rule dx/dy are IR dx/dy. |
| Fixed points | A point that must not move needs a zero rule. | Rule 1 is all zeros; fixed points use it. |
| `.RUL` file | ASCII. Header `ASTM/D13 Proposal 1 Version: D 6673-04`, `AUTHOR:`, `PRODUCT:`, `VERSION:`, `CREATION DATE: dd-mm-yyyy`, `CREATION TIME: hh:mm`, `UNITS: METRIC` (mm, 2 decimals) or `ENGLISH` (in, 4 decimals), `GRADE RULE TABLE: <name>`, `NUMBER OF SIZES: n`, `SIZE LIST: <small … large, incl. sample>`, `SAMPLE SIZE: <name>`. Then per rule `RULE: DELTA <id>` and n pairs `dx, dy`, one per size in list order, **measured from the sample** (the sample's pair is `0.00, 0.00`). Ends with `END`. Separators: comma, space, tab or newline. | Writer: metric, 2 decimals, 4 pairs per line, same file stem as the DXF. Reader: tolerant of any separator. |
| Style system text | Layer 1 multiline: `Style Name`, `Creation Date`, `Creation Time`, `Author: vendor;application;release`, `Sample Size`, `Grade Rule Table`, `Units`, `ASTM/D13 Proposal 1 Version`, `Curve Tolerance`. | Add `Sample Size:` and `Grade Rule Table:` to our file text. |
| Graded nest (ASTM) | One DXF block per size per piece, same piece name, piece text `Size Name: <size>`; blocks repeat all points in the same order as the sample; graded blocks have **no** layers 2, 3, 4, 80–83 or 5. | ASTM profile: grade points + `.RUL` like AAMA, **and** a separate graded nest file (`.astm-nest.dxf`) for tools that read nests. |

Decision for ASTM (M6.0 DoD): both forms. The rule file is what Gerber- and Lectra-class CAD
import; the nest is the fallback for tools without a rule engine, and it is easy to check by eye.

Reference set: [`tests/fixtures/grading/`](../../tests/fixtures/grading/) holds the Gerber rule
table from the guide (`gerber_example.rul`) and a hand-made square piece (`square.rul` +
`square.dxf`, three sizes). Both were written by hand from the rules above; no CAD export is
available, so they test our reader, not CAD compatibility. A real CAD import stays a user check.

### Graded writer (task M6.3)

`fdx_exporters.grading`. `fdx finalize` writes, for a pattern with grade rules:

| File | Content |
|---|---|
| `<stem>.aama.dxf`, `<stem>.astm.dxf` | Sample pieces plus grade points: every cut-line and sew-line vertex (layer 2 at a corner or segment joint, else 3) and every internal-line vertex, each with `# n` on layer 5; notches have `# n` on layer 4 at the cut-line end; drill points have `# n` on layer 5. One layer 5 reference line per piece, horizontal. File text adds `Grade Rule Table: <stem>`. |
| `<stem>.rul` | The rule table: metric, 2 decimals, rule 1 is all zeros, equal rules share a number. A curve point (layer 3) also takes an existing rule within 0.05 mm in every size. |
| `<stem>.astm-nest.dxf` | ASTM graded nest: block `<piece>_<size>` per size with `Size Name:`; only the sample block has notches. |

How vertices match across sizes:

1. Sew line: every size has the same segments, so each is flattened at the same curve parameters.
2. Cut line: it is an offset, and its segments differ per size. The writer matches corners
   (a turn over 20° measured over 1 mm of arc) in ring order, and points between two corners by
   the fraction of arc length. It takes the vertices of every size, so each size's kinks get a point.
   A different corner count per size stops the export with a clear message.
3. Notches: the rule moves the notch point on the cut line; CAD tools redraw its direction.

The checker regrades every size from the DXF and `.rul` (point + rule, as a CAD tool does) and
compares it with the graded IR: 0.1 mm limit, ~0.05 mm measured on the 5-size bodice.
