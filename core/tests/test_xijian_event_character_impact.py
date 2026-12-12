"""Tests for design §4.6 — main-character impact, event chains, scene queue.

Three behaviours land in ``stubs/events.py`` together:

* **Character impact** — ``fire_event(affects_user=True)`` reaches every
  character bound to the event's world (``assigned_world == world_id``):
  a ``source="world_event"`` / ``importance=0.6`` memory entry per
  character plus ``character_*_delta`` effect deltas applied through
  ``character_state.apply_patch``.
* **Event chains** — definitions may carry
  ``chain=[{event_id, delay_seconds}]``; firing schedules follow-ups
  whose delay rides on the target's existing ``cooldown_until`` field.
  Broken links (missing / disabled / cross-world / over-deep) are
  recorded on the instance instead of raising.
* **Scene queue** — scene generation is queued with capacity 4; the
  overflow job degrades to the placeholder scene, so firing never waits
  on the backend.  Draining happens on the scheduler tick.

测试设计 §4.6 的三件事：主角色受事件影响、事件链、场景生成队列。
角色记录目前没有 ``assigned_world`` 的写入端（另一条工作线负责），
因此测试直接改 ``state.characters[...]`` 造数据；memory 的
``visibility`` 字段本分支尚未落库，测试不断言它。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import character_state as cs_stub
from xijian_api.stubs import characters as characters_stub
from xijian_api.stubs import events as ev_stub
from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state as stubs_state
from xijian_api.stubs.events import (
    KIND_COMMON,
    MAX_CHAIN_DEPTH,
    SCENE_QUEUE_CAPACITY,
)


# ---------------------------------------------------------------------------
# Fixtures / helpers
# 夹具与助手
# ---------------------------------------------------------------------------


@pytest.fixture()
def world():
    """Register a throw-away world record. 注册一个一次性世界记录。"""
    wid = f"world_test_{id(object())}"
    stubs_state.worlds[wid] = {
        "id": wid,
        "name": f"Test World {wid}",
        "state": {"weather": "clear", "economy": 100},
    }
    yield wid
    stubs_state.worlds.pop(wid, None)


@pytest.fixture()
def character():
    """Create a character and remove it after the test. 创建并清理角色。"""
    record = characters_stub.create({"name": "主角"})
    cid = record["id"]
    yield cid
    stubs_state.characters.pop(cid, None)


def _bind(character_id: str, world_id: str | None) -> None:
    """Write ``assigned_world`` directly (no write side exists yet).

    直接写 ``assigned_world``（写入端尚未落地）。
    """
    record = stubs_state.characters[character_id]
    if world_id is None:
        record.pop("assigned_world", None)
    else:
        record["assigned_world"] = world_id
    # DictDB only persists on __setitem__. / DictDB 只有写回才落盘。
    stubs_state.characters[character_id] = record


def _make_event(world_id: str, **overrides):
    """Create an event definition with sensible test defaults."""
    kwargs = {
        "kind": KIND_COMMON,
        "name": "测试事件",
        "trigger_config": {"type": "interval", "seconds": 60},
    }
    kwargs.update(overrides)
    return ev_stub.create_event(world_id=world_id, **kwargs)


def _world_memories(character_id: str) -> list[dict]:
    """World-event memories recorded against one character."""
    return [
        entry
        for entry in memory_stub.list_all(character_id=character_id)
        if entry.get("source") == "world_event"
    ]


# ---------------------------------------------------------------------------
# 主角色受事件影响
# ---------------------------------------------------------------------------


class TestCharacterImpact:
    """§4.6 #1 — world events reach the characters bound to the world."""

    def test_affects_user_event_reaches_bound_character(self, world, character):
        _bind(character, world)
        event = _make_event(
            world,
            name="暴雨",
            trigger_config={
                "type": "interval",
                "seconds": 60,
                "payload_template": {
                    "effects": {"character_mood_delta": -12.5},
                },
            },
        )
        before = float(cs_stub.get_or_init_state(character)["mood"])

        instance = ev_stub.fire_event(event["id"], affects_user=True, now=1000.0)

        # 实例记下受影响角色。
        assert instance["affected_characters"] == [character]
        # 主角色拿到一条世界事件记忆。
        memories = _world_memories(character)
        assert len(memories) == 1
        assert memories[0]["source_ref_id"] == event["id"]
        assert memories[0]["importance"] == pytest.approx(0.6)
        assert "character_affected" in memories[0]["tags"]
        # 状态 delta 真的落到 A3.2 状态上，并带 world_event 原因。
        after = float(cs_stub.get_or_init_state(character)["mood"])
        assert after == pytest.approx(before - 12.5)
        log_reasons = {
            entry["reason"] for entry in cs_stub.list_log(character)
        }
        assert "world_event" in log_reasons

    def test_global_user_memory_still_written(self, world, character):
        # 老行为（character_id=None 的全局记忆）必须保留。
        _bind(character, world)
        event = _make_event(world)
        ev_stub.fire_event(event["id"], affects_user=True, now=1000.0)
        global_memories = [
            entry
            for entry in memory_stub.list_all()
            if entry.get("character_id") is None
            and entry.get("source") == "world_event"
            and entry.get("source_ref_id") == event["id"]
        ]
        assert len(global_memories) == 1

    def test_non_affects_user_event_does_not_reach_character(self, world, character):
        _bind(character, world)
        event = _make_event(
            world,
            trigger_config={
                "type": "interval",
                "seconds": 60,
                "payload_template": {
                    "effects": {"character_mood_delta": -12.5},
                },
            },
        )
        before = float(cs_stub.get_or_init_state(character)["mood"])

        instance = ev_stub.fire_event(event["id"], affects_user=False, now=1000.0)

        assert instance["affected_characters"] == []
        assert _world_memories(character) == []
        assert float(cs_stub.get_or_init_state(character)["mood"]) == pytest.approx(before)

    def test_unbound_character_is_not_affected(self, world, character):
        _bind(character, world)
        other = characters_stub.create({"name": "路人"})
        other_id = other["id"]
        _bind(other_id, None)
        try:
            event = _make_event(world)
            instance = ev_stub.fire_event(
                event["id"], affects_user=True, now=1000.0
            )
            assert instance["affected_characters"] == [character]
            assert _world_memories(other_id) == []
        finally:
            stubs_state.characters.pop(other_id, None)

    def test_character_bound_to_other_world_is_not_affected(self, world, character):
        _bind(character, "world_somewhere_else")
        event = _make_event(world)
        instance = ev_stub.fire_event(event["id"], affects_user=True, now=1000.0)
        assert instance["affected_characters"] == []
        assert _world_memories(character) == []

    def test_explicit_affected_characters_work_without_affects_user(
        self, world, character
    ):
        _bind(character, None)
        event = _make_event(world)
        instance = ev_stub.fire_event(
            event["id"],
            affected_characters=[character],
            affects_user=False,
            now=1000.0,
        )
        assert instance["affected_characters"] == [character]
        assert len(_world_memories(character)) == 1

    def test_explicit_and_bound_characters_are_deduplicated(self, world, character):
        _bind(character, world)
        event = _make_event(world)
        instance = ev_stub.fire_event(
            event["id"],
            affected_characters=[character],
            affects_user=True,
            now=1000.0,
        )
        assert instance["affected_characters"] == [character]
        assert len(_world_memories(character)) == 1

    def test_stamina_delta_goes_through_extra_field(self, world, character):
        _bind(character, world)
        event = _make_event(
            world,
            trigger_config={
                "type": "interval",
                "seconds": 60,
                "payload_template": {
                    "effects": {"character_stamina_delta": -10},
                },
            },
        )
        before = float(cs_stub.get_or_init_state(character)["stamina"])
        ev_stub.fire_event(event["id"], affects_user=True, now=1000.0)
        after = float(cs_stub.get_or_init_state(character)["stamina"])
        assert after == pytest.approx(before - 10)

    def test_missing_delta_field_skips_state_change(self, world, character):
        # effects 里没有 character_*_delta 时状态不动，记忆照写。
        _bind(character, world)
        event = _make_event(
            world,
            trigger_config={
                "type": "interval",
                "seconds": 60,
                "payload_template": {"effects": {"world_state": {"weather": "rain"}}},
            },
        )
        before = float(cs_stub.get_or_init_state(character)["mood"])
        instance = ev_stub.fire_event(event["id"], affects_user=True, now=1000.0)
        assert instance["affected_characters"] == [character]
        assert float(cs_stub.get_or_init_state(character)["mood"]) == pytest.approx(before)
        assert len(_world_memories(character)) == 1


