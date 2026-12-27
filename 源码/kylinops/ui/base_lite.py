# -*- coding: utf-8 -*-
"""精简版 BaseModule —— 供「主程序之外的独立窗口」使用。

为什么需要它：ui/modules.py 里除了 BaseModule 还塞着 11 个只跑银河麒麟的页面，
文件顶部 import 了 grp / pwd 这类 Linux 专有模块。在 Windows 上单独验证某一页
（比如「一键备份」）时，那行 import 会直接失败。这里把 BaseModule 的那套骨架
单独拎出来，接口与 ui/modules.py:BaseModule 一致：
    ctx/mode/header/bar/content/content_lay/log/body_split
    add_action()/add_stretch()/build_actions()/build_extra()/refresh()/logi()/ask()
"""

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget

from .widgets import FlowLayout, LogPanel, PageHeader, fit_button


class BaseModule(QWidget):
    key = ''
    title = '模块'
    subtitle = ''
    columns = []
    widths = []

    def __init__(self, ctx, parent=None):
        super(BaseModule, self).__init__(parent)
        self.ctx = ctx
        self.mode = getattr(ctx, 'mode', 'light')
        self.setObjectName('Page')
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(22, 16, 22, 14)
        self.root.setSpacing(10)

        self.header = PageHeader(self.title, self.subtitle, self.mode, [])
        self.root.addWidget(self.header)

        self.bar = FlowLayout(hspacing=8, vspacing=8)
        self.root.addLayout(self.bar)

        self.content = QWidget()
        self.content_lay = QVBoxLayout(self.content)
        self.content_lay.setContentsMargins(0, 0, 0, 0)
        self.content_lay.setSpacing(8)

        self.table_card = None
        self.table = None

        self.log = LogPanel(self.mode)
        self.log.setMinimumHeight(LogPanel.MIN_HEIGHT)
        self.log.setMaximumHeight(LogPanel.MAX_HEIGHT)

        self.body_split = QSplitter(Qt.Vertical)
        self.body_split.setObjectName('LogSplit')
        self.body_split.setChildrenCollapsible(False)
        self.body_split.setHandleWidth(8)
        self.body_split.addWidget(self.content)
        self.body_split.addWidget(self.log)
        self.body_split.setStretchFactor(0, 4)
        self.body_split.setStretchFactor(1, 1)
        self.body_split.setSizes([640, LogPanel.DEFAULT_HEIGHT])
        self._log_default_applied = False
        self.root.addWidget(self.body_split, 1)

        self.build_actions()
        self.build_extra()
        QTimer.singleShot(30, self.refresh)

    def showEvent(self, event):
        super(BaseModule, self).showEvent(event)
        if not self._log_default_applied:
            self._log_default_applied = True
            QTimer.singleShot(0, self._apply_default_log_height)

    def _apply_default_log_height(self):
        try:
            h = self.body_split.height()
            if h <= 0:
                return
            target = min(LogPanel.DEFAULT_HEIGHT, max(LogPanel.MIN_HEIGHT, h - 200))
            self.body_split.setSizes([max(1, h - target), target])
        except RuntimeError:
            pass

    def add_action(self, text, handler, primary=False, danger=False):
        b = QPushButton(text)
        if primary:
            b.setObjectName('Primary')
        if danger:
            b.setObjectName('Danger')
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(handler)
        fit_button(b)
        self.bar.addWidget(b)
        return b

    def add_stretch(self):
        self.bar.addStretch(1)

    def build_actions(self):
        pass

    def build_extra(self):
        pass

    def refresh(self):
        pass

    def logi(self, msg, level='info'):
        self.log.append(msg, level)

    def ask(self, text, title='请确认'):
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes
