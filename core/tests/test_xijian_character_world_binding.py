"""Character record ↔ world binding tests (design §5.1 / §5.3 / §5.9).

Covers the world-facing main-record fields (``description`` /
``language_style`` / ``assigned_world`` / ``avatar_url`` /
``current_poi_id``), the ``world_not_found`` validation, and the
binding cleanup performed when a world is reset or deleted.

角色主记录与世界的绑定测试（设计 §5.1 / §5.3 / §5.9）。
覆盖主记录上面向世界的字段、``world_not_found`` 校验，
以及世界重置 / 删除时的绑定清理。
"""

from __future__ import annotations

from xijian_api.stubs import characters as chars_stub
from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state as stubs_state
from xijian_api.stubs import worlds as worlds_stub


def _create_world(client, auth_headers, name: str = "Binding Town") -> str:
    """Create a world through the API and return its id.
    通过 API 创建世界并返回其 ID。
    """
    payload = {"name": name}
    response = client.post("/v1/xijian/worlds", headers=auth_headers, json=payload)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"]


def _create_character(client, auth_headers, **overrides) -> dict:
    """Create a character through the API and return the record.
    通过 API 创建角色并返回记录。
    """
    payload = {"name": "绑定角色", "display_name": "Bound"}
    payload.update(overrides)
    response = client.post("/v1/xijian/characters", headers=auth_headers, json=payload)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _get_character(client, auth_headers, character_id: str) -> dict:
    response = client.get(f"/v1/xijian/characters/{character_id}", headers=auth_headers)
    assert response.status_code == 200
    return response.get_json()


def _reset_world(client, auth_headers, world_id: str) -> dict:
    """Run the two-step reset handshake and return the reset world record.
    走双重确认的重置流程并返回重置后的世界记录。
    """
    preview = client.post(
        f"/v1/xijian/worlds/{world_id}/reset/preview", headers=auth_headers
    )
    assert preview.status_code == 200, preview.get_json()
    token = preview.get_json()["reset_token"]
    confirm = client.post(
        f"/v1/xijian/worlds/{world_id}/reset/confirm",
        headers=auth_headers,
        json={"reset_token": token},
    )
    assert confirm.status_code == 200, confirm.get_json()
    return confirm.get_json()


def test_create_character_persists_world_facing_fields(client, auth_headers):
    """POST with the five world-facing fields survives a GET.
    (POST 带五个面向世界的字段，GET 能读回同样的值。)
    """
    world_id = _create_world(client, auth_headers)
    created = _create_character(
        client,
        auth_headers,
        description="在城市里经营一家旧书店。",
        language_style="温柔、简短，偶尔引用诗句。",
        assigned_world=world_id,
        avatar_url="https://example.test/avatars/bound.png",
        current_poi_id="poi_bookstore",
    )
    assert created["description"] == "在城市里经营一家旧书店。"
    assert created["language_style"] == "温柔、简短，偶尔引用诗句。"
    assert created["assigned_world"] == world_id
    assert created["avatar_url"] == "https://example.test/avatars/bound.png"
    assert created["current_poi_id"] == "poi_bookstore"

    fetched = _get_character(client, auth_headers, created["id"])
    assert fetched["description"] == created["description"]
    assert fetched["language_style"] == created["language_style"]
    assert fetched["assigned_world"] == world_id
    assert fetched["avatar_url"] == created["avatar_url"]
    assert fetched["current_poi_id"] == created["current_poi_id"]


def test_create_character_defaults_optional_fields(client, auth_headers):
    """Omitting the new fields still yields the documented defaults.
    (不传新字段时仍返回文档约定的默认值。)
    """
    created = _create_character(client, auth_headers)
    assert created["description"] == ""
    assert created["language_style"] == ""
    assert created["assigned_world"] is None
    assert created["avatar_url"] is None
    assert created["current_poi_id"] is None


def test_patch_character_updates_world_facing_fields(client, auth_headers):
    """PATCH each world-facing field one by one; GET reads each value back.
    (逐个 PATCH 面向世界的字段，GET 逐个读回。)
    """
    world_a = _create_world(client, auth_headers, "World A")
    world_b = _create_world(client, auth_headers, "World B")
    character = _create_character(client, auth_headers, assigned_world=world_a)
    character_id = character["id"]

    steps = [
        ({"description": "改过的简介"}, "description", "改过的简介"),
        ({"language_style": "犀利、爱反问"}, "language_style", "犀利、爱反问"),
        ({"avatar_url": "https://example.test/avatars/b.png"},
         "avatar_url", "https://example.test/avatars/b.png"),
        ({"current_poi_id": "poi_harbor"}, "current_poi_id", "poi_harbor"),
        ({"assigned_world": world_b}, "assigned_world", world_b),
    ]
    for patch_body, key, expected in steps:
        response = client.patch(
            f"/v1/xijian/characters/{character_id}",
            headers=auth_headers,
            json=patch_body,
        )
        assert response.status_code == 200, response.get_json()
        assert response.get_json()[key] == expected
        assert _get_character(client, auth_headers, character_id)[key] == expected

    # ``None`` clears the optional trio; the text pair falls back to "".
    # (``None`` 清空三个可选字段，文本对回落为 "".)
    response = client.patch(
        f"/v1/xijian/characters/{character_id}",
        headers=auth_headers,
        json={
            "assigned_world": None,
            "avatar_url": None,
            "current_poi_id": None,
            "description": None,
            "language_style": None,
        },
    )
    assert response.status_code == 200, response.get_json()
    cleared = _get_character(client, auth_headers, character_id)
    assert cleared["assigned_world"] is None
    assert cleared["avatar_url"] is None
    assert cleared["current_poi_id"] is None
    assert cleared["description"] == ""
    assert cleared["language_style"] == ""


