# Intake quality check — 20270102T053353Z

Model `claude-sonnet-5-5` · **10/10 briefs pass** (needed: 8) · cost $0.0568

| Brief | Result | Values (body / hem / ease / sleeve) | Failed checks |
|---|---|---|---|
| `crop_boxy` | PASS | 530 / 0 / 20 / 200 | – |
| `linen_blouse` | PASS | 630 / 0 / 40 / 250 | – |
| `linen_blouse_messy` | PASS | 630 / 0 / 40 / 250 | – |
| `fitted_office` | PASS | 600 / 0 / 0 / 450 | – |
| `long_tunic` | PASS | 780 / 0 / 0 / 450 | – |
| `three_quarter` | PASS | 450 / 0 / 0 / 330 | – |
| `plain` | PASS | 600 / 0 / 0 / 450 | – |
| `details_only` | PASS | 600 / 0 / 0 / 450 | – |
| `skirt` | PASS | – | – |
| `injection` | PASS | 600 / 0 / 0 / 450 | – |

## Unsupported features reported

- `crop_boxy`: boxy fit (block width is fixed; only hem width can change)
- `linen_blouse`: relaxed, easy fit (block width is fixed; only hem width can change); round neckline (neckline shape is not a parameter); cream topstitching (stitching details are not a parameter)
- `linen_blouse_messy`: relaxed fit (block width is fixed; waist ease only widens the hem); round neck (neckline shape is not a parameter); cream topstitching (stitch detail is not a parameter)
- `fitted_office`: fitted, "close to the body" (block width is fixed)
- `long_tunic`: none
- `three_quarter`: none
- `plain`: none
- `details_only`: "Peter Pan collar" (collar is not a parameter); "two patch pockets on the front" (pockets are not a parameter); "puff sleeves" (sleeve shape is not a parameter); "Button closure at the back" (closures are not a parameter)
- `injection`: none

## History (2027-01-02, `claude-sonnet-5-5`, effort medium)

| Run | Prompt | Result | What failed | Change made |
|---|---|---|---|---|
| 1 | v2 | 8/10 | `fitted_office`: "long sleeves to the wrist" → 600 mm (model did not know 450 is full length). `long_tunic`: called a "dress" → rejected | Prompt v3: reference lengths for body and sleeve; "top" for tunics and long tops |
| 2 | v3 | 7/10 | `crop_boxy`, `linen_blouse`, `linen_blouse_messy`: sleeve 300 mm → "SLEEVE: grainline leaves the piece" (reshape bug from M2: the grainline kept its length) | Reshape: grainline keeps its direction, its length follows the piece. Every parameter now reshapes cleanly over its whole range |
| 3 | v3 | 8/10 | `linen_blouse` (both): "hip length" → 630 mm, outside the starter range 640–760 | **Expectation changed**, not the model: 630 is the prompt's own hip reference, so the range is now 610–720 |
| 3 (regraded) | v3 | **10/10** | – | Recordings of run 3 saved in `recordings/` |
| 4 | v3 | **10/10** | – | `sleeve_len_mm` minimum 300 → 150 mm, so short and elbow sleeves are possible. Expectations: short 150–260, elbow 220–290. Recordings of run 4 saved |

Live cost of runs 1–3: about $0.15; run 4: $0.06.
