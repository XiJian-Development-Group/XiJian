"""``/v1/xijian/sessions/*`` 路由。

Sessions are server-side conversation records: one record holds the message
list, the owning character / world, and timestamps.  The WebUI stores its
conversation history here (localStorage stays only as an offline fallback), so
this module exposes the full lifecycle: create, list, read, patch, append,
delete one message, export Markdown, and one-shot import for migration.

会话是服务端会话记录：一条记录持有消息列表、所属角色 / 世界与时间戳。WebUI
把对话历史存在这里（localStorage 只作离线兜底），因此本模块提供完整生命周期：
创建、列表、单读、修改、追加、删除单条、导出 Markdown 以及迁移用的一次性导入。

Routes stay thin: shape validation lives here, every state mutation and every
rendering decision lives in :mod:`xijian_api.stubs.sessions`.  Error codes are
stable — clients branch on ``error.code``, never on message text.

路由保持薄：形状校验在这里，所有状态变更与渲染决定在
:mod:`xijian_api.stubs.sessions`。错误码稳定 — 客户端按 ``error.code`` 分支，
不依赖消息文本。
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from xijian_api.errors import ApiError
from xijian_api.pagination import paginate
from xijian_api.stubs import sessions as sessions_stub


bp = Blueprint("xijian_sessions", __name__)

#: Media type of the Markdown export (Flask appends ``charset=utf-8``).
#: Markdown 导出的媒体类型（Flask 会自动补上 ``charset=utf-8``）。
EXPORT_MIMETYPE = "text/markdown"


def _require_session(session_id: str) -> dict:
    """Return the session record or raise ``404 session_not_found``.

    返回会话记录，不存在时抛 ``404 session_not_found``。
    """
    record = sessions_stub.get(session_id)
    if record is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    return record


def _require_object_body() -> dict:
    """Return the request body, or raise ``400 invalid_request_body``.

    返回请求体，不是 JSON 对象时抛 ``400 invalid_request_body``。
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(
            400,
            "Request body must be a JSON object",
            "invalid_request_error",
            code="invalid_request_body",
            param="body",
        )
    return payload


