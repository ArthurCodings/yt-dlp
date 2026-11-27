from pathlib import Path

import pytest

from creatorkit.cli import build_parser
from creatorkit.config import load_config
from creatorkit.notes import INDEX_MD, add_to_index, find_in_index, load_index, write_index_md
from creatorkit.pipeline import _explain_error, _find_media, parse_browser_spec
from creatorkit.subtitles import Segment
from creatorkit.textconv import convert_segments, convert_text


def test_textconv():
    assert convert_text('軟體與網路', 'hans') == '软体与网路'
    assert convert_text('软件和网络', 'hant') == '軟體和網路'
    assert convert_text('台中市警方', 'hant') == '台中市警方'
    assert convert_text('軟體', 'keep') == '軟體'
    assert convert_segments([Segment(0, 1, '這個')], 'hans')[0].text == '这个'


def test_cjk_punctuation():
    from creatorkit.textconv import normalize_cjk_punct
    assert normalize_cjk_punct('好,我们直接开始。真的吗?是的!') == '好，我们直接开始。真的吗？是的！'
    assert normalize_cjk_punct('Hello, world: 1,000') == 'Hello, world: 1,000'
    assert normalize_cjk_punct('原本的工作 台中市第四分局 LED背心') == '原本的工作，台中市第四分局 LED背心'
    assert normalize_cjk_punct('解读《红楼梦》, 他的浏览量') == '解读《红楼梦》，他的浏览量'
    assert convert_segments([Segment(0, 1, '來了,我們')], 'keep')[0].text == '來了，我們'


def test_asr_context():
    from creatorkit.pipeline import asr_context
    info = {'title': '《面容》一命速通！ #Steam游戏 #恐怖游戏', 'tags': ['恐怖游戏', '速通技巧']}
    assert asr_context(info) == '《面容》一命速通！ Steam游戏 恐怖游戏 速通技巧'
    assert asr_context({}) == ''


def test_config_file_and_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.delenv('CK_CONFIG', raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'nohome')
    (tmp_path / 'creatorkit.toml').write_text('mode = "audio"\nscript = "hant"\n', encoding='utf-8')
    cfg, used = load_config(overrides={'script': 'keep', 'model': None})
    assert used == tmp_path / 'creatorkit.toml'
    assert (cfg.mode, cfg.script, cfg.model) == ('audio', 'keep', 'large-v3-turbo')


def test_config_rejects_bad_values(tmp_path: Path):
    bad = tmp_path / 'a.toml'
    bad.write_text('nope = 1\n', encoding='utf-8')
    with pytest.raises(ValueError, match='未知配置项'):
        load_config(str(bad))
    empty = tmp_path / 'empty.toml'
    empty.write_text('', encoding='utf-8')
    with pytest.raises(ValueError, match='mode'):
        load_config(str(empty), {'mode': 'movie'})
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / 'missing.toml'))


def test_index(tmp_path: Path):
    data, library = tmp_path / 'data', tmp_path / 'lib'
    add_to_index(data, {'key': 'A:1', 'title': 't1', 'collected_at': '2026-01-01 00:00'})
    add_to_index(data, {'key': 'A:2', 'title': 't2', 'collected_at': '2026-01-02 00:00'})
    add_to_index(data, {'key': 'A:1', 'title': 't1-new', 'collected_at': '2026-01-03 00:00'})
    assert [i['title'] for i in load_index(data)] == ['t2', 't1-new']
    assert find_in_index(data, 'A:1')['title'] == 't1-new'
    assert find_in_index(data, 'nope') is None
    assert not (data / INDEX_MD).exists()  # 索引.md 不写在 data_dir
    write_index_md(library, load_index(data), {'A:1': library / 'B' / 'y z.md', 'A:2': library / 't2.md'})
    md = (library / INDEX_MD).read_text(encoding='utf-8')
    assert md.index('y z') < md.index('t2')
    assert '[y z](<B/y z.md>)' in md


