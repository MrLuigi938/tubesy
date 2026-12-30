"""Subscription filters, files for media servers, podcast feed, unreachable pages."""
import asyncio
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from test_v13 import admin, guest, load, preset  # noqa: F401 (fixtures)


def entry(n, title, **more):
    return {"index": n, "url": f"https://videos.example/watch?v={n}", "video_id": f"v{n}", "title": title, "duration": 600,
            "thumbnail": None, "uploader": "Kanal", "age_limit": None, "live_status": None, **more}


def test_subscription_filters(admin, monkeypatch):
    from app.services import subscriptions, ytdlp
    listing = [entry(1, "Alt")]

    async def probe(url, max_items, timeout=120, cookies=None):
        return {"type": "playlist", "title": "Kanal", "url": url, "thumbnail": None, "entries": list(listing), "count": len(listing)}

    monkeypatch.setattr(ytdlp, "probe", probe)
    monkeypatch.setattr(subscriptions.manager, "wake", lambda: None)
    filters = {"include": "folge, Interview", "exclude": "Trailer", "min_minutes": 5, "max_minutes": 60, "skip_shorts": True, "skip_live": True}
    sub = admin.post("/api/subscriptions", json={"url": "https://videos.example/kanal", "filters": filters}).json()
    assert sub["filters"] == filters
    listing[:0] = [
        entry(2, "FOLGE 2"), entry(3, "Folge 3 Trailer"), entry(4, "Vlog"), entry(5, "Folge 5", duration=60),
        entry(6, "Folge 6", duration=7200), entry(7, "Folge 7", url="https://www.youtube.com/shorts/7"),
        entry(8, "Folge 8", live_status="was_live"), entry(9, "Folge 9", live_status="is_upcoming", duration=None),
        entry(10, "Interview", duration=None),
    ]
    try:
        assert admin.post(f"/api/subscriptions/{sub['id']}/check").json()["queued"] == 2  # 2 and 10
        # The premiere is over: now it is an ordinary video and comes after all.
        listing[7].update(live_status=None, duration=900)
        assert admin.post(f"/api/subscriptions/{sub['id']}/check").json()["queued"] == 1
        r = admin.patch(f"/api/subscriptions/{sub['id']}", json={"filters": {"min_minutes": 9, "max_minutes": 3}})
        assert r.status_code == 422
        cleared = admin.patch(f"/api/subscriptions/{sub['id']}", json={"filters": {}}).json()["filters"]
        assert cleared["include"] == "" and cleared["min_minutes"] is None
    finally:
        admin.delete(f"/api/subscriptions/{sub['id']}")
        ids = [d["id"] for d in admin.get("/api/downloads").json()["items"] if d["url"].startswith("https://videos.example")]
        admin.post("/api/downloads/batch", json={"ids": ids, "action": "delete", "delete_files": True})


def test_files_for_media_servers(admin, media_url, downloads_dir):
    d = load(admin, media_url, preset(admin, "medien", media_server=True))
    from app.database import SessionLocal
    from app.models import Download
    from app.services.downloads import resolve_file
    with SessionLocal() as db:
        video = resolve_file(db.get(Download, d["id"]))
    nfo = video.with_suffix(".nfo")
    root = ET.parse(nfo).getroot()
    assert root.tag == "movie" and root.findtext("title") == "Clip"
    picture = video.with_suffix(".jpg")
    picture.write_bytes(b"x")
    other = video.with_suffix(".mp3")  # still needs the picture
    other.write_bytes(b"x")
    from app.services.sidecars import delete_with_sidecars
    delete_with_sidecars(other)
    assert video.exists() and nfo.exists() and picture.exists()
    admin.delete(f"/api/downloads/{d['id']}?delete_file=true")
    assert not video.exists() and not nfo.exists() and not picture.exists()


def test_what_belongs_to_a_video_follows_its_name(tmp_path):
    from app.services.downloads import deliver
    home = tmp_path / "home"
    for _ in range(2):
        out = tmp_path / "out"
        out.mkdir(exist_ok=True)
        for name in ("A [1].mp4", "A [1].nfo", "A [1].de.srt"):
            (out / name).write_text("x")
        deliver(out, out / "A [1].mp4", home)
    assert sorted(p.name for p in home.iterdir()) == [
        "A [1] (2).de.srt", "A [1] (2).mp4", "A [1] (2).nfo", "A [1].de.srt", "A [1].mp4", "A [1].nfo"]


def test_nfo_survives_odd_descriptions(tmp_path):
    from app.services.sidecars import write_nfo
    write_nfo(tmp_path / "a.mp4", "Tom & <Jerry>", {"description": "eins\x00\x0b zwei", "upload_date": "20260529", "duration": 95, "channel": "K", "id": "x"})
    root = ET.parse(tmp_path / "a.nfo").getroot()
    assert (root.findtext("title"), root.findtext("plot")) == ("Tom & <Jerry>", "eins zwei")
    assert (root.findtext("premiered"), root.findtext("runtime"), root.findtext("studio")) == ("2026-05-29", "2", "K")


