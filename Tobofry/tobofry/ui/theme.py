"""Office-style themes: light/dark, five accent colours, and an app-wide scale (zoom)."""

ACCENTS = {"Navy": ("#1d3f6e", "#2c5288"), "Blue": ("#1f5f8b", "#3b86c0"), "Teal": ("#0f766e", "#2bb3a3"), "Purple": ("#5b3a9e", "#9b7be0"),
           "Green": ("#2e7d32", "#5fb565"), "Crimson": ("#9f1239", "#e0577a"), "Graphite": ("#3f4a56", "#8a99a8")}

_BASE = """
* {{ font-family: "Segoe UI", "Noto Sans", Arial; font-size: {fs}pt; }}
QMainWindow, QWidget#page {{ background: {bg}; color: {fg}; }}
QWidget {{ color: {fg}; }}
QLabel#pageTitle {{ font-size: {fs_title}pt; font-weight: 600; color: {fg}; }}
QLabel#pageSub {{ color: {muted}; }}
QLabel#cardValue {{ font-size: {fs_card}pt; font-weight: 600; color: {accent}; }}
QLabel#cardLabel {{ color: {muted}; }}
QFrame#card {{ background: {panel}; border: 1px solid {border}; border-radius: 10px; border-top: 3px solid {accent}; }}
QFrame#titleBar {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 {accent2}); }}
QLabel#appTitle {{ color: white; font-size: {fs_app}pt; font-weight: 700; letter-spacing: 1px; }}
QLabel#appSub {{ color: #eef4f8; }}
QTabWidget#ribbon::pane {{ background: {ribbon}; border: none; border-bottom: 1px solid {border}; }}
QTabWidget#ribbon > QTabBar::tab {{ background: transparent; color: {ribbonTab}; padding: 6px 16px; border: none; }}
QTabWidget#ribbon > QTabBar::tab:selected {{ background: {ribbon}; color: {fg}; border-top-left-radius: 4px;
   border-top-right-radius: 4px; font-weight: 600; }}
QTabWidget#ribbon > QTabBar {{ background: {accent}; }}
QFrame#ribbonGroup {{ border-right: 1px solid {border}; }}
QLabel#ribbonGroupLabel {{ color: {muted}; font-size: {fs_small}pt; }}
QToolButton {{ border: 1px solid transparent; border-radius: 6px; padding: 4px; color: {fg}; }}
QToolButton:hover {{ background: {hover}; border: 1px solid {border}; }}
QToolButton:pressed {{ background: {sel}; }}
QListWidget#sidebar {{ background: {side}; border: none; border-right: 1px solid {border}; padding-top: 6px; }}
QListWidget#sidebar::item {{ padding: 7px 10px; border-radius: 6px; margin: 1px 6px; }}
QListWidget#sidebar::item:selected {{ background: {sel}; color: {fg}; font-weight: 600; border-left: 3px solid {accent}; }}
QListWidget#sidebar::item:hover {{ background: {hover}; }}
QTabBar#projectTabs::tab {{ background: {panel}; border: 1px solid {border}; padding: 5px 14px; margin-right: 2px;
   border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar#projectTabs::tab:selected {{ background: {bg}; border-bottom-color: {bg}; font-weight: 600; color: {accent}; }}
QTabWidget::pane {{ border: 1px solid {border}; border-radius: 6px; }}
QTabBar::tab {{ padding: 5px 12px; }}
QTabBar::tab:selected {{ color: {accent}; font-weight: 600; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit, QTextBrowser, QListWidget, QTableWidget,
QTreeView {{ background: {input}; border: 1px solid {border}; border-radius: 6px; padding: 3px; color: {fg};
   selection-background-color: {accent}; selection-color: white; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
QHeaderView::section {{ background: {panel}; color: {fg}; border: none; border-bottom: 2px solid {border};
   padding: 5px; font-weight: 600; }}
QTableWidget {{ gridline-color: {border}; alternate-background-color: {panel}; }}
QPushButton {{ background: {panel}; border: 1px solid {border}; border-radius: 6px; padding: 5px 12px; color: {fg}; }}
QPushButton:hover {{ background: {hover}; border-color: {accent}; }}
QPushButton#primary {{ background: {accent}; color: white; border: 1px solid {accent}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {accent2}; }}
QPushButton#primary:disabled {{ background: {border}; border-color: {border}; }}
QGroupBox {{ border: 1px solid {border}; border-radius: 8px; margin-top: 14px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {accent}; font-weight: 600; }}
QProgressBar {{ border: 1px solid {border}; border-radius: 6px; text-align: center; background: {input}; height: 14px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 5px; }}
QDockWidget::title {{ background: {panel}; padding: 6px; }}
QStatusBar {{ background: {accent}; color: white; }}
QStatusBar QLabel {{ color: white; }}
QSplitter::handle {{ background: {border}; }}
QSplitter::handle:hover {{ background: {accent}; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {scroll}; border-radius: 5px; min-height: 30px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: {accent}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {scroll}; border-radius: 5px; min-width: 30px; margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {accent}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QMenu {{ background: {input}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 5px 20px; border-radius: 4px; }}
QMenu::item:selected {{ background: {accent}; color: white; }}
QListWidget#backstageMenu {{ background: {accent}; color: white; border: none; border-radius: 0; padding-top: 18px;
   font-size: {fs_app}pt; }}
QListWidget#backstageMenu::item {{ padding: 11px 22px; color: white; }}
QListWidget#backstageMenu::item:selected {{ background: {accent2}; border-left: 4px solid #e8a33d; font-weight: 600; }}
QPushButton#fileButton {{ background: {accent}; color: white; border: none; border-radius: 0; padding: 7px 20px;
   font-weight: 600; }}
QPushButton#fileButton:hover {{ background: {accent2}; }}
QFrame#backBar {{ background: {panel}; border-bottom: 1px solid {border}; }}
QToolTip {{ background: {panel}; color: {fg}; border: 1px solid {border}; padding: 4px; }}
"""

LIGHT = dict(bg="#ffffff", fg="#1f1f1f", muted="#5f6368", panel="#f6f7f9", border="#d9dce1", ribbon="#f3f4f6",
             ribbonTab="#e8f0f6", hover="#e6eef5", side="#f7f8fa", sel="#dbe7f2", input="#ffffff", scroll="#c3c8cf")
DARK = dict(bg="#1d1f23", fg="#e6e6e6", muted="#a0a4aa", panel="#2a2d33", border="#3c4048", ribbon="#2a2d33",
            ribbonTab="#cfe0ee", hover="#353a42", side="#22252a", sel="#2f4559", input="#25282d", scroll="#4a5059")


def stylesheet(name: str, accent: str = "Blue", scale: float = 1.0) -> str:
    base = dict(DARK if name == "dark" else LIGHT)
    a1, a2 = ACCENTS.get(accent, ACCENTS["Navy"])
    if name == "dark":
        a1, a2 = a2, a1
    fs = 10 * scale
    return _BASE.format(**base, accent=a1, accent2=a2, fs=f"{fs:.1f}", fs_title=f"{fs * 1.7:.1f}",
                        fs_card=f"{fs * 2.2:.1f}", fs_app=f"{fs * 1.2:.1f}", fs_small=f"{fs * 0.85:.1f}")
