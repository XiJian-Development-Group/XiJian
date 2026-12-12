"""``/v1/xijian/config``：白名单、范围校验、写回保留其他内容。"""

from __future__ import annotations

import tomllib

import pytest

SAMPLE = '''[server]
host = "127.0.0.1"
port = 18500

[ai]
default_max_new_tokens = 1024
default_context_length = 8192

[features]
rate_limit = false

[snapshots]
compression_backend = "auto"

[[models]]
id = "keep-me"
type = "chat"
backend = "mock"
'''


@pytest.fixture()
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(SAMPLE, encoding="utf-8")
    monkeypatch.setenv("XIJIAN_CONFIG", str(path))
    return path


def _auth(client):
    client.get("/", headers={"Accept": "text/html"})


def test_get_returns_whitelisted_values(client, config_file):
    _auth(client)
    body = client.get("/v1/xijian/config").get_json()
    assert body["path"] == str(config_file)
    assert body["values"]["server.port"] == 18500
    assert body["values"]["features.rate_limit"] is False
    assert "server.host" in body["fields"]


def test_patch_writes_and_reports_restart(client, config_file):
    _auth(client)
    response = client.patch(
        "/v1/xijian/config",
        json={"values": {"server.port": 18777, "features.rate_limit": True}},
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["restart_required"] is True
    assert body["values"]["server.port"] == 18777

    data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert data["server"]["port"] == 18777
    assert data["features"]["rate_limit"] is True
    # 其他内容原样保留
    assert data["models"][0]["id"] == "keep-me"


def test_patch_without_restart_flag(client, config_file):
    _auth(client)
    body = client.patch(
        "/v1/xijian/config", json={"values": {"ai.default_max_new_tokens": 2048}}
    ).get_json()
    assert body["restart_required"] is False
    assert tomllib.loads(config_file.read_text(encoding="utf-8"))["ai"]["default_max_new_tokens"] == 2048


def test_same_port_does_not_require_restart(client, config_file):
    _auth(client)
    before = config_file.read_bytes()
    body = client.patch("/v1/xijian/config", json={"values": {"server.port": 18500}}).get_json()
    assert body["restart_required"] is False
    assert body["applied"] == {}
    # 没有变化就不重写文件（TOML 注释得以保留）
    assert config_file.read_bytes() == before


def test_first_write_keeps_backup(client, config_file):
    _auth(client)
    original = config_file.read_bytes()
    client.patch("/v1/xijian/config", json={"values": {"features.rate_limit": True}})
    backup = config_file.with_name("config.toml.bak")
    assert backup.exists()
    assert backup.read_bytes() == original


def test_unknown_field_rejected(client, config_file):
    _auth(client)
    response = client.patch("/v1/xijian/config", json={"values": {"server.secret": "x"}})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "unknown_field"


def test_out_of_range_rejected(client, config_file):
    _auth(client)
    response = client.patch("/v1/xijian/config", json={"values": {"server.port": 80}})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "out_of_range"


def test_bad_bool_rejected(client, config_file):
    _auth(client)
    response = client.patch("/v1/xijian/config", json={"values": {"features.rate_limit": "yes"}})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "invalid_value"


def test_empty_patch_rejected(client, config_file):
    _auth(client)
    response = client.patch("/v1/xijian/config", json={"values": {}})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "empty_patch"
