"""Stub world-economy-state service — A4.4 in the function list v2.

Per-world macro state.  Tracks the inflation rate / liquidity
index that the orchestrator uses to drive "seasonal" price
swings, plus the per-world policy toggles (allow_illegal,
allow_overdraft) that AC-3 cares about.

Data model (mirrors §A4.4 SQL schema)
======================================

* ``world_id``        — PK
* ``inflation_rate``  — float; positive means prices are rising
                          (e.g. ``0.05`` = 5% per tick).  Negative
                          is "deflation" (rare, mostly a sanity
                          bound).  Locked to [-0.5, +0.5] — anything
                          outside that range is almost certainly
                          a misconfiguration.
* ``liquidity_index`` — float in [0.5, 2.0]; 1.0 is "normal"
                          money supply.  >1 means the world is
                          flush (NPCs buy more); <1 means tight
                          (NPCs sell off).
* ``last_tick_at``    — unix timestamp of the last macro tick
* ``allow_illegal``   — bool (AC-3); default false.
* ``allow_overdraft`` — bool (spec boundary); default false.
* ``created_at``      — first-materialise timestamp
* ``updated_at``      — last-mutation timestamp

The spec doesn't explicitly require a separate toggle for
``allow_illegal`` and ``allow_overdraft`` — they live here
because the orchestrator needs them on every transaction, and
hitting the :mod:`xijian_api.stubs.world_audit` log for them
would be a per-tx cost.

Cascading
=========

When a world is deleted, the :mod:`xijian_api.stubs.worlds`
module's reset flow calls :func:`delete` to wipe this record
(we don't keep it as a tombstone — the audit log has the trace).

Global tick / 全局 tick
======================

:func:`tick_economy` is the scheduler-facing entry point (design §4.9): every
ten minutes it prices the last ten minutes of trading per world and updates
``inflation_rate`` / ``liquidity_index`` in bulk.  It complements — it does
not replace — the per-world :func:`tick`, which callers drive with an explicit
``volume_delta``.
:func:`tick_economy` 是调度器入口（设计 §4.9）：每十分钟按最近十分钟的
交易量为每个世界定价，批量更新 ``inflation_rate`` / ``liquidity_index``。
它与按世界手动触发的 :func:`tick` 并存（后者由调用方显式给
``volume_delta``），不互相替代。
"""

from __future__ import annotations

import logging
import math
import os
import threading
from typing import Any

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_economy_state_id
from xijian_api.utils.time import now_ts


_LOGGER = logging.getLogger("xijian_api.world_economy_state")

#: Scheduler thread state — the same three-piece shape as every other tick.
#: 调度线程状态 —— 与其他 tick 相同的三件套形状。
_TICK_THREAD: threading.Thread | None = None
_TICK_STOP = threading.Event()
_TICK_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Default inflation rate — neutral.
DEFAULT_INFLATION_RATE = 0.0

#: Default liquidity — neutral "normal" money supply.
DEFAULT_LIQUIDITY_INDEX = 1.0

#: Inflation bounds.  +/- 50% per tick is the largest swing the
#: orchestrator will ever apply; anything outside is a misconfig.
MIN_INFLATION_RATE = -0.5
MAX_INFLATION_RATE = 0.5

#: Liquidity bounds.  0.5 = very tight, 2.0 = very flush.
MIN_LIQUIDITY_INDEX = 0.5
MAX_LIQUIDITY_INDEX = 2.0

#: Default macro tick interval.  Design §4.9 locks the economy tick at ten
#: minutes; operators can override the scheduler via the env flag.
#: 默认宏观 tick 间隔。设计 §4.9 把经济 tick 定在十分钟；运营可通过
#: 环境变量覆盖调度器。
DEFAULT_TICK_INTERVAL_SECONDS = 600.0

#: Macro tick threshold: when the rolling transaction volume
#: exceeds this, the orchestrator nudges the inflation up.
#: 0.0 disables volume-driven inflation.
DEFAULT_VOLUME_TRIGGER = 0.0

