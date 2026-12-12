"""世界导演：只接受合法 JSON 补丁，越界值与未知键一律丢掉。"""

from __future__ import annotations

import importlib
import json

import pytest

from xijian_api.stubs import events as events_stub
from xijian_api.stubs import npcs as npcs_stub
from xijian_api.stubs import pois as pois_stub
from xijian_api.stubs import state
from xijian_api.stubs import world_audit
from xijian_api.stubs import world_director
from xijian_api.stubs import world_economy_state as economy_stub
from xijian_api.stubs import world_environment
from xijian_api.stubs import worlds as worlds_stub


@pytest.fixture()
def world_id(client, auth_headers):
    response = client.post("/v1/xijian/worlds", json={"name": "导演测试世界"},
                           headers=auth_headers)
    assert response.status_code == 201
    wid = response.get_json()["id"]
    yield wid
    world_environment.delete(wid)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def test_parses_plain_json():
    directive = world_director.parse_directive('{"weather": "rain", "time_of_day": 480}')
    assert directive["weather"] == "rain"
    assert directive["time_of_day"] == 480


def test_parses_fenced_json():
    raw = '```json\n{"weather": "snow"}\n```'
    assert world_director.parse_directive(raw)["weather"] == "snow"


def test_unknown_weather_is_dropped():
    directive = world_director.parse_directive('{"weather": "紫色浓雾"}')
    assert "weather" not in directive


def test_time_is_wrapped_into_a_day():
    directive = world_director.parse_directive('{"time_of_day": 1500}')
    assert directive["time_of_day"] == 60


def test_non_numeric_time_is_dropped():
    assert "time_of_day" not in world_director.parse_directive('{"time_of_day": "傍晚"}')


def test_garbage_returns_empty_patch():
    assert world_director.parse_directive("好的，我这就调整世界。") == {}
    assert world_director.parse_directive("") == {}
    assert world_director.parse_directive("[1,2,3]") == {}


# ---------------------------------------------------------------------------
# 一轮
# ---------------------------------------------------------------------------


def test_run_once_applies_valid_directive(world_id):
    def fake(messages):
        assert "世界" in messages[-1]["content"]
        return '{"weather": "storm", "time_of_day": 1380, "note": "夜里起风"}'

    entry = world_director.run_once(world_id, complete=fake)
    assert entry["applied"]["weather"] == "storm"
    env = world_environment.get(world_id)
    assert env is not None
    assert env["weather"] == "storm"
    assert env["time_of_day"] == 1380
    assert world_director.history(world_id)[0]["note"] == "夜里起风"


def test_run_once_ignores_empty_patch(world_id):
    before = world_environment.ensure_environment(world_id)["weather"]

    entry = world_director.run_once(world_id, complete=lambda messages: "{}")
    assert entry["applied"] == {}
    assert world_environment.get(world_id)["weather"] == before


def test_backend_failure_is_recorded_not_raised(world_id):
    def boom(messages):
        raise RuntimeError("backend down")

    entry = world_director.run_once(world_id, complete=boom)
    assert entry["applied"] == {}
    assert "backend down" in entry["error"]


def test_history_is_newest_first(world_id):
    world_director.run_once(world_id, complete=lambda m: '{"weather": "rain"}')
    world_director.run_once(world_id, complete=lambda m: '{"weather": "clear"}')
    history = world_director.history(world_id)
    assert history[0]["applied"]["weather"] == "clear"
    assert history[1]["applied"]["weather"] == "rain"


def test_scheduler_respects_disable_flag(monkeypatch):
    monkeypatch.setenv("XIJIAN_WORLD_DIRECTOR", "0")
    assert world_director.start_scheduler() == {"started": False, "reason": "disabled_by_env"}
    assert world_director.scheduler_status()["enabled_by_env"] is False


# ---------------------------------------------------------------------------
# v2 §4.4 天气词表与广播
# ---------------------------------------------------------------------------


def test_weather_vocabulary_is_shared_with_environment():
    assert world_environment.WEATHER_VALUES == world_director.WEATHER_VALUES
    assert world_environment.DEFAULT_WEATHER in world_director.WEATHER_VALUES


def test_director_still_rejects_sunny():
    # 词表统一是环境层归一，导演的严格校验不能放宽。
    assert "weather" not in world_director.parse_directive('{"weather": "sunny"}')


def test_director_patch_broadcasts_environment_change(world_id, monkeypatch):
    from xijian_api.routes import ws_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        ws_routes,
        "publish_event",
        lambda event_type, data=None: events.append((event_type, data)),
    )
    world_director.run_once(world_id, complete=lambda messages: '{"weather": "storm"}')
    assert len(events) == 1
    event_type, payload = events[0]
    assert event_type == "world.environment.changed"
    assert payload["world_id"] == world_id
    assert payload["weather"] == "storm"
    for key in ("time_of_day", "light_level", "day", "season"):
        assert key in payload


