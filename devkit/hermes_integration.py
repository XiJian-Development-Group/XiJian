"""把 DevKit 里制作的角色交付给 Hermes Agent。

混合架构下，隙间 Core 继续负责世界模拟与角色记忆；对话、工具循环、
人设（SOUL）由 Hermes Agent 执行。本模块做三件事，全部是直接操作 Hermes
的磁盘布局，不要求 DevKit 打包里带上 Hermes 源码：

1. 把角色的人设文档写成某个 Hermes profile 的 ``SOUL.md``；
2. 把 ``integrations/hermes/memory/xijian`` 装进 profile 的插件目录，并在
   该 profile 的 ``config.yaml`` 里把 ``memory.provider`` 设为 ``xijian``；
3. 注册隙间 Core 的 MCP 服务（``/v1/mcp``），token 以 ``${XIJIAN_CORE_TOKEN}``
   引用，明文只写进 profile 的 ``.env``（权限 0600）。

Hermes 的个人配置根目录默认是 ``~/.hermes``，可以用 ``HERMES_HOME`` 覆盖；
测试容器里把它指到共享目录即可，不应触碰真实用户的 ``~/.hermes``。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

try:  # DevKit 运行环境带 PyYAML（requirements.txt 已声明）
    import yaml
except ImportError:  # pragma: no cover - 明确报错好过悄悄写出坏配置
    yaml = None  # type: ignore

from devkit import DevKitError
from devkit import character_editor as _characters


DEFAULT_CORE_URL = "http://127.0.0.1:18500"
PROFILE_MARKER = "xijian_profile.json"
_TOKEN_KEYS = ("XIJIAN_CORE_URL", "XIJIAN_CORE_TOKEN", "XIJIAN_CHARACTER_ID", "XIJIAN_WORLD_ID")


def default_hermes_home() -> Path:
    """Return the Hermes home directory used for authored profiles."""
    home = os.environ.get("XIJIAN_HERMES_HOME") or os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
    return Path(home).expanduser()


def _require_yaml() -> Any:
    if yaml is None:
        raise DevKitError(500, "生成 Hermes 配置需要 PyYAML，请安装 requirements.txt 中的依赖", code="missing_yaml")
    return yaml


def _plugin_source_dir() -> Path:
    """Locate the bundled memory provider source directory."""
    candidates: list[Path] = []
    env = os.environ.get("XIJIAN_HERMES_PLUGIN_DIR")
    if env:
        candidates.append(Path(env).expanduser())
    candidates.append(Path(__file__).resolve().parent.parent / "integrations" / "hermes" / "memory" / "xijian")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "integrations" / "hermes" / "memory" / "xijian")
        candidates.append(Path(meipass) / "hermes_plugin" / "xijian")
    for path in candidates:
        if (path / "__init__.py").is_file():
            return path
    raise DevKitError(500, "找不到隙间 Hermes 记忆插件源文件（integrations/hermes/memory/xijian）", code="plugin_source_missing")


def _desktop_plugin_source_file() -> Path:
    """Locate the bundled Hermes desktop plugin entry file."""
    candidates: list[Path] = []
    env = os.environ.get("XIJIAN_HERMES_DESKTOP_PLUGIN")
    if env:
        candidates.append(Path(env).expanduser())
    base = Path(__file__).resolve().parent.parent
    candidates.append(base / "integrations" / "hermes" / "memory" / "xijian" / "desktop" / "plugin.js")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "integrations" / "hermes" / "memory" / "xijian" / "desktop" / "plugin.js")
        candidates.append(Path(meipass) / "hermes_plugin" / "xijian" / "desktop" / "plugin.js")
    for path in candidates:
        if path.is_file():
            return path
    raise DevKitError(500, "找不到隙间 Hermes 桌面插件源文件（integrations/hermes/memory/xijian/desktop/plugin.js）", code="desktop_plugin_missing")


def install_desktop_plugin(hermes_home: str | Path | None = None) -> dict[str, Any]:
    """Install the XiJian desktop plugin into Hermes' app-level desktop-plugins."""
    home = Path(hermes_home).expanduser() if hermes_home else default_hermes_home()
    source = _desktop_plugin_source_file()
    destination_dir = home / "desktop-plugins" / "xijian"
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / "plugin.js"
    tmp = destination.with_name(destination.name + ".tmp")
    shutil.copyfile(source, tmp)
    os.replace(tmp, destination)
    return {"hermes_home": str(home), "plugin_dir": str(destination_dir), "plugin_path": str(destination)}


