"""Windows 11-inspired styling for the Standard editor's Qt widgets."""

from __future__ import annotations

import sys

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF


DIMENSION_COLORS = {
    "a": ("#17669f", "#83c5ff"),
    "b": ("#925713", "#ffc37e"),
    "c": ("#1a7650", "#7fdfaf"),
    "d": ("#8346a1", "#e4a9ff"),
}


def windows_contrast_enabled() -> bool:
    if sys.platform != "win32":
        return False

    from ctypes import POINTER, Structure, WinDLL, byref, sizeof, wintypes

    class HighContrast(Structure):
        _fields_ = [
            ("size", wintypes.UINT), ("flags", wintypes.DWORD), ("scheme", wintypes.LPWSTR),
        ]

    contrast = HighContrast()
    contrast.size = sizeof(contrast)
    query = WinDLL("user32").SystemParametersInfoW
    query.argtypes = wintypes.UINT, wintypes.UINT, POINTER(HighContrast), wintypes.UINT
    query.restype = wintypes.BOOL
    return bool(query(0x0042, contrast.size, byref(contrast), 0) and contrast.flags & 1)


def editor_theme(system: QPalette, *, contrast: bool = False) -> tuple[QPalette, str]:
    if contrast:
        return system, ""

    dark = system.color(QPalette.ColorRole.Window).lightness() < 128
    window, surface, workspace = (
        ("#202020", "#282828", "#181818") if dark else ("#f3f3f3", "#ffffff", "#e9edf1")
    )
    header, alternate = ("#252525", "#2d2d2d") if dark else ("#f8f8f8", "#fafafa")
    text, secondary, muted = ("#f5f5f5", "#c4c4c4", "#a1a1a1") if dark else ("#1b1b1b", "#505050", "#666666")
    stroke, grid = ("#444444", "#393939") if dark else ("#dedede", "#e9e9e9")
    control, control_stroke = ("#323232", "#646464") if dark else ("#fefefe", "#858585")
    hover, pressed = ("#3d3d3d", "#494949") if dark else ("#eaeaea", "#e0e0e0")
    accent, accent_hover, accent_pressed, on_accent = (
        ("#60cdff", "#7ad5ff", "#51b7e3", "#10202a") if dark
        else ("#005fb8", "#0054a5", "#00478a", "#ffffff")
    )
    selection = "#234a61" if dark else "#dcecff"
    palette = QPalette(system)
    for role, color in (
        (QPalette.ColorRole.Window, window),
        (QPalette.ColorRole.WindowText, text),
        (QPalette.ColorRole.Base, surface),
        (QPalette.ColorRole.Dark, workspace),
        (QPalette.ColorRole.AlternateBase, alternate),
        (QPalette.ColorRole.Button, control),
        (QPalette.ColorRole.ButtonText, text),
        (QPalette.ColorRole.Text, text),
        (QPalette.ColorRole.PlaceholderText, muted),
        (QPalette.ColorRole.Mid, control_stroke),
        (QPalette.ColorRole.Highlight, selection),
        (QPalette.ColorRole.HighlightedText, text),
        (QPalette.ColorRole.Accent, accent),
        (QPalette.ColorRole.Link, accent),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(muted))

    dimension_headers = "\n".join(
        f'QLabel[dimension="{letter}"] {{ color: {colors[dark]}; }}'
        for letter, colors in DIMENSION_COLORS.items()
    )
    return palette, f"""
        QMainWindow#standardWindow, QDialog {{
            background: {window}; color: {text};
        }}
        QToolBar {{
            background: {window}; border: 0; border-bottom: 1px solid {stroke};
            padding: 3px 8px; spacing: 2px;
        }}
        QToolBar::separator {{ width: 1px; background: {stroke}; margin: 6px 6px; }}
        QToolBar QToolButton {{
            min-height: 22px; padding: 3px 7px; border: 1px solid transparent;
            border-radius: 4px; color: {text};
        }}
        QToolBar QToolButton:hover {{ background: {hover}; }}
        QToolBar QToolButton:pressed {{ background: {pressed}; }}
        QToolBar QToolButton:checked {{ color: {text}; background: {selection}; }}
        QToolBar QToolButton:focus {{ border-color: {accent}; }}
        QToolBar QToolButton:disabled {{ color: {muted}; }}

        QFrame[panel="true"] {{ background: {surface}; border: 1px solid {stroke}; border-radius: 8px; }}
        QLabel {{ color: {text}; }}
        QLabel[role="heading"] {{ color: {text}; font-weight: 600; }}
        QLabel[role="secondary"] {{ color: {secondary}; }}
        QLabel[role="error"] {{ color: {"#ffb0b0" if dark else "#a4262c"}; }}
        QStatusBar {{ background: {window}; color: {text}; border-top: 1px solid {stroke}; }}
        QStatusBar::item {{ border: 0; }}

        QPushButton {{
            min-height: 20px; padding: 3px 8px; color: {text}; background: {control};
            border: 1px solid {stroke}; border-bottom-color: {control_stroke}; border-radius: 4px;
        }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:pressed, QPushButton:checked {{ background: {pressed}; }}
        QPushButton:focus {{ border: 1px solid {accent}; }}
        QPushButton:disabled {{ color: {muted}; background: {header}; border: 1px solid {stroke}; }}
        QPushButton[primary="true"], QPushButton:default {{
            background: {accent}; color: {on_accent}; border: 1px solid {accent};
        }}
        QPushButton[primary="true"]:hover, QPushButton:default:hover {{ background: {accent_hover}; }}
        QPushButton[primary="true"]:pressed, QPushButton:default:pressed {{ background: {accent_pressed}; }}
        QPushButton[primary="true"]:focus, QPushButton:default:focus {{ border-color: {text}; }}
        QPushButton[primary="true"]:disabled, QPushButton:default:disabled {{
            color: {muted}; background: {header}; border-color: {stroke};
        }}
        QLineEdit, QComboBox, QSpinBox {{
            min-height: 20px; padding: 3px 7px; color: {text}; background: {control};
            border: 1px solid {stroke}; border-bottom-color: {control_stroke}; border-radius: 4px;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {accent}; }}
        QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {muted}; background: {header}; }}
        QLineEdit[cellEditor="true"], QLineEdit[cellEditor="true"]:focus {{
            min-height: 0; padding: 0 4px; border-radius: 0; border: 1px solid {accent}; outline: none;
            background: {selection}; color: {text}; selection-background-color: {accent}; selection-color: {on_accent};
        }}
        QPushButton#boardFaceProfileButton {{ min-height: 0; padding: 1px 4px; margin: 2px 4px; }}
        QPushButton#previewFullWindowButton {{ padding-left: 2px; padding-right: 2px; }}
        QCheckBox {{ color: {text}; }}
        QCheckBox:focus {{ outline: 1px solid {accent}; }}

        QTableWidget#moduleParameterTable {{
            border: 0; background: {surface}; color: {text}; gridline-color: {grid};
            alternate-background-color: {alternate}; selection-background-color: {selection};
            selection-color: {text};
        }}
        QTableWidget#moduleParameterTable::item:selected {{ background: {selection}; color: {text}; border: 0; border-radius: 0; }}
        QTableWidget#moduleParameterTable::item:focus {{ outline: none; }}
        QTableWidget#moduleParameterTable QHeaderView::section {{
            padding: 4px 5px; background: {header}; color: {text}; font-weight: 600;
            border: 0; border-right: 1px solid {grid}; border-bottom: 1px solid {stroke};
        }}
        QTableCornerButton::section {{ background: {header}; border: 0; border-bottom: 1px solid {stroke}; }}
        QListWidget#parameterPresetList {{
            background: {surface}; color: {text}; border: 1px solid {accent};
        }}
        QListWidget#parameterPresetList::item {{ padding: 4px 7px; }}
        QListWidget#parameterPresetList::item:hover {{ background: {hover}; }}
        QListWidget#parameterPresetList::item:selected {{ background: {selection}; color: {text}; }}

        QPlainTextEdit#taskLog {{
            background: {workspace}; color: {text}; border: 1px solid {stroke};
            border-radius: 4px; padding: 4px; selection-background-color: {selection};
            selection-color: {text};
        }}
        QFrame#previewHeader {{ background: {surface}; border: 1px solid {stroke}; border-radius: 4px; }}
        QGraphicsView#drawingPreview {{ background: {workspace}; border: 0; }}
        QScrollBar {{ background: {header}; border: 0; margin: 0; }}
        QScrollBar:vertical {{ width: 12px; }}
        QScrollBar:horizontal {{ height: 12px; }}
        QScrollBar::handle {{ background: {control_stroke}; border: 3px solid {header}; border-radius: 5px; }}
        QScrollBar::handle:vertical {{ min-height: 28px; }}
        QScrollBar::handle:horizontal {{ min-width: 28px; }}
        QScrollBar::handle:hover {{ background: {secondary}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QWidget#cutOutline {{ background: {surface}; color: {text}; }}
        {dimension_headers}
        QScrollArea#cutFields {{ background: {surface}; border: 1px solid {stroke}; border-radius: 4px; }}
        QWidget#cutFieldContents {{ background: {surface}; }}
        QTabBar::tab {{
            background: {header}; color: {secondary}; padding: 5px 12px;
            border: 1px solid transparent; border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ color: {text}; border-bottom-color: {accent}; }}
        QTabBar::tab:focus {{ border-color: {accent}; }}
        QProgressBar {{
            min-height: 15px; border: 1px solid {stroke}; border-radius: 4px;
            background: {alternate}; color: {text}; text-align: center;
        }}
        QProgressBar::chunk {{ background: {selection}; border-radius: 3px; }}
    """


