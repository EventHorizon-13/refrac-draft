"""Appearance themes: original Fluent and Pigment Paper/Soot palettes."""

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


# Complete 50–950 ramps transcribed from the supplied Pigment reference.
PIGMENT_STEPS = (50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950)
PIGMENT_RAMPS = {
    "ochre": ("#FFF2E9", "#FDE3D2", "#F7C7AA", "#EDA77B", "#DB8954", "#C16C32", "#A65313", "#8D4305", "#6E3100", "#502100", "#341301"),
    "gamboge": ("#FAF4E6", "#F3E8CD", "#E7D09E", "#D7B466", "#C49932", "#A97E08", "#886603", "#755501", "#5A4001", "#412C01", "#2A1B01"),
    "malachite": ("#ECF8F2", "#D8EFE4", "#B3DECB", "#87C9AE", "#60B394", "#3C997A", "#1A7F63", "#066B52", "#03523F", "#023A2C", "#00251B"),
    "prussian": ("#ECF6FC", "#D8ECF7", "#B3D9ED", "#87C2E0", "#62AACE", "#418FB5", "#25769B", "#186384", "#0A4B67", "#02354B", "#012131"),
    "lapis": ("#F1F4FD", "#E2E8F9", "#C6D2F1", "#A7B8E4", "#8A9FD3", "#6F84B9", "#586B9F", "#485987", "#35436A", "#242F4D", "#151D32"),
    "mauve": ("#F9F2F7", "#F2E4EE", "#E3CADE", "#D0ACC9", "#BB90B3", "#A1759A", "#875D81", "#714C6D", "#583954", "#3F273C", "#281726"),
    "madder": ("#FEF1F3", "#FEE0E5", "#FEBFCB", "#F898AF", "#E77795", "#CC597B", "#B03F64", "#963154", "#752140", "#55132D", "#380A1C"),
    "cinnabar": ("#FEF1EE", "#FFE1DA", "#FEC2B5", "#FE9A86", "#F17661", "#D65743", "#BA3B2C", "#9E2D21", "#7D1D15", "#580F0B", "#3D0705"),
}
PIGMENT_RAMPS = {name: dict(zip(PIGMENT_STEPS, colors, strict=True))
                 for name, colors in PIGMENT_RAMPS.items()}


def _mix(base: str, pigment: str, amount: float) -> str:
    """Tint a neutral surface without compromising engineering readability."""
    a, b = QColor(base), QColor(pigment)
    channels = [round(x + (y - x) * amount) for x, y in
                zip(a.getRgb()[:3], b.getRgb()[:3], strict=True)]
    return QColor(*channels).name()


def pigment_surfaces(theme: str, dark: bool) -> dict[str, str]:
    """Neutral large surfaces; small structural regions carry subtle pigment."""
    ramp = PIGMENT_RAMPS[theme]
    if dark:
        return {
            "window": _mix("#13110F", ramp[950], 0.05),
            "surface": "#1E1C19", "workspace": "#13110F",
            "header": _mix("#2B2925", ramp[700], 0.12),
            "alternate": "#24211E",
            "stroke": _mix("#423F3B", ramp[800], 0.12),
            "grid": _mix("#423F3B", ramp[800], 0.08),
            "control": "#1E1C19",
            "control_stroke": _mix("#75726C", ramp[500], 0.10),
            "hover": _mix("#2B2925", ramp[800], 0.10),
            "pressed": _mix("#423F3B", ramp[700], 0.12),
        }
    return {
        "window": _mix("#F9F5EE", ramp[200], 0.05),
        "surface": "#EFEDE9", "workspace": "#E5E1DD",
        "header": _mix("#E5E1DD", ramp[300], 0.12),
        "alternate": "#F4F1EB",
        "stroke": _mix("#D4D0CB", ramp[400], 0.12),
        "grid": _mix("#D4D0CB", ramp[300], 0.08),
        "control": "#EFEDE9",
        "control_stroke": _mix("#A8A49E", ramp[500], 0.10),
        "hover": _mix("#E5E1DD", ramp[200], 0.10),
        "pressed": _mix("#D4D0CB", ramp[300], 0.12),
    }


def contrast_ratio(a, b):
    def lum(color):
        rgb = QColor(color).getRgb()[:3]
        channels = [v / 255 for v in rgb]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        return sum(v * k for v, k in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))
    lo, hi = sorted((lum(a), lum(b)))
    return (hi + 0.05) / (lo + 0.05)


