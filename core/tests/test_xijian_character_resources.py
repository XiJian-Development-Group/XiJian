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

    # 直接走存根层（避免 TTS 后端依赖），只验证回复文本来源
    result = vc_stub.submit_user_speech(call_id, text="你好呀", synchronous=True)
    assert result["ok"] is True
    reply = result["reply"]
    assert reply, "回复不能为空"
    assert reply != vc_stub.DEFAULT_FALLBACK_REPLY, "不应再返回占位文案"
