"""Finds video and audio sources on a web page by itself – the fallback behind
"Download anyway" when yt-dlp does not know the site.

It looks where players usually keep their media: <video>/<source>/<audio>
tags, og:video / twitter:player:stream, JSON-LD contentUrl, and any
.m3u8/.mpd/.mp4/… address in the page text or its scripts – also up to two
levels deep in embedded iframes. The page is fetched like a browser does (curl_cffi
impersonation when installed). Videos a page only loads later via
JavaScript cannot be found this way.
"""
import html
import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from .lengths import cookie_header

log = logging.getLogger("tubesy.sniffer")

MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 20
MAX_IFRAMES = 4
MAX_DEPTH = 2  # players often sit in a frame inside a frame
MAX_REDIRECTS = 6
REDIRECTS = (301, 302, 303, 307, 308)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

_EXT = r"m3u8|mpd|mp4|m4v|webm|mov|mkv|mp3|m4a|aac|ogg|oga|opus|flac|wav"
_MEDIA_URL = re.compile(rf"""https?://[^\s"'<>()\\]+?\.(?:{_EXT})(?:\?[^\s"'<>\\]*)?(?=["'\s<>\\)]|$)""", re.I)
_TAG_SRC = re.compile(r"""<(?:video|source|audio)\b[^>]*?\ssrc\s*=\s*["']([^"']+)["']""", re.I)
_META = re.compile(
    r"""<meta\b[^>]*?(?:property|name)\s*=\s*["'](?:og:video(?::secure_url|:url)?|twitter:player:stream)["'][^>]*?content\s*=\s*["']([^"']+)["']""",
    re.I,
)
_META_REV = re.compile(
    r"""<meta\b[^>]*?content\s*=\s*["']([^"']+)["'][^>]*?(?:property|name)\s*=\s*["'](?:og:video(?::secure_url|:url)?|twitter:player:stream)["']""",
    re.I,
)
_IFRAME = re.compile(r"""<iframe\b[^>]*?\ssrc\s*=\s*["']([^"']+)["']""", re.I)
_TITLE = re.compile(r"""<meta\b[^>]*?property\s*=\s*["']og:title["'][^>]*?content\s*=\s*["']([^"']+)["']|<title[^>]*>([^<]+)</title>""", re.I)
_PASSWORD = re.compile(r"""<input\b[^>]*?type\s*=\s*["']?password""", re.I)
_LD_JSON = re.compile(r"""<script[^>]*application/ld\+json[^>]*>(.*?)</script>""", re.I | re.S)


@dataclass
class Found:
    candidates: list[str] = field(default_factory=list)
    title: str | None = None
    frames: list[str] = field(default_factory=list)  # embedded pages
    login: bool = False  # the page asks for a password


class Blocked(Exception):
    """The page or a redirect leads to an address that is not allowed."""


def fetch(url: str, referer: str | None = None, blocked=None, cookies: list[dict] | None = None) -> tuple[str, str]:
    """Returns (final URL, page text). Uses browser impersonation when available.
    blocked(url) -> bool is asked for the address and for every redirect."""
    for _ in range(MAX_REDIRECTS):
        if blocked is not None and blocked(url):
            raise Blocked("Links zu lokalen Adressen sind nicht erlaubt")
        target, text = _fetch_once(url, referer, cookies or [])
        if target is None:
            return url, text
        url = urljoin(url, target)
        if not url.startswith(("http://", "https://")):
            break
    raise ValueError("Zu viele Weiterleitungen")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _fetch_once(url: str, referer: str | None, cookies: list[dict]) -> tuple[str | None, str]:
    """One request: (redirect target, "") or (None, page text)."""
    headers = {"User-Agent": UA, "Accept-Language": "de,en;q=0.8"}
    if referer:
        headers["Referer"] = referer
    if cookie := cookie_header(cookies, url):
        headers["Cookie"] = cookie
    try:
        from curl_cffi import requests as cffi

        r = cffi.get(url, impersonate="chrome", headers={k: v for k, v in headers.items() if k != "User-Agent"},
                     timeout=TIMEOUT, allow_redirects=False, stream=True)
        try:
            if r.status_code in REDIRECTS and r.headers.get("location"):
                return r.headers["location"], ""
            r.raise_for_status()
            data = b""  # read only the beginning: the address may be a huge file
            for chunk in r.iter_content():
                data += chunk
                if len(data) >= MAX_BYTES:
                    break
            return None, data[:MAX_BYTES].decode(r.charset_encoding or "utf-8", errors="replace")
        finally:
            r.close()
    except ImportError:
        pass
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as resp:
            data = resp.read(MAX_BYTES)
            return None, data.decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in REDIRECTS and exc.headers.get("Location"):
            return exc.headers["Location"], ""
        raise


def _ld_urls(text: str) -> list[str]:
    out = []
    for block in _LD_JSON.findall(text):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for key in ("contentUrl", "embedUrl"):
                    if isinstance(item.get(key), str):
                        out.append(item[key])
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
    return out


def _rank(url: str) -> int:
    """Adaptive streams first (they carry every quality), then plain video, then audio."""
    path = urlsplit(url).path.lower()
    if path.endswith((".m3u8", ".mpd")):
        return 0
    if path.endswith((".mp4", ".m4v", ".webm", ".mov", ".mkv")):
        return 1
    return 2


def find_media(page_url: str, text: str) -> list[str]:
    """Media addresses in one page, best first."""
    clean = html.unescape(text).replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/")
    explicit = [*_TAG_SRC.findall(clean), *_META.findall(clean), *_META_REV.findall(clean), *_ld_urls(text)]
    found: list[str] = []
    for raw in explicit + _MEDIA_URL.findall(clean):
        url = urljoin(page_url, raw.strip())
        if url.startswith(("http://", "https://")) and not url.startswith("blob:") and url not in found:
            found.append(url)
    # Tags and metadata name the main media; keep their order, then the rest by type.
    head = [u for u in found if u in {urljoin(page_url, x.strip()) for x in explicit}]
    rest = sorted((u for u in found if u not in head), key=_rank)
    return head + rest


def sniff(url: str, blocked=None, cookies: list[dict] | None = None) -> Found:
    """Looks for media on the page and, if needed, in its iframes."""
    final, text = fetch(url, blocked=blocked, cookies=cookies)
    match = _TITLE.search(text)
    title = html.unescape((match.group(1) or match.group(2)).strip()) if match else None
    candidates = find_media(final, text)
    frames: list[str] = []
    level = [(final, text)]
    for _ in range(MAX_DEPTH):
        below = []
        for parent, source in level:
            for src in _IFRAME.findall(source)[:MAX_IFRAMES]:
                frame = urljoin(parent, html.unescape(src))
                if not frame.startswith(("http://", "https://")) or frame in frames:
                    continue
                frames.append(frame)
                if candidates:
                    continue  # already found; the frame is only noted
                try:
                    below.append(fetch(frame, referer=parent, blocked=blocked, cookies=cookies))
                except Exception as exc:
                    log.info("iframe %s: %s", frame, exc)
        for frame_url, source in below:
            candidates += [c for c in find_media(frame_url, source) if c not in candidates]
        if candidates or not below:
            break
        level = below
    return Found(candidates=candidates[:5], title=title, frames=frames, login=bool(_PASSWORD.search(text)))
