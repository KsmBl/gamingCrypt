"""Settings -> Network -> DirectShare: a cable to a PC running DirectShare, and both see each
other's files (gamingcrypt/directshare).

Switched on, this device looks for DirectShare on its cables (Ethernet, a USB Ethernet adapter,
USB-C / Thunderbolt). "Share files" asks the PC; its user checks the code and accepts - or the
PC asks, and a box here shows the code, Decline selected first. Then the PC has this device's
files (as this Linux user: the unlocked drive too) and this device the PC's in ~/DirectShare.

The admin's to switch on (it reaches everything, like SSH). It runs while the drive is unlocked:
locking stops it (app.py), and the PC unmounts this device.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from gamingcrypt.directshare import links as ds_links
from gamingcrypt.directshare import service as ds_service
from gamingcrypt.ui.tasks import run_async
from gamingcrypt.ui.widgets import big_button, set_status

CABLES = "an Ethernet cable (a USB-C Ethernet adapter works too) or a USB-C cable between two USB4 / Thunderbolt ports"


def _label(name: str) -> QLabel:
    label = QLabel("")
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def link_text(link) -> str:
    """One cable port, as it is right now."""
    where = f"{link.label} ({link.name})" if link.name else link.label
    if link.note:
        return f"🔌 {where}: {link.note}"
    if not link.carrier:
        return f"🔌 {where}: no cable"
    if link.address is None:
        return f"🔌 {where}: cable in, waiting for an address…"
    return f"🔌 {where}: connected"


def session_text(info) -> str:
    """What's going on with one computer (engine.SessionInfo)."""
    if info.state == "waiting":
        code = f" - the code there: {info.code}" if info.code else ""
        return f"Waiting for {info.peer_title} to accept{code}"
    if info.state == "connecting":
        return info.message or f"Connecting to {info.peer_title}…"
    if info.state == "connected":
        fast = "  ·  USB-C fast mode" if info.mode == "direct" else ""
        theirs = f"Its files: {info.mountpoint}" if info.mountpoint else ""
        ours = "  ·  it sees this device's files" if info.peer_mounted else ""
        return f"Sharing with {info.peer_title}{fast}\n{theirs}{ours}"
    return info.message


