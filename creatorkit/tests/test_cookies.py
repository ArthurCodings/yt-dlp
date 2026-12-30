from pathlib import Path

import pytest

from creatorkit.cookies import cookie_files, merge_cookie_files, resolve_cookiefile, summarize

DOUYIN = '# Netscape HTTP Cookie File\n# comment\n.douyin.com\tTRUE\t/\tFALSE\t0\ts_v_web_id\tverify_x\n' \
         '#HttpOnly_.douyin.com\tTRUE\t/\tTRUE\t0\tttwid\tabc\n'
BILI = '﻿.bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tzzz\nnot a cookie line\n'


def test_merge_folder(tmp_path: Path):
    d = tmp_path / 'cookies'
    d.mkdir()
    (d / 'douyin.txt').write_text(DOUYIN, encoding='utf-8')
    (d / 'bilibili.txt').write_text(BILI, encoding='utf-8')
    (d / 'readme.md').write_text('ignore me', encoding='utf-8')
    assert [f.name for f in cookie_files(d)] == ['bilibili.txt', 'douyin.txt']
    out = tmp_path / 'merged.txt'
    assert merge_cookie_files(cookie_files(d), out) == 3
    text = out.read_text(encoding='utf-8')
    assert text.startswith('# Netscape HTTP Cookie File\n')
    assert '#HttpOnly_.douyin.com' in text and 'SESSDATA' in text and 'not a cookie' not in text

    merged = Path(resolve_cookiefile(str(d)))
    assert merged != d and 'SESSDATA' in merged.read_text(encoding='utf-8')
    summary = '\n'.join(summarize(str(d)))
    assert 'douyin.txt：2 条，douyin.com' in summary and 'bilibili.txt：1 条，bilibili.com' in summary


def test_single_file_and_missing(tmp_path: Path):
    f = tmp_path / 'c.txt'
    f.write_text(DOUYIN, encoding='utf-8')
    assert resolve_cookiefile(str(f)) == str(f)
    with pytest.raises(FileNotFoundError):
        resolve_cookiefile(str(tmp_path / 'nope'))


@pytest.mark.parametrize('as_folder', [True, False])
def test_ytdlp_never_changes_our_cookies(tmp_path: Path, as_folder):
    """批量采集时每条都要用原始 cookie：yt-dlp 关闭时会改写 cookiefile，不能让它碰到原件。"""
    from yt_dlp import YoutubeDL

    from creatorkit.config import Config
    from creatorkit.pipeline import Pipeline
    d = tmp_path / 'cookies'
    d.mkdir()
    f = d / 'douyin.txt'
    f.write_text(DOUYIN, encoding='utf-8')
    p = Pipeline(Config(output_dir=str(tmp_path / 'o'), cookies=str(d if as_folder else f)))
    for _ in range(2):
        with YoutubeDL(p._base_params()) as ydl:
            assert {c.name for c in ydl.cookiejar} == {'s_v_web_id', 'ttwid'}
            ydl.cookiejar.clear()
    assert f.read_text(encoding='utf-8') == DOUYIN
    assert 's_v_web_id' in Path(p._cookiefile).read_text(encoding='utf-8')
