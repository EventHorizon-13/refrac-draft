import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QColor, QPalette
from refracdraft.ui.fluent import editor_theme, PIGMENT_THEMES, PIGMENT_RAMPS, PIGMENT_STEPS, pigment_surfaces, semantic_color


@pytest.mark.parametrize("system_color,window,surface,workspace", [
    ("#ffffff", "#F9F5EE", "#EFEDE9", "#E5E1DD"),
    ("#202020", "#13110F", "#1E1C19", "#13110F"),
])
def test_paper_theme(system_color, window, surface, workspace):
    system = QPalette()
    system.setColor(QPalette.ColorRole.Window, QColor(system_color))
    palette, style = editor_theme(system)
    assert palette.color(QPalette.ColorRole.Window) == QColor(window)
    assert palette.color(QPalette.ColorRole.Base) == QColor(surface)
    assert palette.color(QPalette.ColorRole.Dark) == QColor(workspace)
    assert "QFrame#previewHeader" in style


@pytest.mark.parametrize("theme", PIGMENT_THEMES)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_pigment_theme(theme, mode):
    system = QPalette()
    dark = mode == "dark"
    system.setColor(QPalette.ColorRole.Window, QColor("#ffffff" if dark else "#202020"))
    palette, style = editor_theme(system, mode=mode, theme=theme)
    expected_window = pigment_surfaces(theme, dark)["window"] if theme in PIGMENT_RAMPS else ("#13110F" if dark else "#F9F5EE")
    assert palette.color(QPalette.ColorRole.Window) == QColor(expected_window)
    assert palette.color(QPalette.ColorRole.Text) == QColor("#EFEDE9" if dark else "#13110F")
    assert palette.color(QPalette.ColorRole.Highlight) == QColor(PIGMENT_THEMES[theme][7 if dark else 3])
    assert f"background: {PIGMENT_THEMES[theme][4 if dark else 0]}" in style
    assert 'exportFormat=' not in style


def test_high_contrast_preserved():
    system = QPalette()
    palette, style = editor_theme(system, contrast=True, mode="dark", theme="ochre")
    assert palette == system
    assert style == ""


@pytest.mark.parametrize("mode,window,surface,workspace,ink,accent,selection", [
    ("light", "#f3f3f3", "#ffffff", "#e9edf1", "#1b1b1b", "#005fb8", "#dcecff"),
    ("dark", "#202020", "#282828", "#181818", "#f5f5f5", "#60cdff", "#234a61"),
])
def test_original_fluent_theme(mode, window, surface, workspace, ink, accent, selection):
    from refracdraft.ui.fluent import THEME_NAMES, THEME_ACCENTS
    system = QPalette()
    system.setColor(QPalette.ColorRole.Window, QColor("#ffffff" if mode == "dark" else "#202020"))
    palette, style = editor_theme(system, mode=mode, theme="fluent")
    assert THEME_NAMES["fluent"] == "Fluent · 经典"
    assert THEME_NAMES["paper"] == "Paper · 中性"
    assert "fluent" in THEME_ACCENTS
    for role, color in (
        (QPalette.ColorRole.Window, window), (QPalette.ColorRole.Base, surface),
        (QPalette.ColorRole.Dark, workspace), (QPalette.ColorRole.Text, ink),
        (QPalette.ColorRole.Accent, accent), (QPalette.ColorRole.Highlight, selection),
    ):
        assert palette.color(role) == QColor(color)
    assert f"background: {accent}" in style
    assert "padding: 3px 8px; spacing: 2px;" in style
    assert "border-radius: 4px;" in style
    assert "QComboBox::down-arrow" in style
    # Independent modes: selecting Fluent must not alter Pigment tokens.
    paper, _ = editor_theme(system, mode=mode, theme="paper")
    assert paper.window().color() == QColor("#13110F" if mode == "dark" else "#F9F5EE")


def _luminance(color):
    rgb = QColor(color).getRgb()[:3]
    channels = [v / 255 for v in rgb]
    channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(v * factor for v, factor in zip(channels, (0.2126, 0.7152, 0.0722), strict=True))