# ---------------------------------------------------------------------------
# 事件链
# ---------------------------------------------------------------------------


class TestEventChain:
    """§4.6 #3 — ``chain`` follow-ups are queued with their delay."""

    def test_chain_records_validation_errors(self):
        with pytest.raises(ev_stub.EventError):
            ev_stub.create_event(
                world_id="w",
                kind=KIND_COMMON,
                name="bad",
                trigger_config={"type": "interval", "seconds": 60},
                chain=[{"delay_seconds": 5}],
            )
        with pytest.raises(ev_stub.EventError):
            ev_stub.create_event(
                world_id="w",
                kind=KIND_COMMON,
                name="bad",
                trigger_config={"type": "interval", "seconds": 60},
                chain=[{"event_id": "evt_x", "delay_seconds": -1}],
            )

    def test_update_event_accepts_chain(self, world):
        head = _make_event(world)
        follow = _make_event(world)
        updated = ev_stub.update_event(
            head["id"], {"chain": [{"event_id": follow["id"], "delay_seconds": 5}]}
        )
        assert updated["chain"] == [
            {"event_id": follow["id"], "delay_seconds": 5.0}
        ]

    def test_chain_is_scheduled_with_delay(self, world):
        follow = _make_event(world, name="后续")
        head = _make_event(
            world,
            name="前因",
            chain=[{"event_id": follow["id"], "delay_seconds": 30}],
        )

        instance = ev_stub.fire_event(head["id"], now=1000.0)

        scheduled = instance["chain_scheduled"]
        assert len(scheduled) == 1
        assert scheduled[0]["event_id"] == follow["id"]
        assert scheduled[0]["fire_at"] == pytest.approx(1030.0)
        # 延迟由目标事件既有的 cooldown_until 字段承载。
        assert stubs_state.world_events[follow["id"]]["cooldown_until"] == pytest.approx(
            1030.0
        )
        # 到期前不触发，到期后触发一次。
        assert ev_stub.process_chain_queue(world_id=world, now=1029.0) == []
        fired = ev_stub.process_chain_queue(world_id=world, now=1030.0)
        assert [item["event_id"] for item in fired] == [follow["id"]]
        assert fired[0]["chain_depth"] == 1
        assert fired[0]["fired_at"] == pytest.approx(1030.0)

    def test_disabled_target_breaks_chain_without_crashing(self, world):
        follow = _make_event(world, name="被禁用", is_enabled=False)
        head = _make_event(
            world,
            chain=[{"event_id": follow["id"], "delay_seconds": 0}],
        )
        instance = ev_stub.fire_event(head["id"], now=1000.0)
        assert instance["chain_broken"] == [
            {"event_id": follow["id"], "reason": "target_disabled"}
        ]
        assert "chain_scheduled" not in instance
        assert ev_stub.process_chain_queue(world_id=world, now=1000.0) == []

    def test_missing_target_is_recorded_as_broken(self, world):
        head = _make_event(
            world, chain=[{"event_id": "evt_ghost", "delay_seconds": 5}]
        )
        instance = ev_stub.fire_event(head["id"], now=1000.0)
        assert instance["chain_broken"] == [
            {"event_id": "evt_ghost", "reason": "missing_target"}
        ]

    def test_cross_world_target_is_rejected(self, world):
        other_world = f"{world}_other"
        stubs_state.worlds[other_world] = {"id": other_world, "state": {}}
        try:
            follow = _make_event(other_world)
            head = _make_event(
                world, chain=[{"event_id": follow["id"], "delay_seconds": 0}]
            )
            instance = ev_stub.fire_event(head["id"], now=1000.0)
            assert instance["chain_broken"] == [
                {"event_id": follow["id"], "reason": "target_world_mismatch"}
            ]
        finally:
            stubs_state.worlds.pop(other_world, None)

    def test_target_disabled_after_scheduling_is_dropped(self, world):
        # 排进队列之后才被禁用：到期时丢弃，不触发、不崩溃。
        follow = _make_event(world, name="后续")
        head = _make_event(
            world, chain=[{"event_id": follow["id"], "delay_seconds": 10}]
        )
        ev_stub.fire_event(head["id"], now=1000.0)
        ev_stub.update_event(follow["id"], {"is_enabled": False})
        assert ev_stub.process_chain_queue(world_id=world, now=1010.0) == []

    def test_tick_world_fires_due_chain(self, world):
        follow = _make_event(world, name="后续")
        head = _make_event(
            world, chain=[{"event_id": follow["id"], "delay_seconds": 0}]
        )
        ev_stub.fire_event(head["id"], now=1000.0)
        fired = ev_stub.tick_world(world, now=1000.0)
        assert [item["event_id"] for item in fired] == [follow["id"]]

    def test_chain_depth_is_capped(self, world):
        event_ids = [_make_event(world, name=f"link{i}")["id"] for i in range(10)]
        for index in range(9):
            ev_stub.update_event(
                event_ids[index],
                {"chain": [{"event_id": event_ids[index + 1], "delay_seconds": 0}]},
            )
        ev_stub.fire_event(event_ids[0], now=1000.0)
        fired: list[dict] = []
        for step in range(12):
            fired.extend(
                ev_stub.process_chain_queue(world_id=world, now=1000.0 + step)
            )
        assert len(fired) == MAX_CHAIN_DEPTH
        last = fired[-1]
        assert last["chain_depth"] == MAX_CHAIN_DEPTH
        assert last["chain_broken"] == [
            {"event_id": event_ids[MAX_CHAIN_DEPTH + 1], "reason": "chain_depth_exceeded"}
        ]


