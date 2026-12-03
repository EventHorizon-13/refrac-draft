from __future__ import annotations

import shutil
from threading import Event
from time import monotonic

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout)

from refracdraft.release import PROJECT_URL, RELEASES_URL, app_version, build_time_display
from refracdraft.ui.components import ComponentsDialog
from refracdraft.updater import Cancelled, can_install, check_latest, download_and_stage, start_installer


class UpdateWorker(QThread):
    progress = Signal(int, int)
    status = Signal(str)

    def __init__(self, parent, release=None):
        super().__init__(parent)
        self.release = release
        self.cancel = Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            if self.release is None:
                self.result = check_latest()
            else:
                self.result = download_and_stage(
                    self.release, self.progress.emit, self.cancel, self.status.emit)
        except Exception as exc:
            self.error = exc


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation)
        self.setWindowTitle("关于")
        self.setMinimumWidth(390)
        self.worker = None
        self.release = None
        self._download_started = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        title = QLabel("模块加工图生成器")
        title.setObjectName("aboutTitle")
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 3)
        title.setFont(font)
        layout.addWidget(title)
        version_label = QLabel(f"版本 v{app_version()} · Windows x64 便携版")
        version_label.setObjectName("versionLabel")
        version_label.setProperty("role", "secondary")
        layout.addWidget(version_label)
        build_label = QLabel(f"编译时间 {build_time_display() or '未记录'}")
        build_label.setObjectName("buildTimeLabel")
        build_label.setProperty("role", "secondary")
        layout.addWidget(build_label)
        links = QHBoxLayout()
        self.components = QPushButton("组件与许可")
        self.components.setObjectName("componentsButton")
        self.components.clicked.connect(self._show_components)
        links.addWidget(self.components)
        project = QPushButton("项目主页")
        project.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PROJECT_URL)))
        links.addWidget(project)
        links.addStretch()
        layout.addLayout(links)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setOpenExternalLinks(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        self.check = QPushButton("检查更新")
        self.check.clicked.connect(self._check_updates)
        actions.addWidget(self.check)
        self.download = QPushButton("下载并更新")
        self.download.setProperty("primary", True)
        self.download.clicked.connect(self._start_download)
        self.download.hide()
        actions.addWidget(self.download)
        self.manual = QPushButton("发布页")
        self.manual.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_URL)))
        actions.addWidget(self.manual)
        actions.addStretch()
        self.close_button = QPushButton("关闭")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

    def _show_components(self):
        dialog = ComponentsDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _start_worker(self, release=None):
        if self.worker is not None:
            return
        self.check.setEnabled(False)
        self.download.setEnabled(False)
        self.close_button.setText("取消" if release else "关闭")
        self.close_button.setEnabled(release is not None)
        self.worker = UpdateWorker(self, release)
        self.worker.progress.connect(self._download_progress)
        self.worker.status.connect(self.status.setText)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _check_updates(self) -> None:
        self.release = None
        self.progress.hide()
        self.download.hide()
        self.status.setText("正在检查更新…")
        self._start_worker()

    def _start_download(self) -> None:
        if self.release is None or self.worker is not None:
            return
        if not can_install():
            QDesktopServices.openUrl(QUrl(self.release.url))
            return
        self._download_started = monotonic()
        self.progress.setValue(0)
        self.progress.show()
        self.status.setText("正在连接 GitHub 下载服务…")
        self._start_worker(self.release)

    def _download_progress(self, received, total):
        self.progress.setValue(received * 100 // max(total, 1))
        seconds = max(monotonic() - self._download_started, 0.1)
        speed = received / seconds / 1024 / 1024
        self.status.setText(
            f"正在下载 {received / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB · {speed:.1f} MB/s")

    def _finished(self):
        worker = self.worker
        self.worker = None
        self.check.setEnabled(True)
        self.download.setEnabled(True)
        self.close_button.setEnabled(True)
        self.close_button.setText("关闭")
        result, error, was_download = worker.result, worker.error, worker.release is not None
        cancelled = worker.cancel.is_set()
        worker.deleteLater()
        if error or cancelled:
            if was_download and result:
                shutil.rmtree(result.parent, ignore_errors=True)
            self.progress.hide()
            self.status.setText("已取消更新" if cancelled or isinstance(error, Cancelled)
                                else f"更新失败：{error}")
            return
        if not was_download:
            self.release = result
            if result is None:
                self.status.setText("已是最新版本")
                return
            self.status.setText(f"发现新版本 v{result.version}（{result.size / 1024 / 1024:.1f} MB）")
            self.download.setText("下载并更新" if can_install() else "下载新版本")
            self.download.show()
            if can_install():
                choice = QMessageBox.question(
                    self, "发现新版本",
                    f"当前 v{app_version()}，可更新到 v{result.version}。下载完成后自动安装并重启。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if choice == QMessageBox.StandardButton.Yes:
                    self._start_download()
            return

        stage = result
        window = self.parentWidget()
        try:
            if hasattr(window, "_project_snapshot") and window._project_snapshot() != window._saved_snapshot:
                choice = QMessageBox.question(
                    self, "更新前保存项目", "当前项目有未保存的修改，是否先保存？",
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Save)
                if choice == QMessageBox.StandardButton.Cancel or (
                    choice == QMessageBox.StandardButton.Save and not window.save_json()):
                    self.status.setText("已取消安装，当前项目保持不变")
                    shutil.rmtree(stage.parent, ignore_errors=True)
                    return
            self.status.setText("正在启动更新程序…")
            start_installer(stage)
        except Exception as exc:
            shutil.rmtree(stage.parent, ignore_errors=True)
            self.progress.hide()
            self.status.setText(f"无法安装更新：{exc}。可从发布页手动下载。")
            return
        self.accept()
        if window is not None:
            window.close()
        QApplication.quit()

    def reject(self):
        if self.worker is not None:
            if self.worker.release is not None:
                self.worker.cancel.set()
                self.close_button.setEnabled(False)
                self.status.setText("正在取消下载…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)
