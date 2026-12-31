"""Layer / piece name matching that survives Illustrator, Inkscape and Affinity renaming."""

from __future__ import annotations

import re
from dataclasses import dataclass

from fdx_schema.design_id import LAYER_PREFIX, PREFIX
from fdx_schema.rtvc import PIECE_GROUP_PREFIX, ReservedLayer

_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{2})_")
_COUNTER = re.compile(r"_\d+_$")
_PIECE = re.compile(rf"{PIECE_GROUP_PREFIX}([A-Z][A-Z0-9]*)$")
_LAYERS_LONGEST_FIRST = sorted(ReservedLayer, key=lambda layer: len(layer.value), reverse=True)

ID_LAYER = "ID"


def normalize(name: str) -> str:
    s = _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), name)
    s = _COUNTER.sub("", s)
    return re.sub(r"[^A-Za-z0-9]", "", s).upper()


@dataclass(frozen=True)
class ParsedName:
    layer: str | None = None
    piece: str | None = None


def parse_name(raw: str | None) -> ParsedName:
    """``CUT`` -> layer; ``CUTPIECEFRONT`` / ``PIECEFRONT`` -> piece; ``CUTFRONT`` -> both."""
    if not raw:
        return ParsedName()
    n = normalize(raw)
    if n.startswith(LAYER_PREFIX + PREFIX):
        return ParsedName(layer=ID_LAYER)
    piece = None
    if m := _PIECE.search(n):
        piece = m.group(1)
        n = n[: m.start()]
    layer = None
    for cand in _LAYERS_LONGEST_FIRST:
        if n.startswith(cand.value):
            layer = cand.value
            rest = n[len(cand.value) :]
            if piece is None and rest[:1].isalpha():
                piece = rest
            break
    return ParsedName(layer=layer, piece=piece)
