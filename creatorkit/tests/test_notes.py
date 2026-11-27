import json
import shutil
from pathlib import Path

from creatorkit.notes import (
    INDEX_MD, author_name, display_title, extract_my_notes, extract_tags, extract_usage, load_index, platform_name, render_note,
    save_index,
)
from creatorkit.rebuild import migrate_legacy, rebuild_library
from creatorkit.subtitles import Segment, save_segments, to_srt
from creatorkit.vault import assets_dir, month_folder, read_note_id, scan_notes

DOUYIN = {
    'id': '7682768843856563519', 'extractor_key': 'Douyin', 'uploader': 'shuiqiupao68', 'channel': '水球泡',
    'upload_date': '20260907',
    'duration': 1612, 'webpage_url': 'https://www.douyin.com/video/7682768843856563519',
    'title': '成功唯一的燃料，是一段"成功记忆" 判断一个人能不能出彩，只看一件事——他能不能塌下心、耐着性子，去做一件没人理解的事',
    'description': '成功唯一的燃料，是一段"成功记忆" 判断一个人能不能出彩，只看一件事。\n'
                   '练出来的方法，就是逼自己走通一条长路。\n#个人成长 #认知升级 #人生智慧',
    'like_count': 13000, 'comment_count': 279, 'repost_count': 2455, 'view_count': 0,
}
KEY = 'Douyin:7682768843856563519'


def test_display_title():
    assert display_title(DOUYIN) == '成功唯一的燃料，是一段"成功记忆"'
    assert display_title({'extractor_key': 'Douyin', 'title': '今天聊聊剪辑。后面还有很多 #教程'}) == '今天聊聊剪辑'
    assert display_title({'extractor_key': 'BiliBili', 'title': '【官方 MV】Never Gonna Give You Up'}) == \
        '【官方 MV】Never Gonna Give You Up'
    long_no_sep = {'extractor_key': 'TikTok', 'title': '一' * 60}
    assert display_title(long_no_sep) == '一' * 32 + '…'
    assert display_title({'id': 'abc'}) == 'abc'


def test_tags_platform_author():
    assert extract_tags(DOUYIN) == ['个人成长', '认知升级', '人生智慧']
    assert extract_tags({'tags': ['a', 'b'], 'description': '#b #c'}) == ['a', 'b', 'c']
    assert platform_name(DOUYIN) == '抖音' and platform_name('BiliBiliBangumi') == 'B站'
    assert platform_name('SomethingNew') == 'SomethingNew'
    # 抖音的 uploader 是抖音号，昵称在 channel
    assert author_name(DOUYIN) == '水球泡'
    assert author_name({'uploader': 'UP主'}) == 'UP主'
    assert author_name({}) is None


def test_render_douyin_note():
    segs = [Segment(0, 2, '我这句话赌上我13年的教学生涯。'), Segment(2, 4, '我教过很多学生。'),
            Segment(200, 202, '第二节的内容。')]
    md = render_note(DOUYIN, segs, '语音识别（large-v3-turbo，zh）', 'file-20261122103012345.mp4',
                     collected_at='2026-11-21 00:14', key=KEY)
    assert md.startswith('---\ntitle: "成功唯一的燃料，是一段\\"成功记忆\\""\nplatform: "抖音"\nauthor: "水球泡"\n')
    assert 'tags: ["个人成长", "认知升级", "人生智慧"]' in md
    assert f'ck_id: "{KEY}"' in md and '用途: []\n---' in md
    # 属性区之后第一样东西就是视频（只写文件名），然后是视频原文
    body = md.split('\n---\n', 1)[1]
    assert body.startswith('\n![](file-20261122103012345.mp4)\n\n# 视频原文\n')
    # 不放封面、信息卡片和互动数据
    for word in ('cover', '<img', '点赞', '评论', '转发', '播放', '2455', '▶'):
        assert word not in md, word
    # 全文每约 3 分钟一节
    assert '## 00:00\n\n我这句话赌上我13年的教学生涯。我教过很多学生。' in md
    assert '## 03:20\n\n第二节的内容。' in md
    assert '# 简介\n' in md and '练出来的方法，就是逼自己走通一条长路。' in md and '\n#个人成长' not in md
    assert md.rstrip().endswith('- **选题灵感**：')


def test_short_note_has_no_section_heading_and_text_mode_has_no_embed():
    md = render_note({'title': 't', 'extractor_key': 'Douyin'}, [Segment(0, 1, '只有一句。')], '平台人工字幕（zh）')
    assert '![](' not in md and '## 00:00' not in md and '\n只有一句。\n' in md


def test_chapters_and_long_description():
    info = {'title': 'A talk', 'extractor_key': 'Youtube', 'description': '\n'.join(f'line {i}' for i in range(15)),
            'chapters': [{'start_time': 0, 'title': 'Intro'}, {'start_time': 60, 'title': 'Main'}]}
    md = render_note(info, [Segment(1, 2, 'Hello.'), Segment(70, 71, 'Core idea.')], '平台人工字幕（en）')
    assert '## 00:00 Intro\n\nHello.' in md and '## 01:00 Main\n\nCore idea.' in md
    assert '<summary>展开简介</summary>' in md


def test_my_notes_preserved():
    template_note = render_note({'title': 't'}, [], '无')
    assert extract_my_notes(template_note) is None
    edited = template_note.replace('- **金句**：', '- **金句**：成功需要记忆')
    assert '成功需要记忆' in extract_my_notes(edited)
    again = render_note({'title': 't'}, [], '无', my_notes=extract_my_notes(edited))
    assert '成功需要记忆' in again and again.count('# 我的笔记') == 1
    # 旧版笔记的“## 我的笔记”也能取出
    assert extract_my_notes('# x\n\n## 我的笔记\n\n- 旧想法\n') == '- 旧想法\n'


def test_usage_preserved():
    template_note = render_note({'title': 't'}, [], '无')
    assert extract_usage(template_note) is None
    # 行内写法
    inline = template_note.replace('用途: []', '用途: ["自媒体参考", "个人成长"]')
    assert extract_usage(inline) == '用途: ["自媒体参考", "个人成长"]'
    # Obsidian 属性面板保存的列表写法，后面紧跟其他属性也不会被吞进来
    block = template_note.replace('用途: []', '用途:\n  - 自媒体参考\n  - 给周周')
    usage = extract_usage(block)
    assert usage == '用途:\n  - 自媒体参考\n  - 给周周'
    again = render_note({'title': 't'}, [], '无', usage=usage)
    assert usage in again and again.count('用途') == 1
    assert again.startswith('---\n') and '\n---\n' in again


def _make_entry(data: Path, library: Path, note_rel: str, media: str) -> Path:
    work = data / 'Douyin' / DOUYIN['id']
    work.mkdir(parents=True)
    (work / 'meta.info.json').write_text(json.dumps(DOUYIN, ensure_ascii=False), encoding='utf-8')
    save_segments([Segment(0, 1, '我认为一定能出彩的一个', cont=True), Segment(1, 2, '人。')], work / 'transcript.json')
    note = library / note_rel
    note.parent.mkdir(parents=True)
    note.write_text(render_note(DOUYIN, [], '语音识别', media, key=KEY).replace(
        '- **金句**：', '- **金句**：我自己写的想法'), encoding='utf-8')
    save_index(data, [
        {'key': KEY, 'note': note_rel, 'media': media, 'data': 'Douyin/' + DOUYIN['id'], 'title': '旧标题',
         'platform': 'Douyin', 'source': '语音识别（large-v3-turbo，zh）', 'collected_at': '2026-11-21 00:14'},
        {'key': 'Douyin:2', 'note': '水球泡/gone.md', 'data': 'Douyin/2', 'title': 'gone',
         'collected_at': '2026-11-20 00:00'},
    ])
    return note


