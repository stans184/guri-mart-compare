"""빌드된 웹 앱(frontend/dist) 서빙 테스트. 실제 dist 대신 임시 폴더를 쓴다."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api


@pytest.fixture
def dist(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "icons").mkdir()
    (d / "index.html").write_text("<!doctype html><title>app</title>", encoding="utf-8")
    (d / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (d / "manifest.webmanifest").write_text('{"name": "app"}', encoding="utf-8")
    (d / "icons" / "icon-192.png").write_bytes(b"\x89PNG")
    (tmp_path / "secret.txt").write_text("do not serve", encoding="utf-8")
    return d


@pytest.fixture
def app_client(dist):
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    assert api.mount_frontend(app, dist) is True
    return TestClient(app)


def test_spa_routes_return_index_without_cache(app_client):
    for path in ("/", "/some/client/route"):
        r = app_client.get(path)
        assert r.status_code == 200 and "<title>app</title>" in r.text
        assert r.headers["cache-control"] == "no-cache"


def test_static_files_and_manifest_mime(app_client):
    assert app_client.get("/assets/index-abc123.js").text == "console.log(1)"
    m = app_client.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    assert app_client.get("/icons/icon-192.png").content == b"\x89PNG"


def test_api_routes_win_and_unknown_api_is_json_404(app_client):
    assert app_client.get("/api/ping").json() == {"ok": True}
    r = app_client.get("/api/does-not-exist")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_path_traversal_does_not_escape_dist(app_client):
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/icons/../../secret.txt"):
        r = app_client.get(path)
        assert "do not serve" not in r.text


def test_missing_dist_serves_api_only(tmp_path):
    app = FastAPI()
    assert api.mount_frontend(app, tmp_path / "nope") is False
    assert TestClient(app).get("/").status_code == 404


def test_missing_asset_is_not_cached_long():
    """없는 /assets/ 파일(404)에 1년 캐시를 붙이면 배포 후에도 계속 404가 남는다."""
    r = TestClient(api.app).get("/assets/not-there.js")
    assert r.status_code == 404
    assert "immutable" not in r.headers.get("cache-control", "")
