# Fashion-Local-AI

In-house, cloud-first AI fashion design tool. Two stages, one round-trip:

1. **Stage 1** turns text, garment images, materials and exact hex colors into editable draft
   vectors (SVG, PDF, PDF-compatible AI, DXF).
2. **Stage 2** re-ingests the hand-edited vector, calibrates scale, validates geometry and writes
   production patterns (DXF-AAMA, true-scale PDF, SVG, AI).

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
uv run fdx reshape <design_id> [name=value ...]   # list or change pattern parameters
uv run fdx finalize <edited.svg|dxf> [--out DIR] [--profile aama,astm] [--paper a4,letter,a0,roll:914]
uv run ruff check
uv run pyright
uv run fdx-schema-export   # regenerate packages/schema/jsonschema
```
