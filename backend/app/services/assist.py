"""The user answers a page's "are you human?" check themselves.

Tubesy never clicks such a check. It shows the page of its browser to the person
who started the download, passes their mouse and keyboard on, and goes on once
the page is satisfied. Without somebody watching it gives up after a minute.
"""
import asyncio
import time
from dataclasses import dataclass, field

UNATTENDED = 60  # seconds until somebody has to open the window
MAX_WAIT = 300
WIDTH, HEIGHT = 1280, 720  # the browser's window (see browser.capture)
KEYS = {"Enter", "Backspace", "Delete", "Tab", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Space"}


@dataclass
class Session:
    page: object
    user_id: int
    url: str = ""  # where to go back to
    seen: float = field(default_factory=time.monotonic)
    done: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    picture: bytes = b""
    taken: float = 0.0


_sessions: dict[int, Session] = {}


def get(download_id: int, user_id: int) -> Session | None:
    """Only for the person whose download it is, not even for administrators:
    they might type something into the page."""
    s = _sessions.get(download_id)
    return s if s is not None and s.user_id == user_id else None


async def wait(download_id: int, user_id: int, page, solved, url: str = "") -> bool:
    """Offers the page until solved() (async) says the check is passed."""
    session = _sessions[download_id] = Session(page, user_id, url)
    start = time.monotonic()
    try:
        while time.monotonic() - start < MAX_WAIT and time.monotonic() - session.seen < UNATTENDED:
            if page.is_closed():
                return False
            if await solved():
                return True
            if session.done:  # "Done" pressed although the page still looks unhappy
                return True
            await asyncio.sleep(0.5)
        return False
    finally:
        _sessions.pop(download_id, None)


async def picture(s: Session) -> bytes:
    s.seen = time.monotonic()
    async with s.lock:
        if time.monotonic() - s.taken > 0.2:
            s.picture = await s.page.screenshot(type="jpeg", quality=60, timeout=5000)
            s.taken = time.monotonic()
    return s.picture


async def act(s: Session, events: list) -> None:
    """Replays what the person did. x and y are parts (0–1) of the picture."""
    s.seen = time.monotonic()
    mouse, keyboard = s.page.mouse, s.page.keyboard
    async with s.lock:
        for e in events:
            if e.type in ("move", "down", "up"):
                await mouse.move(e.x * WIDTH, e.y * HEIGHT)
                if e.type != "move":
                    await getattr(mouse, e.type)()
            elif e.type == "wheel":
                await mouse.wheel(0, e.y)
            elif e.type == "text":
                await keyboard.type(e.text)
            elif e.type == "key" and e.text in KEYS:
                await keyboard.press(e.text)
            elif e.type == "reload" and s.url:
                # It loads in the background; the pictures show how far it is.
                await s.page.goto(s.url, wait_until="commit", timeout=20_000)
            elif e.type == "done":
                s.done = True
        s.taken = 0.0