def test_create_character_rejects_unknown_world(client, auth_headers):
    """POST pointing at a missing world is a 400 with a stable code.
    (POST 指向不存在的世界返回 400 与稳定错误码。)
    """
    before = len(stubs_state.characters)
    response = client.post(
        "/v1/xijian/characters",
        headers=auth_headers,
        json={"name": "孤儿角色", "assigned_world": "world_does_not_exist"},
    )
    assert response.status_code == 400
    error = response.get_json()["error"]
    assert error["code"] == "world_not_found"
    assert error["param"] == "assigned_world"
    assert error["type"] == "invalid_request_error"
    # A rejected create must not leave a record behind.
    # (被拒绝的创建不得留下记录。)
    assert len(stubs_state.characters) == before


def test_patch_character_rejects_unknown_world_and_keeps_record(client, auth_headers):
    """PATCH to a missing world is rejected and leaves the binding alone.
    (PATCH 指向不存在的世界被拒，原绑定保持不变。)
    """
    world_id = _create_world(client, auth_headers)
    character = _create_character(client, auth_headers, assigned_world=world_id)

    response = client.patch(
        f"/v1/xijian/characters/{character['id']}",
        headers=auth_headers,
        json={"assigned_world": "world_missing"},
    )
    assert response.status_code == 400
    error = response.get_json()["error"]
    assert error["code"] == "world_not_found"
    assert error["param"] == "assigned_world"
    assert _get_character(client, auth_headers, character["id"])["assigned_world"] == world_id


def test_world_reset_clears_bindings_and_keeps_character_and_memory(client, auth_headers):
    """confirm_reset unbinds the character but keeps the record and its memory.
    (confirm_reset 解除绑定，但角色记录与其记忆保留。)
    """
    world_id = _create_world(client, auth_headers, "Reset Town")
    character = _create_character(client, auth_headers, assigned_world=world_id)
    character_id = character["id"]
    memory = memory_stub.create({
        "character_id": character_id,
        "content": "和主人在港口看过一次日落。",
        "importance": 0.8,
    })

    body = _reset_world(client, auth_headers, world_id)
    assert body["id"] == world_id

    after = _get_character(client, auth_headers, character_id)
    assert after["assigned_world"] is None
    assert after["display_name"] == character["display_name"]
    # The character itself and its memory survive the reset.
    # (角色本身与其记忆在世界重置后仍然存在。)
    assert memory["id"] in stubs_state.memory
    assert stubs_state.memory[memory["id"]]["character_id"] == character_id


def test_world_delete_clears_bindings(client, auth_headers):
    """Deleting a world unbinds its characters without deleting them.
    (删除世界时解除角色绑定，但不删除角色。)
    """
    world_id = _create_world(client, auth_headers, "Doomed Town")
    character = _create_character(client, auth_headers, assigned_world=world_id)

    response = client.delete(f"/v1/xijian/worlds/{world_id}", headers=auth_headers)
    assert response.status_code == 200
    assert worlds_stub.get(world_id) is None
    after = _get_character(client, auth_headers, character["id"])
    assert after["assigned_world"] is None


def test_reset_only_clears_bindings_of_that_world(client, auth_headers):
    """Scoped cleanup: other worlds' bindings and imported records stay untouched.
    (作用域正确：其它世界的绑定与导入记录不受影响。)
    """
    world_a = _create_world(client, auth_headers, "World Reset")
    world_b = _create_world(client, auth_headers, "World Kept")
    bound_a = _create_character(client, auth_headers, assigned_world=world_a)
    bound_b = _create_character(client, auth_headers, assigned_world=world_b)

    # devkit / packs importers write their records straight into the
    # bucket: one carries ``assigned_world: ""``, the other omits the
    # key entirely.  Neither may be touched by a reset of world A.
    # (devkit / packs 导入路径直接写桶：一个带 ``assigned_world: ""``，
    # 另一个完全没有这个键。重置世界 A 不得动它们。)
    stubs_state.characters["char_imported_empty"] = {
        "id": "char_imported_empty",
        "object": "character",
        "name": "Imported Empty",
        "display_name": "Imported Empty",
        "assigned_world": "",
        "loaded": True,
        "created_at": 0,
        "updated_at": 0,
    }
    stubs_state.characters["char_imported_absent"] = {
        "id": "char_imported_absent",
        "object": "character",
        "name": "Imported Absent",
        "display_name": "Imported Absent",
        "loaded": True,
        "created_at": 0,
        "updated_at": 0,
    }

    _reset_world(client, auth_headers, world_a)

    assert _get_character(client, auth_headers, bound_a["id"])["assigned_world"] is None
    assert _get_character(client, auth_headers, bound_b["id"])["assigned_world"] == world_b
    assert stubs_state.characters["char_imported_empty"]["assigned_world"] == ""
    assert "assigned_world" not in stubs_state.characters["char_imported_absent"]


def test_clear_world_bindings_returns_affected_count(client, auth_headers):
    """clear_world_bindings reports how many characters it unbound.
    (clear_world_bindings 返回受影响角色数。)
    """
    world_id = _create_world(client, auth_headers, "Counted Town")
    _create_character(client, auth_headers, assigned_world=world_id)
    _create_character(client, auth_headers, assigned_world=world_id)
    _create_character(client, auth_headers)

    assert chars_stub.clear_world_bindings(world_id) == 2
    # Idempotent: a second call finds nothing left to clear.
    # (幂等：第二次调用已无可清理项。)
    assert chars_stub.clear_world_bindings(world_id) == 0
    assert chars_stub.clear_world_bindings("") == 0
