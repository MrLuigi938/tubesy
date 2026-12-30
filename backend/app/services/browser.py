"""A headless Chromium that watches a page play its video.

The last resort behind "Download anyway": modern players build their stream
URL in JavaScript, so it never shows up in the page source. Here the page
really runs, the player is started (muted) and every response is watched.
yt-dlp then downloads what was found with the browser's cookies, user agent
and the headers the player sent, as if the browser asked.

What makes hoster pages difficult, and what is done about it:
- manifests without a telling name or type: responses are recognized by content
- adverts before the film: they are fast-forwarded, and watching goes on until
  something long enough plays or nothing new has turned up for a while
- cookie banners over the player: declined (or accepted if there is no choice)
- players in nested frames, below the fold or in shadow roots
- clicks that lead to adverts: pop-ups are closed, the page cannot be left

DRM and checks for humans are not circumvented, only reported.

Chromium comes with the Docker image (TUBESY_CHROMIUM); without it the
feature is simply off and the page-source search remains.
"""
import asyncio
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

log = logging.getLogger("tubesy.browser")

WAIT = 45  # seconds until giving up on a page
GRACE = 2.5  # after the film started, for sibling streams
SETTLE = 8  # nothing longer turned up for this long: take what is there
MAIN = 90  # seconds of video that are surely not an advert
ROUND = 1.2
NO_PLAYER = 7  # rounds without anything that looks like a player
MIN_FILE = 300 * 1024  # smaller files are usually ads, previews or sounds
MAX_TEXT = 3 * 1024 * 1024
_MANIFEST_EXT = (".m3u8", ".mpd")
_FILE_EXT = (".mp4", ".m4v", ".webm", ".mov", ".mkv", ".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav")
_SEGMENT_EXT = (".ts", ".m4s", ".aac", ".vtt", ".key")
_MANIFEST_TYPES = ("mpegurl", "dash+xml")
# Responses of these types are never a manifest in disguise.
_NOT_MANIFEST = ("image/", "font/", "text/css", "text/html", "javascript", "video/", "audio/", "wasm")
_PLAY_BUTTONS = (
    ".vjs-big-play-button", ".jw-icon-display", ".plyr__control--overlaid", ".ytp-large-play-button",
    ".art-control-play", ".dplayer-play-icon", ".fp-play", ".mejs__overlay-button", ".flowplayer .fp-ui",
    "button[aria-label*='play' i]", "button[aria-label*='abspielen' i]", "button[title*='play' i]",
    "[class*='play-button' i]", "[class*='playbutton' i]", "[class*='play_button' i]", "[class*='btn-play' i]",
    "[id*='play-button' i]", "[id*='playbutton' i]",
)
_DEEP = """const deep = (sel, root = document, out = []) => {
    out.push(...root.querySelectorAll(sel));
    for (const e of root.querySelectorAll('*')) if (e.shadowRoot) deep(sel, e.shadowRoot, out);
    return out;
};"""
# Starts every player and tells what is playing: [duration (-1 = live), position, playing].
_PLAY_JS = "() => {" + _DEEP + """
    let best = [0, 0, false];
    for (const v of deep('video, audio')) {
        v.muted = true;
        const length = v.duration === Infinity ? -1 : (v.duration || 0);
        const playing = !v.paused && !v.ended && v.currentTime > 0;
        if (v.paused && !v.ended) { const p = v.play(); if (p && p.catch) p.catch(() => {}); }
        if (length === -1 || (best[0] !== -1 && length >= best[0])) best = [length, v.currentTime, playing];
    }
    return best;
}"""
# Short clips before the film: jump to their end and press "skip".
_SKIP_JS = "limit => {" + _DEEP + """
    for (const v of deep('video')) {
        if (v.duration > 0 && v.duration < limit && !v.ended && v.currentTime > 0.2 && v.currentTime < v.duration - 0.3)
            v.currentTime = v.duration - 0.1;
    }
    for (const b of deep("[class*='skip' i], [id*='skip' i]"))
        if (b.offsetWidth && /skip|überspringen/i.test(b.innerText || b.className)) b.click();
}"""
_CONSENT_JS = "() => {" + _DEEP + """
    const buttons = deep("button, a[role=button], [role=button], input[type=button], input[type=submit], a[class*='btn' i], a[class*='button' i]")
        .filter(b => b.offsetWidth && b.offsetHeight);
    const text = b => (b.innerText || b.value || '').trim();
    const no = /^(alle(s)? )?(ablehnen|verweigern)( alle)?$|^(reject|decline|deny|refuse)( all)?( cookies)?$|^(nur )?(notwendige|essenzielle|erforderliche)( cookies)?( akzeptieren)?$|^(only )?(necessary|essential)( only| cookies)?( only)?$|^weiter ohne (zustimmung|einwilligung)|^continue without/i;
    const yes = /^(alle(s)? )?(cookies )?(akzeptieren|zulassen|zustimmen|annehmen)$|^(accept|allow|agree)( all)?( cookies)?$|^(i agree|got it|einverstanden|verstanden|ich stimme zu|accept (&|and) (close|continue))$/i;
    const hit = buttons.find(b => no.test(text(b))) || buttons.find(b => yes.test(text(b)));
    if (hit) hit.click();
    return !!hit;
}"""
# Marks the elements that look most like a player.
_TARGETS_JS = """() => {
    document.querySelectorAll('[data-tubesy]').forEach(e => e.removeAttribute('data-tubesy'));
    const found = [];
    for (const e of [...document.querySelectorAll('body *')].slice(0, 5000)) {
        const r = e.getBoundingClientRect();
        if (r.width < 200 || r.height < 110) continue;
        const ratio = r.width / r.height;
        const name = `${e.id} ${typeof e.className === 'string' ? e.className : ''}`.toLowerCase();
        let score = 0;
        if (e.tagName === 'VIDEO') score = 5;
        else if (e.tagName === 'IFRAME') score = 3;
        else if (/player|jwplayer|plyr|vjs|video|embed/.test(name)) score = 3;
        else if (ratio > 1.55 && ratio < 1.95) score = 2;
        if (ratio < 1.1 || ratio > 2.8) score -= 3;
        if (score > 0) found.push([score, r.width * r.height, e]);
    }
    found.sort((a, b) => b[0] - a[0] || b[1] - a[1]);
    found.slice(0, 3).forEach((f, i) => f[2].setAttribute('data-tubesy', i));
    return Math.min(found.length, 3);
}"""
_STATE_JS = """() => ({
    drm: !!window.__tubesyDrm,
    ...(() => {
        // A widget that is still open, and a page that shows nothing else ("wall").
        // One without any size works in the background: there is nothing to answer.
        const waiting = [...document.querySelectorAll('.cf-turnstile, .h-captcha, .g-recaptcha')].filter(e =>
            ![...e.querySelectorAll('[name$=-response]')].some(r => r.value));
        const open = waiting.some(e => e.offsetWidth && e.offsetHeight && e.dataset.size !== 'invisible');
        const wall = !!document.querySelector('#challenge-form, #challenge-running') || !!window._cf_chl_opt
            || /^(just a moment|nur einen moment|attention required|einen moment)/i.test(document.title)
            || open && document.body.innerText.length < 1500 && !document.querySelector('video');
        return { check: open || wall, wall, silent: waiting.length > 0 && !open };
    })(),
    login: [...document.querySelectorAll('input[type=password]')].some(e => e.offsetWidth > 0),
})"""
_SHOW_CHECK_JS = """() => [...document.querySelectorAll('.cf-turnstile, .h-captcha, .g-recaptcha')]
    .find(e => e.offsetWidth && e.offsetHeight)?.scrollIntoView({ block: 'center' })"""
