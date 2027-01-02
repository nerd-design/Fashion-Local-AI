"""Stage 1 `fdx draft`: design brief -> AI intake -> checked GarmentSpec -> draft files."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from pathlib import Path

from fdx_exporters import export_ai, write_pdf
from fdx_intake import (
    PROMPT_VERSION,
    IntakeBuild,
    IntakeError,
    IntakeModel,
    IntakeResponse,
    Note,
    PreparedImage,
    base_spec,
    build_request,
    build_spec,
    intake_colors,
)
from fdx_roundtrip import BlockError, block_from_spec
from fdx_roundtrip.dxf_io import write_dxf
from fdx_roundtrip.store import DraftStore
from fdx_roundtrip.svg_io import DesignFills, Swatch, write_svg
from fdx_schema import ColorRole, DesignBrief, GarmentSpec, PatternIR, Style

from .grade import GradeError, check_sizes, grade_rules, with_grading
from .poc import file_name
from .reshape import ReshapeError, apply_parameters
from .validate import errors, validate


@dataclass(frozen=True)
class DraftResult:
    ir: PatternIR
    build: IntakeBuild
    response: IntakeResponse
    notes: list[Note]
    files: dict[str, Path]


def run_draft(
    brief: DesignBrief,
    images: Sequence[PreparedImage],
    model: IntakeModel,
    out: Path,
    store: DraftStore | None = None,
    input_notes: Sequence[str] = (),
) -> DraftResult:
    """``input_notes``: corrections made to the brief input (see ``normalize_brief``)."""
    spec0 = base_spec(brief)
    draft0 = _block(spec0)
    colors, shares = intake_colors(brief, images)
    request = build_request(brief, images, colors, draft0.parameters)
    response = model.run(request)
    notes: list[Note] = [Note("info", f"brief: {n}") for n in input_notes]
    if response.digest != request.digest:
        notes.append(
            Note("warning", "the replayed answer was recorded for a different brief or prompt")
        )
    # The neckline changes parameter defaults and limits; values are checked against that block.
    shaped = _block(spec0.model_copy(update={"style": Style(neckline=response.result.neckline)}))
    build = build_spec(
        brief, response.result, colors, shaped.parameters, images, shares, spec0.design_id
    )
    notes += build.notes
    base = _block(build.spec)
    try:
        ir = apply_parameters(base, build.values)
    except ReshapeError as e:
        raise IntakeError(f"the chosen values do not give a valid pattern: {e}") from e
    if bad := errors(validate(ir)):
        raise IntakeError("draft fails validation: " + "; ".join(i.message for i in bad))
    if build.spec.size_chart:
        try:
            grading, warnings = grade_rules(build.spec, build.values)
            ir = with_grading(ir, grading)
        except GradeError as e:
            raise IntakeError(f"the size chart cannot be graded: {e}") from e
        notes += [Note("warning", f"size chart: {w}") for w in warnings]
        _, issues = check_sizes(ir)
        if bad := errors(issues):
            raise IntakeError("graded sizes fail validation: " + "; ".join(i.message for i in bad))
        notes.append(Note("info", f"graded sizes: {', '.join(grading.labels())}"))

    out.mkdir(parents=True, exist_ok=True)
    data = {
        "svg": write_svg(ir, design_fills(ir, build)),
        "dxf": write_dxf(ir),
        "pdf": write_pdf(ir),
        "ai": export_ai(ir),
    }
    files = {ext: out / file_name(ir, ext) for ext in data}
    for ext, blob in data.items():
        files[ext].write_bytes(blob)
    files["garmentspec"] = out / "garmentspec.json"
    files["garmentspec"].write_text(build.spec.model_dump_json(indent=2) + "\n")
    files["palette"] = out / "palette.svg"
    files["palette"].write_text(palette_svg(build))
    files["intake"] = out / "intake.json"
    files["intake"].write_text(json.dumps(intake_json(build, response, notes), indent=2) + "\n")
    files["report"] = out / "intake-report.md"
    files["report"].write_text(report_md(ir, build, response, notes, files))
    if store is not None:
        store.save(base, build.spec)
        store.save_reshaped(ir)
    return DraftResult(ir, build, response, notes, files)


def _block(spec: GarmentSpec) -> PatternIR:
    try:
        return block_from_spec(spec)
    except BlockError as e:
        raise IntakeError(f"the measurements do not give a block: {e}") from e


def design_fills(ir: PatternIR, build: IntakeBuild) -> DesignFills | None:
    """Exact hex fills set in code; the model never renders colour."""
    if not build.colors:
        return None
    swatches = [
        Swatch(f"c{i}", c.spec.hex, f"{c.spec.name or c.spec.hex} · {c.spec.role.value}")
        for i, c in enumerate(build.colors, 1)
    ]
    main = next(
        (sw for sw, c in zip(swatches, build.colors, strict=True) if c.spec.role is ColorRole.MAIN),
        swatches[0],
    )
    return DesignFills(swatches, {p.name: main.id for p in ir.pieces})


def intake_json(build: IntakeBuild, response: IntakeResponse, notes: list[Note]) -> dict:
    return {
        "design_id": build.spec.design_id,
        "prompt_version": PROMPT_VERSION,
        "response": response.model_dump(mode="json"),
        "choices": build.choices,
        "colors": [
            {**c.spec.model_dump(mode="json"), "origin": c.origin, "share": c.share}
            for c in build.colors
        ],
        "unsupported": build.unsupported,
        "notes": [{"level": n.level, "text": n.text} for n in notes],
    }


def palette_svg(build: IntakeBuild) -> str:
    """Swatches with the exact hex values, for picking colours in Affinity."""
    w, h, gap = 60, 60, 20
    rows = []
    for i, c in enumerate(build.colors):
        y = gap + i * (h + gap)
        label = f"{c.spec.name} · {c.spec.role.value} · {c.spec.hex}"
        rows.append(
            f'<g id="swatch-{i + 1}"><rect x="{gap}" y="{y}" width="{w}" height="{h}" '
            f'fill="{c.spec.hex}" stroke="#000000" stroke-width="0.5"/>'
            f'<text x="{gap + w + 12}" y="{y + h / 2 + 5}" font-family="Helvetica, Arial" '
            f'font-size="14">{escape(label)}</text></g>'
        )
    height = gap + max(1, len(build.colors)) * (h + gap)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420" height="{height}" '
        f'viewBox="0 0 420 {height}">\n<title>{escape(build.spec.name)} palette</title>\n'
        + "\n".join(rows)
        + "\n</svg>\n"
    )


def _mm(v: object) -> str:
    return f"{v:g}" if isinstance(v, int | float) else "–"


def report_md(
    ir: PatternIR,
    build: IntakeBuild,
    response: IntakeResponse,
    notes: list[Note],
    files: dict[str, Path],
) -> str:
    s = build.spec
    cost = f"${response.cost_usd:.4f}" if response.cost_usd is not None else "unknown"
    fallback = ", answered by a fallback model" if response.fallback_used else ""
    lines = [
        f"# {s.name}",
        "",
        f"`{s.design_id}` · {s.garment_type.value} · size {s.size.label}",
        "",
        s.description,
        "",
        f"Model: {response.served_model}{fallback} · {response.usage.input_tokens} input / "
        f"{response.usage.output_tokens} output tokens · {cost} · {response.attempts} attempt(s)",
        "The brief and its images were sent to Anthropic for this step.",
        "",
        "## Choices",
        "",
        "| Parameter | Value | Range | Default | Source | Reason |",
        "|---|---|---|---|---|---|",
    ]
    for c in build.choices:
        value = _mm(c["value"])
        if c["asked"] is not None and c["asked"] != c["value"]:
            value += f" (asked {_mm(c['asked'])}, clamped)"
        lines.append(
            f"| `{c['name']}` | {value} | {_mm(c['min'])}–{_mm(c['max'])} | {_mm(c['default'])} | "
            f"{c['source']} | {c['reason']} |"
        )
    lines += ["", "## Colours", "", "| Colour | Hex | Role | From |", "|---|---|---|---|"]
    for c in build.colors:
        origin = "designer" if c.origin == "brief" else f"image ({c.share:.0%} of pixels)"
        lines.append(f"| {c.spec.name} | `{c.spec.hex}` | {c.spec.role.value} | {origin} |")
    if s.materials:
        lines += ["", "## Materials", ""]
        for m in s.materials:
            facts = [
                f"{k.replace('_', ' ')} {getattr(m, k)}"
                for k in ("fiber", "weight_gsm", "stretch_pct", "shrinkage_pct")
                if getattr(m, k) is not None
            ]
            color = f" · colour {m.color_ref}" if m.color_ref else ""
            lines.append(f"- {m.name}{color}" + (f" · {', '.join(facts)}" if facts else ""))
    lines += ["", "## Not supported yet", ""]
    lines += [f"- {u}" for u in build.unsupported] or ["None."]
    if notes:
        lines += ["", "## Notes", ""]
        lines += [f"- {'⚠ ' if n.level == 'warning' else ''}{n.text}" for n in notes]
    lines += ["", "## Files", ""]
    lines += [f"- `{p.name}`" for p in files.values()]
    lines += [
        "",
        "Open the SVG or DXF in Affinity, edit, export, then run "
        f"`fdx finalize <file>` (the draft `{ir.design_id}` is in the draft store).",
        "",
    ]
    return "\n".join(lines)
