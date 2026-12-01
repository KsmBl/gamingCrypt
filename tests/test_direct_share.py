"""Settings -> Network -> DirectShare: the engine (DirectShare's own, same protocol as the PC app),
its Qt bridge, and the section - on / off, what's on the cable, a request from the PC."""

import os
import shutil
import socket
import struct
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget

from gamingcrypt.directshare import links, service as ds_service, sharing
from gamingcrypt.directshare.discovery import Peer
from gamingcrypt.directshare.engine import IncomingRequest, SessionInfo
from gamingcrypt.ui import direct_share_page
from gamingcrypt.ui.direct_share_page import DirectShareSection, link_text, session_text

ETH = links.Link("enp3s0", 2, "ethernet", True, "fe80::1")
ETH_WAITING = links.Link("enx0011", 3, "ethernet", True, None)
PC = Peer("pc-id", "desktop", "anna", "fe80::2", "enp3s0", 2, 47821)


@pytest.fixture(autouse=True)
def nothing_running():
    ds_service._running = None
    yield
    ds_service._running = None


class FakeEngine:
    def __init__(self, listener, fail=None):
        self.listener, self.fail = listener, fail
        self.calls = []
        self.discovery = None

    def start(self):
        self.calls.append("start")
        if self.fail:
            raise sharing.ShareError(self.fail)

    def shutdown(self):
        self.calls.append("shutdown")

    def request_share(self, peer_id):
        self.calls.append(("share", peer_id))

    def stop_share(self, peer_id):
        self.calls.append(("stop", peer_id))

    def answer_request(self, request_id, accept):
        self.calls.append(("answer", request_id, accept))


def section_for(qtbot, on=False, allowed=True, fail=None, missing=()):
    config = {"services": {"directshare": on}}
    saved = []
    host = QWidget()
    host.resize(1280, 800)
    qtbot.addWidget(host)
    section = DirectShareSection(
        config, lambda c: saved.append(dict(c["services"])), allowed=allowed,
        create=lambda: ds_service.DirectShareService.create(lambda listener: FakeEngine(listener, fail)),
        missing=lambda: list(missing))
    section.setParent(host)
    host.show()
    section.saved, section.host = saved, host
    return section


def engine_of(section):
    return section.service.engine


def test_off_by_default_nothing_runs(qtbot):
    section = section_for(qtbot)
    assert not section.toggle.isChecked() and section.service is None and ds_service.running() is None


def test_switching_on_starts_it_and_off_stops_it(qtbot):
    section = section_for(qtbot)
    section.toggle.click()
    assert section.saved[-1] == {"directshare": True}
    engine = engine_of(section)
    qtbot.waitUntil(lambda: section.toggle.isEnabled())
    assert engine.calls == ["start"] and ds_service.running() is section.service
    section.toggle.click()
    qtbot.waitUntil(lambda: "shutdown" in engine.calls)
    assert section.saved[-1] == {"directshare": False}
    qtbot.waitUntil(lambda: ds_service.running() is None)


def test_on_again_after_unlocking(qtbot):
    section = section_for(qtbot, on=True)
    assert section.toggle.isChecked()
    qtbot.waitUntil(lambda: engine_of(section).calls == ["start"])


def test_only_the_admins(qtbot):
    section = section_for(qtbot, on=True, allowed=False)
    assert section.isHidden() and section.service is None


def test_missing_tools_switch_it_off(qtbot):
    section = section_for(qtbot, missing=["sshfs"])
    section.toggle.click()
    assert not section.toggle.isChecked() and section.saved[-1] == {"directshare": False}
    assert "sshfs" in section.status.text() and section.service is None


def test_a_failed_start_switches_it_off(qtbot):
    section = section_for(qtbot, fail="DirectShare is already running")
    section.toggle.click()
    qtbot.waitUntil(lambda: not section.toggle.isChecked())
    assert "already running" in section.status.text() and ds_service.running() is None


def started(qtbot):
    section = section_for(qtbot, on=True)
    qtbot.waitUntil(lambda: section.toggle.isEnabled())
    return section


