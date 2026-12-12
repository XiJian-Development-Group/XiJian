"""Tests for ``stubs.npc_thinker`` (design §4.5).
``stubs.npc_thinker`` 的测试（设计 §4.5）。

Covers the behaviour the design promises:

* the intent whitelist — unknown keys dropped, out-of-range values
  clamped, a non-JSON answer abandons the round
* the failure policy — backend error, timeout and non-JSON all degrade to
  the deterministic static action instead of raising
* the scheduler contract — at most three thinkers per tick, nothing when
  the world is over budget or overload-suspended, nothing when the switch
  is off
* the audit trail — ``action="think"`` rows carry ``reason`` /
  ``detail``, and ``last_think_at`` is bumped
* ten consecutive rounds without a single exception

覆盖设计承诺的行为：意图白名单（丢未知键、夹回越界值、非 JSON 放弃）、
失败策略（后端报错、超时、非 JSON 一律降级静态动作而不抛异常）、调度
契约（每 tick 最多 3 个、预算超限与过载挂起时为 0、开关关闭时不思考）、
审计（``action="think"`` 日志带 ``reason`` / ``detail``，``last_think_at``
更新）、以及连续十轮不抛异常。
"""

from __future__ import annotations

import json
import time

import pytest

from xijian_api.stubs import events as events_stub
from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import npc_thinker
from xijian_api.stubs import npcs as npcs_stub
from xijian_api.stubs import pois as pois_stub
from xijian_api.stubs import state as stubs_state
from xijian_api.stubs import world_compute_config as wcc_stub
from xijian_api.stubs import worlds as worlds_stub


# ---------------------------------------------------------------------------
# Fixtures / 测试夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def world():
    """一个全新的世界，用例结束即删。"""
    record = worlds_stub.create(name="Thinker World")
    try:
        yield record["id"]
    finally:
        worlds_stub.delete(record["id"])


@pytest.fixture()
def poi_tree(world):
    """地图 → 区域 → 两个相邻城市。"""
    root = pois_stub.create(world_id=world, name="大地图", kind="map")
    region = pois_stub.create(
        world_id=world, name="河谷地区", kind="region", parent_id=root["id"]
    )
    city_a = pois_stub.create(
        world_id=world, name="北岸集市", kind="city", parent_id=region["id"]
    )
    city_b = pois_stub.create(
        world_id=world, name="南岸渡口", kind="city", parent_id=region["id"]
    )
    return {"root": root, "region": region, "a": city_a, "b": city_b}


def _make_npc(world_id, *, name="N", tier=npcs_stub.TIER_LOW_ACTIVE, state_json=None, **kwargs):
    return npcs_stub.create(
        world_id=world_id,
        name=name,
        activity_tier=tier,
        state_json=state_json or {},
        **kwargs,
    )


def _answers(payload: dict):
    """一个返回固定 JSON 的假补全函数。"""

    def complete(messages):
        assert messages and messages[0]["role"] == "system"
        assert "JSON" in messages[0]["content"]
        return json.dumps(payload, ensure_ascii=False)

    return complete


def _think_logs(npc_id: str | None = None) -> list[dict]:
    rows = [e for e in stubs_state.npc_scheduling_log.values() if e.get("action") == "think"]
    if npc_id is not None:
        rows = [e for e in rows if e.get("npc_id") == npc_id]
    rows.sort(key=lambda e: (e.get("created_at") or 0.0, e.get("id")))
    return rows


# ---------------------------------------------------------------------------
# Whitelist parsing / 白名单解析
# ---------------------------------------------------------------------------


