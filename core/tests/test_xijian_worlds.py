"""Tests for ``stubs.worlds`` (A4.2) and ``/v1/xijian/worlds/*``.

The A4.2 worlds surface covers:

* **CRUD** — create / list / get / patch / delete (operator-driven).
* **State & views** — combined view (world + env + compute config +
  NPC count), white-listed state-patch.
* **Lifecycle** — switch-active, two-step reset (AC-4 double-confirm).
* **Cross-module** — environment / compute-config / audit / NPC list
  routing from the world surface.
* **Legacy aliases** — pre-A4.2 transition / add_event endpoints
  are kept so old test fixtures still work.

Auth: every endpoint requires a Bearer token.  Auth coverage lives
in :class:`TestAuthCoverage` at the bottom.

  测试世界的 CRUD 操作和状态管理。
  验证世界的创建、读取、更新和删除功能。
"""

from __future__ import annotations

import os
import time

import pytest

from xijian_api.stubs import (
    npcs as npcs_stub,
)
from xijian_api.stubs import (
    state as stubs_state,
)
from xijian_api.stubs import (
    world_audit as audit_stub,
)
from xijian_api.stubs import (
    world_compute_config as wcc_stub,
)
from xijian_api.stubs import (
    world_environment as env_stub,
)
from xijian_api.stubs import (
    worlds as worlds_stub,
)
from xijian_api.stubs.worlds import (
    DEFAULT_WORLD_ID,
    RESET_TOKEN_TTL_SECONDS,
    WHITELISTED_STATE_FIELDS,
    WorldError,
)


# ---------------------------------------------------------------------------
# Fixtures
# 测试夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def world(client, auth_headers):
    """通过 HTTP 接口创建世界并返回其 id。"""
    body = {
        "name": "Test World",
        "world_doc_path": "worlds/test/lore.md",
        "config_path": "worlds/test/config.json",
        "state_doc_path": "worlds/test/state.json",
    }
    res = client.post("/v1/xijian/worlds", json=body, headers=auth_headers)
    assert res.status_code == 201, res.get_json()
    return res.get_json()["id"]


# ---------------------------------------------------------------------------
# 纯辅助函数
# ---------------------------------------------------------------------------


class TestWhitelistedFields:
    def test_state_whitelist_is_frozen(self):
        # 规格 Dev.md §4.3.3 —— 这些是规范的系统维度。
        assert "economy" in WHITELISTED_STATE_FIELDS
        assert "health" in WHITELISTED_STATE_FIELDS
        assert "diet" in WHITELISTED_STATE_FIELDS
        assert "stamina" in WHITELISTED_STATE_FIELDS
        assert "mentality" in WHITELISTED_STATE_FIELDS

    def test_token_ttl_is_60_seconds(self):
        assert RESET_TOKEN_TTL_SECONDS == 60.0


# ---------------------------------------------------------------------------
# CRUD
# CRUD
# ---------------------------------------------------------------------------


