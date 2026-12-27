# -*- coding: utf-8 -*-
"""一键备份（引擎）。

设计目标：
  * 只用 Python 标准库（tarfile / hashlib / shutil），银河麒麟与 Windows 上都能跑；
  * 不依赖 PyQt5，也不 import 本程序的 core，界面层和命令行都能直接调用；
  * 备份产物 = 一个 .tar.gz，包内自带「备份说明.txt / 清单.json」，别人拿到也能照着恢复；
  * 一套三步走：选内容 → 选位置 → 开始。

命令行（无界面，可用来验证）：
    python3 -m kylinops.backup --plan                    # 只列出会备份什么、有多大
    python3 -m kylinops.backup --run --preset home --dest /data/备份
    python3 -m kylinops.backup --list --dest /data/备份
    python3 -m kylinops.backup --selftest                # 自检（在临时目录里真跑一次小备份）
"""

import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

APP_TITLE = '麒麟运管 · 一键备份'
PRESET_ORDER = ('home', 'config', 'full')

PRESETS = {
    'home': {
        'title': '① 只备份我的文件（最常用）',
        'tone': 'ok',
        'desc': '桌面、文档、图片、下载、视频、音乐，加上浏览器书签、微信 / QQ 聊天记录、WPS 与输入法词库。'
                '换电脑、重装系统后拷回去，东西就都回来了。',
        'hint': '第一次用就选这个，最省心。',
    },
    'config': {
        'title': '② 我的文件 + 系统配置',
        'tone': 'info',
        'desc': '在①的基础上，再备份 /etc 里的关键配置（共享、网络、打印、SSH、软件源、sudo 规则），'
                '以及已装软件清单、定时任务、桌面设置。重装后照着清单把环境还原。',
        'hint': '准备重装系统、换机器时选这个。',
    },
    'full': {
        'title': '③ 整机可搬走（含软件与数据）',
        'tone': 'accent',
        'desc': '在②的基础上，再备份 /opt、/usr/local、/var/www、/srv 里自己装的东西，以及数据库导出。'
                '系统本体（/usr、/var/lib）不备份——那些应该重装。',
        'hint': '机器要报废、要整体迁移时选这个；耗时最长。',
    },
}

EXPORT_DEFS = [
    ('exp_pkg', '已装软件清单', 'dpkg --get-selections', '重装后照着这份清单把软件装回来'),
    ('exp_aptman', '手动安装的软件', 'apt-mark showmanual', '区分「系统自带」和「自己装的」'),
    ('exp_dconf', '桌面设置（dconf）', 'dconf dump /', '桌面主题、快捷键、面板布局'),
    ('exp_kysec', '安全状态（kysec）', '/usr/sbin/getstatus', '执行控制、文件保护等开关状态'),
    ('exp_net', '网络信息（ip）', 'ip -br address', '每块网卡的 IP / 连接情况'),
    ('exp_disk', '磁盘与分区（lsblk）', 'lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,UUID', '重装分区时对着看'),
    ('exp_uname', '系统与内核版本', 'uname -a', '确认重装前后的系统版本'),
    ('exp_svc', '开机自启的服务', 'systemctl list-unit-files --state=enabled', '重装后要重新开的服务'),
]


# ---------------------------------------------------------------- 小工具
def human_size(n):
    try:
        n = float(n)
    except Exception:
        return '-'
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return ('%.0f%s' % (n, unit)) if unit == 'B' else ('%.1f%s' % (n, unit))
        n /= 1024.0
    return '-'


def is_linux():
    return platform.system() == 'Linux'


def current_user():
    for key in ('SUDO_USER', 'PKEXEC_USER', 'USER', 'LOGNAME'):
        val = os.environ.get(key)
        if val and val != 'root':
            return val
    try:
        import pwd
        name = pwd.getpwuid(os.getuid()).pw_name
        return '' if name == 'root' else name
    except Exception:
        return ''


def home_of(user=None):
    if user and user != 'root':
        try:
            import pwd
            return pwd.getpwnam(user).pw_dir
        except Exception:
            return '/home/%s' % user
    return os.path.expanduser('~')


def free_space(path):
    p = os.path.abspath(path or '.')
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return shutil.disk_usage(p).free
    except Exception:
        return 0


def xdg_user_dirs(home):
    mapping = {}
    conf = os.path.join(home, '.config', 'user-dirs.dirs')
    try:
        with open(conf, 'r', encoding='utf-8', errors='replace') as fp:
            for line in fp:
                line = line.strip()
                if not line.startswith('XDG_') or '=' not in line:
                    continue
                key, val = line.split('=', 1)
                mapping[key.strip()] = val.strip().strip('"').replace('$HOME', home)
    except Exception:
        pass
    return mapping


def _walk_size(path, limit_seconds=25.0):
    total, files = 0, 0
    started = time.time()
    if not os.path.exists(path):
        return 0, 0
    if os.path.isfile(path):
        try:
            return os.path.getsize(path), 1
        except Exception:
            return 0, 1
    for root, dirs, names in os.walk(path, onerror=lambda e: None):
        if time.time() - started > limit_seconds:
            break
        for name in names:
            fp = os.path.join(root, name)
            try:
                if os.path.islink(fp):
                    continue
                total += os.path.getsize(fp)
                files += 1
            except Exception:
                continue
    return total, files


def size_of(path):
    """尽量快地估算大小与文件数：Linux 下先试 du，失败再自己走目录。"""
    if is_linux() and os.path.isdir(path) and shutil.which('du'):
        try:
            out = subprocess.check_output(['du', '-sb', path], stderr=subprocess.STDOUT, timeout=120)
            size = int(out.decode('utf-8', 'replace').split('\t')[0])
            files = len(os.listdir(path)) if os.path.isdir(path) else 1
            return size, max(files, 1)
        except Exception:
            pass
    return _walk_size(path)


# ---------------------------------------------------------------- 备份项
def _item(key, label, path, desc, default=True, kind='path', warn=''):
    return {'key': key, 'label': label, 'path': path, 'desc': desc, 'default': default,
            'kind': kind, 'warn': warn, 'exists': os.path.exists(path), 'size': 0, 'files': 0}


def items_for(preset='home', home=None, user=None):
    """按方案生成备份项清单（含真实大小）。preset: home / config / full。"""
    home = home or home_of(user)
    user = user or current_user() or os.path.basename(home.rstrip('/')) or 'user'
    dirs = xdg_user_dirs(home)
    items = []

    def d(xdg_key, cn, en=''):
        """优先用系统登记的用户目录，其次中文名，最后英文名（Windows / 未本地化系统）。"""
        cands = [dirs.get(xdg_key) or '', os.path.join(home, cn)]
        if en:
            cands.append(os.path.join(home, en))
        for p in cands:
            if p and os.path.isdir(p):
                return p
        return cands[-1]

    # ---- ① 我的文件
    items.append(_item('desktop', '桌面', d('XDG_DESKTOP_DIR', '桌面', 'Desktop'), '桌面上的文件，最容易丢的就是它'))
    items.append(_item('documents', '文档', d('XDG_DOCUMENTS_DIR', '文档', 'Documents'),
                       'Word / Excel / PDF；微信、QQ 收的文件也常在这里'))
    items.append(_item('pictures', '图片', d('XDG_PICTURES_DIR', '图片', 'Pictures'), '照片、截图'))
    items.append(_item('downloads', '下载', d('XDG_DOWNLOAD_DIR', '下载', 'Downloads'),
                       '浏览器下载的文件、安装包'))
    items.append(_item('videos', '视频', d('XDG_VIDEOS_DIR', '视频', 'Videos'),
                       '录屏、视频素材（通常最大，可按需取消）'))
    items.append(_item('music', '音乐', d('XDG_MUSIC_DIR', '音乐', 'Music'), '音乐文件'))
    items.append(_item('templates', '模板', d('XDG_TEMPLATES_DIR', '模板', 'Templates'), '办公模板',
                       default=False))

    personal = (
        ('wechat', '微信聊天记录', ('文档/WeChat Files', 'Documents/WeChat Files'), '微信电脑版聊天记录与收到的文件'),
        ('qq', 'QQ 聊天记录', ('文档/Tencent Files', 'Documents/Tencent Files'), 'QQ 聊天记录与文件'),
        ('wps', 'WPS 配置与模板', ('.config/Kingsoft',), 'WPS 设置、最近文档、自建模板'),
        ('browser', '麒麟浏览器书签', ('.config/kylinbrowser',), '麒麟自带浏览器的书签、密码、扩展'),
        ('chrome', 'Chrome/Chromium', ('.config/chromium',), '装过 Chrome / Chromium 才有'),
        ('firefox', 'Firefox 书签', ('.mozilla',), '用 Firefox 才有'),
        ('ime', '输入法词库', ('.config/fcitx5', '.config/fcitx'), '自己养出来的词库，重装后最心疼'),
        ('ssh', 'SSH 密钥', ('.ssh',), '远程连接用的密钥（丢了连不上服务器）'),
        ('gpg', 'GPG 密钥', ('.gnupg',), '加密/签名密钥，谨慎外带'),
        ('notes', '便签/备忘录', ('.local/share/ukui-notes',), '麒麟便签的数据'),
    )
    for key, label, rels, desc in personal:
        paths = [os.path.join(home, rel) for rel in rels]
        exist = [p for p in paths if os.path.exists(p)]
        p = exist[0] if exist else paths[0]
        it = _item(key, label, p, desc, default=(key != 'gpg'))
        if not it['exists']:
            it['default'] = False
            it['warn'] = '本机没找到（没装这个软件或没用过）'
        items.append(it)

    if preset == 'home':
        return _fill_sizes(items)

    # ---- ② 系统配置
    cfg = [
        ('fstab', '/etc/fstab', '磁盘挂载表：装完系统对不上分区就靠它'),
        ('hosts', '/etc/hosts', '主机名映射（共享、内网访问常改这里）'),
        ('hostname', '/etc/hostname', '本机电脑名'),
        ('grub', '/etc/default/grub', '启动菜单参数（改错过会开不了机）'),
        ('samba', '/etc/samba', '共享文件夹的设置与账号'),
        ('ssh', '/etc/ssh', '远程登录（SSH）服务配置'),
        ('apt', '/etc/apt/sources.list', '软件源地址（重装后要重配）'),
        ('aptd', '/etc/apt/sources.list.d', '额外的软件源'),
        ('nm', '/etc/NetworkManager/system-connections', '保存过的 Wi-Fi 密码与有线网络配置'),
        ('cups', '/etc/cups', '打印机配置'),
        ('kysec', '/etc/kysec', '麒麟安全（执行控制）白名单'),
        ('sudoers', '/etc/sudoers.d', '免密/管理员授权规则'),
        ('fonts', '/etc/fonts', '字体配置'),
        ('x11', '/etc/X11/xorg.conf', '显卡/分辨率特殊配置（如果有）'),
        ('sysd', '/etc/systemd/system', '自己加的开机服务'),
        ('rclocal', '/etc/rc.local', '开机自启脚本（如果有）'),
        ('cron', '/var/spool/cron/crontabs', '定时任务'),
        ('lightdm', '/etc/lightdm', '登录界面配置'),
        ('polkit', '/etc/polkit-1', '授权弹窗规则'),
    ]
    for key, path, desc in cfg:
        items.append(_item('cfg_' + key, path, path, desc, default=True))

    for key, label, cmd, desc in EXPORT_DEFS:
        items.append(_item(key, label, cmd, desc, default=True, kind='cmd'))

    if preset == 'config':
        return _fill_sizes(items)

    # ---- ③ 整机可搬走
    extra = (
        ('opt', '/opt', '自己装在 /opt 的软件（例如麒麟运管在 /opt/kylinops）', True),
        ('usrlocal', '/usr/local', '手动编译安装的程序与库', True),
        ('www', '/var/www', '网站文件', True),
        ('srv', '/srv', '服务数据目录（FTP、Git 仓库等）', True),
        ('docker', '/var/lib/docker/volumes', 'Docker 数据卷（可能很大）', False),
        ('root', '/root', '管理员家目录（谨慎，可能含密钥）', False),
    )
    for key, path, desc, dflt in extra:
        items.append(_item('full_' + key, path, path, desc, default=dflt))
    if is_linux():
        items.append(_item('exp_db', 'MySQL / MariaDB 导出', 'mysqldump --all-databases', '装了数据库才有',
                           default=True, kind='cmd'))
        items.append(_item('exp_pg', 'PostgreSQL 导出', 'pg_dumpall', '装了数据库才有',
                           default=True, kind='cmd'))
    return _fill_sizes(items)


def _fill_sizes(items):
    for it in items:
        if it['kind'] == 'cmd':
            it['exists'] = _cmd_available(it['path'])
            it['size'], it['files'] = 0, 0
            continue
        if it['exists']:
            it['size'], it['files'] = size_of(it['path'])
        else:
            it['size'], it['files'] = 0, 0
    return items


def _cmd_available(cmd):
    if not is_linux():
        return False
    exe = cmd.split()[0]
    return bool(shutil.which(exe) or os.path.exists(exe))


