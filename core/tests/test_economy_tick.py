"""Design §4.9 — the global economy tick.
设计 §4.9 —— 经济总系统 tick。

Covers the scheduler-facing pieces of ``stubs.world_economy_state``:
覆盖 ``stubs.world_economy_state`` 中面向调度器的部分：

* :func:`tick_economy` — one pass over every world that has a state record or
  trading inside the rolling ten-minute window
* :func:`tick_economy` —— 每个有状态记录、或窗口内有交易的世界各跑一轮
* the design formula: inflation follows the volume/baseline ratio times the
  seasonal factor; liquidity follows ``1 + 0.1 × log(1 + txn_count)``
* 设计公式：通胀随交易量与基准量之比、再乘季节因子；流动性按
  ``1 + 0.1 × log(1 + 交易笔数)``
* clamping to the record contract, the extreme-inflation audit warning, and the
  env-gated scheduler three-piece
* 按记录契约夹回、极端通胀审计告警，以及受环境变量门控的调度三件套
"""

from __future__ import annotations

import math
import threading

import pytest

from xijian_api.stubs import state
from xijian_api.stubs import transactions as txn_stub
from xijian_api.stubs import world_audit
from xijian_api.stubs import world_economy_state as eco_stub
from xijian_api.stubs import world_environment
from xijian_api.stubs import worlds as worlds_stub


@pytest.fixture()
def world():
    record = worlds_stub.create(name="经济 tick 世界")
    yield record["id"]
    worlds_stub.delete(record["id"])


def _txn(world_id, amount, *, now):
    """Append one purchase transaction for the world.
    为世界追加一笔购买交易。
    """
    return txn_stub.record(
        world_id=world_id,
        from_kind="user",
        from_id="local",
        to_kind="npc",
        to_id="npc_1",
        currency_code="mora",
        amount=amount,
        kind="purchase",
        now=now,
    )


def _record(world_id):
    return state.world_economy_state[world_id]


# ---------------------------------------------------------------------------
# 公式
# ---------------------------------------------------------------------------


def test_first_tick_seeds_baseline_without_moving_inflation(world):
    _txn(world, 100, now=1000.0)

    results = eco_stub.tick_economy(now=1000.0)

    assert len(results) == 1
    summary = results[0]
    assert summary["world_id"] == world
    assert summary["inflation_rate"] == 0.0
    assert summary["volume_baseline"] == 100.0
    assert summary["window_volume"] == 100.0
    assert summary["transaction_count"] == 1
    assert summary["warning"] is False
    assert _record(world)["inflation_rate"] == 0.0
    assert _record(world)["last_tick_at"] == 1000.0


def test_inflation_follows_volume_ratio_times_season(world):
    _txn(world, 100, now=1000.0)
    eco_stub.tick_economy(now=1000.0)  # 基准量 = 100
    for amount in (100, 100, 100):
        _txn(world, amount, now=1200.0)

    results = eco_stub.tick_economy(now=1700.0)

    # ratio = 300 / 100 - 1 = 2；spring 因子 1.0；delta = 0.02 × 2 × 1.0
    assert results[0]["window_volume"] == 300.0
    assert results[0]["baseline_used"] == 100.0
    assert results[0]["volume_baseline"] == pytest.approx(160.0)
    assert results[0]["season_factor"] == 1.0
    assert results[0]["inflation_rate"] == pytest.approx(0.04)
    assert results[0]["warning"] is False


def test_autumn_season_scales_the_price_pressure(world):
    world_environment.patch_environment(world, {"season": "autumn"})
    _txn(world, 100, now=1000.0)
    eco_stub.tick_economy(now=1000.0)
    for amount in (100, 100, 100):
        _txn(world, amount, now=1200.0)

    results = eco_stub.tick_economy(now=1700.0)

    assert results[0]["season_factor"] == eco_stub.SEASON_PRICE_FACTORS["autumn"]
    assert results[0]["inflation_rate"] == pytest.approx(
        eco_stub.INFLATION_VOLUME_COEFFICIENT * 2.0 * eco_stub.SEASON_PRICE_FACTORS["autumn"]
    )


