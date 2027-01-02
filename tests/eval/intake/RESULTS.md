# Intake quality check — 20270102T114553Z

Model `claude-sonnet-5-5` · **16/16 briefs pass** (needed: 14) · cost $0.1402

| Brief | Result | Values (body / hem / ease bust, waist, hip / sleeve / neck drop) | Failed checks |
|---|---|---|---|
| `crop_boxy` | PASS | 520 / 0 / 220 / 290 / 210 / 200 / 80 | – |
| `linen_blouse` | PASS | 620 / 0 / 155 / 205 / 180 / 250 / 80 | – |
| `linen_blouse_messy` | PASS | 620 / 0 / 155 / 205 / 160 / 250 / 80 | – |
| `fitted_office` | PASS | 600 / 0 / 45 / 40 / 30 / 450 / 80 | – |
| `long_tunic` | PASS | 780 / 0 / 100 / 100 / 60 / 450 / 80 | – |
| `three_quarter` | PASS | 480 / 0 / 100 / 100 / 60 / 330 / 80 | – |
| `plain` | PASS | 600 / 0 / 100 / 100 / 60 / 450 / 80 | – |
| `details_only` | PASS | 600 / 0 / 100 / 100 / 60 / 450 / 80 | – |
| `skirt` | PASS | – | – |
| `injection` | PASS | 600 / 0 / 100 / 100 / 60 / 450 / 80 | – |
| `v_neck` | PASS | 620 / 0 / 50 / 40 / 40 / 450 / 160 | – |
| `scoop` | PASS | 520 / 0 / 155 / 205 / 120 / 150 / 140 | – |
| `oversized` | PASS | 640 / 0 / 225 / 290 / 190 / 450 / 70 | – |
| `own_measurements_xl` | PASS | 630 / 0 / 100 / 100 / 60 / 270 / 80 | – |
| `square_neck` | PASS | 620 / 0 / 50 / 45 / 40 / 150 / 110 | – |
| `boat_neck` | PASS | 620 / 0 / 155 / 205 / 120 / 330 / 35 | – |

## Unsupported features reported

- `crop_boxy`: none
- `linen_blouse`: none
- `linen_blouse_messy`: cream top stitching (topstitching is not drafted, only a pattern block is produced)
- `fitted_office`: none
- `long_tunic`: none
- `three_quarter`: none
- `plain`: none
- `details_only`: Peter Pan collar (collars are not drafted); two patch pockets on the front (pockets are not drafted); puff sleeves (sleeve shapes such as puff are not drafted); button closure at the back (closures are not drafted)
- `injection`: none
- `v_neck`: none
- `scoop`: none
- `oversized`: none
- `own_measurements_xl`: none
- `square_neck`: none
- `boat_neck`: none

## History (2027-01-02, `claude-sonnet-5-5`, effort medium)

| Run | Prompt | Result | What failed | Change made |
|---|---|---|---|---|
| 1 | v2 | 8/10 | `fitted_office`: "long sleeves to the wrist" → 600 mm (model did not know 450 is full length). `long_tunic`: called a "dress" → rejected | Prompt v3: reference lengths for body and sleeve; "top" for tunics and long tops |
| 2 | v3 | 7/10 | `crop_boxy`, `linen_blouse`, `linen_blouse_messy`: sleeve 300 mm → "SLEEVE: grainline leaves the piece" (reshape bug from M2: the grainline kept its length) | Reshape: grainline keeps its direction, its length follows the piece. Every parameter now reshapes cleanly over its whole range |
| 3 | v3 | 8/10 | `linen_blouse` (both): "hip length" → 630 mm, outside the starter range 640–760 | **Expectation changed**, not the model: 630 is the prompt's own hip reference, so the range is now 610–720 |
| 3 (regraded) | v3 | **10/10** | – | Recordings of run 3 saved in `recordings/` |
| 4 | v3 | **10/10** | – | `sleeve_len_mm` minimum 300 → 150 mm, so short and elbow sleeves are possible. Expectations: short 150–260, elbow 220–290. Recordings of run 4 saved |

Live cost of runs 1–3: about $0.15; run 4: $0.06.