def plan(items):
    picked = [it for it in items if it['default'] and (it['exists'] or it['kind'] == 'cmd')]
    return {'items': picked,
            'total': sum(it['size'] for it in picked),
            'files': sum(it['files'] for it in picked),
            'count': len(picked),
            'missing': [it for it in items if not it['exists'] and it['kind'] == 'path']}


# ---------------------------------------------------------------- 备份执行
def _ts():
    return time.strftime('%Y%m%d-%H%M%S')


def default_name(preset='home'):
    return '备份-%s-%s' % (platform.node() or 'kylin', _ts())


def readme_text(meta):
    lines = [
        '这是一份「%s」生成的备份包' % APP_TITLE,
        '',
        '■ 这份备份是什么',
        '  备份时间：%s' % meta['time'],
        '  来自电脑：%s（%s / %s）' % (meta['host'], meta['os'], meta['arch']),
        '  备份方案：%s' % meta['preset_title'],
        '  包含内容：%d 项，累计 %s，约 %d 个文件' % (meta['count'], human_size(meta['total']), meta['files']),
        '',
        '■ 怎么恢复（从简单到彻底）',
        '  1) 只想拿回个别文件：在麒麟的文件管理器里双击这个 .tar.gz 就能打开浏览，',
        '     找到文件直接拖出来，不会覆盖任何东西。',
        '  2) 整份恢复（会覆盖同名文件，请先确认）：',
        '        sudo tar -xzf %s -C /' % meta['archive'],
        '     恢复后把家目录属主改回自己（不改的话你自己反而打不开）：',
        '        sudo chown -R 你的用户名:你的用户名 /home/你的用户名',
        '  3) 系统配置（etc/ 开头那些）恢复后重启一次，共享 / 网络 / 打印一般就回到备份时的样子。',
        '',
        '■ 注意事项',
        '  · 备份里有你的私人文件，别随便发给别人；',
        '  · 备份放在「另一块硬盘 / U 盘」才算安全，和系统放同一个盘，盘坏了备份也没了；',
        '  · 本包不含系统本体（/usr、/var/lib 等），重装请用官方镜像。',
        '',
        '■ 内容明细',
    ]
    for it in meta['items']:
        lines.append('  · %-16s %-46s %s' % (it['label'][:16], it['src'], human_size(it['size'])))
    lines.append('')
    lines.append('（本文件由麒麟运管 · 一键备份自动生成）')
    return '\n'.join(lines)


def _add_text(tf, arcname, text):
    data = text.encode('utf-8', 'replace')
    info = tarfile.TarInfo(arcname)
    info.size = len(data)
    info.mtime = int(time.time())
    info.mode = 0o644
    tf.addfile(info, io.BytesIO(data))


