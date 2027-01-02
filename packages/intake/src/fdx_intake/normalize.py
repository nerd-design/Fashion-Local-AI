"""Forgiving brief input: case, spacing, synonyms, units and near-miss spelling.

Runs on the raw brief data before the strict ``DesignBrief`` check. Case and spacing are fixed
silently. Synonyms and clear near-misses are fixed with a note for the report. An unclear value
stops with a "did you mean" message. The schema itself stays strict.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping
from typing import Any

from fdx_schema import ColorRole, GarmentType, ImageRole, MeasurementName
from fdx_schema.intake import BriefColor, BriefImage, BriefMaterial, DesignBrief

from .errors import IntakeError

AUTO_FIX_CUTOFF = 0.8
SUGGEST_CUTOFF = 0.6

COLOR_ROLES: dict[str, str] = {
    **{r.value: r.value for r in ColorRole},
    **dict.fromkeys(["primary", "base", "body", "ground", "self", "shell", "fabric"], "main"),
    **dict.fromkeys(["secondary", "contrast", "highlight", "pop", "detail"], "accent"),
    **dict.fromkeys(["inside", "inner", "facing", "lined"], "lining"),
    **dict.fromkeys(["binding", "piping", "edging", "trimming", "border", "tape"], "trim"),
    **dict.fromkeys(
        [
            "topstitch",
            "top stitch",
            "topstitching",
            "top stitching",
            "stitching",
            "stitch",
            "thread colour",
            "thread color",
        ],
        "thread",
    ),
}
IMAGE_ROLES: dict[str, str] = {
    **{r.value: r.value for r in ImageRole},
    **dict.fromkeys(["front view", "frontal"], "front"),
    **dict.fromkeys(["back view", "rear", "reverse"], "back"),
    **dict.fromkeys(["close up", "closeup", "close", "zoom"], "detail"),
    **dict.fromkeys(["inspiration", "moodboard", "mood board", "reference", "ref", "vibe"], "mood"),
    **dict.fromkeys(["fabric", "swatch", "textile", "cloth"], "material"),
}
GARMENTS: dict[str, str] = {
    **{g.value: g.value for g in GarmentType},
    **dict.fromkeys(["bodice block", "block"], "bodice"),
    **dict.fromkeys(
        [
            "blouse",
            "shirt",
            "tee",
            "t shirt",
            "tshirt",
            "tank",
            "tank top",
            "camisole",
            "cami",
            "crop top",
            "sweatshirt",
            "tunic",
            "shell top",
        ],
        "top",
    ),
    **dict.fromkeys(["gown", "frock", "shift", "sundress"], "dress"),
    **dict.fromkeys(["pants", "trouser", "jeans", "slacks", "shorts"], "trousers"),
    **dict.fromkeys(["coat", "blazer", "jacket"], "jacket"),
}
SIZES: dict[str, str] = {
    **{s.lower(): s for s in ("XS", "S", "M", "L", "XL")},
    **dict.fromkeys(["extra small", "x small", "xsmall"], "XS"),
    **dict.fromkeys(["small", "sm"], "S"),
    **dict.fromkeys(["medium", "med", "md"], "M"),
    **dict.fromkeys(["large", "lg"], "L"),
    **dict.fromkeys(["extra large", "x large", "xlarge"], "XL"),
}
MEASUREMENTS: dict[str, str] = {
    **{m.value.replace("_", " "): m.value for m in MeasurementName},
    "chest": "bust",
    "hips": "hip",
    "sleeve": "sleeve_length",
    "length": "front_length",
    "bicep circumference": "bicep",
}

KEY_ALIASES: dict[str, str] = {
    "colors": "colors",
    "color": "colors",
    "palette": "colors",
    "image": "images",
    "photos": "images",
    "photo": "images",
    "pictures": "images",
    "material": "materials",
    "fabrics": "materials",
    "fabric": "materials",
    "brief": "text",
    "description": "text",
    "prompt": "text",
    "garment": "garment_type",
    "type": "garment_type",
    "seam allowance": "seam_allowance_mm",
    "seam allowance mm": "seam_allowance_mm",
    "fibre": "fiber",
    "weight": "weight_gsm",
    "gsm": "weight_gsm",
    "stretch": "stretch_pct",
    "shrinkage": "shrinkage_pct",
    "colour ref": "color",
    "color ref": "color",
    "link": "url",
    "file": "path",
    "image path": "path",
    "hex code": "hex",
    "colour code": "hex",
    "measurement": "measurements",
    "size label": "size",
}

_HEX3 = re.compile(r"^#?([0-9a-f])([0-9a-f])([0-9a-f])$", re.I)
_HEX6 = re.compile(r"^#?([0-9a-f]{6})$", re.I)
_NUM = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*([a-z%/²]*)\s*$", re.I)


def _key(text: str) -> str:
    k = re.sub(r"[\s_\-./]+", " ", text.strip().casefold()).strip()
    return k.replace("colour", "color").replace("fibre", "fiber")


def _edits(a: str, b: str) -> int:
    """Damerau-Levenshtein distance (an adjacent swap counts as one edit)."""
    d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[len(a)][len(b)]


def _auto_fix(a: str, b: str) -> bool:
    """A clear typo: one edit in a word of 4+ letters, two in 8+, or a very close match."""
    n = _edits(a, b)
    size = min(len(a), len(b))
    return (
        (n <= 1 and size >= 4)
        or (n <= 2 and size >= 8)
        or difflib.SequenceMatcher(None, a, b).ratio() >= AUTO_FIX_CUTOFF
    )


class _Fixer:
    def __init__(self) -> None:
        self.notes: list[str] = []

    def choice(self, value: Any, what: str, options: Mapping[str, str]) -> Any:
        if not isinstance(value, str):
            return value
        k = _key(value)
        table = {_key(a): c for a, c in options.items()}
        if k in table:
            out = table[k]
            if _key(out) != k:
                self.notes.append(f"{what} {value!r} read as {out!r}")
            return out
        fixes = list(dict.fromkeys(c for a, c in table.items() if _auto_fix(k, a)))
        if len(fixes) == 1:
            self.notes.append(f"{what} {value!r} read as {fixes[0]!r} (spelling)")
            return fixes[0]
        close = difflib.get_close_matches(k, table, n=3, cutoff=SUGGEST_CUTOFF)
        close += [a for a, _ in sorted(table.items()) if _edits(k, a) <= 2 and a not in close]
        targets = list(dict.fromkeys(table[c] for c in close))[:3]
        valid = ", ".join(sorted(set(options.values())))
        hint = f"; did you mean {' or '.join(repr(t) for t in targets)}?" if targets else ""
        raise IntakeError(f"{what} {value!r} is not valid{hint} (valid: {valid})")

    def keys(self, data: Any, fields: Iterable[str], where: str) -> Any:
        if not isinstance(data, dict):
            return data
        fields = list(fields)
        table = {_key(f): f for f in fields} | {a: f for a, f in KEY_ALIASES.items() if f in fields}
        out: dict[str, Any] = {}
        for raw, v in data.items():
            name = self.choice(raw, f"{where} field", table) if isinstance(raw, str) else raw
            if name in out:
                raise IntakeError(f"{where}: field {name!r} given twice (as {raw!r})")
            out[name] = v
        return out

    def hex(self, value: Any, where: str) -> Any:
        if not isinstance(value, str):
            return value
        v = value.strip()
        if m := _HEX6.match(v):
            return "#" + m.group(1).upper()
        if m := _HEX3.match(v):
            full = "#" + "".join(c * 2 for c in m.groups()).upper()
            self.notes.append(f"{where}: {value!r} read as {full}")
            return full
        raise IntakeError(f"{where}: {value!r} is not a hex colour; use #RRGGBB, e.g. #1F3A5F")

    def number(self, value: Any, where: str, units: Mapping[str, float]) -> Any:
        if not isinstance(value, str):
            return value
        m = _NUM.match(value)
        if m is None:
            raise IntakeError(f"{where}: {value!r} is not a number")
        n, unit = float(m.group(1).replace(",", ".")), m.group(2).casefold()
        if unit not in units:
            raise IntakeError(f"{where}: unit {unit!r} not understood (use {', '.join(units)})")
        if unit and units[unit] != 1.0:
            self.notes.append(f"{where}: {value!r} read as {n * units[unit]:g}")
        return n * units[unit]


MM = {"": 1.0, "mm": 1.0, "cm": 10.0, "in": 25.4, '"': 25.4, "inch": 25.4, "inches": 25.4}
PCT = {"": 1.0, "%": 1.0, "pct": 1.0, "percent": 1.0}
GSM = {"": 1.0, "gsm": 1.0, "g/m2": 1.0, "g/m²": 1.0, "g": 1.0}


def _list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def normalize_brief(data: Any) -> tuple[Any, list[str]]:
    """Return brief data ready for ``DesignBrief`` and the notes on what was corrected."""
    f = _Fixer()
    if not isinstance(data, dict):
        return data, f.notes
    d = f.keys(data, DesignBrief.model_fields, "brief")

    colors = []
    for i, c in enumerate(_list(d.get("colors")), start=1):
        if isinstance(c, str):  # "#8A9A5B" shorthand
            c = {"hex": c}
        c = f.keys(c, BriefColor.model_fields, f"colour {i}")
        if isinstance(c, dict):
            if "hex" in c:
                c["hex"] = f.hex(c["hex"], f"colour {i}")
            if c.get("role") is not None:
                c["role"] = f.choice(c["role"], f"colour {i} role", COLOR_ROLES)
            if isinstance(c.get("name"), str):
                c["name"] = c["name"].strip()
        colors.append(c)
    if "colors" in d:
        d["colors"] = colors

    images = []
    for i, img in enumerate(_list(d.get("images")), start=1):
        if isinstance(img, str):
            img = {"path": img}
        img = f.keys(img, BriefImage.model_fields, f"image {i}")
        if isinstance(img, dict) and img.get("role") is not None:
            img["role"] = f.choice(img["role"], f"image {i} role", IMAGE_ROLES)
        images.append(img)
    if "images" in d:
        d["images"] = images

    names: dict[str, str] = {
        _key(c[k]): str(c.get("name") or c.get("hex"))
        for c in colors
        if isinstance(c, dict)
        for k in ("name", "hex")
        if isinstance(c.get(k), str)
    }
    materials = []
    for i, m in enumerate(_list(d.get("materials")), start=1):
        if isinstance(m, str):
            m = {"name": m}
        m = f.keys(m, BriefMaterial.model_fields, f"material {i}")
        if isinstance(m, dict):
            where = f"material {m.get('name', i)!r}"
            for key, units in (("weight_gsm", GSM), ("stretch_pct", PCT), ("shrinkage_pct", PCT)):
                if key in m:
                    m[key] = f.number(m[key], f"{where} {key}", units)
            if isinstance(m.get("color"), str) and names:
                if _HEX6.match(m["color"].strip()) or _HEX3.match(m["color"].strip()):
                    m["color"] = f.hex(m["color"], f"{where} colour")
                m["color"] = f.choice(m["color"], f"{where} colour", names)
        materials.append(m)
    if "materials" in d:
        d["materials"] = materials

    if d.get("garment_type") is not None:
        d["garment_type"] = f.choice(d["garment_type"], "garment type", GARMENTS)
    if isinstance(d.get("size"), str):
        label = d["size"].strip()
        if any(_key(label) == _key(k) or _auto_fix(_key(label), _key(k)) for k in SIZES):
            d["size"] = f.choice(label, "size", SIZES)
        else:
            d["size"] = label  # a custom label with its own measurements
    if isinstance(d.get("measurements"), dict):
        d["measurements"] = {
            f.choice(k, "measurement", MEASUREMENTS): f.number(v, f"measurement {k!r}", MM)
            for k, v in d["measurements"].items()
        }
    if "seam_allowance_mm" in d:
        d["seam_allowance_mm"] = f.number(d["seam_allowance_mm"], "seam allowance", MM)
    return d, f.notes