def test_rebuild_finds_note_after_it_was_moved(tmp_path: Path):
    library, data = tmp_path / '素材库', tmp_path / 'data'
    note = _make_entry(data, library, '水球泡/成功记忆.md', 'file-1.mp4')
    # 用户把笔记挪到别的文件夹并改了名
    moved = library / '整理过' / '改过名.md'
    moved.parent.mkdir()
    shutil.move(note, moved)
    assert scan_notes(library) == {KEY: moved}
    assert rebuild_library(library, data, log=lambda *_: None) == (1, 1)
    text = moved.read_text(encoding='utf-8')
    assert '我自己写的想法' in text and '![](file-1.mp4)' in text and '能出彩的一个人。' in text
    assert load_index(data)[0]['note'] == '整理过/改过名.md'
    index = (library / INDEX_MD).read_text(encoding='utf-8')
    assert '[改过名](<整理过/改过名.md>)' in index and 'gone（不在素材库）' in index
    assert '共 **1** 条' in index


def test_scan_skips_private_and_assets(tmp_path: Path):
    (tmp_path / '_私密').mkdir()
    (tmp_path / '_私密' / 'a.md').write_text('---\nck_id: "X:1"\n---\n', encoding='utf-8')
    (tmp_path / 'assets' / 'n').mkdir(parents=True)
    (tmp_path / 'assets' / 'n' / 'b.md').write_text('---\nck_id: "X:2"\n---\n', encoding='utf-8')
    (tmp_path / 'c.md').write_text('---\ntitle: "c"\nck_id: "X:3"\n---\n', encoding='utf-8')
    assert scan_notes(tmp_path) == {'X:3': tmp_path / 'c.md'}
    assert read_note_id(tmp_path / 'c.md') == 'X:3'


def test_migrate_legacy(tmp_path: Path):
    old, library, data = tmp_path / 'old', tmp_path / '素材库', tmp_path / 'data'
    folder = old / 'Douyin' / '2026-09-07 成功 [7682768843856563519]'
    folder.mkdir(parents=True)
    (folder / 'meta.info.json').write_text(json.dumps(DOUYIN, ensure_ascii=False), encoding='utf-8')
    (folder / 'transcript.srt').write_text(to_srt([Segment(0, 1, '你好。')]), encoding='utf-8-sig')
    (folder / 'video.mp4').write_bytes(b'video')
    (folder / 'cover.jpeg').write_bytes(b'x')
    (folder / 'note.md').write_text('# old\n\n## 我的笔记\n\n- 旧笔记里的想法\n', encoding='utf-8')
    save_index(old, [{'key': KEY, 'folder': 'Douyin/2026-09-07 成功 [7682768843856563519]', 'title': 't',
                      'platform': 'Douyin', 'source': '语音识别', 'collected_at': '2026-11-21 00:14'},
                     {'key': 'Youtube:x', 'folder': 'Youtube/x', 'title': 'test'}])
    assert migrate_legacy(old, library, data, [KEY], log=lambda *_: None) == (1, 0)
    note = month_folder(library) / '成功唯一的燃料，是一段＂成功记忆＂.md'
    assert note.is_file()
    text = note.read_text(encoding='utf-8')
    media = load_index(data)[0]['media']
    assert media.startswith('file-') and media.endswith('.mp4')
    assert (assets_dir(note) / media).read_bytes() == b'video'
    assert f'![]({media})' in text and '旧笔记里的想法' in text and '你好。' in text and 'cover' not in text
    assert not list(assets_dir(note).glob('*.jpeg'))
    assert (data / 'Douyin' / DOUYIN['id'] / 'meta.info.json').is_file()
    assert (folder / 'video.mp4').is_file()  # 旧文件只复制不删除
    # 再迁一次：素材库里已有，跳过
    assert migrate_legacy(old, library, data, [KEY], log=lambda *_: None) == (0, 1)
