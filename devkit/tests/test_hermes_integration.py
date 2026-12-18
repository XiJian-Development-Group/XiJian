"""Tests for the DevKit → Hermes profile bridge.
DevKit → Hermes profile 桥接的测试。
"""

from __future__ import annotations

import os

import pytest
import yaml

from devkit import character_editor as ce
from devkit import hermes_integration as hi


def _character(work_dir: str) -> dict:
    return ce.save_character(
        work_dir,
        {
            "name": "Yuki",
            "display_name": "雪",
            "description": "住在旧书店楼上的少女",
            "language_style": "温柔、简短",
            "tags": ["bookshop"],
            "persona_doc": "## 背景\n喜欢雨天的旧书店。",
        },
    )


def test_build_soul_contains_persona_and_world_tools(tmp_path):
    char = _character(str(tmp_path))
    char["assigned_world"] = "world_abc"
    soul = hi.build_soul(char, world_id="world_abc")
    assert "# 雪" in soul
    assert "喜欢雨天的旧书店" in soul
    assert "world_patch_environment" in soul
    assert "xijian_memory_search" in soul
    assert "world_abc" in soul


def test_create_profile_writes_soul_config_env_and_plugin(tmp_path):
    work_dir = tmp_path / "devkit"
    hermes_home = tmp_path / "hermes"
    hermes_home.mkdir()
    (hermes_home / "config.yaml").write_text(
        "model:\n  provider: openrouter\n  default: test-model\n", encoding="utf-8"
    )
    char = _character(str(work_dir))
    result = hi.create_character_profile(
        str(work_dir),
        char["id"],
        hermes_home=hermes_home,
        core_url="http://127.0.0.1:19999",
        core_token="secret-token-123",
        overwrite=True,
    )
    assert result["profile_name"] == f"xijian-{char['id'][-12:]}"
    profile_dir = hermes_home / "profiles" / result["profile_name"]
    soul = (profile_dir / "SOUL.md").read_text(encoding="utf-8")
    assert "雪" in soul and "喜欢雨天的旧书店" in soul

    cfg = yaml.safe_load((profile_dir / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["model"]["provider"] == "openrouter"
    assert cfg["memory"]["provider"] == "xijian"
    assert "xijian" in cfg["plugins"]["enabled"]
    assert cfg["plugins"]["xijian"]["character_id"] == char["id"]
    assert cfg["mcp_servers"]["xijian"]["url"] == "http://127.0.0.1:19999/v1/mcp"
    assert cfg["mcp_servers"]["xijian"]["headers"]["Authorization"] == "Bearer ${XIJIAN_CORE_TOKEN}"
    assert "secret-token-123" not in (profile_dir / "config.yaml").read_text(encoding="utf-8")

    env_text = (profile_dir / ".env").read_text(encoding="utf-8")
    assert "XIJIAN_CORE_TOKEN=secret-token-123" in env_text
    assert oct(os.stat(profile_dir / ".env").st_mode & 0o777) == "0o600"
    assert (profile_dir / "plugins" / "xijian" / "__init__.py").is_file()
    assert (hermes_home / "desktop-plugins" / "xijian" / "plugin.js").is_file()
    assert (profile_dir / "plugins" / "xijian" / "dashboard" / "plugin_api.py").is_file()
    assert (profile_dir / "plugins" / "xijian" / "desktop" / "plugin.js").is_file()

    listing = hi.list_profiles(hermes_home)
    mine = next(p for p in listing["profiles"] if p["name"] == result["profile_name"])
    assert mine["xijian"] is True
    assert mine["character_id"] == char["id"]
    assert mine["has_soul"] and mine["has_plugin"]


def test_existing_foreign_profile_is_not_overwritten(tmp_path):
    work_dir = tmp_path / "devkit"
    hermes_home = tmp_path / "hermes"
    char = _character(str(work_dir))
    foreign = hermes_home / "profiles" / "xijian-foreign"
    foreign.mkdir(parents=True)
    (foreign / "SOUL.md").write_text("do not touch", encoding="utf-8")
    with pytest.raises(Exception):
        hi.create_character_profile(str(work_dir), char["id"], hermes_home=hermes_home, profile_name="xijian-foreign")
    assert (foreign / "SOUL.md").read_text(encoding="utf-8") == "do not touch"

    # Explicit overwrite is allowed and marks the profile as XiJian-owned.
    hi.create_character_profile(
        str(work_dir),
        char["id"],
        hermes_home=hermes_home,
        profile_name="xijian-foreign",
        overwrite=True,
    )
    assert (foreign / "xijian_profile.json").is_file()
    assert "雪" in (foreign / "SOUL.md").read_text(encoding="utf-8")


def test_install_memory_plugin_copies_root_and_profiles(tmp_path):
    home = tmp_path / "hermes"
    (home / "profiles" / "alpha").mkdir(parents=True)
    result = hi.install_memory_plugin(home)
    assert (home / "plugins" / "xijian" / "__init__.py").is_file()
    assert (home / "profiles" / "alpha" / "plugins" / "xijian" / "__init__.py").is_file()
    assert len(result["installed"]) == 2
    assert (home / "desktop-plugins" / "xijian" / "plugin.js").is_file()
    assert result["desktop_plugin"]["plugin_path"].endswith("desktop-plugins/xijian/plugin.js")
    assert hi.list_profiles(home)["desktop_plugin_installed"] is True