def buttons(section):
    return [b.text() for b in section.findChildren(QPushButton) if b.isVisibleTo(section)]


def test_cable_and_computer_from_the_engines_threads(qtbot):
    import threading

    section = started(qtbot)
    listener = engine_of(section).listener
    thread = threading.Thread(target=lambda: (listener.links_changed([ETH]), listener.peers_changed([PC])))
    thread.start()
    thread.join()
    qtbot.waitUntil(lambda: any("anna@desktop" in t for t in buttons(section)))
    assert "Ethernet (enp3s0): connected" in section.links_label.text()
    share = next(b for b in section.findChildren(QPushButton) if "Share files" in b.text())
    share.click()
    assert ("share", "pc-id") in engine_of(section).calls


def test_a_cable_without_address_offers_set_up(qtbot, monkeypatch):
    monkeypatch.setattr(links, "can_prepare", lambda: True)
    section = started(qtbot)
    engine_of(section).listener.links_changed([ETH_WAITING])
    qtbot.waitUntil(lambda: section.setup_button.isVisibleTo(section))
    assert "waiting for an address" in section.links_label.text()


def test_sharing_shows_where_the_pc_is_and_stops(qtbot):
    section = started(qtbot)
    listener = engine_of(section).listener
    listener.peers_changed([PC])
    listener.session_changed(SessionInfo("pc-id", "anna@desktop", "desktop", "connected",
                                         mountpoint=Path("/home/deck/DirectShare/desktop"), peer_mounted=True))
    qtbot.waitUntil(lambda: "Stop sharing" in buttons(section))
    texts = " ".join(label.text() for label in section.findChildren(direct_share_page.QLabel))
    assert "/home/deck/DirectShare/desktop" in texts and "sees this device's files" in texts
    next(b for b in section.findChildren(QPushButton) if b.text() == "Stop sharing").click()
    assert ("stop", "pc-id") in engine_of(section).calls
    listener.session_changed(SessionInfo("pc-id", "anna@desktop", "desktop", "ended", message="Sharing stopped"))
    qtbot.waitUntil(lambda: "Stop sharing" not in buttons(section))


def request_box(section):
    from gamingcrypt.ui.modal import ConfirmBox

    boxes = [b for b in section.host.findChildren(ConfirmBox) if b.isVisible()]
    return boxes[0] if boxes else None


def test_the_pc_asks_decline_first(qtbot):
    section = started(qtbot)
    engine_of(section).listener.incoming_request(IncomingRequest("r1", "pc-id", "desktop", "anna", "enp3s0", "123 456"))
    qtbot.waitUntil(lambda: request_box(section) is not None)
    box = request_box(section)
    assert "123 456" in box.question.text() and "anna@desktop" in box.question.text()
    assert box.cancel_button.text() == "Decline" and box.cancel_button.hasFocus()
    box.cancel_button.click()
    assert ("answer", "r1", False) in engine_of(section).calls
    qtbot.waitUntil(lambda: request_box(section) is None)


def test_the_pc_asks_accept(qtbot):
    section = started(qtbot)
    engine_of(section).listener.incoming_request(IncomingRequest("r2", "pc-id", "desktop", "anna", "enp3s0", "654 321"))
    qtbot.waitUntil(lambda: request_box(section) is not None)
    request_box(section).action_button.click()
    assert ("answer", "r2", True) in engine_of(section).calls


def test_the_pc_takes_its_request_back(qtbot):
    section = started(qtbot)
    listener = engine_of(section).listener
    listener.incoming_request(IncomingRequest("r3", "pc-id", "desktop", "anna", "enp3s0", "111 222"))
    qtbot.waitUntil(lambda: request_box(section) is not None)
    listener.request_cancelled("r3")
    qtbot.waitUntil(lambda: request_box(section) is None)
    assert "took its request back" in section.status.text()


def test_locking_stops_it():
    engines = []
    service = ds_service.DirectShareService.create(lambda listener: engines.append(FakeEngine(listener)) or engines[-1])
    service.engine.start()
    ds_service.stop_running()
    assert engines[0].calls == ["start", "shutdown"] and ds_service.running() is None
    ds_service.stop_running()  # (nothing running: nothing to do)