def create_backup(items, dest_dir, preset='home', name='', progress=None, cancel=None, user_note=''):
    """执行备份。progress(stage, done, total, label)；cancel 传 threading.Event 可中止。"""
    dest_dir = os.path.abspath(dest_dir)
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except Exception as exc:
        return {'ok': False, 'message': '创建备份目录失败：%s' % exc}

    picked = [it for it in items if it['default'] and (it['exists'] or it['kind'] == 'cmd')]
    if not picked:
        return {'ok': False, 'message': '没有可备份的内容：所有项目都不存在，或都被取消了勾选'}

    total = sum(it['size'] for it in picked)
    free = free_space(dest_dir)
    if total and free and free < total + 64 * 1024 * 1024:
        return {'ok': False,
                'message': '目标位置空间不够：大约需要 %s，这里只剩 %s。\n请换一个位置（U 盘或另一块硬盘）。'
                           % (human_size(total), human_size(free))}

    arc_root = name or default_name(preset)
    archive = os.path.join(dest_dir, arc_root + '.tar.gz')
    meta = {
        'app': APP_TITLE, 'preset': preset,
        'preset_title': PRESETS.get(preset, {}).get('title', preset),
        'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'host': platform.node(),
        'os': '%s %s' % (platform.system(), platform.release()), 'arch': platform.machine(),
        'user': current_user(), 'note': user_note, 'archive': os.path.basename(archive),
        'count': len(picked), 'total': total, 'files': sum(it['files'] for it in picked),
        'dest': dest_dir,
        'items': [{'label': it['label'], 'src': it['path'], 'size': it['size'],
                   'files': it['files'], 'kind': it['kind']} for it in picked],
    }

    started = time.time()
    state = {'done': 0}
    skipped = []
    exported = 0

    def cb(stage, label, add=0):
        state['done'] += add
        if progress:
            try:
                progress(stage, state['done'], max(1, total), label)
            except Exception:
                pass

    if cancel is not None and cancel.is_set():
        return {'ok': False, 'message': '已取消'}

    try:
        tf = tarfile.open(archive, 'w:gz', compresslevel=4)
    except Exception as exc:
        return {'ok': False, 'message': '无法创建备份文件：%s' % exc}

    try:
        with tf:
            cb('start', '正在准备 %d 项内容' % len(picked))
            for it in picked:
                if cancel is not None and cancel.is_set():
                    raise KeyboardInterrupt()
                if it['kind'] == 'cmd':
                    cb('pack', '导出：%s' % it['label'])
                    text = run_export(it)
                    if text is None:
                        skipped.append('%s（本机没装或命令不可用）' % it['label'])
                        continue
                    safe = it['label'].replace('/', '_').replace('（', '(').replace('）', ')')
                    _add_text(tf, os.path.join(arc_root, '命令导出', safe + '.txt'), text)
                    exported += 1
                    continue
                if not it['exists']:
                    skipped.append('%s（不存在）' % it['label'])
                    continue
                cb('pack', '打包：%s' % it['label'])
                arcname = os.path.join(arc_root, it['path'].lstrip('/').replace(':', ''))
                try:
                    if os.path.isfile(it['path']):
                        tf.add(it['path'], arcname=arcname, recursive=False)
                        try:
                            cb('pack', '打包：%s' % it['label'], os.path.getsize(it['path']))
                        except Exception:
                            pass
                        continue
                    for root, dirs, files in os.walk(it['path'], onerror=lambda e: None):
                        if cancel is not None and cancel.is_set():
                            raise KeyboardInterrupt()
                        dirs[:] = [x for x in dirs if x not in ('__pycache__',)]
                        if root == it['path']:
                            rel_base = ''
                        else:
                            rel_base = os.path.relpath(root, it['path'])
                        for dname in dirs:
                            try:
                                src_dir = os.path.join(root, dname)
                                info = tf.gettarinfo(src_dir, arcname=os.path.join(arcname, rel_base, dname))
                                tf.addfile(info)
                            except Exception:
                                continue
                        for name in files:
                            fp = os.path.join(root, name)
                            try:
                                tf.add(fp, arcname=os.path.join(arcname, rel_base, name), recursive=False)
                                try:
                                    cb('pack', '打包：%s / %s' % (it['label'], name), os.path.getsize(fp))
                                except Exception:
                                    pass
                            except (PermissionError, OSError, IOError) as exc:
                                if len(skipped) < 400:
                                    skipped.append('%s（%s）' % (fp, exc.__class__.__name__))
                except KeyboardInterrupt:
                    raise
                except Exception as exc:  # noqa
                    skipped.append('%s（%s）' % (it['label'], exc))
            # 说明与清单放最后写进包里（tar 允许任意顺序）
            meta['skipped'] = skipped[:200]
            meta['exported'] = exported
            meta['duration'] = round(time.time() - started, 1)
            _add_text(tf, os.path.join(arc_root, '备份说明.txt'), readme_text(meta))
            _add_text(tf, os.path.join(arc_root, '清单.json'),
                      json.dumps(meta, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        try:
            os.remove(archive)
        except Exception:
            pass
        return {'ok': False, 'message': '已取消备份：没写完的文件已删除，硬盘上不留半成品'}
    except Exception as exc:  # noqa
        try:
            os.remove(archive)
        except Exception:
            pass
        return {'ok': False, 'message': '备份失败：%s' % exc}

    if progress:
        try:
            progress('verify', total, max(1, total), '正在校验备份文件（算 SHA256 指纹）')
        except Exception:
            pass
    sha = sha256_of(archive)
    size = os.path.getsize(archive)
    try:
        with open(archive + '.sha256', 'w', encoding='utf-8') as fp:
            fp.write('%s  %s\n' % (sha, os.path.basename(archive)))
    except Exception:
        pass
    if progress:
        try:
            progress('done', total, max(1, total), '备份完成')
        except Exception:
            pass

    return {'ok': True, 'archive': archive, 'size': size, 'sha256': sha, 'meta': meta,
            'skipped': skipped, 'duration': meta['duration'], 'dest': dest_dir,
            'message': '备份完成：%s（%s，用时 %.1f 秒）'
                       % (os.path.basename(archive), human_size(size), meta['duration'])}


def run_export(item):
    """执行「命令导出」项目，返回文本；不可用返回 None。"""
    if not is_linux():
        return None
    cmd = item['path']
    try:
        if cmd.startswith('mysqldump'):
            if not shutil.which('mysqldump'):
                return None
            out = subprocess.check_output('mysqldump --all-databases 2>/dev/null | gzip -c | base64',
                                          shell=True, timeout=3600)
            return ('# 数据库导出（base64 + gzip）\n'
                    '# 恢复：base64 -d 本文件 | gunzip | mysql -uroot -p\n' + out.decode())
        if cmd.startswith('pg_dumpall'):
            if not shutil.which('pg_dumpall'):
                return None
            out = subprocess.check_output('pg_dumpall 2>/dev/null', shell=True, timeout=3600)
            return out.decode('utf-8', 'replace')
        exe = cmd.split()[0]
        if not (shutil.which(exe) or os.path.exists(exe)):
            return None
        out = subprocess.check_output(cmd, shell=True, stderr=subprocess.STDOUT, timeout=180)
        return '# 命令：%s\n\n%s' % (cmd, out.decode('utf-8', 'replace'))
    except Exception:
        return None


def sha256_of(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fp:
            while True:
                b = fp.read(chunk)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except Exception:
        return ''


def list_backups(dest_dir):
    out = []
    try:
        names = sorted(os.listdir(dest_dir), reverse=True)
    except Exception:
        return out
    for name in names:
        if not name.endswith('.tar.gz'):
            continue
        path = os.path.join(dest_dir, name)
        try:
            st = os.stat(path)
        except Exception:
            continue
        out.append({'name': name, 'path': path, 'size': st.st_size,
                    'time': time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))})
    return out


def delete_backup(path):
    try:
        os.remove(path)
        extra = path + '.sha256'
        if os.path.exists(extra):
            os.remove(extra)
        return True, '已删除：%s' % os.path.basename(path)
    except Exception as exc:
        return False, '删除失败：%s' % exc


def suggest_dest(home=None):
    """推荐备份位置：上次用过的 → /data 分区 → U 盘 → 家目录。"""
    home = home or home_of()
    cands = []
    for p in recent_dests():
        if os.path.isdir(p):
            cands.append({'path': p, 'label': '上次用的：%s' % p, 'free': free_space(p),
                          'exists': True})
    cands.append({'path': '/data/备份', 'label': '/data/备份 （数据分区，最推荐）',
                  'free': free_space('/data') if os.path.isdir('/data') else 0,
                  'exists': os.path.isdir('/data')})
    cands.append({'path': os.path.join(home, '备份'), 'label': '家目录/备份 （不推荐：和系统同一个盘）',
                  'free': free_space(home), 'exists': True})
    if not is_linux():
        cands[0:] = [c for c in cands if c['path'].startswith(home) or os.path.isdir(c['path'])]
        return cands
    for base in ('/media', '/run/media'):
        if not os.path.isdir(base):
            continue
        try:
            for entry in sorted(os.listdir(base)):
                p = os.path.join(base, entry)
                if not os.path.isdir(p) or entry in ('cdrom',):
                    continue
                # /media/<user>/<vol> 或 /media/<vol>
                subs = [os.path.join(p, s) for s in (os.listdir(p) if os.access(p, os.R_OK) else [])]
                subs = [s for s in subs if os.path.isdir(s)]
                targets = subs or [p]
                for t in targets:
                    cands.append({'path': os.path.join(t, '备份'), 'label': 'U 盘/移动盘：%s' % t,
                                  'free': free_space(t), 'exists': True})
        except Exception:
            continue
    return cands


# ---------------------------------------------------------------- 备份位置：记忆与校验
def config_dir():
    """配置文件目录：Linux 用 ~/.config/kylinops，Windows 用 %APPDATA%\\kylinops。"""
    if is_linux():
        base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    else:
        base = os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')
    return os.path.join(base, 'kylinops')


def pref_file():
    return os.path.join(config_dir(), 'backup.json')


def load_prefs():
    try:
        with open(pref_file(), 'r', encoding='utf-8') as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_prefs(**kw):
    data = load_prefs()
    for k, v in kw.items():
        data[k] = v
    try:
        os.makedirs(config_dir(), exist_ok=True)
        with open(pref_file(), 'w', encoding='utf-8') as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return data


def recent_dests(limit=6):
    out = []
    for p in (load_prefs().get('recent') or []):
        if p and p not in out:
            out.append(p)
    return out[:limit]


def remember_dest(path):
    """记下这次用的位置（并做一份最近用过的列表）。"""
    path = os.path.abspath(os.path.expanduser(path))
    rec = [p for p in (load_prefs().get('recent') or []) if p != path]
    rec.insert(0, path)
    return save_prefs(dest=path, recent=rec[:8])


SYSTEM_DIRS = ('/bin', '/boot', '/dev', '/etc', '/lib', '/proc', '/root', '/run',
               '/sbin', '/sys', '/usr', '/var/lib')


def check_dest(text, want_exist=False):
    """校验用户给的备份位置（下拉里的、文件管理器选的、手打/粘贴的都走这里）。

    返回 dict(ok, path, msg, warn, exists, created, free)。不合格时 msg 就是给人看的原因。
    """
    raw = (text or '').strip().strip('"').strip("'")
    if not raw:
        return {'ok': False, 'path': '', 'msg': '还没选位置：可以点「选择文件夹…」，也可以直接把路径粘进框里',
                'warn': '', 'exists': False, 'created': False, 'free': 0}
    p = os.path.expandvars(os.path.expanduser(raw))
    if not os.path.isabs(p):
        p = os.path.abspath(p)
    if os.path.exists(p) and not os.path.isdir(p):
        return {'ok': False, 'path': p, 'msg': '这是文件，不是文件夹：%s' % p,
                'warn': '', 'exists': True, 'created': False, 'free': 0}

    warn = ''
    if is_linux():
        for sd in SYSTEM_DIRS:
            if p == sd or p.startswith(sd + '/'):
                warn = '这个位置在系统目录里（%s），重装系统后会被清掉，建议换到数据分区 /data 或 U 盘' % sd
                break

    if os.path.isdir(p):
        if not os.access(p, os.W_OK | os.X_OK):
            return {'ok': False, 'path': p,
                    'msg': '这个文件夹没有写入权限（多半是系统目录）。换个位置，或用管理员方式启动运管',
                    'warn': '', 'exists': True, 'created': False, 'free': 0}
        return {'ok': True, 'path': p, 'msg': '', 'warn': warn,
                'exists': True, 'created': False, 'free': free_space(p)}

    # 还不存在：找到最近一个存在的上级目录，看能不能在那里建
    parent = os.path.dirname(p)
    while parent and not os.path.exists(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            break
        parent = nxt
    if not parent or not os.path.isdir(parent):
        return {'ok': False, 'path': p, 'msg': '这个路径用不了，找不到能写入的上级目录：%s' % p,
                'warn': '', 'exists': False, 'created': False, 'free': 0}
    if not os.access(parent, os.W_OK | os.X_OK):
        return {'ok': False, 'path': p,
                'msg': '上级目录 %s 没有写入权限，换个位置或用管理员方式启动运管' % parent,
                'warn': '', 'exists': False, 'created': False, 'free': 0}
    return {'ok': True, 'path': p, 'msg': '这个文件夹还不存在，开始备份时自动新建',
            'warn': warn, 'exists': False, 'created': True, 'free': free_space(parent)}


# ---------------------------------------------------------------- 还原（放回去）
RESTORE_KEEP_DIR = '_还原前原文件'
RESTORE_EXPORT_DIR = '_还原出来的清单'


def _arc_root_of(path):
    base = os.path.basename(path)
    for suffix in ('.tar.gz', '.tgz'):
        if base.lower().endswith(suffix):
            return base[:-len(suffix)]
    return os.path.splitext(base)[0]


def _norm_arc(name):
    """tar 里的成员名统一成 / 分隔（tarfile 会把 add() 传进来的名字转成 /）。"""
    return str(name).replace('\\', '/')


def _arc_prefix(arc_root, src):
    rel = _norm_arc(str(src).lstrip('/').replace(':', '')).strip('/')
    root = _norm_arc(arc_root).strip('/')
    return root + '/' + rel if rel else root


def _member_in(name, prefix):
    n, p = _norm_arc(name), _norm_arc(prefix).rstrip('/')
    return n == p or n.startswith(p + '/')


def open_manifest(path):
    """读包里的「清单.json」，返回 dict；读不到返回 {}。"""
    try:
        with tarfile.open(path, 'r:gz') as tf:
            for m in tf.getmembers():
                if os.path.basename(m.name) == '清单.json':
                    fh = tf.extractfile(m)
                    if fh is None:
                        continue
                    return json.loads(fh.read().decode('utf-8', 'replace'))
    except Exception:
        return {}
    return {}


def find_sumfile(path):
    """找对应的 .sha256 指纹文件（允许被改过名）。"""
    cand = path + '.sha256'
    if os.path.isfile(cand):
        return cand
    d = os.path.dirname(path) or '.'
    base = os.path.basename(path)
    try:
        for n in os.listdir(d):
            if not n.endswith('.sha256'):
                continue
            fp = os.path.join(d, n)
            try:
                with open(fp, 'r', encoding='utf-8', errors='replace') as fh:
                    line = fh.readline().strip()
                if base in line:
                    return fp
            except Exception:
                continue
    except Exception:
        pass
    return ''


def verify_archive(path):
    """校验备份包：有指纹就比对，没指纹就退一步确认能打开。"""
    res = {'ok': False, 'state': '', 'sha256': '', 'expect': '', 'size': 0,
           'sumfile': '', 'message': ''}
    if not os.path.isfile(path):
        res['state'] = 'missing'
        res['message'] = '找不到这个备份文件：%s' % path
        return res
    res['size'] = os.path.getsize(path)
    res['sha256'] = sha256_of(path)
    sumfile = find_sumfile(path)
    res['sumfile'] = sumfile
    expect = ''
    if sumfile:
        try:
            with open(sumfile, 'r', encoding='utf-8', errors='replace') as fh:
                first = fh.readline().strip().split()
            if first and len(first[0]) == 64:
                expect = first[0].lower()
        except Exception:
            expect = ''
    res['expect'] = expect
    if expect:
        if expect == res['sha256']:
            res['ok'] = True
            res['state'] = 'ok'
            res['message'] = '指纹一致：这个包没坏，也没被人改过'
        else:
            res['state'] = 'mismatch'
            res['message'] = '指纹对不上！这个包可能拷坏了或被改过，不建议直接拿它还原'
        return res
    try:
        with tarfile.open(path, 'r:gz') as tf:
            next(iter(tf.getmembers()), None)
        res['ok'] = True
        res['state'] = 'nosum'
        res['message'] = '没找到指纹文件（.sha256），只能确认这个包能正常打开，确认不了有没有被改过'
    except Exception as exc:
        res['state'] = 'broken'
        res['message'] = '这个包打不开：%s' % exc
    return res


def _size_close(a, b):
    """判断「本机现在的大小」和「备份里记的大小」是否算一样。

    这里用精确相等：大小是从同一套 du/walk 得出来的，真没动过就会完全一致；
    留 4KB 缓冲会让"只写了几十字节的小文件"被判成一样，反而跳过不还原。
    """
    try:
        return int(a) == int(b)
    except Exception:
        return False


def plan_restore(path, dest_root='', progress=None):
    """分析这个包里有什么、放回去会发生什么。

    返回 {'ok', 'message', 'meta', 'arc_root', 'rows'}；每行 state：
      new       本机没有，会新增
      overwrite 本机有，会覆盖（覆盖前自动留底）
      same      本机已经有了，内容一致，会跳过
      note      这是「命令导出」的文本清单，不往系统里写，只解出来给你看
    """
    if not os.path.isfile(path):
        return {'ok': False, 'message': '找不到备份文件：%s' % path}
    meta = open_manifest(path)
    if not meta:
        return {'ok': False, 'message': '这个包里没有「清单.json」，判断不出内容。可能是别的工具做的压缩包，'
                                        '或者包损坏了。'}
    arc_root = _arc_root_of(path)
    if progress:
        try:
            progress('scan', 0, 1, '正在扫描包里的内容')
        except Exception:
            pass
    members = []
    try:
        with tarfile.open(path, 'r:gz') as tf:
            for m in tf.getmembers():
                members.append((m.name, m.size, m.isdir(), m.issym() or m.islnk()))
    except Exception as exc:
        return {'ok': False, 'message': '这个包打不开：%s' % exc}

    rows = []
    for it in meta.get('items') or []:
        src = it.get('src') or ''
        kind = it.get('kind') or 'path'
        label = it.get('label') or src
        row = {'label': label, 'src': src, 'kind': kind, 'arc_bytes': 0, 'hits': 0,
               'arch_size': it.get('size') or 0, 'arch_files': it.get('files') or 0,
               'state': 'note', 'note': ''}
        if kind == 'cmd':
            exp = _arc_prefix(arc_root, '命令导出')
            hits = [m for m in members if _member_in(m[0], exp)]
            row['hits'] = len(hits)
            row['arc_bytes'] = sum(m[1] for m in hits if not m[2])
            row['state'] = 'note' if hits else 'same'
            row['note'] = '文本清单，只解出来给你对照，不会写回系统'
            rows.append(row)
            continue
        prefix = _arc_prefix(arc_root, src)
        hits = [m for m in members if _member_in(m[0], prefix)]
        row['hits'] = len(hits)
        row['arc_bytes'] = sum(m[1] for m in hits if not m[2])
        if not hits:
            row['state'] = 'same'
            row['note'] = '包里没有这项内容'
            rows.append(row)
            continue
        if dest_root:
            row['state'] = 'new'
            row['note'] = '会解到「%s」下面，本机原来的文件不动' % dest_root
            rows.append(row)
            continue
        if not src:
            row['state'] = 'note'
            rows.append(row)
            continue
        if not os.path.exists(src):
            row['state'] = 'new'
            row['note'] = '本机没有这个位置，会新建'
            rows.append(row)
            continue
        lsize, lfiles = size_of(src)
        if _size_close(lsize, row['arch_size']) and (not row['arch_files'] or lfiles == row['arch_files']):
            row['state'] = 'same'
            row['note'] = '本机已经有了，大小/文件数一致，跳过'
        else:
            row['state'] = 'overwrite'
            row['note'] = '本机已有（%s / %d 个文件），会覆盖，覆盖前先留底' % (human_size(lsize), lfiles)
        rows.append(row)

    return {'ok': True, 'message': '', 'meta': meta, 'arc_root': arc_root, 'rows': rows,
            'host': meta.get('host') or '', 'time': meta.get('time') or '',
            'preset_title': meta.get('preset_title') or '', 'dest': meta.get('dest') or ''}


def _keep_rel(target):
    p = os.path.abspath(target).lstrip('/')
    return p.replace(':', '')


def _safe_join(base, rel):
    """把 rel 拼到 base 下，并挡住 ../ 和绝对路径这类越界写法。"""
    rel = rel.replace('\\', '/').lstrip('/')
    parts = []
    for seg in rel.split('/'):
        if seg in ('', '.'):
            continue
        if seg == '..':
            parts.append('__up__')
            continue
        parts.append(seg)
    out = os.path.abspath(os.path.join(base, *parts)) if parts else os.path.abspath(base)
    if not (out == os.path.abspath(base) or out.startswith(os.path.abspath(base) + os.sep)):
        return ''
    return out


def restore_archive(path, rows, dest_root='', keep_root='', progress=None, cancel=None):
    """把备份放回去。

    rows       plan_restore 出来的行，只处理你勾选的（state 为 new / overwrite / note）
    dest_root  非空时=「还原到另一个文件夹」（试还原），本机原文件一个都不动
    keep_root  覆盖前留底的根目录（默认放到备份包旁边）
    返回 {'ok','message','restored','skipped','failed','keep_dir','need_restart','errors'}
    """
    picked = [r for r in rows if r.get('_checked') and r.get('state') in ('new', 'overwrite', 'note')]
    if not picked:
        return {'ok': False, 'message': '没有勾选任何要还原的内容'}
    if not os.path.isfile(path):
        return {'ok': False, 'message': '找不到备份文件：%s' % path}

    arc_root = _arc_root_of(path)
    ts = time.strftime('%Y%m%d-%H%M%S')
    keep_root = keep_root or os.path.dirname(path)
    keep_dir = os.path.join(keep_root, RESTORE_KEEP_DIR, ts)
    export_dir = os.path.join(keep_root, RESTORE_EXPORT_DIR, ts) if dest_root == '' else \
        os.path.join(dest_root, RESTORE_EXPORT_DIR)

    # 先确认目标可写（一步错，别等解到一半才发现）
    for r in picked:
        if r['state'] == 'note' or dest_root:
            continue
        src = r.get('src') or ''
        probe = src if os.path.isdir(src) else (os.path.dirname(src) or '/')
        while probe and not os.path.exists(probe):
            nxt = os.path.dirname(probe)
            if nxt == probe:
                break
            probe = nxt
        if probe and not os.access(probe, os.W_OK | os.X_OK):
            return {'ok': False,
                    'message': '没有权限往「%s」里写。\n\n系统配置（/etc 那些）需要用管理员方式启动运管再还原；'
                               '家目录里的文件普通权限就行。' % (probe or src)}

    # 前缀按长度从长到短排：像「文档」和「文档/WeChat Files」是嵌套的，必须让更具体的先匹配
    prefixes = []
    for r in picked:
        if r['state'] == 'note' or r['kind'] == 'cmd':
            prefixes.append((_arc_prefix(arc_root, '命令导出'), r, 'note'))
        else:
            prefixes.append((_arc_prefix(arc_root, r['src']), r, 'path'))
    prefixes.sort(key=lambda x: len(x[0]), reverse=True)

    total = sum(r.get('arc_bytes') or 0 for r in picked) or 1
    state = {'done': 0, 'restored': 0, 'skipped': 0, 'failed': 0}
    errors = []
    need_restart = False

    def cb(label, add=0):
        state['done'] += add
        if progress:
            try:
                progress('restore', state['done'], max(1, total), label)
            except Exception:
                pass

    try:
        tf = tarfile.open(path, 'r:gz')
    except Exception as exc:
        return {'ok': False, 'message': '这个包打不开：%s' % exc}

    try:
        with tf:
            for m in tf.getmembers():
                if cancel is not None and cancel.is_set():
                    raise KeyboardInterrupt()
                hit = None
                for prefix, row, mode in prefixes:
                    if _member_in(m.name, prefix):
                        hit = (prefix, row, mode)
                        break
                if hit is None:
                    continue
                prefix, row, mode = hit
                if m.isdir():
                    rel = _norm_arc(m.name)[len(_norm_arc(prefix)):].lstrip('/')
                    base = export_dir if mode == 'note' else (dest_root or row.get('src') or '')
                    if not base:
                        state['skipped'] += 1
                        continue
                    tgt = _safe_join(base, rel) if rel else os.path.abspath(base)
                    if not tgt:
                        state['skipped'] += 1
                        continue
                    try:
                        os.makedirs(tgt, exist_ok=True)
                    except Exception as exc:
                        state['failed'] += 1
                        errors.append('%s：%s' % (tgt, exc))
                    continue
                if m.issym() or m.islnk() or not m.isfile():
                    state['skipped'] += 1
                    continue
                rel = _norm_arc(m.name)[len(_norm_arc(prefix)):].lstrip('/')
                if mode == 'note':
                    target = _safe_join(export_dir, rel) if rel else ''
                elif dest_root:
                    target = _safe_join(dest_root, rel) if rel else ''
                else:
                    target = _safe_join(row.get('src') or '', rel) if rel else ''
                if not target:
                    state['skipped'] += 1
                    continue
                try:
                    if os.path.isdir(target):
                        state['skipped'] += 1
                        continue
                    # 覆盖前留底（只留真正会被盖掉的那一份）
                    if os.path.exists(target) and not dest_root:
                        kb = os.path.join(keep_dir, _keep_rel(target))
                        try:
                            os.makedirs(os.path.dirname(kb), exist_ok=True)
                            shutil.copy2(target, kb)
                        except Exception:
                            pass
                    parent = os.path.dirname(target)
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    fh = tf.extractfile(m)
                    if fh is None:
                        state['skipped'] += 1
                        continue
                    with open(target, 'wb') as out:
                        shutil.copyfileobj(fh, out, 1024 * 1024)
                    fh.close()
                    try:
                        os.chmod(target, (m.mode & 0o777) or 0o644)
                    except Exception:
                        pass
                    try:
                        os.utime(target, (m.mtime, m.mtime))
                    except Exception:
                        pass
                    state['restored'] += 1
                    if not dest_root and str(row.get('src') or '').startswith('/etc'):
                        need_restart = True
                    cb('放回：%s' % target[-70:], m.size)
                except Exception as exc:
                    state['failed'] += 1
                    if len(errors) < 40:
                        errors.append('%s：%s' % (target, exc))
    except KeyboardInterrupt:
        return {'ok': False, 'message': '已停止还原。已经放回去的文件不会自动回退；'
                                        '它们原来的版本都在留底目录里：%s' % keep_dir,
                'keep_dir': keep_dir, 'restored': state['restored']}
    except Exception as exc:
        return {'ok': False, 'message': '还原过程中出错：%s' % exc, 'keep_dir': keep_dir,
                'restored': state['restored']}

    kept = os.path.isdir(keep_dir)
    msg = '还原完成：放回 %d 个文件' % state['restored']
    if state['skipped']:
        msg += '，跳过 %d 个' % state['skipped']
    if state['failed']:
        msg += '，失败 %d 个' % state['failed']
    if kept and not dest_root:
        msg += '。被覆盖的原文件都留底在：%s' % keep_dir
    if need_restart:
        msg += '。系统配置已更新，重启后生效（或重启相应服务）'
    return {'ok': state['failed'] == 0 or state['restored'] > 0,
            'message': msg, 'restored': state['restored'], 'skipped': state['skipped'],
            'failed': state['failed'], 'keep_dir': keep_dir if kept else '',
            'export_dir': export_dir if os.path.isdir(export_dir) else '',
            'need_restart': need_restart, 'errors': errors}


# ---------------------------------------------------------------- 自检 / 命令行
def selftest():
    ok = True
    print('== %s 自检 ==' % APP_TITLE)
    print('Python %s / %s / %s' % (platform.python_version(), platform.system(), platform.machine()))
    for key in PRESET_ORDER:
        items = items_for(key)
        pl = plan(items)
        print('方案 %-6s：%2d 项 / 默认勾选 %2d 项 / 预计 %s / 约 %d 个文件'
              % (key, len(items), pl['count'], human_size(pl['total']), pl['files']))
        if not items:
            ok = False
            print('  !! 方案为空')
    dests = suggest_dest()
    print('推荐备份位置 %d 个：' % len(dests))
    for d in dests[:5]:
        print('  - %-50s 可用 %s' % (d['label'], human_size(d['free'])))

    tmp = tempfile.mkdtemp(prefix='kylinops-bk-')
    try:
        src = os.path.join(tmp, '演示文件')
        os.makedirs(src)
        with open(os.path.join(src, '说明.txt'), 'w', encoding='utf-8') as fp:
            fp.write('这是自检生成的示例文件\n')
        os.makedirs(os.path.join(src, '子目录'))
        with open(os.path.join(src, '子目录', 'a.txt'), 'w', encoding='utf-8') as fp:
            fp.write('12345\n')
        item = _item('demo', '演示目录', src, '自检用', True)
        _fill_sizes([item])
        out = os.path.join(tmp, 'out')
        res = create_backup([item], out, 'home', name='自检备份')
        if not res.get('ok'):
            ok = False
            print('  !! 小备份失败：%s' % res.get('message'))
        else:
            print('小备份通过：%s / %s / sha256 %s…'
                  % (os.path.basename(res['archive']), human_size(res['size']), res['sha256'][:12]))
            lb = list_backups(out)
            if not lb:
                ok = False
                print('  !! 备份列表为空')
            else:
                print('备份列表通过：%s' % lb[0]['name'])
            # 验证包内说明与清单存在
            with tarfile.open(res['archive']) as tf:
                names = tf.getnames()
                need = [n for n in names if n.endswith('备份说明.txt') or n.endswith('清单.json')]
                if len(need) != 2:
                    ok = False
                    print('  !! 包内说明/清单缺失：%s' % need)
                else:
                    print('包内说明与清单通过：%s' % ', '.join(os.path.basename(x) for x in need))

            # ---- 还原自检：① 试还原到另一个文件夹 ② 覆盖本机文件并检查留底
            if res.get('ok'):
                v = verify_archive(res['archive'])
                if not v['ok']:
                    ok = False
                    print('  !! 指纹校验失败：%s' % v['message'])
                else:
                    print('指纹校验通过：%s' % v['state'])
                plan_ = plan_restore(res['archive'], dest_root=os.path.join(tmp, '试还原'))
                if not plan_.get('ok'):
                    ok = False
                    print('  !! 分析还原失败：%s' % plan_.get('message'))
                else:
                    for r in plan_['rows']:
                        r['_checked'] = True
                    out2 = restore_archive(res['archive'], plan_['rows'],
                                           dest_root=os.path.join(tmp, '试还原'),
                                           progress=None)
                    if not out2.get('ok') or out2['restored'] < 2:
                        ok = False
                        print('  !! 试还原失败：%s' % out2.get('message'))
                    else:
                        print('试还原通过：%d 个文件（%s）' % (out2['restored'], out2.get('message')))

                # 改掉原文件，再整份还原，看会不会留底
                victim = os.path.join(src, '说明.txt')
                with open(victim, 'w', encoding='utf-8') as fp:
                    fp.write('改过的内容（还原后应该被换回原文）\n')
                plan2 = plan_restore(res['archive'])
                if not plan2.get('ok') or not plan2['rows']:
                    ok = False
                    print('  !! 还原分析失败：%s' % plan2.get('message'))
                else:
                    for r in plan2['rows']:
                        r['_checked'] = True
                    out3 = restore_archive(res['archive'], plan2['rows'],
                                           keep_root=os.path.join(tmp, '留底'))
                    with open(victim, 'r', encoding='utf-8') as fp:
                        back = fp.read()
                    kept = out3.get('keep_dir') or ''
                    if '示例文件' not in back:
                        ok = False
                        print('  !! 还原后内容没变回来：%s' % back.strip()[:30])
                    elif not kept or not os.path.isdir(kept):
                        ok = False
                        print('  !! 没有生成留底目录')
                    else:
                        print('覆盖还原通过：放回 %d 个，留底在 %s'
                              % (out3['restored'], os.path.basename(kept)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('结果：%s' % ('全部通过' if ok else '有失败项'))
    return 0 if ok else 1


def _cli(argv):
    args = list(argv[1:])

    def _arg(flag, default=None):
        if flag in args:
            i = args.index(flag)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    preset = _arg('--preset', 'home')
    dest = _arg('--dest')
    if '--selftest' in args:
        return selftest()
    arc = _arg('--file')
    if '--verify' in args:
        if not arc:
            print('用法：--verify --file 备份包.tar.gz')
            return 2
        v = verify_archive(arc)
        print('校验：%s' % v['state'])
        print(v['message'])
        print('实际 sha256：%s' % v['sha256'])
        print('文件里记录：%s' % (v['expect'] or '（没有指纹文件）'))
        return 0 if v['ok'] else 1
    if '--restore-plan' in args:
        if not arc:
            print('用法：--restore-plan --file 备份包.tar.gz [--to 目录]')
            return 2
        pl2 = plan_restore(arc, dest_root=_arg('--to', ''))
        if not pl2.get('ok'):
            print('失败：%s' % pl2.get('message'))
            return 1
        print('来自 %s（%s）/ 方案 %s / 共 %d 项'
              % (pl2['host'], pl2['time'], pl2['preset_title'], len(pl2['rows'])))
        for r in pl2['rows']:
            mark = {'new': '新增', 'overwrite': '覆盖', 'same': '跳过', 'note': '清单'}[r['state']]
            print(' [%s] %-18s %-40s %9s  %s'
                  % (mark, r['label'][:18], r['src'][:40], human_size(r['arc_bytes']), r['note'][:30]))
        return 0
    if '--restore' in args:
        if not arc:
            print('用法：--restore --file 备份包.tar.gz [--to 目录] [--keep 目录] [--only 标签]')
            return 2
        to = _arg('--to', '')
        keep = _arg('--keep', '')
        only = _arg('--only', '')
        pl2 = plan_restore(arc, dest_root=to)
        if not pl2.get('ok'):
            print('失败：%s' % pl2.get('message'))
            return 1
        for r in pl2['rows']:
            if only:
                r['_checked'] = (only in r['label'] or only in r['src'])
            else:
                r['_checked'] = r['state'] in ('new', 'overwrite')

        def rprog(stage, done, total, label):
            pct = int(100.0 * done / total) if total else 0
            sys.stdout.write('\r[%3d%%] %s\033[K' % (pct, label[:64]))
            sys.stdout.flush()

        out4 = restore_archive(arc, pl2['rows'], dest_root=to, keep_root=keep, progress=rprog)
        print('')
        print(out4.get('message'))
        for line in (out4.get('errors') or [])[:8]:
            print('  失败：%s' % line)
        return 0 if out4.get('ok') else 1
    if '--plan' in args:
        items = items_for(preset)
        pl = plan(items)
        print('方案：%s' % PRESETS[preset]['title'])
        print('默认勾选 %d 项，预计 %s，约 %d 个文件' % (pl['count'], human_size(pl['total']), pl['files']))
        for it in items:
            mark = '√' if (it['default'] and it['exists']) else ('·' if it['exists'] else '×')
            print(' %s %-18s %-42s %9s %6d 个  %s'
                  % (mark, it['label'][:18], it['path'][:42], human_size(it['size']),
                     it['files'], it['desc'][:36]))
        return 0
    if '--list' in args:
        d = dest or suggest_dest()[0]['path']
        for b in list_backups(d):
            print('%-46s %9s  %s' % (b['name'], human_size(b['size']), b['time']))
        return 0
    if '--run' in args:
        d = dest or suggest_dest()[0]['path']
        items = items_for(preset)

        def prog(stage, done, total, label):
            pct = int(100.0 * done / total) if total else 0
            sys.stdout.write('\r[%3d%%] %s\033[K' % (pct, label[:64]))
            sys.stdout.flush()

        res = create_backup(items, d, preset, progress=prog)
        print('')
        print(res.get('message'))
        for line in (res.get('skipped') or [])[:10]:
            print('  跳过：%s' % line)
        return 0 if res.get('ok') else 1
    print(__doc__)
    return 0


if __name__ == '__main__':
    sys.exit(_cli(sys.argv))
