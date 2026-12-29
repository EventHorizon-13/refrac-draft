"""Verify launcher IPC and the single Qt source startup surface."""

import ctypes
import os
import sys

import pytest

from refracdraft.ui import splash


class Function:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


def test_frozen_card_posts_actual_milestones_and_signals_ready_once(monkeypatch):
    class Kernel:
        OpenEventW = Function(404)
        SetEvent = Function(1)
        CloseHandle = Function(1)

    class User:
        PostMessageW = Function(1)

    kernel, user = Kernel(), User()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: kernel if name == "kernel32" else user,
                        raising=False)
    monkeypatch.setenv("REFRACDRAFT_READY_EVENT", "Local\\Ready")
    monkeypatch.setenv("REFRACDRAFT_SPLASH_HWND", "12345")
    card = splash.startup_card(None)
    assert "REFRACDRAFT_READY_EVENT" not in os.environ
    assert "REFRACDRAFT_SPLASH_HWND" not in os.environ
    assert kernel.OpenEventW.calls == [(2, False, "Local\\Ready")]
    for phase in (0, 1, 1, 2, 4, 3, 5, 6):
        card.phase(phase)
    assert user.PostMessageW.calls == [(12345, 0x8164, n, 0) for n in (1, 2, 4, 5)]
    card()
    card()
    card.phase(5)
    assert kernel.SetEvent.calls == [(404,)]
    assert kernel.CloseHandle.calls == [(404,)]


def test_direct_frozen_launch_without_event_does_not_create_window(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("REFRACDRAFT_READY_EVENT", raising=False)
    monkeypatch.setenv("REFRACDRAFT_SPLASH_HWND", "123")
    card = splash.startup_card(None)
    card.phase(3)
    card()
    assert "REFRACDRAFT_SPLASH_HWND" not in os.environ


def test_legacy_launcher_has_ready_event_but_no_hwnd(monkeypatch):
    class Kernel:
        OpenEventW = Function(91)
        SetEvent = Function(1)
        CloseHandle = Function(1)

    kernel = Kernel()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("REFRACDRAFT_SPLASH_HWND", raising=False)
    monkeypatch.setenv("REFRACDRAFT_READY_EVENT", "Local\\LegacyReady")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kw: kernel, raising=False)
    card = splash.startup_card(None)
    card.phase(4)
    card()
    assert kernel.SetEvent.calls == [(91,)]
    assert kernel.CloseHandle.calls == [(91,)]


def test_source_card_changes_stage_and_bar_without_replacing_window(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QSplashScreen

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    app = QApplication.instance() or QApplication([])
    previous = {id(w) for w in app.topLevelWidgets() if isinstance(w, QSplashScreen)}
    card = splash.startup_card(app)
    assert isinstance(card, QSplashScreen)
    assert card.isVisible()
    hwnd = int(card.winId())
    original_geometry = card.geometry()
    try:
        card.phase(1)
        QTest.qWait(150)
        shot1 = card.grab().toImage()
        card.phase(4)
        QTest.qWait(180)
        shot2 = card.grab().toImage()
        assert shot1.copy(42, 176, 330, 25) != shot2.copy(42, 176, 330, 25)
        assert shot1.copy(28, 163, 424, 3) != shot2.copy(28, 163, 424, 3)
        assert shot1.copy(28, 80, 280, 70) == shot2.copy(28, 80, 280, 70)
        assert card.geometry() == original_geometry
        assert int(card.winId()) == hwnd
        assert {id(w) for w in app.topLevelWidgets() if isinstance(w, QSplashScreen)} == previous | {id(card)}
        card()
        card.phase(5)
        assert not card.isVisible()
    finally:
        card()
