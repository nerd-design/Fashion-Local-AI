# Measurement-driven block (M5)

Code: [`block.py`](src/fdx_roundtrip/block.py). All values are mm. Pieces are halves (cut 2,
mirrored), so a half width is a quarter of the garment girth.

**This is a simplified block.** It uses common pattern-making proportions, not a published
drafting system, and it is not fit-tested on a body. A toile is the real check.

## Formulas

| Part | Formula | Default ease |
|---|---|---|
| Width at bust | (bust + bust_ease) / 4 | 100 |
| Width at waist | (waist + waist_ease) / 4, at back_length below the high shoulder point | 100 |
| Width at hem | (hip + hip_ease) / 4 | 60 |
| Armhole depth | bust / 10 + 110, from the high shoulder point | |
| Neck width | neck / 6 + 5; square +15, boat +50 | the shoulder point stays; the shoulder seam gets shorter |
| Shoulder | shoulder length, 40 mm drop, from the neck point | |
| Armhole curve | M3 armhole template, scaled to the armhole width and height | |
| Front neck drop | round 80, V 160, square 110, boat 35 | square: straight down from the neck point, then across |
| Back neck drop | 20 | |
| Bust dart intake | 0.6 × (bust − high_bust), 0 below 5, at most 60 | |
| Dart position | lower leg end 60 mm below the back underarm, on the side seam | |
| Dart point | bust point (bust / 10 − 5 from CF) + 20 mm toward the side | |
| Bicep | (bicep + 60) / 2 per half | 60 |
| Sleeve hem | wrist + 80 | 80 |
| Cap height | solved so each cap side is 15 mm longer than its armhole | |

The front above the dart is raised by the dart intake, so the front side seam matches the back
with the dart closed.

## Missing measurements

Derived from the bust *b* (M: 900): waist *b* − 180, hip *b* + 60, high bust *b* − 50 (about a
B cup), neck 0.4 *b*, shoulder 125 + (*b* − 900) / 8, back length 420 + (*b* − 900) / 4, bicep
0.322 *b*, wrist 160 + (*b* − 900) / 16, front length 600, sleeve length 450.

## Values per size (size table, round neck)

| | XS | M | XL |
|---|---|---|---|
| Bust / waist / hip | 820 / 640 / 880 | 900 / 720 / 960 | 980 / 800 / 1040 |
| Half width bust / waist / hem | 230 / 185 / 235 | 250 / 205 / 255 | 270 / 225 / 275 |
| Armhole depth | 192 | 200 | 208 |
| Neck width | 61.7 | 65.0 | 68.3 |
| Armhole length | 180.0 | 191.4 | 202.9 |
| Bust dart intake | 30 | 30 | 30 |
| Bicep half / cap height | 165 / 90.5 | 175 / 95.6 | 185 / 100.9 |

The size table (XS–XL, 40 mm bust steps) is close to common misses charts (M: bust about
900, waist about 720, hip about 960, neck about 360, bicep about 290). Those chart values are
approximate and have not been checked against the ASTM D5585 text.

## Parameters

| Name | Default | Range | Moves |
|---|---|---|---|
| body_length_mm | front_length | back_length + 60 (at least 450) to 850 | everything above the hem |
| hem_delta_mm | 0 | −30 to 50 | hem corners |
| bust_ease_mm | 100 | 0 to 250 | side seam above the waist, armhole, shoulder point |
| waist_ease_mm | 100 | 0 to 300 | side seam waist |
| hip_ease_mm | 60 | 0 to 250 | hem corners of the side seam |
| sleeve_len_mm | sleeve_length | 150 to 650 | sleeve cap |
| neck_width_mm | from neck and neckline | 20 below the neckline default to 60 above the body neck | neck point, front and back (and the square corner) |
| front_neck_drop_mm | 80 / 160 / 110 / 35 | 20 to 20 mm above the dart point (at most 250) | CF neck point |
| back_neck_drop_mm | 20 | 5 to 100 | CB neck point |

The bust dart intake is fixed when the draft is made; it is not a parameter.

## Checks (Stage 2)

1. Side seam length and notches with the dart closed.
2. Dart legs equal within 1 mm; dart point inside the piece.
3. CF neck at least 20 mm above the dart point (`neck_depth`).
4. Garment girth at bust, waist and hem ≥ body (`negative_ease`); a warning only when a material
   has `stretch_pct` > 0.
