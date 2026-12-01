"""More Protons and Wines, downloaded in Settings -> Games -> Proton and Wine.

- Proton: GE-Proton (GloriousEggroll/proton-ge-custom) into Steam's compatibilitytools.d -
  Windows games get it in their Options, Steam games in Steam's own compatibility setting.
- Wine: Kron4ek's portable Wine builds (Kron4ek/Wine-Builds), the WoW64 kind: they need no 32-bit
  libraries on the system - into GamingCrypt's own folder (runners.wine_runners finds them).

A download is checked against the release's checksum before it's unpacked; it's unpacked next to
its final folder and renamed when complete, so a half one never shows up as a runner.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

API = "https://api.github.com/repos/{repo}/releases?per_page={count}"
REPOS = {"proton": "GloriousEggroll/proton-ge-custom", "wine": "Kron4ek/Wine-Builds"}
# Kron4ek's WoW64 builds (no 32-bit system libraries needed): asset pattern -> what it's called
WINE_FLAVOURS = [
    (re.compile(r"wine-([\d.]+(?:-rc\d+)?)-amd64-wow64\.tar\.xz"), "Wine {v}"),
    (re.compile(r"wine-([\d.]+(?:-rc\d+)?)-staging-amd64-wow64\.tar\.xz"), "Wine {v} Staging"),
    (re.compile(r"wine-([\d.]+(?:-rc\d+)?)-staging-tkg-amd64-wow64\.tar\.xz"), "Wine {v} Staging TkG"),
    (re.compile(r"wine-proton-([\d.]+-\d+)-amd64-wow64\.tar\.xz"), "Wine-Proton {v}"),
]
CHUNK = 1 << 20

_generation = 0  # raised by every download / removal: runner lists made before are out of date
_guard = threading.Lock()


def generation() -> int:
    return _generation


def _changed() -> None:
    global _generation
    with _guard:
        _generation += 1


@dataclass(frozen=True)
class Release:
    kind: str  # "proton" / "wine"
    label: str  # "GE-Proton11-16", "Wine 11.23 Staging"
    folder: str  # its folder once installed
    url: str
    size: int
    asset: str  # the file's name (in the checksum file)
    checksum_url: str
    date: str = ""  # "2026-11-28"


def proton_dir(home: Path | None = None) -> Path:
    """Steam's compatibilitytools.d - where Steam looks for GE-Proton too."""
    from gamingcrypt.wine.runners import steam_roots

    home = home or Path.home()
    root = next((r for r in steam_roots(home) if r.is_dir()), steam_roots(home)[0])
    return root / "compatibilitytools.d"


def wine_dir(home: Path | None = None) -> Path:
    home = home or Path.home()
    base = os.environ.get("XDG_DATA_HOME") or str(home / ".local" / "share")
    return Path(base) / "gamingcrypt" / "wine"


def target_dir(kind: str, home: Path | None = None) -> Path:
    return proton_dir(home) if kind == "proton" else wine_dir(home)


def wine_label(folder: str) -> str:
    """A downloaded Wine's folder -> its name ("wine-11.23-staging-amd64-wow64" -> "Wine 11.23 Staging")."""
    for pattern, label in WINE_FLAVOURS:
        match = pattern.fullmatch(folder + ".tar.xz")
        if match:
            return label.format(v=match.group(1))
    return f"Wine {folder}"


def parse_releases(kind: str, data: list) -> list[Release]:
    found = []
    for release in data if isinstance(data, list) else []:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        assets = {a.get("name", ""): a for a in release.get("assets") or [] if isinstance(a, dict)}
        date = str(release.get("published_at") or "")[:10]
        if kind == "proton":
            tag = str(release.get("tag_name") or "")
            name = next((n for n in (f"{tag}-x86_64.tar.gz", f"{tag}.tar.gz") if n in assets), None)
            sums = next((n for n in assets if n.endswith(".sha512sum") and "aarch64" not in n), None)
            if not tag or name is None or sums is None:
                continue
            found.append(Release("proton", tag, tag, assets[name]["browser_download_url"],
                                 int(assets[name].get("size") or 0), name, assets[sums]["browser_download_url"], date))
            continue
        sums = assets.get("sha256sums.txt")
        if sums is None:
            continue
        for pattern, label in WINE_FLAVOURS:
            for name, asset in assets.items():
                match = pattern.fullmatch(name)
                if match:
                    found.append(Release("wine", label.format(v=match.group(1)), name[: -len(".tar.xz")],
                                         asset["browser_download_url"], int(asset.get("size") or 0), name,
                                         sums["browser_download_url"], date))
    return found


