"""M4.2 / M4.3: brief -> (replayed) intake -> checked spec -> draft files -> fdx finalize."""

from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from ezdxf.filemanagement import readfile
from fdx_intake import IntakeRequest, IntakeResponse, extract_colors, prepare_image
from fdx_pattern_finalizer.cli import main
from fdx_roundtrip.colors import delta_e2000, hex_to_rgb
from fdx_roundtrip.store import LocalDraftStore
from fdx_roundtrip.svg_io import read_svg, write_svg
from fdx_schema import GarmentSpec, ImageRole, MeasurementName
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/fixtures/intake"
NAVY, ECRU = (31, 58, 95), (244, 233, 216)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalDraftStore:
    monkeypatch.setenv("FDX_HOME", str(tmp_path / "home"))
    return LocalDraftStore.default()


@pytest.fixture
def brief(tmp_path: Path) -> Path:
    shutil.copy(FIX / "brief_basic.json", tmp_path / "brief.json")
    img = Image.new("RGBA", (3000, 2000), (*NAVY, 255))
    img.paste((*ECRU, 0), (0, 0, 1000, 2000))
    img.save(tmp_path / "front.png")
    return tmp_path / "brief.json"


def _replay(tmp_path: Path, **result_changes: object) -> Path:
    data = json.loads((FIX / "replay_basic.json").read_text())
    data["result"].update(result_changes)
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(data))
    return path


def _intake(out: Path) -> dict:
    return json.loads((out / "intake.json").read_text())


