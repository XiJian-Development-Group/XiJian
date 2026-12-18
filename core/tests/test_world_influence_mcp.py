"""Tests for character-driven world influence MCP tools.
角色驱动世界影响 MCP 工具的测试。

Covers the five additive tools:
* ``world_patch_environment`` — weather/time/day/season/scale/paused updates
* ``world_advance_time`` — explicit logical clock advance with day rollover
* ``world_adjust_economy`` — macro economy parameters
* ``world_emit_event`` — create and fire a custom world event
* ``world_move_character`` — persist character location + audit both sides
"""

from __future__ import annotations

import json

import pytest

from xijian_api.mcp.registry import ToolError, call_tool
from xijian_api.stubs import world_audit, world_clock, world_environment, world_economy_state


def _data(result: dict) -> dict:
    """Extract the JSON payload from an MCP tools/call result."""
    text = result["content"][0]["text"]
    return json.loads(text)


def _world() -> str:
    result = call_tool("world_create", {"name": "InfluenceWorld"})
    return _data(result)["id"]


def _character(world_id: str, name: str = "InfluenceChar") -> str:
    result = call_tool("character_create", {"name": name, "assigned_world": world_id})
    return _data(result)["id"]


def test_world_patch_environment_and_audit():
    world_id = _world()
    char_id = _character(world_id)
    result = call_tool(
        "world_patch_environment",
        {"world_id": world_id, "character_id": char_id, "weather": "storm", "time_scale": 2.5, "day": 91},
    )
    assert result["isError"] is False
    env = _data(result)
    assert env["weather"] == "storm"
    assert env["time_scale"] == 2.5
    assert env["day"] == 91
    assert env["season"] == world_environment.season_for_day(91)
    entries = world_audit.list_log(world_id=world_id, action="environment_update", limit=5)
    assert entries
    assert entries[0]["actor"] == "character"
    assert entries[0]["payload"]["character_id"] == char_id
    assert "weather" in entries[0]["payload"]["fields"]


def test_world_patch_environment_requires_payload():
    world_id = _world()
    with pytest.raises(ToolError):
        call_tool("world_patch_environment", {"world_id": world_id})


def test_world_advance_time_crosses_midnight_and_rolls_day():
    world_id = _world()
    call_tool("world_patch_environment", {"world_id": world_id, "time_of_day": 1430, "day": 5})
    result = call_tool("world_advance_time", {"world_id": world_id, "minutes": 20})
    assert result["isError"] is False
    summary = _data(result)
    assert summary["day"] == 6
    assert summary["time_of_day"] == 10
    assert summary["season"] == world_environment.season_for_day(6)
    env = world_environment.get(world_id)
    assert env["day"] == 6
    assert env["time_of_day"] == 10


def test_world_advance_time_negative_keeps_fractional_offset_and_rejects_day_zero():
    world_id = _world()
    call_tool("world_patch_environment", {"world_id": world_id, "time_of_day": 10, "day": 2})
    call_tool("world_advance_time", {"world_id": world_id, "minutes": -20})
    env = world_environment.get(world_id)
    assert env["day"] == 1
    assert env["time_of_day"] == 1430
    with pytest.raises(ToolError):
        call_tool("world_advance_time", {"world_id": world_id, "minutes": -2000})
    with pytest.raises(ToolError):
        call_tool("world_advance_time", {"world_id": world_id, "minutes": "abc"})


def test_world_advance_time_does_not_mutate_missing_world():
    assert world_clock.advance_world("world_missing_xyz", 30) is None


def test_world_adjust_economy_applies_and_records_audit():
    world_id = _world()
    result = call_tool(
        "world_adjust_economy",
        {"world_id": world_id, "inflation_rate": 0.07, "liquidity_index": 1.3, "allow_overdraft": True},
    )
    assert result["isError"] is False
    record = _data(result)
    assert record["inflation_rate"] == 0.07
    assert record["liquidity_index"] == 1.3
    assert record["allow_overdraft"] is True
    entries = world_audit.list_log(world_id=world_id, action="update", limit=5)
    assert entries and entries[0]["payload"]["economy"]["inflation_rate"] == 0.07


def test_world_adjust_economy_requires_a_field():
    world_id = _world()
    with pytest.raises(ToolError):
        call_tool("world_adjust_economy", {"world_id": world_id})


def test_world_emit_event_creates_and_fires_instance():
    world_id = _world()
    result = call_tool(
        "world_emit_event",
        {
            "world_id": world_id,
            "character_id": _character(world_id),
            "name": "rooftop_fire",
            "description": "天台起火，街区停电",
            "affected_npcs": ["npc_001"],
            "payload": {"severity": "high"},
        },
    )
    assert result["isError"] is False
    data = _data(result)
    assert data["event"]["name"] == "rooftop_fire"
    assert data["instance"]["event_id"] == data["event"]["id"]
    assert data["instance"]["payload"].get("severity") == "high"


def test_world_move_character_persists_location_and_audits():
    world_id = _world()
    char_id = _character(world_id)
    result = call_tool(
        "world_move_character",
        {"world_id": world_id, "character_id": char_id, "location": "旧书店二楼", "transport": "步行"},
    )
    assert result["isError"] is False
    data = _data(result)
    assert data["world"]["character_locations"][char_id] == "旧书店二楼"
    entries = world_audit.list_log(world_id=world_id, action="transition", limit=10)
    assert any(e["actor"] == "character" and e["payload"].get("character_id") == char_id for e in entries)
    with pytest.raises(ToolError):
        call_tool("world_move_character", {"world_id": world_id, "character_id": "char_missing", "location": "x"})
