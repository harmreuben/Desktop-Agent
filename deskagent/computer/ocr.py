"""Reading text from the screen (OCR) with RapidOCR. Runs fully on this PC.

The model loads on first use (a few seconds) and is then reused.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image

from deskagent.core.errors import EnvironmentProblem

_engine = None
_lock = threading.Lock()


@dataclass(frozen=True)
class OcrLine:
    text: str
    left: int
    top: int
    right: int
    bottom: int
    score: float


def _get_engine():
    global _engine
    if _engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise EnvironmentProblem("Screen reading (OCR) is not installed. Run scripts\\setup.ps1 again.") from exc
        _engine = RapidOCR()
    return _engine


def read_lines(image: Image.Image, min_score: float = 0.5) -> list[OcrLine]:
    rgb = np.asarray(image.convert("RGB"))
    with _lock:
        result, _elapsed = _get_engine()(rgb)
    lines = []
    for box, text, score in result or []:
        xs = [int(p[0]) for p in box]
        ys = [int(p[1]) for p in box]
        value = float(score)
        if value >= min_score and str(text).strip():
            lines.append(OcrLine(str(text).strip(), min(xs), min(ys), max(xs), max(ys), value))
    return lines


def lines_to_text(lines: list[OcrLine]) -> str:
    """Rebuild reading order: rows top to bottom, words left to right."""
    if not lines:
        return ""
    ordered = sorted(lines, key=lambda line: (line.top, line.left))
    rows: list[list[OcrLine]] = []
    for line in ordered:
        height = max(1, line.bottom - line.top)
        if rows and abs(rows[-1][0].top - line.top) < height * 0.6:
            rows[-1].append(line)
        else:
            rows.append([line])
    return "\n".join(" ".join(l.text for l in sorted(row, key=lambda l: l.left)) for row in rows)


def read_text(image: Image.Image) -> str:
    return lines_to_text(read_lines(image))