# ---------------------------------------------------------------------------
# 场景生成队列
# ---------------------------------------------------------------------------


class TestSceneQueue:
    """§4.6 #2 — capacity 4, overflow degrades to the placeholder."""

    def _scene_event(self, world, priority: int):
        return _make_event(
            world,
            name=f"scene-{priority}",
            priority=priority,
            scene_ref_id="scene_x",
        )

    def test_queue_capacity_is_four(self):
        assert SCENE_QUEUE_CAPACITY == 4

    def test_fifth_low_priority_gets_placeholder(self, world):
        instances = [
            ev_stub.fire_event(self._scene_event(world, priority)["id"])
            for priority in (10, 9, 8, 7)
        ]
        for instance in instances:
            assert instance["scene"]["status"] == "placeholder"
            assert instance["scene"]["queued"] is True
        assert len(ev_stub.scene_queue_snapshot()) == 4

        overflow = ev_stub.fire_event(self._scene_event(world, 1)["id"])
        assert overflow["scene"]["status"] == "placeholder"
        assert overflow["scene"]["queued"] is False
        assert overflow["scene"]["drop_reason"] == "queue_full"
        # 队列仍是 4 个，触发没有阻塞。
        assert len(ev_stub.scene_queue_snapshot()) == 4

        ev_stub.process_scene_queue()
        assert ev_stub.scene_queue_snapshot() == []

    def test_higher_priority_evicts_lowest(self, world):
        low_instances = [
            ev_stub.fire_event(self._scene_event(world, priority)["id"])
            for priority in (1, 2, 3, 4)
        ]
        high = ev_stub.fire_event(self._scene_event(world, 99)["id"])
        assert high["scene"]["queued"] is True

        evicted = [
            instance for instance in low_instances
            if instance["scene"].get("queued") is False
        ]
        assert len(evicted) == 1
        assert evicted[0]["scene"]["drop_reason"] == "queue_evicted"
        snapshot = ev_stub.scene_queue_snapshot()
        assert len(snapshot) == 4
        assert all(job["priority"] != 1 for job in snapshot)
        assert any(job["priority"] == 99 for job in snapshot)

    def test_firing_never_calls_generation_backend(self, world, monkeypatch):
        calls: list[str] = []

        def fake_generate(instance, record):
            calls.append(instance["id"])
            return {
                "status": "generated",
                "ref_id": instance.get("scene_ref_id"),
                "title": "生成场景",
                "description": "generated",
                "image_url": None,
            }

        monkeypatch.setattr(ev_stub, "_try_core_scene_generation", fake_generate)
        instances = [
            ev_stub.fire_event(self._scene_event(world, priority)["id"])
            for priority in (10, 9, 8, 7)
        ]
        # 触发阶段一次都没调后端 —— 队列真的把生成推迟了。
        assert calls == []
        for instance in instances:
            assert instance["scene"]["status"] == "placeholder"

        processed = ev_stub.process_scene_queue()
        assert [item["instance_id"] for item in processed] == [
            instance["id"] for instance in instances
        ]
        assert calls == [instance["id"] for instance in instances]
        for instance in instances:
            assert instance["scene"]["status"] == "generated"
            assert instance["scene"]["queued"] is False

    def test_generation_failure_keeps_placeholder(self, world, monkeypatch):
        monkeypatch.setattr(
            ev_stub, "_try_core_scene_generation", lambda instance, record: None
        )
        instance = ev_stub.fire_event(self._scene_event(world, 5)["id"])
        processed = ev_stub.process_scene_queue()
        assert [item["status"] for item in processed] == ["placeholder"]
        assert instance["scene"]["status"] == "placeholder"
        assert instance["scene"]["queued"] is False

    def test_tick_world_drains_scene_queue(self, world, monkeypatch):
        monkeypatch.setattr(
            ev_stub,
            "_try_core_scene_generation",
            lambda instance, record: {
                "status": "generated",
                "ref_id": instance.get("scene_ref_id"),
                "title": "生成场景",
                "description": "generated",
                "image_url": None,
            },
        )
        instance = ev_stub.fire_event(self._scene_event(world, 5)["id"])
        ev_stub.tick_world(world, now=1000.0)
        assert instance["scene"]["status"] == "generated"


