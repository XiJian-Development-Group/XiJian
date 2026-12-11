"""服务商模型列表代理：未保存的配置也能试连接。

覆盖 ``POST /v1/xijian/provider/models``（引导页与新建后端用）和
``GET /v1/xijian/backends/<id>/remote-models``（已保存后端用），
用本地 HTTP 服务模拟服务商，不碰真实密钥。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


class _Provider(BaseHTTPRequestHandler):
    """按构造参数决定 /models 的返回。"""

    models: list[dict] = [{"id": "mock-a"}, {"id": "mock-b"}]
    status: int = 200

    def do_GET(self):  # noqa: N802 — BaseHTTPRequestHandler 约定
        if self.path.rstrip("/") != "/v1/models":
            self.send_response(404)
            self.end_headers()
            return
        if self.status != 200:
            self.send_response(self.status)
            self.end_headers()
            return
        body = json.dumps({"object": "list", "data": self.models}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def provider():
    """起一个本地假服务商，返回它的 base_url。"""
    handler = type("_H", (_Provider,), {"models": [{"id": "mock-a"}, {"id": "mock-b"}], "status": 200})
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()


def test_probe_returns_model_ids(client, auth_headers, provider):
    resp = client.post(
        "/v1/xijian/provider/models",
        json={"base_url": provider, "api_key": "sk-test"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.get_json()["data"]]
    assert ids == ["mock-a", "mock-b"]


def test_probe_requires_base_url(client, auth_headers):
    resp = client.post("/v1/xijian/provider/models", json={}, headers=auth_headers)
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "missing_base_url"


def test_probe_reports_rejected_key(client, auth_headers):
    handler = type("_H", (_Provider,), {"models": [], "status": 401})
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        resp = client.post(
            "/v1/xijian/provider/models",
            json={"base_url": url, "api_key": "sk-wrong"},
            headers=auth_headers,
        )
        assert resp.status_code == 502
        assert resp.get_json()["error"]["code"] == "backend_unauthorized"
    finally:
        server.shutdown()
        server.server_close()


def test_saved_backend_uses_same_listing(client, auth_headers, provider):
    created = client.post(
        "/v1/xijian/backends",
        json={
            "name": "探针后端",
            "type": "openai_compatible",
            "base_url": provider,
            "api_key": "sk-test",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201
    backend_id = created.get_json()["id"]

    resp = client.get(f"/v1/xijian/backends/{backend_id}/remote-models", headers=auth_headers)
    assert resp.status_code == 200
    assert [item["id"] for item in resp.get_json()["data"]] == ["mock-a", "mock-b"]
