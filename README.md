# Fashion-Local-AI

In-house, cloud-first AI fashion design tool. Two stages, one round-trip:

1. **Stage 1** turns text, garment images, materials and exact hex colors into editable draft
   vectors (SVG, PDF, PDF-compatible AI, DXF).
2. **Stage 2** re-ingests the hand-edited vector, calibrates scale, validates geometry and writes
   production patterns (DXF-AAMA, true-scale PDF, SVG, AI), graded to every size of a size chart.

The [Round-Trip Vector Contract](packages/roundtrip/RTVC.md) defines how files survive hand editing.

## Layout

| Path | Purpose |
|---|---|
| `packages/schema` | `GarmentSpec`, `PatternIR`, `design_id`, RTVC constants (no I/O) |
| `packages/roundtrip` | RTVC SVG/DXF writers and readers, calibration, damage simulator |
| `packages/exporters` | PDF, PDF-compatible AI, DXF, SVG from PatternIR |
| `packages/pattern_finalizer` | Stage 2 validation and finalisation |
| `services/api` | HTTP API (placeholder) |
| `services/modal_gpu` | GPU workers (placeholder) |
| `apps/web` | Web UI (placeholder) |
| `tests/e2e` | End-to-end suites |

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 if needed.

```sh
uv sync
uv run pytest          # E2E suites (writes artifacts/<suite>/<timestamp>/)
uv run fdx poc         # round-trip proof of concept; saves the draft to .fdx/drafts (or $FDX_HOME)
uv run fdx draft <brief.json> [--size M] [--size-chart chart.csv] [--out DIR]   # AI intake -> draft
uv run fdx reshape <design_id> [name=value ...]   # list or change pattern parameters
uv run fdx finalize <edited.svg|dxf> [--out DIR] [--profile aama,astm] [--paper a4,letter,a0,roll:914]
uv run ruff check
uv run pyright
uv run fdx-schema-export   # regenerate packages/schema/jsonschema
```

## Grading

Give `fdx draft` a size chart: a CSV with a `size` column and one column per body measurement in
mm, sizes small to large (example: [`tests/fixtures/grading/chart_5.csv`](tests/fixtures/grading/chart_5.csv)).
The brief's size is the sample. The block is drafted at every size and the differences become
grade rules, so a hand edit of the sample shows in every size.

For a graded pattern, `fdx finalize` checks every size (and that the sizes nest) and also writes:

| File | Content |
|---|---|
| `<stem>.<size>.patternir.json` | Each size |
| `<stem>.aama.dxf`, `<stem>.astm.dxf` | Grade points and rule numbers on the sample |
| `<stem>.rul` | ASTM D6673 grade rule table |
| `<stem>.astm-nest.dxf` | ASTM graded nest, a block per piece per size |
| `<stem>.nested-<paper>.pdf` | Every size on one true-scale layout, a colour per size |
| `<stem>.<size>.print-a0.pdf` | Each size on its own |

Rules and file layout: [`packages/exporters/AAMA.md`](packages/exporters/AAMA.md) ("Grading").
