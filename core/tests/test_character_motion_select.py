"""动作选择函数测试（设计 §5.5）。

覆盖 ``select_motion`` 的匹配顺序：trigger_tags（``emotion:<x>`` /
``gesture:<x>`` / 原样标签）→ priority 降序 → 同级 loop 优先 →
``idle`` 兜底 → 无匹配返回 ``None``；以及 ``behavior`` 按动作名解析。
"""

from __future__ import annotations

from xijian_api.stubs import character_motion_select as ms
from xijian_api.stubs import characters as chars_stub


def _character() -> str:
    return chars_stub.create({"name": "Motion", "display_name": "Motion"})["id"]


def _motion(cid: str, **payload) -> dict:
    data = {"name": "motion", "animation_ref": "/anim/x.vrma"}
    data.update(payload)
    return chars_stub.create_motion(cid, data)


def test_emotion_tag_match_beats_idle():
    cid = _character()
    _motion(cid, name="idle", loop=True, priority=100)
    happy = _motion(cid, name="happy", trigger_tags=["emotion:happy"])

    assert ms.select_motion(cid, emotion="happy")["id"] == happy["id"]

    # 情绪不匹配时落回 idle，即使 idle 的优先级更低
    idle = next(m for m in chars_stub.list_motions(cid) if m["name"] == "idle")
    assert ms.select_motion(cid, emotion="sad")["id"] == idle["id"]


def test_priority_desc_wins():
    cid = _character()
    _motion(cid, name="low", trigger_tags=["emotion:happy"], priority=1)
    high = _motion(cid, name="high", trigger_tags=["emotion:happy"], priority=5)

    assert ms.select_motion(cid, emotion="happy")["id"] == high["id"]


def test_loop_preferred_at_same_priority():
    cid = _character()
    # 名称故意让字母序与期望相反：a_once 排在 z_loop 之前，
    # 只有真正按 loop 优先排序时 z_loop 才会胜出。
    _motion(cid, name="a_once", trigger_tags=["gesture:greeting"],
            priority=2, loop=False)
    looping = _motion(cid, name="z_loop", trigger_tags=["gesture:greeting"],
                      priority=2, loop=True)

    assert ms.select_motion(cid, tags=["greeting"])["id"] == looping["id"]


def test_literal_tag_and_gesture_prefix():
    cid = _character()
    greet = _motion(cid, name="greet", trigger_tags=["gesture:greeting"])
    wave = _motion(cid, name="wave", trigger_tags=["wave"])

    # 无前缀标签同时按 gesture:<tag> 匹配
    assert ms.select_motion(cid, tags=["greeting"])["id"] == greet["id"]
    # 原样标签也匹配
    assert ms.select_motion(cid, tags=["wave"])["id"] == wave["id"]
    # 带前缀的标签按原样匹配
    assert ms.select_motion(cid, tags=["gesture:greeting"])["id"] == greet["id"]


def test_behavior_name_wins_over_tags():
    cid = _character()
    _motion(cid, name="idle", loop=True)
    _motion(cid, name="dance", trigger_tags=["emotion:happy"], priority=9)
    wave = _motion(cid, name="wave")

    # 状态机点名的动作优先于标签匹配
    assert ms.select_motion(cid, behavior="wave", emotion="happy")["id"] == wave["id"]


def test_idle_fallback_when_no_tags_requested():
    cid = _character()
    idle = _motion(cid, name="idle", loop=True, priority=-5)
    _motion(cid, name="happy", trigger_tags=["emotion:happy"])

    assert ms.select_motion(cid)["id"] == idle["id"]


def test_returns_none_without_match_or_idle():
    cid = _character()
    _motion(cid, name="happy", trigger_tags=["emotion:happy"])

    assert ms.select_motion(cid, emotion="sad") is None
    assert ms.select_motion("char_does_not_exist") is None


def test_select_motion_for_behavior_entry():
    cid = _character()
    _motion(cid, name="idle", loop=True)
    wave = _motion(cid, name="wave", trigger_tags=["gesture:greeting"])

    entry = {"name": "wave", "motion": "wave", "trigger": "greeting"}
    assert ms.select_motion_for_behavior(cid, entry)["id"] == wave["id"]

    # motion 名解析不到时，trigger 标签仍能命中
    by_trigger = {"name": "greeting", "motion": "unknown", "trigger": "greeting"}
    assert ms.select_motion_for_behavior(cid, by_trigger)["id"] == wave["id"]

    # 全都解析不到时回落 idle
    idle = next(m for m in chars_stub.list_motions(cid) if m["name"] == "idle")
    unresolved = {"name": "x", "motion": "y", "trigger": "z"}
    assert ms.select_motion_for_behavior(cid, unresolved)["id"] == idle["id"]

    assert ms.select_motion_for_behavior(cid, None) is None


def test_select_route_returns_matching_motion(client, auth_headers):
    cid = _character()
    _motion(cid, name="idle", loop=True)
    happy = _motion(cid, name="happy", trigger_tags=["emotion:happy"], priority=2)

    resp = client.post(
        f"/v1/xijian/characters/{cid}/motions/select",
        headers=auth_headers,
        json={"emotion": "happy"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"]["id"] == happy["id"]


def test_select_route_returns_null_without_match(client, auth_headers):
    cid = _character()
    _motion(cid, name="happy", trigger_tags=["emotion:happy"])

    resp = client.post(
        f"/v1/xijian/characters/{cid}/motions/select",
        headers=auth_headers,
        json={"emotion": "sad"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["data"] is None


def test_select_route_rejects_non_list_tags(client, auth_headers):
    cid = _character()

    resp = client.post(
        f"/v1/xijian/characters/{cid}/motions/select",
        headers=auth_headers,
        json={"tags": "not-a-list"},
    )
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "invalid_tags"


def test_select_route_rejects_unknown_character(client, auth_headers):
    resp = client.post(
        "/v1/xijian/characters/char_missing/motions/select",
        headers=auth_headers,
        json={},
    )
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "character_not_found"
