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
