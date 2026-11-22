"""Obsidian 库相关：文件名、附件命名、按 ck_id 找笔记。

素材库的结构（与库里 Custom Attachment Location 插件的规范一致）：

    素材库/
    ├── 索引.md
    └── 博主名/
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
UNKNOWN_AUTHOR = '未知博主'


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


def find_vault_root(path: Path) -> Path | None:
    """向上找带 .obsidian 的目录。"""
    for p in [path, *path.parents]:
        if (p / '.obsidian').is_dir():
            return p
    return None


def read_note_id(md: Path) -> str | None:
    """只读笔记开头的属性区，取 ck_id。"""
    try:
        with md.open(encoding='utf-8') as f:
            if f.readline().strip() != '---':
                return None
            for _ in range(60):
                line = f.readline()
                if not line or line.strip() == '---':
                    return None
                if line.startswith(f'{ID_FIELD}:'):
                    value = line.split(':', 1)[1].strip()
                    return value.strip('"').replace('\\"', '"') or None
    except (OSError, UnicodeDecodeError):
        return None
    return None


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


def new_note_path(library: Path, author: str | None, title: str, taken: set[Path] | None = None) -> Path:
    """素材库/博主/标题.md；同名时加“ 2”“ 3”（与插件 duplicateNameSeparator 一致）。"""
    folder = library / safe_name(author or UNKNOWN_AUTHOR, 40)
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
