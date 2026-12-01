"""Settings -> Games -> Proton and Wine: GE-Proton and Wine builds downloaded from GitHub (faked
here with a real archive), checked against their checksum, unpacked, found as runners, removed."""

import hashlib
import io
import tarfile
import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from gamingcrypt.wine import downloads, runners
from gamingcrypt.wine.downloads import Release

WINE_RELEASE = {
    "tag_name": "11.23", "published_at": "2026-11-29T10:00:00Z",
    "assets": [{"name": n, "size": 98_000_000, "browser_download_url": f"https://example.invalid/{n}"}
               for n in ("sha256sums.txt", "wine-11.23-amd64-wow64.tar.xz", "wine-11.23-amd64.tar.xz",
                         "wine-11.23-staging-amd64-wow64.tar.xz", "wine-11.23-x86.tar.xz")],
}
PROTON_RELEASE = {
    "tag_name": "GE-Proton11-16", "published_at": "2026-12-01T10:00:00Z",
    "assets": [{"name": n, "size": 598_000_000, "browser_download_url": f"https://example.invalid/{n}"}
               for n in ("GE-Proton11-16-aarch64.tar.gz", "GE-Proton11-16-aarch64.sha512sum",
                         "GE-Proton11-16-x86_64.tar.gz", "GE-Proton11-16-x86_64.sha512sum")],
}


def test_the_releases_offered():
    wine = downloads.parse_releases("wine", [WINE_RELEASE])
    assert [r.label for r in wine] == ["Wine 11.23", "Wine 11.23 Staging"]  # WoW64 only: no 32-bit libraries
    assert wine[0].folder == "wine-11.23-amd64-wow64" and wine[0].checksum_url.endswith("sha256sums.txt")
    (proton,) = downloads.parse_releases("proton", [PROTON_RELEASE])
    assert proton.label == proton.folder == "GE-Proton11-16" and proton.asset == "GE-Proton11-16-x86_64.tar.gz"
    assert proton.checksum_url.endswith("x86_64.sha512sum") and proton.date == "2026-12-01"
    old = {"tag_name": "GE-Proton9-20", "assets": [  # (before the arch in the name)
        {"name": "GE-Proton9-20.tar.gz", "browser_download_url": "u"},
        {"name": "GE-Proton9-20.sha512sum", "browser_download_url": "s"}]}
    assert downloads.parse_releases("proton", [old])[0].asset == "GE-Proton9-20.tar.gz"
    assert downloads.parse_releases("wine", [{"draft": True, **WINE_RELEASE}]) == []


def test_names_of_downloaded_wines():
    assert downloads.wine_label("wine-11.23-staging-amd64-wow64") == "Wine 11.23 Staging"
    assert downloads.wine_label("wine-proton-11.0-3-amd64-wow64") == "Wine-Proton 11.0-3"
    assert downloads.wine_label("my-wine") == "Wine my-wine"


def test_checksum_lines():
    text = "abc123  wine-11.23-amd64.tar.xz\nDEF456 *wine-11.23-amd64-wow64.tar.xz\n"
    assert downloads.expected_checksum(text, "wine-11.23-amd64-wow64.tar.xz") == "def456"
    assert downloads.expected_checksum(text, "other.tar.xz") is None


