"""预置提供商目录与 Core 重启路由。"""

from __future__ import annotations

import pytest

from xijian_api import auth, backend_presets
from xijian_api.routes import xijian_core


def _auth(client):
    client.get("/", headers={"Accept": "text/html"})


def test_presets_include_old_catalog(client):
    _auth(client)
    body = client.get("/v1/xijian/backend-presets").get_json()
    assert body["object"] == "list"
    data = body["data"]
    assert len(data) >= 50
    ids = {item["id"] for item in data}
    for expected in ("openai", "openrouter", "deepseek", "ollama", "azure-openai"):
        assert expected in ids
    item = next(entry for entry in data if entry["id"] == "openai")
    assert item["base_url"] == "https://api.openai.com/v1"
    assert item["model_hint"]
    assert item["group"] in {"intl", "cn", "local"}


def test_opencode_preset_carries_stable_session_header(client):
    _auth(client)
    data = client.get("/v1/xijian/backend-presets").get_json()["data"]
    opencode = [item for item in data if item["id"].startswith("opencode")]
    assert opencode
    for item in opencode:
        assert item["headers"]["x-opencode-session"].startswith("xijian-web-")
    assert len({item["headers"]["x-opencode-session"] for item in opencode}) == 1
    assert backend_presets.required_headers("https://api.openai.com/v1") == {}


def test_restart_requires_launchd(client, monkeypatch):
    _auth(client)
    monkeypatch.setattr(xijian_core, "managed_by_launchd", lambda: False)
    response = client.post("/v1/xijian/core/restart")
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "restart_requires_launchd"


def test_restart_rejects_non_loopback(client, monkeypatch):
    _auth(client)
    monkeypatch.setattr(xijian_core, "managed_by_launchd", lambda: True)
    response = client.post(
        "/v1/xijian/core/restart",
        headers={"Authorization": f"Bearer {auth.get_token()}"},
        environ_overrides={"REMOTE_ADDR": "10.1.2.3"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "loopback_required"


def test_restart_schedules_fixed_command(client, monkeypatch):
    _auth(client)
    monkeypatch.setattr(xijian_core, "managed_by_launchd", lambda: True)
    scheduled = []
    monkeypatch.setattr(xijian_core, "_schedule", lambda op, delay=0.8: scheduled.append(op))
    response = client.post("/v1/xijian/core/restart")
    assert response.status_code == 202
    body = response.get_json()
    assert body["status"] == "scheduled"
    assert body["operation_id"].startswith("op_")
    assert scheduled == [body["operation_id"]]

    status = client.get(f"/v1/xijian/core/restart/{body['operation_id']}").get_json()
    assert status["status"] == "scheduled"


def test_restart_reports_launchctl_failure(client, monkeypatch):
    _auth(client)
    monkeypatch.setattr(xijian_core, "managed_by_launchd", lambda: True)
    captured = {}

    def fake_schedule(operation_id, delay=0.8):
        captured["argv"] = None
        xijian_core._run_restart(operation_id)

    class Result:
        returncode = 1
        stdout = ""
        stderr = "No such process"

    def fake_run(argv, capture_output=True, text=True, timeout=15):
        captured["argv"] = argv
        return Result()

    monkeypatch.setattr(xijian_core, "_schedule", fake_schedule)
    monkeypatch.setattr(xijian_core.subprocess, "run", fake_run)
    response = client.post("/v1/xijian/core/restart")
    assert response.status_code == 202
    operation_id = response.get_json()["operation_id"]

    status = client.get(f"/v1/xijian/core/restart/{operation_id}").get_json()
    assert status["status"] == "failed"
    assert "No such process" in status["error"]
    assert captured["argv"][:2] == ["/bin/launchctl", "kickstart"]
    assert captured["argv"][-1].endswith("/" + xijian_core.LAUNCHD_LABEL)


def test_unknown_operation_404(client):
    _auth(client)
    assert client.get("/v1/xijian/core/restart/op_missing").status_code == 404


def test_core_info_reports_paths(client):
    _auth(client)
    body = client.get("/v1/xijian/core/info").get_json()
    assert body["core_version"]
    assert body["api_version"]
    assert body["data_path"]
    assert body["log_path"]
    assert isinstance(body["launchd_managed"], bool)
