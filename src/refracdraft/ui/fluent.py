"""Pigment themes: neutral Paper/Soot surfaces and selectable accent tokens."""

from __future__ import annotations

import sys

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF

from refracdraft.resources import resource_path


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


# Each colored theme follows the supplied pigment 600/400 accent pair.
# Order: light accent, hover, pressed, selection; dark accent, hover, pressed, selection.
PIGMENT_THEMES = {
    "paper": ("#13110F", "#2B2925", "#423F3B", "#D4D0CB", "#F9F5EE", "#E5E1DD", "#C1BDB7", "#423F3B"),
    "ochre": ("#A65313", "#8D4305", "#6E3100", "#FDE3D2", "#DB8954", "#EDA77B", "#DB8954", "#502100"),
    "gamboge": ("#886603", "#755501", "#5A4001", "#F3E8CD", "#C49932", "#D7B466", "#C49932", "#412C01"),
    "malachite": ("#1A7F63", "#066B52", "#03523F", "#D8EFE4", "#60B394", "#87C9AE", "#60B394", "#023A2C"),
    "prussian": ("#25769B", "#186384", "#0A4B67", "#D8ECF7", "#62AACE", "#87C2E0", "#62AACE", "#02354B"),
    "lapis": ("#586B9F", "#485987", "#35436A", "#E2E8F9", "#8A9FD3", "#A7B8E4", "#8A9FD3", "#242F4D"),
    "mauve": ("#875D81", "#714C6D", "#583954", "#F2E4EE", "#BB90B3", "#D0ACC9", "#BB90B3", "#3F273C"),
    "madder": ("#B03F64", "#963154", "#752140", "#FEE0E5", "#E77795", "#F898AF", "#E77795", "#55132D"),
    "cinnabar": ("#BA3B2C", "#9E2D21", "#7D1D15", "#FFE1DA", "#F17661", "#FE9A86", "#F17661", "#580F0B"),
}
THEME_NAMES = {
    "paper": "Paper / Soot · 中性",
    "ochre": "Ochre · 赭石",
    "gamboge": "Gamboge · 藤黄",
    "malachite": "Malachite · 孔雀石绿",
    "prussian": "Prussian · 普鲁士蓝",
    "lapis": "Lapis · 青金石",
    "mauve": "Mauve · 淡紫",
    "madder": "Madder · 茜草红",
    "cinnabar": "Cinnabar · 朱砂",
}
APPEARANCE_MODES = {"system": "跟随系统", "light": "浅色", "dark": "深色"}


def editor_theme(system: QPalette, *, contrast: bool = False,
                 mode: str = "system", theme: str = "paper") -> tuple[QPalette, str]:
    if contrast:
        return system, ""

    dark = mode == "dark" or (mode not in ("light", "dark") and
                             system.color(QPalette.ColorRole.Window).lightness() < 128)
    window, surface, workspace = (
        ("#13110F", "#1E1C19", "#13110F") if dark else ("#F9F5EE", "#EFEDE9", "#E5E1DD")
    )
    header, alternate = ("#2B2925", "#24211E") if dark else ("#E5E1DD", "#F4F1EB")
    text, secondary, muted = (
        ("#EFEDE9", "#A8A49E", "#8E8A84") if dark else ("#13110F", "#5B5853", "#75726C")
    )
    stroke, grid = ("#423F3B", "#423F3B") if dark else ("#D4D0CB", "#D4D0CB")
    control, control_stroke = ("#1E1C19", "#75726C") if dark else ("#EFEDE9", "#A8A49E")
    hover, pressed = ("#2B2925", "#423F3B") if dark else ("#E5E1DD", "#D4D0CB")
    colors = PIGMENT_THEMES.get(theme, PIGMENT_THEMES["paper"])
    accent, accent_hover, accent_pressed, selection = colors[4:] if dark else colors[:4]
    on_accent = "#13110F" if dark else "#F9F5EE"
    focus = ("#C1BDB7" if dark else "#5B5853") if theme == "paper" else accent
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
        (QPalette.ColorRole.Link, text),
        (QPalette.ColorRole.LinkVisited, secondary),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(muted))

    combo_arrow = resource_path(f"assets/ui/chevron-{'dark' if dark else 'light'}.svg").as_posix()
    combo_arrow_disabled = resource_path(f"assets/ui/chevron-{'dark' if dark else 'light'}-disabled.svg").as_posix()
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
        QLabel[role="error"] {{ color: {text}; font-weight: 600; }}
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
        QPushButton[secondaryAccent="true"]:enabled {{ background: {selection}; color: {text}; }}
        QPushButton[secondaryAccent="true"]:hover {{ border-color: {focus}; }}
        QPushButton[secondaryAccent="true"]:pressed {{ background: {pressed}; }}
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
        QComboBox {{ padding-right: 26px; }}
        QComboBox::drop-down {{
            subcontrol-origin: padding; subcontrol-position: top right;
            width: 25px; border: 0; background: transparent;
        }}
        QComboBox::down-arrow {{ image: url("{combo_arrow}"); width: 12px; height: 12px; }}
        QComboBox::down-arrow:disabled {{ image: url("{combo_arrow_disabled}"); }}
        QComboBox QAbstractItemView {{ background: {surface}; color: {text};
            selection-background-color: {selection}; selection-color: {text}; border: 1px solid {stroke};
            outline: 0; padding: 3px; }}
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
        QScrollArea#cutFields {{ background: {surface}; border: 1px solid {stroke}; border-radius: 6px; }}
        QWidget#cutFieldContents {{ background: {surface}; }}
        QTabBar::tab {{
            background: {header}; color: {secondary}; padding: 5px 12px;
            border: 1px solid transparent; border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ color: {text}; background: {selection}; border-bottom-color: {focus}; }}
        QTabBar::tab:focus {{ border-color: {focus}; }}
        QProgressBar {{
            min-height: 15px; border: 1px solid {stroke}; border-radius: 6px;
            background: {alternate}; color: {text}; text-align: center;
        }}
        QProgressBar::chunk {{ background: {selection}; border: 1px solid {focus}; border-radius: 3px; }}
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