def test_director_noop_patch_does_not_broadcast(world_id, monkeypatch):
    from xijian_api.routes import ws_routes

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        ws_routes,
        "publish_event",
        lambda event_type, data=None: events.append((event_type, data)),
    )
    world_director.run_once(world_id, complete=lambda messages: "{}")
    assert events == []


# ---------------------------------------------------------------------------
# HTTP 面
# ---------------------------------------------------------------------------


def test_director_endpoints_expose_history(client, auth_headers, world_id):
    run = client.post(f"/v1/xijian/worlds/{world_id}/director/run", headers=auth_headers)
    assert run.status_code == 201

    status = client.get(f"/v1/xijian/worlds/{world_id}/director", headers=auth_headers)
    assert status.status_code == 200
    body = status.get_json()
    assert "scheduler" in body
    assert "clear" in body["weather_values"]
    assert isinstance(body["history"], list)


def test_director_endpoints_404_for_unknown_world(client, auth_headers):
    response = client.get("/v1/xijian/worlds/world_missing/director", headers=auth_headers)
    assert response.status_code == 404


def test_director_endpoint_serves_persisted_history(client, auth_headers, world_id):
    client.post(f"/v1/xijian/worlds/{world_id}/director/run", headers=auth_headers)
    body = client.get(f"/v1/xijian/worlds/{world_id}/director", headers=auth_headers).get_json()
    assert body["history"]
    assert world_audit.list_log(world_id=world_id, action="director")


# ---------------------------------------------------------------------------
# §4.7 输入扩展：最近事件 / POI / 经济 / 季节
# ---------------------------------------------------------------------------


def _section(prompt: str, header: str) -> list[str]:
    """取出 prompt 中某个小节下面连续的 "- " 行。"""
    lines = prompt.splitlines()
    assert header in lines, f"prompt 缺少小节 {header!r}"
    start = lines.index(header)
    rows: list[str] = []
    for line in lines[start + 1:]:
        if not line.startswith("- "):
            break
        rows.append(line)
    return rows


@pytest.fixture()
def poi_tree(world_id):
    root = pois_stub.create(world_id=world_id, name="主城", kind="map")
    region = pois_stub.create(
        world_id=world_id, name="集市", kind="region", parent_id=root["id"]
    )
    shops = [
        pois_stub.create(
            world_id=world_id, name=f"铺子{i:02d}", kind="shop", parent_id=region["id"]
        )
        for i in range(13)
    ]
    return {"root": root, "region": region, "shops": shops}


@pytest.fixture()
def fired_event(world_id):
    event = events_stub.create_event(
        world_id=world_id,
        kind="common",
        name="夜半钟声",
        trigger_config={"type": "interval", "seconds": 60},
    )
    npc = npcs_stub.create(world_id=world_id, name="钟楼人")
    instance = events_stub.fire_event(event["id"], affected_npcs=[npc["id"]])
    return event, instance, npc


def test_prompt_shows_events_pois_economy_and_season(world_id, poi_tree, fired_event):
    event, instance, npc = fired_event
    world_environment.patch_environment(world_id, {"day": 31, "weather": "rain"})
    economy_stub.update(world_id, {"inflation_rate": 0.02, "liquidity_index": 1.1})

    prompt = world_director.build_prompt(world_id)

    assert "季节：summer（第 31 天）" in prompt
    assert "经济：通胀率 0.02，流动性 1.1" in prompt
    event_lines = _section(prompt, "最近事件：")
    assert len(event_lines) == 1
    assert "夜半钟声" in event_lines[0]
    assert "影响 1 个 NPC" in event_lines[0]
    poi_lines = _section(prompt, f"地点（最多 {world_director.MAX_PROMPT_POIS} 个）：")
    assert len(poi_lines) == world_director.MAX_PROMPT_POIS
    assert any("（map）" in line for line in poi_lines)


def test_prompt_without_data_says_none(world_id):
    prompt = world_director.build_prompt(world_id)
    assert _section(prompt, "最近事件：") == ["- （无）"]
    assert _section(prompt, f"地点（最多 {world_director.MAX_PROMPT_POIS} 个）：") == ["- （无）"]
    assert _section(prompt, f"世界里的 NPC（最多 {world_director.MAX_PROMPT_NPCS} 个）：") == ["- （无）"]