def test_vault_names(tmp_path: Path):
    import datetime as dt

    from creatorkit.vault import attachment_name, find_vault_root, new_note_path, safe_name
    assert safe_name('a/b:c?"d"#e|f[g]') == 'a／b：c？＂d＂-e｜f【g】'
    assert safe_name('  ...  ') == '未命名'
    assert len(safe_name('长' * 100)) == 60
    t = dt.datetime(2026, 11, 22, 10, 30, 12, 345000)
    assert attachment_name('.mp4', now=t) == 'file-20261122103012345.mp4'
    (tmp_path / 'file-20261122103012345.mp4').write_bytes(b'')
    assert attachment_name('mp4', tmp_path, now=t) == 'file-20261122103012346.mp4'
    # 博主的第一篇放本月的年月文件夹
    month = tmp_path / dt.datetime.now().strftime('%Y-%m')
    first = new_note_path(tmp_path, '水球泡', '聊聊流量')
    assert first == month / '聊聊流量.md'
    first.parent.mkdir()
    first.write_text('---\nauthor: "水球泡"\n---\n', encoding='utf-8')
    (month / 'assets' / '聊聊流量').mkdir(parents=True)
    (month / 'assets' / '聊聊流量' / 'file-1.mp4').write_bytes(b'v')
    (month / '别人的.md').write_text('---\nauthor: "别人"\n---\n', encoding='utf-8')
    # 早期留在根目录、在别的月份文件夹里的同一博主笔记也算
    (tmp_path / '2026-07').mkdir()
    (tmp_path / '2026-07' / '旧的.md').write_text('---\nauthor: "水球泡"\n---\n', encoding='utf-8')
    # 第二篇：建博主文件夹，之前的单篇连同附件挪进去，别的博主不受影响
    logs = []
    second = new_note_path(tmp_path, '水球泡', '成功记忆', log=logs.append)
    assert second == tmp_path / '水球泡' / '成功记忆.md'
    assert (tmp_path / '水球泡' / '聊聊流量.md').is_file() and not first.exists()
    assert (tmp_path / '水球泡' / '旧的.md').is_file()
    assert (tmp_path / '水球泡' / 'assets' / '聊聊流量' / 'file-1.mp4').is_file()
    assert not (month / 'assets' / '聊聊流量').exists() and (month / '别人的.md').is_file()
    assert len(logs) == 2
    # 已有文件夹就直接放进去；同名加“ 2”
    second.write_text('', encoding='utf-8')
    assert new_note_path(tmp_path, '水球泡', '成功记忆').name == '成功记忆 2.md'
    assert new_note_path(tmp_path, None, 'x') == month / 'x.md'
    (tmp_path / '.obsidian').mkdir()
    assert find_vault_root(tmp_path / '水球泡') == tmp_path


def test_find_media(tmp_path: Path):
    for name in ('video.zh.srt', 'video.mp4.part', 'cover.jpg', 'video.mp4'):
        (tmp_path / name).write_text('x')
    assert _find_media(tmp_path, 'video').name == 'video.mp4'
    assert _find_media(tmp_path, 'audio') is None


def test_probe_requests_subtitles(tmp_path: Path):
    from creatorkit.config import Config
    from creatorkit.pipeline import Pipeline
    p = Pipeline(Config(output_dir=str(tmp_path), max_items=5))._probe_params()
    # 否则 B 站等“懒加载字幕”的提取器在解析阶段不会返回字幕
    assert p['writesubtitles'] and p['writeautomaticsub'] and p['skip_download']
    assert p['playlistend'] == 5


def test_browser_spec():
    assert parse_browser_spec('Firefox') == ('firefox', None, None, None)
    assert parse_browser_spec('chrome:Profile 1') == ('chrome', 'Profile 1', None, None)


def test_error_hints():
    assert 'douyin.txt' in _explain_error('ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed')


def test_cli_parser():
    args = build_parser().parse_args(['get', 'https://a', 'https://b', '-m', 'text', '--max', '3'])
    assert (args.urls, args.mode, args.max_items, args.keep_audio) == (['https://a', 'https://b'], 'text', 3, None)


def test_obsidian_vault_name_ignores_path_case(tmp_path, monkeypatch):
    """Obsidian 登记的路径和本地路径大小写不同时：按库名打开，不因大小写报找不到库。"""
    import json
    from creatorkit.vault import obsidian_vault_name
    vault = tmp_path / 'MyVault'
    vault.mkdir()
    (tmp_path / 'obsidian').mkdir()
    registered = str(vault).swapcase()
    (tmp_path / 'obsidian' / 'obsidian.json').write_text(json.dumps({'vaults': {'x': {'path': registered}}}),
                                                          encoding='utf-8')
    monkeypatch.setenv('APPDATA', str(tmp_path))
    assert obsidian_vault_name(vault) == 'mYvAULT'