def test_podcast_feed(admin, guest, media_url):
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient

    from app.main import app
    other, uid = guest
    app_client = TestClient(app)  # a podcast app: no cookies, no headers
    assert other.get("/api/account/feed").json() == {"url": None}
    old = urlsplit(other.post("/api/account/feed").json()["url"]).path
    feed = urlsplit(other.post("/api/account/feed").json()["url"]).path
    assert app_client.get(old).status_code == 404  # replaced
    audio = load(other, media_url, preset(other, "ton", mode="audio"))
    video = load(other, media_url, preset(other, "bild"))
    r = app_client.get(feed)
    assert r.headers["content-type"].startswith("application/rss+xml")
    items = ET.fromstring(r.content).findall("channel/item")
    assert len(items) == 1
    media = items[0].find("enclosure")
    path = urlsplit(media.get("url")).path
    part = app_client.get(path, headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10
    assert app_client.head(path).headers["content-length"] == media.get("length")
    assert app_client.get(path.replace(f"/{audio['id']}/", f"/{video['id']}/")).status_code == 404
    other.patch(f"/api/downloads/{audio['id']}", json={"hidden": True})
    assert app_client.get(path).status_code == 404
    assert not ET.fromstring(app_client.get(feed).content).findall("channel/item")
    admin.patch(f"/api/admin/users/{uid}", json={"is_active": False})
    assert app_client.get(feed).status_code == 404


def test_unreachable_pages_are_not_called_empty():
    from datetime import datetime, timezone

    from app.services import browser, retry
    from app.services.downloads import UNREACHABLE, is_broken
    if not browser.available():
        pytest.skip("kein Browser")
    cap = asyncio.run(browser.capture("http://127.0.0.1:47391/", None, []))
    assert cap.unreachable and not cap.media
    d = SimpleNamespace(error=f"{UNREACHABLE}: {cap.unreachable}", attempts=0, retry_at=None, created_at=datetime.now(timezone.utc))
    retry.schedule(d, datetime.now(timezone.utc))
    assert d.retry_at is not None
    assert is_broken("Recv failure: Connection was reset") and not is_broken("HTTP Error 403: Forbidden (connection)")


def test_the_user_answers_the_human_check(admin, media_url, monkeypatch):
    """A page of our own with a check in front of the video: Tubesy must not click
    it, but show it to the owner and go on after their click."""
    import http.server
    import threading
    import time

    from app.services import browser
    if not browser.available():
        pytest.skip("kein Browser")
    monkeypatch.setattr(browser, "WAIT", 12)
    clicks = []

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            passed = "mensch=1" in (self.headers.get("Cookie") or "")
            if self.path == "/klick":
                clicks.append(time.monotonic())
            html = f"<title>Film</title><video src='{media_url}' controls></video>" if passed else (
                "<title>Bitte warten</title><div class='g-recaptcha' style='position:fixed;left:540px;top:310px;width:200px;height:100px;background:#ccc'"
                " onclick=\"fetch('/klick').then(() => { document.cookie = 'mensch=1'; location.reload(); })\">Ich bin ein Mensch</div>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pid = preset(admin, "mensch")
    url = f"http://127.0.0.1:{server.server_port}/film"
    d = admin.post("/api/downloads", json={"preset_id": pid, "force": True, "items": [{"url": url, "title": "Film"}]}).json()[0]
    find = lambda: next(x for x in admin.get("/api/downloads").json()["items"] if x["id"] == d["id"])  # noqa: E731
    end = time.monotonic() + 45
    while not find()["assist"] and time.monotonic() < end:
        time.sleep(0.3)
    assert find()["assist"] and not clicks  # it waited and did not click by itself
    path = f"/api/downloads/{d['id']}/assist"
    assert admin.get(path).content[:2] == b"\xff\xd8"
    from app.services import assist
    assert assist.get(d["id"], 99999) is None  # nobody else
    admin.post(path, json={"events": [{"type": "move", "x": 0.5, "y": 0.5}, {"type": "down", "x": 0.5, "y": 0.5}, {"type": "up", "x": 0.5, "y": 0.5}]}).raise_for_status()
    end = time.monotonic() + 60
    while find()["status"] not in ("completed", "failed") and time.monotonic() < end:
        time.sleep(0.5)
    server.shutdown()
    assert find()["status"] == "completed", find()["error"]
    assert len(clicks) == 1
    assert admin.get(path).status_code == 404


def test_a_silent_check_opens_no_window():
    """A check without anything to click, in the frame of an embedded player."""
    import http.server
    import threading

    from app.services import browser
    if not browser.available():
        pytest.skip("kein Browser")
    pages = {
        "/film": "<title>Film</title><p>Text</p><iframe src='/player' width=600 height=300></iframe>",
        "/player": "<title>Player</title><div class='cf-turnstile'><input type=hidden name=cf-turnstile-response></div><iframe src='/recaptcha/x' style='display:none'></iframe>",
        "/recaptcha/x": "<title>Just a moment...</title>",
        "/offen": "<title>Film</title><div style='height:3000px'></div><div class='h-captcha' style='width:300px;height:80px'>?</div>",
    }

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(pages.get(self.path, "").encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    asked = []

    async def ask(page, solved):
        asked.append(await page.evaluate("document.querySelector('.h-captcha')?.getBoundingClientRect().top"))
        return False

    base = f"http://127.0.0.1:{server.server_port}"
    cap = asyncio.run(browser.capture(f"{base}/film", None, [], ask))
    assert not asked and cap.silent_check and not cap.human_check
    cap = asyncio.run(browser.capture(f"{base}/offen", None, [], ask))
    server.shutdown()
    assert cap.human_check and len(asked) == 1 and 0 < asked[0] < 720  # scrolled into view