@bp.post("/v1/xijian/sessions")
def create_session():
    """Create a session. / 创建会话。"""
    payload = _require_object_body()
    title = payload.get("title")
    if title is not None and not isinstance(title, str):
        raise ApiError(
            400,
            "`title` must be a string",
            "invalid_request_error",
            code="invalid_title",
            param="title",
        )
    for key in ("character_id", "world_id"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise ApiError(
                400,
                f"`{key}` must be a string or null",
                "invalid_request_error",
                code=f"invalid_{key}",
                param=key,
            )
    existing = sessions_stub.find_by_character(payload.get("character_id"))
    if existing is not None:
        # 一个角色只有一个会话：重复创建时返回已有会话，不产生第二份。
        return jsonify(existing), 200
    return jsonify(sessions_stub.create(payload)), 201


@bp.get("/v1/xijian/sessions")
def list_sessions():
    """List sessions, optionally filtered by character / world. / 列出会话，可按角色或世界过滤。"""
    character_id = request.args.get("character_id") or None
    world_id = request.args.get("world_id") or None
    items = sessions_stub.list_all(character_id=character_id, world_id=world_id)
    return jsonify(paginate(items).to_dict())


@bp.get("/v1/xijian/sessions/<session_id>")
def get_session(session_id: str):
    """Read one session including its messages. / 读取单个会话（含消息）。"""
    return jsonify(_require_session(session_id))


@bp.patch("/v1/xijian/sessions/<session_id>")
def patch_session(session_id: str):
    """Rename a session or move it to another character / world. / 改标题或换角色、世界。"""
    payload = _require_object_body()
    patch: dict = {}
    if "title" in payload:
        title = payload["title"]
        if not isinstance(title, str) or not title.strip():
            raise ApiError(
                400,
                "`title` must be a non-empty string",
                "invalid_request_error",
                code="invalid_title",
                param="title",
            )
        patch["title"] = title.strip()
    for key in ("character_id", "world_id"):
        if key in payload:
            value = payload[key]
            if value is not None and not isinstance(value, str):
                raise ApiError(
                    400,
                    f"`{key}` must be a string or null",
                    "invalid_request_error",
                    code=f"invalid_{key}",
                    param=key,
                )
            patch[key] = value
    if not patch:
        raise ApiError(
            400,
            "No updatable fields supplied",
            "invalid_request_error",
            code="empty_patch",
            param="body",
        )
    record = sessions_stub.update(session_id, patch)
    if record is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    return jsonify(record)


@bp.post("/v1/xijian/sessions/<session_id>/messages")
def append_message(session_id: str):
    """Append one message; the ``xijian`` block is stored verbatim. / 追加一条消息，``xijian`` 块原样保存。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(
            400,
            "Request body must be a JSON object",
            "invalid_request_error",
            code="invalid_request_body",
            param="body",
        )
    if "content" not in payload:
        raise ApiError(400, "`content` is required", "invalid_request_error", code="missing_content", param="content")
    if not isinstance(payload["content"], str):
        raise ApiError(
            400,
            "`content` must be a string",
            "invalid_request_error",
            code="invalid_content",
            param="content",
        )
    if "role" in payload and not isinstance(payload["role"], str):
        raise ApiError(
            400,
            "`role` must be a string",
            "invalid_request_error",
            code="invalid_role",
            param="role",
        )
    if "xijian" in payload and payload["xijian"] is not None and not isinstance(payload["xijian"], dict):
        raise ApiError(
            400,
            "`xijian` must be a JSON object",
            "invalid_request_error",
            code="invalid_xijian",
            param="xijian",
        )
    message = sessions_stub.append_message(session_id, payload)
    if message is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    return jsonify(message), 201


@bp.get("/v1/xijian/sessions/<session_id>/messages")
def list_messages(session_id: str):
    """List a session's messages. / 列出会话的消息。"""
    messages = sessions_stub.list_messages(session_id)
    if messages is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    return jsonify(
        {
            "object": "list",
            "data": messages,
            "has_more": False,
            "first_id": messages[0]["id"] if messages else None,
            "last_id": messages[-1]["id"] if messages else None,
        }
    )


@bp.delete("/v1/xijian/sessions/<session_id>/messages/<message_id>")
def delete_message(session_id: str, message_id: str):
    """Delete one message from a session. / 删除会话中的一条消息。"""
    removed = sessions_stub.delete_message(session_id, message_id)
    if removed is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    if not removed:
        raise ApiError(404, "message not found", "not_found_error", code="message_not_found")
    return ("", 204)


@bp.get("/v1/xijian/sessions/<session_id>/export")
def export_session(session_id: str):
    """Export a session as Markdown. / 将会话导出为 Markdown。"""
    markdown = sessions_stub.export_markdown(session_id)
    if markdown is None:
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    response = Response(markdown, mimetype=EXPORT_MIMETYPE)
    response.headers["Content-Disposition"] = f'attachment; filename="{session_id}.md"'
    return response


@bp.post("/v1/xijian/sessions/import")
def import_sessions():
    """Import locally cached conversations (one-shot migration). / 导入本地缓存会话（一次性迁移）。"""
    payload = _require_object_body()
    items = payload.get("sessions")
    if not isinstance(items, list):
        raise ApiError(
            400,
            "`sessions` must be a list",
            "invalid_request_error",
            code="invalid_sessions",
            param="sessions",
        )
    if len(items) > sessions_stub.MAX_IMPORT_SESSIONS:
        raise ApiError(
            400,
            f"At most {sessions_stub.MAX_IMPORT_SESSIONS} sessions per import",
            "invalid_request_error",
            code="too_many_sessions",
            param="sessions",
        )
    return jsonify(sessions_stub.import_sessions(items)), 201


@bp.delete("/v1/xijian/sessions/<session_id>")
def delete_session(session_id: str):
    """Delete a session and its messages. / 删除会话及其消息。"""
    if not sessions_stub.delete(session_id):
        raise ApiError(404, "session not found", "not_found_error", code="session_not_found")
    return ("", 204)


__all__ = ["bp"]