class TestParseIntent:
    def test_unknown_intent_and_out_of_range_values_are_clamped(self):
        parsed = npc_thinker.parse_intent(
            json.dumps(
                {
                    "intent": "dance",
                    "say": "长" * 200,
                    "state_delta": {
                        "mood": 999,
                        "energy": -999,
                        "alert": "nope",
                        "health": 5,
                    },
                    "target_poi_id": "   ",
                    "whatever": "dropped",
                }
            )
        )
        assert parsed is not None
        assert parsed["intent"] == "idle"
        # ``say`` is only kept for speak / react, and then cut to 80 chars.
        # ``say`` 只在 speak / react 时保留，且截到 80 字。
        assert parsed["say"] == ""
        assert parsed["state_delta"] == {"mood": 20, "energy": -20}
        assert "health" not in parsed["state_delta"]
        assert parsed["target_poi_id"] is None
        assert "whatever" not in parsed

    def test_say_kept_and_truncated_for_speak(self):
        parsed = npc_thinker.parse_intent(
            json.dumps({"intent": "speak", "say": "字" * 120})
        )
        assert parsed["intent"] == "speak"
        assert len(parsed["say"]) == npc_thinker.SAY_MAX_CHARS

    def test_non_json_abandons_the_round(self):
        assert npc_thinker.parse_intent("我先想想，今天好像不太对劲") is None
        assert npc_thinker.parse_intent("") is None
        assert npc_thinker.parse_intent("[]") is None

    def test_code_fence_is_tolerated(self):
        parsed = npc_thinker.parse_intent('```json\n{"intent": "trade"}\n```')
        assert parsed is not None
        assert parsed["intent"] == "trade"


# ---------------------------------------------------------------------------
# think_once — happy path / 正常路径
# ---------------------------------------------------------------------------


class TestThinkOnce:
    def test_applies_whitelisted_intent(self, world):
        npc = _make_npc(world, state_json={"mood": 50})
        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers(
                {
                    "intent": "speak",
                    "say": "今天集市很热闹",
                    "state_delta": {"mood": 10, "energy": -5, "alert": 999},
                    "target_npc_id": "npc_phantom",
                    "note": "跟熟人打招呼",
                }
            ),
            now=1000.0,
        )

        assert out["reason"] == "model"
        assert out["degraded"] is False
        assert out["intent"] == "speak"
        assert out["clamped"] == ["target_npc_id"]
        assert out["applied"]["state_delta"] == {"mood": 10, "energy": -5, "alert": 20}

        record = npcs_stub.get(npc["id"])
        assert record["state_json"]["mood"] == 60.0
        # Missing ``energy`` starts at 100, then -5.
        # 缺失的 ``energy`` 从 100 起算，再减 5。
        assert record["state_json"]["energy"] == 95.0
        assert record["state_json"]["activity"] == "speaking"
        assert record["last_think_at"] == 1000.0

        memories = memory_stub.list_all(character_id=npc["id"])
        assert any("今天集市很热闹" in entry["content"] for entry in memories)

        logs = _think_logs(npc["id"])
        assert len(logs) == 1
        assert logs[0]["reason"] == "model"
        assert logs[0]["world_id"] == world

    def test_move_to_unknown_poi_is_clamped_to_idle(self, world):
        npc = _make_npc(world, state_json={"poi_id": "poi_unknown"})
        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers({"intent": "move", "target_poi_id": "poi_phantom"}),
            now=1001.0,
        )
        assert out["intent"] == "idle"
        assert "target_poi_id" in out["clamped"]
        assert npcs_stub.get(npc["id"])["state_json"]["poi_id"] == "poi_unknown"

    def test_move_to_existing_poi_updates_position(self, world, poi_tree):
        npc = _make_npc(world, state_json={"poi_id": poi_tree["a"]["id"]})
        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers(
                {"intent": "move", "target_poi_id": poi_tree["b"]["id"]}
            ),
            now=1002.0,
        )
        assert out["intent"] == "move"
        assert out["applied"]["poi_id"] == poi_tree["b"]["id"]
        state_json = npcs_stub.get(npc["id"])["state_json"]
        assert state_json["poi_id"] == poi_tree["b"]["id"]
        assert state_json["position"] == "南岸渡口"
        assert state_json["activity"] == "moving"

    def test_act_writes_private_memory(self, world):
        npc = _make_npc(world)
        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers({"intent": "act", "note": "把摊位支起来"}),
            now=1003.0,
        )
        assert out["intent"] == "act"
        assert out["applied"]["memory_id"] is not None
        memories = memory_stub.list_all(character_id=npc["id"])
        assert any("把摊位支起来" in entry["content"] for entry in memories)
        assert any(entry.get("source") == "npc_think" for entry in memories)

    def test_speak_without_words_is_clamped(self, world):
        npc = _make_npc(world)
        out = npc_thinker.think_once(
            npc["id"], complete=_answers({"intent": "speak"}), now=1004.0
        )
        assert out["intent"] == "idle"
        assert "say" in out["clamped"]
        assert memory_stub.list_all(character_id=npc["id"]) == []

    def test_unknown_npc_raises_stable_code(self):
        with pytest.raises(npc_thinker.NpcThinkerError) as excinfo:
            npc_thinker.think_once("npc_phantom")
        assert excinfo.value.code == "npc_not_found"

    def test_dead_npc_is_not_thinking(self, world):
        npc = _make_npc(world, is_alive=False)
        out = npc_thinker.think_once(npc["id"], complete=_answers({"intent": "idle"}))
        assert out["reason"] == "not_alive"
        assert out["degraded"] is False
        assert _think_logs(npc["id"]) == []


