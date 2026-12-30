"""核心流程：解析链接 → 选字幕 → 下载 → (语音识别) → 写字幕/全文/笔记 → 更新索引。

机器用的文件（元数据、字幕、逐句数据、去重记录）放在 data_dir/<平台>/<作品ID>/；
Obsidian 库里只放笔记和视频：素材库/<博主>/<标题>.md + assets/<标题>/file-时间戳.mp4。
"""

from __future__ import annotations

import dataclasses
import io
import datetime as dt
import itertools
import re
import shutil
import sys
from glob import escape as glob_escape
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .asr import Transcriber
from .config import Config
from .cookies import resolve_cookiefile
from .douyin_browser import (
    BrowserFetchError, BrowserUnavailable, extract_video_id, fetch_aweme_detail, image_urls, is_douyin_url,
)
from .notes import (
    add_to_index, author_name, display_title, extract_my_notes, extract_usage, find_in_index, load_index, render_note,
    write_index_md,
)
from .subtitles import (
    Segment, choose_subtitle, format_clock, parse_subtitle_file, save_segments, to_plain_text, to_srt,
)
from .textconv import convert_segments
from .vault import assets_dir, attachment_name, new_note_path, scan_notes

WORK_TMPL = '%(extractor_key)s/%(id)s'
MEDIA_EXTS = {'mp4', 'mkv', 'webm', 'mov', 'flv', 'm4a', 'mp3', 'opus', 'ogg', 'flac', 'wav', 'aac', 'm4v'}
SUB_FORMATS = 'json3/srt/vtt/ttml/srv3/srv1/best'


@dataclasses.dataclass
class ItemResult:
    url: str
    ok: bool
    folder: Path | None = None
    note: Path | None = None
    title: str | None = None
    source: str | None = None
    skipped: bool = False
    error: str | None = None


def parse_browser_spec(spec: str) -> tuple:
    """'chrome' / 'chrome:Profile 1' → yt-dlp 的 cookiesfrombrowser 元组。"""
    name, _, profile = spec.partition(':')
    return (name.strip().lower(), profile.strip() or None, None, None)


