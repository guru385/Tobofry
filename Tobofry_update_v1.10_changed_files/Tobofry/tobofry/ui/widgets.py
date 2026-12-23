"""Shared widgets: Office-style ribbon, stat cards, page header, helpers."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QMenu, QFrame, QHBoxLayout, QLabel, QStyle, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)


def icon(widget, name):
    return widget.style().standardIcon(getattr(QStyle.StandardPixmap, name))


def open_path(p):
    try:
        from .library import remember
        remember(p)
    except Exception:  # noqa: BLE001
        pass
    p = str(p)
    if os.name == "nt":
        os.startfile(p)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))


class Ribbon(QTabWidget):
    """Tabs of grouped large tool buttons, like Microsoft Office."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ribbon")
        self.setDocumentMode(True)
        self.setFixedHeight(142)
        self.buttons = {}
        self.collapsed = False
        self._scale = 1.0
        self.tabBarClicked.connect(lambda *_: self.collapsed and self.set_collapsed(False))

    def set_scale(self, sc):
        self._scale = sc
        for b in self.buttons.values():
            b.setIconSize(QSize(int(28 * sc), int(28 * sc)))
            b.setMinimumWidth(int(72 * sc))
            b.setMinimumHeight(int(78 * sc))
        self.set_collapsed(self.collapsed)

    def set_collapsed(self, c):
        self.collapsed = c
        self.setFixedHeight(int(34 * self._scale) if c else int(142 * self._scale))

    def add_tab(self, title):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 4, 6, 2)
        lay.setSpacing(0)
        lay.addStretch(1)
        self.addTab(w, title)
        return w

    def add_group(self, tab, title, items):
        """items: list of (key, text, icon_name, callback, tooltip)."""
        grp = QFrame()
        grp.setObjectName("ribbonGroup")
        v = QVBoxLayout(grp)
        v.setContentsMargins(6, 0, 10, 0)
        v.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(2)
        for key, text, icon_name, cb, tip in items:
            b = QToolButton()
            b.setText(text)
            b.setIcon(icon(self, icon_name))
            b.setIconSize(QSize(28, 28))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setMinimumWidth(72)
            b.setMinimumHeight(78)
            b.setToolTip(tip or text)
            b.clicked.connect(cb)
            row.addWidget(b)
            self.buttons[key] = b
        v.addLayout(row)
        lab = QLabel(title)
        lab.setObjectName("ribbonGroupLabel")
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(lab)
        lay = tab.layout()
        lay.insertWidget(lay.count() - 1, grp)
        return grp


class Card(QFrame):
    def __init__(self, label, value="0"):
        super().__init__()
        self.setObjectName("card")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        self.value = QLabel(str(value))
        self.value.setObjectName("cardValue")
        lab = QLabel(label)
        lab.setObjectName("cardLabel")
        v.addWidget(self.value)
        v.addWidget(lab)

    def set(self, value):
        self.value.setText(str(value))


def page_header(title, subtitle=""):
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 6)
    t = QLabel(title)
    t.setObjectName("pageTitle")
    v.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setObjectName("pageSub")
        s.setWordWrap(True)
        v.addWidget(s)
    return w


def page(title, subtitle=""):
    """A page widget with a header and a vertical layout; returns (widget, layout)."""
    w = QWidget()
    w.setObjectName("page")
    v = QVBoxLayout(w)
    v.setContentsMargins(24, 18, 24, 18)
    v.setSpacing(10)
    v.addWidget(page_header(title, subtitle))
    return w, v


MENU_HOOK = None      # tests: a function(menu) called instead of showing the menu


def popup(menu, pos):
    """Shows a right-click menu (tests replace it through MENU_HOOK)."""
    if MENU_HOOK is not None:
        return MENU_HOOK(menu)
    return menu.exec(pos)


def context_menu(view, actions):
    """Right-click menu on a list/table. actions: list of (label, fn) or None for a separator.
    fn receives nothing; read the current selection inside it."""
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def show(pos):
        m = QMenu(view)
        for a in actions:
            if a is None:
                m.addSeparator()
                continue
            act = QAction(a[0], m)
            act.triggered.connect(a[1])
            m.addAction(act)
        popup(m, view.viewport().mapToGlobal(pos))
    view.customContextMenuRequested.connect(show)


def smooth_scrolling(root):
    """Pixel scrolling for every list and table under root."""
    for v in root.findChildren(QAbstractItemView):
        v.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        v.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
