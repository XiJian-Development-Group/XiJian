"""A3.1 角色资源路由 + A6 通话真实回复 的测试。

覆盖：模型 / 动作 / 语音 / 笔迹 的 CRUD 与「激活唯一模型」约束，
以及通话循环的回复处理器真的接到聊天管线（不再是占位文案）。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import voice_calls as vc_stub


@pytest.fixture()
def character_id(client, auth_headers):
    resp = client.post(
        "/v1/xijian/characters",
        headers=auth_headers,
        json={"name": "Resource Test Char", "display_name": "资源角色"},
    )
    assert resp.status_code == 201
    return resp.get_json()["id"]


# ---------------------------------------------------------------------------
# A3.1 角色资源
# ---------------------------------------------------------------------------


def test_model_crud_and_single_active(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/models"

    first = client.post(
        url,
        headers=auth_headers,
        json={"name": "VRM 1", "kind": "vrm", "file_path": "/tmp/a.vrm",
              "version": 1, "is_active": True},
    )
    assert first.status_code == 201
    first_body = first.get_json()
    assert first_body["kind"] == "vrm"
    assert first_body["is_active"] == 1

    second = client.post(
        url,
        headers=auth_headers,
        json={"name": "VRM 2", "kind": "vrm", "file_path": "/tmp/b.vrm",
              "version": 2},
    )
    assert second.status_code == 201
    second_id = second.get_json()["id"]

    # 激活第二个 → 第一个自动取消激活（US-A3.1-01）
    activated = client.post(
        f"{url}/{second_id}/activate", headers=auth_headers
    )
    assert activated.status_code == 200
    assert activated.get_json()["is_active"] == 1

    listing = client.get(url, headers=auth_headers).get_json()["data"]
    actives = [m for m in listing if m["is_active"]]
    assert len(actives) == 1 and actives[0]["id"] == second_id

    patched = client.patch(
        f"{url}/{second_id}", headers=auth_headers, json={"name": "改名了"}
    )
    assert patched.get_json()["name"] == "改名了"

    assert client.delete(f"{url}/{second_id}", headers=auth_headers).status_code == 204
    assert client.get(f"{url}/{second_id}", headers=auth_headers).status_code == 404


def test_model_rejects_unknown_kind(client, auth_headers, character_id):
    resp = client.post(
        f"/v1/xijian/characters/{character_id}/models",
        headers=auth_headers,
        json={"name": "bad", "kind": "obj"},
    )
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "invalid_model_kind"


def test_motions_and_voices(client, auth_headers, character_id):
    motions_url = f"/v1/xijian/characters/{character_id}/motions"
    created = client.post(
        motions_url, headers=auth_headers,
        json={"name": "idle", "animation_ref": "/tmp/idle.mtn"},
    )
    assert created.status_code == 201
    assert client.get(motions_url, headers=auth_headers).get_json()["data"]

    voices_url = f"/v1/xijian/characters/{character_id}/voices"
    voice = client.post(
        voices_url, headers=auth_headers,
        json={"name": "default", "engine": "tts_engine_v1", "is_default": True},
    )
    assert voice.status_code == 201
    assert voice.get_json()["is_default"] == 1
    assert client.get(voices_url, headers=auth_headers).get_json()["data"]


def test_handwritings_and_generation_references(client, auth_headers, character_id):
    hw_url = f"/v1/xijian/characters/{character_id}/handwritings"
    assert client.post(
        hw_url, headers=auth_headers, json={"sample_path": "/tmp/hw.png"}
    ).status_code == 201
    assert client.get(hw_url, headers=auth_headers).get_json()["data"]

    refs = client.get(
        f"/v1/xijian/characters/{character_id}/generation-references",
        headers=auth_headers,
    )
    assert refs.status_code == 200
    body = refs.get_json()
    assert body["character_id"] == character_id
    assert "pose_image" in body and "voice_ref" in body


def test_resource_routes_require_existing_character(client, auth_headers):
    resp = client.get(
        "/v1/xijian/characters/nope/models", headers=auth_headers
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# A6 通话回复接到聊天管线
# ---------------------------------------------------------------------------


def test_voice_call_reply_uses_chat_pipeline(app, client, auth_headers):
    """通话回复不再是占位文案，而是聊天管线产出的文本。"""
    created = client.post(
        "/v1/xijian/characters",
        headers=auth_headers,
        json={"name": "Voice Char", "display_name": "通话角色"},
    )
    character_id = created.get_json()["id"]

    call = client.post(
        "/v1/xijian/voice-calls",
        headers=auth_headers,
        json={"character_id": character_id, "user_id": "local_user"},
    ).get_json()
    call_id = call["id"]
    client.post(f"/v1/xijian/voice-calls/{call_id}/accept", headers=auth_headers)

    # 直接走存根层（避免 TTS 后端依赖），只验证回复文本来源。
    # 让聊天存根返回一句确定的文本，避免测试环境的「无模型」调试文案。
    from xijian_api.stubs import chat as chat_stub

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        chat_stub,
        "complete",
        lambda *a, **k: {"choices": [{"message": {"content": "你好，我在。"}}]},
    )
    try:
        result = vc_stub.submit_user_speech(call_id, text="你好呀", synchronous=True)
    finally:
        monkeypatch.undo()
    assert result["ok"] is True
    reply = result["reply"]
    assert reply == "你好，我在。"
    assert reply != vc_stub.DEFAULT_FALLBACK_REPLY


# ---------------------------------------------------------------------------
# §5.5 形象域：动作字段 / rig_meta 校验 / 文件探测 / 表情映射
# ---------------------------------------------------------------------------


def test_motion_spec_fields_round_trip(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/motions"
    created = client.post(
        url, headers=auth_headers,
        json={
            "name": "wave",
            "animation_ref": "/anim/wave.vrma",
            "format": "vrma",
            "duration_ms": 1200,
            "trigger_tags": ["emotion:happy", "gesture:greeting"],
            "priority": 5,
            "loop": True,
            "tags": ["greeting"],
        },
    )
    assert created.status_code == 201
    body = created.get_json()
    mid = body["id"]
    assert body["format"] == "vrma"
    assert body["duration_ms"] == 1200
    assert body["trigger_tags"] == ["emotion:happy", "gesture:greeting"]
    assert body["priority"] == 5
    assert body["loop"] is True

    # format 省略时从 animation_ref 扩展名推断；其余字段取默认值
    inferred = client.post(
        url, headers=auth_headers,
        json={"name": "idle", "animation_ref": "/anim/idle.glb", "loop": True},
    ).get_json()
    assert inferred["format"] == "glb"
    assert inferred["duration_ms"] == 0
    assert inferred["trigger_tags"] == []
    assert inferred["priority"] == 0

    fetched = client.get(f"{url}/{mid}", headers=auth_headers)
    assert fetched.status_code == 200
    assert fetched.get_json()["trigger_tags"] == ["emotion:happy", "gesture:greeting"]

    patched = client.patch(
        f"{url}/{mid}", headers=auth_headers,
        json={"priority": 9, "loop": False, "duration_ms": 800},
    )
    assert patched.status_code == 200
    pbody = patched.get_json()
    assert pbody["priority"] == 9
    assert pbody["loop"] is False
    assert pbody["duration_ms"] == 800
    # 没传的字段不动
    assert pbody["name"] == "wave"
    assert pbody["trigger_tags"] == ["emotion:happy", "gesture:greeting"]


@pytest.mark.parametrize(
    "patch, code",
    [
        ({"format": "obj"}, "invalid_motion_format"),
        ({"duration_ms": -1}, "invalid_duration_ms"),
        ({"duration_ms": "1200"}, "invalid_duration_ms"),
        ({"trigger_tags": "emotion:happy"}, "invalid_trigger_tags"),
        ({"trigger_tags": ["ok", ""]}, "invalid_trigger_tags"),
        ({"priority": "high"}, "invalid_priority"),
        ({"loop": 1}, "invalid_loop"),
    ],
)
def test_motion_rejects_invalid_fields(client, auth_headers, character_id, patch, code):
    url = f"/v1/xijian/characters/{character_id}/motions"
    mid = client.post(
        url, headers=auth_headers, json={"name": "probe"}
    ).get_json()["id"]
    resp = client.patch(f"{url}/{mid}", headers=auth_headers, json=patch)
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == code


def test_motion_create_rejects_invalid_format(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/motions"
    resp = client.post(url, headers=auth_headers, json={"name": "bad", "format": "obj"})
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "invalid_motion_format"


def test_model_rejects_invalid_rig_meta(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/models"
    bad_payloads = [
        "not-a-dict",
        {"expression_map": []},
        {"bone_map": "hips"},
        {"blendshape_names": {}},
        {"expression_map": {"happy": 3}},
    ]
    for bad in bad_payloads:
        resp = client.post(
            url, headers=auth_headers, json={"name": "m", "rig_meta": bad}
        )
        assert resp.status_code == 400, bad
        assert resp.get_json()["error"]["code"] == "invalid_rig_meta", bad


def test_model_rig_meta_round_trip_and_patch_validation(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/models"
    rig = {
        "expression_map": {"happy": "happy", "shy": "CustomShy"},
        "bone_map": {"hips": "J_Bip_C_Hips"},
        "blendshape_names": ["Blink", "Aa"],
    }
    created = client.post(
        url, headers=auth_headers,
        json={"name": "vrm", "kind": "vrm", "rig_meta": rig},
    )
    assert created.status_code == 201
    mid = created.get_json()["id"]
    assert created.get_json()["rig_meta"] == rig

    bad = client.patch(
        f"{url}/{mid}", headers=auth_headers,
        json={"rig_meta": {"blendshape_names": "Blink"}},
    )
    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "invalid_rig_meta"
    # 被拒的补丁不改记录
    assert client.get(f"{url}/{mid}", headers=auth_headers).get_json()["rig_meta"] == rig

    cleared = client.patch(
        f"{url}/{mid}", headers=auth_headers, json={"rig_meta": None}
    )
    assert cleared.status_code == 200
    assert cleared.get_json()["rig_meta"] is None


def test_model_probe_reports_existing_and_missing_file(
    client, auth_headers, character_id, tmp_path
):
    model_file = tmp_path / "avatar.vrm"
    model_file.write_bytes(b"vrm-binary-payload")
    url = f"/v1/xijian/characters/{character_id}/models"

    present = client.post(
        url, headers=auth_headers,
        json={"name": "ok", "kind": "vrm", "file_path": str(model_file)},
    ).get_json()
    probe = client.get(f"{url}/{present['id']}/probe", headers=auth_headers)
    assert probe.status_code == 200
    pbody = probe.get_json()
    assert pbody["exists"] is True
    assert pbody["size"] == model_file.stat().st_size
    assert pbody["extension"] == ".vrm"
    assert pbody["remote"] is False

    missing_path = tmp_path / "nope.fbx"
    missing = client.post(
        url, headers=auth_headers,
        json={"name": "gone", "kind": "fbx", "file_path": str(missing_path)},
    ).get_json()
    mprobe = client.get(f"{url}/{missing['id']}/probe", headers=auth_headers).get_json()
    assert mprobe["exists"] is False
    assert mprobe["size"] is None
    assert mprobe["extension"] == ".fbx"

    remote = client.post(
        url, headers=auth_headers,
        json={"name": "remote", "kind": "vrm",
              "file_path": "https://example.com/models/a.vrm"},
    ).get_json()
    rprobe = client.get(f"{url}/{remote['id']}/probe", headers=auth_headers).get_json()
    assert rprobe["remote"] is True
    assert rprobe["exists"] is None
    assert rprobe["extension"] == ".vrm"

    assert client.get(f"{url}/model_missing/probe", headers=auth_headers).status_code == 404


def test_model_expressions_reports_mapping_and_unmapped(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/models"

    bare = client.post(
        url, headers=auth_headers, json={"name": "bare", "kind": "vrm"}
    ).get_json()
    body = client.get(f"{url}/{bare['id']}/expressions", headers=auth_headers).get_json()
    # 没有 expression_map 时按同名直连 VRM 标准表情
    assert body["resolved"]["happy"] == "happy"
    assert body["resolved"]["neutral"] == "neutral"
    assert body["sources"]["happy"] == "same_name"
    # shy / excited / tired 不在 VRM 标准名里，也没有映射 → 未映射
    assert body["resolved"]["shy"] is None
    assert set(body["unmapped"]) == {"shy", "excited", "tired"}

    mapped = client.post(
        url, headers=auth_headers,
        json={
            "name": "mapped",
            "kind": "vrm",
            "rig_meta": {"expression_map": {"shy": "CustomShy", "excited": "happy"}},
        },
    ).get_json()
    mbody = client.get(
        f"{url}/{mapped['id']}/expressions", headers=auth_headers
    ).get_json()
    assert mbody["resolved"]["shy"] == "CustomShy"
    assert mbody["resolved"]["excited"] == "happy"
    assert mbody["sources"]["shy"] == "rig_meta"
    assert mbody["unmapped"] == ["tired"]

    assert client.get(
        f"{url}/model_missing/expressions", headers=auth_headers
    ).status_code == 404


# ---------------------------------------------------------------------------
# §5.6 声音域：patch 四个字段与默认互斥
# ---------------------------------------------------------------------------


def test_voice_patch_fields_and_default_exclusivity(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/voices"
    first = client.post(
        url, headers=auth_headers, json={"name": "a", "is_default": True}
    ).get_json()
    second = client.post(url, headers=auth_headers, json={"name": "b"}).get_json()
    assert first["is_default"] == 1
    assert second["is_default"] == 0

    patched = client.patch(
        f"{url}/{second['id']}", headers=auth_headers,
        json={
            "engine": "melo_tts_v2",
            "voice_ref_path": "/voices/b.wav",
            "params_json": {"speed": 1.1},
            "is_default": True,
        },
    )
    assert patched.status_code == 200
    pbody = patched.get_json()
    assert pbody["engine"] == "melo_tts_v2"
    assert pbody["voice_ref_path"] == "/voices/b.wav"
    # profile_ref 是同一引用的旧版名字，跟着一起改
    assert pbody["profile_ref"] == "/voices/b.wav"
    assert pbody["params_json"] == {"speed": 1.1}
    assert pbody["is_default"] == 1

    # 默认互斥：第一个的默认标志被清掉
    first_after = client.get(f"{url}/{first['id']}", headers=auth_headers).get_json()
    assert first_after["is_default"] == 0

    cleared = client.patch(
        f"{url}/{second['id']}", headers=auth_headers, json={"is_default": False}
    )
    assert cleared.get_json()["is_default"] == 0

    bad = client.patch(
        f"{url}/{second['id']}", headers=auth_headers, json={"is_default": 1}
    )
    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "invalid_is_default"

    ignored = client.patch(
        f"{url}/{second['id']}", headers=auth_headers, json={"unknown_key": "x"}
    )
    assert ignored.status_code == 200
    assert "unknown_key" not in ignored.get_json()

    assert client.get(f"{url}/voice_missing", headers=auth_headers).status_code == 404

    refused = client.patch(
        f"{url}/{second['id']}", headers=auth_headers, json={"engine": ""}
    )
    assert refused.status_code == 400
    assert refused.get_json()["error"]["code"] == "invalid_engine"


# ---------------------------------------------------------------------------
# §5.7 笔迹域：字段补齐但保持 disabled
# ---------------------------------------------------------------------------


def test_handwriting_fields_and_disabled_status(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/handwritings"
    created = client.post(
        url, headers=auth_headers, json={"sample_path": "/samples/a.png"}
    )
    assert created.status_code == 201
    body = created.get_json()
    assert body["sample_path"] == "/samples/a.png"
    assert body["generated_path"] == ""
    assert body["status"] == "disabled"

    patched = client.patch(
        f"{url}/{body['id']}", headers=auth_headers,
        json={"sample_path": "/samples/b.png", "generated_path": "/gen/b.json"},
    )
    assert patched.status_code == 200
    pbody = patched.get_json()
    assert pbody["sample_path"] == "/samples/b.png"
    assert pbody["generated_path"] == "/gen/b.json"
    # patch 之后 status 仍然 disabled
    assert pbody["status"] == "disabled"

    refused = client.patch(
        f"{url}/{body['id']}", headers=auth_headers, json={"status": "ready"}
    )
    assert refused.status_code == 400
    assert refused.get_json()["error"]["code"] == "handwriting_disabled"
    assert client.get(
        f"{url}/{body['id']}", headers=auth_headers
    ).get_json()["status"] == "disabled"

    refused_create = client.post(
        url, headers=auth_headers, json={"status": "ready"}
    )
    assert refused_create.status_code == 400
    assert refused_create.get_json()["error"]["code"] == "handwriting_disabled"


# ---------------------------------------------------------------------------
# 风格 / 资产缓存：薄路由接出
# ---------------------------------------------------------------------------


def test_style_crud_via_routes(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/styles"
    created = client.post(
        url, headers=auth_headers,
        json={"name": "anime", "art_style_ref": "/styles/anime.json"},
    )
    assert created.status_code == 201
    sid = created.get_json()["id"]

    listing = client.get(url, headers=auth_headers).get_json()["data"]
    assert [s["id"] for s in listing] == [sid]
    got = client.get(f"{url}/{sid}", headers=auth_headers).get_json()
    assert got["art_style_ref"] == "/styles/anime.json"

    patched = client.patch(
        f"{url}/{sid}", headers=auth_headers, json={"name": "ink"}
    )
    assert patched.status_code == 200
    assert patched.get_json()["name"] == "ink"

    assert client.delete(f"{url}/{sid}", headers=auth_headers).status_code == 204
    assert client.get(f"{url}/{sid}", headers=auth_headers).status_code == 404


def test_asset_cache_crud_and_hit_counters(client, auth_headers, character_id):
    url = f"/v1/xijian/characters/{character_id}/asset-cache"
    created = client.post(
        url, headers=auth_headers,
        json={
            "asset_key": "pose1",
            "asset_kind": "pose_image",
            "data": "/refs/pose.png",
            "mime_type": "image/png",
            "size_bytes": 123,
        },
    )
    assert created.status_code == 201
    assert created.get_json()["asset_kind"] == "pose_image"
    assert created.get_json()["hit_count"] == 0

    listing = client.get(url, headers=auth_headers).get_json()["data"]
    assert [a["asset_key"] for a in listing] == ["pose1"]

    # 命中一次：generation-references 用到姿势图，计数 +1
    refs = client.get(
        f"/v1/xijian/characters/{character_id}/generation-references",
        headers=auth_headers,
    ).get_json()
    assert refs["pose_image"] == "/refs/pose.png"
    after = client.get(f"{url}/pose1", headers=auth_headers).get_json()
    assert after["hit_count"] == 1
    assert isinstance(after["last_hit_at"], int)

    # PUT 覆盖同键：缓存刷新不清历史命中计数
    put = client.put(
        f"{url}/pose1", headers=auth_headers,
        json={"asset_kind": "pose_image", "data": "/refs/pose2.png"},
    )
    assert put.status_code == 200
    assert put.get_json()["hit_count"] == 1
    assert put.get_json()["data"] == "/refs/pose2.png"

    assert client.delete(f"{url}/pose1", headers=auth_headers).status_code == 204
    assert client.get(f"{url}/pose1", headers=auth_headers).status_code == 404

    missing_key = client.post(url, headers=auth_headers, json={"data": "x"})
    assert missing_key.status_code == 400
    assert missing_key.get_json()["error"]["code"] == "missing_asset_key"

    client.put(f"{url}/extra", headers=auth_headers, json={"data": "y"})
    cleared = client.delete(url, headers=auth_headers)
    assert cleared.status_code == 200
    assert cleared.get_json()["deleted"] == 1