def _contrast(a, b):
    lo, hi = sorted((_luminance(a), _luminance(b)))
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("dark", [False, True])
def test_pigment_surfaces_are_distinct_and_readable(dark):
    assert len(PIGMENT_RAMPS) == 8
    for ramp in PIGMENT_RAMPS.values():
        assert tuple(ramp) == PIGMENT_STEPS
        assert all(QColor(color).isValid() for color in ramp.values())
    surfaces = [pigment_surfaces(theme, dark) for theme in PIGMENT_RAMPS]
    for role in ("surface", "workspace", "control", "alternate"):
        assert len({tokens[role] for tokens in surfaces}) == 1
    for role in ("header", "stroke"):
        assert len({tokens[role] for tokens in surfaces}) >= 6
    for theme, tokens in zip(PIGMENT_RAMPS, surfaces, strict=True):
        palette, style = editor_theme(QPalette(), mode="dark" if dark else "light", theme=theme)
        ink = palette.text().color().name()
        for role in ("window", "surface", "workspace", "header", "alternate", "control"):
            assert _contrast(ink, tokens[role]) >= 4.5
        assert palette.base().color() == QColor(tokens["surface"])
        assert palette.color(QPalette.ColorRole.Dark) == QColor(tokens["workspace"])
        assert f'background: {tokens["header"]}' in style
        assert f'background: {semantic_color("danger", dark)}' in style
        assert f'background: {semantic_color("success", dark)}' in style


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", ["fluent", *PIGMENT_THEMES])
def test_readable_ui_and_pin(mode, theme):
    from refracdraft.ui.fluent import contrast_ratio, pin_accent
    from refracdraft.ui.caption_bar import CaptionColors
    import re
    palette, style = editor_theme(QPalette(), mode=mode, theme=theme)
    colors = CaptionColors.from_palette(palette, accent=pin_accent(theme, mode == "dark"))
    for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base,
                 QPalette.ColorRole.Dark, QPalette.ColorRole.Button,
                 QPalette.ColorRole.Highlight):
        assert contrast_ratio(palette.text().color(), palette.color(role)) >= 4.5
    assert contrast_ratio(colors.pin_ink, colors.background) >= 4.5
    assert 1.03 <= contrast_ratio(colors.pin_tile, colors.background) <= 1.35
    assert contrast_ratio(colors.pin_ink, colors.pin_tile) >= 4.5
    assert colors.pin_ink == colors.pin_active
    assert colors.pin_tile != colors.pin_ink
    match = re.search(r'QPushButton\[primary="true"\], QPushButton:default\s*\{\s*background: (#[0-9a-fA-F]+); color: (#[0-9a-fA-F]+)', style)
    assert match is not None
    assert contrast_ratio(*match.groups()) >= 4.5


def test_native_frame_contract():
    from refracdraft.ui.win_frame import FRAME_STYLE, WS_CAPTION, WS_THICKFRAME, DWMWCP_ROUND, DWMWA_WINDOW_CORNER_PREFERENCE
    assert FRAME_STYLE & WS_CAPTION == WS_CAPTION
    assert FRAME_STYLE & WS_THICKFRAME
    assert DWMWCP_ROUND == 2 and DWMWA_WINDOW_CORNER_PREFERENCE == 33


@pytest.mark.parametrize("dark,blue", [(False, "#005fb8"), (True, "#60cdff")])
def test_pin_blue_fallback_only_for_neutral_theme(dark, blue):
    from refracdraft.ui.fluent import pin_accent, theme_accent, contrast_ratio
    from refracdraft.ui.caption_bar import CaptionColors
    assert pin_accent("paper", dark) == blue
    for theme in ("fluent", *PIGMENT_RAMPS):
        assert pin_accent(theme, dark) == theme_accent(theme, dark)
    palette, _ = editor_theme(QPalette(), mode="dark" if dark else "light", theme="paper")
    colors = CaptionColors.from_palette(palette, accent=pin_accent("paper", dark))
    assert colors.pin_active == QColor(blue)
    assert colors.pin_active != colors.icon
    assert contrast_ratio(colors.pin_active, colors.background) >= 4.5
    assert palette.color(QPalette.ColorRole.Window) == QColor("#13110F" if dark else "#F9F5EE")


def test_pin_tile_geometry():
    from refracdraft.ui.caption_bar import (
        CAPTION_BUTTON_WIDTH, CAPTION_HEIGHT, PIN_TILE_INSET, PIN_TILE_RADIUS,
    )
    assert PIN_TILE_INSET == 4
    assert PIN_TILE_RADIUS == 6
    assert CAPTION_BUTTON_WIDTH - 2 * PIN_TILE_INSET == 36
    assert CAPTION_HEIGHT - 2 * PIN_TILE_INSET == 24


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", ["fluent", *PIGMENT_THEMES])
def test_checkbox_theme_contrast(mode, theme):
    from refracdraft.ui.fluent import checkbox_colors, contrast_ratio
    from refracdraft.resources import resource_path
    palette, style = editor_theme(QPalette(), mode=mode, theme=theme)
    fill, ink = checkbox_colors(palette, theme)
    assert contrast_ratio(fill, ink) >= 4.5
    for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base,
                 QPalette.ColorRole.AlternateBase, QPalette.ColorRole.Highlight):
        assert contrast_ratio(fill, palette.color(role)) >= 3
    assert f"background: {fill}; border-color: {fill}; image:" in style
    for color in ("white", "black"):
        assert resource_path(f"assets/ui/check-{color}.svg").is_file()
    if theme == "paper":
        assert fill == ("#60cdff" if mode == "dark" else "#005fb8")


def test_parameter_text_geometry_is_centered_and_stable():
    from PySide6.QtCore import QRect
    from refracdraft.ui.standard_window import _cell_text_rect, _preset_button_rect
    for width in (50, 64, 81, 120):
        cell = QRect(12, 10, width, 28)
        for has_options in (False, True):
            text = _cell_text_rect(cell, has_options)
            assert text.isValid()
            assert text.left() + text.right() == cell.left() + cell.right()
            assert text.top() == cell.top() and text.bottom() == cell.bottom()
            if has_options:
                assert text.right() < _preset_button_rect(cell).left()
        note = _cell_text_rect(cell, True, left_aligned=True)
        assert note.left() == cell.left() + 4
        assert note.right() < _preset_button_rect(cell).left()
        assert _preset_button_rect(cell).center().y() == cell.center().y()
