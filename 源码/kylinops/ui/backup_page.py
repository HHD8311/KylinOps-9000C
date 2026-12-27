# -*- coding: utf-8 -*-
"""一键备份（界面模块）。

给"第一次用麒麟"的人看的：一张页面上只讲三步——
    第一步 选内容（三个现成方案，勾选可见）
    第二步 选存哪儿（自动列出数据分区 / U 盘，并算够不够）
    第三步 点开始（进度条 + 每一步在干什么，附恢复说明）

引擎在同目录上一层的 backup.py，纯标准库；本文件只负责界面。
"""

import os
import threading
import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog,
                             QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea,
                             QSizePolicy, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser,
                             QVBoxLayout, QWidget)

from .. import backup, core
from ..theme import c
try:
    from .modules import BaseModule          # 主程序里跑：用完整 BaseModule
except Exception:                            # 单独在 Windows 上跑这一页时（modules 里有 grp/pwd）
    from .base_lite import BaseModule
from .widgets import fit_button

RECOVER_HTML = u"""
<style>
 h3 { margin: 14px 0 6px 0; }
 p, li { line-height: 170%; }
 code { background: #F1F2F4; padding: 1px 5px; border-radius: 3px; }
 .warn { padding: 10px 12px; border-left: 3px solid #E45B5B; background: #FDF0F0; }
 .tip  { padding: 10px 12px; border-left: 3px solid #2FB37B; background: #EAF8F1; }
</style>
<h3>先看这里：软件里就能还原</h3>
<div class="tip">切到「② 还原（放回去）」页，选包 → 它会逐项告诉你「会新增 / 会覆盖 / 已经一样」→ 勾要还原的 → 点开始。
覆盖前会自动把本机原来的文件留一份底，放在 <b>备份位置/_还原前原文件/时间戳/</b> 下面。
下面这些命令，是<b>软件打不开</b>（比如系统已经进不去）时的兜底做法。</div>

<h3>情况一：只丢了一个文件或一个文件夹（最常见）</h3>
<ol>
  <li>打开「备份」所在的文件夹，<b>双击</b>那个 <code>.tar.gz</code> 文件——麒麟的文件管理器可以直接打开它，
      你会像看普通文件夹一样看到「桌面 / 文档 / 图片……」。</li>
  <li>找到要的东西，<b>拖到桌面上</b>即可。这一步不覆盖任何系统文件，最安全。</li>
</ol>
<div class="tip">找不到东西在哪：先看包里的 <b>备份说明.txt</b> 和 <b>清单.json</b>，里面逐项写了备份了哪些目录、多大、多少文件。</div>

<h3>情况二：整台电脑重装完了，想把东西全搬回来</h3>
<ol>
  <li>把备份文件拷到新系统里（U 盘 / 移动硬盘都行），确认它不是在系统盘上。</li>
  <li>打开终端，执行（把文件名换成你自己的）：<br>
      <code>sudo tar -xzf 备份-kylin-20261227-101530.tar.gz -C /</code></li>
  <li>家目录的文件会回到原来位置，但"属主"会变成 root，你自己反而打不开，需要改回来：<br>
      <code>sudo chown -R 你的用户名:你的用户名 /home/你的用户名</code></li>
  <li>如果连系统配置一起恢复了（<code>etc/</code> 开头那些），<b>重启一次</b>；
      共享、Wi-Fi、打印机一般就回到备份时的样子。</li>
</ol>
<div class="warn">整份恢复会<b>覆盖同名文件</b>。不确定就先只解压到家目录以外的地方看一遍：
  <code>sudo tar -xzf 备份.tar.gz -C /tmp/看看</code></div>

<h3>情况三：换了另一台麒麟电脑</h3>
<ol>
  <li>先在新电脑上建一个<b>同名账号</b>（系统设置 → 用户），否则家目录路径对不上。</li>
  <li>按情况二恢复；配置类文件（etc/）建议只用来看，不要整份覆盖——
      两台机器的网卡、显卡、分区名往往不同，直接覆盖可能开不了机。</li>
</ol>

<h3>怎么确认备份是好的</h3>
<ol>
  <li>备份目录里除了 <code>.tar.gz</code>，还会有一个 <code>.tar.gz.sha256</code>——这是文件的"指纹"。</li>
  <li>在终端里 <code>cd</code> 到备份目录，执行 <code>sha256sum -c 备份文件.tar.gz.sha256</code>，
      显示 <b>OK</b> 就说明文件没坏、也没被人改过。</li>
</ol>

<h3>多久备份一次（小白版建议）</h3>
<ul>
  <li>平时：每周点一次「① 只备份我的文件」，花几分钟，不用管。</li>
  <li>动系统之前（装驱动、改共享、改分区、重装）：先点「② 我的文件 + 系统配置」。</li>
  <li>备份至少留两份，其中一份<b>不在这台电脑的硬盘上</b>（U 盘 / 移动硬盘 / 单位服务器）。</li>
</ul>
"""

FAQ_HTML = u"""
<style>
 h3 { margin: 14px 0 6px 0; }
 p, li { line-height: 170%; }
 .warn { padding: 10px 12px; border-left: 3px solid #E45B5B; background: #FDF0F0; }
</style>
<h3>Q1 备份到哪儿最安全？</h3>
<p>顺序是：<b>另一块硬盘 / U 盘 &gt; 数据分区（/data） &gt; 家目录</b>。
   放在和系统同一个盘上，盘一坏，系统和备份一起没。</p>

<h3>Q2 备份能不能存在我自己选的地方？</h3>
<p>能，三种选法都行：<b>下拉里挑现成的</b>（会自动算还剩多少空间）、点<b>「选择文件夹…」</b>自己点一个、
或者<b>直接把路径粘进框里</b>（比如 <code>/data/备份</code>、U 盘路径 <code>/media/kylin/U盘名/备份</code>）。
粘进去它会当场检查：文件夹在不在、有没有写权限、空间够不够，不合格会红字写清原因。
上次用的位置会记住，下次打开直接就是它。</p>

<h3>Q3 备份怎么放回去？不用敲命令吗？</h3>
<p>不用。「② 还原（放回去）」选包后，它会逐项对比本机，标出
<b>会新增 / 会覆盖（先留底）/ 已经一样（跳过）</b>，你勾要还原的点开始就行。
被覆盖的原文件会先复制到「备份位置/_还原前原文件/时间戳/原路径」，想反悔就用那份盖回去。
只想看看包里有什么，可以选「试还原」，解到另一个文件夹，本机一个文件都不动。</p>

<h3>Q4 为什么有的项目是灰的、勾不上？</h3>
<p>灰色表示"这台电脑上没找到这个目录"——通常是没装那个软件（比如没装微信就没有微信记录）。
   它能被备份的前提是先存在。</p>

<h3>Q3 备份要多久？会占多少空间？</h3>
<p>界面上会先算好：<b>预计大小</b> 和 <b>目标剩余空间</b>。
   一般"我的文件"几分钟就完；几个 G 的视频会久一点；点「停止」会立刻中止，并且不会留下半截文件。</p>

<h3>Q4 备份会改我的系统吗？</h3>
<p>不会。它只<b>读</b>你的文件、打包成一个压缩包，不改任何设置。
   唯一的写操作是在你选的位置新建备份文件（和一份 .sha256 指纹文件）。</p>

<h3>Q5 提示"空间不够"怎么办？</h3>
<p>换一个位置：插上 U 盘，在"存到哪儿"里选 U 盘；或者在列表里取消勾选「视频」这种大块头。</p>

<h3>Q6 备份文件能删吗？</h3>
<p>能。删之前确认你已经有一份更新的备份。<b>删除操作只影响备份文件，不动你的原始文件</b>。</p>

<h3>Q7 备份包里有私人文件，安全吗？</h3>
<p>包里的文件没有加密。放 U 盘、移动硬盘、单位内网服务器都行，
   <b>不要</b>随手发给别人，也不要用聊天工具传来传去。</p>

<h3>Q8 这和「系统还原点」有什么区别？</h3>
<p>「系统还原点」只存<b>几百 KB 的配置文件</b>，用来把改坏的系统设置回滚；
   本页的「一键备份」存的是<b>你的文件本体</b>（照片、文档、聊天记录），量大、能带走。
   重装系统前两个都做一遍最稳。</p>
"""