def test_liquidity_follows_the_log_of_the_transaction_count(world):
    eco_stub.get(world)  # 物化记录，让第一轮不必忽略世界
    for _ in range(10):
        _txn(world, 1, now=1000.0)

    results = eco_stub.tick_economy(now=1000.0)

    expected = 1.0 + eco_stub.LIQUIDITY_LOG_COEFFICIENT * math.log(11.0)
    assert results[0]["transaction_count"] == 10
    assert results[0]["liquidity_index"] == pytest.approx(expected)
    assert _record(world)["liquidity_index"] == pytest.approx(expected)


def test_no_transactions_means_neutral_liquidity(world):
    eco_stub.get(world)

    results = eco_stub.tick_economy(now=1000.0)

    assert results[0]["transaction_count"] == 0
    assert results[0]["liquidity_index"] == 1.0
    assert results[0]["inflation_rate"] == 0.0


def test_transactions_outside_the_window_are_ignored(world):
    eco_stub.get(world)
    _txn(world, 500, now=100.0)  # 1000 - 600 = 400，这笔在窗口之外

    results = eco_stub.tick_economy(now=1000.0)

    assert results[0]["window_volume"] == 0.0
    assert results[0]["transaction_count"] == 0


def test_baseline_is_a_moving_average(world):
    _txn(world, 100, now=1000.0)
    eco_stub.tick_economy(now=1000.0)  # 基准量 = 100
    _txn(world, 300, now=1200.0)

    eco_stub.tick_economy(now=1700.0)

    # EMA: 0.3 × 300 + 0.7 × 100 = 160
    assert _record(world)["volume_baseline"] == pytest.approx(160.0)


# ---------------------------------------------------------------------------
# 夹回
# ---------------------------------------------------------------------------


def test_negative_inflation_is_clamped_at_the_record_floor(world):
    _txn(world, 100, now=1000.0)
    eco_stub.tick_economy(now=1000.0)  # 基准量 = 100
    eco_stub.update(world, {"inflation_rate": -0.49})

    results = eco_stub.tick_economy(now=1700.0)  # 窗口内无交易 → ratio = -1

    assert results[0]["inflation_rate"] == eco_stub.MIN_INFLATION_RATE
    assert _record(world)["inflation_rate"] == eco_stub.MIN_INFLATION_RATE


def test_clamp_helpers_respect_the_record_contract():
    assert eco_stub._clamp_inflation(9.9) == eco_stub.MAX_INFLATION_RATE
    assert eco_stub._clamp_inflation(-9.9) == eco_stub.MIN_INFLATION_RATE
    assert eco_stub._clamp_liquidity(3.0) == eco_stub.MAX_LIQUIDITY_INDEX
    assert eco_stub._clamp_liquidity(0.1) == eco_stub.MIN_LIQUIDITY_INDEX


# ---------------------------------------------------------------------------
# 极端通胀
# ---------------------------------------------------------------------------


def test_extreme_inflation_writes_an_audit_warning(world):
    eco_stub.get(world)
    eco_stub.tick_economy(now=1000.0)  # 基准量 = 1.0（空窗口的下限）
    _txn(world, 300, now=1700.0)  # 上一轮把基准量钉在 1.0

    results = eco_stub.tick_economy(now=1700.0)

    # ratio = 300 / 1 - 1 = 299；delta = 0.02 × 299 = 5.98 > 5.0
    assert results[0]["warning"] is True
    assert results[0]["inflation_rate"] == eco_stub.MAX_INFLATION_RATE
    rows = world_audit.list_log(world_id=world, action="economy_warning")
    assert len(rows) == 1
    assert rows[0]["actor"] == "scheduler"
    assert rows[0]["payload"]["threshold"] == eco_stub.EXTREME_INFLATION_THRESHOLD
    assert rows[0]["payload"]["inflation_rate"] == pytest.approx(5.98)
    assert rows[0]["payload"]["stored_inflation_rate"] == eco_stub.MAX_INFLATION_RATE