class DirectShareSection(QFrame):
    def __init__(self, config: dict, save: Callable[[dict], None], allowed: bool = True,
                 create: Callable[[], "ds_service.DirectShareService"] = ds_service.DirectShareService.create,
                 missing: Callable[[], list[str]] = ds_service.missing_tools):
        super().__init__()
        self.config, self.save, self.create, self.missing = config, save, create, missing
        self.settings = config.setdefault("services", {})
        self.service: ds_service.DirectShareService | None = None
        self.request_modal = None
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(24, 18, 24, 18)
        top = QHBoxLayout()
        heading = QLabel("DirectShare")
        heading.setObjectName("section")
        top.addWidget(heading)
        top.addStretch()
        self.toggle = big_button("Off", checkable=True)
        self.toggle.toggled.connect(self.set_enabled)
        top.addWidget(self.toggle)
        self.body.addLayout(top)
        hint = _label("cardMeta")
        hint.setText(f"Connect this device to a PC that runs DirectShare with {CABLES}: each sees the "
                     "other's files. The PC gets everything you can open here, the unlocked drive too - "
                     "but only after you accept, and only until it's unplugged or the device is locked.")
        self.body.addWidget(hint)
        self.links_label = _label("detailMeta")
        self.body.addWidget(self.links_label)
        self.setup_button = big_button("Set up link")
        self.setup_button.clicked.connect(self.set_up_link)
        self.setup_button.hide()
        self.body.addWidget(self.setup_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.list = QVBoxLayout()
        self.body.addLayout(self.list)
        self.status = _label("status")
        self.body.addWidget(self.status)
        self.setVisible(allowed)
        on = bool(self.settings.get("directshare"))
        self._set_toggle(on)
        if on and allowed:
            self.start()  # switched on before: on again after unlocking
        else:
            self.show_state()

    # on / off ---------------------------------------------------------------------------------
    def _set_toggle(self, on: bool) -> None:
        self.toggle.blockSignals(True)
        self.toggle.setChecked(on)
        self.toggle.setText("On" if on else "Off")
        self.toggle.blockSignals(False)

    def set_enabled(self, on: bool) -> None:
        self.settings["directshare"] = on
        self.save(self.config)
        self._set_toggle(on)
        if on:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        missing = self.missing()
        if missing:
            self._off(f"Missing: {', '.join(missing)} - run ./install.sh (Arch: sudo pacman -S openssh sshfs)")
            return
        running = ds_service.running()
        if running is not None:
            self._attach(running)  # (Settings made anew - it kept running)
            return
        service = self.create()
        self._attach(service)
        set_status(self.status, "Starting…")
        self.toggle.setEnabled(False)
        run_async(service.engine.start, lambda _r: self._started(),
                  lambda exc: self._start_failed(service, exc), owner=self)

    def _attach(self, service) -> None:
        self.service = service
        service.links_changed.connect(self.show_state)
        service.peers_changed.connect(self.show_state)
        service.session_changed.connect(self._session_changed)
        service.incoming_request.connect(self.ask)
        service.request_cancelled.connect(self._request_cancelled)
        service.notice.connect(self._notice)
        self.show_state()

    def _notice(self, text: str) -> None:
        set_status(self.status, text, error=True)

    def _started(self) -> None:
        self.toggle.setEnabled(True)
        set_status(self.status, "")
        self.show_state()

    def _start_failed(self, service, exc: Exception) -> None:
        service.start_failed()
        self.service = None
        self.toggle.setEnabled(True)
        self._off(f"DirectShare couldn't start: {exc}")

    def _off(self, message: str) -> None:
        self.settings["directshare"] = False
        self.save(self.config)
        self._set_toggle(False)
        set_status(self.status, message, error=True)
        self.show_state()

    def stop(self) -> None:
        self.service = None
        self._close_request()
        self.toggle.setEnabled(False)
        set_status(self.status, "Stopping…")
        run_async(ds_service.stop_running, lambda _r: self._stopped(), lambda _e: self._stopped(), owner=self)

    def _stopped(self) -> None:
        self.toggle.setEnabled(True)
        set_status(self.status, "")
        self.show_state()

    # what's on the cable ------------------------------------------------------------------------
    def show_state(self, *_args) -> None:
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        service = self.service
        if service is None:
            self.links_label.setText("")
            self.setup_button.hide()
            return
        links = service.links
        if links:
            self.links_label.setText("\n".join(link_text(link) for link in links))
        else:
            self.links_label.setText("🔌 No cable port found - plug in a USB-C Ethernet adapter")
        waiting = [link for link in links if link.carrier and link.address is None and link.name]
        self.setup_button.setVisible(bool(waiting) and ds_links.can_prepare())
        peers = {peer.id: peer for peer in service.peers}
        for peer_id in list(peers) + [pid for pid in service.sessions if pid not in peers]:
            self.list.addWidget(self._peer_row(peer_id, peers.get(peer_id), service.sessions.get(peer_id)))
        if not peers and not service.sessions and any(link.usable for link in links):
            self.list.addWidget(_label("cardMeta"))
            self.list.itemAt(self.list.count() - 1).widget().setText(
                "Looking for DirectShare on the other computer - start it there")

    def _peer_row(self, peer_id: str, peer, info) -> QWidget:
        row = QWidget()
        row.setObjectName("menuRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        title = info.peer_title if info is not None else peer.title
        if info is None:
            button = big_button(f"🖥  {title}   ·  Share files", "primary")
            button.clicked.connect(lambda _c=False: self.share_with(peer_id))
            line.addWidget(button, 1)
        else:
            text = QLabel(f"🖥  {session_text(info)}")
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            line.addWidget(text, 1)
            stop = big_button("Cancel" if info.state == "waiting" else "Stop sharing")
            stop.clicked.connect(lambda _c=False: self.stop_share(peer_id))
            line.addWidget(stop)
        return row

    def _session_changed(self, info) -> None:
        if info.state == "ended" and info.message:
            set_status(self.status, info.message, error=info.message != "Sharing stopped")
        elif info.state == "connected":
            set_status(self.status, "")
        self.show_state()

    def share_with(self, peer_id: str) -> None:
        if self.service is not None:
            set_status(self.status, "")
            self.service.share_with(peer_id)

    def stop_share(self, peer_id: str) -> None:
        if self.service is not None:
            self.service.stop_share(peer_id)

    def set_up_link(self) -> None:
        service = self.service
        waiting = [link for link in (service.links if service else []) if link.carrier and link.address is None]
        if not waiting:
            return
        name = waiting[0].name
        self.setup_button.setEnabled(False)
        set_status(self.status, f"Setting up {name}…")
        run_async(lambda: ds_links.prepare_link(name), self._link_ready,
                  lambda exc: self._link_ready((False, str(exc))), owner=self)

    def _link_ready(self, result) -> None:
        ok, message = result
        self.setup_button.setEnabled(True)
        set_status(self.status, message, error=not ok)
        if ok and self.service is not None:
            self.service.engine.discovery.refresh_now()

    # the other computer asks ------------------------------------------------------------------------
    def ask(self, request) -> None:
        from gamingcrypt.ui.modal import ConfirmBox, show_modal

        self._close_request()
        window = self.window()
        box = ConfirmBox(f"{request.peer_title} wants to share files with this device "
                         f"(over {request.ifname}).\n\nIt gets everything you can open here, the unlocked "
                         f"drive too, until it's unplugged or the device is locked.\n\n"
                         f"Accept only when the PC shows the same code:\n{request.code}",
                         "Accept", danger=False)
        box.cancel_button.setText("Decline")  # (focused first: a stray press doesn't share)
        box.request_id = request.id
        modal = show_modal(window, box, lambda: self.answer(request.id, False))
        box.cancelled.connect(lambda: self.answer(request.id, False))
        box.confirmed.connect(lambda: self.answer(request.id, True))
        self.request_modal = (request.id, modal)
        notify = getattr(window, "notify", None)
        if notify is not None and not window.isVisible():
            notify(f"{request.peer_title} wants to share files - open GamingCrypt to answer")

    def answer(self, request_id: str, accept: bool) -> None:
        self._close_request(request_id)
        if self.service is not None:
            self.service.answer(request_id, accept)
            if accept:
                set_status(self.status, "Connecting…")

    def _request_cancelled(self, request_id: str) -> None:
        if self.request_modal and self.request_modal[0] == request_id:
            self._close_request(request_id)
            set_status(self.status, "The other computer took its request back")

    def _close_request(self, request_id: str | None = None) -> None:
        if self.request_modal is None or (request_id is not None and self.request_modal[0] != request_id):
            return
        _rid, modal = self.request_modal
        self.request_modal = None
        import shiboken6

        if shiboken6.isValid(modal):
            modal.close_modal()