_INIT_JS = "document.addEventListener('encrypted', () => { window.__tubesyDrm = true; }, true);"
_DRM_KEYS = ("com.widevine", "com.microsoft.playready", "com.apple.streamingkeydelivery", "edef8ba9-79d6-4ace-a3c8-27dcd51d21ed")
# What a player adds to its requests and a CDN may insist on (cookies, user agent and referer go separately).
_KEEP_HEADERS = ("origin", "authorization", "accept-language")

_lock = asyncio.Semaphore(1)  # one page at a time: Chromium is memory-hungry
_sandbox = True  # until it turns out that the container does not allow it


class LaunchError(Exception):
    """Chromium is installed but does not start."""


# Chromium's names for a connection that did not come about; worth another try.
_NO_CONNECTION = re.compile(r"ERR_(?:CONNECTION_\w+|NAME_NOT_RESOLVED|TIMED_OUT|ADDRESS_UNREACHABLE|NETWORK_CHANGED|SSL_PROTOCOL_ERROR|EMPTY_RESPONSE)")


@dataclass
class Media:
    url: str
    kind: str  # "master" (all qualities), "stream" (one HLS/DASH stream) or "file"
    size: int | None = None
    referer: str | None = None  # often the player's iframe, not the page itself
    headers: dict[str, str] = field(default_factory=dict)
    duration: float | None = None
    children: set[str] = field(default_factory=set)
    drm: bool = False


