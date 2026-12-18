"""Logical world clock — advances ``time_of_day`` on its own.
逻辑世界时钟 — 自行推进 ``time_of_day``。

Design §4.4: before v2 the only thing that could move a world's clock
was the director (one AI call every 300 s), so a world nobody directed
sat at 12:00 forever.  This module gives every world a real clock:

设计 §4.4：v2 之前唯一能推动世界时钟的是导演（每 300 秒一次 AI 调用），
所以没人跑导演的世界永远停在 12:00。本模块给每个世界一个真正的时钟：

* Clock state lives on the ``world_environment`` row as ``day`` /
  ``season`` / ``time_scale`` / ``last_clock_tick_at`` / ``paused``.
  时钟状态落在 ``world_environment`` 行上的 ``day`` / ``season`` /
  ``time_scale`` / ``last_clock_tick_at`` / ``paused``。
* Each tick advances ``time_of_day`` by
  ``elapsed_seconds * time_scale / 60`` world minutes; crossing 1440
  bumps ``day`` and rolls the season every 30 days.
  每次 tick 按 ``elapsed_seconds * time_scale / 60`` 世界分钟推进
  ``time_of_day``；越过 1440 则 ``day`` 加一，季节每 30 天轮换。
* ``paused`` worlds and worlds that are not ``is_active`` do not
  advance, but their ``last_clock_tick_at`` is still refreshed so a
  paused world does not jump when it resumes.
  ``paused`` 与非 ``is_active`` 的世界不推进，但 ``last_clock_tick_at``
  仍会刷新，使暂停的世界恢复时不会一次性跳过一大段。

Scheduler contract (same three pieces as the other background threads):
scheduler 契约（与其它后台线程相同的三件套）：

* ``XIJIAN_WORLD_CLOCK=0`` disables the thread (the test suite sets it).
* ``XIJIAN_WORLD_CLOCK_SECONDS`` overrides the 5 s interval.
* ``start()`` / ``stop()`` / ``status()``; ``seed_default()`` is the
  idempotent entry point called by ``stubs.seed_all``.
"""

from __future__ import annotations

import logging
import math
import os
import threading
from typing import Any

from xijian_api.stubs import state
from xijian_api.stubs import world_environment
from xijian_api.utils.time import now_ts


_LOGGER = logging.getLogger("xijian_api.world_clock")

#: Environment flags / interval knobs.
#: 环境变量开关与间隔参数。
ENV_FLAG = "XIJIAN_WORLD_CLOCK"
INTERVAL_ENV = "XIJIAN_WORLD_CLOCK_SECONDS"
DEFAULT_INTERVAL_SECONDS = 5

#: Minutes in one logical day.
#: 一个逻辑日的分钟数。
MINUTES_PER_DAY = 1440

_TICK_THREAD: threading.Thread | None = None
_TICK_STOP = threading.Event()
_TICK_LOCK = threading.Lock()


def _time_scale(record: dict) -> float:
    """Return a usable ``time_scale`` from a record (fallback to default).
    从记录中取可用的 ``time_scale``（异常时回退默认值）。
    """
    raw = record.get("time_scale")
    if raw is None:
        return world_environment.DEFAULT_TIME_SCALE
    try:
        scale = float(raw)
    except (TypeError, ValueError):
        return world_environment.DEFAULT_TIME_SCALE
    if not math.isfinite(scale) or scale <= 0:
        return world_environment.DEFAULT_TIME_SCALE
    return scale


