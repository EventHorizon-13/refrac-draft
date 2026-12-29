"""Standalone, visible installer UI; only the staged process owns this window."""

from __future__ import annotations

import sys

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout,
)

from refracdraft.release import app_version
from refracdraft.resources import resource_path
from refracdraft.ui.fluent import (
    APPEARANCE_MODES, THEME_NAMES, contrast_ratio, editor_theme, pin_accent,
    readable_color, semantic_color, windows_contrast_enabled,
)
from refracdraft.ui.win_appearance import apply_titlebar

WINDOW_TITLE = "模块加工图生成器 · 软件更新"
_PHASES = (
    ("wait", "等待旧版退出"),
    ("prepare", "准备安装文件"),
    ("install", "安装新版"),
    ("verify", "验证安装结果"),
)
_TITLES = {
    "wait": "正在等待旧版退出",
    "prepare": "正在准备安装文件",
    "install": "正在安装新版",
    "verify": "正在验证安装结果",
    "rollback": "更新遇到问题，正在恢复",
}


class InstallWorker(QThread):
    progress = Signal(str, object, object, str)

    def __init__(self, pid, target, stage, ready, parent=None):
        super().__init__(parent)
        self.pid = pid
        self.target = target
        self.stage = stage
        self.ready = ready
        self.recovery_root = None
        self.error = None

    def run(self):
        def emit(phase, completed, total, detail):
            # Acquiring the update lock is a prerequisite to handoff. The caller
            # receives readiness only once the installer owns that lock.
            if phase == "wait" and self.ready:
                signal_installer_ready(self.ready)
                self.ready = None
            self.progress.emit(str(phase), completed, total, str(detail or ""))

        try:
            from refracdraft.updater import apply_update, signal_installer_ready
            self.recovery_root = apply_update(
                self.pid, self.target, self.stage, progress=emit, launch=False,
            )
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class InstallerDialog(QDialog):
    def __init__(self, pid, target, stage, ready=None):
        super().__init__()
        self.pid = pid
        self.target = target
        self.stage = stage
        self.ready = ready
        self.worker = None
        self.recovery_root = None
        self.result_state = "active"
        self.completed_phases = set()
        self.phase = None
        self.setObjectName("installer")
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
                            | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinimizeButtonHint
                            | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowIcon(QIcon(str(resource_path("assets/RefracDraft.ico"))))
        self.setMinimumWidth(488)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(34, 34))
        logo.setFixedSize(36, 36)
        brand.addWidget(logo)
        name = QLabel("RefracDraft   STANDARD")
        name.setObjectName("brand")
        brand.addWidget(name, 1)
        version = QLabel(f"v{app_version()}")
        version.setObjectName("version")
        brand.addWidget(version)
        layout.addLayout(brand)

        self.status_title = QLabel("正在启动更新程序")
        self.status_title.setObjectName("statusTitle")
        self.status_title.setAccessibleName("安装状态")
        layout.addWidget(self.status_title)
        self.tip = QLabel("更新窗口将在主程序退出后继续显示。请等待安装完成。")
        self.tip.setObjectName("tip")
        self.tip.setTextFormat(Qt.TextFormat.PlainText)
        self.tip.setWordWrap(True)
        layout.addWidget(self.tip)

        self.progress = QProgressBar()
        self.progress.setObjectName("installProgress")
        self.progress.setAccessibleName("安装进度")
        self.progress.setFixedHeight(7)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)

        counters = QHBoxLayout()
        self.detail = QLabel("正在连接安装程序…")
        self.detail.setObjectName("detail")
        self.detail.setAccessibleName("安装详情")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        counters.addWidget(self.detail, 1)
        self.count = QLabel("")
        self.count.setObjectName("count")
        self.count.setAccessibleName("已处理项目数")
        self.count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        counters.addWidget(self.count, 0)
        layout.addLayout(counters)

        self.steps = QFrame()
        self.steps.setObjectName("steps")
        steps_layout = QHBoxLayout(self.steps)
        steps_layout.setContentsMargins(10, 12, 10, 12)
        steps_layout.setSpacing(7)
        self.phase_labels = {}
        for phase, title in _PHASES:
            box = QVBoxLayout()
            box.setSpacing(5)
            icon = QLabel("—")
            icon.setObjectName("stepMark")
            title_label = QLabel(title)
            title_label.setObjectName("stepTitle")
            for label in (icon, title_label):
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                box.addWidget(label)
            self.phase_labels[phase] = (icon, title_label)
            steps_layout.addLayout(box, 1)
        layout.addWidget(self.steps)

        footer = QHBoxLayout()
        self.secondary = QPushButton("关闭")
        self.secondary.setObjectName("secondary")
        self.secondary.setEnabled(False)
        self.secondary.clicked.connect(self.reject)
        self.action = QPushButton("请稍候")
        self.action.setObjectName("primary")
        self.action.setEnabled(False)
        self.action.clicked.connect(self._action_clicked)
        self.action.setMinimumWidth(116)
        self.secondary.setMinimumWidth(74)
        footer.addStretch()
        footer.addWidget(self.secondary)
        footer.addWidget(self.action)
        layout.addLayout(footer)

        self._theme()
        self._refresh_steps()
        # A minimum size, not a fixed-size crop. Text wrapping, font scaling
        # and accessibility defaults can grow this window as needed.
        self.resize(self.sizeHint())

    def _theme(self):
        app = QApplication.instance()
        settings = QSettings("EventHorizon", "RefracDraft Standard")
        mode = settings.value("appearance/mode", "system", type=str)
        theme = settings.value("appearance/theme", "paper", type=str)
        mode = mode if mode in APPEARANCE_MODES else "system"
        theme = theme if theme in THEME_NAMES else "paper"
        self.contrast = windows_contrast_enabled()
        palette, _ = editor_theme(app.palette(), mode=mode, theme=theme, contrast=self.contrast)
        self.setPalette(palette)
        fg = palette.windowText().color().name()
        bg = palette.window().color().name()
        dark = palette.window().color().lightness() < 128
        base = palette.base().color().name()
        def blend(a, b, k):
            ca, cb = QColor(a), QColor(b)
            return QColor(*(round(x + (y - x) * k) for x, y in zip(
                ca.getRgb()[:3], cb.getRgb()[:3]))).name()
        muted = readable_color(blend(bg, fg, 0.58), (bg, base), 4.5, fg)
        stroke = blend(bg, fg, 0.16 if dark else 0.12)
        accent = readable_color(pin_accent(theme, dark), (bg, base), 3.0, fg)
        active_fg = readable_color(accent, (bg, base), 4.5, fg)
        self.active_ink = active_fg
        self.muted_ink = muted
        self.done_ink = readable_color(semantic_color("success", dark), (bg, base), 4.5, fg)
        self.error_ink = readable_color(semantic_color("danger", dark), (bg, base), 4.5, fg)
        if self.contrast:
            self.active_ink = self.muted_ink = self.done_ink = self.error_ink = fg
            self.setStyleSheet("")
            return
        on_accent = max(("#FFFFFF", "#101010"), key=lambda c: contrast_ratio(accent, c))
        hover = blend(accent, fg, 0.08)
        if contrast_ratio(on_accent, hover) < 4.5:
            hover = accent
        button = readable_color(accent, (on_accent,), 4.5,
                                "#101010" if on_accent == "#FFFFFF" else "#FFFFFF")
        self.setStyleSheet(f"""
            QDialog#installer {{ background: {bg}; color: {fg}; }}
            QLabel {{ color: {fg}; border: none; background: transparent; }}
            QLabel#brand {{ font-size: 12px; font-weight: 600; }}
            QLabel#version, QLabel#tip, QLabel#detail, QLabel#count {{ color: {muted}; }}
            QLabel#statusTitle {{ font-size: 19px; font-weight: 600; }}
            QLabel#stepMark {{ font-size: 15px; font-weight: 600; }}
            QLabel#stepTitle {{ font-size: 12px; }}
            QFrame#steps {{ border: 1px solid {stroke}; border-radius: 8px; background: {base}; }}
            QProgressBar {{ border: none; border-radius: 3px; background: {stroke}; }}
            QProgressBar::chunk {{ border-radius: 3px; background: {accent}; }}
            QPushButton {{ padding: 7px 13px; border: 1px solid {stroke};
                           border-radius: 6px; color: {fg}; background: {base}; }}
            QPushButton:focus {{ border: 2px solid {active_fg}; padding: 6px 12px; }}
            QPushButton#primary {{ color: {on_accent}; background: {button}; border-color: {button}; }}
            QPushButton#primary:hover {{ background: {hover}; }}
            QPushButton:disabled, QPushButton#primary:disabled {{ color: {muted}; background: {base}; border-color: {stroke}; }}
        """)

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            apply_titlebar(int(self.winId()), self.palette(), contrast=self.contrast)

    def begin(self):
        self.result_state = "active"
        self.phase = None
        self.completed_phases.clear()
        self.status_title.setText("正在启动更新程序")
        self.tip.setText("更新窗口将在主程序退出后继续显示。请等待安装完成。")
        self.detail.setText("正在连接安装程序…")
        self.detail.setToolTip("")
        self.count.clear()
        self.progress.setRange(0, 0)
        self.action.setText("请稍候")
        self.action.setEnabled(False)
        self.secondary.setEnabled(False)
        self._set_state_ink(self.status_title, None)
        self._refresh_steps()
        self.worker = InstallWorker(self.pid, self.target, self.stage, self.ready, self)
        # Readiness is a one-time handoff; retry must not signal the caller again.
        self.ready = None
        self.worker.progress.connect(self._update_progress)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _set_state_ink(self, label, ink):
        label.setStyleSheet(f"color: {ink};" if ink and not self.contrast else "")

    def _refresh_steps(self):
        for phase, (mark, name) in self.phase_labels.items():
            if self.result_state == "success" or phase in self.completed_phases:
                text, ink = "✓", self.done_ink
            elif phase == self.phase:
                text, ink = "●", self.active_ink
            else:
                text, ink = "—", self.muted_ink
            mark.setText(text)
            self._set_state_ink(mark, ink)
            self._set_state_ink(name, ink)

    def _update_progress(self, phase, completed, total, detail):
        if phase != self.phase:
            if self.phase in self.phase_labels and phase not in ("rollback", self.phase):
                self.completed_phases.add(self.phase)
            if phase == "rollback":
                self.completed_phases.clear()
            self.phase = phase
            self._refresh_steps()
        self.status_title.setText(_TITLES.get(phase, "正在更新"))
        self._set_state_ink(self.status_title, self.error_ink if phase == "rollback" else None)
        if detail:
            # The backend controls factual status. Keep long paths/tool errors
            # readable without letting a filename unexpectedly resize the window.
            fm = self.detail.fontMetrics()
            self.detail.setText(fm.elidedText(detail, Qt.TextElideMode.ElideMiddle, 285))
            self.detail.setToolTip(detail)
        else:
            self.detail.clear()
            self.detail.setToolTip("")
        if total and total > 0:
            completed = max(0, min(completed, total))
            # Delegate very large counts to an integer-safe display range.
            self.progress.setRange(0, 10000)
            self.progress.setValue(int(10000 * completed / total))
            self.count.setText(f"{completed:,} / {total:,}")
        else:
            self.progress.setRange(0, 0)
            self.count.clear()

    def _finished(self):
        worker = self.worker
        self.worker = None
        error = worker.error
        self.recovery_root = worker.recovery_root
        worker.deleteLater()
        self.secondary.setEnabled(True)
        self.action.setEnabled(True)
        self.progress.setRange(0, 10000)
        self.count.clear()
        if error:
            self.result_state = "failure"
            self.progress.setValue(0)
            self.status_title.setText("更新未完成")
            self._set_state_ink(self.status_title, self.error_ink)
            self.tip.setText("请重试。若问题仍存在，请保留更新文件并记录以下错误信息。")
            self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.detail.setText(error if len(error) <= 285 else error[:282] + "…")
            self.detail.setToolTip(error)
            self.action.setText("重试")
        else:
            self.result_state = "success"
            self.progress.setValue(10000)
            self.status_title.setText("安装完成")
            self._set_state_ink(self.status_title, self.done_ink)
            self.tip.setText("新版已安装并通过验证，可以安全打开软件。")
            self.detail.setText(f"RefracDraft Standard v{app_version()} 已就绪")
            self.detail.setToolTip("")
            self.action.setText("完成并打开")
        self._refresh_steps()
        self.action.setDefault(True)
        self.action.setFocus(Qt.FocusReason.OtherFocusReason)

    def _action_clicked(self):
        if self.result_state == "failure":
            self.begin()
        elif self.result_state == "success":
            try:
                from refracdraft.updater import launch_updated
                launch_updated(self.target, self.recovery_root)
            except Exception as exc:
                self.status_title.setText("安装完成，打开软件失败")
                self._set_state_ink(self.status_title, self.error_ink)
                self.tip.setText("新版已安装完成，可重试打开，也可从原来的快捷方式启动。")
                self.detail.setText(str(exc))
                self.detail.setToolTip(str(exc))
                return
            self.accept()

    def reject(self):
        if self.result_state == "active":
            return
        super().reject()

    def closeEvent(self, event):
        if self.result_state == "active":
            # The minimize button stays enabled; closing during replacement is
            # deliberately prevented even when the user presses Esc or Alt+F4.
            event.ignore()
            return
        super().closeEvent(event)


def run_installer(pid: int, target: str, stage: str | None, *, ready: str | None = None) -> int:
    """Run independently of the old main application, until acknowledged."""
    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("EventHorizon")
    app.setApplicationName("RefracDraft Standard")
    app.setWindowIcon(QIcon(str(resource_path("assets/RefracDraft.ico"))))
    bundled_font = resource_path("assets/fonts/SourceHanSansSC-Regular.otf")
    family = []
    if bundled_font.is_file():
        family = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(bundled_font)))
    families = (["Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"]
                if sys.platform == "win32" else []) + family
    if families:
        font = QFont(app.font())
        font.setFamilies(families)
        app.setFont(font)
    dialog = InstallerDialog(pid, target, stage, ready)
    dialog.show()
    QTimer.singleShot(0, dialog.begin)
    dialog.exec()
    return 0 if dialog.result_state == "success" else 1
