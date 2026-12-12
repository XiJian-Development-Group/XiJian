"""世界导演：只接受合法 JSON 补丁，越界值与未知键一律丢掉。"""

from __future__ import annotations

import pytest

from xijian_api.stubs import world_director
from xijian_api.stubs import world_environment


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
