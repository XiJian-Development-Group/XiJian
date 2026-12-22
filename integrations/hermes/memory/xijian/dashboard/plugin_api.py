"""隙间 Hermes 桌面插件后端（挂载在 /api/plugins/xijian/）。

负责在 Hermes 网关进程里做三件事：

1. 读取隙间 Core 的 discovery 文件（或环境变量），代理角色、世界、记忆数据；
2. 用主 Bearer token 向 Core 申请一次性舞台票据，供 SandboxedFrame 里的
   3D 舞台页兑换短时只读 token；
3. 把插件页上的世界操作（天气、快进时间、暂停、事件、移动）转成 Core
   的 MCP ``tools/call`` 请求，走与 Hermes Agent 相同的审计与校验路径。

这个文件属于 Hermes 插件包，不要 import 隙间仓库里的代码；只依赖标准库
与 FastAPI。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

router = APIRouter()

_ALLOWED_WEATHER = ("clear", "cloudy", "overcast", "rain", "storm", "snow", "fog", "windy")
_TIMEOUT_SECONDS = 6


# ---------------------------------------------------------------------------
# 路径与发现
# ---------------------------------------------------------------------------


def _hermes_home() -> Path:
    """当前网关进程看到的 Hermes home（profile 或根目录）。"""
    try:
        from hermes_constants import get_hermes_home  # type: ignore

        return Path(get_hermes_home()).expanduser()
    except Exception:  # noqa: BLE001 - 非 Hermes 环境（单测）回退到环境变量
        home = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
        return Path(home).expanduser()


def _read_env_file(path: Path, key: str) -> str:
    """读取 dotenv 里的某个键（不修改环境，不执行内容）。"""
    try:
        if not path.is_file():
            return ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            name, value = stripped.split("=", 1)
            if name.strip() != key:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            return value
    except OSError:
        return ""
    return ""


def _discovery_candidates() -> list[Path]:
    candidates: list[Path] = []
    data_dir = os.environ.get("XIJIAN_DATA_DIR")
    if data_dir:
        candidates.append(Path(data_dir).expanduser().parent / "tmp" / "xijian_core.json")
    candidates.append(Path.home() / "Library" / "Application Support" / "XiJian" / "tmp" / "xijian_core.json")
    candidates.append(Path.home() / ".xijian" / "xijian_core.json")
    return candidates


def _resolve_core() -> dict[str, str]:
    """解析 Core URL 与 token：环境变量 / profile .env / discovery 文件。"""
    home = _hermes_home()
    core_url = os.environ.get("XIJIAN_CORE_URL", "").strip()
    token = os.environ.get("XIJIAN_CORE_TOKEN", "").strip()
    for env_path in (home / ".env", _hermes_home().parent / ".env"):
        if not core_url:
            core_url = _read_env_file(env_path, "XIJIAN_CORE_URL")
        if not token:
            token = _read_env_file(env_path, "XIJIAN_CORE_TOKEN")
    if core_url and token:
        return {"url": core_url.rstrip("/"), "token": token}

    for candidate in _discovery_candidates():
        try:
            if not candidate.is_file():
                continue
            data = json.loads(candidate.read_text(encoding="utf-8"))
            port = data.get("port")
            if not isinstance(port, int):
                continue
            host = str(data.get("host") or "127.0.0.1")
            if host in {"0.0.0.0", "::"}:
                host = "127.0.0.1"
            url = f"http://{host}:{port}"
            discovery_token = str(data.get("auth_token") or "").strip()
            if discovery_token and not token:
                token = discovery_token
            if not core_url:
                core_url = url
            if core_url and token:
                return {"url": core_url.rstrip("/"), "token": token}
        except (OSError, json.JSONDecodeError):
            continue
    raise HTTPException(status_code=503, detail="找不到运行中的隙间 Core（未配置环境变量，也没有 discovery 文件）")


def _profile_marker(profile: str = "") -> dict[str, Any]:
    """读取某个 Hermes profile 的隙间绑定标记。"""
    home = _hermes_home()
    candidates: list[Path] = []
    if profile:
        candidates.append(home / "profiles" / profile / "xijian_profile.json")
        candidates.append(home.parent / profile / "xijian_profile.json")
    candidates.append(home / "xijian_profile.json")
    candidates.append(home.parent / "xijian_profile.json")
    for path in candidates:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("profile_name", path.parent.name)
                    return data
        except (OSError, json.JSONDecodeError):
            continue
    return {}


def _profile_name() -> str:
    home = _hermes_home()
    if home.parent.name == "profiles":
        return home.name
    return os.environ.get("HERMES_PROFILE", "")


# ---------------------------------------------------------------------------
# Core HTTP 辅助
# ---------------------------------------------------------------------------


def _core_request(method: str, path: str, payload: dict | None = None) -> Any:
    core = _resolve_core()
    url = core["url"] + path
    headers = {"Authorization": f"Bearer {core['token']}", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            body = response.read()
            if not body:
                return None
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            detail = str(parsed.get("error", {}).get("message") or parsed.get("detail") or raw)
        except Exception:  # noqa: BLE001
            detail = str(exc)
        if exc.code == 404:
            raise HTTPException(status_code=404, detail=detail or "Core 上不存在这个对象") from exc
        raise HTTPException(status_code=502, detail=f"Core 返回 {exc.code}：{detail[:260]}") from exc
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=503, detail=f"连不上隙间 Core：{exc.reason}") from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail=f"Core 响应无法解析：{exc}") from exc


def _core_call_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
    """通过 /v1/mcp 调一个 Core 工具，返回解析后的 payload。"""
    response = _core_request(
        "POST",
        "/v1/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    )
    if not isinstance(response, dict):
        raise HTTPException(status_code=502, detail="Core MCP 返回为空")
    if response.get("error"):
        message = response["error"].get("message") if isinstance(response["error"], dict) else str(response["error"])
        raise HTTPException(status_code=502, detail=f"Core MCP 错误：{message}")
    result = response.get("result") or {}
    text = ""
    try:
        text = str(result.get("content", [{}])[0].get("text") or "")
    except Exception:  # noqa: BLE001
        text = ""
    if result.get("isError"):
        raise HTTPException(status_code=400, detail=text or "Core 拒绝了这次世界操作")
    if not text:
        return result
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"text": text}


def _trim_character(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record.get("id"),
        "name": record.get("display_name") or record.get("name") or "未命名角色",
        "assigned_world": record.get("assigned_world") or "",
        "avatar_url": record.get("avatar_url") or "",
    }


def _trim_world(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record.get("id"),
        "name": record.get("name") or "未命名世界",
        "description": record.get("description") or "",
        "is_active": bool(record.get("is_active")),
    }


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/status")
def status() -> dict[str, Any]:
    core_url = ""
    token = ""
    try:
        core = _resolve_core()
        core_url = core["url"]
        token = core["token"]
    except HTTPException as exc:
        return {
            "connected": False,
            "core_url": "",
            "error": str(exc.detail),
            "profile": _profile_marker(),
            "desktop_plugin": True,
        }
    connected = False
    try:
        request = urllib.request.Request(core_url + "/healthz")
        with urllib.request.urlopen(request, timeout=3) as response:
            connected = response.read().decode("utf-8", errors="replace").startswith("XIJIAN_OK_")
    except Exception:  # noqa: BLE001 - health check 失败按未连接返回
        connected = False
    return {
        "connected": connected,
        "core_url": core_url,
        "has_token": bool(token),
        "profile": _profile_marker(_profile_name()),
        "profile_name": _profile_name(),
        "desktop_plugin": True,
    }


@router.get("/catalog")
def catalog(profile: str = Query("", description="当前 Hermes profile")) -> dict[str, Any]:
    marker = _profile_marker(profile) or _profile_marker(_profile_name())
    characters_payload = _core_request("GET", "/v1/xijian/characters?limit=100")
    worlds_payload = _core_request("GET", "/v1/xijian/worlds?limit=100")
    characters = [_trim_character(item) for item in (characters_payload.get("data") or []) if isinstance(item, dict)]
    worlds = [_trim_world(item) for item in (worlds_payload.get("data") or []) if isinstance(item, dict)]
    resolved_world = str(marker.get("world_id") or "")
    if resolved_world and not any(world["id"] == resolved_world for world in worlds):
        resolved_world = ""
    return {
        "profile_name": profile or _profile_name(),
        "binding": marker,
        "characters": characters,
        "worlds": worlds,
    }


@router.get("/world")
def world_state(world_id: str = Query(..., min_length=1)) -> dict[str, Any]:
    record = _core_request("GET", f"/v1/xijian/worlds/{urllib.parse.quote(world_id)}")
    environment = _core_request("GET", f"/v1/xijian/worlds/{urllib.parse.quote(world_id)}/environment")
    return {"world": _trim_world(record), "environment": environment}


@router.get("/memories")
def memories(
    character_id: str = Query(..., min_length=1),
    limit: int = Query(6, ge=1, le=30),
) -> dict[str, Any]:
    query = urllib.parse.urlencode({"character_id": character_id, "limit": limit})
    payload = _core_request("GET", f"/v1/xijian/memory/entries?{query}")
    items = payload.get("data") if isinstance(payload, dict) else []
    entries = []
    for item in (items or [])[:limit]:
        if not isinstance(item, dict):
            continue
        entries.append(
            {
                "id": item.get("id"),
                "content": item.get("content") or "",
                "type": item.get("type") or "short",
                "importance": item.get("importance") or "medium",
                "tags": item.get("tags") or [],
                "created_at": item.get("created_at"),
            }
        )
    return {"entries": entries, "total": len(items or [])}


@router.post("/memory-search")
def memory_search(body: dict[str, Any]) -> dict[str, Any]:
    query = str(body.get("query") or "").strip()
    character_id = str(body.get("character_id") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query 不能为空")
    payload: dict[str, Any] = {"query": query, "top_k": 8}
    if character_id:
        payload["character_id"] = character_id
    result = _core_request("POST", "/v1/xijian/memory/search", payload)
    hits = []
    for hit in (result.get("data") if isinstance(result, dict) else []) or []:
        if not isinstance(hit, dict):
            continue
        entry = hit.get("entry") or {}
        hits.append(
            {
                "id": entry.get("id"),
                "content": entry.get("content") or "",
                "score": hit.get("score"),
                "importance": entry.get("importance") or "medium",
            }
        )
    return {"hits": hits}


@router.post("/stage-ticket")
def stage_ticket(body: dict[str, Any]) -> dict[str, Any]:
    character_id = str(body.get("character_id") or "").strip()
    world_id = str(body.get("world_id") or "").strip()
    if not character_id or not world_id:
        raise HTTPException(status_code=400, detail="character_id 与 world_id 都不能为空")
    try:
        issued = _core_request(
            "POST",
            "/v1/xijian/plugin/stage-ticket",
            {"character_id": character_id, "world_id": world_id},
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=503,
                detail="当前运行的隙间 Core 版本较旧，缺少舞台接口；请安装 XiJian v2.1.2 或更高版本并重启 Core。",
            ) from exc
        raise
    core = _resolve_core()
    params = urllib.parse.urlencode({"ticket": issued.get("ticket", ""), "character": character_id, "world": world_id})
    return {
        "stage_url": f"{core['url']}/stage#{params}",
        "ticket": issued.get("ticket"),
        "expires_in": issued.get("expires_in", 60),
    }


@router.post("/world-action")
def world_action(body: dict[str, Any]) -> dict[str, Any]:
    action = str(body.get("action") or "").strip()
    world_id = str(body.get("world_id") or "").strip()
    character_id = str(body.get("character_id") or "").strip()
    if not action:
        raise HTTPException(status_code=400, detail="action 不能为空")
    if not world_id:
        raise HTTPException(status_code=400, detail="world_id 不能为空")
    base: dict[str, Any] = {"world_id": world_id}
    if character_id:
        base["character_id"] = character_id
    result: Any
    if action == "set_weather":
        weather = str(body.get("weather") or "").strip().lower()
        if weather not in _ALLOWED_WEATHER:
            raise HTTPException(status_code=400, detail=f"未知天气：{weather}")
        result = _core_call_tool("world_patch_environment", {**base, "weather": weather})
    elif action == "set_time":
        time_of_day = body.get("time_of_day")
        if isinstance(time_of_day, str):
            time_of_day = int(time_of_day) if time_of_day.strip().isdigit() else None
        if not isinstance(time_of_day, (int, float)):
            raise HTTPException(status_code=400, detail="time_of_day 必须是 0..1439 的分钟数")
        result = _core_call_tool("world_patch_environment", {**base, "time_of_day": int(time_of_day)})
    elif action == "advance_time":
        minutes = body.get("minutes", 10)
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="minutes 必须是整数") from None
        if minutes == 0 or abs(minutes) > 60 * 24 * 30:
            raise HTTPException(status_code=400, detail="minutes 超出范围")
        result = _core_call_tool("world_advance_time", {**base, "minutes": minutes})
    elif action == "set_paused":
        result = _core_call_tool("world_patch_environment", {**base, "paused": bool(body.get("paused"))})
    elif action == "set_time_scale":
        raw_scale = body.get("time_scale")
        try:
            scale = float(raw_scale) if raw_scale is not None else 0.0
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="time_scale 必须是正数") from None
        if scale <= 0:
            raise HTTPException(status_code=400, detail="time_scale 必须是正数")
        result = _core_call_tool("world_patch_environment", {**base, "time_scale": scale})
    elif action == "move_character":
        location = str(body.get("location") or "").strip()
        if not location:
            raise HTTPException(status_code=400, detail="location 不能为空")
        result = _core_call_tool("world_move_character", {**base, "location": location})
    elif action == "emit_event":
        name = str(body.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="name 不能为空")
        args = {**base, "name": name}
        description = str(body.get("description") or "").strip()
        if description:
            args["description"] = description
        result = _core_call_tool("world_emit_event", args)
    else:
        raise HTTPException(status_code=400, detail=f"不支持的世界操作：{action}")
    return {"ok": True, "action": action, "result": result}


__all__ = ["router"]