def readable_color(color, backgrounds, minimum, toward):
    if all(contrast_ratio(color, bg) >= minimum for bg in backgrounds):
        return color
    for step in range(1, 101):
        candidate = _mix(color, toward, step / 100)
        if all(contrast_ratio(candidate, bg) >= minimum for bg in backgrounds):
            return candidate
    return toward


def theme_accent(theme, dark):
    return THEME_ACCENTS.get(theme, THEME_ACCENTS["paper"])[4 if dark else 0]


def pin_accent(theme, dark):
    """Use Fluent blue for achromatic accents so pin state is distinguishable."""
    accent = theme_accent(theme, dark)
    # Paper's warm near-black is technically chromatic in HSV.
    # Explicitly treat Paper (and any future near-neutral accent) as neutral.
    if theme == "paper" or theme not in THEME_ACCENTS or QColor(accent).hsvSaturation() <= 24:
        return theme_accent("fluent", dark)
    return accent


def checkbox_colors(palette: QPalette, theme: str) -> tuple[str, str]:
    """Shared checkbox fill and mark for item delegates and standard widgets."""
    active = QPalette.ColorGroup.Active
    dark = palette.color(active, QPalette.ColorRole.Window).lightness() < 128
    backgrounds = tuple(palette.color(active, role).name() for role in (
        QPalette.ColorRole.Window, QPalette.ColorRole.Base,
        QPalette.ColorRole.AlternateBase, QPalette.ColorRole.Highlight,
    ))
    fill = readable_color(pin_accent(theme, dark), backgrounds, 3.0,
                          "#FFFFFF" if dark else "#000000")
    ink = max(("#FFFFFF", "#000000"), key=lambda color: contrast_ratio(color, fill))
    return fill, ink


