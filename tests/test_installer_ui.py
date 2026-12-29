"""Installer UI regression against the same dialog used by the Windows helper."""

import os
import time
from pathlib import Path
from threading import Event

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from refracdraft import updater
from refracdraft.ui.installer import InstallerDialog


def until(app, predicate):
    deadline = time.monotonic() + 4
    while not predicate():
        assert time.monotonic() < deadline
        app.processEvents()
        QTest.qWait(10)


@pytest.fixture
def application(tmp_path):
    app = QApplication.instance() or QApplication([])
    prior_format = QSettings.defaultFormat()
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    try:
        yield app
    finally:
        QSettings.setDefaultFormat(prior_format)


def test_update_window_progress_retry_completion_and_launch(application, monkeypatch, tmp_path):
    calls = []
    resume = Event()
    seen_wait = Event()

    def fake_install(pid, target, stage, *, progress, launch):
        assert not launch
        calls.append((pid, target, stage))
        progress("wait", 0, 0, "正在等待旧版退出")
        seen_wait.set()
        assert resume.wait(4)
        progress("prepare", 1, 2, "准备文件 1/2")
        progress("install", 4, 10, "正在写入第 4 个文件")
        progress("verify", 3, 8, "验证文件")
        if len(calls) == 1:
            progress("rollback", 2, 4, "正在恢复旧版")
            raise OSError("模拟安装失败")
        return tmp_path / "recovery"

    signaled = []
    launched = []
    monkeypatch.setattr(updater, "apply_update", fake_install)
    monkeypatch.setattr(updater, "signal_installer_ready", signaled.append, raising=False)
    monkeypatch.setattr(updater, "launch_updated", lambda target, root: launched.append((target, root)),
                        raising=False)
    dlg = InstallerDialog(123, str(tmp_path), "stage", "ready")
    dlg.show()
    dlg.begin()
    try:
        until(application, lambda: seen_wait.is_set() and dlg.phase == "wait")
        assert dlg.isVisible()
        assert dlg.progress.minimum() == dlg.progress.maximum() == 0
        assert not dlg.action.isEnabled()
        assert not dlg.close()
        QTest.keyClick(dlg, Qt.Key.Key_Escape)
        assert dlg.isVisible()
        assert signaled == ["ready"]
        resume.set()
        until(application, lambda: dlg.result_state == "failure")
        assert dlg.action.text() == "重试"
        assert dlg.detail.text() == "模拟安装失败"
        assert not launched
        dlg.action.click()
        until(application, lambda: dlg.result_state == "success")
        assert dlg.progress.value() == dlg.progress.maximum() == 10000
        assert dlg.status_title.text() == "安装完成"
        assert dlg.action.text() == "完成并打开"
        assert signaled == ["ready"]
        dlg.action.click()
        assert launched == [(str(tmp_path), tmp_path / "recovery")]
        assert not dlg.isVisible()
        assert len(calls) == 2
    finally:
        resume.set()
        if dlg.worker is not None:
            until(application, lambda: dlg.worker is None)
        dlg.close()


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_installer_uses_saved_appearance_and_reports_real_units(application, mode, tmp_path):
    settings = QSettings("EventHorizon", "RefracDraft Standard")
    settings.setValue("appearance/mode", mode)
    dlg = InstallerDialog(1, str(tmp_path), "stage")
    assert (dlg.palette().window().color().lightness() < 128) == (mode == "dark")
    dlg._update_progress("install", 25, 100, "第 25 个文件")
    assert dlg.status_title.text() == "正在安装新版"
    assert dlg.progress.value() == 2500
    assert dlg.count.text() == "25 / 100"
    dlg._update_progress("verify", 0, 0, "核对文件")
    assert dlg.progress.maximum() == 0
    assert not dlg.count.text()
    assert "install" in dlg.completed_phases
