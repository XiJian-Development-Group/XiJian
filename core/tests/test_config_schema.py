"""配置清单的默认值必须与实际生效的 dataclass 默认值一致。"""

from __future__ import annotations

from xijian_api.config import API_VERSION, AuthConfig, ServerConfig, StorageConfig
from xijian_api.config_schema import FIELDS, GROUPS

SERVER = ServerConfig()
AUTH = AuthConfig()
STORAGE = StorageConfig()


def test_every_field_belongs_to_exactly_one_group():
    seen = [field["key"] for group in GROUPS for field in group["fields"]]
    assert len(seen) == len(set(seen))
    assert set(seen) == set(FIELDS)


def test_server_defaults_match_dataclass():
    assert FIELDS["server.host"]["default"] == SERVER.host
    assert FIELDS["server.port"]["default"] == SERVER.port
    assert FIELDS["server.dev"]["default"] == SERVER.dev
    assert FIELDS["server.keep_token_file"]["default"] == SERVER.keep_token_file
    assert FIELDS["server.testing"]["default"] == SERVER.testing
    assert FIELDS["server.driver"]["default"] == SERVER.server_driver
    assert FIELDS["server.api_version"]["default"] == API_VERSION


def test_storage_and_auth_defaults_match_dataclass():
    assert FIELDS["auth.token_file"]["default"] == AUTH.token_file
    for name in (
        "base_dir",
        "files_subdir",
        "models_subdir",
        "snapshots_subdir",
        "audit_subdir",
        "packs_subdir",
    ):
        assert FIELDS[f"storage.{name}"]["default"] == getattr(STORAGE, name)


def test_backend_defaults_match_shipped_config():
    assert FIELDS["backends.chat.default"]["default"] == "mlx"
    assert FIELDS["backends.chat.fallbacks"]["default"] == ["gguf"]
    assert FIELDS["backends.video_understanding.default"]["default"] == "openai"
    assert FIELDS["backends.video_understanding.fallbacks"]["default"] == []
    assert FIELDS["backends.openai.transport"]["default"] == "httpx"


def test_fields_declare_types_and_restart_flags():
    for key, spec in FIELDS.items():
        assert spec["type"] in {
            "bool", "int", "nullable_int", "string", "path", "enum",
            "string_list", "json", "secret", "readonly",
        }, key
        assert isinstance(spec.get("restart", False), bool), key
        if spec["type"] == "enum":
            assert spec["values"], key