@dataclass
class Capture:
    media: list[Media] = field(default_factory=list)
    title: str | None = None
    user_agent: str | None = None
    cookies: list[dict] = field(default_factory=list)
    frames: list[str] = field(default_factory=list)  # embedded pages, maybe players yt-dlp knows
    drm: bool = False
    human_check: bool = False
    silent_check: bool = False  # one in the background that nobody can answer
    login: bool = False
    unreachable: str | None = None  # the connection failed, so nothing was seen


def executable() -> str | None:
    """The Chromium to use: TUBESY_CHROMIUM, a system browser, or Playwright's own."""
    if os.environ.get("TUBESY_CHROMIUM"):
        return os.environ["TUBESY_CHROMIUM"]
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            return path
    return None


def available() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return bool(executable() or os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))


def _size(headers: dict) -> int | None:
    total = headers.get("content-range", "").rpartition("/")[2]
    for value in (total, headers.get("content-length", "")):
        if value.isdigit():
            return int(value)
    return None


def _classify(url: str, content_type: str) -> str | None:
    path = urlsplit(url).path.lower()
    if url.startswith(("blob:", "data:")) or path.endswith(_SEGMENT_EXT):
        return None
    if path.endswith(_MANIFEST_EXT) or any(t in content_type for t in _MANIFEST_TYPES):
        return "stream"
    if path.endswith(_FILE_EXT) or content_type.startswith(("video/", "audio/")):
        return "file"
    return None


def read_manifest(url: str, text: str) -> Media | None:
    """Recognizes an HLS or DASH manifest by its content, whatever it is called."""
    head = text.lstrip("\ufeff \r\n\t")[:2000]
    drm = any(k in text.lower() for k in _DRM_KEYS)
    if head.startswith("#EXTM3U"):
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        if "#EXT-X-STREAM-INF" in text:
            children = {urljoin(url, l) for l in lines if not l.startswith("#")}
            children |= {urljoin(url, u) for u in re.findall(r'#EXT-X-MEDIA:[^\n]*URI="([^"]+)"', text)}
            return Media(url, "master", children=children, drm=drm)
        if "#EXTINF" not in text:
            return None
        ended = "#EXT-X-ENDLIST" in text
        length = sum(float(x) for x in re.findall(r"#EXTINF:\s*([\d.]+)", text)) if ended else None
        return Media(url, "stream", duration=length, drm=drm)
    if "<MPD" in head:
        m = re.search(r'mediaPresentationDuration="PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?"', text)
        length = sum(float(v or 0) * f for v, f in zip(m.groups(), (3600, 60, 1))) if m else None
        return Media(url, "master", duration=length or None, drm=drm)
    return None


