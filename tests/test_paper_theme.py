import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QColor, QPalette
from refracdraft.ui.fluent import editor_theme


@pytest.mark.parametrize("system_color,window,surface,workspace", [
    ("#ffffff", "#F9F5EE", "#EFEDE9", "#E5E1DD"),
    ("#202020", "#1E1C19", "#2B2925", "#171613"),
])
def test_paper_theme(system_color, window, surface, workspace):
    system = QPalette()
    system.setColor(QPalette.ColorRole.Window, QColor(system_color))
    palette, style = editor_theme(system)
    assert palette.color(QPalette.ColorRole.Window) == QColor(window)
    assert palette.color(QPalette.ColorRole.Base) == QColor(surface)
    assert palette.color(QPalette.ColorRole.Dark) == QColor(workspace)
    assert "QFrame#previewHeader" in style


def test_high_contrast_preserved():
    system = QPalette()
    palette, style = editor_theme(system, contrast=True)
    assert palette == system
    assert style == ""
