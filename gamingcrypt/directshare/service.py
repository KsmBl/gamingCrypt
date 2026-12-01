"""The running DirectShare engine, for the UI: its callbacks (from its threads) as Qt signals.

One engine at a time, while the drive is unlocked: Settings -> Network switches it on and
off, locking stops it (app.py) - a share of this device mustn't outlive the lock, and the
peer's open files would keep the drive busy.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from . import sharing
from .engine import Engine, IncomingRequest, SessionInfo

_running: "DirectShareService | None" = None


def running() -> "DirectShareService | None":
    return _running


def stop_running() -> None:
    """Locking / quitting: every share ends, the other computer unmounts us."""
    global _running
    service, _running = _running, None
    if service is not None:
        service.stop()


def missing_tools() -> list[str]:
    return sharing.missing_tools()


class DirectShareService(QObject):
    links_changed = Signal(object)  # list[Link]
    peers_changed = Signal(object)  # list[Peer]
    incoming_request = Signal(object)  # IncomingRequest
    request_cancelled = Signal(str)
    session_changed = Signal(object)  # SessionInfo
    notice = Signal(str)

    def __init__(self, engine_factory=Engine, parent: QObject | None = None):
        super().__init__(parent)
        self.engine = engine_factory(_Listener(self))
        self.links: list = []
        self.peers: list = []
        self.sessions: dict[str, SessionInfo] = {}
        self.requests: dict[str, IncomingRequest] = {}
        # (the engine's threads call the listener methods below; queued signals bring it to the UI)
        self.peers_changed.connect(self._keep_peers)
        self.links_changed.connect(self._keep_links)
        self.session_changed.connect(self._keep_session)
        self.incoming_request.connect(self._keep_request)
        self.request_cancelled.connect(self._drop_request)

    @classmethod
    def create(cls, engine_factory=Engine) -> "DirectShareService":
        """The one running (or a new one, made on the UI thread): its ``engine.start()`` - blocking,
        for a worker thread - is the caller's; when that fails, ``start_failed()``."""
        global _running
        if _running is None:
            _running = cls(engine_factory)
        return _running

    def start_failed(self) -> None:
        """(no shutdown: when another DirectShare runs, its run folder isn't ours to delete)"""
        global _running
        lock_file = getattr(self.engine, "_lock_file", None)
        if lock_file is not None:
            lock_file.close()  # (it got that far: the next try mustn't find it locked by us)
        if _running is self:
            _running = None

    def stop(self) -> None:
        self.engine.shutdown()

    # what the UI shows (bound methods: they run on the UI thread, queued) ----------------------

    def _keep_links(self, links) -> None:
        self.links = list(links)

    def _keep_peers(self, peers) -> None:
        self.peers = list(peers)

    def _keep_session(self, info: SessionInfo) -> None:
        if info.state == "ended":
            self.sessions.pop(info.peer_id, None)
        else:
            self.sessions[info.peer_id] = info

    def _keep_request(self, request: IncomingRequest) -> None:
        self.requests[request.id] = request

    def _drop_request(self, request_id: str) -> None:
        self.requests.pop(request_id, None)

    # actions ----------------------------------------------------------------------------------
    def share_with(self, peer_id: str) -> None:
        self.engine.request_share(peer_id)

    def stop_share(self, peer_id: str) -> None:
        self.engine.stop_share(peer_id)

    def answer(self, request_id: str, accept: bool) -> None:
        self.requests.pop(request_id, None)
        self.engine.answer_request(request_id, accept)


class _Listener:
    """engine.Listener: called on the engine's threads, passed on as signals."""

    def __init__(self, service: DirectShareService):
        self.service = service

    def links_changed(self, links) -> None:
        self.service.links_changed.emit(list(links))

    def peers_changed(self, peers) -> None:
        self.service.peers_changed.emit(list(peers))

    def incoming_request(self, request) -> None:
        self.service.incoming_request.emit(request)

    def request_cancelled(self, request_id: str) -> None:
        self.service.request_cancelled.emit(request_id)

    def session_changed(self, session) -> None:
        self.service.session_changed.emit(session)

    def notice(self, text: str) -> None:
        self.service.notice.emit(text)
