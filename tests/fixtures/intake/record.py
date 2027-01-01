"""Re-record replay_basic.json with a live Claude call (costs about 2 US cents).

    uv run python tests/fixtures/intake/record.py

Run after a change to the prompt, the brief fixture or the model. Needs `ant auth login`.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fdx_intake import ClaudeIntake, RecordingIntake, build_request, colors_from_brief, load_brief
from fdx_roundtrip import bodice_from_spec
from fdx_schema import GarmentSpec
from PIL import Image

FIX = Path(__file__).resolve().parent
ROOT = FIX.parents[2]


def make_brief_dir(d: Path) -> Path:
    """The brief plus its test image (kept out of git). test_intake.py makes the same files."""
    shutil.copy(FIX / "brief_basic.json", d / "brief.json")
    img = Image.new("RGBA", (3000, 2000), (31, 58, 95, 255))
    img.paste((244, 233, 216, 0), (0, 0, 1000, 2000))
    img.save(d / "front.png")
    return d / "brief.json"


def main() -> None:
    spec = GarmentSpec.model_validate_json(
        (ROOT / "tests/fixtures/bodice_basic.garmentspec.json").read_text()
    )
    with tempfile.TemporaryDirectory() as d:
        brief, images = load_brief(make_brief_dir(Path(d)))
        req = build_request(
            brief, images, colors_from_brief(brief), bodice_from_spec(spec).parameters
        )
        r = RecordingIntake(ClaudeIntake(), FIX / "replay_basic.json").run(req)
    print(r.model_dump_json(indent=1, include={"result": {"choices", "unsupported"}}))
    print(
        f"{r.served_model}: {r.usage.input_tokens} in / {r.usage.output_tokens} out, ${r.cost_usd}"
    )


if __name__ == "__main__":
    main()
