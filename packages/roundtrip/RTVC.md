# Round-Trip Vector Contract (RTVC) v0.1

The RTVC is the set of rules that lets a draft pattern leave our system as SVG or DXF, get edited by
hand in Affinity, Illustrator or Inkscape, and come back with its **identity**, **layers** and
**true scale** intact.

All numbers in this document come from
[`packages/schema/src/fdx_schema/rtvc.py`](../schema/src/fdx_schema/rtvc.py). That file is the source
of truth. The E2E suite checks that the layer table below matches it.

## 1. Units and axes

1. Inside the system everything is **millimetres**, origin bottom-left, **Y up** (CAD convention).
2. SVG files are written with `width="<W>mm" height="<H>mm" viewBox="0 0 W H"` (1 user unit = 1 mm).
   The SVG writer and reader flip Y.
3. DXF files are written with `$INSUNITS = 4` (mm), version `R2013` (`R2000` on request).
4. Declared units (SVG `width`/`height`, DXF `$INSUNITS`) are **cross-checks only**. Scale always
   comes from the calibration square.

## 2. Calibration square

1. One square, **50 mm × 50 mm**, stroke only, stroke `#FF00FF`, stroke width 0.25 mm, on layer
   `CALIBRATION`.
2. Lower-left corner at IR **(−70, −70) mm**. IR layouts start at (0, 0), so the square sits 20 mm
   left of and below the artwork. The reader maps the square back to this spot, so any move of
   the whole artwork is undone.
3. One **orientation tick**: a 5 mm line from the top-left corner, pointing up. Used to detect
   mirroring.
4. Label: `CALIBRATION 50 mm - DO NOT SCALE OR EDIT`.
5. Reader:
   1. Find the square by layer, else by stroke color, else by shape (closed 4-point path, equal
      sides, with tick).
   2. Measure the geometry bounding box (not the stroke) after all transforms.
   3. `mm_per_unit = 50 / side`, separately for x and y.
   4. Reject the file if x and y differ by more than 0.1 % (non-uniform scaling).
   5. Snap to a known ratio if within 0.2 % (`KNOWN_RATIOS`: mm, cm, inch, px at 72/96/150/300 DPI,
      and all DPI-mismatch combinations). The ratio table is checked at import so no two entries
      are close enough to be confused.
   6. **Rotation is fixed automatically**, at any angle. The fine angle comes from the four 50 mm
      edges; the tick picks the quarter turn. The angle snaps to the 0.1° grid only when the grid
      value lies within the measurement noise (corner residual or the decimal precision of the
      coordinates), so a free-hand angle such as 12.3456° is kept exactly.
   7. Mirrored files (tick on the wrong side, with or without rotation) are **reported as errors**,
      not fixed.

## 3. design_id

Format: `FD-<ULID>-<check>`, e.g. `FD-01MB78QN00000G40R40M30E209-R`.

- ULID: 26 Crockford base32 characters (time-sortable).
- Check char: Luhn mod 36 over `0-9A-Z`. It catches a mistyped or partly deleted id.
- Only upper-case letters, digits and hyphens.

It is written in five places:

| # | Carrier | SVG | DXF |
|---|---|---|---|
| 1 | Hidden metadata | `<metadata>` with `rtvc:designId`, `rtvc:contractVersion` | XDATA, app id `RTVC` |
| 2 | Attribute / header | `data-design-id` on `<svg>` | `$PROJECTNAME` |
| 3 | ID layer | layer `ID<id without hyphens>` holding a 1 mm dot | same layer name |
| 4 | Visible text | `DESIGN_ID <id>` on layer `META`, 3 mm | `TEXT` on layer `META` |
| 5 | File name | `<design_id>__<slug>.svg` | `<design_id>__<slug>.dxf` |

The reader tries them in that order and fails with a clear error if none works.

## 4. Reserved layers

Layer names are **upper-case A–Z only**. Each layer has a fixed stroke color, chosen to match a DXF
ACI color index, so shapes can be sorted even if layers are lost or merged.

