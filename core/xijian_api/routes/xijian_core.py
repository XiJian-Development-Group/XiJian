"""``/v1/xijian/core`` — 从 WebUI 请求重启 Core。

只在 Core 由 launchd 托管时工作；开发态直接返回 409，让用户回终端重启。
请求线程先回 202，再由后台线程延迟调用固定的 ``launchctl kickstart``，
绝不等待当前进程退出。
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid

from flask import Blueprint, jsonify, request

from xijian_api import webui
from xijian_api.routes.xijian_config import config_path
from xijian_api.errors import ApiError
from xijian_api.utils.log import get_logger

bp = Blueprint("xijian_core", __name__)

_LOGGER = get_logger()
LAUNCHD_LABEL = "com.skyc8266.xijian.core"
_LAUNCHCTL = "/bin/launchctl"

#: operation_id → {status, error, created_at}
_OPERATIONS: dict[str, dict] = {}
_LOCK = threading.Lock()


def managed_by_launchd() -> bool:
    """launchd 会给托管的进程设置 XPC_SERVICE_NAME。"""
    return os.environ.get("XPC_SERVICE_NAME") == LAUNCHD_LABEL


def _kickstart() -> subprocess.CompletedProcess:
    argv = [_LAUNCHCTL, "kickstart", "-k", f"gui/{os.getuid()}/{LAUNCHD_LABEL}"]
    return subprocess.run(argv, capture_output=True, text=True, timeout=15)


def _run_restart(operation_id: str) -> None:
    try:
        result = _kickstart()
    except Exception as exc:  # noqa: BLE001 - 把任何失败写回状态
        error = str(exc)
        _LOGGER.error("Core 重启失败：%s", error)
        with _LOCK:
            _OPERATIONS[operation_id] = {
                "status": "failed",
                "error": error,
                "created_at": time.time(),
            }
        return
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:500]
        _LOGGER.error("Core 重启失败：launchctl 退出码 %s %s", result.returncode, detail)
        with _LOCK:
            _OPERATIONS[operation_id] = {
                "status": "failed",
                "error": detail or f"launchctl exited {result.returncode}",
                "created_at": time.time(),
            }
        return
    _LOGGER.info("Core 重启已交给 launchd")


def _schedule(operation_id: str, delay: float = 0.8) -> None:
    timer = threading.Timer(delay, _run_restart, args=(operation_id,))
    timer.daemon = True
    timer.start()


def _prune() -> None:
    cutoff = time.time() - 600
    with _LOCK:
        expired = [key for key, item in _OPERATIONS.items() if item["created_at"] < cutoff]
        for key in expired:
            _OPERATIONS.pop(key, None)


@bp.get("/v1/xijian/core/info")
def core_info():
    """设置页「数据与备份」要用的路径与版本。"""
    from xijian_api._version import CORE_VERSION_NORMALIZED
    from xijian_api.config import API_VERSION
    from xijian_api.runtime import default_log_dir, default_storage_dir

    storage = default_storage_dir()
    return jsonify(
        {
            "core_version": CORE_VERSION_NORMALIZED,
            "api_version": API_VERSION,
            "data_path": str(storage),
            "log_path": str(default_log_dir()),
            "config_path": str(config_path()) if config_path() else None,
            "launchd_managed": managed_by_launchd(),
            "pid": os.getpid(),
        }
    )


@bp.post("/v1/xijian/core/restart")
def restart_core():
    """请求重启 Core。返回 202 表示已排队，不代表已经重启完成。"""
    if not webui.is_loopback(request.remote_addr):
        raise ApiError(403, "只允许本机请求重启 Core", "permission_error", code="loopback_required")
    if not managed_by_launchd():
        raise ApiError(
            409,
            "当前 Core 不是由 launchd 启动的，无法从网页重启。请在启动它的终端里重新运行。",
            "invalid_request_error",
            code="restart_requires_launchd",
        )

    _prune()
    operation_id = "op_" + uuid.uuid4().hex[:16]
    with _LOCK:
        _OPERATIONS[operation_id] = {
            "status": "scheduled",
            "error": None,
            "created_at": time.time(),
        }
    _schedule(operation_id)
    return jsonify({"operation_id": operation_id, "status": "scheduled"}), 202


@bp.get("/v1/xijian/core/restart/<operation_id>")
def restart_status(operation_id: str):
    with _LOCK:
        item = _OPERATIONS.get(operation_id)
    if item is None:
        raise ApiError(404, "找不到这个重启操作", "not_found_error", code="operation_not_found")
    return jsonify(
        {
            "operation_id": operation_id,
            "status": item["status"],
            "error": item["error"],
        }
    )


__all__ = ["bp", "LAUNCHD_LABEL", "managed_by_launchd"]