#: Scheduler env flags (same three-piece shape as every other tick).
#: 调度器环境变量（与其他 tick 相同的三件套形状）。
ECONOMY_TICK_ENV_FLAG = "XIJIAN_ECONOMY_TICK"
ECONOMY_TICK_ENV_SECONDS = "XIJIAN_ECONOMY_TICK_SECONDS"

#: Rolling window the global tick prices.  Ten minutes, matching the interval.
#: 全局 tick 定价的滚动窗口。十分钟，与间隔一致。
ECONOMY_WINDOW_SECONDS = 600.0

#: Design §4.9 formula coefficients.
#: 设计 §4.9 的公式系数。
INFLATION_VOLUME_COEFFICIENT = 0.02
LIQUIDITY_LOG_COEFFICIENT = 0.1

#: The baseline is an exponential moving average of the window volume so one
#: quiet or busy window does not redefine "normal" forever.
#: 基准量取窗口交易量的指数移动平均，避免一个冷清或繁忙的窗口把「正常」
#: 永久改写。
BASELINE_EMA_ALPHA = 0.3

#: Seasonal price factor per season.  Autumn is harvest/holiday demand, winter
#: is the quiet quarter.
#: 每个季节的价格因子。秋季是收获与节庆需求，冬季最冷清。
SEASON_PRICE_FACTORS: dict[str, float] = {
    "spring": 1.0,
    "summer": 1.05,
    "autumn": 1.15,
    "winter": 0.95,
}

#: Design §4.9 extreme-inflation threshold.  The stored rate is bounded by
#: :data:`MAX_INFLATION_RATE`, so the tick evaluates this against the
#: *projected* value before clamping: a single window that would otherwise
#: take the world past 500% is exactly the "economic collapse" case the
#: operator needs to see.
#: 设计 §4.9 的极端通胀阈值。存储的通胀率受 :data:`MAX_INFLATION_RATE`
#: 约束，所以 tick 在夹回之前对*预测值*判断：某个窗口本会把世界推到
#: 500% 以上，正是运营需要看到的「经济崩溃」情形。
EXTREME_INFLATION_THRESHOLD = 5.0

