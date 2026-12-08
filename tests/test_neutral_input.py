"""Stick dead zones and volume are GamingCrypt's and the game's only: RetroArch, its cores and
Eden add nothing of their own (most cores add a 15 % dead zone, Cemu 25 %, PCSX2 and SwanStation
stretch the stick by 1.33)."""

import pytest

from gamingcrypt.emulation import eden, retroarch
from gamingcrypt.emulation.library import scan
from gamingcrypt.emulation.systems import BY_ID
from tests.test_new_systems import paths  # noqa: F401 - (the fixture)

CORES = {"n64": "mupen64plus_next", "dreamcast": "flycast", "saturn": "mednafen_saturn", "ps2": "pcsx2",
         "psx": "swanstation", "psp": "ppsspp", "3ds": "azahar", "wiiu": "cemu"}
GAMES = {"n64": "Mario 64.z64", "dreamcast": "Crazy Taxi.chd", "saturn": "Nights.chd", "ps2": "Okami.iso",
         "psx": "Spyro.chd", "psp": "Patapon.iso", "3ds": "Zelda.3ds", "wiiu": "Mario Kart 8.wua"}


def launched(paths, tmp_path, system):  # noqa: F811
    (paths.cores / f"{CORES[system]}_libretro.so").write_text("x")
    (paths.roms_for(BY_ID[system]) / GAMES[system]).write_text("x")
    game = next(g for g in scan(paths, BY_ID[system]) if g.path.name == GAMES[system])
    ok, _ = retroarch.launch(game, paths, tmp_path / "d", tmp_path / "l", popen=lambda cmd, **k: None,
                             which=lambda n: "/usr/bin/retroarch")
    assert ok
    return game, (paths.config / "gamingcrypt.cfg").read_text()


def test_retroarch_adds_no_dead_zone_and_keeps_the_volume(paths, tmp_path):  # noqa: F811
    _game, config = launched(paths, tmp_path, "n64")
    for line in ('input_analog_deadzone = "0.000000"', 'input_analog_sensitivity = "1.000000"',
                 'audio_volume = "0.000000"', 'audio_mixer_volume = "0.000000"', 'audio_mute_enable = "false"',
                 'audio_fastforward_mute = "false"'):
        assert line in config


@pytest.mark.parametrize("system", sorted(CORES))
def test_the_cores_add_no_dead_zone(paths, tmp_path, system):  # noqa: F811
    game, config = launched(paths, tmp_path, system)
    assert 'global_core_options = "true"' in config  # (GamingCrypt's file - not RetroArch's own)
    used = config.split('core_options_path = "')[1].split('"')[0]
    options = open(used).read()
    for key, value in retroarch.NEUTRAL_STICKS[CORES[system]].items():
        assert f'{key} = "{value}"' in options


def test_neutral_values_are_the_cores_own_choices():
    """Each value is one the core offers (another one it'd ignore, using its default)."""
    for core, values in retroarch.NEUTRAL_STICKS.items():
        for key, value in values.items():
            if "deadzone" in key:
                assert value.rstrip("%") in ("0", "0.0"), (core, key)
            else:
                assert value in ("100", "100%", "1.00"), (core, key)


def test_eden_adds_no_dead_zone_and_keeps_the_volume():
    controls = eden.controls("abc")
    assert "deadzone:0.000000" in controls["player_0_lstick"] and "deadzone:0.000000" in controls["player_0_rstick"]
    text = eden.merge_ini("", "Audio", eden.SETTINGS["Audio"])
    assert "volume=100" in text and "audio_muted=false" in text


def test_wine_and_proton_get_nothing_for_sticks_or_volume(tmp_path):
    from gamingcrypt.wine import runners
    from gamingcrypt.wine.library import WindowsGame

    folder = tmp_path / "Game"
    folder.mkdir()
    (folder / "game.exe").write_bytes(b"MZ")
    game = WindowsGame(folder, "Game")
    for runner in (runners.Runner("wine:x", "Wine", "wine", tmp_path / "wine"),
                   runners.Runner("proton:x", "Proton", "proton", tmp_path / "proton")):
        for umu in (None, "/usr/bin/umu-run"):
            _args, env, _cwd = runners.command(runner, game, "game.exe", tmp_path,
                                               which=lambda name, u=umu: u if name == "umu-run" else None)
            touched = [k for k in env if any(w in k.upper() for w in ("DEADZONE", "DEAD_ZONE", "VOLUME", "SDL_",
                                                                      "JOYSTICK", "GAMEPAD", "HID", "PULSE"))]
            assert touched == [], (runner.kind, umu, touched)
