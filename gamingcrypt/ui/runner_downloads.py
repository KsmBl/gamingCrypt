"""Settings -> Games -> Proton and Wine: what runs Windows games here, and more of them to download
(gamingcrypt/wine/downloads.py) - GE-Proton and portable Wine builds.

The section lists them (a downloaded one can be removed); "Download Proton or Wine" opens a page
with the newest releases. One download at a time; it goes on when the page is left (Back), and it's
a job (ongoing.py): shutting down asks first, locking stops it.
"""

from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from gamingcrypt.ui.tasks import run_async
from gamingcrypt.ui.widgets import big_button, enable_touch_scroll, set_status
from gamingcrypt.wine import downloads, runners

KINDS = {"proton": "Proton", "wine": "Wine"}
HINTS = {
    "proton": "GE-Proton: Proton with extra fixes (video playback, more games). Windows games get it in "
              "their Options, Steam games in Steam's compatibility setting (after Steam restarts).",
    "wine": "Wine on its own, without Proton's extras: draws Direct3D its own (often slower) way - for games "
            "that don't work with Proton. Portable builds: nothing else to install.",
}


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.0f} MB" if size else ""


class _Progress(QObject):
    """From the download's thread to the page (queued: bound methods run on the UI thread)."""

    moved = Signal(int, int)


