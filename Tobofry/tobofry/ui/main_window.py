"""Tobofry main window: Office-style ribbon, module sidebar, project tabs, notifications panel."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QCheckBox, QDockWidget, QFileDialog,
                               QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QSplitter, QStackedWidget, QTabBar,
                               QVBoxLayout, QWidget)

from .library import pick_file, pick_files
from .. import config
from ..core import updater
from ..core.providers import PRESETS, make_llm
from ..db import ProjectDB
from ..version import APP_NAME, COPYRIGHT, CREATOR, __version__
from .modules import MODULES
from .pages import HomePage, ProjectsPage, SettingsPage, StudioPage
from . import focus_review, simple, pages2, pages3, pages4, pages5, pages6, wordshell
from ..services import prompts as prompt_lib
from ..services import http as webhttp, monitor as mon, net
from .theme import ACCENTS, stylesheet
from .widgets import Ribbon, icon, open_path, smooth_scrolling

SUPPORTED = (".docx", ".pdf", ".txt", ".md")


def _glyph_icon(text, colour, size=64):
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(colour))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(2, 2, size - 4, size - 4, 14, 14)
    f = QFont("Segoe UI", int(size * (0.34 if len(text) > 1 else 0.5)))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return QIcon(pm)


class _UpdSignals(QObject):
    netchg = Signal(bool)
    found = Signal(dict, bool)
    failed = Signal(str, bool)
    progress = Signal(float)
    ready = Signal()


class NewProjectDialog(QDialog):
    def __init__(self, parent, name=""):
        super().__init__(parent)
        self.setWindowTitle("New project")
        self.setMinimumWidth(460)
        f = QFormLayout(self)
        self.name = QLineEdit(name)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(70)
        self.conf = QCheckBox("Confidential (local AI model only)")
        f.addRow("Project name", self.name)
        f.addRow("Description / objectives", self.desc)
        f.addRow("", self.conf)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


def _why(e):
    """A plain reason for a file error."""
    if isinstance(e, PermissionError) or getattr(e, "winerror", None) in (5, 32, 33):
        return "it is open in another program (for example Word) or read-only. Close it and try again."
    if isinstance(e, FileNotFoundError):
        return "the file no longer exists."
    return str(e).splitlines()[0] if str(e) else type(e).__name__


class MainWindow(QMainWindow):
    def __init__(self, offline=False):
        super().__init__()
        self.offline = offline
        self.cfg = config.load_config()
        self.db = ProjectDB(config.app_dir() / "tobofry.db", self.cfg["projects_root"])
        self.current_pid = None
        self.current_df, self.current_df_path = None, None
        self.db_seeded = self.db.seed_prompts(prompt_lib.builtin_prompts())
        webhttp.EMAIL = self.cfg.get("contact_email", "")
        if not offline:
            webhttp.CACHE_DIR = str(config.app_dir() / "cache")
            net.apply_settings(self.cfg)
        from .. import core as _core
        _core.CONTEXT_CHARS = int(self.cfg.get("context_chars") or 0) or None
        self.setWindowTitle(f"{APP_NAME} {__version__} \u2014 created by {CREATOR}")
        self.setMinimumSize(480, 360)
        scr = QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.resize(min(1360, int(g.width() * 0.94)), min(860, int(g.height() * 0.92)))
            self._small_screen = g.width() < 1400 or g.height() < 900
        else:
            self.resize(1360, 860)
            self._small_screen = False
        self.setAcceptDrops(True)
        logo = config.resource_path("assets/tobofry.png")
        if logo.exists():
            self.setWindowIcon(QIcon(str(logo)))
        self.scale = float(self.cfg.get("ui_scale", 100)) / 100

        central = QWidget()
        cv = QVBoxLayout(central)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        # title bar
        tb = QFrame()
        tb.setObjectName("titleBar")
        th = QHBoxLayout(tb)
        th.setContentsMargins(14, 6, 14, 6)
        t1 = QLabel("TOBOFRY")
        t1.setObjectName("appTitle")
        t2 = QLabel("AI research workstation · manuscripts, verification and research projects")
        t2.setObjectName("appSub")
        t2.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        t2.setMinimumWidth(0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search everything...  (Ctrl+F)")
        self.search.setMinimumWidth(140)
        self.search.setMaximumWidth(260)
        self.search.returnPressed.connect(self._global_search)
        self.bell = QPushButton("Alerts")
        self.bell.setIcon(icon(self, "SP_MessageBoxInformation"))
        self.bell.clicked.connect(self.toggle_notifications)
        self.logo_lbl = QLabel()
        lp = config.resource_path("assets/tobofry_64.png")
        if lp.exists():
            self.logo_lbl.setPixmap(QPixmap(str(lp)).scaled(30, 30, Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation))
        th.addWidget(self.logo_lbl)
        th.addWidget(t1)
        th.addSpacing(10)
        th.addWidget(t2)
        th.addStretch(1)
        th.addWidget(self.search)
        th.addWidget(self.bell)
        cv.addWidget(tb)
        # ribbon
        self.ribbon = Ribbon()
        if not offline and not self.cfg.get("simple_layout_offered"):
            self.cfg["ui_layout"] = "simple"           # 1.8: everyone starts with the simple layout once
            self.cfg["simple_layout_offered"] = True
            config.save_config(self.cfg)
        self.simple_mode = self.cfg.get("ui_layout", "word") == "simple"
        self.word_mode = self.cfg.get("ui_layout", "word") in ("word", "simple")
        self._build_word_ribbon() if self.word_mode else self._build_ribbon()
        self.file_btn = QPushButton("File")
        self.file_btn.setObjectName("fileButton")
        self.file_btn.clicked.connect(lambda: self.goto("backstage"))
        self.ribbon.setCornerWidget(self.file_btn, Qt.Corner.TopLeftCorner)
        self.file_btn.setVisible(self.word_mode)
        cv.addWidget(self.ribbon)
        # simple layout: the paper bar and the six steps
        self.paper_bar = simple.PaperBar(self)
        cv.addWidget(self.paper_bar)
        # project tabs
        self.tabrow_w = QWidget()
        tabrow = QHBoxLayout(self.tabrow_w)
        tabrow.setContentsMargins(8, 6, 8, 0)
        self.ptabs = QTabBar()
        self.ptabs.setObjectName("projectTabs")
        self.ptabs.setTabsClosable(True)
        self.ptabs.setMovable(True)
        self.ptabs.setExpanding(False)
        self.ptabs.currentChanged.connect(self._tab_changed)
        self.ptabs.tabCloseRequested.connect(self._close_tab)
        lab = QLabel("Open projects:")
        lab.setStyleSheet("color: gray")
        tabrow.addWidget(lab)
        tabrow.addWidget(self.ptabs, 1)
        cv.addWidget(self.tabrow_w)
        # "back to document" bar (Word layout, when a tool is open)
        self.back_bar = QFrame()
        self.back_bar.setObjectName("backBar")
        bb = QHBoxLayout(self.back_bar)
        bb.setContentsMargins(10, 3, 10, 3)
        self.back_btn = QPushButton("\u2039  Back to document")
        self.back_btn.clicked.connect(lambda: self.goto("document"))
        self.back_lbl = QLabel("")
        self.back_lbl.setStyleSheet("font-weight:600")
        bb.addWidget(self.back_btn)
        bb.addSpacing(12)
        bb.addWidget(self.back_lbl, 1)
        cv.addWidget(self.back_bar)
        self.back_bar.hide()
        # body: sidebar + pages
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setMinimumWidth(150)
        self.sidebar.setMaximumWidth(520)
        self.sidebar.setIconSize(QSize(18, 18))
        self.sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        self.pages = {}
        self.scrolls = {}
        for key, name, desc in MODULES:
            it = QListWidgetItem(name)
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setToolTip(desc)
            self.sidebar.addItem(it)
            pg = {"start": simple.StartPage, "papers": simple.PapersPage, "check": simple.CheckPage,
                  "tools": simple.ToolsPage, "document": wordshell.DocumentPage, "review": focus_review.FocusReviewPage, "workflow": pages6.WorkflowPage, "systematic": pages5.SystematicReviewPage, "pdflib": pages5.PDFLibraryPage,
                  "compare": pages5.ComparePage, "lab": pages5.LabToolsPage, "language": pages4.LanguagePage, "writing": pages4.WritingToolsPage, "integrity": pages4.IntegrityPage,
                  "plagiarism": pages4.PlagiarismPage, "ipmanager": pages4.IPManagerPage,
                  "connectors": pages4.ConnectorsPage, "assistant": pages3.AssistantPage, "prompts": pages3.PromptLibraryPage, "home": HomePage, "projects": ProjectsPage, "studio": StudioPage, "settings": SettingsPage,
                  "literature": pages2.LiteraturePage, "journals": pages2.JournalPage, "data": pages2.DataLabPage, "figures": pages2.FiguresPage,
                  "editorial": pages2.EditorialPage, "ip": pages2.IPPage, "presentation": pages2.PresentationPage,
                  "references": pages2.ReferencesPage, "bioinfo": pages2.BioPage, "monitor": pages2.MonitorPage,
                  "collab": pages2.CollabPage, "integrations": pages2.IntegrationsPage}.get(key)
            w = pg(self)
            self.pages[key] = w
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setWidget(w)
            self.scrolls[key] = sc
            self.stack.addWidget(sc)
        bs = wordshell.BackstagePage(self)
        self.pages["backstage"] = bs
        self.scrolls["backstage"] = bs
        self.stack.addWidget(bs)
        self.sidebar.currentRowChanged.connect(self._sidebar_changed)
        self.body_split = QSplitter(Qt.Orientation.Horizontal)
        self.body_split.addWidget(self.sidebar)
        self.body_split.addWidget(self.stack)
        self.body_split.setStretchFactor(1, 1)
        self.body_split.setSizes([int(self.cfg.get("sidebar_width", 260)), 1100])
        self.body_split.setChildrenCollapsible(False)
        body.addWidget(self.body_split, 1)
        cv.addLayout(body, 1)
        self._sidebar_icons()
        smooth_scrolling(self)
        self.setCentralWidget(central)
        # notifications dock
        self.dock = QDockWidget("Notifications", self)
        self.notes = QListWidget()
        self.dock.setWidget(self.notes)
        self.dock.setMinimumWidth(300)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.hide()
        # status bar
        self.sb_proj = QLabel()
        self.sb_ai = QLabel()
        self.statusBar().addWidget(self.sb_proj, 1)
        self._proj_text = ""
        from PySide6.QtCore import QTimer as _QT
        self._msg_timer = _QT(self)
        self._msg_timer.setSingleShot(True)
        self._msg_timer.timeout.connect(lambda: self.sb_proj.setText(self._proj_text))
        self.doc_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.doc_lbl)
        self.net_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.net_lbl)
        self.statusBar().addPermanentWidget(self.sb_ai)
        self.statusBar().addPermanentWidget(QLabel(f"Tobofry {__version__} \u00b7 {CREATOR}  "))
        self.upd = _UpdSignals()
        self.upd.found.connect(self._update_found)
        self.upd.failed.connect(self._update_failed)
        self.upd.netchg.connect(self._net_changed)
        self.upd_net = self.upd.netchg
        self.tray = None
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray = QSystemTrayIcon(icon(self, "SP_ComputerIcon"), self)
                self.tray.setToolTip(APP_NAME)
                self.tray.show()
        except Exception:
            self.tray = None
        from PySide6.QtCore import QTimer
        self.net_timer = QTimer(self)
        self.net_timer.timeout.connect(self.check_net)
        if not offline:
            self.net_timer.start(60 * 1000)
            QTimer.singleShot(1500, self.check_net)
        self.mon_timer = QTimer(self)
        self.mon_timer.timeout.connect(self._daily_check)
        self.mon_timer.start(30 * 60 * 1000)
        self.apply_theme(self.cfg["theme"])
        self._hook_drops()
        if self.scale != 1.0:
            self.set_scale(self.scale, save=False)
        self.sidebar.setCurrentRow(0)
        self._apply_simple()
        if self.simple_mode:
            self.goto("start")
        elif self.word_mode:
            self.sidebar.setVisible(bool(self.cfg.get("word_show_sidebar", False)))
            self.goto("document")
        else:
            self.goto("home")
        projects = self.db.list_projects()
        if projects:
            self.open_project(projects[0]["id"], switch=False)
        self.refresh_all()
        if not offline:
            QTimer.singleShot(20000, self._daily_check)
            if self.cfg.get("voice_autostart"):
                QTimer.singleShot(3000, self.toggle_voice)
            from ..services import research_dict as _rd   # unpack the research dictionary once, in the background
            threading.Thread(target=_rd.db, daemon=True).start()
        from ..services import language as _lang
        QTimer.singleShot(2500, _lang.preload)     # dictionary ready before the Language Editor is opened
        if self.cfg.get("auto_check_updates") and self.cfg.get("update_repo") and not offline:
            threading.Thread(target=self._check_update, args=(True,), daemon=True).start()

    # ------------------------------------------------------------------ ribbon
    def _build_ribbon(self):
        r = self.ribbon
        home = r.add_tab("Home")
        r.add_group(home, "Project", [
            ("new", "New\nproject", "SP_FileDialogNewFolder", self.new_project_dialog, "Create a research project"),
            ("open", "Projects", "SP_DirOpenIcon", lambda: self.goto("projects"), "Open the Project Manager"),
            ("upload", "Upload\nmanuscript", "SP_ArrowUp", self.pick_and_add_files, "Add a manuscript to the project")])
        r.add_group(home, "Manuscript", [
            ("revise", "Verified\nrevision", "SP_MediaPlay", self._ribbon_revise, "Run the verified revision workflow"),
            ("results", "Open\nresults", "SP_DialogOpenButton", self._open_last_results, "Open the latest output folder")])
        r.add_group(home, "AI", [
            ("assistant", "AI\nAssistant", "SP_MessageBoxQuestion", lambda: self.goto("assistant"), "Run any prompt or command"),
            ("prompts", "Prompt\nLibrary", "SP_FileDialogListView", lambda: self.goto("prompts"), "All prompts and instructions"),
            ("palette", "Commands\n(Ctrl+K)", "SP_CommandLink", self.command_palette, "Find and run anything")])
        r.add_group(home, "Workspace", [
            ("dash", "Dashboard", "SP_ComputerIcon", lambda: self.goto("home"), "Home dashboard"),
            ("alerts", "Alerts", "SP_MessageBoxInformation", self.toggle_notifications, "Show notifications")])
        ms = r.add_tab("Manuscript")
        r.add_group(ms, "Revise", [
            ("studio", "Manuscript\nStudio", "SP_FileIcon", lambda: self.goto("studio"), "Open Manuscript Studio"),
            ("start", "Start\nrevision", "SP_MediaPlay", self._ribbon_revise, "Start the verified revision")])
        r.add_group(ms, "Peer review", [
            ("reviewers", "Reviewer\ncomments", "SP_FileDialogDetailedView", lambda: self.goto("editorial"),
             "Editorial & Peer Review"),
            ("refs", "References", "SP_FileDialogListView", lambda: self.goto("references"), "Reference Manager")])
        res = r.add_tab("Research")
        r.add_group(res, "Discover", [
            ("lit", "Literature", "SP_FileDialogContentsView", lambda: self.goto("literature"), "Literature Intelligence"),
            ("jrnl", "Journals", "SP_FileDialogInfoView", lambda: self.goto("journals"), "Journal Finder and reference style"),
            ("monitor", "Daily\nmonitor", "SP_BrowserReload", lambda: self.goto("monitor"), "Daily AI Monitor")])
        r.add_group(res, "Analyse and create", [
            ("data", "Data and\nstatistics", "SP_DriveHDIcon", lambda: self.goto("data"), "Open module"),
            ("fig", "Figures", "SP_DesktopIcon", lambda: self.goto("figures"), "Open module"),
            ("ip", "Proposal\nand IP", "SP_FileDialogInfoView", lambda: self.goto("ip"), "Open module"),
            ("ppt", "Presentation", "SP_TitleBarMaxButton", lambda: self.goto("presentation"), "Open module")])
        view = r.add_tab("View")
        r.add_group(view, "Zoom", [
            ("zin", "Zoom in\n(Ctrl +)", "SP_ArrowUp", lambda: self.set_scale(self.scale + 0.1), "Make everything larger"),
            ("zout", "Zoom out\n(Ctrl \u2212)", "SP_ArrowDown", lambda: self.set_scale(self.scale - 0.1), "Make everything smaller"),
            ("z100", "100%\n(Ctrl 0)", "SP_DialogResetButton", lambda: self.set_scale(1.0), "Reset zoom")])
        r.add_group(view, "Layout", [
            ("side", "Sidebar\n(Ctrl+B)", "SP_FileDialogListView", self.toggle_sidebar, "Show or hide the module list"),
            ("rib", "Ribbon\n(Ctrl+F1)", "SP_TitleBarShadeButton", self.toggle_ribbon, "Collapse or expand the ribbon"),
            ("size", "Window\nsize", "SP_TitleBarNormalButton", self.window_size_menu, "Choose a window size")])
        r.add_group(view, "Colour", [
            ("accent", "Colour\ntheme", "SP_DesktopIcon", self.choose_accent, "Choose the accent colour")])
        r.add_group(view, "Theme", [
            ("light", "Light", "SP_DialogYesButton", lambda: self.apply_theme("light", save=True), "Light theme"),
            ("dark", "Dark", "SP_DialogNoButton", lambda: self.apply_theme("dark", save=True), "Dark theme")])
        r.add_group(view, "Window", [
            ("full", "Full screen\n(F11)", "SP_TitleBarMaxButton", self.toggle_fullscreen, "Toggle full screen (F11, Esc to leave)")])
        r.add_group(view, "Panels", [
            ("notes", "Notifications", "SP_MessageBoxInformation", self.toggle_notifications, "Toggle panel")])
        hlp = r.add_tab("Help")
        r.add_group(hlp, "Tobofry", [
            ("settings", "Settings", "SP_FileDialogDetailedView", lambda: self.goto("settings"), "Settings & Security"),
            ("update", "Check for\nupdates", "SP_BrowserReload", lambda: self.word_action("update"),
             "Check GitHub for a newer version"),
            ("about", "About", "SP_MessageBoxQuestion", self._about, "About Tobofry")])

    # ------------------------------------------------------------------ navigation
    def goto(self, key):
        for i in range(self.sidebar.count()):
            if self.sidebar.item(i).data(Qt.ItemDataRole.UserRole) == key:
                if self.sidebar.currentRow() == i:
                    self._sidebar_changed(i)
                self.sidebar.setCurrentRow(i)
                return
        if key in self.scrolls:
            self.stack.setCurrentWidget(self.scrolls[key])
            self.pages[key].refresh()
            self._update_back_bar(key)

    def _sidebar_changed(self, row):
        key = self.sidebar.item(row).data(Qt.ItemDataRole.UserRole)
        self.stack.setCurrentWidget(self.scrolls[key])
        self.pages[key].refresh()
        self._update_back_bar(key)

    def _update_back_bar(self, key):
        if getattr(self, "simple_mode", False):
            # the six steps show where you are; a tool from More tools gets a way back
            in_steps = key in ("start", "papers", "document", "review", "references", "check", "journals", "tools")
            self.back_bar.setVisible(not in_steps)
            if not in_steps:
                self.back_btn.setText("\u2039  Back to More tools")
                try:
                    self.back_btn.clicked.disconnect()
                except (RuntimeError, TypeError):
                    pass
                self.back_btn.clicked.connect(lambda: self.goto("tools"))
                self.back_lbl.setText(next((n for k, n, _ in MODULES if k == key), key))
            self.paper_bar.refresh(key)
            return
        if not getattr(self, "word_mode", False):
            self.back_bar.hide()
            return
        show = key not in ("document", "backstage")
        self.back_bar.setVisible(show)
        self.ribbon.setVisible(key != "backstage" or False)
        if show:
            name = next((n for k, n, _ in MODULES if k == key), key)
            self.back_lbl.setText(name)

    def set_doc_status(self, words, changes):
        self.doc_lbl.setText(f"{words:,} words \u00b7 {changes} changes   ")

    def word_action(self, name):
        if name == "submit":
            pg = self.pages["workflow"]
            pg.refresh()
            pg.prepare_submission()
        elif name == "update":
            self.status("Checking GitHub for a newer Tobofry...")
            threading.Thread(target=self._check_update, args=(False,), daemon=True).start()

    def set_layout(self, layout):
        """Simple (paper bar and six steps), Word-style (ribbon) or classic (sidebar); no restart needed."""
        self.cfg["ui_layout"] = layout
        config.save_config(self.cfg)
        self.simple_mode = layout == "simple"
        self.word_mode = layout in ("word", "simple")
        try:
            self.back_btn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.back_btn.setText("\u2039  Back to document")
        self.back_btn.clicked.connect(lambda: self.goto("document"))
        while self.ribbon.count():
            w = self.ribbon.widget(0)
            self.ribbon.removeTab(0)
            w.deleteLater()
        self.ribbon.buttons = {}
        self._build_word_ribbon() if self.word_mode else self._build_ribbon()
        self.file_btn.setVisible(self.word_mode)
        self.sidebar.setVisible(not self.word_mode)
        self.ribbon.set_scale(self.scale)
        self._apply_simple()
        self.goto("start" if self.simple_mode else ("document" if self.word_mode else "home"))

    def _apply_simple(self):
        s = getattr(self, "simple_mode", False)
        self.paper_bar.setVisible(s)
        self.ribbon.setVisible(not s)
        self.tabrow_w.setVisible(not s)
        if s:
            self.sidebar.setVisible(False)
            self.back_bar.hide()
        rp = self.pages.get("review")
        if rp is not None:
            rp.docpick.setVisible(not s)
            rp.title.setVisible(not s)
            rp.mic.setVisible(not s)

    def help_simple(self):
        from PySide6.QtWidgets import QMessageBox as _MB
        _MB.information(self, APP_NAME, simple.help_text())

    def _doc_do(self, fn):
        self.goto("document")
        getattr(self.pages["document"], fn)()

    def _doc_view(self, mode):
        self.goto("document")
        dp = self.pages["document"]
        if not dp.path:
            dp._need(changes=False)
            return
        if not dp.changes:
            self.status("This document has no tracked changes, so all four views look the same. Start a revision "
                        "or the Guided review to get suggestions.")
        dp.view_cb.setCurrentIndex([k for k, _ in wordshell.VIEWS].index(mode))

    def _build_word_ribbon(self):
        """Word-style tabs: Home, Review, References, Research, Data & Lab, Submit, View, Help (File is the button)."""
        r = self.ribbon
        g = lambda k: (lambda: self.goto(k))  # noqa: E731
        home = r.add_tab("Home")
        r.add_group(home, "Document", [
            ("w_open", "Open", "SP_DialogOpenButton", g("backstage"), "Open a file (recent files first)"),
            ("w_doc", "Document\nview", "SP_FileIcon", g("document"), "Your manuscript as pages"),
            ("w_word", "Edit in\nWord", "SP_FileDialogDetailedView", lambda: self._doc_do("edit_in_word"),
             "Type and format in Microsoft Word"),
            ("w_back", "Bring back\nfrom Word", "SP_ArrowBack", lambda: self._doc_do("bring_back"),
             "Add your Word edits as a new version")])
        r.add_group(home, "Project", [
            ("new", "New\nproject", "SP_FileDialogNewFolder", self.new_project_dialog, "Create a research project"),
            ("upload", "Add\nmanuscript", "SP_ArrowUp", self.pick_and_add_files, "Add a manuscript to the project"),
            ("open", "Projects", "SP_DirOpenIcon", g("projects"), "Project Manager")])
        r.add_group(home, "Tobofry", [
            ("w_wf", "Revision\nWorkflow", "SP_MediaPlay", lambda: self._doc_do("start_workflow"),
             "Word, sentence, content, literature, guideline, references - one click"),
            ("w_one", "Review one\nby one", "SP_DialogYesButton", g("review"),
             "One suggestion at a time: accept, edit or skip (also by voice)"),
            ("w_voice", "Voice\n(F2)", "SP_MediaVolume", lambda: self.toggle_voice(),
             "Talk to Tobofry: say the wake word, then e.g. 'accept it', 'read it', 'open references'"),
            ("w_lang", "Spelling &&\nGrammar", "SP_DialogApplyButton", g("language"), "Language Editor (offline)"),
            ("assistant", "AI\nAssistant", "SP_MessageBoxQuestion", g("assistant"), "Run any prompt or command"),
            ("palette", "All tools\n(Ctrl+K)", "SP_CommandLink", self.command_palette, "Find and run anything")])
        rev = r.add_tab("Review")
        r.add_group(rev, "Proofing", [
            ("w_sg", "Spelling &&\nGrammar", "SP_DialogApplyButton", g("language"), "Language Editor"),
            ("w_int", "Integrity", "SP_MessageBoxWarning", g("integrity"), "Statistics, retractions, images"),
            ("w_plag", "Similarity\ncheck", "SP_FileDialogContentsView", g("plagiarism"), "Similarity checks")])
        r.add_group(rev, "Revision", [
            ("w_one2", "Review one\nby one", "SP_DialogYesButton", g("review"), "One suggestion at a time"),
            ("w_voice2", "Voice\n(F2)", "SP_MediaVolume", lambda: self.toggle_voice(), "Talk to Tobofry"),
            ("w_start", "Start\nrevision", "SP_MediaPlay", lambda: self._doc_do("start_workflow"), "Run the workflow"),
            ("w_set", "Workflow\nsettings", "SP_FileDialogDetailedView", g("workflow"), "Steps, Auto/Manual, style"),
            ("w_mon", "Live\nmonitor", "SP_DesktopIcon", lambda: self.pages["workflow"].show_monitor(),
             "Watch the revision as it happens"),
            ("studio", "Verified\nrevision", "SP_FileIcon", g("studio"), "Manuscript Studio")])
        r.add_group(rev, "Show", [
            ("w_vc", "Colour-\ncoded", "SP_DesktopIcon", lambda: self._doc_view("colour"), "Changes coloured by type"),
            ("w_vt", "Word\nmarkup", "SP_FileDialogDetailedView", lambda: self._doc_view("tracked"), "Tracked changes"),
            ("w_vf", "Final", "SP_DialogYesButton", lambda: self._doc_view("final"), "All changes accepted"),
            ("w_vo", "Original", "SP_DialogNoButton", lambda: self._doc_view("original"), "All changes rejected")])
        r.add_group(rev, "Changes", [
            ("w_acc", "Accept", "SP_DialogApplyButton", lambda: self._doc_do("accept"), "Accept this change"),
            ("w_rej", "Reject", "SP_DialogCancelButton", lambda: self._doc_do("reject"), "Reject this change"),
            ("w_prev", "Previous", "SP_ArrowLeft", lambda: self._doc_do("prev"), "Previous change"),
            ("w_next", "Next", "SP_ArrowRight", lambda: self._doc_do("next"), "Next change")])
        r.add_group(rev, "Finish", [
            ("w_save", "Save as\nversion", "SP_DialogSaveButton", lambda: self._doc_do("save_version"),
             "Write your decisions into a new version"),
            ("w_appr", "Approve\nfinal", "SP_DialogYesButton", lambda: self._doc_do("approve"), "Approve the final version"),
            ("w_cmp", "Compare", "SP_FileDialogListView", g("compare"), "Compare two versions"),
            ("w_com", "New\ncomment", "SP_MessageBoxInformation", lambda: self._doc_do("new_comment"), "Add a comment")])
        refs = r.add_tab("References")
        r.add_group(refs, "Citations", [
            ("w_style", "Citation\nstyle", "SP_FileDialogContentsView", lambda: (self.goto("workflow"),
                                                                                self.pages["workflow"].restyle()),
             "Change the citation style of any version"),
            ("w_del", "References\nto delete", "SP_TrashIcon", lambda: (self.goto("workflow"),
                                                                         self.pages["workflow"].choose_deletions()),
             "Remove references and their citations")])
        r.add_group(refs, "Library", [
            ("refs", "Reference\nManager", "SP_FileDialogListView", g("references"), "RIS, BibTeX, Zotero, Mendeley"),
            ("lit", "Find\npapers", "SP_FileDialogContentsView", g("literature"), "Literature Intelligence"),
            ("w_pdf", "PDF\nlibrary", "SP_DirIcon", g("pdflib"), "Your papers, searchable")])
        res = r.add_tab("Research")
        r.add_group(res, "Discover", [
            ("lit2", "Literature", "SP_FileDialogContentsView", g("literature"), "Literature Intelligence"),
            ("w_sr", "Systematic\nreview", "SP_FileDialogDetailedView", g("systematic"), "PRISMA, meta-analysis"),
            ("jrnl", "Journals", "SP_FileDialogInfoView", g("journals"), "Journal Finder"),
            ("monitor", "Daily\nmonitor", "SP_BrowserReload", g("monitor"), "Daily AI Monitor")])
        r.add_group(res, "Specialist", [
            ("bio", "Bioinformatics\n&& patents", "SP_DriveNetIcon", g("bioinfo"), "Specialist databases"),
            ("w_pdf2", "PDF\nlibrary", "SP_DirIcon", g("pdflib"), "Ask your papers")])
        dl = r.add_tab("Data && Lab")
        r.add_group(dl, "Analyse", [
            ("data", "Data &&\nstatistics", "SP_DriveHDIcon", g("data"), "Data & Statistics Lab"),
            ("fig", "Figures", "SP_DesktopIcon", g("figures"), "Figures & Models Studio"),
            ("w_lab", "Lab\ntools", "SP_ComputerIcon", g("lab"), "Power, notebook, protocols, qPCR")])
        r.add_group(dl, "Present", [
            ("ppt", "Presentation", "SP_TitleBarMaxButton", g("presentation"), "Slides and graphical abstracts")])
        sub = r.add_tab("Submit")
        r.add_group(sub, "Journal", [
            ("w_sub", "Prepare\nsubmission", "SP_DialogSaveButton", lambda: self.word_action("submit"),
             "Journal-formatted package (after approval)"),
            ("jrnl2", "Find a\njournal", "SP_FileDialogInfoView", g("journals"), "Journal Finder"),
            ("w_wt", "Writing\ntools", "SP_FileDialogDetailedView", g("writing"), "Cover letters, titles, reviewer sim")])
        r.add_group(sub, "After submission", [
            ("reviewers", "Reviewer\ncomments", "SP_FileDialogDetailedView", g("editorial"), "Editorial & Peer Review"),
            ("ip", "Proposal\n&& IP", "SP_FileDialogInfoView", g("ip"), "Proposals, patents"),
            ("w_ipm", "IP\nmanager", "SP_DialogSaveButton", g("ipmanager"), "Filings and deadlines"),
            ("w_con", "Connectors", "SP_DriveNetIcon", g("connectors"), "Grammarly/Paperpal, AJE, LanguageTool")])
        view = r.add_tab("View")
        r.add_group(view, "Layout", [
            ("w_lw", "Word\nstyle", "SP_FileIcon", lambda: self.set_layout("word"), "Ribbon and document view"),
            ("w_lc", "Classic", "SP_FileDialogListView", lambda: self.set_layout("classic"), "Sidebar of all modules"),
            ("side", "Module list\n(Ctrl+B)", "SP_FileDialogListView", self.toggle_sidebar, "Show or hide all modules"),
            ("rib", "Ribbon\n(Ctrl+F1)", "SP_TitleBarShadeButton", self.toggle_ribbon, "Collapse or expand the ribbon")])
        r.add_group(view, "Zoom", [
            ("zin", "Zoom in", "SP_ArrowUp", lambda: self.set_scale(self.scale + 0.1), "Larger"),
            ("zout", "Zoom out", "SP_ArrowDown", lambda: self.set_scale(self.scale - 0.1), "Smaller"),
            ("z100", "100%", "SP_DialogResetButton", lambda: self.set_scale(1.0), "Reset zoom")])
        r.add_group(view, "Theme", [
            ("light", "Light", "SP_DialogYesButton", lambda: self.apply_theme("light", save=True), "Light theme"),
            ("dark", "Dark", "SP_DialogNoButton", lambda: self.apply_theme("dark", save=True), "Dark theme"),
            ("accent", "Colour", "SP_DesktopIcon", self.choose_accent, "Accent colour")])
        r.add_group(view, "Window", [
            ("full", "Full screen\n(F11)", "SP_TitleBarMaxButton", self.toggle_fullscreen, "F11, Esc to leave"),
            ("notes", "Notifications", "SP_MessageBoxInformation", self.toggle_notifications, "Alerts panel"),
            ("dash", "Dashboard", "SP_ComputerIcon", g("home"), "Home dashboard")])
        hlp = r.add_tab("Help")
        r.add_group(hlp, "Tobofry", [
            ("settings", "Settings", "SP_FileDialogDetailedView", g("settings"), "Settings & Security"),
            ("integrations", "Integrations", "SP_DriveCDIcon", g("integrations"), "Keys and software"),
            ("update", "Check for\nupdates", "SP_BrowserReload", lambda: self.word_action("update"), "Check GitHub"),
            ("about", "About", "SP_MessageBoxQuestion", self._about, "About Tobofry")])

    def refresh_all(self, select_upload=None):
        """Refresh the visible page now; the others a few at a time in idle moments (no freeze)."""
        cur = self.stack.currentWidget()
        later = []
        for key, w in self.pages.items():
            if key == "studio":
                w.refresh(select_upload)
            elif self.scrolls.get(key) is cur:
                w.refresh()
            else:
                later.append(w)
        self._refresh_queue = later
        if not getattr(self, "_refresh_timer", None):
            from PySide6.QtCore import QTimer
            self._refresh_timer = QTimer(self)
            self._refresh_timer.setInterval(15)
            self._refresh_timer.timeout.connect(self._refresh_next)
        self._refresh_timer.start()
        p = self.db.get_project(self.current_pid) if self.current_pid else None
        self._proj_text = f"  Project: {p['name']}" if p else "  No project open — drop a manuscript on the window"
        if not self._msg_timer.isActive():
            self.sb_proj.setText(self._proj_text)
        self.sb_ai.setText(f"AI: {self.cfg['provider']}" + ("" if self.cfg["provider"] == "No AI (checks only)" else
                                                              f" / {self.cfg['model'] or '(choose a model in Settings)'}")
                           + "   ")
        n = self.db.unread_count()
        self.bell.setText(f"Alerts ({n})" if n else "Alerts")
        self.notes.clear()
        for x in self.db.list_notifications():
            self.notes.addItem(f"{x['created'][:16]}  {x['text']}")

    def _refresh_next(self):
        q = getattr(self, "_refresh_queue", [])
        if not q:
            self._refresh_timer.stop()
            return
        w = q.pop(0)
        try:
            w.refresh()
        except Exception:  # noqa: BLE001
            pass

    def flush_refresh(self):
        """Finish any queued page refreshes now (used before reading another page's state)."""
        while getattr(self, "_refresh_queue", []):
            self._refresh_next()

    def status(self, msg):
        """Show a message in the status bar for 6 seconds (one line, never drawn over other text)."""
        self.sb_proj.setText("  " + str(msg))
        self._msg_timer.start(6000)

    def notify(self, text, level="info", pid=None):
        self.db.notify(text, level, pid)
        self.status(text)
        self.refresh_all()

    def toggle_notifications(self):
        self.dock.setVisible(not self.dock.isVisible())
        if self.dock.isVisible():
            self.db.mark_notifications_read()
            self.refresh_all()

    def apply_theme(self, name, save=False):
        QApplication.instance().setStyleSheet(stylesheet(name, self.cfg.get("accent", "Blue"), self.scale))
        self.cfg["theme"] = name
        if save:
            config.save_config(self.cfg)

    # ------------------------------------------------------------------ projects
    def open_project(self, pid, switch=True):
        for i in range(self.ptabs.count()):
            if self.ptabs.tabData(i) == pid:
                self.ptabs.setCurrentIndex(i)
                break
        else:
            p = self.db.get_project(pid)
            i = self.ptabs.addTab(p["name"])
            self.ptabs.setTabData(i, pid)
            self.ptabs.setCurrentIndex(i)
        self.current_pid = pid
        if switch:
            self.goto("papers" if getattr(self, "simple_mode", False) else "projects")
        self.refresh_all()
        self._paper_bar_refresh()

    def _tab_changed(self, i):
        if i >= 0:
            self.current_pid = self.ptabs.tabData(i)
            self.refresh_all()

    def close_project_tab(self, pid):
        for i in range(self.ptabs.count()):
            if self.ptabs.tabData(i) == pid:
                self._close_tab(i)
                return

    def _close_tab(self, i):
        self.ptabs.removeTab(i)
        if self.ptabs.count() == 0:
            self.current_pid = None
            self.refresh_all()

    def new_project_dialog(self, name=""):
        d = NewProjectDialog(self, name if isinstance(name, str) else "")
        if d.exec() != QDialog.DialogCode.Accepted or not d.name.text().strip():
            return None
        pid = self.db.create_project(d.name.text().strip(), d.desc.toPlainText().strip(), d.conf.isChecked())
        self.notify(f"Project '{d.name.text().strip()}' created.", "info", pid)
        self.open_project(pid)
        return pid

    def add_file_to_project(self, pid, path):
        uid = self.db.add_upload(pid, path)
        self.db.notify(f"Uploaded {Path(path).name} to '{self.db.get_project(pid)['name']}'.", "info", pid)
        return uid

    def add_files(self, paths, new_paper=False):
        """Adds files to the current paper as new versions (or starts a new paper). Never overwrites anything."""
        bad = [p for p in paths if Path(p).suffix.lower() not in SUPPORTED]
        paths = [p for p in paths if Path(p).suffix.lower() in SUPPORTED and Path(p).is_file()]
        if not paths:
            QMessageBox.information(self, APP_NAME, "Tobofry takes Word files (.docx), PDFs, .txt and .md files." +
                                    (f"\n\nNot added: {', '.join(Path(b).name for b in bad[:5])}" if bad else ""))
            return None
        if new_paper or not self.current_pid:
            pid = self.db.create_project(Path(paths[0]).stem)
            self.db.notify(f"Paper '{Path(paths[0]).stem}' created from {Path(paths[0]).name}.", "info", pid)
            self.open_project(pid, switch=False)
        uid, failed = None, []
        from .library import remember
        for p in paths:
            try:
                remember(p, "uploaded to a project")
                uid = self.add_file_to_project(self.current_pid, p)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{Path(p).name}: {_why(e)}")
        if failed:
            QMessageBox.warning(self, APP_NAME, "Some files could not be added:\n\n" + "\n".join(failed))
        if uid is None:
            return None
        u = self.db.get_upload(uid)
        if u["stored_path"].lower().endswith(".docx"):
            self.set_current_version(uid)
        self.refresh_all(select_upload=uid)
        self.status(f"Added {u['filename']} as version {u['version']} of '{self.db.get_project(self.current_pid)['name']}'.")
        if self.cfg.get("ui_layout", "simple") in ("simple", "word") and u["stored_path"].lower().endswith(".docx"):
            self.goto("document")
            self.pages["document"].load(u["stored_path"])
        elif self.cfg.get("ui_layout") == "classic":
            self.goto("studio")
        return uid

    # ------------------------------------------------------------------ the current paper and version
    def current_uid(self):
        """The version every screen works on: the one you chose, else the newest Word file of the paper."""
        pid = self.current_pid
        if not pid:
            return None
        ups = self.db.list_uploads(pid)
        chosen = (self.cfg.get("current_versions") or {}).get(str(pid))
        if chosen and any(u["id"] == chosen for u in ups):
            return chosen
        docx = [u for u in ups if str(u["stored_path"]).lower().endswith(".docx") and Path(u["stored_path"]).exists()]
        return docx[0]["id"] if docx else None

    def current_doc(self):
        uid = self.current_uid()
        u = self.db.get_upload(uid) if uid else None
        return u["stored_path"] if u and Path(u["stored_path"]).exists() else None

    def set_current_version(self, uid):
        u = self.db.get_upload(uid)
        if not u:
            return
        cv = dict(self.cfg.get("current_versions") or {})
        cv[str(u["project_id"])] = uid
        self.cfg["current_versions"] = cv
        config.save_config(self.cfg)
        self._paper_bar_refresh()

    def delete_version(self, uid, ask=True):
        """Deletes one stored version (to the Recycle Bin). Returns True when deleted."""
        u = self.db.get_upload(uid)
        if not u:
            return False
        if ask and QMessageBox.question(
                self, APP_NAME, f"Delete version {u['version']} ({u['filename']})?\n\nThe file goes to the Recycle "
                "Bin, so you can still restore it from there.") != QMessageBox.StandardButton.Yes:
            return False
        dp = self.pages.get("document")
        if dp is not None and dp.path and Path(dp.path) == Path(u["stored_path"]):
            dp.close_document()
        from ..services.trash import trash
        try:
            if Path(u["stored_path"]).exists():
                trash(u["stored_path"])
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"{u['filename']} could not be deleted: {_why(e)}")
            return False
        self.db.delete_upload(uid)
        cv = dict(self.cfg.get("current_versions") or {})
        if cv.get(str(u["project_id"])) == uid:
            cv.pop(str(u["project_id"]))
            self.cfg["current_versions"] = cv
            config.save_config(self.cfg)
        self.refresh_all()
        self.status(f"Version {u['version']} moved to the Recycle Bin.")
        return True

    def rename_version(self, uid):
        from PySide6.QtWidgets import QInputDialog
        u = self.db.get_upload(uid)
        if not u:
            return False
        name, ok = QInputDialog.getText(self, "Rename", "Name shown in Tobofry:", text=u["filename"])
        if ok and name.strip():
            self.db.rename_upload(uid, name.strip())
            self.refresh_all()
            return True
        return False

    def _paper_bar_refresh(self):
        pb = getattr(self, "paper_bar", None)
        if pb is not None:
            pb.refresh()

    def pick_and_add_files(self):
        files, _ = simple.pick_files(self, "Choose manuscript")
        if files:
            self.add_files(files)

    def _ribbon_revise(self):
        self.goto("studio")
        self.pages["studio"].start()

    def _open_last_results(self):
        if not self.current_pid:
            return
        for r in self.db.list_runs(self.current_pid):
            if r["out_dir"] and Path(r["out_dir"]).exists():
                open_path(r["out_dir"])
                return
        self.status("No finished revision for this project yet.")

    def _global_search(self):
        pages3.SearchDialog(self, self.search.text()).exec()

    # ------------------------------------------------------------------ keys / monitor
    def keys(self):
        c = self.cfg
        return {"ncbi_api_key": config.get_api_key(c, "ncbi"), "s2_api_key": config.get_api_key(c, "s2"),
                "lens_token": config.get_api_key(c, "lens"), "brave_key": config.get_api_key(c, "brave"),
                "serpapi_key": config.get_api_key(c, "serpapi"), "searxng_url": c.get("searxng_url", "")}

    def check_net(self):
        import threading as _t

        def work():
            was = not net.is_offline()
            net.check()
            self.upd_net.emit(was)
        _t.Thread(target=work, daemon=True).start()

    def _net_changed(self, was_online):
        on = not net.is_offline()
        self.net_lbl.setText("\u25cf Online  " if on else ("\u25cf Offline (by choice)  " if net.FORCED_OFFLINE
                                                           else "\u25cf Offline  "))
        self.net_lbl.setStyleSheet("color: #b9f6ca;" if on else "color: #ffd180;")
        self.offline = not on
        if on and not was_online:
            self.status("Back online - online checks and the daily monitor are running again.")
            self._daily_check()
        elif not on and was_online:
            self.status("Offline - Tobofry keeps working; online look-ups wait until you reconnect.")

    def tray_message(self, title, text):
        if self.tray is not None:
            self.tray.showMessage(title, text)

    def _daily_check(self):
        import datetime as _d
        today = _d.date.today().isoformat()
        if self.cfg.get("ip_last_reminder") != today:
            try:
                for r, msg in pages5.store(self).inv_alerts():
                    self.db.notify(f"Inventory: {r['name']} {msg}", "warning")
            except Exception:
                pass
            try:
                pages4.ip_reminders(self.db)
                self.cfg["ip_last_reminder"] = today
                config.save_config(self.cfg)
            except Exception:
                pass
        if net.is_offline() or self.db.last_monitor_day() == _d.date.today().isoformat() or \
                not self.db.list_watches(active_only=True):
            return
        mp = self.pages["monitor"]
        if not mp.w.busy():
            mp.run_now(quiet=True)

    # ------------------------------------------------------------------ AI
    def make_client(self, confidential=False, key=None):
        c = self.cfg
        if confidential and c["provider"] not in config.LOCAL_PROVIDERS:
            raise RuntimeError("This project is confidential: choose 'Ollama (local)', 'LM Studio (local)' or "
                               "'No AI (checks only)' in Settings & Security, or untick 'Confidential' in the "
                               "Project Manager.")
        key = key if key is not None else config.get_api_key(c, c["provider"])
        if PRESETS.get(c["provider"], {}).get("key", True) and not key:
            raise RuntimeError("No API key set for " + c["provider"] + ". Enter it in Settings & Security, or choose "
                               "'No AI (checks only)' to run the reference, citation and word-count checks without AI.")
        return make_llm(c["provider"], c["base_url"], c["model"], key, c["temperature"], c.get("max_output_tokens", 8192),
                        min_interval=c.get("ai_min_interval", -1))

    # ------------------------------------------------------------------ window mode
    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self.cfg.get("window_mode") == "maximized" else self.showNormal()
        else:
            self.showFullScreen()

    # ------------------------------------------------------------------ scale, layout, colour
    def set_scale(self, sc, save=True):
        self.scale = max(0.7, min(2.0, round(sc, 2)))
        self.cfg["ui_scale"] = int(round(self.scale * 100))
        self.ribbon.set_scale(self.scale)
        self.sidebar.setIconSize(QSize(int(18 * self.scale), int(18 * self.scale)))
        self.apply_theme(self.cfg.get("theme", "light"))
        self.status(f"Zoom {self.cfg['ui_scale']}%")
        if save:
            config.save_config(self.cfg)

    def toggle_sidebar(self):
        self.sidebar.setVisible(not self.sidebar.isVisible())

    def toggle_ribbon(self):
        self.ribbon.set_collapsed(not self.ribbon.collapsed)

    def window_size_menu(self):
        from PySide6.QtWidgets import QInputDialog
        opts = ["Fit to screen (maximized)", "Full screen", "1280 \u00d7 720", "1366 \u00d7 768", "1600 \u00d7 900",
                "1920 \u00d7 1080", "Custom..."]
        c, ok = QInputDialog.getItem(self, "Window size", "Size:", opts, 0, False)
        if not ok:
            return
        if c.startswith("Fit"):
            self.showMaximized()
        elif c == "Full screen":
            self.showFullScreen()
        elif c.startswith("Custom"):
            w, ok1 = QInputDialog.getInt(self, "Window width", "Width (pixels):", self.width(), 480, 7680)
            h, ok2 = QInputDialog.getInt(self, "Window height", "Height (pixels):", self.height(), 360, 4320)
            if ok1 and ok2:
                self.showNormal()
                self.resize(w, h)
        else:
            w, h = [int(x) for x in c.split(" \u00d7 ")]
            self.showNormal()
            self.resize(w, h)

    def choose_accent(self):
        from PySide6.QtWidgets import QInputDialog
        names = list(ACCENTS)
        c, ok = QInputDialog.getItem(self, "Colour theme", "Accent colour:", names,
                                     names.index(self.cfg.get("accent", "Blue")), False)
        if ok:
            self.cfg["accent"] = c
            self.apply_theme(self.cfg.get("theme", "light"), save=True)

    def _sidebar_icons(self):
        icons = {"home": "SP_ComputerIcon", "projects": "SP_DirIcon", "assistant": "SP_MessageBoxQuestion",
                 "prompts": "SP_FileDialogListView", "studio": "SP_FileIcon", "literature": "SP_FileDialogContentsView",
                 "journals": "SP_FileDialogInfoView", "data": "SP_DriveHDIcon", "figures": "SP_DesktopIcon",
                 "editorial": "SP_FileDialogDetailedView", "ip": "SP_DialogSaveButton", "presentation": "SP_TitleBarMaxButton",
                 "references": "SP_DirLinkIcon", "bioinfo": "SP_DriveNetIcon", "monitor": "SP_BrowserReload",
                 "collab": "SP_DirHomeIcon", "integrations": "SP_DriveCDIcon", "settings": "SP_FileDialogDetailedView"}
        glyphs = {"workflow": ("\u2192", "#283593"), "language": ("Aa", "#1565c0"), "compare": ("⇄", "#6a1b9a"), "writing": ("✎", "#2e7d32"),
                  "integrity": ("✓", "#00897b"), "plagiarism": ("%", "#c62828"), "systematic": ("Σ", "#ef6c00"),
                  "pdflib": ("P", "#b71c1c"), "lab": ("⚗", "#00838f"), "ipmanager": ("©", "#5d4037"),
                  "connectors": ("⇌", "#455a64")}
        for i in range(self.sidebar.count()):
            it = self.sidebar.item(i)
            key = it.data(Qt.ItemDataRole.UserRole)
            if key in glyphs:
                it.setIcon(_glyph_icon(*glyphs[key]))
            else:
                it.setIcon(icon(self, icons.get(key, "SP_FileIcon")))

    def command_palette(self):
        pages3.CommandPalette(self).exec()

    # ------------------------------------------------------------------ voice assistant
    voice = None
    voice_state = "off"

    def voice_on(self):
        return self.voice is not None and self.voice.state not in ("off", "error")

    def toggle_voice(self):
        from ..services import voice as V
        if self.voice is None:
            self.voice = V.VoiceAssistant(self.cfg, self)
            self.voice.state_changed.connect(self._voice_state)
            self.voice.heard.connect(self._voice_heard)
            self.voice.partial.connect(lambda t: self.sb_proj.setText("  \u201c" + t + "\u201d"))
            self.voice.command.connect(self._voice_command)
        if self.voice_on():
            self.voice.stop()
            return
        if not self.voice.start():
            msg = self.voice_msg if hasattr(self, "voice_msg") else ""
            from PySide6.QtWidgets import QMessageBox
            if "voice model" in msg and V.engine_available():
                if QMessageBox.question(self, "Tobofry", msg + "\n\nDownload it now (about 40 MB, one time)?") \
                        == QMessageBox.StandardButton.Yes:
                    self.goto("settings")
                    box = getattr(self.pages["settings"], "voicebox", None)
                    if box is not None:
                        box.install()
                return
            QMessageBox.information(self, "Tobofry", msg or "Voice could not start.")
            return
        rp = self.pages.get("review")
        if rp is not None and rp.o_voice.isChecked():
            self.voice.review_mode = True
        self.say(f"Voice is on. Say {self.voice.wake_words()[0]}, then your command. Say what can I say for help.")

    def say(self, text):
        if self.voice is not None and self.voice_on():
            self.voice.say(text)
        if text:
            self.status(text if len(text) < 160 else text[:157] + "...")

    def _voice_state(self, st, msg):
        self.voice_state, self.voice_msg = st, msg
        rp = self.pages.get("review")
        if rp is not None:
            rp.mic_state(st, msg)
        if msg:
            self.status(msg)

    def _voice_heard(self, text):
        rp = self.pages.get("review")
        if rp is not None:
            rp.show_heard(text)
        self.status("\u201c" + text + "\u201d")

    def current_page_key(self):
        cur = self.stack.currentWidget()
        return next((k for k, w in self.scrolls.items() if w is cur), "")

    def _voice_command(self, intent):
        """Runs a spoken command on the screen you are on, or in the app."""
        from ..services import language as L, voice_intents as VI
        key = self.current_page_key()
        page = self.pages.get(key)
        a = intent.action
        try:
            if a == "open":
                self.goto(intent.text)
                name = next((n for k, n, _ in MODULES if k == intent.text), intent.text)
                return self.say(f"Opening {name}.")
            if a in ("start", "finish", "accept_all", "clarity", "research", "next_study", "next_sentence",
                     "previous_sentence", "choose", "edit", "edit_open", "undo") and key != "review" and \
                    (a == "start" or getattr(self.pages["review"], "g", None) is not None):
                self.goto("review")
                page = self.pages["review"]
                key = "review"
            if page is not None and hasattr(page, "voice") and page.voice(intent):
                return
            if key == "document" and a in ("accept", "reject", "next", "previous"):
                dp = self.pages["document"]
                if dp.path and dp.changes:
                    {"accept": dp.accept, "reject": dp.reject, "next": dp.next, "previous": dp.prev}[a]()
                    row = dp.slist.currentRow()
                    if 0 <= row < len(dp.changes):
                        return self.say(wordshell.describe_change(dp.changes[row]))
                    return
            if a == "define" and intent.text:
                d = L.lookup(intent.text)
                sense = next(iter(d.get("senses") or []), None)
                return self.say(f"{intent.text}: {sense['definition']}" if sense else
                                f"I don't have a meaning for {intent.text}.")
            if a == "alternatives" and intent.text:
                d = L.lookup(intent.text)
                alts = (d.get("synonyms") or [])[:6]
                return self.say(f"Other words for {intent.text}: " + ", ".join(alts) if alts else
                                f"I found no other words for {intent.text}.")
            if a == "spell" and intent.text:
                w = intent.text.split()[0]
                return self.say(w + ": " + ", ".join(w.upper()))
            if a == "read":
                return self.say("Open a document or start Review one by one, and I will read it to you.")
            if a == "chat":
                return self._voice_chat(intent.heard)
            if a in ("accept", "reject", "next", "previous", "edit", "choose", "undo", "finish", "clarity",
                     "research", "accept_all", "edit_open"):
                return self.say("Say start review, or open Review one by one, first.")
            self.say(VI.HELP)
        except Exception as e:  # noqa: BLE001
            self.say(f"Sorry, that did not work: {str(e).splitlines()[0][:120]}")

    def _voice_chat(self, heard):
        """Anything that is not a command: your AI provider answers (and may do one action)."""
        from ..services import voice_intents as VI
        if self.cfg.get("provider") == "No AI (checks only)":
            return self.say("I only know commands without an AI provider. Say what can I say for the list, or set an "
                            "AI provider in Settings.")
        try:
            client = self.make_client()
        except Exception:  # noqa: BLE001
            return self.say("No AI provider is set up. Say what can I say for the commands I know.")
        page = self.pages.get(self.current_page_key())
        ctx = page.context() if page is not None and hasattr(page, "context") else {"screen": self.current_page_key()}
        system, user = VI.ai_prompt(heard, ctx)
        self.say("Let me think.")

        def done(data):
            data = data or {}
            if data.get("say"):
                self.say(str(data["say"]))
            act = str(data.get("action") or "none")
            if act not in ("none", "chat", "") and act in {a for _, a, _ in VI.RULES} | {"open"}:
                self._voice_command(VI.Intent(act, text=str(data.get("text") or ""), heard=heard))

        from ..core.providers import chat_json
        from .pages2 import Worker
        self._voice_worker = Worker(self.pages["settings"], done,
                                    on_fail=lambda m: self.say("The AI did not answer: " + m[:120]))
        self._voice_worker.start(lambda: chat_json(client, system, user))

    def keyPressEvent(self, e):
        from PySide6.QtCore import Qt as _Qt
        ctrl = bool(e.modifiers() & _Qt.KeyboardModifier.ControlModifier)
        if e.key() == _Qt.Key.Key_F2:
            self.toggle_voice()
        elif ctrl and e.key() == _Qt.Key.Key_K:
            self.command_palette()
        elif ctrl and e.key() == _Qt.Key.Key_F:
            self._global_search()
        elif ctrl and e.key() in (_Qt.Key.Key_Plus, _Qt.Key.Key_Equal):
            self.set_scale(self.scale + 0.1)
        elif ctrl and e.key() == _Qt.Key.Key_Minus:
            self.set_scale(self.scale - 0.1)
        elif ctrl and e.key() == _Qt.Key.Key_0:
            self.set_scale(1.0)
        elif ctrl and e.key() == _Qt.Key.Key_B:
            self.toggle_sidebar()
        elif ctrl and e.key() == _Qt.Key.Key_F1:
            self.toggle_ribbon()
        elif e.key() == _Qt.Key.Key_F11:
            self.toggle_fullscreen()
        elif e.key() == _Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------------ drag and drop
    def _hook_drops(self):
        """Text boxes take drops themselves; let a Word file dropped on them be added as a paper instead."""
        from PySide6.QtWidgets import QAbstractScrollArea, QLineEdit as _LE, QPlainTextEdit, QTextEdit
        for wdg in self.findChildren(QTextEdit) + self.findChildren(QPlainTextEdit) + self.findChildren(_LE):
            if not wdg.acceptDrops() or wdg.isReadOnly():
                continue                                    # read-only boxes pass drops on to the window anyway
            target = wdg.viewport() if isinstance(wdg, QAbstractScrollArea) else wdg
            target.installEventFilter(self)

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        t = e.type()
        if t in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            try:
                md = e.mimeData()
                files = [u.toLocalFile() for u in md.urls()] if md is not None and md.hasUrls() else []
            except Exception:  # noqa: BLE001
                files = []
            files = [f for f in files if f and f.lower().endswith(SUPPORTED)]
            if files and obj.isWidgetType() and obj.window() is self and not getattr(obj, "own_drop", False):
                if t == QEvent.Type.Drop:
                    e.acceptProposedAction()
                    from PySide6.QtCore import QTimer as _T
                    _T.singleShot(0, lambda fs=files: self.add_files(fs))
                else:
                    e.acceptProposedAction()
                return True
        return super().eventFilter(obj, e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(SUPPORTED) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_files([u.toLocalFile() for u in e.mimeData().urls()])

    # ------------------------------------------------------------------ updates
    def _check_update(self, silent):
        try:
            self.upd.found.emit(updater.check_latest(self.cfg.get("update_repo", "")), silent)
        except Exception as e:
            self.upd.failed.emit(str(e), silent)

    def _update_failed(self, msg, silent):
        if not silent:
            QMessageBox.information(self, APP_NAME, f"Could not check for updates:\n{msg}")

    def _update_found(self, info, silent):
        if not info["newer"]:
            if not silent:
                QMessageBox.information(self, APP_NAME, f"You have the latest version ({__version__}).")
            return
        self.db.notify(f"Tobofry {info['version']} is available.", "info")
        self.refresh_all()
        if QMessageBox.question(self, APP_NAME, f"Tobofry {info['version']} is available (you have {__version__}).\n\n"
                                f"{info['notes'][:800]}\n\nDownload, verify and install it now? Tobofry will restart."
                                ) != QMessageBox.StandardButton.Yes:
            return
        if not updater.is_frozen():
            QMessageBox.information(self, APP_NAME, "Running from source: update with git pull instead.")
            return
        from .pages2 import Worker

        def done(new):
            try:
                self.db.audit("update installed", {"version": info["version"]}, module="Settings & Security")
                updater.install_and_restart(new)
                QApplication.instance().quit()
            except Exception as e:
                QMessageBox.warning(self, APP_NAME, f"Update failed:\n{e}")
        self._upd_worker = Worker(self.pages["settings"], done)
        self.status("Downloading the update in the background...")
        self._upd_worker.start(lambda: updater.download_and_verify(info))

    def _about(self):
        from PySide6.QtWidgets import QTabWidget, QTextBrowser, QVBoxLayout

        from .. import legal
        d = QDialog(self)
        d.setWindowTitle(f"About {APP_NAME}")
        d.resize(820, 600)
        lay = QVBoxLayout(d)
        tabs = QTabWidget()
        about = QTextBrowser()
        about.setOpenExternalLinks(True)
        logo = config.resource_path("assets/tobofry_64.png")
        img = f'<img src="{logo.as_posix()}" width="64" height="64">' if logo.exists() else ""
        about.setHtml(f"{img}<h2>Tobofry {__version__}</h2>"
                      f"<p><b>Created by {CREATOR}</b><br>{COPYRIGHT}. All rights reserved.</p>"
                      "<p>AI research workstation: projects, verified manuscript revision, AI assistant and "
                      "commands, prompt library, literature and journals, references, statistics, figures, "
                      "peer review, proposals and IP drafts, presentations, bioinformatics and patents, "
                      "daily monitor, collaboration and integrations. Every module is always available.</p>"
                      "<p>Tobofry includes open-source components used under their own licences: see the "
                      "<b>Third-party notices</b> tab.</p>"
                      f"<p>Data folder: {config.app_dir()}<br>Projects: {self.cfg['projects_root']}</p>")
        lic = QTextBrowser()
        lic.setPlainText(legal.LICENSE)
        notices = QTextBrowser()
        notices.setOpenExternalLinks(True)
        notices.setMarkdown(legal.NOTICES)
        tabs.addTab(about, "About")
        tabs.addTab(lic, "Licence")
        tabs.addTab(notices, "Third-party notices")
        rdict = QTextBrowser()
        try:
            from ..services import research_dict as RD
            rows = RD.sources()
            rdict.setHtml("<h3>Research dictionary</h3><p>" + RD.credits_text() + "</p>" + (
                "<table cellpadding='4'><tr><th align='left'>Source</th><th>Version</th><th>Words</th><th>Terms</th>"
                "<th align='left'>Licence</th></tr>" + "".join(
                    f"<tr><td>{r['name']}</td><td>{r['version']}</td><td align='right'>{r['words']:,}</td>"
                    f"<td align='right'>{r['terms']:,}</td><td>{r['licence']}</td></tr>" for r in rows) + "</table>"
                if rows else ""))
        except Exception as e:  # noqa: BLE001
            rdict.setPlainText(f"Research dictionary not available: {e}")
        tabs.addTab(rdict, "Research dictionary")
        priv = QTextBrowser()
        priv.setPlainText(legal.PRIVACY)
        tabs.addTab(priv, "Privacy")
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.exec()

    def closeEvent(self, e):
        try:
            from ..services import ltpack
            ltpack.stop()
        except Exception:
            pass
        sp = self.pages.get("settings")
        try:
            saved = config.load_config()
            key_now = sp.key.text().strip()
            unsaved = (sp.provider.currentText() != saved.get("provider") or sp.model.text().strip() != saved.get("model")
                       or key_now != (config.get_api_key(saved, sp.provider.currentText()) or ""))
        except Exception:
            unsaved = False
        if unsaved:
            ans = QMessageBox.question(self, APP_NAME, "Your AI settings (provider, model or key) have changes that are "
                                       "not saved. Save them before closing?",
                                       QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                       QMessageBox.StandardButton.Cancel)
            if ans == QMessageBox.StandardButton.Cancel:
                e.ignore()
                return
            if ans == QMessageBox.StandardButton.Save:
                sp.save()
            else:
                self.cfg.update(provider=saved.get("provider"), base_url=saved.get("base_url"), model=saved.get("model"))
        try:
            self.cfg["sidebar_width"] = self.body_split.sizes()[0]
            config.save_config(self.cfg)
        except Exception:
            pass
        st = self.pages["studio"]
        if st.worker and st.worker.is_alive():
            if QMessageBox.question(self, APP_NAME, "A revision is running. Quit anyway?") != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            st.cancel_ev.set()
        e.accept()