class Pipeline:
    def __init__(self, cfg: Config, log=print, force: bool = False):
        self.cfg = cfg
        self.log = log
        self.force = force
        self.root = Path(cfg.output_dir).expanduser().resolve()   # 素材库（Obsidian 库里）
        self.data = cfg.data_root().resolve()                      # 机器数据（库外）
        self._transcriber: Transcriber | None = None
        self._cookiefile: str | None = None

    # ------------------------------------------------------------ yt-dlp 参数

    def _base_params(self) -> dict:
        p = {
            'retries': 5,
            'fragment_retries': 5,
            'concurrent_fragment_downloads': 4,
            'noplaylist': False,
            'quiet': True,
            'no_warnings': False,
            'noprogress': False,
        }
        if self.cfg.cookies:
            if self._cookiefile is None:
                self._cookiefile = resolve_cookiefile(self.cfg.cookies)
            # yt-dlp 关闭时会把 cookie 写回 cookiefile（丢掉一部分、混入下载时的新 cookie）。
            # 每次给它一份内存副本，否则第二条抖音会带着残缺的 cookie 打开页面、触发验证码；
            # 配置的是单个文件时，还会改坏用户自己导出的文件。
            p['cookiefile'] = io.StringIO(Path(self._cookiefile).read_text(encoding='utf-8-sig'))
        if self.cfg.cookies_from_browser:
            p['cookiesfrombrowser'] = parse_browser_spec(self.cfg.cookies_from_browser)
        if self.cfg.proxy:
            p['proxy'] = self.cfg.proxy
        return p

    def _download_params(self, folder: Path, base_name: str, *, media: str | None,
                         choice=None) -> dict:
        p = self._base_params()
        p['outtmpl'] = {'default': str(folder / f'{base_name}.%(ext)s'),
                        'subtitle': str(folder / 'source.%(ext)s'),
                        'thumbnail': str(folder / 'cover.%(ext)s'),
                        'infojson': str(folder / 'meta')}
        p['writeinfojson'] = True
        p['postprocessors'] = []
        if self.cfg.write_thumbnail:
            p['writethumbnail'] = True
            p['postprocessors'].append({'key': 'FFmpegThumbnailsConvertor', 'format': 'jpg', 'when': 'before_dl'})
        if choice is not None:
            p['writeautomaticsub' if choice.in_auto_dict else 'writesubtitles'] = True
            p['subtitleslangs'] = [re.escape(choice.lang)]
            p['subtitlesformat'] = SUB_FORMATS
        if media == 'video':
            h = self.cfg.video_max_height
            p['format'] = 'bv*+ba/b'
            # 优先 H.264 + AAC：剪映 / Premiere 等剪辑软件兼容性最好
            p['format_sort'] = [f'res:{h}', 'vcodec:h264', 'acodec:aac']
            p['merge_output_format'] = 'mp4'
        elif media == 'audio':
            p['format'] = 'ba/b'
            p['postprocessors'].append({'key': 'FFmpegExtractAudio',
                                        'preferredcodec': self.cfg.audio_format, 'preferredquality': '0'})
        else:
            p['skip_download'] = True
            p['noprogress'] = True
        return p

    # ------------------------------------------------------------ 入口

    def run(self, urls: list[str]) -> list[ItemResult]:
        results: list[ItemResult] = []
        for url in urls:
            results.extend(self.process_url(url))
        return results

    def _probe_params(self) -> dict:
        params = {
            **self._base_params(),
            'extract_flat': 'in_playlist',
            'skip_download': True,
            # B 站等提取器只有在“要字幕”时才会去取字幕列表（download=False 不会写任何文件）
            'writesubtitles': True,
            'writeautomaticsub': True,
        }
        if self.cfg.max_items:
            params['playlistend'] = self.cfg.max_items
        return params

    def process_url(self, url: str) -> list[ItemResult]:
        params = self._probe_params()
        self.log(f'\n▶ 解析 {url}')
        if self.cfg.douyin_browser and is_douyin_url(url) and _playwright_installed():
            return [self._process_douyin(url)]
        try:
            with YoutubeDL(params) as probe:
                info = probe.extract_info(url, download=False)
                if info.get('_type') in ('playlist', 'multi_video'):
                    entries = list(itertools.islice(info.get('entries') or [], self.cfg.max_items))
                    self.log(f'  这是一个列表：{info.get("title")}，共处理 {len(entries)} 条')
                    results = []
                    for entry in entries:
                        if not entry:
                            continue
                        entry_url = entry.get('webpage_url') or entry.get('url')
                        results.extend(self.process_url(entry_url))
                    return results
                return [self._process_video(probe, info, url)]
        except DownloadError as e:
            msg = _explain_error(str(e))
            self.log(f'  ✗ 失败：{msg}')
            return [ItemResult(url, False, error=msg)]

    # ------------------------------------------------------------ 抖音（浏览器）

    def _process_douyin(self, url: str) -> ItemResult:
        try:
            with YoutubeDL(self._probe_params()) as probe:
                video_id = extract_video_id(url)
                if not video_id:  # v.douyin.com 短链接：跟随跳转拿到作品 ID
                    with probe.urlopen(url) as resp:
                        video_id = extract_video_id(resp.url)
                if not video_id:
                    raise DownloadError('无法从链接中识别抖音作品 ID（目前支持视频作品）')
                if skipped := self._skip_existing(f'Douyin:{video_id}', url):
                    return skipped
                detail = fetch_aweme_detail(video_id, self._cookiefile,
                                            headless=self.cfg.browser_headless, log=self.log,
                                            profile_dir=self.cfg.data_root() / 'browser-profile')
                ie = probe.get_info_extractor('Douyin')
                parsed = ie._parse_aweme_video_app(detail)
                # 抖音 CDN 校验 Referer，不带会 403
                for fmt in parsed.get('formats') or []:
                    fmt.setdefault('http_headers', {})['Referer'] = 'https://www.douyin.com/'
                probe.add_default_extra_info(parsed, ie, f'https://www.douyin.com/video/{video_id}')
                info = probe.process_ie_result(parsed, download=False)
                images = image_urls(detail)
                if images:
                    return self._process_images(probe, info, url, images)
                return self._process_video(probe, info, url)
        except (DownloadError, BrowserUnavailable, BrowserFetchError) as e:
            msg = _explain_error(str(e))
            self.log(f'  ✗ 失败：{msg}')
            return ItemResult(url, False, error=msg)

    # ------------------------------------------------------------ 单条视频

    def _skip_existing(self, key: str, url: str, title: str | None = None) -> ItemResult | None:
        """索引里有记录、且素材库里还找得到这篇笔记（按 ck_id 找，挪动、改名都不影响）才跳过。"""
        existing = find_in_index(self.data, key)
        if not existing or self.force:
            return None
        note = scan_notes(self.root).get(key)
        if note is None:
            self.log('  采集记录还在，但素材库里找不到这篇笔记（可能删了或移出了素材库），重新采集')
            return None
        self.log(f'  已采集过，跳过（加 --force 可重新采集）：{note.relative_to(self.root)}')
        return ItemResult(url, True, note.parent, note, title or existing.get('title'), existing.get('source'),
                          skipped=True)

    def _process_video(self, probe: YoutubeDL, info: dict, url: str) -> ItemResult:
        cfg = self.cfg
        key = f'{info.get("extractor_key")}:{info.get("id")}'
        title = info.get('title') or info.get('id')
        self.log(f'  标题：{title}')

        if skipped := self._skip_existing(key, url, title):
            return skipped

        folder = Path(probe.prepare_filename(info, outtmpl=str(self.data / WORK_TMPL)))
        folder.mkdir(parents=True, exist_ok=True)

        choice = None if cfg.asr == 'always' else choose_subtitle(info, cfg.prefer_langs)
        if choice:
            kind = '自动' if choice.automatic else '人工'
            self.log(f'  找到平台{kind}字幕：{choice.lang}')
        elif cfg.asr == 'never':
            self.log('  没有合适的平台字幕（已设置不做语音识别）')
        else:
            self.log('  没有合适的平台字幕，将进行语音识别' if cfg.asr == 'auto' else '  按设置总是进行语音识别')

        base_name = {'video': 'video', 'audio': 'audio', 'text': 'audio'}[cfg.mode]
        need_asr = cfg.asr == 'always' or (choice is None and cfg.asr == 'auto')
        media_kind = cfg.mode if cfg.mode != 'text' else ('audio' if need_asr else None)
        self._download(probe, info, self._download_params(folder, base_name, media=media_kind, choice=choice))

        segments: list[Segment] = []
        source = '无'
        if choice:
            sub_file = next(folder.glob(f'source.{glob_escape(choice.lang)}.*'), None)
            if sub_file:
                segments = parse_subtitle_file(sub_file)
                source = f'平台{"自动" if choice.automatic else "人工"}字幕（{choice.lang}）'
            if not segments:
                self.log('  平台字幕为空或下载失败')
                if cfg.asr == 'auto':
                    need_asr = True

        media_file = _find_media(folder, base_name)
        downloaded_for_asr = False
        if need_asr:
            if media_file is None:
                self.log('  下载音频用于语音识别……')
                self._download(probe, info, self._download_params(folder, 'audio', media='audio'))
                media_file = _find_media(folder, 'audio')
                downloaded_for_asr = True
            elif cfg.mode == 'text':
                downloaded_for_asr = True
            if media_file is None:
                raise DownloadError('没有下载到可供识别的音视频文件')
            segments, lang = self._get_transcriber().transcribe(
                media_file, cfg.language, cfg.script, context=asr_context(info))
            source = f'语音识别（{cfg.model}，{lang}）'

        segments = convert_segments(segments, cfg.script)
        if segments:
            (folder / 'transcript.srt').write_text(to_srt(segments), encoding='utf-8-sig')
            (folder / 'transcript.txt').write_text(to_plain_text(segments), encoding='utf-8')
            save_segments(segments, folder / 'transcript.json')

        # ---- 写进 Obsidian 库：已有笔记（重新采集）就原地更新，保留“我的笔记”
        previous = find_in_index(self.data, key) or {}
        note = scan_notes(self.root).get(key) or new_note_path(self.root, author_name(info), display_title(info), log=self.log)
        adir = assets_dir(note)
        old_text = note.read_text(encoding='utf-8') if note.is_file() else ''
        my_notes, usage = extract_my_notes(old_text), extract_usage(old_text)
        old_media = previous.get('media') or ''
        media_name = old_media if old_media and (adir / old_media).is_file() else None

        keep_media = media_file and media_file.exists() and not (downloaded_for_asr and cfg.mode == 'text')
        if keep_media:
            adir.mkdir(parents=True, exist_ok=True)
            if media_name:
                (adir / media_name).unlink()
            media_name = attachment_name(media_file.suffix, adir)
            shutil.move(str(media_file), str(adir / media_name))
        elif downloaded_for_asr and media_file and media_file.exists() and not cfg.keep_audio:
            media_file.unlink()

        note.parent.mkdir(parents=True, exist_ok=True)
        collected_at = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
        note.write_text(render_note(info, segments, source, media_name, my_notes, collected_at, key, usage),
                        encoding='utf-8', newline='\n')

        add_to_index(self.data, {
            'key': key,
            'note': note.relative_to(self.root).as_posix(),
            'media': media_name or '',
            'data': folder.relative_to(self.data).as_posix(),
            'title': display_title(info),
            'uploader': author_name(info) or '',
            'platform': info.get('extractor_key'),
            'url': info.get('webpage_url') or url,
            'duration': format_clock(info['duration']) if info.get('duration') else '',
            'source': source,
            'mode': cfg.mode,
            'collected_at': collected_at,
        })
        write_index_md(self.root, load_index(self.data), scan_notes(self.root))
        self.log(f'  ✓ 完成（{source}，{len(segments)} 句）→ {note}')
        return ItemResult(url, True, note.parent, note, title, source)

    def _process_images(self, probe: YoutubeDL, info: dict, url: str, images: list[str]) -> ItemResult:
        """抖音图文作品：下载每张图放进库里，正文就是简介。不下载背景音乐，也不做语音识别。"""
        key = f'{info.get("extractor_key")}:{info.get("id")}'
        title = info.get('title') or info.get('id')
        self.log(f'  标题：{title}')
        self.log(f'  这是图文作品，共 {len(images)} 张图（背景音乐不保存，文字取自作品简介）')
        if skipped := self._skip_existing(key, url, title):
            return skipped

        folder = Path(probe.prepare_filename(info, outtmpl=str(self.data / WORK_TMPL)))
        img_dir = folder / 'images'
        if img_dir.is_dir():
            shutil.rmtree(img_dir)
        img_dir.mkdir(parents=True)
        files = []
        for i, img_url in enumerate(images, 1):
            data, ext = self._fetch_image(probe, img_url)
            f = img_dir / f'{i:02d}.{ext}'
            f.write_bytes(data)
            files.append(f)
        self.log(f'  已下载 {len(files)} 张图')

        previous = find_in_index(self.data, key) or {}
        note = scan_notes(self.root).get(key) or new_note_path(self.root, author_name(info), display_title(info), log=self.log)
        adir = assets_dir(note)
        old_text = note.read_text(encoding='utf-8') if note.is_file() else ''
        my_notes, usage = extract_my_notes(old_text), extract_usage(old_text)
        # 重新采集：先清掉旧附件（包括以前误存成视频的背景音乐）
        for old in [previous.get('media') or '', *(previous.get('images') or [])]:
            if old and (adir / old).is_file():
                (adir / old).unlink()
        adir.mkdir(parents=True, exist_ok=True)
        names = []
        for f in files:
            name = attachment_name(f.suffix, adir)
            shutil.copy2(f, adir / name)
            names.append(name)

        source = '图文作品（文字取自简介）'
        collected_at = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(render_note(info, [], source, names, my_notes, collected_at, key, usage),
                        encoding='utf-8', newline='\n')
        add_to_index(self.data, {
            'key': key,
            'note': note.relative_to(self.root).as_posix(),
            'media': '',
            'images': names,
            'data': folder.relative_to(self.data).as_posix(),
            'title': display_title(info),
            'uploader': author_name(info) or '',
            'platform': info.get('extractor_key'),
            'url': info.get('webpage_url') or url,
            'duration': '',
            'source': source,
            'mode': 'images',
            'collected_at': collected_at,
        })
        write_index_md(self.root, load_index(self.data), scan_notes(self.root))
        self.log(f'  ✓ 完成（图文，{len(names)} 张图）→ {note}')
        return ItemResult(url, True, note.parent, note, title, source)

    @staticmethod
    def _fetch_image(probe: YoutubeDL, img_url: str) -> tuple[bytes, str]:
        """下载一张图，返回（内容, 扩展名）。扩展名按服务器返回的类型定，抖音 CDN 要带 Referer。"""
        from yt_dlp.networking import Request
        with probe.urlopen(Request(img_url, headers={'Referer': 'https://www.douyin.com/'})) as resp:
            data = resp.read()
            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        ext = {'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/png': 'png', 'image/webp': 'webp',
               'image/heic': 'heic', 'image/gif': 'gif'}.get(ctype)
        if not ext:
            ext = 'webp' if data[8:12] == b'WEBP' else 'png' if data[:4] == b'\x89PNG' else 'jpg'
        return data, ext

    def _download(self, probe: YoutubeDL, info: dict, params: dict) -> None:
        with YoutubeDL(params) as ydl:
            # 复用解析阶段拿到的 cookie（抖音/B 站等下载时需要）
            for cookie in probe.cookiejar:
                ydl.cookiejar.set_cookie(cookie)
            ydl.process_ie_result(YoutubeDL.sanitize_info(info, remove_private_keys=True), download=True)
        if not params.get('skip_download'):
            print()  # yt-dlp 进度条以回车结尾，换行避免与后续日志粘连

    def _get_transcriber(self) -> Transcriber:
        if self._transcriber is None:
            self._transcriber = Transcriber(self.cfg.model, self.cfg.device, self.cfg.compute_type, log=self.log)
        return self._transcriber


