"""Colours measured from reference images (k-means on pixels). The model never gives hex values."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from fdx_roundtrip.colors import delta_e2000, rgb_to_hex

from .images import PreparedImage

SAMPLE_EDGE_PX = 96
CLUSTERS = 8
ITERATIONS = 20
MERGE_DELTA_E = 8.0
MIN_SHARE = 0.05
MAX_COLORS = 4


def _kmeans(px: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic k-means: farthest-point start from the most common coarse colour."""
    coarse = (px // 32).astype(np.int64)
    keys = coarse[:, 0] * 64 + coarse[:, 1] * 8 + coarse[:, 2]
    start = px[keys == np.bincount(keys).argmax()].mean(axis=0)
    centres = [start]
    d = np.linalg.norm(px - start, axis=1)
    for _ in range(1, min(k, len(px))):
        nxt = px[int(d.argmax())]
        centres.append(nxt)
        d = np.minimum(d, np.linalg.norm(px - nxt, axis=1))
    c = np.array(centres)
    labels = np.zeros(len(px), dtype=np.int64)
    for _ in range(ITERATIONS):
        labels = np.linalg.norm(px[:, None, :] - c[None, :, :], axis=2).argmin(axis=1)
        new = np.array(
            [px[labels == i].mean(axis=0) if np.any(labels == i) else c[i] for i in range(len(c))]
        )
        if np.allclose(new, c):
            break
        c = new
    return c, np.bincount(labels, minlength=len(c)) / len(px)


def extract_colors(images: Sequence[PreparedImage]) -> list[tuple[str, float]]:
    """Main colours of the images as (#RRGGBB, share of pixels), largest first."""
    samples = []
    for img in images:
        im = img.rgb()
        im.thumbnail((SAMPLE_EDGE_PX, SAMPLE_EDGE_PX))
        samples.append(np.asarray(im, dtype=np.float64).reshape(-1, 3))
    if not samples:
        return []
    centres, shares = _kmeans(np.concatenate(samples), CLUSTERS)
    merged: list[tuple[np.ndarray, float]] = []
    for i in np.argsort(-shares):
        rgb, share = centres[i], float(shares[i])
        if share == 0:
            continue
        key = tuple(int(round(v)) for v in rgb)
        for j, (m, s) in enumerate(merged):
            if delta_e2000(key, tuple(int(round(v)) for v in m)) < MERGE_DELTA_E:  # type: ignore[arg-type]
                merged[j] = ((m * s + rgb * share) / (s + share), s + share)
                break
        else:
            merged.append((rgb, share))
    merged.sort(key=lambda t: -t[1])
    out = []
    for rgb, share in merged:
        if share < MIN_SHARE or len(out) == MAX_COLORS:
            break
        r, g, b = (int(round(min(255.0, max(0.0, v)))) for v in rgb)
        out.append((rgb_to_hex((r, g, b)), round(share, 3)))
    return out
