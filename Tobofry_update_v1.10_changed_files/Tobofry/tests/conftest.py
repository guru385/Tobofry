"""Shared test set-up: windows from one test are closed before the next, so the suite stays fast."""
import pytest


@pytest.fixture(autouse=True)
def _close_windows():
    yield
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
    except Exception:  # noqa: BLE001
        return
    app = QApplication.instance()
    if app is None:
        return
    for w in list(app.topLevelWidgets()):
        try:
            for t in w.findChildren(__import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer):
                t.stop()
            w.hide()
            w.deleteLater()
        except RuntimeError:
            pass
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
