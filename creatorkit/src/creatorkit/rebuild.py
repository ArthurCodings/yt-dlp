"""用已保存的数据重新生成笔记（模板更新后使用），以及把旧版素材库迁到新结构。不重新下载、不重新识别。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .notes import (
    author_name, display_title, extract_my_notes, extract_usage, load_index, render_note, save_index, write_index_md,
)
from .subtitles import drop_hallucinations, load_segments, parse_subtitle_file, save_segments, to_plain_text, to_srt
from .vault import assets_dir, attachment_name, new_note_path, scan_notes

VIDEO_EXTS = {'.mp4', '.mkv', '.webm', '.mov', '.flv', '.m4v'}
AUDIO_EXTS = {'.m4a', '.mp3', '.opus', '.ogg', '.flac', '.wav', '.aac'}
DATA_FILES = ('meta.info.json', 'transcript.json', 'transcript.srt', 'transcript.txt')


def _load_meta(folder: Path) -> dict | None:
    meta = folder / 'meta.info.json'
    if not meta.is_file():  # 早期版本的文件名
        meta = next(folder.glob('*.info.json'), None)
        if meta is None:
            return None
    return json.loads(meta.read_text(encoding='utf-8'))


def _load_segments(folder: Path):
    data, srt = folder / 'transcript.json', folder / 'transcript.srt'
    if data.is_file():
        return load_segments(data)
    return parse_subtitle_file(srt) if srt.is_file() else []  # 早期采集的没有 transcript.json


def _write_note(note: Path, info: dict, segments, entry: dict, media: str | list[str] | None, my_notes: str | None,
                usage: str | None = None) -> None:
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(render_note(info, segments, entry.get('source') or '无', media, my_notes,
                                entry.get('collected_at'), entry['key'], usage), encoding='utf-8', newline='\n')


def rebuild_library(library: Path, data: Path, log=print) -> tuple[int, int]:
    """按 ck_id 找到素材库里的笔记，用 data_dir 里保存的数据重新生成；保留“我的笔记”和已有视频。

    视频引用只写文件名，附件被手动挪到别处时 Obsidian 仍会在全库里找到它，所以这里不检查附件位置。
    """
    items = load_index(data)
    notes = scan_notes(library)
    done = missing = 0
    for entry in items:
        note = notes.get(entry['key'])
        folder = data / entry['data'] if entry.get('data') else None
        info = _load_meta(folder) if folder and folder.is_dir() else None
        if note is None or info is None:
            missing += 1
            why = '素材库里找不到笔记' if note is None else 'data_dir 里没有元数据'
            log(f'  · 跳过（{why}）：{entry.get("title")}')
            continue
        segments = _load_segments(folder)
        if str(entry.get('source') or '').startswith('语音识别'):
            cleaned = drop_hallucinations(segments)
            if cleaned != segments:  # 旧数据里语音识别编出来的套话一并清掉
                log(f'  · 清掉语音识别编出来的文字：{entry.get("title")}')
                segments = cleaned
                save_segments(segments, folder / 'transcript.json')
                (folder / 'transcript.srt').write_text(to_srt(segments), encoding='utf-8-sig')
        # 全文也按最新规则重新分段
        (folder / 'transcript.txt').write_text(to_plain_text(segments) if segments else '', encoding='utf-8')
        old_text = note.read_text(encoding='utf-8')
        _write_note(note, info, segments, entry, entry.get('images') or entry.get('media') or None, extract_my_notes(old_text),
                    extract_usage(old_text))
        entry['title'] = display_title(info)
        entry['note'] = note.relative_to(library).as_posix()
        done += 1
        log(f'  ✓ {entry["title"]}')
    save_index(data, items)
    write_index_md(library, items, scan_notes(library))
    return done, missing


def migrate_legacy(old_root: Path, library: Path, data: Path, keys: list[str] | None = None,
                   log=print) -> tuple[int, int]:
    """把旧版素材库（每条一个文件夹：note.md / video.mp4 / cover / meta）迁到新结构。

    旧文件只复制不删除；迁完确认无误后，旧素材库可以手动删掉。封面不迁。
    """
    old_items = load_index(old_root)
    if keys:
        old_items = [i for i in old_items if i.get('key') in keys]
    items = {i['key']: i for i in load_index(data)}
    notes = scan_notes(library)
    done = skipped = 0
    for old in old_items:
        key = old['key']
        src = old_root / old.get('folder', '')
        info = _load_meta(src) if src.is_dir() else None
        if info is None:
            skipped += 1
            log(f'  · 跳过（旧文件夹或元数据不存在）：{old.get("title")}')
            continue
        if key in notes:
            skipped += 1
            log(f'  · 跳过（素材库里已有这篇）：{notes[key].relative_to(library)}')
            continue
        platform, _, vid = key.partition(':')
        work = data / platform / vid
        work.mkdir(parents=True, exist_ok=True)
        for name in DATA_FILES:
            if (src / name).is_file():
                shutil.copy2(src / name, work / name)
        for f in src.glob('source.*'):
            shutil.copy2(f, work / f.name)

        note = new_note_path(library, author_name(info), display_title(info))
        media = None
        media_src = next((f for f in sorted(src.iterdir())
                          if f.stem in ('video', 'audio') and f.suffix.lower() in VIDEO_EXTS | AUDIO_EXTS), None)
        if media_src:
            adir = assets_dir(note)
            adir.mkdir(parents=True, exist_ok=True)
            media = attachment_name(media_src.suffix, adir)
            shutil.copy2(media_src, adir / media)

        entry = {k: v for k, v in old.items() if k != 'folder'}
        entry.update(note=note.relative_to(library).as_posix(), media=media or '',
                     data=work.relative_to(data).as_posix(), title=display_title(info),
                     uploader=author_name(info) or '')
        old_note = src / 'note.md'
        my_notes = extract_my_notes(old_note.read_text(encoding='utf-8')) if old_note.is_file() else None
        _write_note(note, info, _load_segments(work), entry, media, my_notes)
        items[key] = entry
        notes[key] = note
        done += 1
        log(f'  ✓ {entry["title"]} → {note.relative_to(library)}')
    save_index(data, list(items.values()))
    write_index_md(library, list(items.values()), scan_notes(library))
    return done, skipped
