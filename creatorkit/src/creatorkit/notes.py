"""生成笔记和素材库索引。

笔记结构（与 Obsidian 手帐库里已有的写法一致）：
    YAML 属性区（标题、平台、博主、日期、链接、ck_id、用途……便于筛选；ck_id 用来认笔记，挪动、改名都不影响）
    视频（![](file-时间戳.mp4)，只写文件名）
    视频原文（按章节或每约 3 分钟分节）
    简介（有实际内容时）
    我的笔记（重新生成时保留用户已写内容）
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from .subtitles import Segment, format_clock, to_paragraphs
from .vault import ID_FIELD

PLATFORM_NAMES = {
    'Douyin': '抖音', 'TikTok': 'TikTok', 'BiliBili': 'B站', 'BiliBiliBangumi': 'B站', 'BilibiliSpaceVideo': 'B站',
    'Youtube': 'YouTube', 'YoutubeTab': 'YouTube', 'XiaoHongShu': '小红书', 'Weibo': '微博', 'WeiboVideo': '微博',
    'Kuaishou': '快手', 'Instagram': 'Instagram', 'Facebook': 'Facebook', 'Twitter': 'X', 'Vimeo': 'Vimeo',
}
# 没有独立标题、标题就是文案的平台
CAPTION_PLATFORMS = {'Douyin', 'TikTok', 'Kuaishou', 'Instagram', 'Twitter', 'XiaoHongShu', 'Weibo'}

TRANSCRIPT_HEADING = '# 视频原文'
MY_NOTES_HEADING = '# 我的笔记'
USAGE_FIELD = '用途'
MY_NOTES_TEMPLATE = '- **金句**：\n- **可以借鉴的点**：\n- **选题灵感**：\n'
SECTION_SECONDS = 180

_HASHTAG = re.compile(r'#([^\s#@，。！？,!?]+)')


def platform_name(info_or_key) -> str:
    key = info_or_key if isinstance(info_or_key, str) else (
        info_or_key.get('extractor_key') or info_or_key.get('extractor') or '')
    return PLATFORM_NAMES.get(key, key or '未知')


def _fmt_date(upload_date: str | None) -> str | None:
    if upload_date and len(upload_date) == 8 and upload_date.isdigit():
        return f'{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}'
    return None


def strip_hashtags(text: str) -> str:
    return re.sub(r'[ \t]{2,}', ' ', _HASHTAG.sub('', text)).strip()


def extract_tags(info: dict) -> list[str]:
    """平台标签 + 文案里的 #话题，去重保序。"""
    tags: list[str] = []
    for t in [*(info.get('tags') or []), *_HASHTAG.findall(info.get('description') or ''),
              *_HASHTAG.findall(info.get('title') or '')]:
        t = t.strip()
        if t and t not in tags:
            tags.append(t)
    return tags[:20]


def author_name(info: dict) -> str | None:
    """博主名：抖音的 uploader 是抖音号，昵称在 channel；其他平台 channel / uploader 都是显示名。"""
    return info.get('channel') or info.get('artist') or info.get('uploader') or info.get('creator') or None


def display_title(info: dict, max_len: int = 32) -> str:
    """抖音等平台没有标题，yt-dlp 把整段文案当标题：取第一句并去掉话题标签。"""
    raw = (info.get('title') or '').strip()
    key = info.get('extractor_key') or ''
    if key in CAPTION_PLATFORMS or len(raw) > 50:
        base = strip_hashtags(raw or info.get('description') or '')
        base = re.split(r'[。！？!?\n]', base, maxsplit=1)[0].strip()
        if len(base) > max_len:
            cut = None
            for sep in (' ', '；', '，', ',', '——'):
                pos = base.rfind(sep, 8, max_len + 1)
                if pos > 0:
                    cut = pos
                    break
            base = base[:cut].rstrip('，,；; ') if cut else base[:max_len] + '…'
        raw = base or raw
    return raw or info.get('id') or '未命名'


def _yaml_str(value) -> str:
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ') + '"'


def _front_matter(fields: dict) -> list[str]:
    lines = ['---']
    for key, value in fields.items():
        if value in (None, '', []):
            continue
        if isinstance(value, list):
            lines.append(f'{key}: [{", ".join(_yaml_str(v) for v in value)}]')
        else:
            lines.append(f'{key}: {_yaml_str(value)}')
    lines.append('---')
    return lines


def _description_block(info: dict, title: str, fold: bool = True) -> list[str]:
    """fold：长简介折叠起来。图文作品的简介就是正文，不折叠。"""
    desc = strip_hashtags((info.get('description') or '').strip())
    if not desc:
        return []
    paras = [l.strip() for l in desc.splitlines() if l.strip()]
    if not paras or (len(paras) == 1 and paras[0] == title):
        return []
    body = '\n\n'.join(paras)
    if fold and (len(body) > 600 or len(paras) > 10):  # YouTube 等长简介：折叠
        return ['<details>', '<summary>展开简介</summary>', '', body, '', '</details>']
    return [body]