class BackupModule(BaseModule):
    key = 'backup'
    title = '一键备份'
    subtitle = '三步走：选内容 → 选存哪儿（下拉 / 选文件夹 / 手打路径都行）→ 打包。要放回去就切到「② 还原」，' \
               '它会告诉你哪些会新增、哪些会覆盖，覆盖前自动留底'

    def build_actions(self):
        self.btn_start = self.add_action('开始备份', self._start, primary=True)
        self.btn_stop = self.add_action('停止', self._stop)
        self.btn_stop.setEnabled(False)
        self.add_action('重新统计大小', self.refresh)
        self.add_stretch()
        self.add_action('还原向导', self._goto_restore)
        self.add_action('打开备份文件夹', self._open_dest)
        self.add_action('分情况说明', self._recover_dialog)

    # ------------------------------------------------------------ 界面
    def build_extra(self):
        self._items = []
        self._preset = 'home'
        self._dest = ''
        self._dest_ok = False
        self._cancel = None
        self._running = False
        self._prog = {'stage': '', 'done': 0, 'total': 1, 'label': ''}
        self._result = None
        # 还原用
        self._rs_path = ''
        self._rs_rows = []
        self._rs_plan = None
        self._rs_running = False
        self._rs_cancel = None
        self._rs_prog = {'done': 0, 'total': 1, 'label': ''}

        self.tabs = QTabWidget()
        self.tabs.setObjectName('BackupTabs')
        self.content_lay.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_start_tab(), '① 开始备份')
        self.tabs.addTab(self._build_restore_tab(), '② 还原（放回去）')
        self.tabs.addTab(self._build_history_tab(), '③ 我的备份')
        self.tabs.addTab(self._build_faq_tab(), '④ 常见问题')

    def _panel(self):
        f = QFrame()
        f.setObjectName('Panel')
        return f

    def _build_start_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 8, 0, 0)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        self.scroll_area = scroll
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 2, 10, 2)
        lay.setSpacing(10)

        # ---- 三步说明
        step = self._panel()
        sv = QHBoxLayout(step)
        sv.setContentsMargins(16, 12, 16, 12)
        sv.setSpacing(14)
        for no, title, desc in (('1', '选内容', '第一次选①就行'),
                                ('2', '选存哪儿', '有 U 盘优先插 U 盘'),
                                ('3', '点开始备份', '进度条跑完就好了')):
            box = QVBoxLayout()
            t = QLabel('%s. %s' % (no, title))
            t.setStyleSheet('font-size:15px;font-weight:600;')
            d = QLabel(desc)
            d.setObjectName('Muted')
            d.setWordWrap(True)
            box.addWidget(t)
            box.addWidget(d)
            sv.addLayout(box, 1)
        lay.addWidget(step)

        # ---- 方案
        cap = QLabel('第一步：选备份内容')
        cap.setObjectName('PageTitle')
        lay.addWidget(cap)

        self.preset_group = QButtonGroup(self)
        self.preset_buttons = {}
        row = QHBoxLayout()
        row.setSpacing(10)
        for key in backup.PRESET_ORDER:
            info = backup.PRESETS[key]
            b = QPushButton()
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(78)
            b.setText('%s\n%s' % (info['title'], info['hint']))
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setStyleSheet(self._preset_style())
            b.clicked.connect(lambda _=False, k=key: self._choose_preset(k))
            self.preset_group.addButton(b)
            self.preset_buttons[key] = b
            row.addWidget(b, 1)
        lay.addLayout(row)
        self.preset_buttons['home'].setChecked(True)

        self.preset_desc = QLabel(backup.PRESETS['home']['desc'])
        self.preset_desc.setWordWrap(True)
        self.preset_desc.setObjectName('SubTitle')
        lay.addWidget(self.preset_desc)

        # ---- 内容表
        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(['备份', '内容', '在哪儿', '大小', '说明'])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionMode(QTableWidget.NoSelection)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.setAlternatingRowColors(True)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl.setColumnWidth(0, 52)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        self.tbl.setMinimumHeight(168)
        self.tbl.itemChanged.connect(self._item_changed)
        lay.addWidget(self.tbl, 1)

        tip = QLabel('灰色 = 这台电脑上没有这个目录（没装对应软件），不用管；勾掉某一项，这次就不备份它。')
        tip.setObjectName('Muted')
        tip.setWordWrap(True)
        lay.addWidget(tip)

        # ---- 存哪儿
        cap2 = QLabel('第二步：备份存到哪儿')
        cap2.setObjectName('PageTitle')
        lay.addWidget(cap2)

        dst = self._panel()
        dl = QVBoxLayout(dst)
        dl.setContentsMargins(16, 12, 16, 12)
        dl.setSpacing(8)
        r1 = QHBoxLayout()
        self.dest_combo = QComboBox()
        self.dest_combo.setEditable(True)
        self.dest_combo.setInsertPolicy(QComboBox.NoInsert)
        self.dest_combo.setMinimumWidth(360)
        self.dest_combo.setToolTip('可以直接把路径粘进来，例如 /data/备份 或 U 盘路径')
        self.dest_combo.currentIndexChanged.connect(self._dest_changed)
        try:
            self.dest_combo.editTextChanged.connect(self._dest_edit_changed)
            self.dest_combo.lineEdit().setPlaceholderText('也可以直接把路径粘进来，例如 /data/备份')
            self.dest_combo.lineEdit().editingFinished.connect(self._dest_typed)
        except Exception:
            pass
        r1.addWidget(self.dest_combo, 1)
        b_choose = QPushButton('选择文件夹…')
        b_choose.clicked.connect(self._choose_dest)
        fit_button(b_choose)
        r1.addWidget(b_choose)
        dl.addLayout(r1)
        pick_tip = QLabel('三种选法都行：① 下拉里挑现成的（会自动算出还剩多少空间）'
                          '　② 点「选择文件夹…」自己点一个　③ 直接把路径粘进框里')
        pick_tip.setObjectName('Muted')
        pick_tip.setWordWrap(True)
        dl.addWidget(pick_tip)
        self.dest_info = QLabel('')
        self.dest_info.setWordWrap(True)
        dl.addWidget(self.dest_info)
        lay.addWidget(dst)

        # ---- 开始
        cap3 = QLabel('第三步：开始')
        cap3.setObjectName('PageTitle')
        lay.addWidget(cap3)

        go = self._panel()
        gl = QVBoxLayout(go)
        gl.setContentsMargins(16, 12, 16, 12)
        gl.setSpacing(10)
        r2 = QHBoxLayout()
        self.btn_go = QPushButton('开始备份')
        self.btn_go.setObjectName('Primary')
        self.btn_go.setMinimumHeight(40)
        self.btn_go.setMinimumWidth(180)
        self.btn_go.setCursor(Qt.PointingHandCursor)
        self.btn_go.clicked.connect(self._start)
        r2.addWidget(self.btn_go)
        self.btn_cancel2 = QPushButton('停止')
        self.btn_cancel2.setObjectName('Danger')
        self.btn_cancel2.setEnabled(False)
        self.btn_cancel2.clicked.connect(self._stop)
        fit_button(self.btn_cancel2)
        r2.addWidget(self.btn_cancel2)
        r2.addStretch(1)
        gl.addLayout(r2)

        self.prog = QProgressBar()
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.prog.setTextVisible(True)
        gl.addWidget(self.prog)
        self.status = QLabel('还没开始。选好内容和位置，点「开始备份」。')
        self.status.setWordWrap(True)
        gl.addWidget(self.status)

        self.result_box = QLabel('')
        self.result_box.setWordWrap(True)
        self.result_box.setVisible(False)
        gl.addWidget(self.result_box)

        r3 = QHBoxLayout()
        self.btn_open = QPushButton('打开备份文件夹')
        self.btn_open.clicked.connect(self._open_dest)
        self.btn_copy = QPushButton('下一步：放回去（还原）')
        self.btn_copy.clicked.connect(self._goto_restore)
        self.btn_again = QPushButton('再备份一次')
        self.btn_again.clicked.connect(self._start)
        for b in (self.btn_open, self.btn_copy, self.btn_again):
            fit_button(b)
            b.setVisible(False)
            r3.addWidget(b)
        r3.addStretch(1)
        gl.addLayout(r3)
        lay.addWidget(go)
        lay.addStretch(1)
        return page

    def _apply_default_log_height(self):
        # 这一页的主角是「三步走」，日志只留底部一条，别把清单挤出去
        try:
            h = self.body_split.height()
            if h <= 0:
                return
            target = 118
            self.body_split.setSizes([max(1, h - target), target])
        except RuntimeError:
            pass

    def _preset_style(self):
        acc = c(self.mode, 'accent')
        soft = c(self.mode, 'accent_soft')
        panel = c(self.mode, 'panel_alt')
        border = c(self.mode, 'border')
        text = c(self.mode, 'text')
        text2 = c(self.mode, 'text2')
        return ('QPushButton{background:%s;border:1px solid %s;border-radius:10px;'
                'padding:10px 12px;text-align:left;color:%s;font-size:13px;}'
                'QPushButton:hover{border-color:%s;}'
                'QPushButton:checked{background:%s;border:2px solid %s;color:%s;}'
                % (panel, border, text, acc, soft, acc, text2))

    def _recover_dialog(self):
        """「分情况说明」：把原来那一页长文放进弹窗，页面上把位置让给还原操作。"""
        dlg = QDialog(self)
        dlg.setWindowTitle('怎么恢复：分情况照着做')
        dlg.resize(860, 620)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(RECOVER_HTML)
        tb.setStyleSheet('QTextBrowser{background:%s;border:1px solid %s;border-radius:8px;padding:12px;}'
                         % (c(self.mode, 'panel'), c(self.mode, 'border')))
        lay.addWidget(tb, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = QPushButton('知道了，关掉')
        b.setObjectName('Primary')
        b.clicked.connect(dlg.accept)
        fit_button(b)
        row.addWidget(b)
        lay.addLayout(row)
        dlg.exec_()

    def _build_restore_tab(self):
        """还原（放回去）：选包 → 看会改什么 → 选怎么放 → 开始。"""
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 8, 0, 0)
        outer.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 2, 10, 2)
        lay.setSpacing(10)
        self.rs_scroll = scroll

        head = QLabel('备份有了，还得会放回去。这里不用你敲命令：选包 → 它会逐项告诉你「会新增 / 会覆盖 / 已经一样」，'
                      '你勾要还原的，点开始就行。覆盖之前它会把本机原来的文件自动留一份底。')
        head.setWordWrap(True)
        head.setObjectName('SubTitle')
        lay.addWidget(head)

        # ---- 第 1 步：选包
        c1 = QLabel('第 1 步：选要还原的备份包')
        c1.setObjectName('PageTitle')
        lay.addWidget(c1)
        p1 = self._panel()
        l1 = QVBoxLayout(p1)
        l1.setContentsMargins(16, 12, 16, 12)
        l1.setSpacing(8)
        r = QHBoxLayout()
        self.rs_path_edit = QLineEdit()
        self.rs_path_edit.setReadOnly(True)
        self.rs_path_edit.setPlaceholderText('还没选。点右边的按钮挑一个 .tar.gz 备份包')
        r.addWidget(self.rs_path_edit, 1)
        b1 = QPushButton('去选备份包…')
        b1.clicked.connect(self._rs_choose_file)
        fit_button(b1)
        r.addWidget(b1)
        b2 = QPushButton('从「我的备份」里挑')
        b2.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        fit_button(b2)
        r.addWidget(b2)
        l1.addLayout(r)
        self.rs_info = QLabel('还没选备份包。')
        self.rs_info.setWordWrap(True)
        l1.addWidget(self.rs_info)
        lay.addWidget(p1)

        # ---- 第 2 步：看会改什么
        c2 = QLabel('第 2 步：看清会动哪些东西（绿=新增，黄=覆盖并留底，灰=一样会跳过）')
        c2.setObjectName('PageTitle')
        lay.addWidget(c2)
        p2 = self._panel()
        l2 = QVBoxLayout(p2)
        l2.setContentsMargins(12, 10, 12, 10)
        l2.setSpacing(8)
        bar = QHBoxLayout()
        for text, fn in (('重新检查一遍', self._rs_replan),
                         ('全选', lambda: self._rs_check_all(True)),
                         ('只选会新增的', lambda: self._rs_check_only('new')),
                         ('都不选', lambda: self._rs_check_all(False))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            fit_button(b)
            bar.addWidget(b)
        bar.addStretch(1)
        self.rs_hint = QLabel('')
        self.rs_hint.setObjectName('Muted')
        bar.addWidget(self.rs_hint)
        l2.addLayout(bar)

        self.rs_tbl = QTableWidget(0, 6)
        self.rs_tbl.setHorizontalHeaderLabels(['还原', '内容', '原位置', '包里大小', '本机现在', '处理方式'])
        self.rs_tbl.verticalHeader().setVisible(False)
        self.rs_tbl.setSelectionMode(QTableWidget.NoSelection)
        self.rs_tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.rs_tbl.setAlternatingRowColors(True)
        hh = self.rs_tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.rs_tbl.setColumnWidth(0, 52)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.rs_tbl.setMinimumHeight(190)
        self.rs_tbl.itemChanged.connect(self._rs_item_changed)
        l2.addWidget(self.rs_tbl, 1)
        lay.addWidget(p2)

        # ---- 第 3 步：怎么放
        c3 = QLabel('第 3 步：选怎么放')
        c3.setObjectName('PageTitle')
        lay.addWidget(c3)
        p3 = self._panel()
        l3 = QVBoxLayout(p3)
        l3.setContentsMargins(16, 12, 16, 12)
        l3.setSpacing(8)
        self.rb_inplace = QRadioButton('放回原来的位置（本机已有的文件会先留底，能再拿回来）')
        self.rb_inplace.setChecked(True)
        self.rb_inplace.toggled.connect(self._rs_mode_changed)
        l3.addWidget(self.rb_inplace)
        rr = QHBoxLayout()
        self.rb_to = QRadioButton('只解到另一个文件夹里（试还原：看一眼包里到底有什么，本机文件一个都不动）')
        self.rb_to.toggled.connect(self._rs_mode_changed)
        rr.addWidget(self.rb_to)
        rr.addStretch(1)
        l3.addLayout(rr)
        r4 = QHBoxLayout()
        r4.addSpacing(24)
        self.rs_to_edit = QLineEdit()
        self.rs_to_edit.setPlaceholderText('例如 /tmp/看看包里有啥　或　/data/试还原')
        self.rs_to_edit.setEnabled(False)
        r4.addWidget(self.rs_to_edit, 1)
        self.rs_to_btn = QPushButton('选择文件夹…')
        self.rs_to_btn.setEnabled(False)
        self.rs_to_btn.clicked.connect(self._rs_choose_to)
        fit_button(self.rs_to_btn)
        r4.addWidget(self.rs_to_btn)
        l3.addLayout(r4)
        self.rs_note = QLabel('')
        self.rs_note.setObjectName('Muted')
        self.rs_note.setWordWrap(True)
        l3.addWidget(self.rs_note)
        lay.addWidget(p3)

        # ---- 开始
        c4 = QLabel('第 4 步：开始还原')
        c4.setObjectName('PageTitle')
        lay.addWidget(c4)
        p4 = self._panel()
        l4 = QVBoxLayout(p4)
        l4.setContentsMargins(16, 12, 16, 12)
        l4.setSpacing(10)
        r5 = QHBoxLayout()
        self.btn_rs_go = QPushButton('开始还原')
        self.btn_rs_go.setObjectName('Primary')
        self.btn_rs_go.setMinimumHeight(40)
        self.btn_rs_go.setMinimumWidth(180)
        self.btn_rs_go.setCursor(Qt.PointingHandCursor)
        self.btn_rs_go.clicked.connect(self._rs_start)
        r5.addWidget(self.btn_rs_go)
        self.btn_rs_stop = QPushButton('停止')
        self.btn_rs_stop.setObjectName('Danger')
        self.btn_rs_stop.setEnabled(False)
        self.btn_rs_stop.clicked.connect(self._rs_stop)
        fit_button(self.btn_rs_stop)
        r5.addWidget(self.btn_rs_stop)
        r5.addStretch(1)
        b_help = QPushButton('看不明白？分情况说明')
        b_help.clicked.connect(self._recover_dialog)
        fit_button(b_help)
        r5.addWidget(b_help)
        l4.addLayout(r5)

        self.rs_prog = QProgressBar()
        self.rs_prog.setRange(0, 100)
        self.rs_prog.setValue(0)
        l4.addWidget(self.rs_prog)
        self.rs_status = QLabel('还没开始。先选备份包，它会自动检查一遍。')
        self.rs_status.setWordWrap(True)
        l4.addWidget(self.rs_status)
        self.rs_result = QLabel('')
        self.rs_result.setWordWrap(True)
        self.rs_result.setVisible(False)
        l4.addWidget(self.rs_result)
        r6 = QHBoxLayout()
        self.btn_rs_keep = QPushButton('打开留底目录')
        self.btn_rs_keep.clicked.connect(self._rs_open_keep)
        self.btn_rs_target = QPushButton('打开还原到的位置')
        self.btn_rs_target.clicked.connect(self._rs_open_target)
        for b in (self.btn_rs_keep, self.btn_rs_target):
            fit_button(b)
            b.setVisible(False)
            r6.addWidget(b)
        r6.addStretch(1)
        l4.addLayout(r6)
        lay.addWidget(p4)
        lay.addStretch(1)
        self._rs_mode_changed()
        return page

    def _build_history_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        b1 = QPushButton('刷新列表')
        b1.clicked.connect(self._refresh_history)
        b2 = QPushButton('删除选中')
        b2.setObjectName('Danger')
        b2.clicked.connect(self._delete_history)
        b3 = QPushButton('打开所在文件夹')
        b3.clicked.connect(self._open_dest)
        b4 = QPushButton('用选中的这份还原')
        b4.setObjectName('Primary')
        b4.clicked.connect(self._restore_from_history)
        for b in (b1, b2, b3):
            fit_button(b)
            bar.addWidget(b)
        bar.addWidget(b4)
        fit_button(b4)
        bar.addStretch(1)
        self.hist_hint = QLabel('')
        self.hist_hint.setObjectName('Muted')
        bar.addWidget(self.hist_hint)
        lay.addLayout(bar)

        self.hist = QTableWidget(0, 4)
        self.hist.setHorizontalHeaderLabels(['备份文件', '大小', '时间', '位置'])
        self.hist.verticalHeader().setVisible(False)
        self.hist.setEditTriggers(QTableWidget.NoEditTriggers)
        self.hist.setSelectionBehavior(QTableWidget.SelectRows)
        hh = self.hist.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.hist, 1)
        note = QLabel('提示：删除只删备份文件，不动你的原始文件。建议保留最近 2~3 份，其中一份放在 U 盘或另一台电脑上。')
        note.setObjectName('Muted')
        note.setWordWrap(True)
        lay.addWidget(note)
        return page

    def _build_faq_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        tb = QTextBrowser()
        tb.setHtml(FAQ_HTML)
        tb.setStyleSheet('QTextBrowser{background:%s;border:1px solid %s;border-radius:8px;padding:12px;}'
                         % (c(self.mode, 'panel'), c(self.mode, 'border')))
        lay.addWidget(tb, 1)
        return page

    # ------------------------------------------------------------ 数据
    def refresh(self):
        if self._running:
            return
        self._load_dests()
        self._scan_items()

    def _choose_preset(self, key):
        self._preset = key
        info = backup.PRESETS[key]
        self.preset_desc.setText(info['desc'])
        self._scan_items()

    def _current_dest_text(self):
        """下拉里挑的就取它带的真实路径；手打的就取框里的字。"""
        idx = self.dest_combo.currentIndex()
        if idx >= 0 and self.dest_combo.currentText() == self.dest_combo.itemText(idx):
            return self.dest_combo.itemData(idx) or ''
        return self.dest_combo.currentText().strip()

    def _load_dests(self):
        cur = self._dest or backup.load_prefs().get('dest') or ''
        self.dest_combo.blockSignals(True)
        self.dest_combo.clear()
        # 只列真实存在的位置：这台机器没 /data 分区时不要让它占着默认项
        all_dests = backup.suggest_dest()
        self._dests = [d for d in all_dests if d.get('exists', True)] or all_dests
        seen = set()
        for d in self._dests:
            if d['path'] in seen:
                continue
            seen.add(d['path'])
            self.dest_combo.addItem('%s（可用 %s）' % (d['label'], backup.human_size(d.get('free') or 0)),
                                    d['path'])
        # 上次用的位置即使这会儿探测不到（U 盘没插）也留着，插上就能直接用
        if cur and cur not in seen:
            self.dest_combo.addItem('上次用的：%s' % cur, cur)
        self.dest_combo.blockSignals(False)
        if cur:
            idx = self.dest_combo.findData(cur)
            if idx >= 0:
                self.dest_combo.setCurrentIndex(idx)
        self._dest_changed()

    def _dest_edit_changed(self, text):
        """一边打字一边校验：红字立刻告诉你这个路径能不能用，不用等失焦。"""
        text = (text or '').strip()
        if not text:
            return
        res = backup.check_dest(text)
        self._dest = res.get('path') or ''
        self._dest_ok = bool(res.get('ok'))
        self._update_dest_info(res)

    def _dest_changed(self):
        res = backup.check_dest(self._current_dest_text())
        self._dest_ok = bool(res.get('ok'))
        self._dest = res.get('path') or ''
        self._update_dest_info(res)

    def _dest_typed(self):
        """手打/粘贴完路径（离开输入框时）立刻校验并记住。"""
        text = self.dest_combo.currentText().strip()
        if not text:
            return
        res = backup.check_dest(text)
        if res.get('ok'):
            backup.remember_dest(res['path'])
            idx = self.dest_combo.findData(res['path'])
            if idx < 0:
                self.dest_combo.addItem('自选：%s' % res['path'], res['path'])
                idx = self.dest_combo.findData(res['path'])
            self.dest_combo.blockSignals(True)
            self.dest_combo.setCurrentIndex(idx)
            self.dest_combo.blockSignals(False)
            self._dest = res['path']
        self._update_dest_info(res)

    def _choose_dest(self):
        start = self._dest if self._dest_ok else os.path.expanduser('~')
        path = QFileDialog.getExistingDirectory(self, '选一个文件夹存放备份（建议 U 盘或数据分区）', start)
        if not path:
            return
        # 选的是盘/普通目录就自动建「备份」子目录；已经叫「备份」的就不再套一层
        name = os.path.basename(path.rstrip('/\\'))
        target = path if name == '备份' else os.path.join(path, '备份')
        res = backup.check_dest(target)
        if not res.get('ok'):
            self._warn_cn('这个文件夹用不了', res.get('msg') or '换一个位置试试')
            self._update_dest_info(res)
            return
        backup.remember_dest(res['path'])
        idx = self.dest_combo.findData(res['path'])
        if idx < 0:
            self.dest_combo.addItem('自选：%s' % res['path'], res['path'])
            idx = self.dest_combo.findData(res['path'])
        self.dest_combo.blockSignals(True)
        self.dest_combo.setCurrentIndex(idx)
        self.dest_combo.blockSignals(False)
        self._dest_changed()

    def _update_dest_info(self, res=None):
        if res is None:
            res = backup.check_dest(self._current_dest_text())
        self._dest_ok = bool(res.get('ok'))
        if not res.get('ok'):
            self.dest_info.setText('<span style="color:%s"><b>这个位置用不了：</b>%s</span>'
                                   % (c(self.mode, 'danger'), res.get('msg') or '请重新选一个位置'))
            return
        free = res.get('free') or 0
        total = sum(it['size'] for it in self._items if self._is_checked(it))
        enough = (not total) or free > total + 64 * 1024 * 1024
        color = c(self.mode, 'ok') if enough else c(self.mode, 'danger')
        html = ('存放位置：<b>%s</b>　剩余 <b>%s</b>　本次约 <b>%s</b>　'
                % (res['path'], backup.human_size(free), backup.human_size(total)))
        html += ('<span style="color:%s">空间够</span>' % color) if enough else \
                ('<span style="color:%s">空间不够，请换位置或取消大项目</span>' % color)
        if res.get('msg'):
            html += '<br>%s' % res['msg']
        if res.get('warn'):
            html += '<br><span style="color:%s">提醒：%s</span>' % (c(self.mode, 'accent'), res['warn'])
        same_disk = self._same_disk_warn()
        if same_disk:
            html += '<br><span style="color:%s">提醒：%s</span>' % (c(self.mode, 'accent'), same_disk)
        self.dest_info.setText(html)

    def _same_disk_warn(self):
        try:
            home = os.path.expanduser('~')
            if not self._dest.startswith('/'):
                return ''
            if self._dest.startswith('/data/') or self._dest.startswith('/media/') or \
                    self._dest.startswith('/run/media/'):
                return ''
            same = os.stat(home).st_dev == os.stat(os.path.dirname(self._dest) or '/').st_dev
            return '备份和系统在同一个盘上，盘坏了会一起丢，建议改存 U 盘。' if same else ''
        except Exception:
            return ''

    def _is_checked(self, it):
        row = getattr(it, 'get', None)
        if row is None:
            return False
        return bool(it.get('_checked'))

    def _scan_items(self):
        self.status.setText('正在统计各项大小（第一次会慢一点）…')
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def work():
            return backup.items_for(self._preset)

        def done(items, err):
            QApplication.restoreOverrideCursor()
            if err or not items:
                self.logi('统计失败：%s' % (err or '没有数据'), 'err')
                self.status.setText('统计失败，点「重新统计大小」再试一次')
                return
            for it in items:
                it['_checked'] = bool(it['default'] and it['exists'])
            self._items = items
            self._fill_table()
            self._update_dest_info()
            cnt = sum(1 for it in items if it['_checked'])
            tot = sum(it['size'] for it in items if it['_checked'])
            fls = sum(it['files'] for it in items if it['_checked'])
            self.status.setText('这台电脑上默认勾选 %d 项，约 %s、%d 个文件。确认没问题就点「开始备份」。'
                                % (cnt, backup.human_size(tot), fls))
            self.logi('已统计：方案「%s」，默认 %d 项 / %s'
                      % (backup.PRESETS[self._preset]['title'], cnt, backup.human_size(tot)))

        self._async(work, done)

    def _fill_table(self):
        self.tbl.blockSignals(True)
        self.tbl.setRowCount(0)
        self.tbl.setRowCount(len(self._items))
        for r, it in enumerate(self._items):
            chk = QTableWidgetItem('')
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if it.get('_checked') else Qt.Unchecked)
            if not it['exists'] and it['kind'] != 'cmd':
                chk.setFlags(Qt.NoItemFlags)
            self.tbl.setItem(r, 0, chk)
            name = QTableWidgetItem(it['label'])
            name.setToolTip(it['desc'])
            self.tbl.setItem(r, 1, name)
            path = QTableWidgetItem(it['path'] if it['kind'] == 'path' else '（读取命令输出）')
            path.setToolTip(it['path'])
            self.tbl.setItem(r, 2, path)
            size = QTableWidgetItem(backup.human_size(it['size']) if it['size'] else
                                    ('—' if it['kind'] == 'cmd' else '0B'))
            self.tbl.setItem(r, 3, size)
            desc = QTableWidgetItem(it['warn'] or it['desc'])
            desc.setToolTip(it['desc'])
            if not it['exists'] and it['kind'] != 'cmd':
                for col in (1, 2, 3, 4):
                    cell = self.tbl.item(r, col)
                    if cell:
                        cell.setForeground(QColor(c(self.mode, 'text3')))
            self.tbl.setItem(r, 4, desc)
        self.tbl.blockSignals(False)

    def _item_changed(self, item):
        if item.column() != 0:
            return
        r = item.row()
        if 0 <= r < len(self._items):
            self._items[r]['_checked'] = (item.checkState() == Qt.Checked)
            self._update_dest_info()

    # ------------------------------------------------------------ 中文弹窗
    def _ask_cn(self, title, text, ok_text='继续', no_text='先不做'):
        """确认框：按钮写中文，默认焦点在「先不做」上，避免误点。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(title)
        box.setText(text)
        yes = box.addButton(ok_text, QMessageBox.YesRole)
        no = box.addButton(no_text, QMessageBox.NoRole)
        box.setDefaultButton(no)
        box.exec_()
        return box.clickedButton() is yes

    def _info_cn(self, title, text, ok_text='知道了'):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle(title)
        box.setText(text)
        box.addButton(ok_text, QMessageBox.AcceptRole)
        box.exec_()

    def _warn_cn(self, title, text, ok_text='知道了'):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        box.addButton(ok_text, QMessageBox.AcceptRole)
        box.exec_()

    # ------------------------------------------------------------ 执行
    def _start(self):
        if self._running:
            return
        res_dest = backup.check_dest(self._current_dest_text())
        self._update_dest_info(res_dest)
        if not res_dest.get('ok'):
            self._warn_cn('「存到哪儿」还没定好', res_dest.get('msg') or '请重新选一个位置')
            return
        self._dest_ok = True
        self._dest = res_dest['path']
        backup.remember_dest(self._dest)
        picked = [it for it in self._items if it['_checked'] and (it['exists'] or it['kind'] == 'cmd')]
        if not picked:
            self._info_cn('没有可备份的内容', '请至少勾选一项。第一次用建议选「① 只备份我的文件」。')
            return
        total = sum(it['size'] for it in picked)
        free = backup.free_space(self._dest)
        if total and free < total + 64 * 1024 * 1024:
            self._warn_cn('空间不够',
                          '这次大约需要 %s，目标位置只剩 %s。\n\n'
                          '可以：插上 U 盘改存到 U 盘；或者勾掉「视频」这类大项目。'
                          % (backup.human_size(total), backup.human_size(free)))
            return
        if not self._ask_cn('开始备份',
                            '这次要备份：\n\n· 内容：%s\n· 共 %d 项，约 %s\n· 存到：%s\n\n'
                            '过程中可以点「停止」，停了不会留下半截文件。'
                            % (backup.PRESETS[self._preset]['title'], len(picked),
                               backup.human_size(total), self._dest),
                            ok_text='继续备份', no_text='先不备份'):
            return

        self._running = True
        self._cancel = threading.Event()
        if self._preset in ('config', 'full') and not core.is_root():
            self.logi('当前是普通权限：/etc 里的系统配置读不了，会被跳过。'
                      '要备份系统配置，请用管理员方式启动运管（sudo ./麒麟运管）。', 'warn')
        self._prog = {'stage': 'start', 'done': 0, 'total': max(1, total), 'label': '准备中'}
        self._result = None
        self.prog.setValue(0)
        self.btn_go.setEnabled(False)
        self.btn_cancel2.setEnabled(True)
        self.btn_stop.setEnabled(True)
        for b in (self.btn_open, self.btn_copy, self.btn_again):
            b.setVisible(False)
        self.result_box.setVisible(False)
        self.status.setText('正在备份…')
        self.tabs.setCurrentIndex(0)
        # 直接把视野拉到进度条，别让人以为点了没反应
        QTimer.singleShot(120, lambda: self.scroll_area.ensureWidgetVisible(self.prog, 0, 80))

        items = []
        for it in picked:
            d = dict(it)
            d['default'] = True          # 引擎按 default 取项目，这里的勾选就是最终决定
            items.append(d)
        dest = self._dest
        preset = self._preset
        cancel = self._cancel

        def progress(stage, done, total_, label):
            self._prog = {'stage': stage, 'done': done, 'total': max(1, total_), 'label': label}

        def work():
            return backup.create_backup(items, dest, preset, progress=progress, cancel=cancel)

        def done(res, err):
            self._running = False
            self.btn_go.setEnabled(True)
            self.btn_cancel2.setEnabled(False)
            self.btn_stop.setEnabled(False)
            if err:
                self.status.setText('出错了：%s' % err)
                self.logi('备份异常：%s' % err, 'err')
                core.audit('一键备份', '异常：%s' % err, ok=False)
                return
            self._result = res
            if res.get('ok'):
                self.prog.setValue(100)
                self.status.setText(res['message'])
                self.result_box.setText(
                    '<b>备份成功</b>　文件：%s　大小：%s　用时：%.1f 秒<br>'
                    '校验指纹（SHA256）：<span style="font-family:monospace">%s…</span>'
                    % (os.path.basename(res['archive']), backup.human_size(res['size']),
                       res.get('duration') or 0, (res.get('sha256') or '')[:16]))
                self.result_box.setVisible(True)
                for b in (self.btn_open, self.btn_copy, self.btn_again):
                    b.setVisible(True)
                QTimer.singleShot(120, lambda: self.scroll_area.ensureWidgetVisible(self.result_box, 0, 40))
                self.logi(res['message'], 'ok')
                if res.get('skipped'):
                    self.logi('跳过 %d 个文件（没有权限或正在被占用），不影响其它内容'
                              % len(res['skipped']), 'warn')
                self.logi('提醒：备份放在同一个盘上不安全，建议再拷一份到 U 盘。', 'info')
                core.audit('一键备份', '完成：%s（%s，%d 项）'
                           % (os.path.basename(res['archive']), backup.human_size(res['size']),
                              res['meta']['count']))
                self._refresh_history()
            else:
                self.prog.setValue(0)
                self.status.setText(res.get('message') or '没备份成功')
                self.logi(res.get('message') or '没备份成功', 'err')

        self._async(work, done)
        self._poll_progress()

    def _poll_progress(self):
        if not self._running:
            return
        p = self._prog
        total = max(1, p.get('total') or 1)
        pct = int(100.0 * (p.get('done') or 0) / total)
        if p.get('stage') == 'verify':
            pct = 99
        self.prog.setValue(min(99, pct))
        self.status.setText('%s　%s' % (self._stage_text(p.get('stage')), (p.get('label') or '')[:90]))
        QTimer.singleShot(400, self._poll_progress)

    @staticmethod
    def _stage_text(stage):
        return {'start': '准备', 'pack': '打包', 'verify': '校验', 'done': '完成'}.get(stage or '', '进行中')

    def _stop(self):
        if self._running and self._cancel is not None:
            self._cancel.set()
            self.status.setText('正在停止…（已经写了一半的临时文件会被删掉）')
            self.logi('已请求停止', 'warn')

    def _copy_restore(self):
        if not self._result or not self._result.get('ok'):
            return
        name = os.path.basename(self._result['archive'])
        cmd = 'sudo tar -xzf %s -C /' % name
        QApplication.clipboard().setText(cmd)
        self.logi('恢复命令已复制到剪贴板：%s' % cmd, 'ok')
        self._info_cn('已复制到剪贴板',
                      '恢复命令：\n\n%s\n\n用法：先把终端 cd 到备份所在目录，再粘贴执行。\n'
                      '只想拿回几个文件的话，直接双击 .tar.gz 打开、把文件拖出来更简单。' % cmd)

    def _open_dest(self):
        if not self._dest:
            return
        ok, msg = core.open_in_file_manager(self._dest)
        self.logi(msg, 'ok' if ok else 'warn')

    def _goto_restore(self):
        self.tabs.setCurrentIndex(1)

    # ------------------------------------------------------------ 还原（放回去）
    def _rs_choose_file(self):
        start = self._dest if (self._dest_ok and os.path.isdir(self._dest)) else os.path.expanduser('~')
        path, _ = QFileDialog.getOpenFileName(self, '选一个备份包（.tar.gz）', start,
                                              '备份包 (*.tar.gz *.tgz);;所有文件 (*)')
        if path:
            self._rs_set_path(path)

    def _rs_set_path(self, path):
        self._rs_path = path
        self.rs_path_edit.setText(path)
        self.rs_result.setVisible(False)
        for b in (self.btn_rs_keep, self.btn_rs_target):
            b.setVisible(False)
        self._rs_plan_now()

    def _rs_dest_root(self):
        if getattr(self, 'rb_to', None) is not None and self.rb_to.isChecked():
            return self.rs_to_edit.text().strip()
        return ''

    def _rs_plan_now(self):
        path = self._rs_path
        if not path or not os.path.isfile(path):
            self.rs_info.setText('还没选备份包。点「去选备份包…」，或到「③ 我的备份」里点一行，再点「用选中的这份还原」。')
            self.rs_tbl.setRowCount(0)
            self.rs_hint.setText('')
            return
        self.rs_status.setText('正在检查备份包（算指纹、读清单、比对本机）…')
        dest_root = self._rs_dest_root()

        def work():
            v = backup.verify_archive(path)
            pl = backup.plan_restore(path, dest_root=dest_root)
            return {'verify': v, 'plan': pl}

        def done(res, err):
            if err:
                self.rs_status.setText('检查失败：%s' % err)
                self.logi('检查备份包失败：%s' % err, 'err')
                return
            v, pl = res['verify'], res['plan']
            color = {'ok': c(self.mode, 'ok'), 'nosum': c(self.mode, 'accent')}.get(
                v.get('state'), c(self.mode, 'danger'))
            html = ('文件：<b>%s</b>　大小 %s<br>校验：<span style="color:%s">%s</span>'
                    % (os.path.basename(path), backup.human_size(v.get('size') or 0),
                       color, v.get('message') or ''))
            if pl.get('ok'):
                html += ('<br>来自：%s（%s）　方案：%s'
                         % (pl.get('host') or '未知电脑', pl.get('time') or '', pl.get('preset_title') or ''))
            else:
                html += '<br><span style="color:%s">%s</span>' % (c(self.mode, 'danger'),
                                                                  pl.get('message') or '')
            self.rs_info.setText(html)
            self._rs_plan = pl if pl.get('ok') else None
            self._rs_rows = pl.get('rows') or []
            for r in self._rs_rows:
                r['_checked'] = r['state'] in ('new', 'overwrite')
            self._rs_fill()
            self.rs_status.setText('检查完了：%s。确认没问题就点「开始还原」。' % self._rs_summary())
            self.logi('检查完备份包：%s（%s）' % (os.path.basename(path), self._rs_summary()))

        self._async(work, done)

    def _rs_summary(self):
        cnt = {'new': 0, 'overwrite': 0, 'same': 0, 'note': 0}
        for r in self._rs_rows:
            cnt[r['state']] = cnt.get(r['state'], 0) + 1
        parts = []
        if cnt['new']:
            parts.append('会新增 %d 项' % cnt['new'])
        if cnt['overwrite']:
            parts.append('会覆盖 %d 项（先留底）' % cnt['overwrite'])
        if cnt['same']:
            parts.append('已经一样 %d 项（跳过）' % cnt['same'])
        if cnt['note']:
            parts.append('文本清单 %d 项（只解出来看）' % cnt['note'])
        return '，'.join(parts) or '包里没有可还原的内容'

    def _rs_fill(self):
        colors = {'new': c(self.mode, 'ok'), 'overwrite': c(self.mode, 'accent'),
                  'same': c(self.mode, 'text3'), 'note': c(self.mode, 'text2')}
        nowt = {'new': '本机没有', 'overwrite': '有（会覆盖）', 'same': '已一致', 'note': '—'}
        how = {'new': '新增', 'overwrite': '覆盖（先留底）', 'same': '跳过', 'note': '解成文本给你看'}
        self.rs_tbl.blockSignals(True)
        self.rs_tbl.setRowCount(0)
        self.rs_tbl.setRowCount(len(self._rs_rows))
        for r, row in enumerate(self._rs_rows):
            chk = QTableWidgetItem('')
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if row.get('_checked') else Qt.Unchecked)
            if row['state'] in ('same',) or not row.get('hits'):
                chk.setFlags(Qt.NoItemFlags)
            self.rs_tbl.setItem(r, 0, chk)
            self.rs_tbl.setItem(r, 1, QTableWidgetItem(row['label']))
            path_item = QTableWidgetItem(row.get('src') or '（文本清单）')
            path_item.setToolTip(row.get('src') or '')
            self.rs_tbl.setItem(r, 2, path_item)
            self.rs_tbl.setItem(r, 3, QTableWidgetItem(backup.human_size(row.get('arc_bytes') or 0)))
            self.rs_tbl.setItem(r, 4, QTableWidgetItem(nowt.get(row['state'], '')))
            how_item = QTableWidgetItem('%s　%s' % (how.get(row['state'], ''), row.get('note') or ''))
            how_item.setToolTip(row.get('note') or '')
            self.rs_tbl.setItem(r, 5, how_item)
            col = QColor(colors.get(row['state'], c(self.mode, 'text')))
            for c_idx in (1, 2, 3, 4, 5):
                cell = self.rs_tbl.item(r, c_idx)
                if cell:
                    cell.setForeground(col)
        self.rs_tbl.blockSignals(False)
        self.rs_hint.setText(self._rs_summary() if self._rs_rows else '')
        self._rs_update_keep_note()

    def _rs_item_changed(self, item):
        if item.column() != 0:
            return
        r = item.row()
        if 0 <= r < len(self._rs_rows):
            self._rs_rows[r]['_checked'] = (item.checkState() == Qt.Checked)

    def _rs_check_all(self, on):
        for r in self._rs_rows:
            if r['state'] == 'same' or not r.get('hits'):
                r['_checked'] = False
            else:
                r['_checked'] = bool(on)
        self._rs_fill()

    def _rs_check_only(self, state):
        for r in self._rs_rows:
            r['_checked'] = (r['state'] == state)
        self._rs_fill()

    def _rs_replan(self):
        if not self._rs_path:
            self._info_cn('还没选备份包', '先点「去选备份包…」挑一个 .tar.gz。')
            return
        self._rs_plan_now()

    def _rs_mode_changed(self):
        to_mode = self.rb_to.isChecked()
        for w in (self.rs_to_edit, self.rs_to_btn):
            w.setEnabled(to_mode)
        if to_mode:
            self.rs_note.setText('试还原：包里的东西会按原目录结构解到你指定的文件夹里，本机原来的文件一个都不动。'
                                 '适合"先看一眼里面有什么"或者"重装前先把东西捞出来"。')
        else:
            self.rs_note.setText('放回原位：本机已有的同名文件在覆盖前会先复制一份到 '
                                 '<备份位置>/%s/<时间戳>/ 下面，随时能再拿回来。' % backup.RESTORE_KEEP_DIR)
        if self._rs_path and os.path.isfile(self._rs_path):
            self._rs_plan_now()

    def _rs_update_keep_note(self):
        keep_root = self._dest if self._dest_ok else os.path.dirname(self._rs_path or '')
        self.rs_note.setToolTip('留底目录：%s' % os.path.join(keep_root or '.', backup.RESTORE_KEEP_DIR))

    def _rs_choose_to(self):
        start = self.rs_to_edit.text().strip() or os.path.expanduser('~')
        path = QFileDialog.getExistingDirectory(self, '选一个文件夹，把包里的东西解到这里', start)
        if not path:
            return
        self.rs_to_edit.setText(path)
        self._rs_plan_now()

    def _rs_start(self):
        if self._rs_running:
            return
        if not self._rs_plan:
            self._info_cn('还没准备好', '先选一个备份包，等它检查完（表格里出现内容）再点开始。')
            return
        picked = [r for r in self._rs_rows
                  if r.get('_checked') and r['state'] in ('new', 'overwrite', 'note')]
        if not picked:
            self._info_cn('没有勾选任何内容', '在表格第一列里勾上要还原的项目（绿色的都会自动勾上）。')
            return
        dest_root = self._rs_dest_root()
        if self.rb_to.isChecked():
            if not dest_root:
                self._warn_cn('还差一步', '试还原要先指定一个文件夹：点「选择文件夹…」，或直接把路径打进框里。')
                return
            chk = backup.check_dest(dest_root)
            if not chk.get('ok'):
                self._warn_cn('这个文件夹用不了', chk.get('msg') or '换一个文件夹试试')
                return
            dest_root = chk['path']
            self.rs_to_edit.setText(dest_root)
        new_n = sum(1 for r in picked if r['state'] == 'new')
        ov_n = sum(1 for r in picked if r['state'] == 'overwrite')
        note_n = sum(1 for r in picked if r['state'] == 'note')
        if dest_root:
            where = '解到：%s（本机原来的文件一个都不动）' % dest_root
        else:
            where = ('放回原来的位置；其中 %d 项本机已有，覆盖前会先留底到「%s」'
                     % (ov_n, os.path.join(self._dest if self._dest_ok else os.path.dirname(self._rs_path),
                                          backup.RESTORE_KEEP_DIR)))
        if not self._ask_cn('开始还原',
                            '这次要还原：\n\n· 包：%s\n· %d 项（新增 %d，覆盖 %d，文本清单 %d）\n· %s\n\n'
                            '还原过程中可以点「停止」，已经放回去的文件不会自动退回（留底目录里有原件）。'
                            % (os.path.basename(self._rs_path), len(picked), new_n, ov_n, note_n, where),
                            ok_text='继续还原', no_text='先不还原'):
            return
        if not dest_root and not core.is_root():
            has_sys = any(str(r.get('src') or '').startswith('/etc') for r in picked)
            if has_sys:
                self.logi('提示：里面有 /etc 的系统配置，普通权限写不进去，会被跳过。'
                          '要还原系统配置，请用管理员方式启动运管。', 'warn')

        self._rs_running = True
        self._rs_cancel = threading.Event()
        self._rs_prog = {'done': 0, 'total': 1, 'label': '准备中'}
        self.rs_prog.setValue(0)
        self.btn_rs_go.setEnabled(False)
        self.btn_rs_stop.setEnabled(True)
        self.rs_result.setVisible(False)
        self.rs_status.setText('正在还原…')
        self.tabs.setCurrentIndex(1)
        QTimer.singleShot(120, lambda: self.rs_scroll.ensureWidgetVisible(self.rs_prog, 0, 80))

        rows = [dict(r) for r in picked]
        path = self._rs_path
        keep_root = self._dest if self._dest_ok else os.path.dirname(path)
        cancel = self._rs_cancel

        def progress(stage, done_n, total, label):
            self._rs_prog = {'done': done_n, 'total': max(1, total), 'label': label}

        def work():
            return backup.restore_archive(path, rows, dest_root=dest_root, keep_root=keep_root,
                                           progress=progress, cancel=cancel)

        def done(res, err):
            self._rs_running = False
            self.btn_rs_go.setEnabled(True)
            self.btn_rs_stop.setEnabled(False)
            if err:
                self.rs_status.setText('出错了：%s' % err)
                self.logi('还原异常：%s' % err, 'err')
                core.audit('一键备份-还原', '异常：%s' % err, ok=False)
                return
            if res.get('restored'):
                self.rs_prog.setValue(100)
            self.rs_status.setText(res.get('message') or '')
            ok = res.get('restored') or 0
            self.rs_result.setText(
                '<b>%s</b><br>放回 %d 个文件，跳过 %d，失败 %d。%s'
                % ('还原完成' if ok else '没还原成功', ok, res.get('skipped') or 0,
                   res.get('failed') or 0,
                   ('<br>被覆盖的原文件留底在：<span style="font-family:monospace">%s</span>'
                    % res['keep_dir']) if res.get('keep_dir') else ''))
            self.rs_result.setVisible(True)
            self.btn_rs_keep.setVisible(bool(res.get('keep_dir')))
            self.btn_rs_target.setVisible(bool(dest_root))
            self._rs_last_keep = res.get('keep_dir') or ''
            self._rs_last_target = dest_root or ''
            if ok:
                QTimer.singleShot(120, lambda: self.rs_scroll.ensureWidgetVisible(self.rs_result, 0, 40))
                self.logi(res.get('message') or '', 'ok')
                if res.get('need_restart'):
                    self.logi('系统配置已更新：重启后生效。只想重启相关服务的话可以执行 '
                              'sudo systemctl restart NetworkManager smbd cups', 'warn')
                for line in (res.get('errors') or [])[:5]:
                    self.logi('失败：%s' % line, 'err')
                core.audit('一键备份-还原', '完成：%s，放回 %d 个文件'
                           % (os.path.basename(path), ok))
            else:
                self.logi(res.get('message') or '没还原成功', 'err')
            self._rs_plan_now()

        self._async(work, done)
        self._rs_poll_progress()

    def _rs_poll_progress(self):
        if not self._rs_running:
            return
        p = self._rs_prog
        total = max(1, p.get('total') or 1)
        pct = int(100.0 * (p.get('done') or 0) / total)
        self.rs_prog.setValue(min(99, pct))
        self.rs_status.setText('正在还原　%s' % (p.get('label') or '')[:90])
        QTimer.singleShot(400, self._rs_poll_progress)

    def _rs_stop(self):
        if self._rs_running and self._rs_cancel is not None:
            self._rs_cancel.set()
            self.rs_status.setText('正在停止…（已经放回去的文件不会自动退回）')
            self.logi('已请求停止还原', 'warn')

    def _rs_open_keep(self):
        p = getattr(self, '_rs_last_keep', '')
        if not p:
            return
        ok, msg = core.open_in_file_manager(p)
        self.logi(msg, 'ok' if ok else 'warn')

    def _rs_open_target(self):
        p = getattr(self, '_rs_last_target', '')
        if not p:
            return
        ok, msg = core.open_in_file_manager(p)
        self.logi(msg, 'ok' if ok else 'warn')

    def _restore_from_history(self):
        rows = self.hist.selectionModel().selectedRows() if self.hist.selectionModel() else []
        if not rows:
            self._info_cn('先选一份', '在列表里点一行，再点「用选中的这份还原」。')
            return
        item = self.hist.item(rows[0].row(), 0)
        if not item:
            return
        d = self.hist.item(rows[0].row(), 3)
        folder = d.text() if d else self._dest
        path = os.path.join(folder, item.text())
        if not os.path.isfile(path):
            self._warn_cn('找不到这个包', '文件不在这个位置了：%s' % path)
            return
        self.tabs.setCurrentIndex(1)
        self._rs_set_path(path)

    # ------------------------------------------------------------ 记录
    def _refresh_history(self):
        if not self._dest_ok or not self._dest:
            self.hist.setRowCount(0)
            self.hist_hint.setText('还没选定备份位置' if not self._dest else '这个位置用不了')
            return []
        rows = backup.list_backups(self._dest)
        self.hist.setRowCount(len(rows))
        for r, b in enumerate(rows):
            self.hist.setItem(r, 0, QTableWidgetItem(b['name']))
            self.hist.setItem(r, 1, QTableWidgetItem(backup.human_size(b['size'])))
            self.hist.setItem(r, 2, QTableWidgetItem(b['time']))
            self.hist.setItem(r, 3, QTableWidgetItem(os.path.dirname(b['path'])))
        self.hist_hint.setText('%d 份备份' % len(rows) if rows else '还没有备份')
        return rows

    def _delete_history(self):
        rows = self.hist.selectionModel().selectedRows() if self.hist.selectionModel() else []
        if not rows:
            self._info_cn('先选一份', '请先在列表里点一行，再点「删除选中」。')
            return
        r = rows[0].row()
        name_item = self.hist.item(r, 0)
        if not name_item:
            return
        path = os.path.join(self._dest, name_item.text())
        if not self._ask_cn('删除这份备份',
                            '%s\n\n只删备份文件，不动你的原始文件。确定删掉它？' % name_item.text(),
                            ok_text='删除', no_text='保留'):
            return
        ok, msg = backup.delete_backup(path)
        self.logi(msg, 'ok' if ok else 'err')
        if ok:
            core.audit('一键备份-删除', os.path.basename(path))
        self._refresh_history()

    # ------------------------------------------------------------ 工具
    def _async(self, fn, done):
        holder = {'done': False, 'res': None, 'err': None}

        def work():
            try:
                holder['res'] = fn()
            except Exception as exc:  # noqa
                holder['err'] = exc
            holder['done'] = True

        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not holder['done']:
                QTimer.singleShot(150, poll)
                return
            done(holder['res'], holder['err'])

        QTimer.singleShot(150, poll)

    def apply_theme(self, mode):
        self.mode = mode
        if hasattr(self, 'preset_buttons'):
            for b in self.preset_buttons.values():
                b.setStyleSheet(self._preset_style())
        if hasattr(self, 'tbl'):
            self._fill_table()