# Standard file and editing symbols in a 16-unit view box.
COMMAND_STROKES = {
    "new": (((8, 2.5), (8, 13.5)), ((2.5, 8), (13.5, 8))),
    "open": (((1.5, 12.5), (1.5, 4), (6, 4), (7.5, 5.5), (13, 5.5), (13, 7)),
             ((1.5, 12.5), (3.7, 7.5), (14.5, 7.5), (12.5, 12.5), (1.5, 12.5))),
    "import": (((8, 2), (8, 9.5)), ((5, 7), (8, 10), (11, 7)),
               ((2.5, 9), (2.5, 13.5), (13.5, 13.5), (13.5, 9))),
    "save": (((2.5, 2.5), (11.5, 2.5), (13.5, 4.5), (13.5, 13.5), (2.5, 13.5), (2.5, 2.5)),
             ((5, 2.5), (5, 6.5), (10.5, 6.5), (10.5, 2.5)), ((5, 13.5), (5, 10), (11, 10), (11, 13.5))),
    "undo": (((5.5, 3), (2, 6.5), (5.5, 10)), ((2, 6.5), (10.5, 6.5), (13, 8), (13.75, 10), (13, 12.75))),
    "redo": (((10.5, 3), (14, 6.5), (10.5, 10)), ((14, 6.5), (5.5, 6.5), (3, 8), (2.25, 10), (3, 12.75))),
}


def command_icon(palette: QPalette, name: str) -> QIcon:
    icon = QIcon()
    for mode, group in ((QIcon.Mode.Normal, QPalette.ColorGroup.Active),
                        (QIcon.Mode.Disabled, QPalette.ColorGroup.Disabled)):
        for scale in (1, 2, 3):
            pixmap = QPixmap(16 * scale, 16 * scale)
            pixmap.setDevicePixelRatio(scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(palette.color(group, QPalette.ColorRole.ButtonText), 1.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for stroke in COMMAND_STROKES[name]:
                painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon
