"""WorldClock：逻辑时钟自行推进 time_of_day、跨日、季节轮换。

设计 §4.4。测试全部直接操作 ``state``，不启动调度线程（conftest 已把
``XIJIAN_WORLD_CLOCK`` 置 0）；需要线程行为的用例自行 setenv 并收尾。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import state as stubs_state
from xijian_api.stubs import world_clock
from xijian_api.stubs import world_environment


@pytest.fixture()
def world():
    """直接注册一个活跃世界；teardown 清掉世界与环境记录。"""
    wid = f"world_clock_test_{id(object())}"
    stubs_state.worlds[wid] = {
        "id": wid,
        "name": "Clock Test World",
        "is_active": True,
        "created_at": 0,
        "updated_at": 0,
    }
    world_environment.ensure_environment(wid)
    yield wid
    stubs_state.worlds.pop(wid, None)
    world_environment.delete(wid)


def _seed_clock(world_id: str, **fields) -> dict:
    """写入一份确定的时钟状态并返回记录（DictDB 需显式落盘）。"""
    record = world_environment.ensure_environment(world_id)
    record.update(
        {
            "time_of_day": 720,
            "day": 1,
            "season": "spring",
            "time_scale": 1.0,
            "paused": False,
            "last_clock_tick_at": 1000.0,
        }
    )
    record.update(fields)
    stubs_state.world_environment[world_id] = record
    return record


# ---------------------------------------------------------------------------
# 推进
# ---------------------------------------------------------------------------


def test_tick_advances_time_by_elapsed_minutes(world):
    _seed_clock(world, time_scale=1.0)
    summary = world_clock.tick_world(world, now=1000.0 + 600.0)
    assert summary["advanced"] is True
    assert summary["time_of_day"] == pytest.approx(730.0)
    assert summary["day"] == 1


def test_time_scale_slows_the_clock(world):
    _seed_clock(world, time_scale=60.0)
    world_clock.tick_world(world, now=1000.0 + 3600.0)
    record = world_environment.get(world)
    # 现实 1 小时 = 世界 1 分钟（time_scale=60）。
    assert record["time_of_day"] == pytest.approx(721.0)


def test_time_scale_from_patch_environment(world):
    _seed_clock(world, time_scale=60.0)
    world_environment.patch_environment(world, {"time_scale": 120.0})
    world_clock.tick_world(world, now=1000.0 + 3600.0)
    record = world_environment.get(world)
    # 3600 秒 / 60 / 120 = 0.5 世界分钟：整分钟不变，余量进累加字段。
    assert record["time_of_day"] == 720
    assert record["clock_fraction_minutes"] == pytest.approx(0.5)


def test_sub_minute_time_accumulates_until_a_whole_minute(world):
    _seed_clock(world, time_scale=60.0)
    # 现实 1 小时 = 世界 1 分钟（time_scale=60）。
    world_clock.tick_world(world, now=1000.0 + 60.0)
    record = world_environment.get(world)
    assert record["time_of_day"] == 720
    assert record["clock_fraction_minutes"] == pytest.approx(1.0 / 60.0)
    world_clock.tick_world(world, now=1000.0 + 120.0)
    assert world_environment.get(world)["time_of_day"] == 720
    world_clock.tick_world(world, now=1000.0 + 3600.0)
    record = world_environment.get(world)
    assert record["time_of_day"] == 721
    assert record["clock_fraction_minutes"] == pytest.approx(0.0, abs=1e-9)


def test_zero_time_scale_in_record_falls_back_to_default(world):
    _seed_clock(world, time_scale=0)
    world_clock.tick_world(world, now=1000.0 + 3600.0)
    # 非法值回退默认 60，而不是除零。
    assert world_environment.get(world)["time_of_day"] == pytest.approx(721.0)


def test_crossing_midnight_advances_day(world):
    _seed_clock(world, time_of_day=1430, day=1, season="spring")
    summary = world_clock.tick_world(world, now=1000.0 + 1200.0)
    assert summary["day"] == 2
    assert summary["time_of_day"] == pytest.approx(10.0)
    assert summary["season"] == "spring"


def test_day_30_to_31_rolls_into_summer(world):
    _seed_clock(world, time_of_day=1430, day=30, season="spring")
    world_clock.tick_world(world, now=1000.0 + 1200.0)
    record = world_environment.get(world)
    assert record["day"] == 31
    assert record["season"] == "summer"


def test_day_90_to_91_rolls_into_winter(world):
    _seed_clock(world, time_of_day=1430, day=90, season="autumn")
    world_clock.tick_world(world, now=1000.0 + 1200.0)
    assert world_environment.get(world)["season"] == "winter"


def test_first_tick_only_records_the_baseline(world):
    _seed_clock(world, last_clock_tick_at=None)
    summary = world_clock.tick_world(world, now=5000.0)
    assert summary["advanced"] is False
    record = world_environment.get(world)
    assert record["time_of_day"] == 720
    assert record["last_clock_tick_at"] == 5000.0
    # 第二次 tick 才真正推进。
    world_clock.tick_world(world, now=5060.0)
    assert world_environment.get(world)["time_of_day"] == pytest.approx(721.0)


def test_light_level_follows_the_advanced_time(world):
    _seed_clock(world, time_of_day=1430)
    world_clock.tick_world(world, now=1000.0 + 1200.0)
    record = world_environment.get(world)
    # 00:10 接近午夜，光照接近 0。
    assert record["light_level"] == pytest.approx(
        world_environment._light_from_time(record["time_of_day"])
    )
    assert record["light_level"] < 0.01


def test_clock_skew_never_moves_time_backwards(world):
    _seed_clock(world, last_clock_tick_at=2000.0)
    summary = world_clock.tick_world(world, now=1500.0)
    assert summary["advanced"] is False
    assert world_environment.get(world)["time_of_day"] == 720


# ---------------------------------------------------------------------------
# 暂停与非活跃
# ---------------------------------------------------------------------------


def test_paused_world_does_not_advance_but_refreshes_tick(world):
    _seed_clock(world, paused=True)
    summary = world_clock.tick_world(world, now=1000.0 + 3600.0)
    assert summary["advanced"] is False
    assert summary["paused"] is True
    record = world_environment.get(world)
    assert record["time_of_day"] == 720
    assert record["last_clock_tick_at"] == 1000.0 + 3600.0


def test_resuming_after_pause_does_not_jump(world):
    _seed_clock(world, paused=True)
    world_clock.tick_world(world, now=1000.0 + 7200.0)
    record = world_environment.get(world)
    record["paused"] = False
    stubs_state.world_environment[world] = record
    world_clock.tick_world(world, now=1000.0 + 7260.0)
    # 只推进恢复后经过的那 1 分钟。
    assert world_environment.get(world)["time_of_day"] == pytest.approx(721.0)


def test_inactive_world_does_not_advance(world):
    record = _seed_clock(world)
    stubs_state.worlds[world]["is_active"] = False
    summary = world_clock.tick_world(world, now=1000.0 + 3600.0)
    assert summary["advanced"] is False
    assert world_environment.get(world)["time_of_day"] == record["time_of_day"]


def test_unknown_world_returns_none():
    assert world_clock.tick_world("world_missing_clock") is None


# ---------------------------------------------------------------------------
# 批量与广播
# ---------------------------------------------------------------------------


def test_tick_all_covers_every_world(world):
    wid2 = f"world_clock_test_b_{id(object())}"
    stubs_state.worlds[wid2] = {"id": wid2, "name": "B", "is_active": True}
    world_environment.ensure_environment(wid2)
    _seed_clock(world)
    _seed_clock(wid2)
    try:
        summaries = world_clock.tick_all(now=1000.0 + 600.0)
    finally:
        stubs_state.worlds.pop(wid2, None)
        world_environment.delete(wid2)
    ids = {item["world_id"] for item in summaries}
    assert {world, wid2} <= ids


def test_advance_broadcasts_environment_changed(world, monkeypatch):
    from xijian_api.routes import ws_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        ws_routes, "publish_event", lambda event_type, data=None: events.append((event_type, data))
    )
    _seed_clock(world, time_of_day=1430)
    world_clock.tick_world(world, now=1000.0 + 1200.0)
    assert len(events) == 1
    event_type, payload = events[0]
    assert event_type == "world.environment.changed"
    assert payload["world_id"] == world
    for key in ("weather", "time_of_day", "light_level", "day", "season"):
        assert key in payload
    assert payload["day"] == 2


def test_paused_world_does_not_broadcast(world, monkeypatch):
    from xijian_api.routes import ws_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        ws_routes, "publish_event", lambda event_type, data=None: events.append((event_type, data))
    )
    _seed_clock(world, paused=True)
    world_clock.tick_world(world, now=1000.0 + 3600.0)
    assert events == []


def test_broadcast_failure_is_swallowed(world, monkeypatch):
    from xijian_api.routes import ws_routes

    def boom(event_type, data=None):
        raise RuntimeError("ws down")

    monkeypatch.setattr(ws_routes, "publish_event", boom)
    _seed_clock(world)
    summary = world_clock.tick_world(world, now=1000.0 + 600.0)
    # 广播炸了也必须完成推进。
    assert summary["advanced"] is True
    assert world_environment.get(world)["time_of_day"] == pytest.approx(730.0)


# ---------------------------------------------------------------------------
# 调度器
# ---------------------------------------------------------------------------


def test_scheduler_respects_disable_flag(monkeypatch):
    monkeypatch.setenv("XIJIAN_WORLD_CLOCK", "0")
    assert world_clock.start() == {"started": False, "reason": "disabled_by_env"}
    assert world_clock.status()["enabled_by_env"] is False


def test_start_stop_status(monkeypatch):
    monkeypatch.setenv("XIJIAN_WORLD_CLOCK", "1")
    world_clock.stop()
    started = world_clock.start()
    assert started["started"] is True
    assert world_clock.status()["running"] is True
    # 幂等：第二次启动返回 already_running。
    assert world_clock.start() == {"started": False, "reason": "already_running"}
    world_clock.stop()
    assert world_clock.status()["running"] is False


def test_scheduler_aliases_point_at_the_same_thread(monkeypatch):
    monkeypatch.setenv("XIJIAN_WORLD_CLOCK", "1")
    world_clock.stop()
    try:
        assert world_clock.start_scheduler()["started"] is True
        assert world_clock.scheduler_status()["running"] is True
    finally:
        world_clock.stop_scheduler()
    assert world_clock.scheduler_status()["running"] is False