class TestCreateWorld:
    def test_create_minimal(self, client, auth_headers):
        res = client.post(
            "/v1/xijian/worlds",
            json={"name": "W1"},
            headers=auth_headers,
        )
        assert res.status_code == 201
        data = res.get_json()
        assert data["name"] == "W1"
        assert data["is_active"] is True
        assert data["world_doc_path"] == ""
        assert data["config_path"] == ""
        assert data["state_doc_path"] == ""
        assert "id" in data
        assert "created_at" in data
        assert "updated_at" in data

    def test_create_full(self, client, auth_headers):
        body = {
            "name": "W2",
            "world_doc_path": "worlds/w2/lore.md",
            "config_path": "worlds/w2/config.json",
            "state_doc_path": "worlds/w2/state.json",
            "world_id": "world_my_w2",
            "is_active": False,
        }
        res = client.post("/v1/xijian/worlds", json=body, headers=auth_headers)
        assert res.status_code == 201
        data = res.get_json()
        assert data["id"] == "world_my_w2"
        assert data["is_active"] is False

    def test_create_missing_name_returns_400(self, client, auth_headers):
        res = client.post("/v1/xijian/worlds", json={}, headers=auth_headers)
        assert res.status_code == 400
        assert res.get_json().get("error", {}).get("code") == "missing_name"

    def test_create_invalid_body_returns_400(self, client, auth_headers):
        res = client.post(
            "/v1/xijian/worlds",
            data="not json",
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert res.get_json().get("error", {}).get("code") == "invalid_body"

    def test_create_duplicate_id_returns_400(self, client, auth_headers):
        body = {"name": "Dup", "world_id": "world_dup_test"}
        res = client.post("/v1/xijian/worlds", json=body, headers=auth_headers)
        assert res.status_code == 201
        res = client.post("/v1/xijian/worlds", json=body, headers=auth_headers)
        assert res.status_code == 400
        assert res.get_json().get("error", {}).get("code") == "world_error"

    def test_create_materializes_env_and_compute(self, client, auth_headers):
        res = client.post(
            "/v1/xijian/worlds",
            json={"name": "Side Effect"},
            headers=auth_headers,
        )
        wid = res.get_json()["id"]
        assert wid in stubs_state.world_environment
        assert wid in stubs_state.world_compute_config
        # 审计日志获得一条 "create" 条目。
        entries = audit_stub.list_log(world_id=wid, action="create")
        assert any(e["action"] == "create" for e in entries)


class TestListWorlds:
    def test_list_includes_seeded_demo(self, client, auth_headers):
        res = client.get("/v1/xijian/worlds", headers=auth_headers)
        assert res.status_code == 200
        data = res.get_json()
        ids = [w["id"] for w in data["data"]]
        assert DEFAULT_WORLD_ID in ids

    def test_list_orders_active_first(self, client, auth_headers):
        # Create an inactive one and an active one.
        # 创建 — an inactive one and an active one.
        client.post(
            "/v1/xijian/worlds",
            json={"name": "Inactive", "world_id": "world_inactive_test", "is_active": False},
            headers=auth_headers,
        )
        client.post(
            "/v1/xijian/worlds",
            json={"name": "Active", "world_id": "world_active_test"},
            headers=auth_headers,
        )
        res = client.get("/v1/xijian/worlds", headers=auth_headers)
        names = [w["name"] for w in res.get_json()["data"]]
        # 激活条目排在未激活条目之前。
        active_idx = names.index("Active")
        inactive_idx = names.index("Inactive")
        assert active_idx < inactive_idx


class TestGetWorld:
    def test_get_returns_record(self, client, auth_headers, world):
        res = client.get(f"/v1/xijian/worlds/{world}", headers=auth_headers)
        assert res.status_code == 200
        data = res.get_json()
        assert data["id"] == world

    def test_get_unknown_returns_404(self, client, auth_headers):
        res = client.get("/v1/xijian/worlds/world_phantom", headers=auth_headers)
        assert res.status_code == 404
        assert res.get_json().get("error", {}).get("code") == "world_not_found"


class TestPatchWorld:
    def test_patch_mutable_field(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}",
            json={"name": "Renamed", "world_doc_path": "new/lore.md"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["name"] == "Renamed"
        assert data["world_doc_path"] == "new/lore.md"

    def test_patch_id_immutable(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}",
            json={"id": "world_other"},
            headers=auth_headers,
        )
        assert res.status_code == 400

    def test_patch_unknown_returns_404(self, client, auth_headers):
        res = client.patch(
            "/v1/xijian/worlds/world_phantom",
            json={"name": "x"},
            headers=auth_headers,
        )
        assert res.status_code == 404


class TestDeleteWorld:
    def test_delete_succeeds(self, client, auth_headers, world):
        res = client.delete(f"/v1/xijian/worlds/{world}", headers=auth_headers)
        assert res.status_code == 200
        assert res.get_json()["deleted"] is True
        # 后续 get → 404。
        res = client.get(f"/v1/xijian/worlds/{world}", headers=auth_headers)
        assert res.status_code == 404

    def test_delete_unknown_returns_404(self, client, auth_headers):
        res = client.delete("/v1/xijian/worlds/world_phantom", headers=auth_headers)
        assert res.status_code == 404

    def test_delete_writes_audit_before_removal(self, client, auth_headers, world):
        client.delete(f"/v1/xijian/worlds/{world}", headers=auth_headers)
        # 审计日志仍保留该条目。
        entries = audit_stub.list_log(world_id=world, action="delete")
        assert any(e["action"] == "delete" for e in entries)


# ---------------------------------------------------------------------------
# State & views
# 状态 — & views
# ---------------------------------------------------------------------------


class TestWorldState:
    def test_get_state_combined(self, client, auth_headers, world):
        res = client.get(f"/v1/xijian/worlds/{world}/state", headers=auth_headers)
        assert res.status_code == 200
        data = res.get_json()
        assert data["world_id"] == world
        assert "environment" in data
        assert "compute_config" in data
        assert data["environment"]["weather"] == env_stub.DEFAULT_WEATHER
        assert data["compute_config"]["active_tier"] == wcc_stub.DEFAULT_ACTIVE_TIER
        assert data["npc_count"] == 0

    def test_get_state_unknown_returns_404(self, client, auth_headers):
        res = client.get(
            "/v1/xijian/worlds/world_phantom/state", headers=auth_headers
        )
        assert res.status_code == 404

    def test_patch_state_whitelisted(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/state",
            json={"economy": 42, "health": 95},
            headers=auth_headers,
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["state"]["economy"] == 42
        assert data["state"]["health"] == 95

    def test_patch_state_unknown_field_is_silently_accepted(
        self, client, auth_headers, world
    ):
        # 前向兼容 — 未知键会被存储但记录 DEBUG 日志。
        res = client.patch(
            f"/v1/xijian/worlds/{world}/state",
            json={"custom_metric": 99},
            headers=auth_headers,
        )
        assert res.status_code == 200

    def test_patch_state_unknown_world(self, client, auth_headers):
        res = client.patch(
            "/v1/xijian/worlds/world_phantom/state",
            json={"economy": 10},
            headers=auth_headers,
        )
        assert res.status_code == 404

    def test_patch_state_doc(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/state/doc",
            json={"state_doc_path": "new/state.json"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        assert res.get_json()["state_doc_path"] == "new/state.json"


# ---------------------------------------------------------------------------
# 生命周期 — 切换 / 重置
# ---------------------------------------------------------------------------


class TestSwitchActive:
    def test_switch_marks_last_active(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/switch", headers=auth_headers
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["last_active_at"] is not None
        assert data["last_active_at"] > 0

    def test_switch_inactive_world_returns_409(self, client, auth_headers):
        client.post(
            "/v1/xijian/worlds",
            json={"name": "Inactive", "world_id": "world_inactive_switch", "is_active": False},
            headers=auth_headers,
        )
        res = client.post(
            "/v1/xijian/worlds/world_inactive_switch/switch",
            headers=auth_headers,
        )
        assert res.status_code == 409
        assert res.get_json().get("error", {}).get("code") == "world_inactive"

    def test_switch_unknown_returns_404(self, client, auth_headers):
        res = client.post(
            "/v1/xijian/worlds/world_phantom/switch", headers=auth_headers
        )
        assert res.status_code == 404


class TestReset:
    def test_full_reset_flow(self, client, auth_headers, world):
        # 添加一个 NPC，以便验证重置会清除它。
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "Test NPC"},
            headers=auth_headers,
        )
        # Patch some state to make sure reset clears it.
        # 补丁 — some state to make sure reset clears it.
        client.patch(
            f"/v1/xijian/worlds/{world}/state",
            json={"economy": 99},
            headers=auth_headers,
        )
        # 预览。
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/preview", headers=auth_headers
        )
        assert res.status_code == 200
        token = res.get_json()["reset_token"]
        # 确认。
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={"reset_token": token},
            headers=auth_headers,
        )
        assert res.status_code == 200
        # World still exists with the same id but defaults reapplied.
        # 世界 — still exists with the same id but defaults reapplied.
        res = client.get(f"/v1/xijian/worlds/{world}/state", headers=auth_headers)
        assert res.status_code == 200
        state = res.get_json()
        assert "economy" not in state["environment"]
        # NPC 已被清除。
        # NPC —— 已被清除。
        assert state["npc_count"] == 0

    def test_confirm_without_token_returns_400(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={},
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert res.get_json().get("error", {}).get("code") == "missing_reset_token"

    def test_confirm_with_bad_token_returns_403(self, client, auth_headers, world):
        client.post(
            f"/v1/xijian/worlds/{world}/reset/preview", headers=auth_headers
        )
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={"reset_token": "wrong-token"},
            headers=auth_headers,
        )
        assert res.status_code == 403
        assert res.get_json().get("error", {}).get("code") == "reset_token_mismatch"

    def test_confirm_without_preview_returns_409(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={"reset_token": "any"},
            headers=auth_headers,
        )
        assert res.status_code == 409
        assert res.get_json().get("error", {}).get("code") == "no_pending_reset"

    def test_confirm_with_expired_token_returns_408(self, client, auth_headers, world, monkeypatch):
        # 发起一次预览，然后将时间推进超过 TTL。
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/preview", headers=auth_headers
        )
        token = res.get_json()["reset_token"]
        # 使用 stub 层时钟补丁 —— 路由不暴露 `now`，
        # 因此我们直接修改 token 存储。
        handle = worlds_stub._reset_tokens[world]
        handle["expires_at"] = time.time() - 1
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={"reset_token": token},
            headers=auth_headers,
        )
        assert res.status_code == 408
        assert res.get_json().get("error", {}).get("code") == "reset_token_expired"

    def test_cancel_reset_drops_token(self, client, auth_headers, world):
        client.post(
            f"/v1/xijian/worlds/{world}/reset/preview", headers=auth_headers
        )
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/cancel", headers=auth_headers
        )
        assert res.status_code == 200
        # 现在确认应失败，返回 no_pending_reset。
        res = client.post(
            f"/v1/xijian/worlds/{world}/reset/confirm",
            json={"reset_token": "x"},
            headers=auth_headers,
        )
        assert res.status_code == 409


