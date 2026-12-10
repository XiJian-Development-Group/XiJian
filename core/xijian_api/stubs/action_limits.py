"""桌面动作限流与熔断（A8 / A5.2 之间的那一层）。

安全规则（``mcp_rules``）管的是「这个动作允不允许做」，这里管的是「短时间
内能做多少次」和「客户端是不是已经坏了」。

三件事：

* **每小时配额** — 全局与每个世界各一条滑动窗口。角色突发想开十个网站，
  配额到头就拒，模型收到明确理由，而不是队列越积越长。
* **连续失败熔断** — 客户端连续回报 N 次 ``failed`` 就打开熔断，冷却期内
  拒绝新动作。最常见的原因是缺辅助功能权限、浏览器没开 AppleScript 开关：
  这种情况下继续排队只是把同样的失败重放几十遍。
* **观测** — ``status()`` 给出当前用量、剩余配额、熔断状态，界面和排查都能用。

环境变量（测试默认全关配额、不熔断）：

* ``XIJIAN_DESKTOP_HOURLY_LIMIT`` — 全局每小时上限，0 表示不限
* ``XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT`` — 每世界上限，0 表示不限
* ``XIJIAN_DESKTOP_FAILURE_THRESHOLD`` — 连续失败多少次熔断，0 表示不熔断
* ``XIJIAN_DESKTOP_CIRCUIT_COOLDOWN`` — 熔断冷却秒数
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

DEFAULT_HOURLY_LIMIT = 60
DEFAULT_WORLD_HOURLY_LIMIT = 30
DEFAULT_FAILURE_THRESHOLD = 5
DEFAULT_COOLDOWN_SECONDS = 300
WINDOW_SECONDS = 3600

_LOCK = threading.Lock()

#: 全局入队时间戳（滑动窗口）
_GLOBAL_HITS: list[float] = []
#: world_id -> 入队时间戳
_WORLD_HITS: dict[str, list[float]] = {}
#: 连续失败计数（全局；客户端只有一个，按世界分反而看不清「坏了」）
_CONSECUTIVE_FAILURES = 0
#: 熔断到期时间（epoch 秒），0 表示关闭
_CIRCUIT_OPEN_UNTIL = 0.0
#: 最近一次拒绝的原因，方便排查
_LAST_REJECT: dict[str, Any] | None = None


class ActionLimitError(RuntimeError):
    """配额用完或熔断打开。``reason`` 直接回给模型。"""

    def __init__(self, reason: str, *, scope: str, retry_after_s: float = 0.0):
        super().__init__(reason)
        self.reason = reason
        self.scope = scope
        self.retry_after_s = retry_after_s


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return default


def hourly_limit() -> int:
    return _env_int("XIJIAN_DESKTOP_HOURLY_LIMIT", DEFAULT_HOURLY_LIMIT)


def world_hourly_limit() -> int:
    return _env_int("XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT", DEFAULT_WORLD_HOURLY_LIMIT)


def failure_threshold() -> int:
    return _env_int("XIJIAN_DESKTOP_FAILURE_THRESHOLD", DEFAULT_FAILURE_THRESHOLD)


def cooldown_seconds() -> float:
    return float(_env_int("XIJIAN_DESKTOP_CIRCUIT_COOLDOWN", DEFAULT_COOLDOWN_SECONDS))


def _prune(bucket: list[float], now: float) -> None:
    cutoff = now - WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)


def check_allow(kind: str, *, world_id: str | None = None, now: float | None = None) -> None:
    """入队前调用。超配额或熔断打开时抛 :class:`ActionLimitError`。"""
    global _LAST_REJECT
    ts = time.time() if now is None else float(now)

    with _LOCK:
        if _CIRCUIT_OPEN_UNTIL > ts:
            remaining = _CIRCUIT_OPEN_UNTIL - ts
            error = ActionLimitError(
                f"桌面客户端连续失败 {_CONSECUTIVE_FAILURES} 次，已熔断 "
                f"{int(remaining)} 秒；先修好权限或环境再试",
                scope="circuit",
                retry_after_s=remaining,
            )
            _LAST_REJECT = {
                "scope": "circuit",
                "reason": error.reason,
                "at": ts,
                "kind": kind,
            }
            raise error

        limit = hourly_limit()
        if limit:
            _prune(_GLOBAL_HITS, ts)
            if len(_GLOBAL_HITS) >= limit:
                error = ActionLimitError(
                    f"本小时桌面动作已达上限 {limit} 次；请等一会儿再做",
                    scope="global",
                    retry_after_s=_GLOBAL_HITS[0] + WINDOW_SECONDS - ts,
                )
                _LAST_REJECT = {
                    "scope": "global",
                    "reason": error.reason,
                    "at": ts,
                    "kind": kind,
                }
                raise error

        if world_id:
            world_limit = world_hourly_limit()
            if world_limit:
                bucket = _WORLD_HITS.setdefault(world_id, [])
                _prune(bucket, ts)
                if len(bucket) >= world_limit:
                    error = ActionLimitError(
                        f"这个世界本小时已用掉 {world_limit} 次桌面动作；请等一会儿",
                        scope="world",
                        retry_after_s=bucket[0] + WINDOW_SECONDS - ts,
                    )
                    _LAST_REJECT = {
                        "scope": "world",
                        "reason": error.reason,
                        "at": ts,
                        "kind": kind,
                    }
                    raise error


def record_enqueued(*, world_id: str | None = None, now: float | None = None) -> None:
    """真正入队成功后记账。"""
    ts = time.time() if now is None else float(now)
    with _LOCK:
        _GLOBAL_HITS.append(ts)
        if world_id:
            _WORLD_HITS.setdefault(world_id, []).append(ts)


def record_result(ok: bool, *, now: float | None = None) -> None:
    """客户端回写结果后调用：成功清零连续失败，失败累加并按阈值熔断。"""
    global _CONSECUTIVE_FAILURES, _CIRCUIT_OPEN_UNTIL
    ts = time.time() if now is None else float(now)
    with _LOCK:
        if ok:
            _CONSECUTIVE_FAILURES = 0
            _CIRCUIT_OPEN_UNTIL = 0.0
            return
        _CONSECUTIVE_FAILURES += 1
        threshold = failure_threshold()
        if threshold and _CONSECUTIVE_FAILURES >= threshold:
            _CIRCUIT_OPEN_UNTIL = ts + cooldown_seconds()


def status(now: float | None = None) -> dict[str, Any]:
    """当前用量与熔断状态。"""
    ts = time.time() if now is None else float(now)
    with _LOCK:
        _prune(_GLOBAL_HITS, ts)
        world_usage: dict[str, int] = {}
        for world_id, bucket in _WORLD_HITS.items():
            _prune(bucket, ts)
            if bucket:
                world_usage[world_id] = len(bucket)
        limit = hourly_limit()
        world_limit = world_hourly_limit()
        return {
            "hourly": {
                "used": len(_GLOBAL_HITS),
                "limit": limit,
                "remaining": max(0, limit - len(_GLOBAL_HITS)) if limit else None,
            },
            "worlds": {
                "limit": world_limit,
                "usage": world_usage,
            },
            "circuit": {
                "open": _CIRCUIT_OPEN_UNTIL > ts,
                "retry_after_s": max(0.0, _CIRCUIT_OPEN_UNTIL - ts),
                "consecutive_failures": _CONSECUTIVE_FAILURES,
                "failure_threshold": failure_threshold(),
                "cooldown_s": cooldown_seconds(),
            },
            "last_reject": _LAST_REJECT,
        }


def reset_for_testing() -> None:
    global _CONSECUTIVE_FAILURES, _CIRCUIT_OPEN_UNTIL, _LAST_REJECT
    with _LOCK:
        _GLOBAL_HITS.clear()
        _WORLD_HITS.clear()
        _CONSECUTIVE_FAILURES = 0
        _CIRCUIT_OPEN_UNTIL = 0.0
        _LAST_REJECT = None


__all__ = [
    "ActionLimitError",
    "DEFAULT_HOURLY_LIMIT",
    "check_allow",
    "cooldown_seconds",
    "failure_threshold",
    "hourly_limit",
    "record_enqueued",
    "record_result",
    "reset_for_testing",
    "status",
    "world_hourly_limit",
]
