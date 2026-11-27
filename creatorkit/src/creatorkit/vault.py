"""Obsidian 库相关：文件名、附件命名、按 ck_id 找笔记。

素材库的结构（与库里 Custom Attachment Location 插件的规范一致）：

    素材库/
    ├── 索引.md
    ├── 2026-11/                           ← 博主只有一篇时按采集的年月放
    │   ├── 视频标题.md
    │   └── assets/视频标题/file-时间戳.mp4
    └── 博主名/                            ← 同一博主有两篇及以上才建文件夹
        ├── 视频标题.md                     ← 笔记，正文用 ![](file-时间戳.mp4) 只写文件名引用
        └── assets/视频标题/file-时间戳.mp4

只写文件名的引用最不怕挪动：笔记在 Obsidian 里移动时插件会带走附件文件夹；
在资源管理器里移动忘了带附件，Obsidian 也会按文件名在整个库里找到它。
"""

from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

# 附件插件 specialCharacters（#^[]|*\<>:?/）和 Windows 不允许的 " 都不能出现在文件名里。
# 中文标题里换成对应的全角字符读起来最自然（插件只处理半角，不受影响）；# ^ 和控制字符换成 -。
_FULLWIDTH = str.maketrans({'"': '＂', ':': '：', '?': '？', '|': '｜', '*': '＊', '<': '＜', '>': '＞',
                            '/': '／', '\\': '＼', '[': '【', ']': '】'})
_SPECIAL = re.compile(r'[#^\x00-\x1f]')
ID_FIELD = 'ck_id'
ASSETS = 'assets'


def safe_name(text: str, max_len: int = 60) -> str:
    name = _SPECIAL.sub('-', (text or '').translate(_FULLWIDTH)).strip()
    name = re.sub(r'\s+', ' ', name)
    name = re.sub(r'-{2,}', '-', name)
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    name = name.rstrip('. ')  # Windows 不允许以点或空格结尾
    return name or '未命名'


def attachment_name(ext: str, folder: Path | None = None, now: dt.datetime | None = None) -> str:
    """file-YYYYMMDDHHmmssSSS.ext，与插件 generatedAttachmentFileName 一致；同一毫秒重名时顺延。"""
    now = now or dt.datetime.now()
    ext = ext.lstrip('.')
    while True:
        name = f'file-{now.strftime("%Y%m%d%H%M%S")}{now.microsecond // 1000:03d}.{ext}'
        if folder is None or not (folder / name).exists():
            return name
        now += dt.timedelta(milliseconds=1)


def obsidian_vault_name(vault: Path) -> str:
    """Obsidian 里这个库的名字：在 %APPDATA%/obsidian/obsidian.json 里按路径（不分大小写）
    找到登记的库，取登记路径的文件夹名；找不到就用本地文件夹名。"""
    import json
    cfg = Path(os.environ.get('APPDATA', '')) / 'obsidian' / 'obsidian.json'
    try:
        vaults = json.loads(cfg.read_text(encoding='utf-8')).get('vaults') or {}
    except (OSError, ValueError):
        vaults = {}
    target = os.path.normcase(os.path.normpath(str(vault.resolve())))
    for v in vaults.values():
        p = v.get('path') or ''
        if p and os.path.normcase(os.path.normpath(p)) == target:
            return Path(p).name
    return vault.name


def find_vault_root(path: Path) -> Path | None:
    """向上找带 .obsidian 的目录。"""
    for p in [path, *path.parents]:
        if (p / '.obsidian').is_dir():
            return p
    return None


def read_note_field(md: Path, field: str) -> str | None:
    """只读笔记开头的属性区，取某个单行属性的值。"""
    try:
        with md.open(encoding='utf-8') as f:
            if f.readline().strip() != '---':
                return None
            for _ in range(60):
                line = f.readline()
                if not line or line.strip() == '---':
                    return None
                if line.startswith(f'{field}:'):
                    value = line.split(':', 1)[1].strip()
                    return value.strip('"').replace('\\"', '"') or None
    except (OSError, UnicodeDecodeError):
        return None
    return None


def read_note_id(md: Path) -> str | None:
    return read_note_field(md, ID_FIELD)


def scan_notes(library: Path) -> dict[str, Path]:
    """扫描素材库（只在素材库内），返回 {ck_id: 笔记路径}。跳过 . 和 _ 开头的目录以及 assets。"""
    found: dict[str, Path] = {}
    if not library.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(library):
        dirnames[:] = [d for d in dirnames if not d.startswith(('.', '_')) and d != ASSETS]
        for fn in filenames:
            if fn.endswith('.md'):
                path = Path(dirpath) / fn
                if key := read_note_id(path):
                    found.setdefault(key, path)
    return found


def move_note(note: Path, folder: Path) -> Path | None:
    """把笔记连同 assets/<笔记名>/ 一起移到 folder；目标已有同名文件时不动，返回 None。"""
    dst, src_assets = folder / note.name, assets_dir(note)
    dst_assets = folder / ASSETS / note.stem
    if dst.exists() or (src_assets.is_dir() and dst_assets.exists()):
        return None
    folder.mkdir(parents=True, exist_ok=True)
    note.rename(dst)
    if src_assets.is_dir():
        dst_assets.parent.mkdir(parents=True, exist_ok=True)
        src_assets.rename(dst_assets)
    return dst


MONTH_RE = re.compile(r'\d{4}-\d{2}')


def month_folder(library: Path, when: dt.datetime | None = None) -> Path:
    """单篇笔记按采集年月归档：素材库/2026-11/。"""
    return library / (when or dt.datetime.now()).strftime('%Y-%m')


def single_notes(library: Path) -> list[Path]:
    """还没进博主文件夹的单篇笔记：年月文件夹里的，以及早期留在根目录的。"""
    folders = [library] + sorted(p for p in library.iterdir() if p.is_dir() and MONTH_RE.fullmatch(p.name)) \
        if library.is_dir() else []
    return [p for f in folders for p in sorted(f.glob('*.md')) if p.name != '索引.md']


def author_folder(library: Path, author: str | None, log=None) -> Path:
    """新笔记该放在哪：博主已有文件夹就放进去；年月文件夹里已有这位博主的笔记（第二篇来了），
    先建博主文件夹把那篇连同附件挪进去；否则（第一篇、或不知道博主）放进本月的年月文件夹。"""
    if not author:
        return month_folder(library)
    folder = library / safe_name(author, 40)
    if folder.is_dir():
        return folder
    same = [p for p in single_notes(library) if read_note_field(p, 'author') == author]
    for p in same:
        moved = move_note(p, folder)
        if log:
            log(f'  “{author}”有第二篇了，建文件夹并移入：{p.name}' if moved
                else f'  “{author}”文件夹里已有同名笔记，{p.name} 留在原处')
    return folder if same else month_folder(library)


def new_note_path(library: Path, author: str | None, title: str, taken: set[Path] | None = None,
                  log=None) -> Path:
    """博主只有一篇时放 素材库/年-月/，两篇起放 素材库/博主/（见 author_folder）；
    同名时加“ 2”“ 3”（与插件 duplicateNameSeparator 一致）。"""
    folder = author_folder(library, author, log)
    base = safe_name(title)
    taken = taken or set()
    n = 1
    while True:
        path = folder / (f'{base}.md' if n == 1 else f'{base} {n}.md')
        if not path.exists() and path not in taken:
            return path
        n += 1


def assets_dir(note: Path) -> Path:
    return note.parent / ASSETS / note.stem