# ---------------------------------------------------------------------------
# 跨模块 — env / compute / audit / npcs
# ---------------------------------------------------------------------------


class TestEnvironment:
    def test_get_environment(self, client, auth_headers, world):
        res = client.get(
            f"/v1/xijian/worlds/{world}/environment", headers=auth_headers
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["weather"] == env_stub.DEFAULT_WEATHER

    def test_patch_environment(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"weather": "rain", "time_of_day": 360},
            headers=auth_headers,
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["weather"] == "rain"
        assert data["time_of_day"] == 360
        # light_level 从 time_of_day 自动推导。
        assert 0.0 <= data["light_level"] <= 1.0

    def test_environment_unknown_world_returns_404(self, client, auth_headers):
        res = client.get(
            "/v1/xijian/worlds/world_phantom/environment", headers=auth_headers
        )
        assert res.status_code == 404

    # -- v2 §4.4 天气词表统一 -------------------------------------------------

    def test_default_weather_uses_director_vocabulary(self):
        from xijian_api.stubs import world_director as director_stub

        assert env_stub.DEFAULT_WEATHER == "clear"
        assert env_stub.WEATHER_VALUES == director_stub.WEATHER_VALUES
        assert "sunny" not in env_stub.WEATHER_VALUES

    def test_environment_exposes_clock_fields(self, client, auth_headers, world):
        data = client.get(
            f"/v1/xijian/worlds/{world}/environment", headers=auth_headers
        ).get_json()
        assert data["day"] == 1
        assert data["season"] == "spring"
        assert data["time_scale"] == 60.0
        assert data["paused"] is False

    def test_patch_normalises_legacy_sunny(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"weather": "sunny"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        assert res.get_json()["weather"] == "clear"
        # 落盘后读回来也是规范值。
        assert env_stub.get(world)["weather"] == "clear"

    def test_patch_rejects_unknown_weather(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"weather": "紫色浓雾"},
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert res.get_json()["error"]["code"] == "environment_error"

    def test_patch_rejects_non_positive_time_scale(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"time_scale": 0},
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert res.get_json()["error"]["code"] == "environment_error"

    def test_patch_day_moves_the_season(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"day": 31},
            headers=auth_headers,
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["day"] == 31
        assert data["season"] == "summer"

    def test_patch_broadcasts_environment_changed(
        self, client, auth_headers, world, monkeypatch
    ):
        from xijian_api.routes import ws_routes

        events: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            ws_routes,
            "publish_event",
            lambda event_type, data=None: events.append((event_type, data)),
        )
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"weather": "rain"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        assert len(events) == 1
        event_type, payload = events[0]
        assert event_type == "world.environment.changed"
        assert payload["world_id"] == world
        assert payload["weather"] == "rain"
        for key in ("time_of_day", "light_level", "day", "season"):
            assert key in payload

    def test_patch_same_value_does_not_broadcast(
        self, client, auth_headers, world, monkeypatch
    ):
        from xijian_api.routes import ws_routes

        events: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            ws_routes,
            "publish_event",
            lambda event_type, data=None: events.append((event_type, data)),
        )
        # 新世界默认就是 clear，写回同值不算变化。
        res = client.patch(
            f"/v1/xijian/worlds/{world}/environment",
            json={"weather": "clear"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        assert events == []


class TestEnvSimulator:
    """环境模拟器：按设计 §4.4 的马尔可夫表漂移天气。"""

    class _FixedRandom:
        """返回固定随机数的替身，让采样结果可预测。"""

        def __init__(self, value: float) -> None:
            self._value = value

        def random(self) -> float:
            return self._value

    def _seed(self, world: str, **fields) -> dict:
        record = env_stub.ensure_environment(world)
        record.update(
            {
                "weather": "clear",
                "day": 1,
                "season": "spring",
                "time_of_day": 720,
                "last_weather_roll_total": None,
            }
        )
        record.update(fields)
        stubs_state.world_environment[world] = record
        return record

    def test_first_step_records_baseline_only(self, world):
        self._seed(world)
        sim = env_stub.EnvSimulator()
        summary = sim.step(world)
        assert summary["rolled"] is False
        assert summary["reason"] == "baseline"
        assert env_stub.get(world)["weather"] == "clear"

    def test_step_waits_for_thirty_world_minutes(self, world):
        # 绝对世界分钟 = day*1440 + time_of_day；基线取 720 分钟（day 1）。
        self._seed(world, last_weather_roll_total=1440.0 + 720.0)
        sim = env_stub.EnvSimulator(rng=self._FixedRandom(0.65))
        # 29 分钟：不掷。
        record = env_stub.get(world)
        record["time_of_day"] = 749
        stubs_state.world_environment[world] = record
        assert sim.step(world) is None
        # 满 30 分钟：掷一次。
        record["time_of_day"] = 750
        stubs_state.world_environment[world] = record
        summary = sim.step(world)
        assert summary["rolled"] is True
        assert summary["weather"] == "cloudy"

    def test_roll_samples_the_markov_row(self, world):
        self._seed(world)
        sim = env_stub.EnvSimulator(rng=self._FixedRandom(0.65))
        summary = sim.roll(world)
        # clear 行（字典序 clear 0.60, cloudy 0.30, windy 0.10）→ 0.65 落在 cloudy。
        assert summary["previous"] == "clear"
        assert summary["weather"] == "cloudy"
        assert summary["changed"] is True

    def test_winter_rain_gains_a_snow_transition(self):
        winter = env_stub.transition_probabilities("rain", "winter")
        spring = env_stub.transition_probabilities("rain", "spring")
        assert winter["snow"] > 0
        assert "snow" not in spring
        assert winter["snow"] == pytest.approx(0.5 / 1.5)

    def test_summer_overcast_is_less_likely_to_rain(self):
        summer = env_stub.transition_probabilities("overcast", "summer")
        spring = env_stub.transition_probabilities("overcast", "spring")
        assert summer["rain"] < spring["rain"]

    def test_simulator_broadcasts_weather_change(self, world, monkeypatch):
        from xijian_api.routes import ws_routes

        self._seed(world)
        events: list[tuple[str, dict]] = []
        monkeypatch.setattr(
            ws_routes,
            "publish_event",
            lambda event_type, data=None: events.append((event_type, data)),
        )
        sim = env_stub.EnvSimulator(rng=self._FixedRandom(0.65))
        sim.roll(world)
        assert len(events) == 1
        event_type, payload = events[0]
        assert event_type == "world.environment.changed"
        assert payload["weather"] == "cloudy"
        assert payload["world_id"] == world

    def test_skips_inactive_worlds(self, world):
        self._seed(world, last_weather_roll_total=0.0)
        stubs_state.worlds[world]["is_active"] = False
        sim = env_stub.EnvSimulator(rng=self._FixedRandom(0.65))
        assert sim.step(world) is None
        assert env_stub.get(world)["weather"] == "clear"

    def test_simulator_respects_disable_flag(self, monkeypatch):
        monkeypatch.setenv("XIJIAN_ENV_SIM", "0")
        assert env_stub.start() == {"started": False, "reason": "disabled_by_env"}
        assert env_stub.status()["enabled_by_env"] is False

    def test_scheduler_can_start_and_stop(self, monkeypatch):
        monkeypatch.setenv("XIJIAN_ENV_SIM", "1")
        monkeypatch.setenv("XIJIAN_ENV_SIM_SECONDS", "1")
        env_stub.stop()
        try:
            started = env_stub.start()
            assert started["started"] is True
            # 启动时重读环境变量，间隔不再固定为构造时的默认值。
            assert started["interval_s"] == 1.0
            assert env_stub.status()["running"] is True
        finally:
            env_stub.stop()
        assert env_stub.status()["running"] is False


class TestComputeView:
    def test_get_compute(self, client, auth_headers, world):
        res = client.get(
            f"/v1/xijian/worlds/{world}/compute", headers=auth_headers
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["active_tier"] == wcc_stub.DEFAULT_ACTIVE_TIER
        assert data["total_token_budget"] == wcc_stub.DEFAULT_TOTAL_TOKEN_BUDGET

    def test_patch_compute(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/compute",
            json={"max_npcs": 30},
            headers=auth_headers,
        )
        assert res.status_code == 200
        assert res.get_json()["max_npcs"] == 30

    def test_patch_compute_invalid_max_npcs(self, client, auth_headers, world):
        res = client.patch(
            f"/v1/xijian/worlds/{world}/compute",
            json={"max_npcs": 999},
            headers=auth_headers,
        )
        assert res.status_code == 400

    def test_flip_tier_to_high(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/compute/tier",
            json={"active_tier": "high_active"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["active_tier"] == "high_active"

    def test_flip_tier_invalid_returns_400(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/compute/tier",
            json={"active_tier": "loose"},
            headers=auth_headers,
        )
        assert res.status_code == 400

    def test_compute_unknown_world(self, client, auth_headers):
        res = client.get(
            "/v1/xijian/worlds/world_phantom/compute", headers=auth_headers
        )
        assert res.status_code == 404


class TestAuditView:
    def test_audit_lists_entries(self, client, auth_headers, world):
        # Trigger an audit-eligible action.
        # 触发器 — an audit-eligible action.
        client.patch(
            f"/v1/xijian/worlds/{world}",
            json={"name": "Renamed"},
            headers=auth_headers,
        )
        res = client.get(
            f"/v1/xijian/worlds/{world}/audit", headers=auth_headers
        )
        assert res.status_code == 200
        actions = [e["action"] for e in res.get_json()["entries"]]
        assert "update" in actions

    def test_audit_action_filter(self, client, auth_headers, world):
        client.patch(
            f"/v1/xijian/worlds/{world}",
            json={"name": "X"},
            headers=auth_headers,
        )
        client.post(
            f"/v1/xijian/worlds/{world}/compute/tier",
            json={"active_tier": "high_active"},
            headers=auth_headers,
        )
        res = client.get(
            f"/v1/xijian/worlds/{world}/audit?action=tier_change",
            headers=auth_headers,
        )
        assert res.status_code == 200
        entries = res.get_json()["entries"]
        assert all(e["action"] == "tier_change" for e in entries)

    def test_audit_unknown_world(self, client, auth_headers):
        res = client.get(
            "/v1/xijian/worlds/world_phantom/audit", headers=auth_headers
        )
        assert res.status_code == 404


class TestWorldNpcsView:
    def test_list_via_world(self, client, auth_headers, world):
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "A"},
            headers=auth_headers,
        )
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "B", "activity_tier": "high_active"},
            headers=auth_headers,
        )
        res = client.get(
            f"/v1/xijian/worlds/{world}/npcs", headers=auth_headers
        )
        assert res.status_code == 200
        names = [n["name"] for n in res.get_json()["npcs"]]
        assert "A" in names
        assert "B" in names

    def test_filter_by_tier(self, client, auth_headers, world):
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "LowNPC"},
            headers=auth_headers,
        )
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "HighNPC", "activity_tier": "high_active"},
            headers=auth_headers,
        )
        res = client.get(
            f"/v1/xijian/worlds/{world}/npcs?tier=high_active", headers=auth_headers
        )
        names = [n["name"] for n in res.get_json()["npcs"]]
        assert names == ["HighNPC"]

    def test_unknown_world_returns_404(self, client, auth_headers):
        res = client.get(
            "/v1/xijian/worlds/world_phantom/npcs", headers=auth_headers
        )
        assert res.status_code == 404


