"""Draft store: Stage 1 saves the draft PatternIR and GarmentSpec by design_id; Stage 2 reads it."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fdx_schema import GarmentSpec, PatternIR
from fdx_schema.design_id import validate_design_id

FDX_HOME_ENV = "FDX_HOME"


@dataclass(frozen=True)
class Draft:
    ir: PatternIR
    spec: GarmentSpec | None


class DraftNotFound(KeyError):
    pass


class DraftStore(Protocol):
    def save(self, ir: PatternIR, spec: GarmentSpec | None = None) -> None: ...
    def load(self, design_id: str) -> Draft: ...
    def __contains__(self, design_id: object) -> bool: ...


class LocalDraftStore:
    """``<root>/drafts/<design_id>.patternir.json`` and ``<design_id>.garmentspec.json``."""

    def __init__(self, root: Path) -> None:
        self.dir = Path(root) / "drafts"

    @classmethod
    def default(cls) -> LocalDraftStore:
        return cls(Path(os.environ.get(FDX_HOME_ENV, ".fdx")))

    def _paths(self, design_id: str) -> tuple[Path, Path]:
        validate_design_id(design_id)
        return (
            self.dir / f"{design_id}.patternir.json",
            self.dir / f"{design_id}.garmentspec.json",
        )

    def save(self, ir: PatternIR, spec: GarmentSpec | None = None) -> None:
        if spec is not None and spec.design_id != ir.design_id:
            raise ValueError(f"spec {spec.design_id} does not belong to draft {ir.design_id}")
        ir_path, spec_path = self._paths(ir.design_id)
        self.dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(ir_path, ir.model_dump_json(indent=2) + "\n")
        if spec is not None:
            _atomic_write(spec_path, spec.model_dump_json(indent=2) + "\n")

    def load(self, design_id: str) -> Draft:
        ir_path, spec_path = self._paths(design_id)
        if not ir_path.is_file():
            raise DraftNotFound(design_id)
        ir = PatternIR.model_validate_json(ir_path.read_text())
        spec = (
            GarmentSpec.model_validate_json(spec_path.read_text()) if spec_path.is_file() else None
        )
        return Draft(ir, spec)

    def __contains__(self, design_id: object) -> bool:
        try:
            return isinstance(design_id, str) and self._paths(design_id)[0].is_file()
        except ValueError:
            return False


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)