def archive_of(top: str, files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class Response:
    def __init__(self, body: bytes = b"", status: int = 200):
        self.content, self.status_code = body, status
        self.text = body.decode(errors="replace")
        self.headers = {"content-length": str(len(body))}

    def iter_content(self, size):
        for start in range(0, len(self.content), max(1, len(self.content) // 4)):
            yield self.content[start:start + max(1, len(self.content) // 4)]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def server(release: Release, body: bytes, checksum: str | None = None):
    digest = checksum or hashlib.sha256(body).hexdigest()
    pages = {release.url: Response(body), release.checksum_url: Response(f"{digest}  {release.asset}\n".encode())}
    return lambda url, **_kw: pages[url]


WINE = Release("wine", "Wine 11.23", "wine-11.23-amd64-wow64", "https://x/wine.tar.gz", 100,
               "wine-11.23-amd64-wow64.tar.xz", "https://x/sha256sums.txt")
PROTON = Release("proton", "GE-Proton11-16", "GE-Proton11-16", "https://x/ge.tar.gz", 100,
                 "GE-Proton11-16-x86_64.tar.gz", "https://x/ge.sha512sum")


def test_a_wine_is_downloaded_checked_and_found(tmp_path):
    body = archive_of("wine-11.23-amd64-wow64", {"bin/wine": b"#!/bin/sh\n", "lib/x": b"x"})
    moved = []
    ok, message = downloads.install(WINE, lambda d, t: moved.append((d, t)), home=tmp_path, get=server(WINE, body))
    assert ok, message
    assert (downloads.wine_dir(tmp_path) / "wine-11.23-amd64-wow64" / "bin" / "wine").is_file()
    assert moved[-2] == (len(body), len(body)) and moved[-1] == (-1, 0)  # all of it, then unpacking
    assert not [p for p in downloads.wine_dir(tmp_path).iterdir() if p.name.startswith(".")]  # no leftovers
    wine = next(r for r in runners.available(tmp_path, which=lambda _p: None) if r.kind == "wine")
    assert wine.id == "wine:wine-11.23-amd64-wow64" and wine.label == "Wine 11.23"
    assert downloads.is_installed(WINE, tmp_path)
    assert downloads.install(WINE, home=tmp_path, get=server(WINE, body))[0]  # (already there)


def test_a_proton_goes_where_steam_finds_it_too(tmp_path):
    (tmp_path / ".local/share/Steam").mkdir(parents=True)
    body = archive_of("GE-Proton11-16", {"proton": b"#!/usr/bin/env python3\n",
                                          "compatibilitytool.vdf": b'"compatibilitytools" {}'})
    sha512 = hashlib.sha512(body).hexdigest()
    before = downloads.generation()
    assert downloads.install(PROTON, home=tmp_path, get=server(PROTON, body, sha512))[0]
    assert (tmp_path / ".local/share/Steam/compatibilitytools.d/GE-Proton11-16/proton").is_file()
    assert downloads.generation() > before  # (runner lists made before are looked for again)
    proton = next(r for r in runners.available(tmp_path, which=lambda _p: None) if r.id == "proton:GE-Proton11-16")
    assert downloads.removable(proton, tmp_path)
    ok, _message = downloads.remove(proton, tmp_path)
    assert ok and not (tmp_path / ".local/share/Steam/compatibilitytools.d/GE-Proton11-16").exists()


def test_a_damaged_download_isnt_unpacked(tmp_path):
    body = archive_of("wine-11.23-amd64-wow64", {"bin/wine": b"x"})
    ok, message = downloads.install(WINE, home=tmp_path, get=server(WINE, body, "0" * 64))
    assert not ok and "checksum" in message
    assert not downloads.is_installed(WINE, tmp_path) and list(downloads.wine_dir(tmp_path).iterdir()) == []


def test_not_a_wine_isnt_kept(tmp_path):
    body = archive_of("wine-11.23-amd64-wow64", {"readme": b"x"})
    ok, message = downloads.install(WINE, home=tmp_path, get=server(WINE, body))
    assert not ok and "doesn't look like" in message and not downloads.is_installed(WINE, tmp_path)


def test_stopping_a_download(tmp_path):
    body = archive_of("wine-11.23-amd64-wow64", {"bin/wine": b"x" * 1000})
    cancel = threading.Event()
    ok, message = downloads.install(WINE, lambda d, t: cancel.set(), cancel, home=tmp_path, get=server(WINE, body))
    assert not ok and message == "Download stopped"
    assert list(downloads.wine_dir(tmp_path).iterdir()) == []


def test_steams_own_protons_and_the_systems_wine_stay(tmp_path):
    steam_proton = runners.Runner("proton:Proton 9.0", "Proton 9.0", "proton",
                                  tmp_path / ".local/share/Steam/steamapps/common/Proton 9.0")
    system_wine = runners.Runner("wine:system", "Wine (system)", "wine", Path("/usr/bin/wine"))
    assert not downloads.removable(steam_proton, tmp_path) and not downloads.removable(system_wine, tmp_path)
    assert not downloads.remove(system_wine, tmp_path)[0]


def test_a_half_unpacked_one_isnt_a_runner(tmp_path):
    (downloads.wine_dir(tmp_path) / ".wine-11.23.abc" / "bin").mkdir(parents=True)
    (downloads.wine_dir(tmp_path) / ".wine-11.23.abc" / "bin" / "wine").write_text("")
    assert runners.wine_runners(tmp_path, which=lambda _p: None) == []


# the page --------------------------------------------------------------------------------------

def page_for(qtbot, tmp_path, install):
    from gamingcrypt.ui.runner_downloads import RunnerDownloadPage

    page = RunnerDownloadPage(home=tmp_path, releases=lambda kind: [WINE] if kind == "wine" else [PROTON],
                              install=install)
    qtbot.addWidget(page)
    page.show()
    return page


def buttons(page):
    return {b.text(): b for b in page.findChildren(QPushButton) if b.isVisibleTo(page)}


def test_downloading_from_the_page(qtbot, tmp_path):
    from gamingcrypt import ongoing

    started = threading.Event()
    go = threading.Event()

    def install(release, progress, cancel, home):
        progress(50, 100)
        started.set()
        go.wait(5)
        return True, f"✓ {release.label} is ready"

    page = page_for(qtbot, tmp_path, install)
    page.show_kind("wine")
    qtbot.waitUntil(lambda: any("Wine 11.23" in t for t in buttons(page)))
    next(b for t, b in buttons(page).items() if "Wine 11.23" in t).click()
    qtbot.waitUntil(started.is_set)
    qtbot.waitUntil(lambda: any("50 %" in t for t in buttons(page)))
    assert [j.text for j in ongoing.jobs()] == ["Downloading Wine 11.23"]  # (shutting down asks first)
    page.download(PROTON)
    assert "One at a time" in page.status.text()
    with qtbot.waitSignal(page.installed, timeout=5000) as signal:
        go.set()
    assert signal.args == ["✓ Wine 11.23 is ready"] and ongoing.jobs() == []


def test_stop_on_the_page(qtbot, tmp_path):
    def install(release, progress, cancel, home):
        cancel.wait(5)
        return False, "Download stopped"

    page = page_for(qtbot, tmp_path, install)
    page.show_kind("wine")
    qtbot.waitUntil(lambda: any("Wine 11.23" in t for t in buttons(page)))
    page.download(WINE)
    qtbot.waitUntil(lambda: "Stop" in buttons(page))
    buttons(page)["Stop"].click()
    qtbot.waitUntil(lambda: page.current is None)
    assert page.status.text() == "Download stopped"


def test_offline(qtbot, tmp_path):
    import requests

    from gamingcrypt.ui.runner_downloads import RunnerDownloadPage

    def offline(kind):
        raise requests.ConnectionError("Failed to establish a new connection")

    page = RunnerDownloadPage(home=tmp_path, releases=offline)
    qtbot.addWidget(page)
    page.show_kind("proton")
    qtbot.waitUntil(lambda: "No internet" in page.status.text())


def test_the_settings_section_lists_and_removes(qtbot, tmp_path, monkeypatch):
    from gamingcrypt.ui.runner_downloads import RunnersSection

    build = downloads.wine_dir(tmp_path) / "wine-11.23-amd64-wow64"
    (build / "bin").mkdir(parents=True)
    (build / "bin" / "wine").write_text("")
    opened = []
    host = QWidget()
    qtbot.addWidget(host)
    section = RunnersSection(opened.append, find=lambda: runners.available(tmp_path, which=lambda _p: None),
                             home=tmp_path)
    section.setParent(host)
    host.show()
    qtbot.waitUntil(lambda: "Remove" in [b.text() for b in section.findChildren(QPushButton)])
    from gamingcrypt.ui import modal

    monkeypatch.setattr(modal, "ask", lambda host, text, action, yes, danger=True: yes())
    next(b for b in section.findChildren(QPushButton) if b.text() == "Remove").click()
    qtbot.waitUntil(lambda: not build.exists())
    qtbot.waitUntil(lambda: "removed" in section.status.text())
    section.download_button.click()
    assert opened == [section.page]