def test_draft_then_finalize(brief: Path, home: LocalDraftStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert (
        main(["draft", str(brief), "--replay", str(FIX / "replay_basic.json"), "--out", str(out)])
        == 0
    )
    intake = _intake(out)
    did = intake["design_id"]
    assert not [n for n in intake["notes"] if n["level"] == "warning"]

    draft = home.load(did)
    recorded = json.loads((FIX / "replay_basic.json").read_text())["result"]["choices"]
    assert {p.name: p.value for p in draft.ir.parameters} == {
        c["name"]: c["value"] for c in recorded
    }
    assert draft.ir != draft.base  # the draft is the reshaped block

    spec = GarmentSpec.model_validate_json((out / "garmentspec.json").read_text())
    assert [(c.hex, c.role.value) for c in spec.colors] == [
        ("#1F3A5F", "main"),
        ("#F4E9D8", "lining"),
    ]
    palette = (out / "palette.svg").read_text()
    assert 'fill="#1F3A5F"' in palette and 'fill="#F4E9D8"' in palette
    assert spec.materials[0].color_ref == "navy" and spec.materials[0].weight_gsm == 110
    assert "boxy" in (out / "intake-report.md").read_text()

    svg_bytes = next(out.glob("*__bodice.svg")).read_bytes()
    root = ET.fromstring(svg_bytes)
    ns = {"s": "http://www.w3.org/2000/svg"}
    tiles = {
        p.get("id"): p.find("s:rect", ns).get("fill")  # type: ignore[union-attr]
        for p in root.iterfind(".//s:defs/s:pattern", ns)
    }
    assert tiles == {"DESIGN-c1": "#1F3A5F", "DESIGN-c2": "#F4E9D8"}
    design = root.find("s:g[@id='DESIGN']", ns)
    assert design is not None
    fills = {p.get("id"): p.get("fill") for p in design.iterfind("s:path", ns)}
    assert fills == {f"DESIGN{p.name}": "url(#DESIGN-c1) #1F3A5F" for p in draft.ir.pieces}
    assert {p.get("fill-opacity") for p in design.iterfind("s:path", ns)} == {"0.4"}
    legend = [t.text or "" for t in design.iterfind("s:text", ns)]
    assert legend == ["navy · main #1F3A5F", "ecru · lining #F4E9D8"]
    # the colour layer is ignored on re-import: same pattern, no new warnings
    back = read_svg(svg_bytes, "draft.svg", draft.ir)
    plain = read_svg(write_svg(draft.ir), "plain.svg", draft.ir)
    assert back.report.warnings == plain.report.warnings
    assert back.report.layer_counts == plain.report.layer_counts
    assert back.ir.pieces == plain.ir.pieces

    doc = readfile(next(out.glob("*__bodice.dxf")))
    assert doc.audit().errors == []

    for ext in ("svg", "dxf"):
        src = next(out.glob(f"*__bodice.{ext}"))
        assert (
            main(["finalize", str(src), "--out", str(tmp_path / f"fin-{ext}"), "--paper", "a4"])
            == 0
        )
        # finalize stores the re-ingest as the new draft; restore the Stage 1 draft for the next one
        home.save(draft.base, draft.spec)
        home.save_reshaped(draft.ir)


def test_model_values_are_checked(brief: Path, home: LocalDraftStore, tmp_path: Path) -> None:
    choices = json.loads((FIX / "replay_basic.json").read_text())["result"]["choices"]
    choices[0]["value"] = 900.0  # body_length_mm max is 800
    choices = [c for c in choices if c["name"] != "sleeve_len_mm"]
    choices.append({"name": "neck_drop_mm", "value": 40, "reason": "V-neck", "source": "text"})
    colors = [
        {"id": "c1", "role": "accent", "name": "blue"},
        {"id": "c9", "role": "trim", "name": "x"},
    ]
    replay = _replay(tmp_path, choices=choices, colors=colors)
    out = tmp_path / "out"
    assert main(["draft", str(brief), "--replay", str(replay), "--out", str(out)]) == 0

    intake = _intake(out)
    notes = " | ".join(n["text"] for n in intake["notes"])
    assert "clamped to 800" in notes and "neck_drop_mm" in notes and "c9" in notes
    assert "sleeve_len_mm: no value from the model; default 450" in notes
    assert "replayed answer was recorded for a different brief" not in notes
    values = {c["name"]: c["value"] for c in intake["choices"]}
    assert values["body_length_mm"] == 800 and values["sleeve_len_mm"] == 450
    # the designer's role wins over the model's; c2 got no role, so it falls back to accent
    assert [(c["hex"], c["role"]) for c in intake["colors"]] == [
        ("#1F3A5F", "main"),
        ("#F4E9D8", "accent"),
    ]
    assert "#F4E9D8: no role from the model; accent used" in notes
    assert "asked 900, clamped" in (out / "intake-report.md").read_text()


def test_unsupported_garment(brief: Path, home: LocalDraftStore, tmp_path: Path, capsys) -> None:
    never = tmp_path / "missing.json"  # a model call would fail on this path
    assert main(["draft", str(brief), "--garment", "dress", "--replay", str(never)]) == 1
    assert "'dress' is not supported yet" in capsys.readouterr().err

    replay = _replay(tmp_path, garment_type="skirt")
    assert main(["draft", str(brief), "--replay", str(replay), "--out", str(tmp_path / "o")]) == 1
    assert "'skirt' is not supported yet" in capsys.readouterr().err


def test_colors_from_images(tmp_path: Path, home: LocalDraftStore) -> None:
    img = Image.new("RGB", (900, 600), NAVY)
    img.paste(ECRU, (0, 0, 300, 600))
    img.save(tmp_path / "photo.jpg", quality=95)
    found = extract_colors([prepare_image(tmp_path / "photo.jpg", ImageRole.FRONT)])
    assert [round(s, 1) for _, s in found] == [0.7, 0.3]
    assert delta_e2000(hex_to_rgb(found[0][0]), NAVY) < 2
    assert delta_e2000(hex_to_rgb(found[1][0]), ECRU) < 2

    # No colours in the brief: the measured ones go to the model by id, with their share.
    seen: list[IntakeRequest] = []

    class Spy:
        def run(self, request: IntakeRequest) -> IntakeResponse:
            seen.append(request)
            return IntakeResponse.model_validate_json((FIX / "replay_basic.json").read_text())

    from fdx_intake import load_brief
    from fdx_pattern_finalizer.draft import run_draft

    (tmp_path / "b.json").write_text(
        json.dumps({"text": "A navy top.", "images": [{"path": "photo.jpg", "role": "front"}]})
    )
    b, images = load_brief(tmp_path / "b.json")
    result = run_draft(b, images, Spy(), tmp_path / "out")
    assert [c.origin for c in seen[0].colors] == ["image", "image"]
    assert [c.spec.role.value for c in result.build.colors] == ["main", "lining"]
    assert result.build.colors[0].share == pytest.approx(0.67, abs=0.02)


def test_draft_from_flags(tmp_path: Path, home: LocalDraftStore, brief: Path) -> None:
    out = tmp_path / "out"
    args = [
        "draft",
        "--text",
        "A navy top with long sleeves.",
        "--color",
        "#1f3a5f:main:navy",
        "--image",
        f"{brief.parent / 'front.png'}:front",
        "--material",
        "Cotton poplin",
        "--size",
        "L",
        "--replay",
        str(FIX / "replay_basic.json"),
        "--out",
        str(out),
    ]
    assert main(args) == 0
    spec = GarmentSpec.model_validate_json((out / "garmentspec.json").read_text())
    assert spec.colors[0].hex == "#1F3A5F" and spec.size.label == "L"
    assert spec.size.measurements[MeasurementName.FRONT_LENGTH] == 615.0
    assert spec.materials[0].source.kind == "text"
    notes = [n["text"] for n in _intake(out)["notes"]]
    assert any("different brief" in n for n in notes)


# ---------------------------------------------------------------- forgiving brief input

MESSY = {
    "Colours": [
        {"Hex": "8a9a5b", "Role": "Primary", "name": " Sage "},
        {"hex": "#fed", "role": "topstitching", "name": "cream"},
        "#1f3a5f",
    ],
    "brief": "linnen blose, hip lenght, elbo sleves",
    "garment": "Blouse",
    "size": "medium",
    "materials": [
        {
            "name": "Washed linen",
            "Fibre": "100% linen",
            "weight": "180 gsm",
            "shrinkage": "3%",
            "colour": "SAGE",
        }
    ],
    "photos": [{"file": "front.png", "role": "Front View"}],
    "seam allowance": "1 cm",
}


def test_forgiving_brief(brief: Path, home: LocalDraftStore, tmp_path: Path) -> None:
    messy = brief.parent / "messy.json"
    messy.write_text(json.dumps(MESSY))
    out = tmp_path / "out"
    assert (
        main(
            [
                "draft",
                str(messy),
                "--replay",
                str(FIX / "replay_basic.json"),
                "--out",
                str(out),
                "--color",
                "#F4E9D8:mian:ecru",
            ]
        )
        == 0
    )
    spec = GarmentSpec.model_validate_json((out / "garmentspec.json").read_text())
    assert [(c.hex, c.role.value, c.name) for c in spec.colors] == [
        ("#8A9A5B", "main", "Sage"),
        ("#FFEEDD", "thread", "cream"),
        ("#1F3A5F", "accent", "#1F3A5F"),  # no name or role given; the replay names only c1, c2
        ("#F4E9D8", "main", "ecru"),
    ]
    assert spec.garment_type.value == "top" and spec.size.label == "M"
    assert spec.seam_allowance_mm == 10.0
    m = spec.materials[0]
    assert (m.fiber, m.weight_gsm, m.shrinkage_pct, m.color_ref) == ("100% linen", 180, 3, "Sage")
    assert spec.reference_images[0].role.value == "front"

    notes = " | ".join(n["text"] for n in _intake(out)["notes"])
    for expected in (
        "'Primary' read as 'main'",
        "'topstitching' read as 'thread'",
        "'#fed' read as #FFEEDD",
        "'Blouse' read as 'top'",
        "'medium' read as 'M'",
        "'1 cm' read as 10",
        "'mian' read as 'main' (spelling)",
    ):
        assert expected in notes
    assert "## Notes" in (out / "intake-report.md").read_text()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"colors": [{"hex": "#1F3A5F", "role": "acc"}]}, "did you mean 'accent'?"),
        ({"colors": [{"hex": "#1F3A5F", "role": "sparkly"}]}, "valid: accent, lining, main"),
        ({"colors": [{"hex": "sage"}]}, "'sage' is not a hex colour"),
        ({"flavour": "x"}, "brief field 'flavour' is not valid"),
        ({"garment_type": "top", "garment": "top"}, "given twice"),
        ({"seam_allowance_mm": "1 ft"}, "unit 'ft' not understood"),
        ({"materials": [{"name": "Linen", "color": "grean"}]}, "material 'Linen' colour 'grean'"),
    ],
)
def test_brief_input_errors(brief: Path, home: LocalDraftStore, capsys, change, message) -> None:
    data = json.loads(brief.read_text()) | change
    bad = brief.parent / "bad.json"
    bad.write_text(json.dumps(data))
    assert main(["draft", str(bad), "--replay", str(FIX / "missing.json")]) == 1
    assert message in capsys.readouterr().err


JSONC = """\
// Resort line, first pass
{
  "text": "Linen top. See https://example.com/ref#look-2 // not a comment",
  /* colours from the mood board */
  "colors": [
    {"hex": "#8A9A5B", "role": "main",},  # sage
    {"hex": "#F3EBDD", "name": "cream \\"off\\" white",},
  ],
  "materials": [{"name": "Washed linen", "url": "https://example.com/linen",}],
}
"""


def test_brief_with_comments(tmp_path: Path) -> None:
    from fdx_intake import IntakeError, load_brief

    (tmp_path / "b.json").write_text(JSONC)
    b, _ = load_brief(tmp_path / "b.json")
    assert b.text.endswith("#look-2 // not a comment")
    assert [c.hex for c in b.colors] == ["#8A9A5B", "#F3EBDD"]
    assert b.colors[1].name == 'cream "off" white'
    assert str(b.materials[0].url) == "https://example.com/linen"

    (tmp_path / "bad.json").write_text(JSONC.replace('"role": "main",}', '"role" "main"}'))
    with pytest.raises(IntakeError, match="at line 6"):
        load_brief(tmp_path / "bad.json")
