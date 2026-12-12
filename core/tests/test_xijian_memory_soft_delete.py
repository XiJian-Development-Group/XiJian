"""软删除可见性、可见性三档与 7 天清理的测试（设计 §3.2 缺口 4/5、§3.4、§3.8）。

覆盖四组行为：

* 软删除的条目对 ``list_all`` / ``search`` / ``recall_search`` / ``load_context``
  / ``consolidate`` 全部不可见，且不会被整理流程复活；
* ``include_deleted`` 能把它们取回来，7 天内不清理、超过 7 天才真正移除；
* ``private`` 条目默认不出现，``character_id`` 匹配时出现；
* 未删除、``shared`` 的条目行为与改动前一致（回归）。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state
from xijian_api.utils.time import now_ts


CHAR = "char_soft_delete_probe"
OTHER = "char_soft_delete_other"

DAY = 24 * 3600


def _create(
    content: str,
    *,
    character_id: str = CHAR,
    importance: float = 0.9,
    type_: str = "long",
    decay_score: float = 1.0,
    visibility: str | None = None,
) -> dict:
    payload = {
        "character_id": character_id,
        "content": content,
        "importance": importance,
        "type": type_,
        "decay_score": decay_score,
        "source": "manual",
    }
    if visibility is not None:
        payload["visibility"] = visibility
    return memory_stub.create(payload)


def _set_deleted_at(entry_id: str, ts: int) -> None:
    """把 ``deleted_at`` 改成受控时间；显式写回，模拟已在库里躺了若干天的条目。"""
    record = state.memory[entry_id]
    record["deleted_at"] = ts
    state.memory[entry_id] = record


def _ids(items: list[dict]) -> set[str]:
    return {item["id"] for item in items}


# ---------------------------------------------------------------------------
# 软删除：五个读取路径都看不到
# ---------------------------------------------------------------------------


def test_soft_deleted_entry_is_invisible_to_every_reader():
    entry = _create("软删除探针：用户说过他怕打雷", type_="long")
    entry_id = entry["id"]

    assert entry_id in _ids(memory_stub.list_all(character_id=CHAR))
    assert entry_id in _ids(
        [hit["entry"] for hit in memory_stub.search(query="打雷", character_id=CHAR, top_k=50)]
    )
    assert entry_id in _ids(
        [hit["entry"] for hit in memory_stub.recall_search(character_id=CHAR, query="打雷")]
    )
    assert entry_id in memory_stub.load_context(CHAR)["long_term_ids"]

    assert memory_stub.delete(entry_id) is True
    assert state.memory[entry_id]["deleted_at"] is not None

    assert entry_id not in _ids(memory_stub.list_all(character_id=CHAR))
    assert entry_id not in _ids(
        [hit["entry"] for hit in memory_stub.search(query="打雷", character_id=CHAR, top_k=50)]
    )
    assert entry_id not in _ids(
        [hit["entry"] for hit in memory_stub.recall_search(character_id=CHAR, query="打雷")]
    )
    context = memory_stub.load_context(CHAR)
    assert entry_id not in context["long_term_ids"]
    assert entry_id not in context["short_term_ids"]
    assert "打雷" not in context["system_message"]


def test_soft_deleted_short_entry_leaves_recall_and_context():
    entry = _create("软删除探针：明天要交数学作业", type_="short", importance=0.7)
    entry_id = entry["id"]
    assert entry_id in memory_stub.load_context(CHAR)["short_term_ids"]

    memory_stub.delete(entry_id)

    context = memory_stub.load_context(CHAR)
    assert entry_id not in context["short_term_ids"]
    assert memory_stub.recall_search(character_id=CHAR, query="数学作业") == []
    assert "数学作业" not in context["system_message"]


def test_deleted_entry_is_only_visible_through_include_deleted():
    entry = _create("软删除探针：回收站里能捞回来的一条")
    entry_id = entry["id"]
    memory_stub.delete(entry_id)

    visible = memory_stub.list_all(character_id=CHAR, include_deleted=True)
    assert entry_id in _ids(visible)
    # 取回来的还是同一条记录，deleted_at 保留着，界面据此显示「已删除」。
    restored = next(item for item in visible if item["id"] == entry_id)
    assert restored["deleted_at"] is not None


def test_include_deleted_does_not_bypass_character_filter():
    mine = _create("软删除探针：我的条目")
    memory_stub.delete(mine["id"])

    assert mine["id"] in _ids(
        memory_stub.list_all(character_id=CHAR, include_deleted=True)
    )
    assert mine["id"] not in _ids(
        memory_stub.list_all(character_id=OTHER, include_deleted=True)
    )


# ---------------------------------------------------------------------------
# 7 天保留与清理
# ---------------------------------------------------------------------------


def test_purge_keeps_entries_inside_the_seven_day_window():
    recent = _create("软删除探针：6 天前删除")
    memory_stub.delete(recent["id"])
    _set_deleted_at(recent["id"], now_ts() - 6 * DAY)

    assert memory_stub.purge_expired_deletions(now=now_ts()) == 0
    assert memory_stub.get(recent["id"]) is not None


def test_purge_removes_entries_past_the_window_but_keeps_the_boundary():
    now = now_ts()
    boundary = _create("软删除探针：正好 7 天前删除")
    old = _create("软删除探针：8 天前删除")
    for entry in (boundary, old):
        memory_stub.delete(entry["id"])
    _set_deleted_at(boundary["id"], now - 7 * DAY)
    _set_deleted_at(old["id"], now - 8 * DAY)

    assert memory_stub.purge_expired_deletions(now=now) == 1
    assert memory_stub.get(old["id"]) is None
    assert memory_stub.get(boundary["id"]) is not None


def test_purge_leaves_live_entries_alone():
    live = _create("软删除探针：没删过的条目不该被清理")
    now = now_ts()
    stale = _create("软删除探针：早就删掉的条目")
    memory_stub.delete(stale["id"])
    _set_deleted_at(stale["id"], now - 30 * DAY)

    assert memory_stub.purge_expired_deletions(now=now) == 1
    assert memory_stub.get(live["id"]) is not None
    assert memory_stub.get(stale["id"]) is None


def test_maybe_purge_is_throttled_to_one_scan_per_minute():
    now = now_ts()
    first = _create("软删除探针：第一条过期条目")
    second = _create("软删除探针：第二条过期条目")
    for entry in (first, second):
        memory_stub.delete(entry["id"])
        _set_deleted_at(entry["id"], now - 8 * DAY)

    memory_stub.reset_for_testing()  # 清掉之前用例留下的节流状态
    assert memory_stub._maybe_purge(now=now) == 2

    third = _create("软删除探针：第三条过期条目")
    memory_stub.delete(third["id"])
    _set_deleted_at(third["id"], now - 8 * DAY)
    # 60 秒内再进来一次不扫，第三条还留着。
    assert memory_stub._maybe_purge(now=now) == 0
    assert memory_stub.get(third["id"]) is not None

    memory_stub.reset_for_testing()
    assert memory_stub._maybe_purge(now=now) == 1
    assert memory_stub.get(third["id"]) is None


def test_list_all_entry_point_purges_expired_deletion():
    now = now_ts()
    entry = _create("软删除探针：列表请求顺手清理")
    memory_stub.delete(entry["id"])
    _set_deleted_at(entry["id"], now - 8 * DAY)

    memory_stub.reset_for_testing()
    memory_stub.list_all(character_id=CHAR)
    assert memory_stub.get(entry["id"]) is None


def test_record_dialogue_entry_point_purges_expired_deletion():
    now = now_ts()
    entry = _create("软删除探针：对话写入顺手清理")
    memory_stub.delete(entry["id"])
    _set_deleted_at(entry["id"], now - 8 * DAY)

    memory_stub.reset_for_testing()
    memory_stub.record_dialogue(CHAR, "你好", "你好呀")
    assert memory_stub.get(entry["id"]) is None


# ---------------------------------------------------------------------------
# consolidate：不合并、不晋升、不归档已删除条目
# ---------------------------------------------------------------------------


def test_consolidate_skips_deleted_entries_entirely():
    entry = _create("软删除探针：整理不该碰已删除的条目", type_="short", importance=0.4)
    memory_stub.delete(entry["id"])

    stats = memory_stub.consolidate(CHAR)

    assert stats["scanned"] == 0
    assert stats["merged"] == 0
    assert stats["promoted"] == 0
    assert stats["archived"] == 0
    assert entry["deleted_at"] is not None
    assert not entry.get("archived")


def test_consolidate_does_not_promote_a_deleted_short_entry():
    # 未删除时这条一定会被晋升（decay 0 + importance 0.9），删除后必须保持原样。
    entry = _create(
        "软删除探针：本来该晋升的两条之一",
        type_="short",
        importance=0.9,
        decay_score=0.0,
    )
    memory_stub.delete(entry["id"])

    stats = memory_stub.consolidate(CHAR)
    assert stats["promoted"] == 0
    assert state.memory[entry["id"]]["type"] == "short"

    decay_pass = memory_stub.apply_decay_and_promote(character_id=CHAR)
    assert decay_pass["promoted"] == []


def test_deleted_duplicate_does_not_archive_its_live_twin():
    live = _create("软删除探针：同一句话", type_="long", importance=0.9)
    dead = _create("软删除探针：同一句话", type_="long", importance=0.95)
    memory_stub.delete(dead["id"])

    stats = memory_stub.consolidate(CHAR)

    assert stats["merged"] == 0
    assert not live.get("archived")
    assert dead["deleted_at"] is not None


# ---------------------------------------------------------------------------
# visibility 三档
# ---------------------------------------------------------------------------


def test_visibility_defaults_to_shared_and_accepts_three_values():
    shared = _create("可见性探针：没写就是 shared")
    assert shared["visibility"] == "shared"

    private = _create("可见性探针：私密", visibility="private")
    assert private["visibility"] == "private"

    user_event = _create("可见性探针：面向用户的事件", visibility="user")
    assert user_event["visibility"] == "user"

    # 大小写与空白归一，不额外造出第四种取值。
    assert _create("可见性探针：大写", visibility="  PRIVATE ")["visibility"] == "private"


def test_visibility_rejects_unknown_values_without_writing():
    before = len(state.memory)
    with pytest.raises(memory_stub.MemoryValidationError) as caught:
        _create("可见性探针：非法取值", visibility="friends")
    assert caught.value.code == "invalid_visibility"
    assert caught.value.param == "visibility"
    assert len(state.memory) == before


def test_visibility_error_maps_to_stable_400(client, auth_headers):
    response = client.post(
        "/v1/xijian/memory/entries",
        headers=auth_headers,
        json={"content": "可见性探针：非法取值走路由", "visibility": "friends"},
    )
    assert response.status_code == 400
    body = response.get_json()
    assert body["error"]["code"] == "invalid_visibility"
    assert body["error"]["param"] == "visibility"


def test_patch_entry_can_change_visibility(client, auth_headers):
    entry = _create("可见性探针：改成 private 之后列表默认看不到")
    response = client.patch(
        f"/v1/xijian/memory/entries/{entry['id']}",
        headers=auth_headers,
        json={"visibility": "private"},
    )
    assert response.status_code == 200
    assert response.get_json()["visibility"] == "private"
    assert entry["id"] not in _ids(memory_stub.list_all())
    assert entry["id"] in _ids(memory_stub.list_all(character_id=CHAR))


# ---------------------------------------------------------------------------
# private：默认不出现，character_id 匹配时出现
# ---------------------------------------------------------------------------


def test_private_entry_is_hidden_from_global_listing():
    secret = _create("私密探针：只有角色自己知道的事", visibility="private")
    secret_id = secret["id"]

    assert secret_id not in _ids(memory_stub.list_all())
    assert secret_id in _ids(memory_stub.list_all(character_id=CHAR))
    assert secret_id in _ids(memory_stub.list_all(include_private=True))
    # 换个角色去查，private 也不该出来。
    assert secret_id not in _ids(memory_stub.list_all(character_id=OTHER))


def test_private_entry_recall_requires_matching_character():
    secret = _create("私密探针：角色私下的心事", visibility="private")
    secret_id = secret["id"]

    assert memory_stub.recall_search(character_id=None, query="心事") == []
    assert secret_id not in _ids(
        [hit["entry"] for hit in memory_stub.recall_search(character_id=OTHER, query="心事")]
    )
    assert secret_id in _ids(
        [hit["entry"] for hit in memory_stub.recall_search(character_id=CHAR, query="心事")]
    )


def test_private_entry_loads_only_for_its_own_character():
    secret = _create("私密探针：上下文里的私密条目", type_="long", visibility="private")
    secret_id = secret["id"]

    assert secret_id in memory_stub.load_context(CHAR)["long_term_ids"]
    other_context = memory_stub.load_context(OTHER)
    assert secret_id not in other_context["long_term_ids"]
    assert "私密探针" not in other_context["system_message"]


def test_private_entry_still_shows_up_in_consolidate_scan():
    """private 只影响「谁能看见」，不影响角色自己的整理流程。"""
    secret = _create("私密探针：整理照样扫得到", type_="short", importance=0.4, visibility="private")
    memory_stub.consolidate(CHAR)
    assert state.memory[secret["id"]].get("deleted_at") is None


# ---------------------------------------------------------------------------
# 路由透传
# ---------------------------------------------------------------------------


def test_route_list_passes_include_deleted_and_include_private(client, auth_headers):
    deleted = _create("路由探针：已删除的条目")
    memory_stub.delete(deleted["id"])
    secret = _create("路由探针：私密条目", visibility="private")

    default = client.get(
        "/v1/xijian/memory/entries", headers=auth_headers
    ).get_json()
    default_ids = {item["id"] for item in default["data"]}
    assert deleted["id"] not in default_ids
    assert secret["id"] not in default_ids

    with_deleted = client.get(
        "/v1/xijian/memory/entries?include_deleted=1", headers=auth_headers
    ).get_json()
    assert deleted["id"] in {item["id"] for item in with_deleted["data"]}

    with_private = client.get(
        "/v1/xijian/memory/entries?include_private=1", headers=auth_headers
    ).get_json()
    assert secret["id"] in {item["id"] for item in with_private["data"]}

    # 0 / false 与缺省同义，别把 "0" 当成真值。
    falsy = client.get(
        "/v1/xijian/memory/entries?include_deleted=0&include_private=0",
        headers=auth_headers,
    ).get_json()
    falsy_ids = {item["id"] for item in falsy["data"]}
    assert deleted["id"] not in falsy_ids
    assert secret["id"] not in falsy_ids


# ---------------------------------------------------------------------------
# 回归：未删除、shared 的条目行为不变
# ---------------------------------------------------------------------------


def test_live_shared_entries_keep_their_previous_behaviour():
    entry = _create("回归探针：普通共享记忆", type_="long", importance=0.9)
    entry_id = entry["id"]

    assert entry_id in _ids(memory_stub.list_all(character_id=CHAR))
    assert entry_id in _ids(
        [hit["entry"] for hit in memory_stub.search(query="普通共享记忆", character_id=CHAR)]
    )
    assert entry_id in _ids(
        [hit["entry"] for hit in memory_stub.recall_search(character_id=CHAR, query="普通共享记忆")]
    )
    assert entry_id in memory_stub.load_context(CHAR)["long_term_ids"]
    # 可见性字段之外，记录形状与老条目一致。
    assert entry["visibility"] == "shared"
    assert entry["deleted_at"] is None


def test_consolidate_still_merges_duplicate_shared_entries():
    first = _create("回归探针：重复的一句话", type_="short", importance=0.4)
    second = _create("回归探针：重复的一句话", type_="long", importance=0.9)

    stats = memory_stub.consolidate(CHAR)

    assert stats["merged"] == 1
    # 后到的、更重要的那条成为保留者，先前那条标 duplicate（与改动前一致）。
    assert state.memory[second["id"]].get("archived") is None
    assert state.memory[first["id"]].get("archived_reason") == "duplicate"
