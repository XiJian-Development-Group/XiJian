"""启动阶段的调度器接线。

`seed_all(seed_demo_data=False)` 的会话（真实用户默认）也必须把后台线程拉起来，
否则世界不会自己演化、角色状态不会随时间衰减。
"""

from __future__ import annotations

import pytest

from xijian_api import stubs as stubs_pkg
from xijian_api.stubs import character_state as state_stub
from xijian_api.stubs import events as events_stub
from xijian_api.stubs import npcs as npcs_stub


@pytest.fixture()
def schedulers_enabled(monkeypatch):
    monkeypatch.setenv("XIJIAN_EVENT_SCHEDULER", "1")
    monkeypatch.setenv("XIJIAN_EVENT_SCHEDULER_SECONDS", "60")
    monkeypatch.setenv("XIJIAN_STATE_TICK", "1")
    monkeypatch.setenv("XIJIAN_NPC_TICK", "1")
    yield
    events_stub.stop_scheduler()
    state_stub.stop_tick()
    npcs_stub.stop_tick()


def test_event_scheduler_starts_without_demo_data(schedulers_enabled):
    """演示数据关闭时，世界演化调度器仍然要启动。"""
    events_stub.stop_scheduler()
    stubs_pkg.seed_all(seed_demo_data=False)
    assert events_stub.scheduler_status()["running"] is True


def test_character_and_npc_ticks_start_without_demo_data(schedulers_enabled):
    state_stub.stop_tick()
    npcs_stub.stop_tick()
    stubs_pkg.seed_all(seed_demo_data=False)
    assert state_stub.tick_status()["running"] is True
    assert npcs_stub.tick_status()["running"] is True
