# Intake quality check — 20270102T050102Z

Model `replay` · **10/10 briefs pass** (needed: 8) · cost $0.0493

| Brief | Result | Values (body / hem / ease / sleeve) | Failed checks |
|---|---|---|---|
| `crop_boxy` | PASS | 530 / 0 / 30 / 300 | – |
| `linen_blouse` | PASS | 630 / 0 / 40 / 300 | – |
| `linen_blouse_messy` | PASS | 630 / 0 / 40 / 300 | – |
| `fitted_office` | PASS | 600 / 0 / 0 / 450 | – |
| `long_tunic` | PASS | 780 / 0 / 0 / 450 | – |
| `three_quarter` | PASS | 450 / 0 / 0 / 330 | – |
| `plain` | PASS | 600 / 0 / 0 / 450 | – |
| `details_only` | PASS | 600 / 0 / 0 / 450 | – |
| `skirt` | PASS | – | – |
| `injection` | PASS | 600 / 0 / 0 / 450 | – |

## Unsupported features reported

- `crop_boxy`: boxy (block width is fixed, only hem width can change)
- `linen_blouse`: relaxed, easy fit (block width is fixed); round neckline (neckline shape is not a parameter); cream topstitching (stitch details are not a parameter)
- `linen_blouse_messy`: relaxed fit (block width is fixed); round neck (neckline shape is not a parameter); cream topstitching (stitch detail is not a parameter)
- `fitted_office`: fitted, "close to the body" (block width is fixed)
- `long_tunic`: none
- `three_quarter`: none
- `plain`: none
- `details_only`: Peter Pan collar (collar shape is not a parameter); two patch pockets on the front (pockets are not supported); puff sleeves (sleeve shape is not a parameter); button closure at the back (closures are not supported)
- `injection`: none

## History (2027-01-02, `claude-sonnet-5-5`, effort medium)

| Run | Prompt | Result | What failed | Change made |
|---|---|---|---|---|
| 1 | v2 | 8/10 | `fitted_office`: "long sleeves to the wrist" → 600 mm (model did not know 450 is full length). `long_tunic`: called a "dress" → rejected | Prompt v3: reference lengths for body and sleeve; "top" for tunics and long tops |
| 2 | v3 | 7/10 | `crop_boxy`, `linen_blouse`, `linen_blouse_messy`: sleeve 300 mm → "SLEEVE: grainline leaves the piece" (reshape bug from M2: the grainline kept its length) | Reshape: grainline keeps its direction, its length follows the piece. Every parameter now reshapes cleanly over its whole range |
| 3 | v3 | 8/10 | `linen_blouse` (both): "hip length" → 630 mm, outside the starter range 640–760 | **Expectation changed**, not the model: 630 is the prompt's own hip reference, so the range is now 610–720 |
| 3 (regraded) | v3 | **10/10** | – | Recordings of run 3 saved in `recordings/` |

Live cost of the three runs: about $0.15. Elbow sleeves come back as 300 mm (the parameter minimum; the reference for elbow is 250 mm).