def test_normal_inflation_does_not_write_a_warning(world):
    _txn(world, 100, now=1000.0)
    eco_stub.tick_economy(now=1000.0)
    _txn(world, 130, now=1200.0)

    results = eco_stub.tick_economy(now=1700.0)

    assert results[0]["warning"] is False
    assert world_audit.list_log(world_id=world, action="economy_warning") == []


# ---------------------------------------------------------------------------
# 跳过与落盘
# ---------------------------------------------------------------------------


def test_worlds_with_nothing_to_price_are_skipped(world):
    assert eco_stub.tick_economy(now=1000.0) == []
    assert state.world_economy_state.get(world) is None


def test_record_is_written_back_to_the_store(world):
    eco_stub.get(world)
    _txn(world, 50, now=1000.0)

    eco_stub.tick_economy(now=1000.0)

    stored = state.world_economy_state[world]
    assert stored["last_tick_at"] == 1000.0
    assert stored["updated_at"] == 1000.0
    assert "volume_baseline" in stored


def test_tick_does_not_touch_other_worlds(world):
    other = worlds_stub.create(name="另一个世界")
    other_id = other["id"]
    try:
        eco_stub.get(other_id)
        eco_stub.update(other_id, {"inflation_rate": 0.1})
        _txn(world, 100, now=1000.0)

        eco_stub.tick_economy(now=1000.0)

        assert state.world_economy_state[other_id]["inflation_rate"] == 0.1
    finally:
        worlds_stub.delete(other_id)


# ---------------------------------------------------------------------------
# 调度三件套
# ---------------------------------------------------------------------------


def test_scheduler_is_disabled_by_the_env_flag(monkeypatch):
    monkeypatch.setenv("XIJIAN_ECONOMY_TICK", "0")

    assert eco_stub.start_scheduler() == {"started": False, "reason": "disabled_by_env"}
    assert eco_stub.scheduler_status()["enabled_by_env"] is False
    eco_stub.seed_default()
    assert eco_stub.scheduler_status()["running"] is False


def test_scheduler_default_interval_is_ten_minutes(monkeypatch):
    monkeypatch.delenv("XIJIAN_ECONOMY_TICK_SECONDS", raising=False)

    assert eco_stub.DEFAULT_TICK_INTERVAL_SECONDS == 600.0
    assert eco_stub.scheduler_status()["interval_s"] == 600.0


def test_scheduler_interval_comes_from_the_env_flag(monkeypatch):
    monkeypatch.setenv("XIJIAN_ECONOMY_TICK_SECONDS", "900")

    assert eco_stub.scheduler_status()["interval_s"] == 900.0


def test_scheduler_runs_the_tick_when_enabled(monkeypatch):
    monkeypatch.setenv("XIJIAN_ECONOMY_TICK", "1")
    monkeypatch.setattr(eco_stub, "_current_interval", lambda: 0.02)
    fired = threading.Event()
    calls: list[int] = []

    def fake_tick(now=None):
        calls.append(1)
        fired.set()
        return []

    monkeypatch.setattr(eco_stub, "tick_economy", fake_tick)
    try:
        started = eco_stub.start_scheduler()
        assert started["started"] is True
        assert fired.wait(2.0) is True
    finally:
        eco_stub.stop_scheduler()
    assert eco_stub.scheduler_status()["running"] is False
    assert calls


def test_seed_default_starts_the_scheduler_when_enabled(monkeypatch):
    monkeypatch.setenv("XIJIAN_ECONOMY_TICK", "1")
    monkeypatch.setattr(eco_stub, "_current_interval", lambda: 600.0)
    try:
        eco_stub.seed_default()
        assert eco_stub.scheduler_status()["running"] is True
    finally:
        eco_stub.stop_scheduler()