def tick_world(world_id: str, *, now: float | None = None) -> dict[str, Any] | None:
    """Advance one world's logical clock by the elapsed wall time.

    Returns a summary dict, or ``None`` when the world does not exist.
    The first call after a fresh record only records the baseline
    (``last_clock_tick_at``) so a newly created world starts at 12:00
    instead of jumping by the age of the timestamp.
    按经过的墙钟时间推进一个世界的逻辑时钟。

    返回摘要字典；世界不存在时返回 ``None``。新记录上的首次调用只记录
    基线（``last_clock_tick_at``），使新创建的世界从 12:00 开始，
    而不是按时间戳的年龄跳跃。
    """
    with world_environment.state_lock():
        world = state.worlds.get(world_id)
        if world is None:
            return None
        record = world_environment.ensure_environment(world_id)
        before = world_environment.environment_payload(record)
        timestamp = float(now) if now is not None else float(now_ts())
        last = record.get("last_clock_tick_at")
        record["last_clock_tick_at"] = timestamp
        advanced = False

        active = bool(world.get("is_active", True))
        paused = bool(record.get("paused"))
        if active and not paused and last is not None:
            try:
                last_ts = float(last)
            except (TypeError, ValueError):
                last_ts = timestamp
            elapsed_seconds = timestamp - last_ts
            if elapsed_seconds > 0:
                elapsed_minutes = elapsed_seconds * _time_scale(record) / 60.0
                if elapsed_minutes > 0:
                    day = int(record.get("day") or world_environment.DEFAULT_DAY)
                    # ``time_of_day`` stays an integer minute so the WebUI
                    # clock formatting (``minutes % 60``) and the chat prompt
                    # keep working; the sub-minute remainder accumulates in
                    # ``clock_fraction_minutes`` until it makes a whole minute.
                    # ``time_of_day`` 保持整数分钟，前端时刻格式化
                    # （``minutes % 60``）与聊天提示词才能继续用；不足一分钟的
                    # 余量累积在 ``clock_fraction_minutes`` 里，凑满再进位。
                    fraction = float(record.get("clock_fraction_minutes") or 0.0)
                    accumulated = fraction + elapsed_minutes
                    whole_minutes = int(accumulated)
                    fraction = accumulated - whole_minutes
                    total = int(record.get("time_of_day") or 0) + whole_minutes
                    gained_days, remainder = divmod(total, MINUTES_PER_DAY)
                    if gained_days:
                        day += gained_days
                        record["day"] = day
                        record["season"] = world_environment.season_for_day(day)
                    record["time_of_day"] = remainder
                    record["clock_fraction_minutes"] = fraction
                    record["light_level"] = world_environment._light_from_time(remainder)
                    record["updated_at"] = int(timestamp)
                    advanced = True

        state.world_environment[world_id] = record
        changed = advanced and world_environment.environment_payload(record) != before
        summary = {
            "world_id": world_id,
            "advanced": advanced,
            "time_of_day": record.get("time_of_day"),
            "day": record.get("day"),
            "season": record.get("season"),
            "paused": bool(record.get("paused")),
            "last_clock_tick_at": timestamp,
        }
    # Broadcast outside the lock: a slow WS client must not stall ticks.
    # 在锁外广播：慢的 WS 客户端不能拖住 tick。
    if changed:
        world_environment.publish_environment_changed(world_id, record)
    return summary


def advance_world(world_id: str, minutes: float, *, now: float | None = None) -> dict[str, Any] | None:
    """Advance a world's logical clock by an explicit number of world minutes.

    Unlike ``tick_world`` this does not depend on wall-clock elapsed time, so
    an agent can make a character sleep through the night, skip a journey, or
    pull the clock back for a flashback. Crossing midnight rolls the day and
    season exactly like a normal tick, and an observable change broadcasts
    ``world.environment.changed``. Returns ``None`` when the world is missing.

    按显式世界分钟数推进逻辑时钟，不依赖墙钟间隔；角色可用它过夜、赶路或
    回放闪回。跨日与季节轮换沿用普通 tick 的规则，可观察变化照常广播。
    world 不存在时返回 ``None``。
    """
    try:
        delta = float(minutes)
    except (TypeError, ValueError):
        raise ValueError("minutes must be a number") from None
    if not math.isfinite(delta):
        raise ValueError("minutes must be finite")
    with world_environment.state_lock():
        world = state.worlds.get(world_id)
        if world is None:
            return None
        record = world_environment.ensure_environment(world_id)
        before = world_environment.environment_payload(record)
        timestamp = float(now) if now is not None else float(now_ts())
        accumulated = float(record.get("clock_fraction_minutes") or 0.0) + delta
        whole_minutes = math.floor(accumulated)
        fraction = accumulated - whole_minutes
        day = int(record.get("day") or world_environment.DEFAULT_DAY)
        total = int(record.get("time_of_day") or 0) + whole_minutes
        gained_days, remainder = divmod(total, MINUTES_PER_DAY)
        new_day = day + gained_days
        if new_day < 1:
            raise ValueError("cannot advance before day 1")
        if whole_minutes:
            record["day"] = new_day
            record["season"] = world_environment.season_for_day(new_day)
            record["time_of_day"] = remainder
            record["clock_fraction_minutes"] = fraction
            record["light_level"] = world_environment._light_from_time(remainder)
            record["updated_at"] = int(timestamp)
        record["last_clock_tick_at"] = timestamp
        state.world_environment[world_id] = record
        changed = whole_minutes != 0 and world_environment.environment_payload(record) != before
        summary = {
            "world_id": world_id,
            "advanced": whole_minutes != 0,
            "minutes_delta": delta,
            "time_of_day": record.get("time_of_day"),
            "day": record.get("day"),
            "season": record.get("season"),
            "paused": bool(record.get("paused")),
        }
    if changed:
        world_environment.publish_environment_changed(world_id, record)
    return summary