def test_texts():
    assert link_text(links.Link("", -1, "usb-c", False, None, "No computer connected")) == \
        "🔌 USB-C: No computer connected"
    assert link_text(links.Link("enp3s0", 2, "ethernet", False, None)) == "🔌 Ethernet (enp3s0): no cable"
    waiting = SessionInfo("x", "anna@desktop", "desktop", "waiting", code="123 456")
    assert "123 456" in session_text(waiting)
    fast = SessionInfo("x", "anna@desktop", "desktop", "connected", mode="direct", mountpoint=Path("/m"))
    assert "fast mode" in session_text(fast) and "/m" in session_text(fast)


def test_switching_on_again_in_the_same_process(tmp_path, monkeypatch):
    """The engine's instance lock (flock) is released on shutdown: off and on again works."""
    import fcntl

    from gamingcrypt.directshare import config

    monkeypatch.setenv("DIRECTSHARE_HOME", str(tmp_path / "ds"))
    lock_path = config.ensure_private_dir(config.data_dir()) / "instance.lock"
    from gamingcrypt.directshare.engine import Engine

    engine = Engine(None)
    engine._lock_file = open(lock_path, "w")
    fcntl.flock(engine._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    engine.shutdown()
    with open(lock_path, "w") as again:
        fcntl.flock(again, fcntl.LOCK_EX | fcntl.LOCK_NB)  # (would raise when still held)


# the engine itself (from DirectShare's own tests) -----------------------------------------------

SFTP_INIT = struct.pack(">IBI", 5, 1, 3)  # length, SSH_FXP_INIT, version 3


def sftp_handshake(port: int, token: str | None) -> bool:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(("::1", port, 0, 0))
        try:
            if token is not None:
                s.sendall(token.encode() + b"\n")
            s.sendall(SFTP_INIT)
            head = s.recv(5, socket.MSG_WAITALL)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return False
        return len(head) == 5 and head[4] == 2  # SSH_FXP_VERSION


def _ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


needs_sftp = pytest.mark.skipif(not sharing.sftp_server() or not _ipv6_loopback(),
                                reason="sftp-server or IPv6 loopback missing")


@pytest.fixture
def direct_server(tmp_path):
    servers = []

    def start(peer_address):
        server = sharing.DirectFileServer(tmp_path)
        server.start("::1", 0, peer_address)
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.stop()


@needs_sftp
def test_fast_mode_right_token_gets_sftp(direct_server):
    server = direct_server("::1")
    assert sftp_handshake(server.port, server.token)


@needs_sftp
def test_fast_mode_wrong_or_missing_token_is_rejected(direct_server):
    server = direct_server("::1")
    assert not sftp_handshake(server.port, "0" * 64)
    assert not sftp_handshake(server.port, None)


@needs_sftp
def test_fast_mode_only_the_peer_may_connect(direct_server):
    server = direct_server("fe80::1")
    assert not sftp_handshake(server.port, server.token)


@needs_sftp
def test_fast_mode_token_split_across_segments(direct_server):
    server = direct_server("::1")
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(5)
        s.connect(("::1", server.port, 0, 0))
        data = server.token.encode() + b"\n"
        s.sendall(data[:10])
        time.sleep(0.2)
        s.sendall(data[10:] + SFTP_INIT)
        assert s.recv(5, socket.MSG_WAITALL)[4:5] == b"\x02"


@pytest.fixture
def sys_tree(tmp_path):
    net = tmp_path / "class/net"
    net.mkdir(parents=True)

    def add(name, driver="e1000e", wireless=False, physical=True):
        dev = net / name
        dev.mkdir()
        (dev / "type").write_text("1\n")
        if physical:
            hw = tmp_path / "devices" / name
            hw.mkdir(parents=True)
            drv = tmp_path / "drivers" / driver
            drv.mkdir(parents=True, exist_ok=True)
            os.symlink(drv, hw / "driver")
            os.symlink(hw, dev / "device")
        if wireless:
            (dev / "wireless").mkdir()

    return net, tmp_path / "bus/thunderbolt/devices", add


def test_cables_ethernet_and_usb_adapters_not_wifi(sys_tree):
    net, _tb, add = sys_tree
    add("enp3s0")
    add("enx001122", driver="r8152")  # a USB-C Ethernet adapter counts as Ethernet
    add("wlp2s0", driver="iwlwifi", wireless=True)
    add("veth0", physical=False)
    add("thunderbolt0", driver="thunderbolt-net")
    assert links.EthernetLinkProvider(net).candidates() == ["enp3s0", "enx001122"]
    assert links.UsbCLinkProvider(net, _tb).candidates() == ["thunderbolt0"]


def test_usbc_port_shown_only_with_a_controller(sys_tree):
    net, tb, _add = sys_tree
    provider = links.UsbCLinkProvider(net, tb)
    assert provider.links() == []
    (tb / "domain0").mkdir(parents=True)
    (placeholder,) = provider.links()
    assert placeholder.kind == "usb-c" and not placeholder.carrier and placeholder.note
    shutil.rmtree(tb)


# a direct cable gets DirectShare's link-local profile by itself ---------------------------------

def discovery_at(monkeypatch, clock):
    from gamingcrypt.directshare import discovery

    started = []
    monkeypatch.setattr(discovery.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(discovery.threading, "Thread",
                        lambda target, args, **_k: type("T", (), {"start": lambda self: started.append(args[0].name)})())
    found = discovery.Discovery.__new__(discovery.Discovery)  # (no socket)
    found._carrier_since, found._prepared = {}, set()
    return found, started


def test_a_cable_without_dhcp_gets_the_profile_after_a_while(monkeypatch):
    clock = [100.0]
    found, started = discovery_at(monkeypatch, clock)
    cable = links.Link("enx0011", 3, "ethernet", True, "fe80::1")
    found._prepare_direct_cables([cable])
    clock[0] += 5
    found._prepare_direct_cables([cable])
    assert started == []  # (a router's DHCP may still answer)
    clock[0] += 4
    found._prepare_direct_cables([cable])
    found._prepare_direct_cables([cable])
    assert started == ["enx0011"]  # once
    found._prepare_direct_cables([links.Link("enx0011", 3, "ethernet", False, None)])  # pulled
    found._prepare_direct_cables([cable])
    clock[0] += 9
    found._prepare_direct_cables([cable])
    assert started == ["enx0011", "enx0011"]  # plugged in again: again


def test_a_network_with_a_router_is_left_alone(monkeypatch):
    clock = [100.0]
    found, started = discovery_at(monkeypatch, clock)
    lan = links.Link("enp3s0", 2, "ethernet", True, "fe80::1", routed=True)
    found._prepare_direct_cables([lan])
    clock[0] += 60
    found._prepare_direct_cables([lan])
    assert started == []


def test_needs_preparing_only_when_another_profile_is_on(monkeypatch):
    monkeypatch.setattr(links, "can_prepare", lambda: True)
    cable = links.Link("enx0011", 3, "ethernet", True, "fe80::1")
    monkeypatch.setattr(links, "active_profile", lambda name: "Wired connection 1")
    assert links.needs_preparing(cable)
    monkeypatch.setattr(links, "active_profile", lambda name: "DirectShare enx0011")
    assert not links.needs_preparing(cable)
    assert not links.needs_preparing(links.Link("enx0011", 3, "ethernet", True, "fe80::1", routed=True))


def test_a_global_address_means_a_router(monkeypatch):
    import json
    import subprocess

    entry = {"ifindex": 3, "flags": ["UP", "LOWER_UP"], "addr_info": [
        {"family": "inet", "scope": "link", "local": "169.254.13.137"},
        {"family": "inet6", "scope": "link", "local": "fe80::1"}]}
    monkeypatch.setattr(links.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps([entry]), ""))
    assert not links._make_link("enx0011", "ethernet").routed  # link-local only: a direct cable
    entry["addr_info"].append({"family": "inet", "scope": "global", "local": "192.168.1.50"})
    assert links._make_link("enx0011", "ethernet").routed
