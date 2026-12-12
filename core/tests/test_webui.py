"""WebUI hosting: shell serving, sessions, and the auth bypass boundaries.

WebUI 托管：外壳提供、会话与认证边界。
"""

from __future__ import annotations

import pytest

from xijian_api import webui


@pytest.fixture(autouse=True)
def _fresh_sessions():
    webui.reset_for_testing()
    yield
    webui.reset_for_testing()


def test_index_serves_shell_and_issues_session(client):
    response = client.get("/", headers={"Accept": "text/html"})
    assert response.status_code == 200
    assert "text/html" in response.content_type
    assert "隙间" in response.get_data(as_text=True)
    cookies = response.headers.getlist("Set-Cookie")
    assert any(webui.SESSION_COOKIE in item for item in cookies)
    assert any("HttpOnly" in item for item in cookies)


def test_assets_are_served_without_credentials(client):
    response = client.get("/assets/app.css")
    assert response.status_code == 200
    assert "css" in response.content_type
    assert "--accent" in response.get_data(as_text=True)


def test_help_page_is_served_without_credentials(client):
    response = client.get("/help.html")
    assert response.status_code == 200
    assert "text/html" in response.headers["Content-Type"]
    assert "隙间使用文档" in response.get_data(as_text=True)


def test_asset_traversal_is_blocked(client):
    for path in ("/assets/../xijian_api/auth.py", "/assets/../../setup.py"):
        response = client.get(path)
        assert response.status_code in {400, 404}


def test_api_requires_credential_without_session(client):
    response = client.get("/v1/xijian/characters")
    assert response.status_code == 401


def test_session_cookie_grants_api_access(client):
    assert client.get("/", headers={"Accept": "text/html"}).status_code == 200
    response = client.get("/v1/xijian/characters")
    assert response.status_code == 200


def test_ping_reports_version_and_port(client):
    client.get("/", headers={"Accept": "text/html"})
    response = client.get("/v1/xijian/web/ping")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["loopback"] is True
    assert payload["version"]


def test_cross_origin_write_is_rejected(client):
    client.get("/", headers={"Accept": "text/html"})
    response = client.post(
        "/v1/xijian/sessions",
        json={"title": "cross-origin"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 401


def test_same_origin_write_is_allowed(client):
    client.get("/", headers={"Accept": "text/html"})
    response = client.post(
        "/v1/xijian/sessions",
        json={"title": "same-origin"},
        headers={"Origin": "http://localhost"},
    )
    assert response.status_code in {200, 201}


def test_open_web_uses_discovery_port(tmp_path, monkeypatch):
    """:func:`app._open_web` 读 discovery 文件并把浏览器指到实际端口。"""
    import json

    from xijian_api import app as app_module

    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "tmp").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp" / "xijian_core.json").write_text(
        json.dumps({"port": 18999, "auth_token": "x"}), encoding="utf-8"
    )

    opened = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda cmd, check=False: opened.append(cmd) or type("R", (), {"returncode": 0})(),
    )
    assert app_module._open_web() == 0
    assert opened and opened[0][0] == "open"
    assert opened[0][1] == "http://127.0.0.1:18999/"


def test_open_web_reports_missing_core(tmp_path, monkeypatch):
    """没有 discovery 文件时不崩，返回非零并说明。"""
    from xijian_api import app as app_module

    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path / "data"))
    assert app_module._open_web() == 1


def test_stale_cookie_does_not_grant_access(client):
    client.set_cookie(webui.SESSION_COOKIE, "not-a-real-session")
    response = client.get("/v1/xijian/characters")
    assert response.status_code == 401