def tick_all(*, now: float | None = None) -> list[dict[str, Any]]:
    """Tick every world once; return the per-world summaries.
    对每个世界 tick 一次；返回逐世界摘要。
    """
    summaries: list[dict[str, Any]] = []
    for world_id in list(state.worlds.keys()):
        try:
            summary = tick_world(world_id, now=now)
        except Exception as exc:  # noqa: BLE001 - one bad world must not stop the rest
            _LOGGER.warning("world clock tick failed for %s: %s", world_id, exc)
            continue
        if summary is not None:
            summaries.append(summary)
    return summaries


# ---------------------------------------------------------------------------
# Scheduler
# 调度器
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    """Read the tick interval from the environment (min 1 s).
    从环境变量读取 tick 间隔（最小 1 秒）。
    """
    raw = os.environ.get(INTERVAL_ENV, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_INTERVAL_SECONDS)
    return max(1.0, value)


def _loop() -> None:
    while not _TICK_STOP.wait(_current_interval()):
        try:
            tick_all()
        except Exception as exc:  # noqa: BLE001 - the loop must survive one bad tick
            _LOGGER.warning("world clock scheduler tick failed: %s", exc)


def start() -> dict[str, Any]:
    """Start the clock thread unless ``XIJIAN_WORLD_CLOCK=0``.
    启动时钟线程，``XIJIAN_WORLD_CLOCK=0`` 时返回未启动。
    """
    global _TICK_THREAD
    if os.environ.get(ENV_FLAG) == "0":
        return {"started": False, "reason": "disabled_by_env"}
    with _TICK_LOCK:
        if _TICK_THREAD is not None and _TICK_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        _TICK_STOP.clear()
        _TICK_THREAD = threading.Thread(
            target=_loop, name="xijian-world-clock", daemon=True
        )
        _TICK_THREAD.start()
    return {"started": True, "interval_s": _current_interval()}


def stop() -> dict[str, Any]:
    """Stop the clock thread and wait briefly for it to exit.
    停止时钟线程并短暂等待其退出。
    """
    global _TICK_THREAD
    with _TICK_LOCK:
        _TICK_STOP.set()
        thread = _TICK_THREAD
        _TICK_THREAD = None
    if thread is not None:
        thread.join(timeout=1.0)
    return {"stopped": True}


def status() -> dict[str, Any]:
    """Return the scheduler status snapshot.
    返回调度器状态快照。
    """
    with _TICK_LOCK:
        running = _TICK_THREAD is not None and _TICK_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "enabled_by_env": os.environ.get(ENV_FLAG) != "0",
    }


def start_scheduler() -> dict[str, Any]:
    """Alias of :func:`start`, matching the other schedulers' naming.
    :func:`start` 的别名，与其它调度器命名一致。
    """
    return start()


def stop_scheduler() -> dict[str, Any]:
    """Alias of :func:`stop`, matching the other schedulers' naming.
    :func:`stop` 的别名，与其它调度器命名一致。
    """
    return stop()


def scheduler_status() -> dict[str, Any]:
    """Alias of :func:`status`, matching the other schedulers' naming.
    :func:`status` 的别名，与其它调度器命名一致。
    """
    return status()


def seed_default() -> None:
    """Start the clock thread (env-gated); idempotent.
    启动时钟线程（受环境变量门控）；幂等。
    """
    if os.environ.get(ENV_FLAG) != "0":
        start()


def reset_for_testing() -> None:
    """Stop the clock thread so tests start from a clean scheduler.
    停止时钟线程，使测试从干净的调度器状态开始。
    """
    stop()


__all__ = [
    "ENV_FLAG",
    "INTERVAL_ENV",
    "DEFAULT_INTERVAL_SECONDS",
    "MINUTES_PER_DAY",
    "tick_world",
    "tick_all",
    "start",
    "stop",
    "status",
    "start_scheduler",
    "stop_scheduler",
    "scheduler_status",
    "seed_default",
    "reset_for_testing",
]