def test_prompt_caps_npc_roster_and_persona_length(world_id):
    for i in range(7):
        npcs_stub.create(world_id=world_id, name=f"NPC{i}", persona_doc="甲" * 200)

    prompt = world_director.build_prompt(world_id)

    npc_lines = _section(prompt, f"世界里的 NPC（最多 {world_director.MAX_PROMPT_NPCS} 个）：")
    assert len(npc_lines) == world_director.MAX_PROMPT_NPCS
    for line in npc_lines:
        persona = line.split("：", 1)[1]
        assert len(persona) == world_director.PERSONA_PROMPT_CHARS


def test_prompt_stays_within_budget(world_id, poi_tree):
    for i in range(5):
        npcs_stub.create(
            world_id=world_id,
            name="长名字角色" + str(i) * 8,
            persona_doc="设定" * 200,
        )
    event = events_stub.create_event(
        world_id=world_id,
        kind="common",
        name="名" * 40,
        trigger_config={"type": "interval", "seconds": 60},
    )
    for _ in range(6):
        events_stub.fire_event(event["id"])

    prompt = world_director.build_prompt(world_id)

    assert len(prompt) <= 2000
    assert len(_section(prompt, "最近事件：")) == world_director.MAX_PROMPT_EVENTS


# ---------------------------------------------------------------------------
# §4.7 可改字段：season / npc_state_hint / event_hint
# ---------------------------------------------------------------------------


def test_season_vocabulary_matches_environment():
    assert world_environment.SEASON_ORDER == world_director.SEASON_VALUES


def test_parse_season_whitelist():
    assert world_director.parse_directive('{"season": "monsoon"}') == {}
    assert world_director.parse_directive('{"season": "autumn"}')["season"] == "autumn"


def test_parse_npc_hints_capped_and_clamped():
    raw = json.dumps({
        "npc_state_hint": {
            "npc_a": {"mood": 50},
            "npc_b": {"mood": -99},
            "npc_c": {"mood": "狂喜"},
            "npc_d": {"mood": 3},
            "npc_e": {"mood": 1},
        }
    })
    hints = world_director.parse_directive(raw)["npc_state_hint"]
    assert hints == {
        "npc_a": {"mood": 20},
        "npc_b": {"mood": -20},
        "npc_d": {"mood": 3},
    }


def test_parse_npc_hints_rejects_wrong_shapes():
    assert "npc_state_hint" not in world_director.parse_directive('{"npc_state_hint": []}')
    assert "npc_state_hint" not in world_director.parse_directive(
        '{"npc_state_hint": {"npc_a": 5}}'
    )
    assert "npc_state_hint" not in world_director.parse_directive(
        '{"npc_state_hint": {"npc_a": {"energy": 5}}}'
    )


def test_parse_event_hint_keeps_bare_id():
    directive = world_director.parse_directive('{"event_hint": " evt_123 "}')
    assert directive["event_hint"] == "evt_123"


def test_parse_unknown_keys_are_dropped():
    directive = world_director.parse_directive(
        '{"weather": "rain", "advance_plot": true, "character_state": {"mood": 30}}'
    )
    assert directive == {"weather": "rain"}


def test_run_once_rejects_season_the_day_has_not_reached(world_id):
    entry = world_director.run_once(world_id, complete=lambda messages: '{"season": "winter"}')
    assert entry["applied"] == {}
    assert entry["dropped"] == [
        {"key": "season", "value": "winter", "reason": "season_does_not_match_day"}
    ]
    assert world_environment.ensure_environment(world_id)["season"] == "spring"


def test_run_once_repairs_a_stale_season_after_the_day_crossed(world_id):
    world_environment.patch_environment(world_id, {"day": 31})
    env = world_environment.ensure_environment(world_id)
    env["season"] = "spring"  # 时钟已跨季，记录还停在上一季
    state.world_environment[world_id] = env

    entry = world_director.run_once(world_id, complete=lambda messages: '{"season": "summer"}')

    assert entry["applied"]["season"] == "summer"
    assert world_environment.ensure_environment(world_id)["season"] == "summer"


def test_run_once_applies_mood_hint(world_id):
    npc = npcs_stub.create(world_id=world_id, name="路人", state_json={"mood": 40})
    payload = json.dumps({"npc_state_hint": {npc["id"]: {"mood": 15}}})

    entry = world_director.run_once(world_id, complete=lambda messages: payload)

    assert entry["npc_state_hint"] == {npc["id"]: {"mood": 15.0}}
    assert entry["dropped"] == []
    assert state.npcs[npc["id"]]["state_json"]["mood"] == 55.0


