"""Volume past 100 % (PipeWire amplifies): the buttons stop at 100 % once on the way up, the
sliders and the on-screen level go to MAX_VOLUME."""

import subprocess

from gamingcrypt.system.audio import MAX_VOLUME, PulseAudio
from tests.test_quick_menu import menu  # noqa: F401 - (the fixture)


class Pactl:
    def __init__(self, level):
        self.level, self.calls = level, []

    def __call__(self, cmd, **_kw):
        self.calls.append(cmd[1:])
        if cmd[1] == "get-sink-volume":
            return subprocess.CompletedProcess(cmd, 0, f"Volume: front-left: 1 / {self.level}% / 0 dB, "
                                                       f"front-right: 1 / {self.level}% / 0 dB\n", "")
        if cmd[1] == "set-sink-volume":
            self.level = int(cmd[-1].rstrip("%"))
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_the_buttons_go_past_100_after_a_stop_there():
    pactl = Pactl(95)
    audio = PulseAudio(pactl)
    assert audio.step_volume(10) == 100  # (stops at 100 % once)
    assert audio.step_volume(10) == 110
    pactl.level = MAX_VOLUME - 2
    assert audio.step_volume(10) == MAX_VOLUME
    assert audio.step_volume(-10) == MAX_VOLUME - 10


def test_a_slider_sets_up_to_the_maximum():
    pactl = Pactl(50)
    audio = PulseAudio(pactl)
    assert audio.set_volume("output", "speakers", 140) and pactl.calls[-1] == ["set-sink-volume", "speakers", "140%"]
    audio.set_volume("output", "speakers", 999)
    assert pactl.calls[-1][-1] == f"{MAX_VOLUME}%"


def test_the_on_screen_level_past_100(qtbot):
    from PySide6.QtWidgets import QWidget

    from gamingcrypt.ui.volume_osd import VolumeOsd

    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    osd = VolumeOsd(host)
    osd.show_level(130)
    assert osd.bar.maximum() == MAX_VOLUME and osd.bar.value() == 130 and osd.value.text() == "130%"
    assert osd.icon.text() == "📢"


def test_the_quick_menu_slider_goes_past_100(menu):
    m, audio, _brightness, _refresh = menu
    assert m.volume.maximum() == MAX_VOLUME
