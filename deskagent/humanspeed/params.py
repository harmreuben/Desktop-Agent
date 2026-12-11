"""Turns the three Human-Speed sliders (0–100 %) into concrete timings.

The percentages are settings, not delays:
- Mouse smoothness: how long a move takes, how gently it speeds up and slows down,
  and how much the path curves (0 = quick straight line, 100 = slow, smooth arc).
- Typing variation: how much the gap between keys varies, and how often there is a
  short pause after a word or punctuation (0 = perfectly even typing).
- Pause intensity: how long the agent waits for an app to settle after each action,
  the base typing pace, and how patiently it waits for apps to load.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace

from deskagent.database.connection import Database
from deskagent.database.speed_repository import SpeedRepository

PASTE_ABOVE_CHARS = 24  # "auto" typing pastes longer text (reliable in every app)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class SpeedParams:
    mouse_smoothness: int = 46
    typing_variation: int = 50
    pause_intensity: int = 60
    extra_delay_ms: int = 0
    typing_mode: str = "auto"        # auto | type | clipboard (per-app override)
    profile: str = "human"

    # ── mouse ──
    def move_duration(self, distance: float) -> float:
        """Seconds for a move of ``distance`` pixels: longer moves take longer, but not proportionally."""
        if distance < 2 or self.profile == "instant":
            return 0.0
        # Paced so a person can follow the cursor: about 0.75 s across the screen at the default 46.
        base = 0.25 + self.mouse_smoothness / 100 * 1.10
        scale = _clamp(math.sqrt(distance / 800.0), 0.5, 1.5)
        return _clamp(base * scale, 0.08, 2.2)

    @property
    def curve(self) -> float:
        """Largest sideways bend of the path, as a share of the move's length."""
        return self.mouse_smoothness / 100 * 0.12

    def ease(self, s: float) -> float:
        """Progress along the path at time ``s`` (0..1): accelerate, cruise, decelerate."""
        if self.mouse_smoothness < 15:
            return s
        smooth = s * s * (3 - 2 * s)                 # smoothstep
        smoother = s * s * s * (s * (6 * s - 15) + 10)  # smootherstep
        weight = (self.mouse_smoothness - 15) / 85
        return smooth + (smoother - smooth) * weight

    @property
    def click_delay(self) -> float:
        """The cursor rests on its target this long before clicking, so you see where it is about to click."""
        if self.profile == "instant":
            return 0.0
        return 0.08 + self.pause_intensity / 100 * 0.40

    # ── typing ──
    @property
    def key_interval(self) -> float:
        """Average seconds between keys: about 2 keys a second at the default (1 to 3 with the variation),
        like a person typing carefully, so every key can be watched."""
        return 0.20 + self.pause_intensity / 100 * 0.50

    def seconds_to_type(self, characters: int) -> float:
        """About how long ``characters`` keys take at this speed (each key is held to 1-3 a second, plus the
        small beats after words). 0 for the test-only instant profile."""
        if self.profile == "instant":
            return 0.0
        return max(0, characters) * _clamp(self.key_interval, 0.34, 1.0) * 1.1

    def key_delay(self, char: str, rng: random.Random) -> float:
        if self.profile == "instant":  # only for automated tests; real profiles never use it
            return 0.0
        spread = self.typing_variation / 100 * 0.7
        delay = self.key_interval * (1 + rng.uniform(-spread, spread))
        if char in " .,;:!?\n" and rng.random() < self.typing_variation / 100 * 0.3:
            delay += self.key_interval * rng.uniform(1.0, 3.0)  # a natural beat after a word
        return _clamp(delay, 0.34, 1.0)  # always between 1 and 3 keys a second

    def should_paste(self, text: str) -> bool:
        if self.typing_mode == "clipboard":
            return True
        if self.typing_mode == "type":
            return False
        return len(text) > PASTE_ABOVE_CHARS or not text.isascii()

    # ── waiting ──
    @property
    def settle(self) -> float:
        """Seconds to let an app react after an action (plus any per-app extra delay)."""
        if self.profile == "instant":
            return 0.0
        return 0.08 + self.pause_intensity / 100 * 0.8 + self.extra_delay_ms / 1000

    @property
    def ready_timeout(self) -> float:
        """How long to wait for a window to finish loading or redrawing."""
        return 3.0 + self.pause_intensity / 100 * 5.0 + self.extra_delay_ms / 1000

    def describe(self) -> str:
        return (f"Mouse: about {self.move_duration(800):.2f} s for a long move · "
                f"Typing: about {self.key_interval * 1000:.0f} ms per key, ±{self.typing_variation * 0.7:.0f}% · "
                f"Pause after each action: {self.settle:.2f} s")

    @classmethod
    def from_values(cls, values: tuple[int, int, int], **extra) -> SpeedParams:
        return cls(values[0], values[1], values[2], **extra)


def params_for(db: Database, process: str | None = None) -> SpeedParams:
    """The active profile, adjusted by the per-application override for ``process`` (e.g. excel.exe)."""
    repo = SpeedRepository(db)
    active = repo.active()
    params = SpeedParams.from_values(active.values, profile=active.name)
    if not process:
        return params
    override = next((o for o in repo.overrides() if o.process_name.lower() == process.lower()), None)
    if override is None:
        return params
    if override.speed_profile:
        profile = repo.profile(override.speed_profile)
        params = SpeedParams.from_values(profile.values, profile=profile.name)
    return replace(params, extra_delay_ms=override.extra_delay_ms,
                   typing_mode={"clipboard": "clipboard", "type": "type"}.get(override.typing_mode, "auto"))