def releases(kind: str, count: int = 12, get: Callable | None = None) -> list[Release]:
    """The newest ones on GitHub. Raises requests.RequestException / ValueError when offline etc."""
    get = get or (lambda url: requests.get(url, timeout=20, headers={"Accept": "application/vnd.github+json"}))
    response = get(API.format(repo=REPOS[kind], count=count))
    if response.status_code == 403:
        raise ValueError("GitHub doesn't answer right now (too many requests) - try again in an hour")
    if response.status_code != 200:
        raise ValueError(f"GitHub answered {response.status_code}")
    return parse_releases(kind, response.json())


def is_installed(release: Release, home: Path | None = None) -> bool:
    return (target_dir(release.kind, home) / release.folder).is_dir()


def expected_checksum(text: str, asset: str) -> str | None:
    """The hash for ``asset`` in a sha256sums.txt / .sha512sum ("<hash>  <name>" lines)."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*").split("/")[-1] == asset:
            return parts[0].lower()
    return None


class Cancelled(Exception):
    pass


def install(release: Release, progress: Callable[[int, int], None] = lambda done, total: None,
            cancel: threading.Event | None = None, home: Path | None = None,
            get: Callable | None = None, run=subprocess.Popen) -> tuple[bool, str]:
    """Download, check and unpack it. (ok, message)."""
    cancel = cancel or threading.Event()
    get = get or (lambda url, **kw: requests.get(url, timeout=30, **kw))
    target = target_dir(release.kind, home)
    final = target / release.folder
    if final.is_dir():
        return True, f"{release.label} is already there"
    target.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{release.folder}.", dir=target))  # same disk: renamed at the end
    try:
        sums = get(release.checksum_url)
        if sums.status_code != 200:
            return False, f"Couldn't get {release.label}'s checksum (GitHub answered {sums.status_code})"
        expected = expected_checksum(sums.text, release.asset)
        if expected is None:
            return False, f"{release.label} isn't in its release's checksum list"
        digest = hashlib.sha512() if len(expected) == 128 else hashlib.sha256()
        archive = work / release.asset
        with get(release.url, stream=True) as response:
            if response.status_code != 200:
                return False, f"Download failed (GitHub answered {response.status_code})"
            total = int(response.headers.get("content-length") or release.size or 0)
            done = 0
            with open(archive, "wb") as out:
                for chunk in response.iter_content(CHUNK):
                    if cancel.is_set():
                        raise Cancelled
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    progress(done, total)
        if digest.hexdigest() != expected:
            return False, f"{release.label} arrived damaged (wrong checksum) - try again"
        unpacked = work / "unpacked"
        unpacked.mkdir()
        progress(-1, 0)  # (unpacking)
        tar = run(["tar", "-xf", str(archive), "-C", str(unpacked)], stdout=subprocess.DEVNULL,
                  stderr=subprocess.PIPE)
        while True:
            try:
                _out, err = tar.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancel.is_set():
                    tar.kill()
                    tar.wait()
                    raise Cancelled
        if tar.returncode != 0:
            return False, f"Couldn't unpack {release.label}: {(err or b'').decode(errors='replace').strip()[-200:]}"
        archive.unlink()
        tops = [p for p in unpacked.iterdir()]
        folder = tops[0] if len(tops) == 1 and tops[0].is_dir() else unpacked
        if not _looks_complete(release.kind, folder):
            return False, f"{release.label} doesn't look like a {'Proton' if release.kind == 'proton' else 'Wine'}"
        if final.exists():
            return True, f"{release.label} is already there"
        folder.rename(final)
    except Cancelled:
        return False, "Download stopped"
    except (OSError, requests.RequestException) as exc:
        return False, f"Download failed: {exc}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _changed()
    return True, f"✓ {release.label} is ready"


def _looks_complete(kind: str, folder: Path) -> bool:
    if kind == "proton":
        return (folder / "proton").is_file()
    return (folder / "bin" / "wine").is_file()


def removable(runner, home: Path | None = None) -> bool:
    """Downloaded (or put there by hand): a Proton in compatibilitytools.d, a Wine in our folder -
    not Steam's own Protons, not the system's Wine."""
    path = Path(runner.path)
    folder = path if runner.kind == "proton" else path.parent.parent  # (<build>/bin/wine)
    return folder.parent in (proton_dir(home), wine_dir(home))


def remove(runner, home: Path | None = None) -> tuple[bool, str]:
    if not removable(runner, home):
        return False, f"{runner.label} isn't one that was downloaded"
    folder = Path(runner.path) if runner.kind == "proton" else Path(runner.path).parent.parent
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        return False, f"Couldn't remove {runner.label}: {exc}"
    _changed()
    return True, f"{runner.label} removed"
