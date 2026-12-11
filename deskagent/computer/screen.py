"""Screen helpers: detecting change after an action, saving screenshots."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops

CHANGE_THRESHOLD = 0.002  # 0.2 % of pixels


def changed_fraction(before: Image.Image, after: Image.Image, size: tuple[int, int] = (320, 200)) -> float:
    """Share of pixels that visibly changed (0..1), robust to tiny rendering noise."""
    a = before.convert("L").resize(size)
    b = after.convert("L").resize(size)
    diff = ImageChops.difference(a, b).point(lambda v: 255 if v > 24 else 0)
    histogram = diff.histogram()
    return histogram[255] / float(size[0] * size[1])


def has_changed(before: Image.Image, after: Image.Image) -> bool:
    return changed_fraction(before, after) > CHANGE_THRESHOLD


def save_screenshot(image: Image.Image, folder: Path, label: str = "screen") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)[:40] or "screen"
    path = folder / f"{stamp}-{safe}.png"
    image.save(path, format="PNG", optimize=True)
    return path
