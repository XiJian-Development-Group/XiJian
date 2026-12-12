"""浏览器实时连接（票据）与 Core→Agent 通知的回归测试。"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xijian_api import agent_client, auth, webui


@pytest.fixture(autouse=True)
def _reset():
    auth.reset_ws_tickets_for_testing()
    yield
    auth.reset_ws_tickets_for_testing()


# ---------------------------------------------------------------------------
# 票据
# ---------------------------------------------------------------------------


def test_ticket_is_single_use():
    ticket = auth.issue_ws_ticket()
    assert auth.verify_ws_ticket(ticket) is True
    assert auth.verify_ws_ticket(ticket) is False


def test_empty_ticket_rejected():
    assert auth.verify_ws_ticket("") is False


def test_ws_ticket_route_requires_auth(client):
    assert client.post("/v1/xijian/ws-ticket").status_code == 401


def test_ws_ticket_route_issues_ticket(client):
    client.get("/", headers={"Accept": "text/html"})
    response = client.post("/v1/xijian/ws-ticket")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["expires_in"] == 60
    assert auth.verify_ws_ticket(payload["ticket"]) is True


# ---------------------------------------------------------------------------
# Agent 客户端
# ---------------------------------------------------------------------------


class _FakeAgent(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *args):  # noqa: D401 - 静音
        return

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        _FakeAgent.seen.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "payload": payload,
            }
        )
        body = json.dumps({"queued": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def fake_agent(tmp_path, monkeypatch):
    _FakeAgent.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeAgent)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path / "data"))
    tmp = tmp_path / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "xijian_agent.json").write_text(
        json.dumps({"pid": os.getpid(), "port": server.server_address[1], "version": "test"}),
        encoding="utf-8",
    )
    yield server
    server.shutdown()
    server.server_close()


def test_notify_reaches_agent_with_bearer(fake_agent):
    ok = agent_client.notify("隙间", "林晚发来一条消息")
    assert ok is True
    assert _FakeAgent.seen, "agent 没收到请求"
    seen = _FakeAgent.seen[-1]
    assert seen["path"] == "/v1/agent/notify"
    assert seen["payload"]["title"] == "隙间"
    assert seen["auth"].startswith("Bearer ")


def test_status_reports_running(fake_agent):
    status = agent_client.status()
    assert status["running"] is True


def test_notify_without_agent_returns_false(tmp_path, monkeypatch):
    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path / "data"))
    assert agent_client.notify("隙间", "x") is False


def test_notify_route_requires_title(client):
    client.get("/", headers={"Accept": "text/html"})
    response = client.post("/v1/xijian/agent/notify", json={"body": "x"})
    assert response.status_code == 400


def test_publish_event_notifies_agent(client, monkeypatch):
    calls = []
    monkeypatch.setattr(agent_client, "notify", lambda title, body="", subtitle=None: calls.append(body) or True)

    from xijian_api.routes.ws_routes import publish_event

    publish_event(
        "character.initiated_action",
        {"character_id": "char_x", "kind": "message", "payload": {"text": "记得穿外套"}},
    )
    assert calls == ["记得穿外套"]
