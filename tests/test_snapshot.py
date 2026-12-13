from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fp import snapshot


def _db(path: Path, value: int) -> None:
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS t (v INTEGER)")
    con.execute("INSERT INTO t (v) VALUES (?)", (value,))
    con.commit()
    con.close()


def _values(path: Path) -> list:
    con = sqlite3.connect(str(path))
    try:
        return [r[0] for r in con.execute("SELECT v FROM t ORDER BY v")]
    finally:
        con.close()


def test_only_home_network_may_download():
    for ok in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.3.4", "::1", "fe80::1", "testclient"):
        assert snapshot.is_local_client(ok), ok
    for bad in ("8.8.8.8", "1.1.1.1", None, "example.com"):
        assert not snapshot.is_local_client(bad), bad


def test_base_url():
    assert snapshot.base_url("192.168.1.50") == "http://192.168.1.50:8000"
    assert snapshot.base_url("192.168.1.50:9000") == "http://192.168.1.50:9000"
    assert snapshot.base_url("http://pc.local:8000/") == "http://pc.local:8000"


def test_snapshot_includes_uncheckpointed_writes(tmp_path):
    src = tmp_path / "live.db"
    _db(src, 1)
    keep_open = sqlite3.connect(str(src))  # an open connection keeps the WAL un-checkpointed
    keep_open.execute("INSERT INTO t (v) VALUES (2)")
    keep_open.commit()
    snap = snapshot.make_snapshot(src)
    try:
        assert _values(snap) == [1, 2]
    finally:
        keep_open.close()
        snap.unlink()


class _FakeResp:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]


def test_endpoint_and_download_replace_local_databases(tmp_path, monkeypatch):
    from fp import db, nba_db
    from fp.api import app as app_mod

    server = tmp_path / "pc"
    server.mkdir()
    _db(server / "fp.db", 7)
    _db(server / "nba.db", 8)
    monkeypatch.setattr(db, "DB_PATH", server / "fp.db")
    monkeypatch.setattr(nba_db, "DB_PATH", server / "nba.db")
    client = TestClient(app_mod.app)

    def fake_get(url, params=None, **kw):
        r = client.get("/api/snapshot", params=params)
        assert r.status_code == 200
        return _FakeResp(r.content)

    monkeypatch.setattr(snapshot.requests, "get", fake_get)
    mac = tmp_path / "mac"
    mac.mkdir()
    _db(mac / "fp.db", 1)
    msgs = snapshot.download("192.168.1.50", targets={"nfl": mac / "fp.db", "nba": mac / "nba.db"})
    assert len(msgs) == 2
    assert _values(mac / "fp.db") == [7]
    assert _values(mac / "nba.db") == [8]
    assert _values(mac / "backups" / "fp.db.before-pull") == [1]
    assert client.get("/api/snapshot", params={"sport": "mlb"}).status_code == 400


def test_failed_download_replaces_nothing(tmp_path, monkeypatch):
    mac = tmp_path / "mac"
    mac.mkdir()
    _db(mac / "fp.db", 1)
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append(params["sport"])
        if params["sport"] == "nba":
            raise ConnectionError("PC is off")
        return _FakeResp((mac / "fp.db").read_bytes())

    monkeypatch.setattr(snapshot.requests, "get", fake_get)
    with pytest.raises(ConnectionError):
        snapshot.download("192.168.1.50", targets={"nfl": mac / "fp.db", "nba": mac / "nba.db"})
    assert calls == ["nfl", "nba"]
    assert _values(mac / "fp.db") == [1]
    assert not list(mac.glob("*.download"))