def best(found: dict[str, Media]) -> list[Media]:
    """Master playlists first (they offer every quality), then other streams in the
    order they appeared, then real files, biggest first."""
    masters = [m for m in found.values() if m.kind == "master"]
    for m in masters:  # a master has no length of its own, but its streams do
        m.duration = m.duration or max((found[u].duration or 0 for u in m.children if u in found), default=0) or None
    known = {u for m in masters for u in m.children}
    streams = [m for m in found.values() if m.kind == "stream" and m.url not in known]
    files = sorted((m for m in found.values() if m.kind == "file"), key=lambda m: -(m.size or 0))
    # Small files are usually ads or previews – but only drop them next to bigger ones.
    if any((m.size or 0) >= MIN_FILE for m in files):
        files = [m for m in files if (m.size or MIN_FILE) >= MIN_FILE]
    return [m for m in masters + streams + files if not m.drm]


async def _launch(p):
    """Chromium's own sandbox where the system allows it; most containers do not."""
    global _sandbox
    options = dict(
        executable_path=executable(), headless=True,
        args=["--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required", "--mute-audio",
              "--disable-blink-features=AutomationControlled"],
    )
    if _sandbox:
        try:
            return await p.chromium.launch(chromium_sandbox=True, **options)
        except Exception:
            _sandbox = False
            log.info("Chromium läuft ohne eigene Sandbox (vom System nicht erlaubt)")
    try:
        return await p.chromium.launch(chromium_sandbox=False, **options)
    except Exception as exc:
        raise LaunchError(str(exc).splitlines()[0]) from exc


async def _in_frames(page, script: str, arg=None) -> list:
    """Runs a script in every frame; frames that are gone or busy are skipped."""
    async def one(frame):
        try:
            return await asyncio.wait_for(frame.evaluate(script, arg), 3)
        except Exception:
            return None

    return [r for r in await asyncio.gather(*(one(f) for f in page.frames[:15])) if r is not None]


def _is_check(frame) -> bool:
    """The frame of a human check. Tubesy never clicks into one."""
    return bool(re.search(r"challenges\.cloudflare\.com|hcaptcha\.com|/recaptcha/", frame.url))


async def _states(page) -> list:
    """What the page and its players look like. The frame of a check itself does not
    count: seen on its own it always looks like a page that is nothing but a check."""
    async def one(frame):
        try:
            return await asyncio.wait_for(frame.evaluate(_STATE_JS), 3)
        except Exception:
            return None

    frames = [f for f in page.frames if not _is_check(f)][:15]
    return [r for r in await asyncio.gather(*(one(f) for f in frames)) if r is not None]


async def _click(page, x: float, y: float) -> None:
    for frame in page.frames:
        if _is_check(frame):
            box = await (await frame.frame_element()).bounding_box()
            if box and box["x"] <= x <= box["x"] + box["width"] and box["y"] <= y <= box["y"] + box["height"]:
                return
    await page.mouse.click(x, y)


async def _press_play(page) -> bool:
    for frame in [f for f in page.frames if not _is_check(f)][:15]:
        for selector in _PLAY_BUTTONS:
            try:
                button = frame.locator(selector).first
                if await button.is_visible():
                    await button.click(timeout=800)
                    return True
            except Exception:
                continue
    return False


