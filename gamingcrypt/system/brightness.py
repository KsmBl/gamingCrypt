"""Screen brightness through ``brightnessctl`` (works without root via logind) - and past 100 %
in gaming mode, where gamescope brightens the picture itself.

The backlight can't go higher than its maximum. Above 100 % the backlight stays at its maximum
and gamescope gets a "look" (a colour LUT, GAMESCOPE_COLOR_LOOK_G22 on its root window) that lifts
every colour: black stays black, white stays white, everything in between gets brighter - the
dark scenes of a game are seen in the sun. It's gone when gamescope restarts (back to 100 %).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

Runner = Callable[..., subprocess.CompletedProcess]
MIN_PERCENT = 5  # never let a slider turn the screen black
BOOST_MAX = 150  # gaming mode: up to this much brighter than the backlight's maximum
BOOST_STEP = 5
LOOK = "GAMESCOPE_COLOR_LOOK_G22"  # the look for SDR output (gamma 2.2)
LUT_SIZE = 17


def boost_curve(value: float, percent: int) -> float:
    """One colour channel (0..1) at ``percent`` (>100) brightness: 1 - (1 - v)^gain - the ends stay
    put (no clipped white, no grey black), the middle rises (at 150 %: a mid grey 0.5 -> 0.65)."""
    gain = max(1.0, percent / 100)
    return 1.0 - (1.0 - min(1.0, max(0.0, value))) ** gain


def cube_lut(percent: int, size: int = LUT_SIZE) -> str:
    """A 3D LUT (.cube, red changing fastest) brightening every colour by ``percent``."""
    lines = [f"# GamingCrypt brightness {percent} %", f"LUT_3D_SIZE {size}"]
    steps = [boost_curve(i / (size - 1), percent) for i in range(size)]
    for b in steps:
        for g in steps:
            for r in steps:
                lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    return "\n".join(lines) + "\n"


def _runtime_dir(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_RUNTIME_DIR") or f"/tmp/gamingcrypt-{os.getuid()}"
    return Path(base) / "gamingcrypt"


class Boost:
    """gamescope's look LUT: brighter than the backlight's maximum."""

    def __init__(self, runner: Runner = subprocess.run, folder: Path | None = None):
        self.runner = runner
        self.folder = folder or _runtime_dir()

    def _xprop(self, *args: str) -> subprocess.CompletedProcess | None:
        try:
            return self.runner(["xprop", "-root", *args], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None

    def current(self) -> int:
        """100 (none), or the percent of the look GamingCrypt set."""
        result = self._xprop(LOOK)
        if result is None or result.returncode != 0:
            return 100
        match = re.search(r"brightness-(\d+)\.cube", result.stdout)
        return int(match.group(1)) if match else 100

    def set(self, percent: int) -> bool:
        if percent <= 100:
            result = self._xprop("-remove", LOOK)
            return result is not None and result.returncode == 0
        path = self.folder / f"brightness-{percent}.cube"
        try:
            if not path.exists():
                self.folder.mkdir(parents=True, exist_ok=True)
                part = path.with_name(path.name + ".part")
                part.write_text(cube_lut(percent))
                part.replace(path)
        except OSError:
            return False
        result = self._xprop("-f", LOOK, "8s", "-set", LOOK, str(path))
        return result is not None and result.returncode == 0


class Brightness:
    def __init__(self, runner: Runner = subprocess.run, boost: Boost | None = None):
        self.runner = runner
        self.boost = boost

    @property
    def max_percent(self) -> int:
        return BOOST_MAX if self.boost is not None else 100

    def _backlight(self) -> int | None:
        try:
            result = self.runner(["brightnessctl", "-m", "--class=backlight"], capture_output=True, text=True,
                                 timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0 or not result.stdout.strip():
            return None
        try:
            return int(result.stdout.strip().splitlines()[0].split(",")[3].rstrip("%"))
        except (IndexError, ValueError):
            return None

    def get(self) -> int | None:
        level = self._backlight()
        if level is not None and level >= 100 and self.boost is not None:
            return max(100, min(BOOST_MAX, self.boost.current()))
        return level

    def set(self, percent: int) -> bool:
        percent = max(MIN_PERCENT, min(self.max_percent, int(percent)))
        if percent > 100:
            percent = min(BOOST_MAX, round(percent / BOOST_STEP) * BOOST_STEP)  # (one LUT file per step)
        try:
            result = self.runner(["brightnessctl", "-q", "--class=backlight", "set", f"{min(percent, 100)}%"],
                                 capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return False
        if self.boost is not None and not self.boost.set(percent):
            return False
        return result.returncode == 0


def in_gamescope(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("GAMESCOPE_WAYLAND_DISPLAY"))


def detect(which: Callable[[str], str | None] = shutil.which, runner: Runner = subprocess.run,
           env: dict | None = None) -> Brightness | None:
    if not which("brightnessctl"):
        return None
    boost = Boost(runner) if in_gamescope(env) and which("xprop") else None  # (only gamescope has looks)
    return Brightness(runner, boost)
