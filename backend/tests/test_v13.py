"""Bugs found in the audit of 1.1.1, each with the scenario that showed it."""
import asyncio
import io
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.models import Download, KeptFile, Subscription, User
from app.security import login_ip_limiter, login_user_limiter
from test_flow import ADMIN, login, wait_for

GUEST = {"username": "auditgast", "password": "gast-geheim-1"}
OPTS = {"embed_thumbnail": False, "embed_metadata": False, "embed_chapters": False}


@pytest.fixture
def admin(client: TestClient):
    login_ip_limiter._hits.clear()
    login_user_limiter._hits.clear()
    if client.get("/api/status").json()["needs_setup"]:  # this file on its own
        client.post("/api/setup", json=ADMIN).raise_for_status()
    login(client, ADMIN)
    client.put("/api/admin/settings", json={"allow_local_urls": True})
    return client


@pytest.fixture
def guest(admin):
    """A normal user with a client of their own; removed afterwards."""
    from app.main import app

    uid = admin.post("/api/admin/users", json=GUEST).json()["id"]
    other = TestClient(app, headers={"X-Requested-With": "Tubesy"})
    login(other, GUEST)
    yield other, uid
    admin.delete(f"/api/admin/users/{uid}?delete_files=true")


def preset(client, name, **options):
    return client.post("/api/presets", json={"name": name, "options": {**OPTS, **options}}).json()["id"]


def load(client, url, preset_id):
    r = client.post("/api/downloads", json={"preset_id": preset_id, "items": [{"url": url, "title": "Clip"}]})
    d = wait_for(client, r.json()[0]["id"])
    assert d["status"] == "completed", d["error"]
    return d


def test_users_who_are_online_can_be_blocked_and_deleted(admin, guest):
    other, uid = guest
    with other.websocket_connect("/api/ws"):
        r = admin.patch(f"/api/admin/users/{uid}", json={"password": "neues-geheimnis-2"})
        assert r.status_code == 200
    assert other.get("/api/auth/me").status_code == 401  # signed out everywhere
    login(other, {**GUEST, "password": "neues-geheimnis-2"})
    with other.websocket_connect("/api/ws"):
        assert admin.patch(f"/api/admin/users/{uid}", json={"is_active": False}).status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    admin.patch(f"/api/admin/users/{uid}", json={"is_active": True})
    login(other, {**GUEST, "password": "neues-geheimnis-2"})
    with other.websocket_connect("/api/ws"):
        assert admin.delete(f"/api/admin/users/{uid}").status_code == 200


def test_blocked_users_download_nothing(admin, guest, media_url, monkeypatch):
    from app.services import subscriptions, ytdlp

    _, uid = guest
    admin.patch(f"/api/admin/users/{uid}", json={"is_active": False})
    with SessionLocal() as db:
        db.add(Subscription(user_id=uid, url="https://example.org/liste", title="Liste", interval_hours=1))
        d = Download(user_id=uid, url=media_url, title="wartet", options=OPTS, status="queued")
        db.add(d)
        db.commit()
        queued = d.id

    async def probe(url, max_items, timeout=120):
        raise AssertionError("a blocked user's subscription was checked")

    monkeypatch.setattr(ytdlp, "probe", probe)
    admin.portal.call(subscriptions.check_due)
    time.sleep(1.5)
    with SessionLocal() as db:
        assert db.get(Download, queued).status == "queued"
        assert db.query(Subscription).filter_by(user_id=uid).one().last_checked_at is None
    # Unblocked: the queue goes on by itself.
    admin.patch(f"/api/admin/users/{uid}", json={"is_active": True})
    for _ in range(60):
        with SessionLocal() as db:
            status = db.get(Download, queued).status
        if status == "completed":
            break
        time.sleep(0.5)
    assert status == "completed"


def test_the_same_video_again_gets_its_own_file(admin, media_url, downloads_dir):
    pid = preset(admin, "eins")
    a, b = load(admin, media_url, pid), load(admin, media_url, pid)
    assert a["filename"] != b["filename"] and b["filename"].endswith("(2).mp4")
    assert admin.delete(f"/api/downloads/{a['id']}").status_code == 200
    assert admin.get(f"/api/downloads/{b['id']}/file").status_code == 200
    assert not list(downloads_dir.rglob("*.part"))
    # The check says that the video is there already.
    assert admin.post("/api/probe", json={"url": media_url}).json()["known"] is True
    admin.delete(f"/api/downloads/{b['id']}")


def test_files_that_stay_count_towards_the_quota(admin, guest, media_url):
    other, uid = guest
    d = load(other, media_url, other.get("/api/presets").json()["items"][0]["id"])
    used = other.get("/api/account").json()["used_bytes"]
    assert used == d["file_size"] > 0
    other.delete(f"/api/downloads/{d['id']}?delete_file=false")
    account = other.get("/api/account").json()
    assert account["used_bytes"] == used and account["kept_bytes"] == used
    # The user can get rid of them.
    assert other.delete("/api/account/kept-files").json() == {"removed": 1, "bytes": used}
    assert other.get("/api/account").json()["used_bytes"] == 0
    with SessionLocal() as db:
        assert db.query(KeptFile).filter_by(user_id=uid).count() == 0


def test_canceling_also_stops_the_programs_yt_dlp_started(tmp_path):
    """yt-dlp hands live streams to ffmpeg, which kept running and kept the slot."""
    from app.services.proc import GROUP, kill_tree

    beat = tmp_path / "beat"
    child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x'); time.sleep(0.1)"
    parent = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}]).wait()"

    async def run():
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", parent, stdout=subprocess.PIPE, **GROUP)
        while not beat.exists():
            await asyncio.sleep(0.1)
        kill_tree(proc)
        await asyncio.wait_for(proc.stdout.read(), 10)  # ends only when the child is gone, too
        size = beat.stat().st_size
        await asyncio.sleep(0.6)
        return size, beat.stat().st_size

    before, after = asyncio.run(run())
    assert before == after


def test_zip_goes_on_after_a_missing_file(tmp_path):
    from app.routers.downloads import _zip_stream

    a, c = tmp_path / "a.mp4", tmp_path / "c.mp4"
    a.write_bytes(b"a" * 10)
    c.write_bytes(b"c" * 10)
    data = b"".join(_zip_stream([(a, "a.mp4"), (tmp_path / "weg.mp4", "weg.mp4"), (c, "c.mp4")]))
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.namelist() == ["a.mp4", "c.mp4", "FEHLENDE-DATEIEN.txt"]
    assert z.read("FEHLENDE-DATEIEN.txt").decode() == "weg.mp4\n"


def test_errors_of_hidden_videos_do_not_tell_what_it_is(admin):
    from app.services.downloads import serialize

    d = Download(user_id=1, url="https://youtu.be/GEHEIM", video_id="GEHEIM", options={}, status="failed", hidden=True,
                 error="[youtube] GEHEIM: Video unavailable")
    assert "GEHEIM" not in str(serialize(d)) and "GEHEIM" in serialize(d, reveal=True)["error"]


def test_failed_downloads_are_tried_again_when_it_makes_sense(admin):
    from app.services import retry, scheduler

    now = datetime.now(timezone.utc)

    def after(error, attempts=0, age=timedelta()):
        d = Download(url="u", options={}, status="failed", error=error, attempts=attempts, created_at=now - age)
        retry.schedule(d, now)
        return d.retry_at and d.retry_at - now

    assert after("Unable to download webpage: Connection reset") == timedelta(minutes=5)
    assert after("HTTP Error 429: Too Many Requests", attempts=1) == timedelta(minutes=30)
    assert after("HTTP Error 500", attempts=5) is None
    assert after("[youtube] x: Private video. Sign in") is None
    assert after("Unsupported URL: https://example.org") is None
    assert after("[youtube] x: Premieres in 3 days", attempts=5) == timedelta(hours=3)
    assert after("[youtube] x: Premieres in 3 days", age=timedelta(days=30)) is None

    with SessionLocal() as db:
        uid = db.query(User).filter_by(username=ADMIN["username"]).one().id
        d = Download(user_id=uid, url="http://127.0.0.1:9/x.mp4", title="kaputt", options=OPTS, status="failed",
                     error="Connection reset", attempts=1, retry_at=now - timedelta(seconds=1))
        db.add(d)
        db.commit()
        did = d.id
    assert admin.portal.call(scheduler.retry_due) == 1
    d = wait_for(admin, did, ("failed",))
    assert d["retry_at"] is not None  # failed again: next try is planned
    admin.delete(f"/api/downloads/{did}")


def test_protected_videos_survive_every_clean_up(admin, media_url, monkeypatch):
    from app.services import cleanup

    d = load(admin, media_url, preset(admin, "schutz"))
    assert admin.patch(f"/api/downloads/{d['id']}", json={"protected": True}).json()["protected"] is True
    assert admin.get(f"/api/downloads/{d['id']}").json()["hidden"] is False  # only what was sent changes
    admin.put("/api/admin/settings", json={"cleanup_min_free_gb": 1})
    monkeypatch.setattr(cleanup.shutil, "disk_usage", lambda _p: type("U", (), {"free": 0})())
    admin.portal.call(cleanup.run_rules)
    admin.put("/api/admin/settings", json={"clear_cleanup_min_free": True})
    admin.post("/api/downloads/cleanup", json={"scope": "all", "dry_run": False})
    assert admin.get(f"/api/downloads/{d['id']}/file").status_code == 200
    admin.delete(f"/api/downloads/{d['id']}")


COOKIES = "# Netscape HTTP Cookie File\n.example.org\tTRUE\t/\tTRUE\t2000000000\tsid\tgeheimer-wert\n"


def test_own_cookies(admin, guest):
    other, _ = guest
    assert other.put("/api/account/cookies", json={"text": "kein cookie"}).status_code == 422
    r = other.put("/api/account/cookies", json={"text": COOKIES.split("\n", 1)[1]})
    assert r.status_code == 200 and r.json()["domains"] == ["example.org"]
    assert "geheimer-wert" not in other.get("/api/account/cookies").text + other.get("/api/account").text
    from app.services import cookies

    with cookies.temporary(COOKIES) as path:
        assert path.read_text().startswith("# Netscape")
    assert not path.exists()
    assert cookies.parse(COOKIES)[0]["name"] == "sid"
    assert other.delete("/api/account/cookies").json()["set"] is False


def test_manifests_are_recognized_by_content():
    from app.services import browser

    master = browser.read_manifest("https://a.example/x", "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n720/i.txt\n")
    child = browser.read_manifest("https://a.example/720/i.txt", "#EXTM3U\n#EXTINF:6.0,\na\n#EXTINF:4.5,\nb\n#EXT-X-ENDLIST\n")
    advert = browser.Media("https://ads.example/ad.mp4", "file", 900_000)
    assert master.kind == "master" and child.duration == 10.5
    media = browser.best({m.url: m for m in (advert, child, master)})
    # The master stands for its streams and takes over their length.
    assert [m.url for m in media] == [master.url, advert.url] and media[0].duration == 10.5
    dash = browser.read_manifest("https://a.example/m", '<?xml version="1.0"?><MPD mediaPresentationDuration="PT1H2M3.5S">')
    assert dash.duration == 3723.5
    drm = browser.read_manifest("https://a.example/d", '<MPD><ContentProtection schemeIdUri="urn:uuid:EDEF8BA9-79D6-4ACE-A3C8-27DCD51D21ED"/>')
    assert drm.drm and browser.best({drm.url: drm}) == []
    assert browser.read_manifest("https://a.example/t", "just text") is None


def test_redirects_to_local_addresses_are_refused(monkeypatch):
    from app.services import sniffer

    monkeypatch.setattr(sniffer, "_fetch_once", lambda url, *_: ("http://192.168.1.1/", "") if "example" in url else (None, "<title>Router</title>"))
    with pytest.raises(sniffer.Blocked):
        sniffer.sniff("https://example.org/", blocked=lambda url: "192.168." in url)


def test_broken_connections_are_tried_again():
    from app.services.downloads import pause_before_next_try as pause
    for text in ("curl: (6) Could not resolve host: cdn.example", "curl: (35) Recv failure: Connection was reset", "Read timed out"):
        tail = [f"ERROR: [generic] x: Unable to download webpage: {text}"]
        assert [pause(tail, n) for n in range(1, 5)] == [2, 5, 10, None]
    assert [pause(["ERROR: HTTP Error 403: Forbidden"], n) for n in (1, 2)] == [0, None]
    assert pause(["ERROR: HTTP Error 404: Not Found"], 1) is None
    assert pause(["[debug] Connection: keep-alive", "ERROR: Unsupported URL"], 1) is None