async def _click_player(page, turn: int) -> bool:
    """A real mouse click into what looks like the player: many hosters only ask
    for the stream after one. Every turn takes the next best element.
    Returns False if nothing on the page looks like a player."""
    targets = []
    for frame in [f for f in page.frames if not _is_check(f)][:15]:
        try:
            count = await asyncio.wait_for(frame.evaluate(_TARGETS_JS), 3)
            targets += [frame.locator(f"[data-tubesy='{i}']").first for i in range(count)]
        except Exception:
            continue
    try:
        if not targets:
            await _click(page, 640, 360)
            return False
        target = targets[turn % len(targets)]
        await target.scroll_into_view_if_needed(timeout=1500)
        box = await target.bounding_box(timeout=1500)
        if box:
            await _click(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    except Exception:
        pass
    return bool(targets)


class _Watcher:
    """Collects the media among all responses of a browser context."""

    def __init__(self) -> None:
        self.found: dict[str, Media] = {}
        self.last_new = time.monotonic()
        self.drm = False
        self._tasks: set[asyncio.Task] = set()

    def on_response(self, response) -> None:
        task = asyncio.ensure_future(self._look(response))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _look(self, response) -> None:
        try:
            url, headers = response.url, response.headers
            content_type = (headers.get("content-type") or "").lower()
            if url in self.found or url.startswith(("blob:", "data:")) or not response.ok:
                return
            kind, size = _classify(url, content_type), _size(headers)
            media = None
            maybe_manifest = kind == "stream" or (
                kind is None and response.request.resource_type in ("xhr", "fetch", "media", "other")
                and not content_type.startswith(_NOT_MANIFEST) and "javascript" not in content_type
                and not urlsplit(url).path.lower().endswith(_SEGMENT_EXT)
            )
            if maybe_manifest and (size or 0) <= MAX_TEXT:
                try:
                    body = await asyncio.wait_for(response.body(), 8)
                    media = read_manifest(url, body[:MAX_TEXT].decode("utf-8", errors="replace"))
                except Exception:
                    media = None
            if media is None and kind:
                media = Media(url, kind, size)
            if media is None or url in self.found:
                return
            sent = await response.request.all_headers()
            media.referer = sent.get("referer")
            media.headers = {
                k: v for k, v in sent.items()
                if (k in _KEEP_HEADERS or (k.startswith("x-") and k != "x-client-data")) and "\n" not in v and "\r" not in v
            }
            self.drm = self.drm or media.drm
            self.found[url] = media
            self.last_new = time.monotonic()
        except Exception as exc:
            log.debug("Antwort nicht lesbar: %s", exc)

    async def finish(self) -> None:
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=5)


async def _watch(page, watcher: _Watcher) -> None:
    """Plays the page until the film was seen."""
    start, turn, in_vain = time.monotonic(), 0, 0
    while time.monotonic() - start < WAIT:
        await _in_frames(page, _CONSENT_JS)
        states = await _in_frames(page, _PLAY_JS)
        playing = any(s[2] for s in states)
        media, quiet = best(watcher.found), time.monotonic() - watcher.last_new
        if media:
            longest = max([m.duration or 0 for m in media] + [s[0] for s in states])
            live = any(s[0] == -1 for s in states)
            if quiet >= (GRACE if longest >= MAIN or live else SETTLE):
                return
        if watcher.drm or any(s.get("drm") for s in await _states(page)):
            if quiet >= GRACE:
                return
        # A click into a running player would only pause it.
        if not playing and not await _press_play(page):
            in_vain = 0 if await _click_player(page, turn) or media else in_vain + 1
            turn += 1
            if in_vain >= NO_PLAYER:
                return
        await _in_frames(page, _SKIP_JS, MAIN)
        await asyncio.sleep(ROUND)


