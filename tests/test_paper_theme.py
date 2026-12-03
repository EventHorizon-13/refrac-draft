import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QColor, QPalette
from refracdraft.ui.fluent import editor_theme, PIGMENT_THEMES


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
    assert palette.color(QPalette.ColorRole.Window) == QColor("#13110F" if dark else "#F9F5EE")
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