| Layer | Content | Stroke | ACI | Designer may edit |
|---|---|---|---|---|
| `CALIBRATION` | 50 mm square, tick, label | `#FF00FF` | 6 | no |
| `CUT` | cut line (sewing line + allowance) | `#FF0000` | 1 | yes |
| `SEW` | sewing line | `#0000FF` | 5 | yes |
| `GRAIN` | grainline | `#00FF00` | 3 | yes |
| `NOTCH` | notches | `#FF7F00` | 30 | yes |
| `DRILL` | drill holes | `#7F00FF` | 190 | yes |
| `INTERNAL` | darts, placement and fold lines | `#00FFFF` | 4 | yes |
| `ANNOTATION` | piece name, cut count, notes | `#000000` | 7 | yes |
| `META` | design_id text | `#808080` | 8 | no |

Pieces: inside each layer, each piece is a group `PIECE<NAME>` (e.g. `PIECEFRONT`). Each element
`id` also carries the layer and piece name (`CUTFRONT`, `SEWFRONT`, …).

Reader layer matching, in order:

1. SVG `affinity:id` / `serif:id` (Affinity), then `inkscape:label`, compared case-insensitively.
2. `id`, after removing Illustrator escapes (`_x5F_` → `_`, trailing `_1_` counters) and all
   non-letters.
3. Stroke color, nearest palette entry within ΔE2000 ≤ 10. DXF: true color, then ACI.
4. Else `UNCLASSIFIED`, with a warning.

## 5. Writer rules

PDF and PDF-compatible `.ai` exports carry one PDF layer (Optional Content Group) per reserved
layer plus the `ID…` layer, in the order of the table above.


1. All geometry as `<path>` (SVG) or closed `LWPOLYLINE` / `LINE` / `CIRCLE` / `POINT` (DXF).
2. Fill none, stroke 0.25 mm, inline `stroke` attributes only (no CSS classes, no `vector-effect`,
   no clip paths, no symbols, no embedded fonts).
3. DXF entities carry **explicit** color (not BYLAYER).
4. `rtvc:contractVersion="0.1"`. The reader warns if missing and fails on a newer major version.

## 6. DXF reader rules

Affinity DXF export is undocumented and has known unit problems, so the DXF reader is defensive:

1. Normalizes line endings first (Affinity writes bare CR mixed with CRLF).
2. Accepts `LINE`, `LWPOLYLINE`, 2D `POLYLINE`, `ARC`, `CIRCLE`, `ELLIPSE`, `SPLINE` (flattened at
   0.005 mm chord error), `POINT`, `TEXT`, `MTEXT`, and `INSERT` (expanded with block transforms).
3. Ignores `HATCH`, `IMAGE` and paper space, with a warning.
4. Rebuilds closed contours from loose segments (any order or direction) by joining endpoints
   within 0.02 mm.
5. Wrong `$INSUNITS` gives a warning, never a failure.
6. Hand-edited DXF is **never passed through** to CAD consumers. Every final DXF is written fresh
   from PatternIR.

## 7. Piece and notch recovery

1. Shapes inside a `CUT` contour belong to that piece. Shapes up to 25 mm outside belong to the
   nearest piece (with a warning).
2. Each notch is written as its own path so a designer can move one notch.
3. A notch must sit on the sewing line. The reader snaps each notch to the closest point of its
   nearest `SEW` edge and warns when it was more than 0.1 mm off. Sliding a notch **along** its
   edge is kept as the designer's edit.

## 8. Designer rules

### All tools

1. Keep the document in **RGB** color mode.
2. Do not move, scale or edit the `CALIBRATION` layer, the `META` layer or the `ID…` layer.
3. Do not rename layers. Do not move shapes between layers.
4. Scale is free to change on export (pt, px, any DPI); the calibration square fixes it on import.
5. Keep the file name, or keep the `FD-…` part of it.
6. Rotating the artwork is fine. Do not mirror it: mirrored files are rejected.
7. To move a notch, slide it along its seam. A notch dragged off the seam snaps back.

### Affinity (Designer 2.4+ / Affinity)

1. SVG: use the **SVG (for export)** preset. Any document DPI is fine.
2. Prefer **not** to tick "Export text as curves". If you do, the id still comes back from the `ID`
   layer or the file name.
3. DXF: import our draft DXF, edit, export DXF. Units in the export dialog do not matter.

### Illustrator

1. Save As → SVG, "Preserve Illustrator Editing Capabilities" off is fine.
2. Layer names become `id`s; that is expected.

### Inkscape

1. Save as **Inkscape SVG** or **Plain SVG**. Both work.
