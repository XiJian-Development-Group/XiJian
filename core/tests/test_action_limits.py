"""桌面动作限流与熔断：配额用完要拒、连续失败要停、修好之后要能自己恢复。"""

from __future__ import annotations

import pytest

from xijian_api.mcp.registry import ToolError
from xijian_api.mcp.tools import desktop as desktop_tools
from xijian_api.stubs import action_limits


@pytest.fixture(autouse=True)
def _clean_limits():
    action_limits.reset_for_testing()
    yield
    action_limits.reset_for_testing()


# ---------------------------------------------------------------------------
# 全局配额
# ---------------------------------------------------------------------------


def test_global_hourly_quota_blocks_after_limit(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "2")
    monkeypatch.setenv("XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT", "0")

    desktop_tools._enqueue("browser_open", {"url": "https://a.example"})
    desktop_tools._enqueue("browser_open", {"url": "https://b.example"})

    with pytest.raises(ToolError) as exc:
        desktop_tools._enqueue("browser_open", {"url": "https://c.example"})
    assert "上限" in str(exc.value)


def test_zero_limit_means_unlimited(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "0")
    monkeypatch.setenv("XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT", "0")
    for _ in range(5):
        desktop_tools._enqueue("browser_open", {"url": "https://x.example"})
    assert action_limits.status()["hourly"]["remaining"] is None


def test_window_expires(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "1")
    monkeypatch.setenv("XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT", "0")
    now = 1_000_000.0
    action_limits.check_allow("browser_open", now=now)
    action_limits.record_enqueued(now=now)
    with pytest.raises(action_limits.ActionLimitError):
        action_limits.check_allow("browser_open", now=now + 60)
    # 一小时后窗口滑过去，重新可用
    action_limits.check_allow("browser_open", now=now + 3601)


# ---------------------------------------------------------------------------
# 每世界配额
# ---------------------------------------------------------------------------


def test_world_quota_is_independent_of_global(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "100")
    monkeypatch.setenv("XIJIAN_DESKTOP_WORLD_HOURLY_LIMIT", "1")

    desktop_tools._enqueue("browser_open", {"url": "https://a"}, world_id="world_a")
    with pytest.raises(ToolError):
        desktop_tools._enqueue("browser_open", {"url": "https://b"}, world_id="world_a")
    # 另一个世界不受影响
    desktop_tools._enqueue("browser_open", {"url": "https://c"}, world_id="world_b")


# ---------------------------------------------------------------------------
# 熔断
# ---------------------------------------------------------------------------


def test_circuit_opens_after_consecutive_failures(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_FAILURE_THRESHOLD", "3")
    monkeypatch.setenv("XIJIAN_DESKTOP_CIRCUIT_COOLDOWN", "120")
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "0")

    for _ in range(3):
        action_limits.record_result(False)

    state = action_limits.status()
    assert state["circuit"]["open"] is True
    assert state["circuit"]["consecutive_failures"] == 3

    with pytest.raises(ToolError) as exc:
        desktop_tools._enqueue("browser_open", {"url": "https://a"})
    assert "熔断" in str(exc.value)


def test_success_resets_failure_streak(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_FAILURE_THRESHOLD", "3")
    monkeypatch.setenv("XIJIAN_DESKTOP_CIRCUIT_COOLDOWN", "120")

    action_limits.record_result(False)
    action_limits.record_result(False)
    action_limits.record_result(True)
    action_limits.record_result(False)
    action_limits.record_result(False)

    state = action_limits.status()
    assert state["circuit"]["open"] is False
    assert state["circuit"]["consecutive_failures"] == 2


def test_circuit_closes_after_cooldown(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_FAILURE_THRESHOLD", "1")
    monkeypatch.setenv("XIJIAN_DESKTOP_CIRCUIT_COOLDOWN", "60")
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "0")

    now = 2_000_000.0
    action_limits.record_result(False, now=now)
    with pytest.raises(action_limits.ActionLimitError):
        action_limits.check_allow("browser_open", now=now + 10)
    # 冷却过去后恢复
    action_limits.check_allow("browser_open", now=now + 61)


def test_threshold_zero_disables_breaker(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_FAILURE_THRESHOLD", "0")
    for _ in range(10):
        action_limits.record_result(False)
    assert action_limits.status()["circuit"]["open"] is False


# ---------------------------------------------------------------------------
# 结果回写接线
# ---------------------------------------------------------------------------


def test_report_result_feeds_the_breaker(monkeypatch):
    monkeypatch.setenv("XIJIAN_DESKTOP_FAILURE_THRESHOLD", "2")
    monkeypatch.setenv("XIJIAN_DESKTOP_HOURLY_LIMIT", "0")

    from xijian_api.stubs import desktop_pets as pets_stub

    record = desktop_tools._enqueue("browser_open", {"url": "https://a.example"})
    pets_stub.report_result(record["id"], "failed", {"message": "no permission"})
    record2 = desktop_tools._enqueue("browser_open", {"url": "https://b.example"})
    pets_stub.report_result(record2["id"], "failed", {"message": "no permission"})

    assert action_limits.status()["circuit"]["open"] is True


# ---------------------------------------------------------------------------
# HTTP 面
# ---------------------------------------------------------------------------


def test_limits_endpoint(client, auth_headers):
    response = client.get("/v1/xijian/mcp/limits", headers=auth_headers)
    assert response.status_code == 200
    body = response.get_json()
    assert "hourly" in body
    assert "circuit" in body
