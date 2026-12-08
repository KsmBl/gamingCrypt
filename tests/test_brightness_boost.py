"""Brightness past 100 % in gaming mode: the backlight at its maximum, gamescope brightens the
picture with a look LUT (GAMESCOPE_COLOR_LOOK_G22)."""

import subprocess

from gamingcrypt.system import brightness
from gamingcrypt.system.brightness import BOOST_MAX, LOOK, Boost, Brightness, boost_curve, cube_lut


class Machine:
    """brightnessctl and xprop -root as the device has them."""

    def __init__(self, level=80):
        self.level, self.look, self.calls = level, None, []

    def __call__(self, cmd, **_kw):
        self.calls.append(cmd)
        if cmd[0] == "brightnessctl":
            if "set" in cmd:
                self.level = int(cmd[-1].rstrip("%"))
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 0, f"amdgpu_bl1,backlight,{self.level * 255 // 100},"
                                                        f"{self.level}%,255\n", "")
        args = cmd[2:]
        if args[:1] == ["-remove"]:
            self.look = None
        elif args[:1] == ["-f"]:
            self.look = args[-1]
        elif self.look is None:
            return subprocess.CompletedProcess(cmd, 0, f"{LOOK}:  not found.\n", "")
        else:
            return subprocess.CompletedProcess(cmd, 0, f'{LOOK}(UTF8_STRING) = "{self.look}"\n', "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_the_curve_keeps_black_and_white():
    assert boost_curve(0.0, 150) == 0.0 and boost_curve(1.0, 150) == 1.0
    assert 0.64 < boost_curve(0.5, 150) < 0.66  # a mid grey: brighter
    assert boost_curve(0.5, 100) == 0.5


def test_the_lut():
    text = cube_lut(130, size=3)
    rows = [line for line in text.splitlines() if line and line[0].isdigit()]
    assert "LUT_3D_SIZE 3" in text and len(rows) == 27
    assert rows[0] == "0.000000 0.000000 0.000000" and rows[-1] == "1.000000 1.000000 1.000000"
    assert rows[1].split()[0] == f"{boost_curve(0.5, 130):.6f}" and rows[1].split()[1:] == ["0.000000"] * 2  # red fastest


def test_up_to_100_is_the_backlight(tmp_path):
    machine = Machine()
    light = Brightness(machine, Boost(machine, tmp_path))
    assert light.max_percent == BOOST_MAX
    assert light.set(60) and machine.level == 60 and machine.look is None
    assert light.get() == 60


def test_past_100_gamescope_brightens(tmp_path):
    machine = Machine()
    light = Brightness(machine, Boost(machine, tmp_path))
    assert light.set(132)  # (to steps of 5: one LUT file each)
    assert machine.level == 100 and machine.look == str(tmp_path / "brightness-130.cube")
    assert (tmp_path / "brightness-130.cube").read_text().startswith("# GamingCrypt brightness 130 %")
    assert light.get() == 130
    assert light.set(999) and light.get() == BOOST_MAX
    assert light.set(90) and machine.look is None and light.get() == 90  # back below: the look is gone


def test_a_restarted_gamescope_has_no_look(tmp_path):
    machine = Machine(level=100)
    assert Brightness(machine, Boost(machine, tmp_path)).get() == 100


def test_only_in_gaming_mode():
    which = lambda name: f"/usr/bin/{name}"  # noqa: E731
    desktop = brightness.detect(which, Machine(), env={})
    assert desktop.boost is None and desktop.max_percent == 100
    assert desktop.set(140) is True  # (kept at 100 %)
    gaming = brightness.detect(which, Machine(), env={"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"})
    assert gaming.boost is not None and gaming.max_percent == BOOST_MAX
    assert brightness.detect(lambda name: None if name == "xprop" else "/usr/bin/x", Machine(),
                             env={"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"}).boost is None
