"""离线跑一遍 _process_video 写入 Obsidian 库的流程（下载步骤用假文件代替）。"""
import shutil
from pathlib import Path

from yt_dlp import YoutubeDL

from creatorkit.config import Config
from creatorkit.notes import INDEX_MD, load_index
from creatorkit.pipeline import Pipeline
from creatorkit.vault import assets_dir, month_folder, scan_notes

INFO = {
    'id': '7682768843856563519', 'extractor_key': 'Douyin', 'extractor': 'Douyin', 'channel': '水球泡',
    'uploader': 'shuiqiupao68', 'title': '聊聊流量。后面是正文 #自媒体', 'ext': 'mp4',
    'webpage_url': 'https://www.douyin.com/video/7682768843856563519', 'duration': 90,
}
KEY = 'Douyin:7682768843856563519'


def _pipeline(tmp_path: Path, monkeypatch, mode='video', force=False) -> Pipeline:
    cfg = Config(output_dir=str(tmp_path / '素材库'), data_dir=str(tmp_path / 'data'), mode=mode, asr='never')
    p = Pipeline(cfg, log=lambda *_: None, force=force)

    def fake_download(self, probe, info, params):
        if params.get('writeinfojson'):  # yt-dlp 真实下载时会写 meta.info.json
            Path(params['outtmpl']['infojson'] + '.info.json').write_text('{}', encoding='utf-8')
        if not params.get('skip_download'):
            out = Path(params['outtmpl']['default'].replace('%(ext)s', 'mp4'))
            out.write_bytes(b'video-' + str(force).encode())
    monkeypatch.setattr(Pipeline, '_download', fake_download)
    return p


def test_video_goes_into_vault_and_dedup_survives_move(tmp_path: Path, monkeypatch):
    library, data = tmp_path / '素材库', tmp_path / 'data'
    with YoutubeDL({'quiet': True}) as probe:
        r = _pipeline(tmp_path, monkeypatch)._process_video(probe, dict(INFO), INFO['webpage_url'])
    note = month_folder(library) / '聊聊流量.md'  # 博主只有这一篇：放本月的年月文件夹
    assert r.ok and r.note == note
    media = load_index(data)[0]['media']
    assert (assets_dir(note) / media).read_bytes() == b'video-False'
    text = note.read_text(encoding='utf-8')
    assert f'\n![]({media})\n\n# 视频原文\n' in text and '\r\n' not in text
    # 库里只有笔记、视频和索引；机器文件在 data_dir
    in_vault = sorted(p.relative_to(library).as_posix() for p in library.rglob('*') if p.is_file())
    assert in_vault == sorted([f'{note.parent.name}/assets/聊聊流量/{media}', f'{note.parent.name}/聊聊流量.md', INDEX_MD])
    assert (data / 'Douyin' / INFO['id'] / 'meta.info.json').is_file()
    assert not list((data / 'Douyin' / INFO['id']).glob('video.*'))  # 视频已移进库里

    # 再采一次：跳过
    with YoutubeDL({'quiet': True}) as probe:
        assert _pipeline(tmp_path, monkeypatch)._skip_existing(KEY, 'u').skipped

    # 用户在 Obsidian 里把笔记连同附件挪走、改名，并写了自己的笔记
    dest = library / '精读' / '流量.md'
    dest.parent.mkdir()
    shutil.move(note, dest)
    shutil.move(assets_dir(note), assets_dir(dest))
    dest.write_text(dest.read_text(encoding='utf-8').replace('- **金句**：', '- **金句**：我的想法'), encoding='utf-8')
    with YoutubeDL({'quiet': True}) as probe:
        assert _pipeline(tmp_path, monkeypatch)._skip_existing(KEY, 'u').note == dest
        # --force 重新采集：原地更新挪过的那篇，旧视频换成新视频，“我的笔记”保留
        r = _pipeline(tmp_path, monkeypatch, force=True)._process_video(probe, dict(INFO), INFO['webpage_url'])
    assert r.note == dest and not note.exists()
    new_media = load_index(data)[0]['media']
    files = list(assets_dir(dest).iterdir())
    assert [f.name for f in files] == [new_media] and files[0].read_bytes() == b'video-True'
    assert '我的想法' in dest.read_text(encoding='utf-8')
    assert scan_notes(library) == {KEY: dest}
    assert '[流量](<精读/流量.md>)' in (library / INDEX_MD).read_text(encoding='utf-8')


def test_text_mode_puts_nothing_but_the_note_in_vault(tmp_path: Path, monkeypatch):
    library = tmp_path / '素材库'
    with YoutubeDL({'quiet': True}) as probe:
        r = _pipeline(tmp_path, monkeypatch, mode='text')._process_video(probe, dict(INFO), INFO['webpage_url'])
    assert r.ok and '![](' not in r.note.read_text(encoding='utf-8')
    assert not (r.note.parent / 'assets').exists()


def test_douyin_image_post_saves_pictures_not_background_music(tmp_path: Path, monkeypatch):
    """图文作品：play_addr 只是背景音乐，要存的是 images 里的每张图；重新采集时清掉以前误存的音乐。"""
    from creatorkit.douyin_browser import image_urls
    detail = {'images': [{'url_list': ['https://a/1.webp', 'https://a/1.jpeg']}, {'url_list': ['https://a/2.webp']}]}
    assert image_urls(detail) == ['https://a/1.jpeg', 'https://a/2.webp']
    assert image_urls({'video': {}}) == []

    library, data = tmp_path / '素材库', tmp_path / 'data'
    monkeypatch.setattr(Pipeline, '_fetch_image', staticmethod(lambda probe, u: (u.encode(), u.rsplit('.', 1)[1])))
    # 模拟旧版本把背景音乐当成视频存进了库里
    old = library / 'assets' / '聊聊流量' / 'file-old.mp4'
    old.parent.mkdir(parents=True)
    old.write_bytes(b'music')
    data.mkdir()
    (data / 'library.jsonl').write_text(f'{{"key": "{KEY}", "media": "file-old.mp4"}}\n', encoding='utf-8')
    (library / '聊聊流量.md').write_text(f'---\nck_id: {KEY}\n---\n', encoding='utf-8')

    with YoutubeDL({'quiet': True}) as probe:
        r = _pipeline(tmp_path, monkeypatch, force=True)._process_images(
            probe, dict(INFO, description='第一步……第二步……'), INFO['webpage_url'], image_urls(detail))
    note = library / '聊聊流量.md'
    assert r.ok and r.note == note and not old.exists()
    names = load_index(data)[0]['images']
    assert [(assets_dir(note) / n).read_bytes() for n in names] == [b'https://a/1.jpeg', b'https://a/2.webp']
    text = note.read_text(encoding='utf-8')
    assert all(f'![]({n})' in text for n in names)
    assert '# 视频原文' not in text and 'duration:' not in text and '第一步' in text