def _sections(segments: list[Segment], chapters: list[dict] | None) -> list[tuple[float, str | None, list[str]]]:
    """返回 [(小节开始时间, 章节名或 None, [段落...])]。"""
    paragraphs = to_paragraphs(segments, max_chars=150)
    if chapters and len(chapters) >= 2:
        sections = [(float(c.get('start_time') or 0), c.get('title'), []) for c in chapters]
        for start, text in paragraphs:
            idx = max((i for i, s in enumerate(sections) if s[0] <= start + 0.5), default=0)
            sections[idx][2].append(text)
        return [s for s in sections if s[2]]
    sections: list[tuple[float, str | None, list[str]]] = []
    for start, text in paragraphs:
        if not sections or start - sections[-1][0] >= SECTION_SECONDS:
            sections.append((start, None, []))
        sections[-1][2].append(text)
    return sections


def extract_my_notes(note_text: str) -> str | None:
    """取出旧笔记里“我的笔记”下用户写的内容（与模板相同则视为未填写）。"""
    idx = note_text.find(MY_NOTES_HEADING)
    if idx < 0:
        return None
    body = note_text[idx + len(MY_NOTES_HEADING):].strip('\n')
    normalized = re.sub(r'\s+', '', body)
    if normalized in ('', '-', re.sub(r'\s+', '', MY_NOTES_TEMPLATE)):
        return None
    return body.rstrip() + '\n'


def extract_usage(note_text: str) -> str | None:
    """取出属性区里用户填写的“用途”整段，原样返回（行内 [a, b] 或 Obsidian 的列表写法都行）；没填返回 None。"""
    m = re.match(r'---\n(.*?)\n---\n', note_text.replace('\r\n', '\n'), re.S)
    if not m:
        return None
    lines = m.group(1).split('\n')
    for i, line in enumerate(lines):
        if line.startswith(f'{USAGE_FIELD}:'):
            block = [line]
            for nxt in lines[i + 1:]:
                if not nxt.startswith((' ', '\t', '-')):
                    break
                block.append(nxt)
            text = '\n'.join(block).rstrip()
            return None if re.fullmatch(rf'{USAGE_FIELD}:\s*(\[\s*\])?', text) else text
    return None


def render_note(info: dict, segments: list[Segment], transcript_source: str, media: str | list[str] | None = None,
                my_notes: str | None = None, collected_at: str | None = None, key: str | None = None,
                usage: str | None = None) -> str:
    """笔记格式（沿用库里已有的写法）：属性区 → 视频（只写文件名）→ 视频原文 → 简介 → 我的笔记。不放封面。

    usage：旧笔记里用户填过的“用途”（extract_usage 的结果），重新生成时原样保留。
    media 是列表时为图文作品的多张图，依次嵌入，不写“视频原文”（正文就在简介里）。"""
    is_images = isinstance(media, list)
    title = display_title(info)
    platform = platform_name(info)
    author = author_name(info)
    date = _fmt_date(info.get('upload_date'))
    duration = format_clock(info['duration']) if info.get('duration') and not is_images else None
    url = info.get('webpage_url') or info.get('original_url')
    tags = extract_tags(info)
    collected_at = collected_at or dt.datetime.now().strftime('%Y-%m-%d %H:%M')

    out = _front_matter({
        'title': title, 'platform': platform, 'author': author, 'date': date, 'duration': duration,
        'tags': tags, 'url': url, ID_FIELD: key, 'source': transcript_source, 'collected': collected_at,
    })
    out.insert(-1, usage or f'{USAGE_FIELD}: []')  # 用途：个人成长 / 给周周 / 文案素材……自己填
    out.append('')
    for m in (media if is_images else [media] if media else []):
        out += [f'![]({m})', '']

    if is_images:
        pass
    elif segments:
        out += [TRANSCRIPT_HEADING, '']
        out += [f'*文字来源：{transcript_source}*', '']
        sections = _sections(segments, info.get('chapters'))
        for start, chapter, paras in sections:
            if len(sections) > 1:
                out += [f'## {format_clock(start)}' + (f' {chapter}' if chapter else ''), '']
            for p in paras:
                out += [p, '']
    elif transcript_source.startswith('语音识别'):
        out += [TRANSCRIPT_HEADING, '', '（视频里没有识别到清楚的人声，可能是纯音乐）', '']
    else:
        out += [TRANSCRIPT_HEADING, '', '（没有获取到字幕，也没有进行语音识别）', '']

    desc = _description_block(info, title, fold=not is_images)
    if desc:
        out += ['# 正文' if is_images else '# 简介', '', *desc, '']

    out += [MY_NOTES_HEADING, '', (my_notes or MY_NOTES_TEMPLATE).rstrip(), '']
    return '\n'.join(out)


# ---------------------------------------------------------------- 素材库索引
#
# library.jsonl（去重记录，机器用）放在库外的 data_dir；索引.md 放在素材库根目录，
# 每次写入时按 ck_id 扫描素材库重新生成链接，笔记在素材库里挪动、改名后索引仍然点得开。

