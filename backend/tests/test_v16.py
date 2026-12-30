"""Media folders (filing like Sonarr and Radarr) and playlists that grow at the end."""
import time
import xml.etree.ElementTree as ET

import pytest

from test_flow import wait_for
from test_v13 import admin, guest, load, preset  # noqa: F401 (fixtures)
from test_v14 import entry


@pytest.fixture
def media(admin, tmp_path):
    out = {}
    for kind in ("series", "movies", "videos"):
        (tmp_path / kind).mkdir()
        r = admin.post("/api/admin/folders", json={"name": kind, "kind": kind, "path": str(tmp_path / kind)})
        assert r.status_code == 200, r.text
        out[kind] = r.json()["id"]
    yield tmp_path, out
    for id_ in out.values():
        assert admin.delete(f"/api/admin/folders/{id_}").status_code == 200


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def send(client, pid, url, folder_id, **item):
    body = {k: item.pop(k) for k in ("series", "playlist_title") if k in item}
    r = client.post("/api/downloads", json={"preset_id": pid, "folder_id": folder_id, "items": [{"url": url, "title": "Clip", **item}], **body})
    assert r.status_code == 200, r.text
    d = wait_for(client, r.json()[0]["id"])
    assert d["status"] == "completed", d["error"]
    return d


def test_downloads_are_filed_like_sonarr_does(admin, media, media_url):
    root, ids = media
    pid = preset(admin, "ablage")
    a = send(admin, pid, media_url, ids["series"], uploader="Kanal", video_id="aaa")
    b = send(admin, pid, media_url, ids["series"], uploader="Kanal", video_id="bbb")  # same day
    now = time.gmtime()  # yt-dlp reads the date from the file's Last-Modified header, which is UTC
    year, day = time.strftime("%Y", now), int(time.strftime("%m%d", now))
    names = [f for f in files(root / "series") if f.endswith(".mp4")]
    assert names == sorted([f"Kanal/Season {year}/Kanal - S{year}E{day:03d} - Clip [aaa].mp4", f"Kanal/Season {year}/Kanal - S{year}E{day}2 - Clip [bbb].mp4"])
    nfo = ET.parse(root / "series" / names[0].replace(".mp4", ".nfo")).getroot()
    assert nfo.tag == "episodedetails" and nfo.findtext("showtitle") == "Kanal"
    assert ET.parse(root / "series/Kanal/tvshow.nfo").getroot().findtext("title") == "Kanal"
    c = send(admin, pid, media_url, ids["series"], playlist_title="Kurs", index=7, video_id="ccc", series="Mein Kurs")
    assert "Mein Kurs/Season 01/Mein Kurs - S01E007 - Clip [ccc].mp4" in files(root / "series")
    m = send(admin, pid, media_url, ids["movies"], video_id="ddd")
    assert f"Clip ({year})/Clip ({year}).mp4" in files(root / "movies")
    assert admin.get(f"/api/downloads/{m['id']}/file").status_code == 200  # still plays from there
    assert m["folder_name"] == "movies"
    for d in (a, b, c, m):
        admin.delete(f"/api/downloads/{d['id']}?delete_file=true")
    assert not files(root) and not list((root / "series").iterdir())


def test_moving_from_the_library_and_back(admin, guest, media, media_url, downloads_dir):
    root, ids = media
    d = load(admin, media_url, preset(admin, "umzug", media_server=True))
    before = files(downloads_dir / "admin") if (downloads_dir / "admin").is_dir() else files(downloads_dir)

    def move(folder_id, **more):
        assert admin.post("/api/downloads/move", json={"ids": [d["id"]], "folder_id": folder_id, **more}).json() == {"moving": 1}
        end = time.monotonic() + 10
        while time.monotonic() < end:
            now = next(x for x in admin.get("/api/downloads").json()["items"] if x["id"] == d["id"])
            if now["folder_id"] == folder_id:
                return now
            time.sleep(0.1)
        raise AssertionError("not moved")

    move(ids["series"], series="Von Hand")
    assert [f for f in files(root / "series") if f.endswith(".mp4")][0].startswith("Von Hand/Season ")
    assert admin.get(f"/api/downloads/{d['id']}/file").status_code == 200
    move(None)
    assert not files(root)
    assert len(files(downloads_dir)) and admin.get(f"/api/downloads/{d['id']}/file").status_code == 200
    # Only folders that were opened to users.
    other, _ = guest
    assert other.get("/api/folders").json() == []
    assert other.post("/api/downloads/move", json={"ids": [1], "folder_id": ids["series"]}).status_code == 404
    assert other.get("/api/admin/folders").status_code == 403
    admin.delete(f"/api/downloads/{d['id']}?delete_file=true")
    assert before


def test_clean_up_leaves_media_folders_alone(admin, media, media_url):
    import asyncio
    from datetime import datetime, timedelta, timezone

    from app.database import SessionLocal
    from app.models import Download, User
    from app.services import cleanup
    root, ids = media
    d = send(admin, preset(admin, "bleibt"), media_url, ids["videos"], uploader="Kanal", video_id="eee")
    with SessionLocal() as db:
        db.get(Download, d["id"]).finished_at = datetime.now(timezone.utc) - timedelta(days=99)
        db.query(User).filter_by(username="admin").update({"cleanup_days": 1})
        db.commit()
    try:
        asyncio.run(cleanup.run_rules())
        assert files(root / "videos") and admin.get(f"/api/downloads/{d['id']}/file").status_code == 200
    finally:
        with SessionLocal() as db:
            db.query(User).filter_by(username="admin").update({"cleanup_days": None})
            db.commit()
        admin.delete(f"/api/downloads/{d['id']}?delete_file=true")


def test_folders_are_checked(admin, downloads_dir, tmp_path):
    add = lambda path: admin.post("/api/admin/folders", json={"name": "x", "kind": "videos", "path": str(path)})  # noqa: E731
    for bad in ("serien", tmp_path / "fehlt", downloads_dir, downloads_dir.parent):
        assert add(bad).status_code == 422, bad


def test_playlists_are_read_to_the_end(admin, monkeypatch):
    from app.database import SessionLocal
    from app.models import Subscription
    from app.services import subscriptions, ytdlp
    listing = [entry(n, f"Teil {n}") for n in range(1, 61)]

    async def probe(url, max_items, timeout=120, cookies=None):
        return {"type": "playlist", "title": "Kurs", "url": url, "thumbnail": None, "entries": listing[:max_items], "count": len(listing)}

    monkeypatch.setattr(ytdlp, "probe", probe)
    monkeypatch.setattr(subscriptions.manager, "wake", lambda: None)
    url = "https://www.youtube.com/playlist?list=PLtest"
    sub = admin.post("/api/subscriptions", json={"url": url, "backfill": 2}).json()
    try:
        assert sub["queued"] == 2 and sub["playlist"]
        titles = [d["title"] for d in admin.get("/api/downloads?limit=500").json()["items"] if d["subscription_id"] == sub["id"]]
        assert sorted(titles) == ["Teil 59", "Teil 60"]  # the newest are at the end
        listing.append(entry(61, "Teil 61"))
        assert admin.post(f"/api/subscriptions/{sub['id']}/check").json()["queued"] == 1
        # A subscription of an older version must not suddenly load everything past entry 50.
        with SessionLocal() as db:
            s = db.get(Subscription, sub["id"])
            s.whole_list = False
            db.execute(subscriptions.SubscriptionSeen.__table__.delete().where(subscriptions.SubscriptionSeen.key.in_([f"v{n}" for n in range(51, 62)])))
            db.commit()
        assert admin.post(f"/api/subscriptions/{sub['id']}/check").json()["queued"] == 0
        listing.append(entry(62, "Teil 62"))
        assert admin.post(f"/api/subscriptions/{sub['id']}/check").json()["queued"] == 1
    finally:
        ids = [d["id"] for d in admin.get("/api/downloads?limit=500").json()["items"] if d["subscription_id"] == sub["id"]]
        for id_ in ids:
            admin.post(f"/api/downloads/{id_}/cancel")
        admin.post("/api/downloads/batch", json={"ids": ids, "action": "delete"})
        admin.delete(f"/api/subscriptions/{sub['id']}")


def test_times_carry_their_time_zone(admin, media_url):
    d = load(admin, media_url, preset(admin, "zeit"))
    d = next(x for x in admin.get("/api/downloads").json()["items"] if x["id"] == d["id"])
    times = [d["created_at"], d["started_at"], d["finished_at"], admin.get("/api/auth/me").json()["last_login_at"]]
    times += [s["last_seen_at"] for s in admin.get("/api/account/sessions").json()]
    assert all(t.endswith("+00:00") for t in times), times


def test_new_subscription_does_not_inherit_videos(admin, monkeypatch):
    from app.services import subscriptions, ytdlp

    async def probe(url, max_items, timeout=120, cookies=None):
        return {"type": "playlist", "title": "Kanal", "url": url, "thumbnail": None, "entries": [entry(901, "Erbe")], "count": 1}

    monkeypatch.setattr(ytdlp, "probe", probe)
    monkeypatch.setattr(subscriptions.manager, "wake", lambda: None)
    first = admin.post("/api/subscriptions", json={"url": "https://videos.example/a", "backfill": 1}).json()
    admin.delete(f"/api/subscriptions/{first['id']}")
    second = admin.post("/api/subscriptions", json={"url": "https://videos.example/b"}).json()
    assert second["id"] == first["id"]  # SQLite reuses the number
    mine = [d for d in admin.get("/api/downloads?limit=500").json()["items"] if d["subscription_id"] == second["id"]]
    assert first["queued"] == 1 and not mine
    admin.delete(f"/api/subscriptions/{second['id']}")
    left = [d["id"] for d in admin.get("/api/downloads?limit=500").json()["items"] if d["title"] == "Erbe"]
    for id_ in left:
        admin.post(f"/api/downloads/{id_}/cancel")
    admin.post("/api/downloads/batch", json={"ids": left, "action": "delete"})
