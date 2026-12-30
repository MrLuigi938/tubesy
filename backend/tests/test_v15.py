"""Encrypted secrets, media server, parts and formats, backup and restore."""
import http.server
import subprocess
import threading

import pytest

from test_flow import ADMIN, login
from test_v13 import admin, guest, load, preset  # noqa: F401 (fixtures)

COOKIES = "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tTRUE\t0\tsid\tgeheimer-wert\n"


def raw(sql):
    from app.database import engine
    with engine.connect() as conn:
        return conn.exec_driver_sql(sql).fetchall()


def test_secrets_are_encrypted_in_the_database(admin):
    admin.put("/api/account/cookies", json={"text": COOKIES}).raise_for_status()
    try:
        stored = raw("SELECT cookies FROM users WHERE cookies IS NOT NULL")[0][0]
        assert stored.startswith("enc1:") and "geheimer-wert" not in stored
        assert admin.get("/api/account/cookies").json()["domains"] == ["example.com"]
        # an older version stored them as plain text
        from app.database import engine
        from app.services.crypt import encrypt_existing
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE users SET cookies = ? WHERE cookies IS NOT NULL", (COOKIES,))
        assert admin.get("/api/account/cookies").json()["set"]
        encrypt_existing(engine)
        assert raw("SELECT cookies FROM users WHERE cookies IS NOT NULL")[0][0].startswith("enc1:")
        assert admin.get("/api/account/cookies").json()["domains"] == ["example.com"]
    finally:
        admin.delete("/api/account/cookies")


def test_media_server_looks_for_new_videos(admin, guest, media_url, monkeypatch):
    from app.services import mediaserver
    calls = []

    class Server(http.server.BaseHTTPRequestHandler):
        def answer(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            calls.append((self.command, self.path, self.headers.get("Authorization") or "", self.headers.get("X-Plex-Token")))
            self.send_response(204 if "richtig" in str(calls[-1]) else 401)
            self.end_headers()

        do_GET = do_POST = answer

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    put = lambda **b: admin.put("/api/admin/media-server", json=b)  # noqa: E731
    try:
        assert put(kind="jellyfin", url=url).status_code == 422
        put(kind="jellyfin", url=url, token="falsch").raise_for_status()
        assert admin.post("/api/admin/media-server/test").status_code == 422
        out = put(kind="jellyfin", url=url, token="richtig").json()
        assert out == {"kind": "jellyfin", "url": url, "token_set": True}
        assert "media_server" not in admin.get("/api/admin/settings").json()
        assert put(kind="jellyfin", url=url).json()["token_set"]  # kept
        assert put(kind="jellyfin", url="http://127.0.0.1:1").status_code == 422  # not for another address
        assert guest[0].get("/api/admin/media-server").status_code == 403
        monkeypatch.setattr(mediaserver, "DELAY", 0.1)
        calls.clear()
        load(admin, media_url, preset(admin, "server"))
        import time
        end = time.monotonic() + 5
        while not calls and time.monotonic() < end:
            time.sleep(0.1)
        assert calls[0][:2] == ("POST", "/Library/Refresh") and 'Token="richtig"' in calls[0][2]
        put(kind="plex", url=url, token="richtig").raise_for_status()
        assert admin.post("/api/admin/media-server/test").status_code == 200
        assert calls[-1][1] == "/library/sections/all/refresh" and calls[-1][3] == "richtig"
    finally:
        put(kind="")
        server.shutdown()


def test_only_a_part_of_a_video(admin, media_url):
    pid = preset(admin, "teil")
    item = {"url": media_url, "title": "Clip"}
    post = lambda **b: admin.post("/api/downloads", json={"preset_id": pid, "items": [item], **b})  # noqa: E731
    assert post(start=2, end=1).status_code == 422
    assert post(format_id="137 --exec x").status_code == 422
    assert admin.post("/api/downloads", json={"preset_id": pid, "items": [item, item], "start": 1}).status_code == 400
    from app.database import SessionLocal
    from app.models import Download
    from app.services.downloads import resolve_file
    from test_flow import wait_for
    r = post(start=0.5, end=1.5, format_id="gibt-es-nicht")
    d = wait_for(admin, r.json()[0]["id"])
    assert d["status"] == "completed", d["error"]
    with SessionLocal() as db:
        path = resolve_file(db.get(Download, d["id"]))
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    assert 0.8 <= float(out.stdout) <= 1.3
    assert d["duration"] == 1 and "(00m" in path.name


def test_formats_are_listed_once():
    from app.services.ytdlp import _formats
    found = _formats({"formats": [
        {"format_id": "sb0", "vcodec": "none"}, {"format_id": "140", "vcodec": "none", "acodec": "mp4a"},
        {"format_id": "270", "vcodec": "avc1.64", "height": 1080, "fps": 30, "protocol": "m3u8_native"},
        {"format_id": "137", "vcodec": "avc1.64", "height": 1080, "fps": 30, "protocol": "https", "filesize": 5},
        {"format_id": "313", "vcodec": "vp9", "height": 2160, "fps": 30, "protocol": "https"},
    ]})
    assert [f["id"] for f in found] == ["313", "137"]


def test_series_layout(tmp_path):
    import xml.etree.ElementTree as ET

    from app.services.sidecars import write_nfo
    write_nfo(tmp_path / "Kanal - S2026E0529 - Titel [x].mp4", "Titel", {"channel": "Kanal", "upload_date": "20260529"})
    root = ET.parse(tmp_path / "Kanal - S2026E0529 - Titel [x].nfo").getroot()
    assert root.tag == "episodedetails"
    assert [root.findtext(t) for t in ("showtitle", "season", "episode", "aired")] == ["Kanal", "2026", "529", "2026-05-29"]


def test_backup_and_restore(admin, guest):
    other, uid = guest
    assert other.get("/api/admin/backup").status_code == 403
    admin.put("/api/account/cookies", json={"text": COOKIES}).raise_for_status()
    admin.put("/api/admin/settings", json={"max_playlist_items": 321}).raise_for_status()
    saved = admin.get("/api/admin/backup")
    assert saved.status_code == 200 and saved.content[:2] == b"PK"

    bad = admin.post("/api/admin/restore", content=b"kein zip")
    assert bad.status_code == 422
    assert admin.get("/api/admin/settings").json()["max_playlist_items"] == 321  # nothing happened

    from cryptography.fernet import Fernet

    from app import config
    from app.services import crypt
    admin.put("/api/admin/settings", json={"max_playlist_items": 500}).raise_for_status()
    admin.delete("/api/account/cookies")
    crypt.write_key(Fernet.generate_key())  # like another instance
    admin.post("/api/admin/restore", content=saved.content).raise_for_status()
    assert admin.get("/api/auth/me").status_code == 401  # everybody is signed out
    login(admin, ADMIN)
    assert admin.get("/api/admin/settings").json()["max_playlist_items"] == 321
    assert admin.get("/api/account/cookies").json()["domains"] == ["example.com"]  # still opens
    assert not [p for p in config.CONFIG_DIR.iterdir() if p.name.startswith(("backup-", "restore-"))]
    admin.delete("/api/account/cookies")
    admin.put("/api/admin/settings", json={"max_playlist_items": 500})
