"""Paper/Soot design tokens for the Standard editor."""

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
    # Paper reference: base #F9F5EE, surface 50, line 200, text-2 700.
    # Soot is a derived dark counterpart; drafting colors stay independent.
    window, surface, workspace = (
        ("#1E1C19", "#2B2925", "#171613") if dark else ("#F9F5EE", "#EFEDE9", "#E5E1DD")
    )
    header, alternate = ("#302E29", "#272521") if dark else ("#E5E1DD", "#F4F1EB")
    text, secondary, muted = (
        ("#F9F5EE", "#C1BDB7", "#A8A49E") if dark else ("#171613", "#5B5853", "#75726C")
    )
    stroke, grid = ("#423F3B", "#423F3B") if dark else ("#D4D0CB", "#D4D0CB")
    control, control_stroke = ("#2B2925", "#75726C") if dark else ("#EFEDE9", "#A8A49E")
    hover, pressed = ("#423F3B", "#5B5853") if dark else ("#E5E1DD", "#D4D0CB")
    accent, accent_hover, accent_pressed, on_accent = (
        ("#F9F5EE", "#E5E1DD", "#C1BDB7", "#171613") if dark
        else ("#171613", "#2B2925", "#423F3B", "#F9F5EE")
    )
    selection = "#423F3B" if dark else "#D4D0CB"
    focus = "#C1BDB7" if dark else "#5B5853"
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
        (QPalette.ColorRole.ToolTipBase, surface),
        (QPalette.ColorRole.ToolTipText, text),
        (QPalette.ColorRole.Highlight, selection),
        (QPalette.ColorRole.HighlightedText, text),
        (QPalette.ColorRole.Accent, focus),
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
            padding: 6px 10px; spacing: 3px;
        }}
        QToolBar::separator {{ width: 1px; background: {stroke}; margin: 6px 6px; }}
        QToolBar QToolButton {{
            min-height: 24px; padding: 4px 8px; border: 1px solid transparent;
            border-radius: 6px; color: {text};
        }}
        QToolBar QToolButton:hover {{ background: {hover}; }}
        QToolBar QToolButton:pressed {{ background: {pressed}; }}
        QToolBar QToolButton:checked {{ color: {text}; background: {selection}; }}
        QToolBar QToolButton:focus {{ border-color: {focus}; }}
        QToolBar QToolButton:disabled {{ color: {muted}; }}

        QFrame[panel="true"] {{ background: {surface}; border: 1px solid {stroke}; border-radius: 8px; }}
        QLabel {{ color: {text}; }}
        QLabel[role="heading"] {{ color: {text}; font-size: 14px; font-weight: 600; }}
        QLabel[role="secondary"] {{ color: {secondary}; }}
        QLabel[role="error"] {{ color: {"#ffb0b0" if dark else "#a4262c"}; }}
        QStatusBar {{ background: {window}; color: {text}; border-top: 1px solid {stroke}; }}
        QStatusBar::item {{ border: 0; }}

        QPushButton {{
            min-height: 22px; padding: 4px 10px; color: {text}; background: {control};
            border: 1px solid {stroke};  border-radius: 6px;
        }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:pressed, QPushButton:checked {{ background: {pressed}; }}
        QPushButton:focus {{ border: 1px solid {focus}; }}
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
            min-height: 22px; padding: 4px 7px; color: {text}; background: {control};
            border: 1px solid {stroke};  border-radius: 6px;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {focus}; }}
        QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {muted}; background: {header}; }}
        QLineEdit[cellEditor="true"], QLineEdit[cellEditor="true"]:focus {{
            min-height: 0; padding: 0 4px; border-radius: 0; border: 1px solid {focus}; outline: none;
            background: {surface}; color: {text}; selection-background-color: {accent}; selection-color: {on_accent};
        }}
        QPushButton#boardFaceProfileButton {{ min-height: 0; padding: 1px 4px; margin: 2px 4px; }}
        QPushButton#previewFullWindowButton {{ padding-left: 2px; padding-right: 2px; }}
        QCheckBox {{ color: {text}; }}
        QCheckBox:focus {{ outline: 1px solid {focus}; }}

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
            background: {surface}; color: {text}; border: 1px solid {focus};
        }}
        QListWidget#parameterPresetList::item {{ padding: 4px 7px; }}
        QListWidget#parameterPresetList::item:hover {{ background: {hover}; }}
        QListWidget#parameterPresetList::item:selected {{ background: {selection}; color: {text}; }}

        QPlainTextEdit#taskLog {{
            background: {workspace}; color: {text}; border: 1px solid {stroke};
            border-radius: 6px; padding: 4px; selection-background-color: {selection};
            selection-color: {text};
        }}
        QWidget#parameterHeader, QFrame#previewHeader {{ background: {surface}; border: 0; border-bottom: 1px solid {stroke}; }}
        QSplitter::handle {{ background: transparent; }}
        QSplitter::handle:hover {{ background: {stroke}; }}
        QMenu {{ background: {surface}; color: {text}; border: 1px solid {stroke}; padding: 4px; }}
        QMenu::item {{ padding: 5px 20px 5px 12px; }}
        QMenu::item:selected {{ background: {selection}; color: {text}; }}
        QMenu::separator {{ height: 1px; background: {stroke}; margin: 4px 8px; }}
        QToolTip {{ background: {surface}; color: {text}; border: 1px solid {stroke}; padding: 4px; }}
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
        QScrollArea#cutFields {{ background: {surface}; border: 1px solid {stroke}; border-radius: 6px; }}
        QWidget#cutFieldContents {{ background: {surface}; }}
        QTabBar::tab {{
            background: {header}; color: {secondary}; padding: 5px 12px;
            border: 1px solid transparent; border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ color: {text}; border-bottom-color: {accent}; }}
        QTabBar::tab:focus {{ border-color: {focus}; }}
        QProgressBar {{
            min-height: 15px; border: 1px solid {stroke}; border-radius: 6px;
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


# Restrained export-format accents; keep the button surfaces neutral.
EXPORT_ICON_COLORS = {
    "dxf": ("#536C83", "#A5BED2"),
    "pdf": ("#9A5147", "#E2A59A"),
    "project": ("#70685D", "#C3B7A6"),
}
_FILE_OUTLINE = ((3.5, 1.75), (9, 1.75), (12.5, 5.25), (12.5, 14.25), (3.5, 14.25), (3.5, 1.75))
_FILE_FOLD = ((9, 1.75), (9, 5.25), (12.5, 5.25))
COMMAND_STROKES.update({
    "dxf": (_FILE_OUTLINE, _FILE_FOLD, ((5.5, 11), (8, 7.5), (10.5, 11), (5.5, 11))),
    "pdf": (_FILE_OUTLINE, _FILE_FOLD, ((5.5, 8), (10.5, 8)), ((5.5, 10.5), (10.5, 10.5))),
    "project": (((2, 4), (6, 4), (7.5, 5.5), (14, 5.5), (14, 13), (2, 13), (2, 4)),
                ((8, 5.5), (8, 9)), ((7, 9), (9, 9))),
})


def command_icon(palette: QPalette, name: str, *, contrast: bool = False) -> QIcon:
    icon = QIcon()
    for mode, group in ((QIcon.Mode.Normal, QPalette.ColorGroup.Active),
                        (QIcon.Mode.Disabled, QPalette.ColorGroup.Disabled)):
        for scale in (1, 2, 3):
            pixmap = QPixmap(16 * scale, 16 * scale)
            pixmap.setDevicePixelRatio(scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = palette.color(group, QPalette.ColorRole.ButtonText)
            if name in EXPORT_ICON_COLORS and mode == QIcon.Mode.Normal and not contrast:
                dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
                color = QColor(EXPORT_ICON_COLORS[name][dark])
            pen = QPen(color, 1.3 if name in EXPORT_ICON_COLORS else 1.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for stroke in COMMAND_STROKES[name]:
                painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon
