"""Core → Agent 的本机调用。

Agent 是一个很小的原生进程，负责通知、屏幕与输入这些 Python 做不到的事。
它把端口写进 ``tmp/xijian_agent.json``；Core 按这个文件找到它，用同一个
Bearer token 调用。Agent 不在时所有调用都安静地失败，不影响主流程。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from xijian_api import auth
from xijian_api.runtime import default_tmp_dir
from xijian_api.utils.log import get_logger

_LOGGER = get_logger()

_TIMEOUT = 2.0


def discovery_path() -> Path:
    return default_tmp_dir() / "xijian_agent.json"


def read_discovery() -> dict | None:
    try:
        return json.loads(discovery_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def base_url() -> str | None:
    """返回 Agent 的 base URL；不在运行则 ``None``。"""
    info = read_discovery()
    if not info:
        return None
    port = info.get("port")
    if not isinstance(port, int) or port <= 0:
        return None
    if not _pid_alive(int(info.get("pid", 0) or 0)):
        return None
    return f"http://127.0.0.1:{port}"


def _request(path: str, payload: dict | None = None, method: str | None = None) -> dict | None:
    root = base_url()
    if root is None:
        return None
    token = auth.get_token()
    if not token:
        return None
    data = None
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"{root}{path}",
        data=data,
        headers=headers,
        method=method or ("POST" if payload is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            body = response.read().decode("utf-8", errors="replace")
            return json.loads(body) if body else {}
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
        _LOGGER.debug("agent 调用失败 %s: %s", path, exc)
        return None


def status() -> dict:
    """返回 ``{"running": bool, "discovery": ..., "health": ...}``。"""
    info = read_discovery()
    health = _request("/healthz") if base_url() else None
    return {
        "running": health is not None,
        "discovery": info,
        "health": health,
    }


def notify(title: str, body: str = "", subtitle: str | None = None) -> bool:
    """请 Agent 发一条系统通知。Agent 不在或没授权时返回 ``False``。"""
    payload = {"title": title, "body": body}
    if subtitle:
        payload["subtitle"] = subtitle
    result = _request("/v1/agent/notify", payload)
    return bool(result and result.get("queued"))


def set_wallpaper(path: str) -> dict | None:
    """把桌面壁纸换成给定图片；失败（文件不存在、Agent 不在）返回 ``None``。"""
    return _request("/v1/agent/wallpaper", {"path": path})


def clear_wallpaper() -> dict | None:
    """恢复到设置前的壁纸。"""
    return _request("/v1/agent/wallpaper", method="DELETE")


def pet_show(spec: dict) -> dict | None:
    """在桌面上显示一个角色；``name`` 必填。"""
    return _request("/v1/agent/pet", spec)


def pet_hide() -> dict | None:
    """收起桌面上的角色。"""
    return _request("/v1/agent/pet", method="DELETE")


def pet_status() -> dict | None:
    return _request("/v1/agent/pet")


__all__ = [
    "base_url",
    "clear_wallpaper",
    "discovery_path",
    "notify",
    "pet_hide",
    "pet_show",
    "pet_status",
    "read_discovery",
    "set_wallpaper",
    "status",
]
