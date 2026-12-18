"""桌面插件舞台票据、只读 token 与 CORS 的测试。

覆盖 Hermes 桌面插件 SandboxedFrame 所需的认证路径：
* ``GET /stage`` 公共外壳页；
* 主 token 签发一次性舞台票据，票据兑换短时只读 token，重复使用失败；
* 舞台 token 只能读角色/世界/文件等舞台数据，不能写；
* opaque origin（``Origin: null``）的预检与响应带 CORS 头。
"""

from __future__ import annotations

import pytest

from xijian_api import auth


def _world_and_character(client, auth_headers):
    world = client.post("/v1/xijian/worlds", json={"name": "StageWorld"}, headers=auth_headers)
    assert world.status_code in {200, 201}, world.get_data(as_text=True)
    world_id = world.get_json()["id"]
    character = client.post(
        "/v1/xijian/characters",
        json={"name": "StageChar", "assigned_world": world_id},
        headers=auth_headers,
    )
    assert character.status_code in {200, 201}, character.get_data(as_text=True)
    return world_id, character.get_json()["id"]


def _issue_ticket(client, auth_headers, world_id: str, character_id: str) -> str:
    response = client.post(
        "/v1/xijian/plugin/stage-ticket",
        json={"world_id": world_id, "character_id": character_id},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    payload = response.get_json()
    assert payload["expires_in"] == 60
    assert payload["world_id"] == world_id and payload["character_id"] == character_id
    return payload["ticket"]


def _exchange(client, ticket: str):
    return client.post("/v1/xijian/plugin/stage-ticket/exchange", json={"ticket": ticket})


@pytest.fixture(autouse=True)
def _fresh_stage_tokens():
    auth.reset_stage_tokens_for_testing()
    yield
    auth.reset_stage_tokens_for_testing()


def test_stage_page_is_public_and_loads_plugin_bundle(client):
    response = client.get("/stage")
    assert response.status_code == 200
    assert "text/html" in response.content_type
    html = response.get_data(as_text=True)
    assert "隙间舞台" in html
    assert "/assets/plugin-stage.js" in html
    # 舞台页本身不发浏览器会话 cookie（认证靠一次性票据换来的只读 token）。
    assert not response.headers.getlist("Set-Cookie")


def test_stage_ticket_requires_main_bearer(client, auth_headers):
    world_id, character_id = _world_and_character(client, auth_headers)
    response = client.post(
        "/v1/xijian/plugin/stage-ticket",
        json={"world_id": world_id, "character_id": character_id},
    )
    assert response.status_code == 401


def test_stage_ticket_returns_404_for_missing_character_or_world(client, auth_headers):
    world_id, _ = _world_and_character(client, auth_headers)
    response = client.post(
        "/v1/xijian/plugin/stage-ticket",
        json={"world_id": world_id, "character_id": "char_missing"},
        headers=auth_headers,
    )
    assert response.status_code == 404
    _, character_id = _world_and_character(client, auth_headers)
    response = client.post(
        "/v1/xijian/plugin/stage-ticket",
        json={"world_id": "world_missing", "character_id": character_id},
        headers=auth_headers,
    )
    assert response.status_code == 404


def test_stage_ticket_exchange_is_one_time_and_returns_read_only_token(client, auth_headers):
    world_id, character_id = _world_and_character(client, auth_headers)
    ticket = _issue_ticket(client, auth_headers, world_id, character_id)

    response = _exchange(client, ticket)
    assert response.status_code == 200, response.get_data(as_text=True)
    payload = response.get_json()
    token = payload["token"]
    assert token and payload["expires_in"] == 3600
    assert auth.verify_stage_token(token) is True

    # 同一张票只能用一次。
    again = _exchange(client, ticket)
    assert again.status_code == 401
    assert again.get_json()["error"]["code"] == "invalid_stage_ticket"

    # 舞台 token 可以读角色与环境。
    character = client.get(
        f"/v1/xijian/characters/{character_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert character.status_code == 200
    assert character.get_json()["id"] == character_id
    environment = client.get(
        f"/v1/xijian/worlds/{world_id}/environment",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert environment.status_code == 200
    assert "weather" in environment.get_json()


def test_stage_token_is_read_only_and_scoped(client, auth_headers):
    world_id, character_id = _world_and_character(client, auth_headers)
    ticket = _issue_ticket(client, auth_headers, world_id, character_id)
    token = _exchange(client, ticket).get_json()["token"]
    stage_headers = {"Authorization": f"Bearer {token}"}

    # 不能提交写请求。
    write = client.post(
        "/v1/xijian/characters",
        json={"name": "Injected"},
        headers=stage_headers,
    )
    assert write.status_code == 401
    # 不能读舞台数据以外的 API。
    memory = client.get("/v1/xijian/memory/entries", headers=stage_headers)
    assert memory.status_code == 401
    settings = client.get("/v1/xijian/settings", headers=stage_headers)
    assert settings.status_code == 401


def test_opaque_origin_stage_requests_get_cors_headers(client, auth_headers):
    world_id, character_id = _world_and_character(client, auth_headers)

    preflight = client.options(
        "/v1/xijian/plugin/stage-ticket/exchange",
        headers={
            "Origin": "null",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code in {200, 204}
    assert preflight.headers.get("Access-Control-Allow-Origin") == "*"
    assert "Authorization" in preflight.headers.get("Access-Control-Allow-Headers", "")

    ticket = _issue_ticket(client, auth_headers, world_id, character_id)
    exchanged = client.post(
        "/v1/xijian/plugin/stage-ticket/exchange",
        json={"ticket": ticket},
        headers={"Origin": "null"},
    )
    assert exchanged.status_code == 200
    assert exchanged.headers.get("Access-Control-Allow-Origin") == "*"
    token = exchanged.get_json()["token"]

    character = client.get(
        f"/v1/xijian/characters/{character_id}",
        headers={"Origin": "null", "Authorization": f"Bearer {token}"},
    )
    assert character.status_code == 200
    assert character.headers.get("Access-Control-Allow-Origin") == "*"

    # 普通浏览器会话的跨站写仍然被拒绝（CORS 只针对 Origin:null + bearer）。
    cross = client.post(
        "/v1/xijian/sessions",
        json={"title": "cross-origin"},
        headers={"Origin": "https://evil.example"},
    )
    assert cross.status_code == 401