# ---------------------------------------------------------------------------
# Failure policy / 失败策略
# ---------------------------------------------------------------------------


class TestDegradation:
    def test_non_json_degrades_to_static_action(self, world, poi_tree):
        npc = _make_npc(world, state_json={"poi_id": poi_tree["a"]["id"]})
        out = npc_thinker.think_once(
            npc["id"], complete=lambda messages: "我不太想动……", now=2000.0
        )

        assert out["reason"] == "degraded_static"
        assert out["detail"] == "non_json"
        assert out["degraded"] is True
        # Energy decays and the NPC steps to the only sibling POI.
        # energy 衰减，并且走到唯一的兄弟 POI。
        assert out["applied"]["state_delta"]["energy"] == -npc_thinker.DEGRADED_ENERGY_DECAY
        assert out["applied"]["poi_id"] == poi_tree["b"]["id"]
        assert out["intent"] == "move"

        record = npcs_stub.get(npc["id"])
        assert record["state_json"]["energy"] == 100.0 - npc_thinker.DEGRADED_ENERGY_DECAY
        assert record["state_json"]["poi_id"] == poi_tree["b"]["id"]
        assert memory_stub.list_all(character_id=npc["id"]) == []

        logs = _think_logs(npc["id"])
        assert [log["reason"] for log in logs] == ["degraded_static"]
        assert logs[0]["detail"] == "non_json"

    def test_backend_error_degrades(self, world):
        npc = _make_npc(world)

        def broken(messages):
            raise RuntimeError("backend is down")

        out = npc_thinker.think_once(npc["id"], complete=broken, now=2001.0)

        assert out["reason"] == "degraded_static"
        assert out["detail"] == "backend_error"
        assert out["degraded"] is True
        assert npcs_stub.get(npc["id"])["state_json"]["energy"] < 100.0
        logs = _think_logs(npc["id"])
        assert logs[0]["reason"] == "degraded_static"
        assert logs[0]["detail"] == "backend_error"

    def test_timeout_is_enforced_and_logged(self, world, monkeypatch):
        monkeypatch.setattr(npc_thinker, "THINK_TIMEOUT_S", 0.05)
        npc = _make_npc(world)

        def slow(messages):
            time.sleep(0.5)
            return '{"intent": "idle"}'

        started = time.monotonic()
        out = npc_thinker.think_once(npc["id"], complete=slow, now=2002.0)
        elapsed = time.monotonic() - started

        assert elapsed < 0.4, f"timeout was not enforced (elapsed={elapsed:.2f}s)"
        assert out["reason"] == "timeout"
        assert out["detail"] == "timeout"
        assert out["degraded"] is True

        reasons = [log["reason"] for log in _think_logs(npc["id"])]
        assert "timeout" in reasons
        assert "degraded_static" in reasons

    def test_static_action_is_deterministic(self, world, poi_tree):
        npc = _make_npc(world, state_json={"poi_id": poi_tree["a"]["id"]})
        first = npc_thinker.think_once(
            npc["id"], complete=lambda messages: "嗯", now=3000.0
        )
        # Put the NPC back where it started to compare the same round.
        # 把 NPC 放回起点，比较同一轮的落点。
        npcs_stub.update(npc["id"], {"state_json": {"poi_id": poi_tree["a"]["id"]}})
        second = npc_thinker.think_once(
            npc["id"], complete=lambda messages: "嗯", now=3000.0
        )
        assert first["applied"]["poi_id"] == second["applied"]["poi_id"]

    def test_ten_rounds_never_raise(self, world, poi_tree):
        npc = _make_npc(world, state_json={"poi_id": poi_tree["a"]["id"]})

        def flaky(index: int):
            if index % 3 == 0:
                return lambda messages: "不是 JSON"
            if index % 3 == 1:
                def boom(messages):
                    raise RuntimeError("backend down")
                return boom
            return _answers({"intent": "act", "note": f"第 {index} 轮"})

        for index in range(10):
            out = npc_thinker.think_once(
                npc["id"], complete=flaky(index), now=4000.0 + index
            )
            assert out["npc_id"] == npc["id"]

        record = npcs_stub.get(npc["id"])
        assert record["last_think_at"] == 4009.0
        # Every round applied something, so energy kept falling.
        # 每轮都做了动作，energy 一路下降。
        assert record["state_json"]["energy"] < 100.0
        assert len(_think_logs(npc["id"])) >= 10