INDEX_JSONL = 'library.jsonl'
INDEX_MD = '索引.md'


def _cell(text) -> str:
    return str(text).replace('|', '\\|').replace('\n', ' ')


def load_index(data_root: Path) -> list[dict]:
    path = data_root / INDEX_JSONL
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip():
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return items


def find_in_index(data_root: Path, key: str) -> dict | None:
    for item in reversed(load_index(data_root)):
        if item.get('key') == key:
            return item
    return None


def save_index(data_root: Path, items: list[dict]) -> None:
    data_root.mkdir(parents=True, exist_ok=True)
    (data_root / INDEX_JSONL).write_text(
        ''.join(json.dumps(i, ensure_ascii=False) + '\n' for i in items), encoding='utf-8')


def add_to_index(data_root: Path, entry: dict) -> None:
    items = [i for i in load_index(data_root) if i.get('key') != entry['key']]
    items.append(entry)
    save_index(data_root, items)


def _short_source(source: str) -> str:
    if source.startswith('语音识别'):
        return '语音识别'
    if source.startswith('平台人工'):
        return '人工字幕'
    if source.startswith('平台自动'):
        return '自动字幕'
    return source or '无'


BASE_FILE = '素材库.base'


def _base_yaml(folder: str) -> str:
    """Obsidian 数据库视图（核心插件“Bases”）：可筛选、排序、分组、搜索。
    只在文件不存在时生成，用户在 Obsidian 里改过的视图不会被覆盖。"""
    cols = '[file.name, note.author, note.platform, note.用途, note.tags, note.duration, note.collected]'
    view = lambda name, extra: (f'  - type: table\n    name: {name}\n    order: {cols}\n'
                                f'    sort:\n      - property: note.collected\n        direction: DESC\n{extra}')
    group = lambda prop, d='ASC': f'    groupBy:\n      property: {prop}\n      direction: {d}\n'
    return (
        'filters:\n  and:\n'
        f'    - file.inFolder({json.dumps(folder, ensure_ascii=False)})\n'
        f'    - file.hasProperty("{ID_FIELD}")\n'
        'formulas:\n  月份: note.collected.slice(0, 7)\n'
        'properties:\n'
        '  file.name:\n    displayName: 标题\n'
        '  note.author:\n    displayName: 博主\n'
        '  note.platform:\n    displayName: 平台\n'
        '  note.tags:\n    displayName: 标签\n'
        '  note.duration:\n    displayName: 时长\n'
        '  note.collected:\n    displayName: 采集时间\n'
        '  formula.月份:\n    displayName: 月份\n'
        'views:\n'
        + view('最新采集', '')
        + view('按月份', group('formula.月份', 'DESC'))
        + view('按博主', group('note.author'))
        + view('按用途', group('note.用途'))
        + view('按平台', group('note.platform'))
    )


def write_index_md(library: Path, items: list[dict], notes: dict[str, Path]) -> None:
    """notes：{ck_id: 笔记路径}，由 vault.scan_notes 得到。笔记已被删掉的记录不再列出。

    在 Obsidian 里：顶部嵌入 素材库.base（可筛选、分组、搜索）；
    下面按月份分组列出，每月一个可折叠的小表，在别的编辑器里也能看。"""
    from .vault import find_vault_root
    present = sorted((i for i in items if i.get('key') in notes),
                     key=lambda x: x.get('collected_at', ''), reverse=True)
    vault = find_vault_root(library)
    lines = ['# 素材库索引', '',
             f'共 **{len(present)}** 条。本文件由 CreatorKit 自动生成，手动修改会被覆盖。', '']
    if vault:
        base = library / BASE_FILE
        if not base.exists():
            library.mkdir(parents=True, exist_ok=True)
            folder = library.resolve().relative_to(vault.resolve()).as_posix()
            base.write_text(_base_yaml(folder), encoding='utf-8', newline='\n')
        lines += ['> [!tip] 怎么找', '> 下面的表格顶部可以切换视图（最新采集 / 按月份 / 按博主 / 按用途 / 按平台），'
                  '点列名排序，右上角可以筛选和搜索。也可以单独打开 `素材库.base` 全屏看。', '',
                  f'![[{BASE_FILE}]]', '']
    month = None
    for i in present:
        m = (i.get('collected_at') or '')[:7] or '未知'
        if m != month:
            n = sum(1 for x in present if ((x.get('collected_at') or '')[:7] or '未知') == m)
            lines += ['', f'## {m}（{n} 条）', '', '| 日期 | 标题 | 博主 | 平台 | 时长 |', '|---|---|---|---|---|']
            month = m
        note = notes[i['key']]
        lines.append(f'| {i.get("collected_at", "")[5:10]} '
                     f'| [{_cell(note.stem)}](<{note.relative_to(library).as_posix()}>) '
                     f'| {_cell(i.get("uploader", ""))} | {_cell(platform_name(i.get("platform") or ""))} '
                     f'| {i.get("duration", "")} |')
    library.mkdir(parents=True, exist_ok=True)
    (library / INDEX_MD).write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