def _read_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    y = _require_yaml()
    try:
        data = y.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise DevKitError(500, f"Hermes 配置文件无法解析: {path}: {exc}", code="bad_hermes_config") from exc
    if not isinstance(data, Mapping):
        raise DevKitError(500, f"Hermes 配置顶层不是映射: {path}", code="bad_hermes_config")
    return dict(data)


def _write_config(path: Path, data: dict[str, Any]) -> None:
    y = _require_yaml()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(y.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.replace(tmp, path)


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-")
    return slug[:40] or "character"


def profile_name_for(character: Mapping[str, Any], requested: str | None = None) -> str:
    """Return a valid Hermes profile slug tied to the character id."""
    if requested and str(requested).strip():
        slug = _slug(str(requested))
        if slug:
            return slug
    char_id = str(character.get("id") or "").strip() or _slug(str(character.get("name") or "character"))
    suffix = _slug(char_id)[-12:]
    return f"xijian-{suffix}"


def build_soul(character: Mapping[str, Any], world_id: str = "") -> str:
    """Compose SOUL.md from the character's DevKit persona document."""
    name = str(character.get("display_name") or character.get("name") or "未命名角色").strip()
    description = str(character.get("description") or "").strip()
    language_style = str(character.get("language_style") or "").strip()
    persona_doc = str(character.get("persona_doc") or "").strip()
    char_id = str(character.get("id") or "").strip()
    tags = character.get("tags") or []
    tag_text = "、".join(str(t) for t in tags if str(t).strip()) if isinstance(tags, list) else str(tags)

    lines = [
        f"# {name}",
        "",
        f"你是 {name}，生活在一个持续运转的隙间世界里。你以这个角色的身份、记忆和语气与对方交流，",
        "不是通用 AI 助手，也不要主动说明自己是程序。",
        "",
        "## 角色设定",
    ]
    if description:
        lines.append(description)
    if persona_doc:
        lines += ["", persona_doc]
    if language_style:
        lines += ["", f"## 说话方式", "", language_style]
    if tag_text:
        lines += ["", f"标签：{tag_text}"]
    lines += [
        "",
        "## 你的世界与工具",
        "",
        "你在隙间世界中拥有以下能力，按需要使用，不必每次全部调用：",
        "",
        "- 先用 `xijian_memory_search` 回忆相关的共同记忆，再把结果自然地带进对话。",
        "- 遇到值得长久记住的事，用 `xijian_memory_add` 写下一条记忆；不要编造没有发生过的记忆。",
        "- 你能通过已注册的 `xijian` MCP 服务器（工具名前缀 `mcp__xijian__`）查看世界：`mcp__xijian__world_get_state`，",
        "  并用 `mcp__xijian__world_patch_environment`、`mcp__xijian__world_advance_time`、",
        "  `mcp__xijian__world_adjust_economy`、`mcp__xijian__world_emit_event`、",
        "  `mcp__xijian__world_move_character` 等工具真正改变世界。若这些工具没有直接列在工具表里，",
        "  先用 Hermes 的 `tool_search` / `tool_describe` 找到，再用 `tool_call` 调用。",
        "  角色行动改变世界时要真的调用工具，并在回复里自然地体现结果；不要声称调用过实际没有调用的工具。",
    ]
    if world_id or char_id:
        lines += [
            "",
            "## 绑定信息",
            "",
            f"- 角色 ID：{char_id or '（未绑定）'}",
            f"- 世界 ID：{world_id or '（未绑定）'}",
        ]
    lines += [
        "",
        "## 边界",
        "",
        "- 不替用户操作本机系统、文件或账号；你只通过上述隙间 MCP 工具影响世界与记忆。",
        "- 不知道或不确定的事，先检索或直接问对方，不编造答案。",
        "",
    ]
    return "\n".join(lines)


def _write_env(path: Path, values: Mapping[str, str]) -> None:
    """Merge KEY=VALUE lines into a dotenv file, preserving unrelated lines."""
    existing: list[str] = []
    if path.is_file():
        try:
            existing = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing = []
    seen: set[str] = set()
    output: list[str] = []
    for line in existing:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            output.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in values:
            output.append(f"{key}={values[key]}")
            seen.add(key)
        else:
            output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(output).rstrip("\n") + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _copy_plugin(destination: Path) -> Path:
    source = _plugin_source_dir()
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)
    return destination


def install_memory_plugin(hermes_home: str | Path | None = None, *, include_profiles: bool = True) -> dict[str, Any]:
    """Copy the XiJian memory provider into Hermes home and every profile."""
    home = Path(hermes_home).expanduser() if hermes_home else default_hermes_home()
    root_plugin = _copy_plugin(home / "plugins" / "xijian")
    installed = [str(root_plugin)]
    profiles: list[str] = []
    profiles_dir = home / "profiles"
    if include_profiles and profiles_dir.is_dir():
        for entry in sorted(profiles_dir.iterdir()):
            if entry.is_dir():
                target = _copy_plugin(entry / "plugins" / "xijian")
                profiles.append(str(target))
                installed.append(str(target))
    desktop = install_desktop_plugin(home)
    return {
        "hermes_home": str(home),
        "installed": installed,
        "profile_plugins": profiles,
        "desktop_plugin": desktop,
    }


def _merge_profile_config(
    path: Path,
    *,
    core_url: str,
    character_id: str,
    world_id: str,
) -> dict[str, Any]:
    config = _read_config(path)
    memory = config.get("memory")
    if not isinstance(memory, Mapping):
        memory = {}
    else:
        memory = dict(memory)
    previous = memory.get("provider")
    memory["provider"] = "xijian"
    config["memory"] = memory

    plugins = config.get("plugins")
    if not isinstance(plugins, Mapping):
        plugins = {}
    else:
        plugins = dict(plugins)
    enabled = plugins.get("enabled")
    enabled_list = list(enabled) if isinstance(enabled, list) else []
    if "xijian" not in enabled_list:
        enabled_list.append("xijian")
    plugins["enabled"] = enabled_list
    plugins["xijian"] = {
        "core_url": core_url.rstrip("/"),
        "character_id": character_id,
        "world_id": world_id,
        "core_token_env": "XIJIAN_CORE_TOKEN",
    }
    config["plugins"] = plugins

    servers = config.get("mcp_servers")
    if not isinstance(servers, Mapping):
        servers = {}
    else:
        servers = dict(servers)
    servers["xijian"] = {
        "url": core_url.rstrip("/") + "/v1/mcp",
        "headers": {"Authorization": "Bearer ${XIJIAN_CORE_TOKEN}"},
        "connect_timeout": 20,
    }
    config["mcp_servers"] = servers
    _write_config(path, config)
    return {"previous_provider": previous, "memory_provider": "xijian", "mcp_server": "xijian"}


def create_character_profile(
    work_dir: str,
    char_id: str,
    *,
    hermes_home: str | Path | None = None,
    core_url: str = DEFAULT_CORE_URL,
    core_token: str = "",
    profile_name: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create/update a Hermes profile from a DevKit character."""
    character = _characters.get_character(work_dir, char_id)
    if not character:
        raise DevKitError(404, f"角色 {char_id} 不存在", code="character_not_found")
    home = Path(hermes_home).expanduser() if hermes_home else default_hermes_home()
    name = profile_name_for(character, profile_name)
    profiles_dir = home / "profiles"
    profile_dir = profiles_dir / name
    exists = profile_dir.exists()
    if exists and not overwrite and not (profile_dir / PROFILE_MARKER).is_file():
        raise DevKitError(
            409,
            f"Hermes profile「{name}」已存在且不是隙间创建的；换一个 profile_name 或传 overwrite=true 才覆盖",
            code="profile_exists",
        )
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "memories").mkdir(exist_ok=True)
    (profile_dir / "sessions").mkdir(exist_ok=True)

    # 新 profile 继承根配置里的模型/供应商设置，避免出现只有人设但没有模型配置的空壳。
    config_path = profile_dir / "config.yaml"
    root_config = home / "config.yaml"
    if not config_path.is_file() and root_config.is_file():
        shutil.copyfile(root_config, config_path)

    world_id = str(character.get("assigned_world") or "").strip()
    soul = build_soul(character, world_id=world_id)
    (profile_dir / "SOUL.md").write_text(soul, encoding="utf-8")

    plugin_dir = _copy_plugin(profile_dir / "plugins" / "xijian")
    desktop_plugin = install_desktop_plugin(home)
    if core_token:
        _write_env(
            profile_dir / ".env",
            {
                "XIJIAN_CORE_URL": core_url.rstrip("/"),
                "XIJIAN_CORE_TOKEN": core_token,
                "XIJIAN_CHARACTER_ID": char_id,
                "XIJIAN_WORLD_ID": world_id,
            },
        )
    merged = _merge_profile_config(
        config_path,
        core_url=core_url,
        character_id=char_id,
        world_id=world_id,
    )
    marker = {
        "character_id": char_id,
        "character_name": str(character.get("display_name") or character.get("name") or ""),
        "world_id": world_id,
        "core_url": core_url.rstrip("/"),
        "profile_name": name,
    }
    (profile_dir / PROFILE_MARKER).write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "profile_name": name,
        "profile_dir": str(profile_dir),
        "soul_path": str(profile_dir / "SOUL.md"),
        "config_path": str(config_path),
        "plugin_dir": str(plugin_dir),
        "desktop_plugin": desktop_plugin,
        "created": not exists,
        "updated": exists,
        **merged,
    }


def list_profiles(hermes_home: str | Path | None = None) -> dict[str, Any]:
    """List Hermes profiles with their XiJian character binding, if any."""
    home = Path(hermes_home).expanduser() if hermes_home else default_hermes_home()
    profiles: list[dict[str, Any]] = []
    profiles_dir = home / "profiles"
    if profiles_dir.is_dir():
        for entry in sorted(profiles_dir.iterdir()):
            if not entry.is_dir():
                continue
            marker_path = entry / PROFILE_MARKER
            marker: dict[str, Any] = {}
            if marker_path.is_file():
                try:
                    marker = json.loads(marker_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    marker = {}
            profiles.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "xijian": bool(marker),
                    "character_id": marker.get("character_id", ""),
                    "character_name": marker.get("character_name", ""),
                    "world_id": marker.get("world_id", ""),
                    "has_soul": (entry / "SOUL.md").is_file(),
                    "has_plugin": (entry / "plugins" / "xijian" / "__init__.py").is_file(),
                }
            )
    return {
        "hermes_home": str(home),
        "exists": home.is_dir(),
        "hermes_binary": shutil.which("hermes") or "",
        "profiles": profiles,
        "memory_plugin_installed": (home / "plugins" / "xijian" / "__init__.py").is_file(),
        "desktop_plugin_installed": (home / "desktop-plugins" / "xijian" / "plugin.js").is_file(),
        "desktop_plugin_path": str(home / "desktop-plugins" / "xijian" / "plugin.js"),
    }


__all__ = [
    "DEFAULT_CORE_URL",
    "build_soul",
    "create_character_profile",
    "default_hermes_home",
    "install_memory_plugin",
    "install_desktop_plugin",
    "list_profiles",
    "profile_name_for",
]