def semantic_color(role: str, dark: bool) -> str:
    pigment = {"danger": "cinnabar", "warning": "gamboge", "success": "malachite",
               "info": "prussian", "focus": "lapis", "tag": "mauve", "badge": "madder",
               "primary": "ochre"}[role]
    return PIGMENT_RAMPS[pigment][400 if dark else 600]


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
FLUENT_ACCENTS = ("#005fb8", "#0054a5", "#00478a", "#dcecff", "#60cdff", "#7ad5ff", "#51b7e3", "#234a61")
THEME_ACCENTS = {**PIGMENT_THEMES, "fluent": FLUENT_ACCENTS}
THEME_NAMES = {
    "fluent": "Fluent · 经典",
    "paper": "Paper · 中性",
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
    fluent = theme == "fluent"
    if fluent:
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
        focus = accent
    else:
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
        if theme in PIGMENT_RAMPS:
            surfaces = pigment_surfaces(theme, dark)
            window, surface, workspace = (surfaces[key] for key in ("window", "surface", "workspace"))
            header, alternate = (surfaces[key] for key in ("header", "alternate"))
            stroke, grid = (surfaces[key] for key in ("stroke", "grid"))
            control, control_stroke = (surfaces[key] for key in ("control", "control_stroke"))
            hover, pressed = (surfaces[key] for key in ("hover", "pressed"))
    # Preserve pigment hue whenever possible; use neutral high-contrast ink.
    toward = "#EFEDE9" if dark else "#13110F"
    focus = readable_color(focus, (window, surface, control), 3.0, toward)
    muted = readable_color(muted, (window, surface, workspace, header, alternate, control), 4.5, toward)
    secondary = readable_color(secondary, (window, surface, workspace, header, alternate, control), 4.5, toward)
    # All normal, hover and pressed button fills must retain readable ink.
    if min(contrast_ratio(on_accent, bg) for bg in (accent, accent_hover, accent_pressed)) < 4.5:
        on_accent = max(("#13110F", "#FFFFFF"), key=lambda ink: min(
            contrast_ratio(ink, bg) for bg in (accent, accent_hover, accent_pressed)))
    accent_ink_target = "#FFFFFF" if on_accent == "#13110F" else "#13110F"
    accent, accent_hover, accent_pressed = (
        readable_color(bg, (on_accent,), 4.5, accent_ink_target)
        for bg in (accent, accent_hover, accent_pressed)
    )
    danger = semantic_color("danger", dark)
    success = semantic_color("success", dark)
    soft_danger = _mix(control, danger, 0.10 if dark else 0.08)
    soft_danger_hover = _mix(control, danger, 0.16)
    soft_danger_pressed = _mix(control, danger, 0.22)
    soft_accent = selection
    soft_accent_hover = _mix(selection, accent, 0.08)
    soft_accent_pressed = _mix(selection, accent, 0.14)
    warning_bg = PIGMENT_RAMPS["gamboge"][900 if dark else 100]
    info_bg = PIGMENT_RAMPS["prussian"][900 if dark else 100]
    tag_bg = PIGMENT_RAMPS["mauve"][900 if dark else 100]
    # The original 0.6.0 density and control outlines are theme-specific.
    # Keep the modern dropdowns, preview layout, and neutral text policy.
    # Compact command strip; keep horizontal targets and readable icon/text sizes.
    tool_padding = "0px 8px" if fluent else "0px 10px"
    tool_spacing = 2 if fluent else 3
    tool_height = 16
    tool_button_padding = "0px 7px 6px 7px" if fluent else "0px 8px 6px 8px"
    control_height = 20 if fluent else 22
    button_padding = "3px 8px" if fluent else "4px 10px"
    input_padding = "3px 7px" if fluent else "4px 7px"
    radius = 4 if fluent else 6
    control_bottom = f"border-bottom-color: {control_stroke};" if fluent else ""
    heading_size = "" if fluent else "font-size: 14px;"
    editor_background = selection if fluent else surface
    tab_selection = header if fluent else selection
    progress_border = "" if fluent else f"border: 1px solid {focus};"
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

    check_fill, check_ink = checkbox_colors(palette, theme)
    check_icon = resource_path(f"assets/ui/check-{'white' if check_ink == '#FFFFFF' else 'black'}.svg").as_posix()
    combo_arrow = resource_path(f"assets/ui/chevron-{'dark' if dark else 'light'}.svg").as_posix()
    combo_arrow_disabled = resource_path(f"assets/ui/chevron-{'dark' if dark else 'light'}-disabled.svg").as_posix()
    return palette, f"""
        QMainWindow#standardWindow, QDialog {{
            background: {window}; color: {text};
        }}
        QToolBar {{
            background: {window}; border: 0; border-bottom: 1px solid {stroke};
            padding: {tool_padding}; spacing: {tool_spacing}px;
        }}
        QToolBar::separator {{ width: 1px; background: {stroke}; margin: 3px 6px; }}
        QWidget#commandSeparatorLine {{ background: {stroke}; }}
        QToolBar QToolButton {{
            min-height: {tool_height}px; padding: {tool_button_padding}; border: 1px solid transparent;
            border-radius: {radius}px; color: {text};
        }}
        QToolBar QToolButton:hover {{ background: {hover}; }}
        QToolBar QToolButton:pressed {{ background: {pressed}; }}
        QToolBar QToolButton:checked {{ color: {text}; background: {selection}; }}
        QToolBar QToolButton:focus {{ border-color: {focus}; }}
        QToolBar QToolButton:disabled {{ color: {muted}; }}

        QFrame[panel="true"] {{ background: {surface}; border: 1px solid {stroke}; border-radius: 8px; }}
        QLabel {{ color: {text}; }}
        QLabel[role="heading"] {{ color: {text}; {heading_size} font-weight: 600; }}
        QLabel[role="secondary"] {{ color: {secondary}; }}
        QLabel[role="error"] {{ color: {text}; font-weight: 600; }}
        QStatusBar {{ background: {window}; color: {text}; border-top: 1px solid {stroke}; }}
        QStatusBar::item {{ border: 0; }}

        QPushButton {{
            min-height: {control_height}px; padding: {button_padding}; color: {text}; background: {control};
            border: 1px solid {stroke}; {control_bottom} border-radius: {radius}px;
        }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:pressed, QPushButton:checked {{ background: {pressed}; }}
        QPushButton:focus {{ border: 1px solid {focus}; }}
        QPushButton:disabled {{ color: {muted}; background: {header}; border: 1px solid {stroke}; }}
        QPushButton[secondaryAccent="true"]:enabled {{ background: {soft_accent}; color: {text}; }}
        QPushButton[secondaryAccent="true"]:enabled:hover {{ background: {soft_accent_hover}; border-color: {focus}; }}
        QPushButton[secondaryAccent="true"]:enabled:pressed {{ background: {soft_accent_pressed}; }}
        QPushButton[semantic="softDanger"]:enabled {{ background: {soft_danger}; color: {text}; }}
        QPushButton[semantic="softDanger"]:enabled:hover {{ background: {soft_danger_hover}; border-color: {danger}; }}
        QPushButton[semantic="softDanger"]:enabled:pressed {{ background: {soft_danger_pressed}; }}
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
            min-height: {control_height}px; padding: {input_padding}; color: {text}; background: {control};
            border: 1px solid {stroke}; {control_bottom} border-radius: {radius}px;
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
            background: {editor_background}; color: {text}; selection-background-color: {accent}; selection-color: {on_accent};
        }}
        QPushButton#boardFaceProfileButton {{ min-height: 0; padding: 1px 4px; margin: 2px 4px; }}
        QPushButton#previewFullWindowButton {{ padding-left: 2px; padding-right: 2px; }}
        QCheckBox {{ color: {text}; }}
        QCheckBox:focus {{ outline: 1px solid {focus}; }}
        QCheckBox::indicator {{
            width: 14px; height: 14px; border: 1px solid {control_stroke};
            border-radius: 3px; background: {surface};
        }}
        QCheckBox::indicator:hover {{ border-color: {check_fill}; }}
        QCheckBox::indicator:checked {{
            background: {check_fill}; border-color: {check_fill}; image: url("{check_icon}");
        }}
        QCheckBox::indicator:disabled {{ background: {header}; border-color: {stroke}; }}
        QCheckBox::indicator:checked:disabled {{ background: {muted}; border-color: {muted}; image: url("{check_icon}"); }}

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
        QListWidget#componentRows, QTextEdit#componentDetails, QPlainTextEdit#releaseNotes {{
            background: {surface}; color: {text}; border: 1px solid {stroke};
            border-radius: {radius}px; selection-background-color: {selection};
            selection-color: {text}; outline: none;
        }}
        QListWidget#componentRows::item {{ padding: 7px 9px; border: 0; }}
        QListWidget#componentRows::item:hover {{ background: {hover}; }}
        QListWidget#componentRows::item:selected {{ background: {_mix(surface, focus, 0.10 if dark else 0.08)}; color: {text}; border: 0; }}
        QTextEdit#componentDetails, QPlainTextEdit#releaseNotes {{ padding: 8px; }}
        QListWidget#parameterPresetList {{
            background: {surface}; color: {text}; border: 1px solid {focus};
        }}
        QListWidget#parameterPresetList::item {{ padding: 4px 7px; }}
        QListWidget#parameterPresetList::item:hover {{ background: {hover}; }}
        QListWidget#parameterPresetList::item:selected {{ background: {selection}; color: {text}; }}

        QPlainTextEdit#taskLog {{
            background: {workspace}; color: {text}; border: 1px solid {stroke};
            border-radius: {radius}px; padding: 4px; selection-background-color: {selection};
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
        QScrollArea#cutFields {{ background: {surface}; border: 1px solid {stroke}; border-radius: {radius}px; }}
        QWidget#cutFieldContents {{ background: {surface}; }}
        QTabBar::tab {{
            background: {header}; color: {secondary}; padding: 5px 12px;
            border: 1px solid transparent; border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ color: {text}; background: {tab_selection}; border-bottom-color: {focus}; }}
        QTabBar::tab:focus {{ border-color: {focus}; }}
        QProgressBar {{
            min-height: 15px; border: 1px solid {stroke}; border-radius: {radius}px;
            background: {alternate}; color: {text}; text-align: center;
        }}
        QProgressBar::chunk {{ background: {selection}; {progress_border} border-radius: 3px; }}
        QProgressBar[semantic="success"]::chunk {{ background: {success}; border: 0; border-radius: 3px; }}
        QFrame[semantic="warning"] {{ background: {warning_bg}; border: 1px solid {stroke}; border-radius: {radius}px; }}
        QFrame[semantic="info"] {{ background: {info_bg}; border: 1px solid {stroke}; border-radius: {radius}px; }}
        QLabel[semantic="tag"] {{ background: {tag_bg}; color: {text}; padding: 2px 5px; border-radius: {radius}px; }}
        QPushButton[semantic="danger"]:enabled {{ background: {danger}; color: {"#13110F" if dark else "#F9F5EE"}; border: 1px solid {danger}; }}
        QPushButton[semantic="danger"]:hover {{ background: {PIGMENT_RAMPS["cinnabar"][300 if dark else 700]}; }}
        QPushButton[semantic="danger"]:pressed {{ background: {PIGMENT_RAMPS["cinnabar"][400 if dark else 800]}; }}
    """


def apply_detail_dialog_theme(dialog):
    """Share the main window's canonical palette, not the platform dialog palette."""
    owner = dialog.parentWidget()
    while owner is not None and not hasattr(owner, "_theme_palette"):
        owner = owner.parentWidget()
    if owner is None:
        return None
    palette = QPalette(owner._theme_palette)
    dialog.setPalette(palette)
    dialog.setStyleSheet(owner.styleSheet())
    return palette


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