# ---------------------------------------------------------------------------
# trigger_event / 事件触发
# ---------------------------------------------------------------------------


class TestTriggerEvent:
    def _event(self, world, *, name: str, enabled: bool = True) -> dict:
        return events_stub.create_event(
            world_id=world,
            kind="common",
            name=name,
            trigger_config={"type": "interval", "seconds": 60},
            is_enabled=enabled,
        )

    def test_enabled_event_in_world_fires(self, world):
        npc = _make_npc(world)
        event = self._event(world, name="集市庆典")
        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers({"intent": "act", "trigger_event": event["id"]}),
            now=5000.0,
        )
        assert out["applied"]["event_id"] == event["id"]
        assert out["applied"]["event_instance_id"] is not None
        instance = events_stub.get_instance(out["applied"]["event_instance_id"])
        assert instance is not None
        assert instance["event_id"] == event["id"]
        assert instance["affected_npcs"] == [npc["id"]]

    def test_disabled_or_foreign_event_is_rejected(self, world):
        npc = _make_npc(world)
        disabled = self._event(world, name="停办的庆典", enabled=False)

        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers({"intent": "act", "trigger_event": disabled["id"]}),
            now=5001.0,
        )
        assert "trigger_event" in out["clamped"]
        assert out["applied"]["event_id"] is None

        out = npc_thinker.think_once(
            npc["id"],
            complete=_answers({"intent": "act", "trigger_event": "evt_phantom"}),
            now=5002.0,
        )
        assert "trigger_event" in out["clamped"]
        assert out["applied"]["event_id"] is None


# ---------------------------------------------------------------------------
# Scheduler integration / 调度集成
# ---------------------------------------------------------------------------


@pytest.fixture()
def thinking(monkeypatch):
    """打开思考器，把补全换成一个固定 JSON，返回调用记录。"""
    monkeypatch.setenv("XIJIAN_NPC_THINK", "1")
    monkeypatch.setenv("XIJIAN_NPC_THINK_SECONDS", "1")
    calls: list[list[dict]] = []

    def fake_complete(messages):
        calls.append(messages)
        return json.dumps({"intent": "idle", "note": "看着人潮"}, ensure_ascii=False)

    monkeypatch.setattr(npc_thinker, "_default_complete", fake_complete)
    return calls