def asr_context(info: dict) -> str:
    """把标题和标签整理成语音识别提示词（去掉 # 和多余空白）。"""
    parts = [info.get('title') or '']
    parts += [t for t in (info.get('tags') or [])[:10] if t not in parts[0]]
    text = ' '.join(parts).replace('#', ' ')
    return re.sub(r'\s+', ' ', text).strip()


def _playwright_installed() -> bool:
    import importlib.util
    return importlib.util.find_spec('playwright') is not None


def _find_media(folder: Path, base_name: str) -> Path | None:
    for f in sorted(folder.glob(f'{base_name}.*')):
        if f.suffix.lstrip('.').lower() in MEDIA_EXTS and f.stem == base_name:
            return f
    return None


def _explain_error(msg: str) -> str:
    msg = re.sub(r'^ERROR:\s*', '', msg)
    low = msg.lower()
    if 'fresh cookies' in low or 's_v_web_id' in low:
        return msg + ('\n    提示：抖音需要 cookie 和浏览器组件。请导出 douyin.txt 放进 cookies 文件夹，'
                      '并安装：pip install -e "creatorkit[browser]"')
    if 'could not copy chrome cookie database' in low or 'failed to decrypt' in low or 'app-bound' in low:
        return msg + '\n    提示：新版 Chrome/Edge 的 cookie 加密无法直接读取。建议用 Firefox 登录后设置 cookies_from_browser = "firefox"，或用浏览器扩展导出 cookies.txt。'
    if 'sign in to confirm' in low or 'login required' in low or 'requires login' in low:
        return msg + '\n    提示：该内容需要登录，请配置 cookies_from_browser 或 cookies。'
    if 'geo' in low and ('restrict' in low or 'block' in low or 'not available in your country' in low):
        return msg + '\n    提示：地区限制，请配置 proxy 使用对应地区的代理。'
    return msg
