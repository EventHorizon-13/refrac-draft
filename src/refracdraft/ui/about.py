from __future__ import annotations

import shutil
from threading import Event
from time import monotonic

from PySide6.QtCore import QEvent, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QLayout,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout)

from refracdraft.release import PROJECT_URL, RELEASES_URL, app_version, build_time_display
from refracdraft.ui.components import ComponentsDialog
from refracdraft.ui.fluent import apply_detail_dialog_theme, pin_accent, readable_color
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
        self.worker = None
        self.release = None
        self._download_started = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        title = QLabel("模块加工图生成器")
        title.setObjectName("aboutTitle")
        font = title.font()
        font.setWeight(QFont.Weight.DemiBold)
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(14.0, font.pointSizeF() + 3.0))
        else:
            font.setPixelSize(max(19, font.pixelSize() + 4))
        title.setFont(font)
        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title_box.addWidget(title)
        version_label = QLabel(f"版本 {app_version()} · Windows x64 便携版")
        version_label.setObjectName("versionLabel")
        version_label.setProperty("role", "secondary")
        title_box.addWidget(version_label)
        icon = QLabel()
        icon.setObjectName("aboutIcon")
        icon.setPixmap(QApplication.windowIcon().pixmap(64, 64))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(64, 64)
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(title_box, 1)
        layout.addLayout(header)

        description = QLabel("基于 Python 的参数化陶瓷纤维模块加工图生成器，采用 MIT 许可证发布。")
        description.setObjectName("aboutDescription")
        description.setWordWrap(True)
        description.setProperty("role", "secondary")
        layout.addWidget(description)

        self.info_panel = QFrame()
        self.info_panel.setObjectName("aboutInfoPanel")
        panel_layout = QVBoxLayout(self.info_panel)
        panel_layout.setContentsMargins(1, 1, 1, 1)
        panel_layout.setSpacing(0)
        self.info_separators = []

        def add_separator():
            line = QFrame()
            line.setObjectName("aboutInfoSeparator")
            line.setFrameShape(QFrame.Shape.NoFrame)
            line.setFixedHeight(1)
            self.info_separators.append(line)
            separator_row = QHBoxLayout()
            separator_row.setContentsMargins(11, 0, 11, 0)
            separator_row.addWidget(line)
            panel_layout.addLayout(separator_row)

        def add_info_row(caption, value):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.setContentsMargins(11, 8, 11, 8)
            label = QLabel(caption)
            label.setProperty("role", "secondary")
            row.addWidget(label)
            row.addStretch(1)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(value)
            panel_layout.addLayout(row)

        self.contributor_link = QLabel()
        self.contributor_link.setObjectName("contributorLink")
        self.contributor_link.setTextFormat(Qt.TextFormat.RichText)
        self.contributor_link.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse |
                                                       Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.contributor_link.setOpenExternalLinks(True)
        self.contributor_link.setCursor(Qt.CursorShape.PointingHandCursor)
        add_info_row("主要贡献", self.contributor_link)
        add_separator()
        build_label = QLabel(build_time_display() or "未记录")
        build_label.setObjectName("buildTimeLabel")
        add_info_row("编译时间", build_label)
        add_separator()

        self.components = QPushButton("组件与许可")
        self.components.setObjectName("componentsLink")
        self.components.setAccessibleName("组件与许可")
        self.components.setAutoDefault(False)
        self.components.setDefault(False)
        self.components.setCursor(Qt.CursorShape.PointingHandCursor)
        self.components.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.components.setMinimumHeight(38)
        self.components.clicked.connect(lambda _checked=False: self._show_components())
        self.components_arrow = QLabel("›", self.components)
        self.components_arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.components_arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        arrow_layout = QHBoxLayout(self.components)
        arrow_layout.setContentsMargins(11, 0, 11, 0)
        arrow_layout.addStretch(1)
        arrow_layout.addWidget(self.components_arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        panel_layout.addWidget(self.components)
        layout.addWidget(self.info_panel)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setOpenExternalLinks(True)
        self.status.hide()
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
        self.project_link = QPushButton("项目主页")
        self.project_link.setObjectName("projectLink")
        self.project_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PROJECT_URL)))
        actions.addWidget(self.project_link)
        actions.addStretch()
        self.close_button = QPushButton("关闭")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self.setProperty("detailDialogTheme", True)
        self.apply_theme()
        self.setFixedWidth(460)
        self._auto_height_ready = True
        self._fit_height()

    def _fit_height(self):
        layout = self.layout()
        layout.activate()
        height = layout.totalHeightForWidth(self.width())
        if height < 0:
            height = layout.sizeHint().height()
        height = max(height, layout.minimumSize().height())
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and getattr(self, "_auto_height_ready", False):
            self._fit_height()
        return handled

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
        bg, fg = QColor(window), QColor(ink)

        def blend(amount):
            return QColor(*(round(a + (b - a) * amount)
                            for a, b in zip(bg.getRgb()[:3], fg.getRgb()[:3]))).name()

        # Respect system high contrast instead of using a subtle card color.
        if self.styleSheet():
            card = blend(0.045 if bg.lightness() < 128 else 0.025)
            stroke = blend(0.10)
        else:
            card = palette.base().color().name()
            stroke = palette.mid().color().name()
        self.info_panel.setStyleSheet(
            f"QFrame#aboutInfoPanel {{ background: {card}; border: 1px solid {stroke}; border-radius: 8px; }}")
        for line in self.info_separators:
            line.setStyleSheet(f"QFrame#aboutInfoSeparator {{ background: {stroke}; border: 0; }}")
        hover = blend(0.10) if self.styleSheet() else palette.highlight().color().name()
        pressed = blend(0.16) if self.styleSheet() else hover
        hover_ink = ink if self.styleSheet() else palette.highlightedText().color().name()
        focus = palette.color(palette.ColorRole.Highlight).name()
        self.components.setStyleSheet(
            f"QPushButton#componentsLink {{ text-align: left; padding: 0 32px 0 10px;"
            f" min-height: 36px; background: transparent; color: {ink}; border: 1px solid transparent;"
            " border-radius: 0; border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; }"
            f"QPushButton#componentsLink:hover {{ background: {hover}; color: {hover_ink}; }}"
            f"QPushButton#componentsLink:pressed {{ background: {pressed}; color: {hover_ink}; }}"
            f"QPushButton#componentsLink:focus {{ border-color: {focus}; }}")
        self.components_arrow.setStyleSheet(
            f"QLabel {{ color: {ink}; background: transparent; border: 0; font-size: 18px; }}")
        self.contributor_link.setText(f'<a style="color:{link}; text-decoration:none" href="https://github.com/EventHorizon-13">EventHorizon-13</a>')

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
        self.status.show()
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
            self.status.setText(f'发现新版本 v{result.version}（{result.size / 1024 / 1024:.1f} MB） · <a href="{RELEASES_URL}/tag/{result.tag}">版本发布页</a>')
            self.download.setText("下载并更新" if can_install() else "下载新版本")
            self.download.show()
            self._fit_height()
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
            self.status.setText("正在打开独立安装窗口… 主程序将在安装窗口确认后退出")
            self.check.setEnabled(False)
            self.download.setEnabled(False)
            QApplication.processEvents()
            start_installer(stage)
            if window is not None and hasattr(window, "_allow_discard_on_close"):
                window._allow_discard_on_close = True
        except Exception as exc:
            # A helper may already be active. Do not erase its runtime.
            self.check.setEnabled(True)
            self.download.setEnabled(True)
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
