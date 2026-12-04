"""Remember resizable dialogs without changing their default geometry."""
from PySide6.QtCore import QByteArray
import sys


def remember_dialog(dialog, key, splitter=None):
    if "--smoke-test" in sys.argv:
        return
    owner = dialog.parentWidget()
    while owner is not None and not hasattr(owner, "_settings"):
        owner = owner.parentWidget()
    if owner is None:
        return
    settings = owner._settings
    prefix = "dialogs/" + key
    geometry = settings.value(prefix + "/geometry", QByteArray())
    if isinstance(geometry, QByteArray) and not geometry.isEmpty():
        dialog.restoreGeometry(geometry)
    if splitter is not None:
        state = settings.value(prefix + "/splitter", QByteArray())
        if isinstance(state, QByteArray) and not state.isEmpty():
            splitter.restoreState(state)

    def save(_result):
        settings.setValue(prefix + "/geometry", dialog.saveGeometry())
        if splitter is not None:
            settings.setValue(prefix + "/splitter", splitter.saveState())
        settings.sync()

    dialog.finished.connect(save)
