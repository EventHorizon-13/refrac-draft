from __future__ import annotations

from math import sin

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from refracdraft.resources import resource_path


class StartupSplash(QWidget):
    """Small animated startup card shown while the main window is being built."""

    WIDTH = 460
    HEIGHT = 224

    def __init__(self, version: str) -> None:
        super().__init__(
            None,
            Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint,
        )
        self._version = version
        self._status = "正在启动"
        self._phase = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self._icon = self._load_icon()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._center_on_screen()

    @staticmethod
    def _load_icon() -> QPixmap:
        for name in ("assets/RefracDraft.ico", "assets/RefracDraft.png", "assets/RefracDraft-standard.webp"):
            path = resource_path(name)
            if not path.is_file():
                continue
            pixmap = QIcon(str(path)).pixmap(96, 96)
            if not pixmap.isNull():
                return pixmap
        return QPixmap()

    def _center_on_screen(self) -> None:
        screen = None
        if hasattr(QGuiApplication, "screenAt"):
            try:
                screen = QGuiApplication.screenAt(QCursor.pos())
            except (AttributeError, TypeError):
                screen = None
        screen = screen or QGuiApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())

    def start(self) -> None:
        self._timer.start()
        self.show()
        self.raise_()

    def set_status(self, text: str) -> None:
        self._status = text
        self.update()

    def finish(self) -> None:
        self._timer.stop()
        self.close()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.045) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor("#3a3d42"), 1.0))
        painter.setBrush(QColor("#1e1f22"))
        painter.drawRoundedRect(card, 12.0, 12.0)

        if not self._icon.isNull():
            icon = self._icon.scaled(
                88,
                88,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(28, 38, icon)

        font = QFont(self.font())
        font.setFamilies(["Microsoft YaHei UI", "Segoe UI", "Noto Sans CJK SC", "sans-serif"])
        font.setPixelSize(21)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#f3f4f6"))
        painter.drawText(134, 58, "模块加工图生成器")

        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Normal)
        painter.setPen(QColor("#9ca3af"))
        painter.drawText(134, 82, f"RefracDraft Standard  v{self._version}")

        dots = "." * (1 + int(self._phase * 6) % 3)
        font.setPixelSize(13)
        painter.setPen(QColor("#d1d5db"))
        painter.drawText(134, 120, f"{self._status}{dots}")

        track = QRectF(28, 184, self.width() - 56, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#303338"))
        painter.drawRoundedRect(track, 2.0, 2.0)
        pulse = 0.5 + 0.5 * sin(self._phase * 6.283185307)
        segment = 84.0 + 54.0 * pulse
        travel = track.width() - segment - 16.0
        x = track.x() + 8.0 + travel * self._phase
        painter.setBrush(QColor("#3b82f6"))
        painter.drawRoundedRect(QRectF(x, track.y(), segment, track.height()), 2.0, 2.0)
        painter.end()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._timer.stop()
        super().closeEvent(event)
