"""Tobofry entry point."""
import sys


def run_monitor_headless():
    """Used by Windows Task Scheduler: Tobofry.exe --monitor"""
    from . import config
    from .db import ProjectDB
    from .services import http, monitor

    cfg = config.load_config()
    http.EMAIL = cfg.get("contact_email", "")
    db = ProjectDB(config.app_dir() / "tobofry.db", cfg["projects_root"])
    keys = {"ncbi_api_key": config.get_api_key(cfg, "ncbi"), "s2_api_key": config.get_api_key(cfg, "s2")}
    monitor.run_once(db, keys, log=lambda *a: None)


def main():
    if "--monitor" in sys.argv:
        run_monitor_headless()
        return
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow
    from .version import APP_NAME

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    w = MainWindow()
    mode = w.cfg.get("window_mode", "auto")
    if mode == "fullscreen":
        w.showFullScreen()
    elif mode == "maximized" or (mode == "auto" and getattr(w, "_small_screen", False)):
        w.showMaximized()
    else:
        w.show()
    files = [a for a in sys.argv[1:] if not a.startswith("-") and a.lower().endswith((".docx", ".pdf", ".txt"))]
    if files:   # "Open with Tobofry" from Windows Explorer
        from PySide6.QtCore import QTimer
        QTimer.singleShot(800, lambda: w.add_files(files))
    sys.exit(app.exec())
