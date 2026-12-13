"""Tests for ``/v1/xijian/sessions/*`` — server-side conversation persistence.

``/v1/xijian/sessions/*`` 的测试 — 会话的服务端持久化。

Covers list / filter / pagination, single read, title + character patch, message
append with the ``xijian`` block, single-message delete, Markdown export, and the
one-shot import used by the WebUI migration.

覆盖列表 / 过滤 / 分页、单读、标题与角色修改、带 ``xijian`` 块的消息追加、
单条消息删除、Markdown 导出，以及 WebUI 迁移用的一次性导入。
"""

from __future__ import annotations

from xijian_api.store import DictDB
from xijian_api.stubs import sessions as sessions_stub


def _create(client, auth_headers, **payload):
    """Create a session through the API and return its record.

    通过 API 创建会话并返回记录。
    """
    response = client.post("/v1/xijian/sessions", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def test_create_session_stores_character_and_world(client, auth_headers):
    """A created session carries character_id / world_id and starts empty.

    创建的会话带 character_id / world_id，且初始没有消息。
    """
    record = _create(
        client,
        auth_headers,
        title="夜晚的对话",
        character_id="char_test_owner",
        world_id="world_test_owner",
    )
    assert record["object"] == "session"
    assert record["title"] == "夜晚的对话"
    assert record["character_id"] == "char_test_owner"
    assert record["world_id"] == "world_test_owner"
    assert record["messages"] == []
    assert record["id"].startswith("sess_")


def test_one_session_per_character(client, auth_headers):
    """Creating a second session for the same character returns the first one.

    同一个角色重复创建会话时返回已有会话，不产生第二份。
    """
    first = client.post(
        "/v1/xijian/sessions",
        json={"title": "第一次", "character_id": "char_unique"},
        headers=auth_headers,
    )
    assert first.status_code == 201
    second = client.post(
        "/v1/xijian/sessions",
        json={"title": "第二次", "character_id": "char_unique"},
        headers=auth_headers,
    )
    assert second.status_code == 200
    assert second.get_json()["id"] == first.get_json()["id"]


def test_get_session_returns_messages(client, auth_headers):
    """Reading one session returns the full message list in append order.

    单读会话返回完整消息列表，顺序为追加顺序。
    """
    record = _create(client, auth_headers, title="读取")
    session_id = record["id"]
    for role, content in (("user", "你好"), ("assistant", "在的")):
        response = client.post(
            f"/v1/xijian/sessions/{session_id}/messages",
            json={"role": role, "content": content},
            headers=auth_headers,
        )
        assert response.status_code == 201

    response = client.get(f"/v1/xijian/sessions/{session_id}", headers=auth_headers)
    assert response.status_code == 200
    body = response.get_json()
    assert [message["content"] for message in body["messages"]] == ["你好", "在的"]
    assert [message["role"] for message in body["messages"]] == ["user", "assistant"]
    assert body["messages"][0]["id"].startswith("msg_")
    assert body["messages"][0]["session_id"] == session_id


def test_get_unknown_session_returns_stable_code(client, auth_headers):
    """Unknown ids answer 404 with ``session_not_found``.

    未知 id 返回 404，错误码 ``session_not_found``。
    """
    response = client.get("/v1/xijian/sessions/sess_missing", headers=auth_headers)
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "session_not_found"


def test_list_sessions_filters_by_character(client, auth_headers):
    """``character_id`` narrows the list to that character's sessions.

    ``character_id`` 把列表收窄到该角色的会话。
    """
    wanted = _create(client, auth_headers, title="A", character_id="char_list_a")
    _create(client, auth_headers, title="B", character_id="char_list_b")

    response = client.get("/v1/xijian/sessions?character_id=char_list_a", headers=auth_headers)
    assert response.status_code == 200
    body = response.get_json()
    assert body["object"] == "list"
    ids = {record["id"] for record in body["data"]}
    assert ids == {wanted["id"]}
    assert {record["character_id"] for record in body["data"]} == {"char_list_a"}


def test_list_sessions_paginates(client, auth_headers):
    """``limit`` slices the list and ``has_more`` reflects the remainder.

    ``limit`` 切分列表，``has_more`` 反映剩余量。
    """
    for index in range(3):
        _create(client, auth_headers, title=f"分页 {index}")

    response = client.get(
        "/v1/xijian/sessions?limit=2&order=asc",
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.get_json()
    assert len(body["data"]) == 2
    assert body["has_more"] is True
    assert body["first_id"] == body["data"][0]["id"]
    assert body["last_id"] == body["data"][-1]["id"]


def test_patch_session_title_and_character(client, auth_headers):
    """PATCH rewrites the title / character and bumps ``updated_at``.

    PATCH 改标题 / 角色，并刷新 ``updated_at``。
    """
    record = _create(client, auth_headers, title="旧标题", character_id="char_patch_old")
    before = record["updated_at"]

    response = client.patch(
        f"/v1/xijian/sessions/{record['id']}",
        json={"title": "新标题", "character_id": "char_patch_new"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["title"] == "新标题"
    assert body["character_id"] == "char_patch_new"
    assert body["updated_at"] >= before

    again = client.get(f"/v1/xijian/sessions/{record['id']}", headers=auth_headers).get_json()
    assert again["title"] == "新标题"
    assert again["character_id"] == "char_patch_new"


def test_patch_rejects_bad_payloads(client, auth_headers):
    """Empty title, non-object body, and unknown id each answer a stable code.

    空标题、非对象请求体、未知 id 分别返回稳定的错误码。
    """
    record = _create(client, auth_headers, title="校验")

    empty_title = client.patch(
        f"/v1/xijian/sessions/{record['id']}",
        json={"title": "   "},
        headers=auth_headers,
    )
    assert empty_title.status_code == 400
    assert empty_title.get_json()["error"]["code"] == "invalid_title"

    not_object = client.patch(
        f"/v1/xijian/sessions/{record['id']}",
        json=["nope"],
        headers=auth_headers,
    )
    assert not_object.status_code == 400
    assert not_object.get_json()["error"]["code"] == "invalid_request_body"

    nothing = client.patch(
        f"/v1/xijian/sessions/{record['id']}",
        json={},
        headers=auth_headers,
    )
    assert nothing.status_code == 400
    assert nothing.get_json()["error"]["code"] == "empty_patch"

    unknown = client.patch(
        "/v1/xijian/sessions/sess_missing",
        json={"title": "x"},
        headers=auth_headers,
    )
    assert unknown.status_code == 404
    assert unknown.get_json()["error"]["code"] == "session_not_found"


def test_append_message_keeps_xijian_block(client, auth_headers):
    """The optional ``xijian`` block is stored verbatim on the message.

    可选的 ``xijian`` 块原样保存在消息上。
    """
    record = _create(client, auth_headers, title="附加信息")
    xijian = {
        "recall": {"entries": ["mem_1"], "score": 0.82},
        "audit": {"screened": True},
        "stage": {"emotion": "happy"},
    }
    response = client.post(
        f"/v1/xijian/sessions/{record['id']}/messages",
        json={"role": "assistant", "content": "记住了", "xijian": xijian},
        headers=auth_headers,
    )
    assert response.status_code == 201
    message = response.get_json()
    assert message["xijian"] == xijian

    body = client.get(f"/v1/xijian/sessions/{record['id']}", headers=auth_headers).get_json()
    assert body["messages"][0]["xijian"] == xijian


def test_append_message_validates_payload(client, auth_headers):
    """Missing / non-string content, bad role, and bad xijian are rejected.

    缺失或非字符串 content、坏 role、坏 xijian 都会被拒绝。
    """
    record = _create(client, auth_headers, title="消息校验")
    path = f"/v1/xijian/sessions/{record['id']}/messages"

    missing = client.post(path, json={"role": "user"}, headers=auth_headers)
    assert missing.status_code == 400
    assert missing.get_json()["error"]["code"] == "missing_content"

    bad_content = client.post(path, json={"content": 1}, headers=auth_headers)
    assert bad_content.status_code == 400
    assert bad_content.get_json()["error"]["code"] == "invalid_content"

    bad_role = client.post(path, json={"content": "x", "role": 3}, headers=auth_headers)
    assert bad_role.status_code == 400
    assert bad_role.get_json()["error"]["code"] == "invalid_role"

    bad_xijian = client.post(path, json={"content": "x", "xijian": "nope"}, headers=auth_headers)
    assert bad_xijian.status_code == 400
    assert bad_xijian.get_json()["error"]["code"] == "invalid_xijian"

    unknown = client.post(
        "/v1/xijian/sessions/sess_missing/messages",
        json={"content": "x"},
        headers=auth_headers,
    )
    assert unknown.status_code == 404
    assert unknown.get_json()["error"]["code"] == "session_not_found"


def test_delete_single_message(client, auth_headers):
    """Deleting one message leaves the rest and reports missing ids apart.

    删除一条消息后其余保留，缺失 id 的错误码区分会话与消息。
    """
    record = _create(client, auth_headers, title="删单条")
    session_id = record["id"]
    first = client.post(
        f"/v1/xijian/sessions/{session_id}/messages",
        json={"role": "user", "content": "第一条"},
        headers=auth_headers,
    ).get_json()
    second = client.post(
        f"/v1/xijian/sessions/{session_id}/messages",
        json={"role": "assistant", "content": "第二条"},
        headers=auth_headers,
    ).get_json()

    removed = client.delete(
        f"/v1/xijian/sessions/{session_id}/messages/{first['id']}",
        headers=auth_headers,
    )
    assert removed.status_code == 204

    body = client.get(f"/v1/xijian/sessions/{session_id}", headers=auth_headers).get_json()
    assert [message["id"] for message in body["messages"]] == [second["id"]]

    again = client.delete(
        f"/v1/xijian/sessions/{session_id}/messages/{first['id']}",
        headers=auth_headers,
    )
    assert again.status_code == 404
    assert again.get_json()["error"]["code"] == "message_not_found"

    unknown = client.delete(
        "/v1/xijian/sessions/sess_missing/messages/msg_missing",
        headers=auth_headers,
    )
    assert unknown.status_code == 404
    assert unknown.get_json()["error"]["code"] == "session_not_found"


def test_export_session_as_markdown(client, auth_headers):
    """Export renders title, participants, and message bodies as Markdown.

    导出把标题、会话信息与消息正文渲染成 Markdown。
    """
    record = _create(
        client,
        auth_headers,
        title="导出测试",
        character_id="char_export",
        world_id="world_export",
    )
    session_id = record["id"]
    client.post(
        f"/v1/xijian/sessions/{session_id}/messages",
        json={"role": "user", "content": "问一句"},
        headers=auth_headers,
    )
    client.post(
        f"/v1/xijian/sessions/{session_id}/messages",
        json={"role": "assistant", "content": "答一句"},
        headers=auth_headers,
    )

    response = client.get(f"/v1/xijian/sessions/{session_id}/export", headers=auth_headers)
    assert response.status_code == 200
    assert response.mimetype == "text/markdown"
    assert f'filename="{session_id}.md"' in response.headers["Content-Disposition"]
    text = response.get_data(as_text=True)
    assert text.startswith("# 导出测试")
    assert f"- 会话 ID：{session_id}" in text
    assert "- 角色：char_export" in text
    assert "- 世界：world_export" in text
    assert "## 用户 · " in text
    assert "## 助手 · " in text
    assert "问一句" in text
    assert "答一句" in text
    assert text.index("## 用户") < text.index("## 助手")

    missing = client.get("/v1/xijian/sessions/sess_missing/export", headers=auth_headers)
    assert missing.status_code == 404
    assert missing.get_json()["error"]["code"] == "session_not_found"


def test_import_sessions_preserves_order_and_character(client, auth_headers):
    """Import creates sessions with their messages, roles, and xijian blocks.

    导入创建的会话带消息、角色顺序与 xijian 块。
    """
    payload = {
        "sessions": [
            {
                "title": "迁移一",
                "character_id": "char_import",
                "messages": [
                    {"role": "user", "content": "旧问题"},
                    {
                        "role": "assistant",
                        "content": "旧回答",
                        "xijian": {"recall": {"entries": []}},
                    },
                ],
            },
            {
                "title": "迁移二",
                "messages": [{"role": "user", "content": "另一段"}],
            },
        ]
    }
    response = client.post("/v1/xijian/sessions/import", json=payload, headers=auth_headers)
    assert response.status_code == 201
    body = response.get_json()
    assert body["count"] == 2
    assert body["skipped"] == 0
    imported = body["data"][0]
    assert imported["title"] == "迁移一"
    assert imported["character_id"] == "char_import"
    assert [message["content"] for message in imported["messages"]] == ["旧问题", "旧回答"]
    assert imported["messages"][1]["xijian"] == {"recall": {"entries": []}}

    listed = client.get(
        "/v1/xijian/sessions?character_id=char_import",
        headers=auth_headers,
    ).get_json()
    assert [record["id"] for record in listed["data"]] == [imported["id"]]


def test_import_skips_malformed_entries(client, auth_headers):
    """Malformed entries are counted in ``skipped``, good ones still land.

    坏条目计入 ``skipped``，好条目照常导入。
    """
    response = client.post(
        "/v1/xijian/sessions/import",
        json={
            "sessions": [
                "not-a-session",
                {"title": "好会话", "messages": [{"role": "user", "content": "内容"}]},
                {"title": "坏消息", "messages": [{"role": "user"}]},
            ]
        },
        headers=auth_headers,
    )
    assert response.status_code == 201
    body = response.get_json()
    assert body["count"] == 2
    assert body["skipped"] == 2


def test_import_rejects_bad_requests(client, auth_headers):
    """Non-object body, non-list ``sessions``, and oversized payloads are 400.

    非对象请求体、``sessions`` 非列表、超大载荷都返回 400。
    """
    not_object = client.post("/v1/xijian/sessions/import", json=[1, 2], headers=auth_headers)
    assert not_object.status_code == 400
    assert not_object.get_json()["error"]["code"] == "invalid_request_body"

    not_list = client.post(
        "/v1/xijian/sessions/import",
        json={"sessions": "nope"},
        headers=auth_headers,
    )
    assert not_list.status_code == 400
    assert not_list.get_json()["error"]["code"] == "invalid_sessions"

    too_many = client.post(
        "/v1/xijian/sessions/import",
        json={"sessions": [{} for _ in range(sessions_stub.MAX_IMPORT_SESSIONS + 1)]},
        headers=auth_headers,
    )
    assert too_many.status_code == 400
    assert too_many.get_json()["error"]["code"] == "too_many_sessions"


def test_mutations_are_persisted_through_dictdb(client, auth_headers):
    """Mutations are re-assigned into the DictDB bucket, not only cached.

    变更被重新赋值进 DictDB 桶，而不只是留在内存缓存里。

    ``DictDB`` hands back the cached record; a mutation that is not followed by
    ``state.sessions[key] = record`` never reaches SQLite.  Reading the same
    bucket through a second ``DictDB`` instance re-populates from the table, so
    it only sees values that were actually written back.

    ``DictDB`` 返回缓存中的记录；修改后没有 ``state.sessions[key] = record``
    就落不到 SQLite。用第二个 ``DictDB`` 实例读同一个桶会从表里重新填充缓存，
    因此只能看到真正写回去的值。
    """
    record = _create(client, auth_headers, title="落盘")
    session_id = record["id"]
    client.patch(f"/v1/xijian/sessions/{session_id}", json={"title": "落盘后"}, headers=auth_headers)
    client.post(
        f"/v1/xijian/sessions/{session_id}/messages",
        json={"role": "user", "content": "落盘消息"},
        headers=auth_headers,
    )

    reloaded = DictDB("sessions")
    persisted = reloaded[session_id]
    assert persisted["title"] == "落盘后"
    assert [message["content"] for message in persisted["messages"]] == ["落盘消息"]

    message_id = persisted["messages"][0]["id"]
    removed = client.delete(
        f"/v1/xijian/sessions/{session_id}/messages/{message_id}",
        headers=auth_headers,
    )
    assert removed.status_code == 204
    assert DictDB("sessions")[session_id]["messages"] == []
