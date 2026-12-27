# -*- coding: utf-8 -*-
"""一键备份 —— 独立窗口（只练这一个模块，不启动整套运管）。

用途：
  1. 在麒麟机器上单看这一页（不进主程序也能演示、练手）；
  2. 在 Windows 电脑上验证本模块的界面与备份引擎（本文件与 backup.py 都是跨平台的，
     core.py 也已做成 Windows 可导入）。

用法：
  麒麟：  python3 一键备份-独立窗口.py
  Windows：python 一键备份-独立窗口.py     （需 pip install PyQt5）
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for cand in (HERE, os.path.join(HERE, '源码'), os.path.dirname(HERE)):
    if os.path.isdir(os.path.join(cand, 'kylinops')):
        sys.path.insert(0, cand)
        break

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget

from kylinops.theme import stylesheet
from kylinops.ui.backup_page import BackupModule


class MiniCtx(object):
    """主程序里的 ctx 有很多东西，这一页只用到主题；其余留空占位。"""

    def __init__(self, mode='light'):
        self.mode = mode
        self.app = None
        self.sys = None
        self.config = {}
        self.tasks = None


class MiniWindow(QMainWindow):
    def __init__(self, mode='light'):
        super(MiniWindow, self).__init__()
        self.setWindowTitle('麒麟运管 · 一键备份（独立窗口）')
        self.setStyleSheet(stylesheet(mode))
        self.setObjectName('Window')
        host = QWidget()
        host.setObjectName('Page')
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        self.page = BackupModule(MiniCtx(mode))
        lay.addWidget(self.page)
        self.setCentralWidget(host)
        self.resize(1280, 860)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('麒麟运管-一键备份')
    mode = 'dark' if '--dark' in sys.argv else 'light'
    win = MiniWindow(mode)
    win.show()
    if '--screenshot' in sys.argv:
        # 自动截一张存到当前目录，方便没显示器时验收
        from PyQt5.QtCore import QTimer

        def shot():
            png = os.path.join(os.getcwd(), '独立窗口-一键备份.png')
            win.grab().save(png)
            print('SHOT=%s' % png)
            app.quit()

        QTimer.singleShot(9000, shot)
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
