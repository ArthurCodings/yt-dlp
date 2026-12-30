"""抖音：用真实浏览器打开视频页，拿到页面自己请求到的作品数据。

抖音网页的作品接口需要浏览器端计算的签名，yt-dlp 目前没有实现。这里不伪造签名，
而是让本机安装的 Chrome（或 Playwright 自带的 Chromium）带着用户自己的 cookie
正常打开视频页，页面加载时会自己请求作品数据，我们只是读取这次响应。
如果抖音弹出验证码，用 --show-browser 打开可见窗口手动完成即可。
"""

from __future__ import annotations

import re
from pathlib import Path

DOUYIN_ID_RE = re.compile(r'(?:/video/|/note/|/share/video/|modal_id=)(\d{15,21})')
DETAIL_API = '/aweme/v1/web/aweme/detail/'


def image_urls(detail: dict) -> list[str]:
    """图文作品（抖音叫“图集/图文”）的每张图取一个下载地址；普通视频返回空列表。

    图文作品的 video.play_addr 只是背景音乐，真正的内容在 images 里。
    每张图的 url_list 里有 webp/jpeg 等几种格式，优先 jpeg（任何看图软件都能打开）。"""
    urls = []
    for img in detail.get('images') or []:
        cands = [u for u in (img.get('url_list') or img.get('download_url_list') or []) if u]
        if cands:
            urls.append(next((u for u in cands if '.jpeg' in u or '.jpg' in u), cands[0]))
    return urls


class BrowserUnavailable(RuntimeError):
    pass


class BrowserFetchError(RuntimeError):
    pass


def is_douyin_url(url: str) -> bool:
    return bool(re.search(r'(?:^|[/.])(?:douyin\.com|iesdouyin\.com)(?:[/:?#]|$)', url))


def extract_video_id(url: str) -> str | None:
    m = DOUYIN_ID_RE.search(url)
    return m.group(1) if m else None


def load_cookies_for_playwright(cookiefile: str | None, domain: str = 'douyin.com') -> list[dict]:
    if not cookiefile:
        return []
    cookies = []
    for line in Path(cookiefile).read_text(encoding='utf-8-sig', errors='replace').splitlines():
        http_only = line.startswith('#HttpOnly_')
        if http_only:
            line = line[len('#HttpOnly_'):]
        elif line.startswith('#') or not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) < 7:
            continue
        host, _, path, secure, expires, name, value = parts[:7]
        if not host.lstrip('.').endswith(domain):
            continue
        cookie = {'name': name, 'value': value, 'domain': host, 'path': path or '/',
                  'secure': secure.upper() == 'TRUE', 'httpOnly': http_only}
        if expires.isdigit() and int(expires) > 0:
            cookie['expires'] = int(expires)
        cookies.append(cookie)
    return cookies


CAPTCHA_SELECTOR = '[id*="captcha"]:visible, [class*="captcha"]:visible, iframe[src*="verify"]:visible'


def unavailable_reason(data: dict) -> str | None:
    """抖音明确说明作品看不了（私密、删除等）时返回原因。"""
    detail = data.get('filter_detail')
    if isinstance(detail, dict):
        return detail.get('detail_msg') or detail.get('notice') or detail.get('filter_reason') or '作品无法查看'
    if detail or data.get('status_code'):
        return str(detail or data.get('status_msg') or data.get('status_code'))
    return None


def fetch_aweme_detail(video_id: str, cookiefile: str | None, *, headless: bool = True,
                       timeout: float = 45, log=print, profile_dir: str | Path | None = None,
                       captcha_wait: float = 300) -> dict:
    """profile_dir：浏览器资料目录。给了就复用同一份资料，手动完成过的验证会保留到下一次。
    captcha_wait：可见窗口模式下遇到验证码时，等用户在窗口里完成验证的最长秒数。"""
    try:
        from playwright.sync_api import Error as PWError
        from playwright.sync_api import TimeoutError as PWTimeout
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise BrowserUnavailable('未安装浏览器组件，请运行：pip install -e "creatorkit[browser]"') from e

    ctx_args = {'locale': 'zh-CN', 'viewport': {'width': 1366, 'height': 820}}
    with sync_playwright() as p:
        closer = ctx = None
        for kwargs in ({'channel': 'chrome'}, {'channel': 'msedge'}, {}):
            try:
                if profile_dir:
                    Path(profile_dir).mkdir(parents=True, exist_ok=True)
                    ctx = p.chromium.launch_persistent_context(str(profile_dir), headless=headless,
                                                               **ctx_args, **kwargs)
                    closer = ctx
                else:
                    browser = p.chromium.launch(headless=headless, **kwargs)
                    ctx, closer = browser.new_context(**ctx_args), browser
                break
            except PWError:
                continue
        if ctx is None:
            raise BrowserUnavailable('找不到可用的浏览器：请安装 Chrome，或运行 playwright install chromium'
                                     '（如果已经有一个采集窗口开着，先关掉它）')
        try:
            ctx.add_cookies(load_cookies_for_playwright(cookiefile))
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            log(f'  用浏览器打开抖音页面（{"后台" if headless else "可见窗口"}）……')

            def is_detail(resp):
                return DETAIL_API in resp.url and f'aweme_id={video_id}' in resp.url

            def open_page() -> dict:
                try:
                    with page.expect_response(is_detail, timeout=timeout * 1000) as resp_info:
                        page.goto(f'https://www.douyin.com/video/{video_id}', wait_until='domcontentloaded',
                                  timeout=timeout * 1000)
                    resp = resp_info.value
                    return (resp.json() if resp.ok else {}) or {}
                except (PWTimeout, PWError, ValueError):
                    return {}

            def has_captcha() -> bool:
                # 正常页面里也有隐藏的 captcha 元素，所以只认验证页标题和看得见的元素
                return '验证码' in page.title() or page.locator(CAPTCHA_SELECTOR).count() > 0

            def check_unavailable(data: dict) -> None:
                if not data.get('aweme_detail') and (reason := unavailable_reason(data)):
                    raise BrowserFetchError(f'抖音不让看这条作品：{reason}（重新导出 cookie 没有用）')

            data = open_page()
            check_unavailable(data)
            if not data and not has_captcha():
                log('  页面没有返回数据，重试一次……')
                data = open_page()
                check_unavailable(data)
            if not data.get('aweme_detail') and has_captcha():
                if headless:
                    raise BrowserFetchError('抖音要求验证（验证码）。处理办法见 creatorkit 文件夹里的 使用说明.md「抖音要求验证」')
                log(f'  抖音弹出了验证码，请在浏览器窗口里完成验证（最多等 {int(captcha_wait // 60)} 分钟）……')
                waited = 0.0
                while has_captcha() and waited < captcha_wait:
                    page.wait_for_timeout(2000)
                    waited += 2
                if has_captcha():
                    raise BrowserFetchError('等待验证超时，验证码还在')
                log('  验证完成，重新打开页面……')
                data = open_page()
                check_unavailable(data)
            detail = data.get('aweme_detail')
            if not detail:
                if has_captcha():
                    raise BrowserFetchError('抖音又弹出了验证码，请稍后再试')
                raise BrowserFetchError('没有拿到作品数据，可能是网络问题，也可能是 cookie 过期。先隔几分钟再试；'
                                        '还不行就按 creatorkit 文件夹里的 使用说明.md「更新 cookie」重新导出 douyin.txt')
            return detail
        finally:
            closer.close()
