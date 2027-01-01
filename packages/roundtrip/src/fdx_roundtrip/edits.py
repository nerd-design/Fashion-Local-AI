"""Design edits (test-only): changes a designer could make by hand that break a seam.

Unlike damage scenarios (file bytes), edits change the pattern itself; Stage 2 must catch them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fdx_schema import PatternIR

Edit = Callable[[PatternIR], PatternIR]
SHIFT_MM = 5.0


def _replace_piece(ir: PatternIR, name: str, fn: Callable[[dict[str, Any]], None]) -> PatternIR:
    data = ir.model_dump(mode="json")
    fn(next(p for p in data["pieces"] if p["name"] == name))
    return PatternIR.model_validate(data)


def _walk_points(node: Any, fn: Callable[[dict[str, Any]], None]) -> None:
    if isinstance(node, dict):
        if set(node) == {"x", "y"}:
            fn(node)
            return
        for v in node.values():
            _walk_points(v, fn)
    elif isinstance(node, list):
        for v in node:
            _walk_points(v, fn)


def _lengthen_back(ir: PatternIR) -> PatternIR:
    """V1: move everything from the BACK underarm up (armhole, shoulder, their notches) 5 mm
    higher, lengthening the side seam only."""
    side = next(s for s in ir.piece("BACK").outline.segments if s.edge_id == "back.side")
    top = max(side.start.y, side.end.y)

    def move(pt: dict[str, Any]) -> None:
        if pt["y"] >= top - 1e-6:
            pt["y"] += SHIFT_MM

    return _replace_piece(ir, "BACK", lambda p: _walk_points(p, move))


def _drop_back_side_notch(ir: PatternIR) -> PatternIR:
    """V2: delete the upper BACK side notch."""

    def drop(p: dict[str, Any]) -> None:
        side = [n for n in p["notches"] if n["edge_id"] == "back.side"]
        p["notches"].remove(max(side, key=lambda n: n["position"]["y"]))

    return _replace_piece(ir, "BACK", drop)


def _move_front_side_notch(ir: PatternIR) -> PatternIR:
    """V3: slide the upper FRONT side notch 5 mm along the seam."""

    def move(p: dict[str, Any]) -> None:
        side = [n for n in p["notches"] if n["edge_id"] == "front.side"]
        max(side, key=lambda n: n["position"]["y"])["position"]["y"] += SHIFT_MM

    return _replace_piece(ir, "FRONT", move)


EDITS: dict[str, Edit] = {
    "V1": _lengthen_back,
    "V2": _drop_back_side_notch,
    "V3": _move_front_side_notch,
}
