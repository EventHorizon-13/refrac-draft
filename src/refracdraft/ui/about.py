from __future__ import annotations

import shutil
from threading import Event
from time import monotonic

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QVBoxLayout)

from refracdraft.release import PROJECT_URL, RELEASES_URL, app_version, build_time_display
from refracdraft.ui.components import ComponentsDialog
from refracdraft.ui.fluent import apply_detail_dialog_theme, pin_accent, readable_color
from refracdraft.updater import Cancelled, can_install, check_latest, download_and_stage, fetch_release_notes, start_installer
from refracdraft.ui.window_state import remember_dialog


class UpdateWorker(QThread):
    progress = Signal(int, int)
    status = Signal(str)

    def __init__(self, parent, release=None):
        super().__init__(parent)
        self.release = release
        self.cancel = Event()
        self.result = None
        self.error = None
        self.notes = ""

    def run(self):
        try:
            if self.release is None:
                self.result = check_latest()
                if self.result is not None:
                    self.notes = fetch_release_notes(self.result)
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
        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(QApplication.windowIcon().pixmap(48, 48))
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title_box.addWidget(title)
        version_label = QLabel(f"版本 v{app_version()} · Windows x64 便携版")
        version_label.setObjectName("versionLabel")
        version_label.setProperty("role", "secondary")
        title_box.addWidget(version_label)
        header.addLayout(title_box, 1)
        layout.addLayout(header)
        developer = QLabel("开发者：EventHorizon-13")
        developer.setProperty("role", "secondary")
        layout.addWidget(developer)
        build_label = QLabel(f"编译时间 {build_time_display() or '未记录'}")
        build_label.setObjectName("buildTimeLabel")
        build_label.setProperty("role", "secondary")
        layout.addWidget(build_label)
        license_label = QLabel("软件许可：MIT")
        license_label.setProperty("role", "secondary")
        layout.addWidget(license_label)
        copyright_label = QLabel("© 2026 EventHorizon-13")
        copyright_label.setProperty("role", "secondary")
        layout.addWidget(copyright_label)
        links = QHBoxLayout()
        links.setSpacing(14)
        self.components = QLabel()
        self.components.setObjectName("componentsLink")
        self.components.setTextFormat(Qt.TextFormat.RichText)
        self.components.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                                Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.components.linkActivated.connect(lambda _href: self._show_components())
        self.components.setCursor(Qt.CursorShape.PointingHandCursor)
        links.addWidget(self.components)
        self.project_link = QLabel()
        self.project_link.setObjectName("projectLink")
        self.project_link.setTextFormat(Qt.TextFormat.RichText)
        self.project_link.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                                  Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.project_link.setOpenExternalLinks(True)
        self.project_link.setCursor(Qt.CursorShape.PointingHandCursor)
        links.addWidget(self.project_link)
        links.addStretch()
        layout.addLayout(links)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setOpenExternalLinks(True)
        layout.addWidget(self.status)
        self.release_notes = QPlainTextEdit()
        self.release_notes.setObjectName("releaseNotes")
        self.release_notes.setReadOnly(True)
        self.release_notes.setMinimumHeight(130)
        self.release_notes.hide()
        layout.addWidget(self.release_notes)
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
        self.setProperty("detailDialogTheme", True)
        self.apply_theme()
        remember_dialog(self, "about")

    def apply_theme(self):
        palette = apply_detail_dialog_theme(self) or self.palette()
        window = palette.window().color().name()
        ink = palette.windowText().color().name()
        owner = self.parentWidget()
        if self.styleSheet():
            theme = getattr(owner, "_appearance_theme", "paper")
            accent = pin_accent(theme, palette.window().color().lightness() < 128)
            link = readable_color(accent, (window,), 4.5, ink)
        else:
            link = palette.color(palette.ColorRole.Link).name()
        self.components.setText(f'<a style="color:{link}; text-decoration:underline" href="components">组件与许可</a>')
        self.project_link.setText(f'<a style="color:{link}; text-decoration:underline" href="{PROJECT_URL}">项目主页</a>')
        self.release_notes.setPalette(palette)
        self.release_notes.viewport().setPalette(palette)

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
        self.release_notes.hide()
        self.release_notes.clear()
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
        notes = worker.notes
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
            self.release_notes.setPlainText(notes or "未能取得更新日志，请在发布页查看后决定是否更新。")
            self.release_notes.show()
            self.adjustSize()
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
            if window is not None and hasattr(window, "_allow_discard_on_close"):
                window._allow_discard_on_close = True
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