async def capture(url: str, is_blocked=None, cookies: list[dict] | None = None, ask=None) -> Capture:
    """Opens the page, starts its player and returns the media it loaded.

    is_blocked(url) -> bool (async) can veto requests, e.g. to local addresses;
    cookies are the user's own, for pages that need a login. ask(page, solved) lets
    the user answer a human check and returns whether the page is satisfied."""
    from playwright.async_api import async_playwright

    watcher, result = _Watcher(), Capture()
    async with _lock, async_playwright() as p:
        browser = await _launch(p)
        try:
            # "HeadlessChrome" in the user agent is the first thing bot checks look for.
            agent = (await browser.new_page()).context
            user_agent = (await agent.pages[0].evaluate("navigator.userAgent")).replace("HeadlessChrome", "Chrome")
            await agent.close()
            context = await browser.new_context(
                viewport={"width": 1280, "height": 720}, locale="de-DE", user_agent=user_agent, service_workers="block")
            await context.add_init_script(_INIT_JS)
            for cookie in cookies or []:
                try:
                    await context.add_cookies([cookie])
                except Exception:  # one odd cookie must not cost the others
                    continue
            page = await context.new_page()
            home: str | None = None  # set once the page is there; from then on it stays there

            def leaves_page(request) -> bool:
                if home is None or not request.is_navigation_request():
                    return False
                try:
                    return request.frame == page.main_frame and (urlsplit(request.url).hostname or "") != home
                except Exception:
                    return False

            async def guard(route):
                try:
                    if leaves_page(route.request):
                        await route.abort("aborted")  # "aborted" keeps the current page
                    elif is_blocked is not None and await is_blocked(route.request.url):
                        await route.abort()
                    else:
                        await route.continue_()
                except Exception:  # the page closed meanwhile
                    pass

            await context.route("**/*", guard)
            context.on("response", watcher.on_response)

            async def close_popup(popup):
                try:
                    await popup.close()
                except Exception:
                    pass

            # ad tabs opened by clicks into the player
            context.on("page", lambda popup: popup is not page and asyncio.ensure_future(close_popup(popup)))
            for pause in (1, 3, 6, None):
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                except Exception as exc:  # a direct file or a page that never finishes: see what came
                    log.info("Browser: %s: %s", url, str(exc).splitlines()[0])
                    failed = _NO_CONNECTION.search(str(exc))
                    if failed and pause:
                        await asyncio.sleep(pause)
                        continue
                    if failed:
                        result.unreachable = failed[0]
                break
            if result.unreachable:
                return result

            async def state(name: str) -> bool:
                return any(s[name] for s in await _states(page))

            async def solved(name: str) -> bool:
                if await state(name):
                    return False
                await asyncio.sleep(1)  # the page may only be reloading
                return bool(await _in_frames(page, "() => document.readyState !== 'loading'")) and not await state(name)

            async def ask_user(name: str) -> bool:
                if ask is None:
                    return False
                await _in_frames(page, _SHOW_CHECK_JS)
                return await ask(page, lambda: solved(name))

            # Some checks pass on their own; the others are for the user to answer.
            for _ in range(8):
                if not await state("wall"):
                    break
                await asyncio.sleep(1)
            else:
                result.human_check = True
                if not await ask_user("wall"):
                    return result
                watcher.last_new = time.monotonic()
            home = urlsplit(page.url).hostname or None
            await _watch(page, watcher)
            # A check in front of the player only shows up now.
            if not best(watcher.found) and await state("check"):
                if await ask_user("check"):
                    watcher.last_new = time.monotonic()
                    await _watch(page, watcher)
            await watcher.finish()
            states = await _states(page)
            result.drm = watcher.drm or any(s["drm"] for s in states)
            result.human_check = any(s["check"] for s in states)
            result.silent_check = any(s["silent"] for s in states)
            result.login = any(s["login"] for s in states)
            result.frames = [f.url for f in page.frames if f != page.main_frame and f.url.startswith("http")][:10]
            try:
                result.title = (await page.title()) or None
            except Exception:
                result.title = None
            result.user_agent = user_agent
            result.cookies = await context.cookies()
        finally:
            await browser.close()
    result.media = best(watcher.found)
    log.info("Browser: %d Medien auf %s gefunden", len(result.media), url)
    return result


def write_cookies(cookies: list[dict], path: Path) -> Path:
    """The browser's cookies as a Netscape cookie file for yt-dlp."""
    from .cookies import write

    lines = ["# Netscape HTTP Cookie File"]
    for c in cookies:
        domain = c.get("domain", "")
        expires = int(c.get("expires") or 0)
        lines.append("\t".join([
            domain, "TRUE" if domain.startswith(".") else "FALSE", c.get("path", "/"),
            "TRUE" if c.get("secure") else "FALSE", str(max(expires, 0)), c.get("name", ""), c.get("value", ""),
        ]))
    return write("\n".join(lines) + "\n", path)