class RunnersSection(QFrame):
    def __init__(self, open_page: Callable[[QWidget], None],
                 find: Callable[[], list] = runners.available, home=None):
        super().__init__()
        self.open_page, self.find, self.home = open_page, find, home
        self.page: RunnerDownloadPage | None = None
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 18, 24, 18)
        top = QHBoxLayout()
        heading = QLabel("Proton and Wine")
        heading.setObjectName("section")
        top.addWidget(heading)
        top.addStretch()
        self.download_button = big_button("⬇  Download Proton or Wine")
        self.download_button.clicked.connect(self.open_downloads)
        top.addWidget(self.download_button)
        box.addLayout(top)
        hint = QLabel("What runs Windows games - chosen per game in its Options")
        hint.setObjectName("cardMeta")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.list = QVBoxLayout()
        box.addLayout(self.list)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        self.refresh()

    def refresh(self) -> None:
        run_async(self.find, self.show_runners, owner=self)

    def show_runners(self, found: list) -> None:
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not found:
            label = QLabel("No Proton or Wine yet - download one")
            label.setObjectName("detailMeta")
            self.list.addWidget(label)
        for runner in found:
            row = QWidget()
            row.setObjectName("menuRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            label = QLabel(f"{'🍷' if runner.kind == 'wine' else '🧪'}  {runner.label}")
            line.addWidget(label, 1)
            if downloads.removable(runner, self.home):
                remove = big_button("Remove")
                remove.clicked.connect(lambda _c=False, r=runner: self.ask_remove(r))
                line.addWidget(remove)
            self.list.addWidget(row)

    def ask_remove(self, runner) -> None:
        from gamingcrypt.ui.modal import ask

        ask(self.window(), f"Remove {runner.label}?\nGames set to it run with the newest Proton instead.",
            "Remove", lambda: self.remove(runner))

    def remove(self, runner) -> None:
        run_async(lambda: downloads.remove(runner, self.home), self._removed,
                  lambda exc: set_status(self.status, str(exc), error=True), owner=self)

    def _removed(self, result) -> None:
        ok, message = result
        set_status(self.status, message, error=not ok)
        self.refresh()

    def open_downloads(self) -> None:
        if self.page is None:
            self.page = RunnerDownloadPage(home=self.home)
            self.page.installed.connect(self._installed)
        self.open_page(self.page)
        self.page.show_kind(self.page.kind)

    def _installed(self, message: str) -> None:
        set_status(self.status, message)
        self.refresh()


class RunnerDownloadPage(QWidget):
    closed = Signal()
    installed = Signal(str)  # a download finished: what to say
    kept = True  # (Back hides it: a download goes on)

    def __init__(self, home=None, releases: Callable[[str], list] = downloads.releases,
                 install: Callable = downloads.install, parent: QWidget | None = None):
        super().__init__(parent)
        self.home, self.fetch, self.do_install = home, releases, install
        self.kind = "proton"
        self.found: dict[str, list] = {}
        self.loading = False
        self.current = None  # the Release being downloaded
        self.cancel = threading.Event()
        self.progress = _Progress(self)
        self.progress.moved.connect(self._moved)
        self.rows: dict[str, QWidget] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 16, 30, 16)
        top = QHBoxLayout()
        title = QLabel("Download Proton or Wine")
        title.setObjectName("title")
        top.addWidget(title)
        top.addStretch()
        self.kind_buttons = {}
        for kind, name in KINDS.items():
            button = big_button(name, choice=True)
            button.clicked.connect(lambda _c=False, k=kind: self.show_kind(k))
            top.addWidget(button)
            self.kind_buttons[kind] = button
        self.done_button = big_button("Done", "primary")
        self.done_button.clicked.connect(self.closed.emit)
        top.addWidget(self.done_button)
        layout.addLayout(top)
        self.hint = QLabel("")
        self.hint.setObjectName("cardMeta")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        self.list = QVBoxLayout(inner)
        self.list.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(inner)
        enable_touch_scroll(scroll)
        layout.addWidget(scroll, 1)

    def gamepad_back(self) -> bool:
        self.closed.emit()
        return True

    # the list -----------------------------------------------------------------------------------
    def show_kind(self, kind: str) -> None:
        self.kind = kind
        for name, button in self.kind_buttons.items():
            button.setChecked(name == kind)
        self.hint.setText(HINTS[kind])
        if kind in self.found:
            self.show_releases()
            return
        self._clear()
        if self.loading:
            return
        self.loading = True
        if not self.current:
            set_status(self.status, "Looking for the newest versions…")
        run_async(lambda: self.fetch(kind), lambda found: self._fetched(kind, found),
                  lambda exc: self._fetch_failed(kind, exc), owner=self)

    def _fetched(self, kind: str, found: list) -> None:
        self.loading = False
        self.found[kind] = found
        if not self.current:
            set_status(self.status, "" if found else "Nothing found")
        if kind == self.kind:
            self.show_releases()
        else:
            self.show_kind(self.kind)  # (switched meanwhile)

    def _fetch_failed(self, kind: str, exc: Exception) -> None:
        self.loading = False
        text = str(exc)
        if "Connection" in type(exc).__name__ or "connect" in text.lower():
            text = "No internet - connect to Wi-Fi first"
        set_status(self.status, f"Couldn't get the list: {text}", error=True)
        if kind != self.kind:
            self.show_kind(self.kind)

    def _clear(self) -> None:
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = {}

    def show_releases(self) -> None:
        self._clear()
        for release in self.found.get(self.kind, []):
            row = QWidget()
            row.setObjectName("menuRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            there = downloads.is_installed(release, self.home)
            date = f"  ·  {release.date}" if release.date else ""
            if there:
                button = big_button(f"✓  {release.label}{date}  ·  installed")
                button.setEnabled(False)
            elif self.current is not None and self.current.url == release.url:
                button = big_button(f"⬇  {release.label}  ·  starting…", "primary")
                button.setEnabled(False)
                stop = big_button("Stop")
                stop.clicked.connect(self.stop)
                line.addWidget(button, 1)
                line.addWidget(stop)
                self.list.addWidget(row)
                self.rows[release.url] = button
                continue
            else:
                button = big_button(f"⬇  {release.label}{date}  ·  {megabytes(release.size)}")
                button.clicked.connect(lambda _c=False, r=release: self.download(r))
            line.addWidget(button, 1)
            self.list.addWidget(row)
            self.rows[release.url] = button
        self.list.addStretch()

    # a download ---------------------------------------------------------------------------------
    def download(self, release) -> None:
        if self.current is not None:
            set_status(self.status, f"One at a time - {self.current.label} is downloading", error=True)
            return
        from gamingcrypt import ongoing

        self.current = release
        self.cancel = threading.Event()
        self._fraction = None
        cancel, progress, install, home = self.cancel, self.progress, self.do_install, self.home
        job = ongoing.start(ongoing.Job(f"Downloading {release.label}", lambda: self._fraction, cancel.set))

        def work():
            try:
                return install(release, lambda done, total: progress.moved.emit(done, total), cancel, home)
            finally:
                ongoing.end(job)

        set_status(self.status, f"Downloading {release.label}…")
        self.show_releases()
        run_async(work, self._finished, lambda exc: self._finished((False, str(exc))), owner=self)

    def _moved(self, done: int, total: int) -> None:
        if self.current is None:
            return
        button = self.rows.get(self.current.url)
        if done < 0:
            text = f"⬇  {self.current.label}  ·  unpacking…"
        else:
            self._fraction = done / total if total else None
            part = f"{done * 100 // total} %  ·  " if total else ""
            text = f"⬇  {self.current.label}  ·  {part}{megabytes(done)}"
        if button is not None:
            button.setText(text)

    def stop(self) -> None:
        self.cancel.set()
        set_status(self.status, "Stopping…")

    def _finished(self, result) -> None:
        ok, message = result
        self.current = None
        set_status(self.status, message, error=not ok)
        self.show_releases()
        if ok:
            self.installed.emit(message)