#: Audit action written when inflation goes extreme.
#: 通胀极端时写入的审计 action。
ECONOMY_WARNING_ACTION = "economy_warning"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class EconomyStateError(ValueError):
    """Raised on validation errors."""


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _validate_inflation(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EconomyStateError(
            "inflation_rate must be a number, got %s" % type(value).__name__
        )
    if math.isnan(value) or math.isinf(value):
        raise EconomyStateError("inflation_rate must be finite")
    if value < MIN_INFLATION_RATE or value > MAX_INFLATION_RATE:
        raise EconomyStateError(
            "inflation_rate must be in [%g, %g], got %g"
            % (MIN_INFLATION_RATE, MAX_INFLATION_RATE, value)
        )
    return round(float(value), 6)


def _validate_liquidity(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EconomyStateError(
            "liquidity_index must be a number, got %s" % type(value).__name__
        )
    if math.isnan(value) or math.isinf(value):
        raise EconomyStateError("liquidity_index must be finite")
    if value < MIN_LIQUIDITY_INDEX or value > MAX_LIQUIDITY_INDEX:
        raise EconomyStateError(
            "liquidity_index must be in [%g, %g], got %g"
            % (MIN_LIQUIDITY_INDEX, MAX_LIQUIDITY_INDEX, value)
        )
    return round(float(value), 6)


def _now_or(value: float | None) -> float:
    return float(value) if value is not None else now_ts()


# ---------------------------------------------------------------------------
# Lazy default
# ---------------------------------------------------------------------------


def _default_record(world_id: str) -> dict:
    timestamp = now_ts()
    return {
        "id": gen_economy_state_id(),
        "world_id": world_id,
        "inflation_rate": DEFAULT_INFLATION_RATE,
        "liquidity_index": DEFAULT_LIQUIDITY_INDEX,
        "last_tick_at": timestamp,
        "allow_illegal": False,
        "allow_overdraft": False,
        "created_at": timestamp,
        "updated_at": timestamp,
    }


def _worlds_get(world_id: str) -> dict | None:
    from xijian_api.stubs import worlds as worlds_stub
    return worlds_stub.get(world_id)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def get(world_id: str) -> dict | None:
    """Return the state record, materialising a default if missing.
    Returns ``None`` only when the world itself doesn't exist."""
    if _worlds_get(world_id) is None:
        return None
    record = state.world_economy_state.get(world_id)
    if record is None:
        record = _default_record(world_id)
        state.world_economy_state[world_id] = record
    return record


def update(world_id: str, patch: dict) -> dict | None:
    """Patch mutable state fields.  ``id`` and ``world_id`` and
    ``created_at`` are immutable.  ``last_tick_at`` is bumped
    automatically — callers don't need to set it."""
    record = get(world_id)
    if record is None:
        return None
    if "id" in patch or "world_id" in patch or "created_at" in patch:
        raise EconomyStateError("id, world_id, created_at are immutable")
    for key, value in patch.items():
        if key == "inflation_rate":
            record["inflation_rate"] = _validate_inflation(value)
        elif key == "liquidity_index":
            record["liquidity_index"] = _validate_liquidity(value)
        elif key in ("allow_illegal", "allow_overdraft"):
            if not isinstance(value, bool):
                raise EconomyStateError(
                    "%s must be a bool, got %s"
                    % (key, type(value).__name__)
                )
            record[key] = value
        elif key == "last_tick_at":
            if not isinstance(value, (int, float)):
                raise EconomyStateError("last_tick_at must be numeric")
            record["last_tick_at"] = float(value)
    record["updated_at"] = now_ts()
    return record


def delete(world_id: str) -> bool:
    """Drop the state record.  Called by the worlds reset flow."""
    return state.world_economy_state.pop(world_id, None) is not None


# ---------------------------------------------------------------------------
# Macro tick — economic simulation
# ---------------------------------------------------------------------------


def tick(
    world_id: str,
    *,
    volume_delta: float = 0.0,
    seasonal_factor: float = 0.0,
    now: float | None = None,
) -> dict | None:
    """Run one macro-state tick for ``world_id``.

    The tick adjusts ``inflation_rate`` and ``liquidity_index`` based
    on:

    * ``volume_delta``  — net transaction volume since the last
      tick (positive = more money moving = inflationary).
    * ``seasonal_factor`` — operator-provided nudge (e.g. a
      holiday that spikes demand).  Range [-0.1, +0.1] to keep
      one tick from causing extreme swings.

    The function is pure-ish: it touches ``state.world_economy_state``
    but doesn't write to any other bucket.  Bumps ``last_tick_at``
    on success.
    """
    record = get(world_id)
    if record is None:
        return None
    timestamp = _now_or(now)
    # Volume delta → inflation: +0.01 inflation per unit volume,
    # clamped to the inflation bounds.
    new_inflation = record["inflation_rate"] + (
        0.01 * float(volume_delta) + float(seasonal_factor)
    )
    # Liquidity: nudge back toward 1.0 by 10% of the gap — i.e.
    # mean-reverting.  This stops the world from drifting off to
    # extreme liquidity values over time.
    new_liquidity = record["liquidity_index"] + 0.1 * (
        1.0 - record["liquidity_index"]
    )
    record["inflation_rate"] = _validate_inflation(new_inflation)
    record["liquidity_index"] = _validate_liquidity(new_liquidity)
    record["last_tick_at"] = timestamp
    record["updated_at"] = timestamp
    return record


def _clamp_inflation(value: float) -> float:
    """Clamp into the record's inflation bounds, then validate.
    夹进记录的通胀边界后再校验。
    """
    return _validate_inflation(
        max(MIN_INFLATION_RATE, min(MAX_INFLATION_RATE, float(value)))
    )


def _clamp_liquidity(value: float) -> float:
    """Clamp into the record's liquidity bounds, then validate.
    夹进记录的流动性边界后再校验。
    """
    return _validate_liquidity(
        max(MIN_LIQUIDITY_INDEX, min(MAX_LIQUIDITY_INDEX, float(value)))
    )


def _next_baseline(volume: float, baseline: float) -> float:
    """Moving average of the window volume, with a floor of one unit.
    窗口交易量的移动平均，下限一个单位。

    The floor matters: a world with no trading for a few windows must not
    decay its baseline toward zero and then read any small purchase as
    hyperinflation.
    这个下限很关键：几个窗口没交易，基准量不能一路衰减到接近零，
    否则之后任何一笔小额购买都会被读成恶性通胀。
    """
    sample = max(float(volume), 1.0)
    return round(
        BASELINE_EMA_ALPHA * sample + (1.0 - BASELINE_EMA_ALPHA) * float(baseline), 6
    )


def _season_factor(world_id: str) -> float:
    """Price factor for the world's current season (1.0 when unknown).
    世界当前季节的价格因子（未知时 1.0）。
    """
    from xijian_api.stubs import world_environment

    env = state.world_environment.get(world_id) or {}
    season = env.get("season") or world_environment.DEFAULT_SEASON
    return float(SEASON_PRICE_FACTORS.get(season, 1.0))


def tick_economy(now: float | None = None) -> list[dict]:
    """Run one economy tick over every world that has something to price.
    对每个有可定价内容的世界跑一轮经济 tick。

    Design §4.9 formula, per world and per rolling ten-minute window:
    按设计 §4.9 的公式，逐世界、按十分钟滚动窗口：

    ``inflation_rate += 0.02 × (window_volume / baseline - 1) × season_factor``
    ``liquidity_index = clamp(1 + 0.1 × log(1 + txn_count), 0.5, 2.0)``

    The baseline is the moving average of the window volume; the first tick of
    a world seeds it from the current window, so it never invents a jump out
    of nothing, and the moving average has a one-unit floor so a long quiet
    stretch cannot turn the next small purchase into "hyperinflation".  The
    summary reports both numbers: ``baseline_used`` is the denominator the
    ratio was computed against, ``volume_baseline`` the value now stored.
    ``liquidity_index`` is clamped to the record contract
    ``[MIN_LIQUIDITY_INDEX, MAX_LIQUIDITY_INDEX]`` — design §4.9 writes a wider
    ``[0.1, 3.0]`` but values outside the record contract could never be
    stored, so the tighter bound wins.
    基准量取窗口交易量的移动平均；一个世界的第一轮用当前窗口播种，所以
    不会凭空造出跳变；移动平均带一个单位的下限，长时间冷清不会让下一笔
    小额购买变成「恶性通胀」。摘要同时给出两个数：``baseline_used`` 是
    计算比值用的分母，``volume_baseline`` 是落盘后的新基准量。
    ``liquidity_index`` 按记录契约 ``[MIN_LIQUIDITY_INDEX,
    MAX_LIQUIDITY_INDEX]`` 夹回 —— 设计 §4.9 写的 ``[0.1, 3.0]`` 更宽，
    但超出记录契约的值根本存不进去，以更紧的边界为准。

    Extreme inflation (projected value above
    :data:`EXTREME_INFLATION_THRESHOLD`) writes one ``world_audit`` entry with
    action ``economy_warning``; the stored rate is still clamped so a single
    bad window cannot corrupt the record.
    极端通胀（预测值超过 :data:`EXTREME_INFLATION_THRESHOLD`）写一条
    ``world_audit`` 记录，action 为 ``economy_warning``；存储的通胀率照旧
    夹回，避免一个坏窗口把记录写坏。

    Worlds with neither a state record nor any transaction in the window are
    skipped — nothing to price, nothing to persist.
    既没有状态记录、窗口内也没有任何交易的世界会被跳过 —— 没有可定价的
    东西，也不需要落盘。

    Returns one summary dict per ticked world (newest values included).
    返回每个被 tick 世界的摘要字典（含最新值）。
    """
    from xijian_api.stubs import world_audit

    timestamp = _now_or(now)
    window_start = timestamp - ECONOMY_WINDOW_SECONDS
    results: list[dict] = []
    for world_id in list(state.worlds.keys()):
        record = state.world_economy_state.get(world_id)
        window = [
            txn
            for txn in state.transactions.values()
            if txn.get("world_id") == world_id
            and float(txn.get("created_at") or 0.0) >= window_start
        ]
        if record is None and not window:
            continue
        if record is None:
            record = get(world_id)
            if record is None:
                continue

        volume = float(sum(float(txn.get("amount") or 0.0) for txn in window))
        count = len(window)
        baseline_raw = record.get("volume_baseline")
        if isinstance(baseline_raw, bool) or not isinstance(baseline_raw, (int, float)):
            baseline: float | None = None
        elif float(baseline_raw) <= 0:
            baseline = None
        else:
            baseline = float(baseline_raw)
        first_tick = baseline is None
        if first_tick:
            baseline = max(volume, 1.0)
            ratio = 0.0
        else:
            ratio = volume / baseline - 1.0

        seasonal = _season_factor(world_id)
        projected = (
            float(record["inflation_rate"])
            + INFLATION_VOLUME_COEFFICIENT * ratio * seasonal
        )
        warned = projected > EXTREME_INFLATION_THRESHOLD
        record["inflation_rate"] = _clamp_inflation(projected)
        record["liquidity_index"] = _clamp_liquidity(
            1.0 + LIQUIDITY_LOG_COEFFICIENT * math.log(1.0 + count)
        )
        record["volume_baseline"] = _next_baseline(volume, baseline)
        record["last_tick_at"] = timestamp
        record["updated_at"] = timestamp
        # DictDB returns the live record dict; mutate-then-assign is the
        # explicit write-back the store requires.
        # DictDB 返回的就是活记录；改完再赋值是存储层要求的显式落盘。
        state.world_economy_state[world_id] = record

        if warned:
            world_audit.record(
                world_id=world_id,
                action=ECONOMY_WARNING_ACTION,
                actor="scheduler",
                payload={
                    "inflation_rate": round(projected, 6),
                    "stored_inflation_rate": record["inflation_rate"],
                    "threshold": EXTREME_INFLATION_THRESHOLD,
                    "window_volume": round(volume, 6),
                    "volume_baseline": round(baseline, 6),
                    "season_factor": seasonal,
                },
                now=timestamp,
            )

        results.append(
            {
                "world_id": world_id,
                "inflation_rate": record["inflation_rate"],
                "liquidity_index": record["liquidity_index"],
                "window_volume": round(volume, 6),
                "transaction_count": count,
                "baseline_used": round(baseline, 6),
                "volume_baseline": record["volume_baseline"],
                "season_factor": seasonal,
                "warning": warned,
                "ticked_at": timestamp,
            }
        )
    return results


# ---------------------------------------------------------------------------
# Convenience — read-only accessors used by the orchestrator
# ---------------------------------------------------------------------------


def allow_illegal(world_id: str) -> bool:
    """True if the world allows NPC-initiated theft / scam."""
    record = get(world_id)
    if record is None:
        return False
    return bool(record.get("allow_illegal", False))


def allow_overdraft(world_id: str) -> bool:
    """True if wallets in this world may go negative."""
    record = get(world_id)
    if record is None:
        return False
    return bool(record.get("allow_overdraft", False))


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def seed_default() -> None:
    """Idempotent default-seed.
    幂等的默认播种。

    No default state — the stub materialises lazily on first :func:`get`.
    The only side effect is starting the global economy tick thread when
    ``XIJIAN_ECONOMY_TICK`` allows it (design §4.9).
    没有默认状态 —— 存根在首次 :func:`get` 时懒物化。唯一的副作用是在
    ``XIJIAN_ECONOMY_TICK`` 允许时启动全局经济 tick 线程（设计 §4.9）。
    """
    if os.environ.get(ECONOMY_TICK_ENV_FLAG) != "0":
        start_scheduler()
    return None


def reset_for_testing() -> None:
    """Stop the tick thread and drop every state record.
    停止 tick 线程并清空所有状态记录。
    """
    stop_scheduler()
    state.world_economy_state.clear()


# ---------------------------------------------------------------------------
# Scheduler / 调度（设计 §4.9 经济总系统 tick）
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    """Interval from the env flag, never below one minute.
    从环境变量取间隔，不低于一分钟。
    """
    raw = os.environ.get(ECONOMY_TICK_ENV_SECONDS, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_TICK_INTERVAL_SECONDS)
    return max(60.0, value)


def _loop() -> None:
    while not _TICK_STOP.wait(_current_interval()):
        try:
            tick_economy()
        except Exception as exc:  # noqa: BLE001 - one bad tick must not kill the thread
            _LOGGER.warning("economy tick failed: %s", exc)


def start_scheduler() -> dict[str, Any]:
    """Start the global economy tick thread (env-gated).  Idempotent.
    启动全局经济 tick 线程（受环境变量门控）。幂等。
    """
    global _TICK_THREAD
    if os.environ.get(ECONOMY_TICK_ENV_FLAG) == "0":
        return {"started": False, "reason": "disabled_by_env"}
    with _TICK_LOCK:
        if _TICK_THREAD is not None and _TICK_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        _TICK_STOP.clear()
        _TICK_THREAD = threading.Thread(
            target=_loop, name="xijian-economy-tick", daemon=True
        )
        _TICK_THREAD.start()
    return {"started": True, "interval_s": _current_interval()}


def stop_scheduler() -> dict[str, Any]:
    """Stop the tick thread and wait for it to leave its loop.
    停止 tick 线程并等它退出循环。
    """
    global _TICK_THREAD
    with _TICK_LOCK:
        _TICK_STOP.set()
        thread = _TICK_THREAD
        _TICK_THREAD = None
    if thread is not None:
        thread.join(timeout=1.0)
    return {"stopped": True}


def scheduler_status() -> dict[str, Any]:
    """Report whether the tick thread is alive and the effective interval.
    报告 tick 线程是否存活以及实际生效的间隔。
    """
    with _TICK_LOCK:
        running = _TICK_THREAD is not None and _TICK_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "enabled_by_env": os.environ.get(ECONOMY_TICK_ENV_FLAG) != "0",
    }


__all__ = [
    # Constants
    "DEFAULT_INFLATION_RATE", "DEFAULT_LIQUIDITY_INDEX",
    "MIN_INFLATION_RATE", "MAX_INFLATION_RATE",
    "MIN_LIQUIDITY_INDEX", "MAX_LIQUIDITY_INDEX",
    "DEFAULT_TICK_INTERVAL_SECONDS", "DEFAULT_VOLUME_TRIGGER",
    "ECONOMY_TICK_ENV_FLAG", "ECONOMY_TICK_ENV_SECONDS",
    "ECONOMY_WINDOW_SECONDS", "ECONOMY_WARNING_ACTION",
    "EXTREME_INFLATION_THRESHOLD",
    "INFLATION_VOLUME_COEFFICIENT", "LIQUIDITY_LOG_COEFFICIENT",
    "BASELINE_EMA_ALPHA", "SEASON_PRICE_FACTORS",
    # Errors
    "EconomyStateError",
    # Pure helpers
    "_validate_inflation", "_validate_liquidity",
    # CRUD
    "get", "update", "delete",
    # Macro tick
    "tick", "tick_economy",
    # Read-only accessors
    "allow_illegal", "allow_overdraft",
    # Scheduler
    "start_scheduler", "stop_scheduler", "scheduler_status",
    # Lifecycle
    "seed_default", "reset_for_testing",
]
