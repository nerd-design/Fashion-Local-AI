"""Write JSON Schemas for the public models. ``--check`` exits 1 if committed files differ."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel

from .garmentspec import GarmentSpec
from .intake import DesignBrief, IntakeResult
from .patternir import PatternIR

MODELS: dict[str, type[BaseModel]] = {
    "garmentspec": GarmentSpec,
    "patternir": PatternIR,
    "designbrief": DesignBrief,
    "intakeresult": IntakeResult,
}
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "jsonschema"


def render() -> dict[str, str]:
    return {
        f"{name}.schema.json": json.dumps(model.model_json_schema(), indent=2, sort_keys=True)
        + "\n"
        for name, model in MODELS.items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    stale: list[str] = []
    for filename, text in render().items():
        path = args.out / filename
        if args.check:
            if not path.exists() or path.read_text() != text:
                stale.append(filename)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    if stale:
        print(f"stale JSON Schema: {', '.join(stale)}; run `uv run fdx-schema-export`")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