# ---------------------------------------------------------------------------
# world.event.resolved 广播
# ---------------------------------------------------------------------------


class TestResolveBroadcast:
    """§4.6 #4 — resolving an instance publishes ``world.event.resolved``."""

    def test_resolve_publishes_once(self, world, monkeypatch):
        from xijian_api.routes import ws_routes

        seen: list[tuple[str, dict]] = []

        def capture(event_type: str, data: dict | None = None) -> None:
            seen.append((event_type, data or {}))

        monkeypatch.setattr(ws_routes, "publish_event", capture)
        event = _make_event(world)
        instance = ev_stub.fire_event(event["id"], now=1000.0)

        resolved = ev_stub.resolve_instance(instance["id"], now=1005.0)
        assert resolved["resolved_at"] == pytest.approx(1005.0)
        resolved_events = [
            payload for event_type, payload in seen
            if event_type == "world.event.resolved"
        ]
        assert len(resolved_events) == 1
        assert resolved_events[0]["instance_id"] == instance["id"]
        assert resolved_events[0]["event_id"] == event["id"]
        assert resolved_events[0]["resolved_at"] == pytest.approx(1005.0)

        # 第二次 resolve 幂等，不重复广播。
        again = ev_stub.resolve_instance(instance["id"], now=1010.0)
        assert again["resolved_at"] == pytest.approx(1005.0)
        assert len(
            [entry for entry in seen if entry[0] == "world.event.resolved"]
        ) == 1

    def test_resolve_unknown_instance_returns_none(self):
        assert ev_stub.resolve_instance("inst_phantom") is None