def test_run_once_drops_hints_for_unknown_or_foreign_npc(world_id):
    other = worlds_stub.create(name="别处")
    foreign = npcs_stub.create(world_id=other["id"], name="外人")
    payload = json.dumps({
        "npc_state_hint": {"npc_missing": {"mood": 5}, foreign["id"]: {"mood": 5}}
    })

    entry = world_director.run_once(world_id, complete=lambda messages: payload)

    assert entry["npc_state_hint"] == {}
    assert {item["reason"] for item in entry["dropped"]} == {"unknown_npc"}
    assert "mood" not in state.npcs[foreign["id"]]["state_json"]


def test_run_once_fires_an_enabled_event_hint(world_id):
    event = events_stub.create_event(
        world_id=world_id,
        kind="common",
        name="钟声",
        trigger_config={"type": "interval", "seconds": 60},
    )
    payload = json.dumps({"event_hint": event["id"]})

    entry = world_director.run_once(world_id, complete=lambda messages: payload)

    assert entry["event_hint"]["event_id"] == event["id"]
    instance_id = entry["event_hint"]["instance_id"]
    assert state.world_event_instances[instance_id]["event_id"] == event["id"]


def test_run_once_rejects_disabled_foreign_and_unknown_event_hints(world_id):
    disabled = events_stub.create_event(
        world_id=world_id,
        kind="common",
        name="停用事件",
        trigger_config={"type": "interval", "seconds": 60},
        is_enabled=False,
    )
    other = worlds_stub.create(name="别处")
    foreign = events_stub.create_event(
        world_id=other["id"],
        kind="common",
        name="别处事件",
        trigger_config={"type": "interval", "seconds": 60},
    )
    cases = [
        (disabled["id"], "disabled"),
        (foreign["id"], "other_world"),
        ("evt_missing", "unknown_event"),
    ]
    for event_id, reason in cases:
        entry = world_director.run_once(
            world_id, complete=lambda m, eid=event_id: json.dumps({"event_hint": eid})
        )
        assert entry["event_hint"] is None
        assert entry["dropped"][0]["reason"] == reason


def test_event_hint_does_not_advance_character_state(world_id):
    event = events_stub.create_event(
        world_id=world_id,
        kind="common",
        name="无效果事件",
        trigger_config={"type": "interval", "seconds": 60},
    )
    before = dict(state.character_states)
    world_director.run_once(
        world_id, complete=lambda messages: json.dumps({"event_hint": event["id"]})
    )
    assert dict(state.character_states) == before


# ---------------------------------------------------------------------------
# §4.7 落盘：决策写 world_audit_log，重启读得到
# ---------------------------------------------------------------------------


def test_decisions_land_in_the_world_audit_log(world_id):
    world_director.run_once(
        world_id,
        complete=lambda messages: '{"weather": "rain", "note": "下雨"}',
        now=1000.0,
    )
    world_director.run_once(
        world_id, complete=lambda messages: '{"weather": "clear"}', now=1060.0
    )

    rows = world_audit.list_log(world_id=world_id, action="director")

    assert len(rows) == 2
    assert rows[0]["actor"] == "scheduler"
    assert rows[0]["payload"]["applied"] == {"weather": "clear"}
    assert rows[1]["payload"]["note"] == "下雨"
    assert rows[0]["payload"]["seq"] > rows[1]["payload"]["seq"]


def test_history_orders_same_second_rounds_by_seq(world_id):
    # ``now_ts`` 只有整秒精度，同一秒内两轮的 created_at 相同，
    # 次序由 payload.seq 决定。
    world_director.run_once(world_id, complete=lambda m: '{"weather": "rain"}', now=2000.0)
    world_director.run_once(world_id, complete=lambda m: '{"weather": "clear"}', now=2000.0)

    history = world_director.history(world_id)

    assert [entry["applied"]["weather"] for entry in history] == ["clear", "rain"]
    assert history[0]["seq"] > history[1]["seq"]


def test_history_is_read_from_the_audit_log(world_id):
    world_director.run_once(world_id, complete=lambda messages: '{"weather": "fog"}')
    world_audit.reset_for_world(world_id)
    assert world_director.history(world_id) == []


def test_history_survives_a_module_reload(world_id):
    world_director.run_once(world_id, complete=lambda messages: '{"weather": "storm"}')

    importlib.reload(world_director)

    history = world_director.history(world_id)
    assert history[0]["applied"] == {"weather": "storm"}
    assert history[0]["audit_id"]


def test_history_is_newest_first_after_a_reload(world_id):
    world_director.run_once(world_id, complete=lambda messages: '{"weather": "rain"}')
    world_director.run_once(world_id, complete=lambda messages: '{"weather": "clear"}')
    importlib.reload(world_director)
    history = world_director.history(world_id)
    assert [entry["applied"]["weather"] for entry in history] == ["clear", "rain"]
