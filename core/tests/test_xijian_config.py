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


def test_get_exposes_every_field_with_metadata(client, config_file):
    _auth(client)
    body = client.get("/v1/xijian/config").get_json()
    assert len(body["groups"]) >= 8
    total = sum(len(group["fields"]) for group in body["groups"])
    assert total >= 40
    for group in body["groups"]:
        assert group["title"] and group["description"]
        for field in group["fields"]:
            assert field["key"] and field["label"] and field["description"]
            assert "default" in field and "value" in field


def test_secret_is_masked_and_kept_when_blank(client, config_file):
    config_file.write_text(
        SAMPLE + '\n[backends.openai]\napi_key = "sk-test-123"\n', encoding="utf-8"
    )
    _auth(client)
    body = client.get("/v1/xijian/config").get_json()
    assert body["values"]["backends.openai.api_key"] == ""
    assert "sk-test-123" not in str(body)
    field = next(
        item
        for group in body["groups"]
        for item in group["fields"]
        if item["key"] == "backends.openai.api_key"
    )
    assert field["has_value"] is True

    # 留空提交 = 保持原值
    client.patch("/v1/xijian/config", json={"values": {"backends.openai.api_key": ""}})
    data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert data["backends"]["openai"]["api_key"] == "sk-test-123"


def test_reset_single_field(client, config_file):
    _auth(client)
    client.patch("/v1/xijian/config", json={"values": {"features.rate_limit": True}})
    body = client.patch(
        "/v1/xijian/config", json={"values": {}, "reset": ["features.rate_limit"]}
    ).get_json()
    assert body["applied"]["features.rate_limit"] is False
    assert body["values"]["features.rate_limit"] is False
    data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert data["features"]["rate_limit"] is False


def test_reset_all_restores_defaults_and_keeps_models(client, config_file):
    _auth(client)
    client.patch(
        "/v1/xijian/config",
        json={"values": {"server.port": 18777, "features.rate_limit": True}},
    )
    body = client.post("/v1/xijian/config/reset-all").get_json()
    assert body["values"]["server.port"] == 18500
    assert body["values"]["features.rate_limit"] is False
    data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert data["models"][0]["id"] == "keep-me"


def test_restore_backup(client, config_file):
    _auth(client)
    # 第一次写入时生成 .bak（原文件）
    client.patch("/v1/xijian/config", json={"values": {"server.port": 18666}})
    client.patch("/v1/xijian/config", json={"values": {"server.port": 18777}})
    body = client.post("/v1/xijian/config/restore-backup").get_json()
    assert body["values"]["server.port"] == 18500
    data = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert data["server"]["port"] == 18500
    assert config_file.with_name("config.toml.before-restore").exists()


def test_restore_backup_without_file(client, config_file):
    _auth(client)
    response = client.post("/v1/xijian/config/restore-backup")
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "backup_not_found"


def test_string_list_accepts_comma_or_lines(client, config_file):
    _auth(client)
    body = client.patch(
        "/v1/xijian/config",
        json={"values": {"backends.chat.fallbacks": "gguf, openai\nmock"}},
    ).get_json()
    assert body["values"]["backends.chat.fallbacks"] == ["gguf", "openai", "mock"]