class TestWorldComputeSummary:
    def test_summary(self, client, auth_headers, world):
        client.post(
            "/v1/xijian/npcs",
            json={"world_id": world, "name": "X"},
            headers=auth_headers,
        )
        res = client.get(
            f"/v1/xijian/worlds/{world}/compute/summary", headers=auth_headers
        )
        assert res.status_code == 200
        data = res.get_json()
        assert data["npc_count"] == 1


class TestWorldsGlobalSummary:
    def test_summary(self, client, auth_headers):
        res = client.get("/v1/xijian/worlds/summary", headers=auth_headers)
        assert res.status_code == 200
        data = res.get_json()
        assert "worlds_total" in data
        assert "worlds_active" in data
        assert isinstance(data["worlds"], list)


# ---------------------------------------------------------------------------
# 旧版别名（A4.2 之前）
# ---------------------------------------------------------------------------


class TestLegacyTransition:
    def test_transition_writes_audit(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/transition",
            json={"to_location": "Shibuya", "transport": "walk"},
            headers=auth_headers,
        )
        assert res.status_code == 200
        # 审计日志有一条 "transition" 条目。
        entries = audit_stub.list_log(world_id=world, action="transition")
        assert any(e["action"] == "transition" for e in entries)

    def test_transition_missing_to_location(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/transition",
            json={"transport": "walk"},
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert res.get_json().get("error", {}).get("code") == "missing_to_location"

    def test_transition_unknown_world(self, client, auth_headers):
        res = client.post(
            "/v1/xijian/worlds/world_phantom/transition",
            json={"to_location": "X", "transport": "walk"},
            headers=auth_headers,
        )
        assert res.status_code == 404


class TestLegacyAddEvent:
    def test_add_event_creates_custom_event(self, client, auth_headers, world):
        res = client.post(
            f"/v1/xijian/worlds/{world}/event",
            json={"name": "Custom Adventure", "description": "Story hook"},
            headers=auth_headers,
        )
        assert res.status_code == 201
        data = res.get_json()
        assert data["event_id"] is not None or "id" in data
        # World event_instances has a fired record.
        # 世界 — event_instances has a fired record.
        assert any(
            v.get("world_id") == world
            for v in stubs_state.world_event_instances.values()
        )


# ---------------------------------------------------------------------------
# Stub 层
# ---------------------------------------------------------------------------


class TestStubDirect:
    def test_create_and_get_round_trip(self):
        record = worlds_stub.create(name="Stub", world_doc_path="lore.md")
        wid = record["id"]
        try:
            assert worlds_stub.get(wid)["name"] == "Stub"
        finally:
            worlds_stub.delete(wid)

    def test_create_missing_name_raises(self):
        with pytest.raises(WorldError):
            worlds_stub.create(name="")

    def test_update_immutable_keys(self):
        record = worlds_stub.create(name="X")
        wid = record["id"]
        try:
            with pytest.raises(WorldError):
                worlds_stub.update(wid, {"id": "world_other"})
            with pytest.raises(WorldError):
                worlds_stub.update(wid, {"created_at": 0})
        finally:
            worlds_stub.delete(wid)

    def test_state_whitelist_via_stub(self):
        record = worlds_stub.create(name="X")
        wid = record["id"]
        try:
            state_blob, err = worlds_stub.update_state(
                wid, {"economy": 50, "health": 100}
            )
            assert err is None
            assert state_blob["economy"] == 50
            assert state_blob["health"] == 100
        finally:
            worlds_stub.delete(wid)

    def test_preview_reset_returns_token(self):
        record = worlds_stub.create(name="X")
        wid = record["id"]
        try:
            out = worlds_stub.preview_reset(wid)
            assert out is not None
            assert "reset_token" in out
            assert "expires_at" in out
        finally:
            worlds_stub.delete(wid)

    def test_seed_default_idempotent(self):
        # 已由 autouse 夹具播种 — 验证它存在。
        assert DEFAULT_WORLD_ID in stubs_state.worlds


# ---------------------------------------------------------------------------
# Auth coverage — every endpoint requires a Bearer
# 认证 — coverage — every endpoint requires a Bearer
# ---------------------------------------------------------------------------


class TestAuthCoverage:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/v1/xijian/worlds"),
            ("GET", "/v1/xijian/worlds/summary"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo"),
            ("PATCH", "/v1/xijian/worlds/world_modern_tokyo"),
            ("DELETE", "/v1/xijian/worlds/world_modern_tokyo"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/state"),
            ("PATCH", "/v1/xijian/worlds/world_modern_tokyo/state"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/switch"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/reset/preview"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/reset/confirm"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/reset/cancel"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/environment"),
            ("PATCH", "/v1/xijian/worlds/world_modern_tokyo/environment"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/compute"),
            ("PATCH", "/v1/xijian/worlds/world_modern_tokyo/compute"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/compute/tier"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/audit"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/npcs"),
            ("GET", "/v1/xijian/worlds/world_modern_tokyo/compute/summary"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/transition"),
            ("POST", "/v1/xijian/worlds/world_modern_tokyo/event"),
        ],
    )
    def test_requires_bearer(self, client, method, path):
        res = client.open(method=method, path=path)
        assert res.status_code in (401, 403), (
            f"{method} {path} should require auth, got {res.status_code}"
        )


# ---------------------------------------------------------------------------
# A4.2 AC-1 — 3 并发世界上限 (MAX_WORLDS)
# ---------------------------------------------------------------------------


class TestMaxWorlds:
    """单实例支持至少 3 个并发世界（固定）；
    第 4 个激活世界会被拒绝。"""

    def test_constant_is_three(self):
        from xijian_api.stubs.worlds import MAX_WORLDS
        assert MAX_WORLDS == 3

    def test_capacity_reports_limits(self):
        cap = worlds_stub.worlds_capacity()
        assert cap["max_worlds"] == 3
        assert cap["active_worlds"] >= 1  # 已播种的演示世界
        assert cap["slots_left"] == 3 - cap["active_worlds"]

    def test_fourth_active_world_rejected(self):
        # 种子演示世界 + 2 个更多 = 3 个激活；第 4 个必须失败。
        worlds_stub.create(name="W2")
        worlds_stub.create(name="W3")
        with pytest.raises(WorldError, match="active world limit"):
            worlds_stub.create(name="W4")

    def test_inactive_creation_does_not_consume_slot(self):
        worlds_stub.create(name="W2")
        worlds_stub.create(name="W3")
        # 未激活的世界允许超过激活数量上限。
        rec = worlds_stub.create(name="W4", is_active=False)
        assert rec["is_active"] is False

    def test_deactivating_frees_a_slot(self):
        w2 = worlds_stub.create(name="W2")
        w3 = worlds_stub.create(name="W3")
        with pytest.raises(WorldError, match="active world limit"):
            worlds_stub.create(name="W4")
        # 停用一个 → 再次创建成功。
        worlds_stub.update(w3["id"], {"is_active": False})
        rec = worlds_stub.create(name="W4")
        assert rec["is_active"] is True

    def test_summary_exposes_max_worlds(self):
        summary = worlds_stub.summary()
        assert summary["max_worlds"] == 3

    def test_route_rejects_fourth_world(self, client, auth_headers):
        client.post("/v1/xijian/worlds", json={"name": "W2"}, headers=auth_headers)
        client.post("/v1/xijian/worlds", json={"name": "W3"}, headers=auth_headers)
        res = client.post("/v1/xijian/worlds", json={"name": "W4"}, headers=auth_headers)
        assert res.status_code == 400
        assert res.get_json()["error"]["code"] == "world_error"