class TestTickIntegration:
    def test_tick_runs_at_most_three_thinkers(self, world, thinking):
        for index in range(3):
            _make_npc(world, name=f"high{index}", tier=npcs_stub.TIER_HIGH_ACTIVE)
        for index in range(4):
            _make_npc(world, name=f"low{index}")

        out = npcs_stub.tick_world(world, now=6000.0)

        assert out["thinks"] == npcs_stub.MAX_THINKS_PER_TICK == 3
        assert len(_think_logs()) == 3
        # High-active NPCs are served first.
        # 优先服务 high_active。
        thought = {entry["npc_id"] for entry in _think_logs()}
        high_ids = {
            npc["id"] for npc in npcs_stub.list_for_world(world)
            if npc["activity_tier"] == npcs_stub.TIER_HIGH_ACTIVE
        }
        assert high_ids <= thought

    def test_low_active_takes_turns(self, world, thinking):
        created = [_make_npc(world, name=f"low{index}") for index in range(4)]

        first = npcs_stub.tick_world(world, now=7000.0)
        second = npcs_stub.tick_world(world, now=7001.0)

        first_ids = {
            entry["npc_id"] for entry in _think_logs()
            if entry["created_at"] == 7000.0
        }
        second_ids = {
            entry["npc_id"] for entry in _think_logs()
            if entry["created_at"] == 7001.0
        }
        assert len(first_ids) == 2 and len(second_ids) == 2
        # Two passes cover all four NPCs without repeating one.
        # 两轮覆盖全部四个 NPC，且不重复。
        assert first_ids | second_ids == {npc["id"] for npc in created}
        assert first_ids.isdisjoint(second_ids)
        assert first["thinks"] == 2 and second["thinks"] == 2

    def test_over_budget_world_does_not_think(self, world, thinking):
        wcc_stub.update(world, {"total_token_budget": 100})
        _make_npc(world, name="a", compute_budget=80)
        _make_npc(world, name="b", compute_budget=80)

        out = npcs_stub.tick_world(world, now=8000.0)

        assert out["over_budget"] is True
        assert out["thinks"] == 0
        assert _think_logs() == []
        assert thinking == []

    def test_overload_suspension_does_not_think(self, world, thinking, monkeypatch):
        _make_npc(world, name="a")
        monkeypatch.setattr(npcs_stub, "_SUSPENDED", True)

        out = npcs_stub.tick_world(world, now=9000.0)

        assert out["suspended"] is True
        assert out.get("thinks", 0) == 0
        assert _think_logs() == []
        assert thinking == []

    def test_switch_off_does_not_think(self, world):
        # conftest sets XIJIAN_NPC_THINK=0 for the whole suite.
        # conftest 为整套测试设了 XIJIAN_NPC_THINK=0。
        _make_npc(world, name="a")

        out = npcs_stub.tick_world(world, now=9100.0)

        assert out["thinks"] == 0
        assert _think_logs() == []

    def test_think_pass_is_throttled_by_interval(self, world, monkeypatch):
        monkeypatch.setenv("XIJIAN_NPC_THINK", "1")
        monkeypatch.setenv("XIJIAN_NPC_THINK_SECONDS", "60")
        monkeypatch.setattr(
            npc_thinker,
            "_default_complete",
            lambda messages: '{"intent": "idle"}',
        )
        npcs_stub.create(world_id=world, name="a")

        first = npcs_stub.tick_world(world, now=9500.0)
        second = npcs_stub.tick_world(world, now=9510.0)
        third = npcs_stub.tick_world(world, now=9561.0)

        assert first["thinks"] == 1
        assert second["thinks"] == 0
        assert third["thinks"] == 1
