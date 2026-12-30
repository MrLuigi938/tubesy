"""The server must not stand still when many tabs ask at once."""
import threading


def test_many_requests_at_once_do_not_wait_for_connections():
    """With a pool of 15 connections all worker threads waited for one, and the whole server hung."""
    from sqlalchemy import text

    from app import config
    from app.database import SessionLocal

    config.ensure_dirs()
    ready, done, failed = threading.Barrier(60, timeout=20), threading.Event(), []

    def hold():
        try:
            with SessionLocal() as db:
                db.execute(text("select 1"))
                ready.wait()  # all 60 hold a connection at the same time
                done.wait(20)
        except Exception as exc:  # noqa: BLE001
            failed.append(exc)

    threads = [threading.Thread(target=hold) for _ in range(59)]
    for t in threads:
        t.start()
    try:
        ready.wait()
    finally:
        done.set()
        for t in threads:
            t.join()
    assert not failed


def test_interface_is_compressed_but_nothing_else(tmp_path, monkeypatch):
    import gzip

    from fastapi.testclient import TestClient

    from app import config
    from app.main import app

    (tmp_path / "_app" / "immutable").mkdir(parents=True)
    (tmp_path / "index.html").write_text("<!doctype html>" + "<p>Tubesy</p>" * 200, encoding="utf-8")
    script = "console.log('Tubesy');\n" * 200
    (tmp_path / "_app" / "immutable" / "a.js").write_bytes(script.encode())
    (tmp_path / "icon.png").write_bytes(b"\x89PNG" + bytes(5000))
    monkeypatch.setattr(config, "FRONTEND_DIR", tmp_path)
    client = TestClient(app)  # without "with": the background services are not needed here

    with client.stream("GET", "/_app/immutable/a.js", headers={"Accept-Encoding": "gzip"}) as r:
        raw = b"".join(r.iter_raw())
    assert r.headers["content-encoding"] == "gzip" and gzip.decompress(raw) == script.encode()
    assert "immutable" in r.headers["cache-control"] and r.headers["vary"] == "Accept-Encoding"
    assert r.headers["content-type"].startswith("text/javascript") and r.headers["x-content-type-options"] == "nosniff"

    plain = client.get("/_app/immutable/a.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == script
    assert client.get("/library", headers={"Accept-Encoding": "gzip"}).headers["content-encoding"] == "gzip"
    assert "content-encoding" not in client.get("/icon.png", headers={"Accept-Encoding": "gzip"}).headers
    assert "content-encoding" not in client.get("/api/health", headers={"Accept-Encoding": "gzip"}).headers


def test_day_of_an_episode_without_a_date_is_the_local_one():
    from datetime import datetime, timedelta, timezone

    from app.models import Download
    from app.services.folders import _day

    for hours in (0, 6, 12, 18):  # one of them lies on another day in UTC, wherever this runs
        local = datetime(2026, 12, 31, 0, 30).astimezone() + timedelta(hours=hours)
        stored = local.astimezone(timezone.utc).replace(tzinfo=None)  # SQLite forgets the time zone
        assert _day(Download(finished_at=stored)) == local.date()
    assert str(_day(Download(upload_date="20260102", finished_at=stored))) == "2026-01-02"
