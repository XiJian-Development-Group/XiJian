"""Stub session service — session records and their message lists.

存根会话服务 — 会话记录及其消息列表。

Records live in the ``sessions`` DictDB bucket (table ``store_sessions``),
keyed by ``sess_<12 hex>``.  Shape:

记录存放于 ``sessions`` DictDB 桶（表 ``store_sessions``），以
``sess_<12 hex>`` 为键。形状：

.. code-block:: python

    {
        "id": "sess_<12 hex>",
        "object": "session",
        "title": str,
        "character_id": str | None,
        "world_id": str | None,
        "messages": [
            {
                "id": "msg_<12 hex>",
                "object": "session.message",
                "session_id": str,
                "role": str,
                "content": str,
                "created_at": int,
                "xijian": {...} | absent,
            },
        ],
        "created_at": int,
        "updated_at": int,
    }

``DictDB`` hands back the cached dict itself, so every mutation is followed by
an explicit ``state.sessions[key] = record`` re-assignment; without it the
change never reaches SQLite.

``DictDB`` 返回的是缓存中的同一个 dict，因此每次修改后都要显式
``state.sessions[key] = record`` 重新赋值；少了这一步改动不会落盘。
"""

from __future__ import annotations

import datetime as _dt

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_message_id, gen_session_id
from xijian_api.utils.time import now_ts

#: Maximum number of sessions accepted in one import call.  The WebUI migration
#: sends the whole local history in one request; anything beyond this is a
#: caller bug or an abusive payload, not a real history.
#: 单次 import 接受的最大会话数。WebUI 迁移会一次性发送全部本地历史；超过这个
#: 数量说明调用方有 bug 或载荷异常，不是真实历史。
MAX_IMPORT_SESSIONS = 500

#: Fields ``PATCH /sessions/<id>`` may change.
#: ``PATCH /sessions/<id>`` 允许修改的字段。
UPDATABLE_FIELDS: tuple[str, ...] = ("title", "character_id", "world_id")

#: Role labels used by the Markdown export.
#: Markdown 导出使用的角色名。
_ROLE_LABELS = {
    "user": "用户",
    "assistant": "助手",
    "system": "系统",
    "tool": "工具",
}


def _format_ts(timestamp) -> str:
    """Render a unix timestamp as ``YYYY-MM-DD HH:MM:SS`` local time.

    将 Unix 时间戳渲染为本地时间 ``YYYY-MM-DD HH:MM:SS``。
    """
    try:
        value = int(timestamp)
    except (TypeError, ValueError):
        value = now_ts()
    return _dt.datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")


def _build_message(session_id: str, payload: dict, created_at: int | None = None) -> dict:
    """Build one message record from a request payload.

    从请求负载构建一条消息记录。
    """
    message = {
        "id": gen_message_id(),
        "object": "session.message",
        "session_id": session_id,
        "role": payload.get("role") or "user",
        "content": payload.get("content", ""),
        "created_at": created_at if isinstance(created_at, int) else now_ts(),
    }
    xijian = payload.get("xijian")
    if isinstance(xijian, dict):
        message["xijian"] = xijian
    attachments = payload.get("attachments")
    if isinstance(attachments, list):
        cleaned = [item for item in attachments if isinstance(item, dict)]
        if cleaned:
            message["attachments"] = cleaned
    return message


def find_by_character(character_id: str | None) -> dict | None:
    """Return the single session belonging to ``character_id``, if any.

    一个角色只有一个会话：返回该角色已有的会话（按更新时间取最近一条）。
    """
    if not character_id:
        return None
    matches = [
        item for item in state.sessions.values()
        if item.get("character_id") == character_id
    ]
    if not matches:
        return None
    return max(matches, key=lambda item: float(item.get("updated_at") or 0))


def create(payload: dict | None = None) -> dict:
    """Create a new session record.

    创建新的会话记录。角色已有一个会话时直接复用它，保证一个角色只对应一个会话。
    """
    data = payload or {}
    existing = find_by_character(data.get("character_id"))
    if existing is not None:
        return existing
    session_id = gen_session_id()
    record = {
        "id": session_id,
        "object": "session",
        "title": data.get("title") or "新会话",
        "character_id": data.get("character_id"),
        "world_id": data.get("world_id"),
        "messages": [],
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    state.sessions[session_id] = record
    return record


def get(session_id: str) -> dict | None:
    """Return a session record or ``None``.

    返回会话记录或 ``None``。
    """
    return state.sessions.get(session_id)


def list_all(character_id: str | None = None, world_id: str | None = None) -> list[dict]:
    """List session records, optionally filtered by character / world.

    Records come back most-recently-updated first.  ``paginate`` re-orders the
    page by id for cursor stability, so callers that want recency order sort by
    ``updated_at`` on their side.

    列出会话记录，可按角色 / 世界过滤。记录按最近更新在前返回。
    ``paginate`` 为了游标稳定性会按 id 重排，需要按最近更新排序的调用方请自行按
    ``updated_at`` 排序。
    """
    records = list(state.sessions.values())
    if character_id is not None:
        records = [record for record in records if record.get("character_id") == character_id]
    if world_id is not None:
        records = [record for record in records if record.get("world_id") == world_id]
    records.sort(key=lambda record: record.get("updated_at") or 0, reverse=True)
    return records


def update(session_id: str, patch: dict) -> dict | None:
    """Apply ``patch`` (title / character_id / world_id) to a session.

    将会话的 ``patch``（标题 / 角色 / 世界）应用上去。
    """
    record = state.sessions.get(session_id)
    if record is None:
        return None
    for key in UPDATABLE_FIELDS:
        if key in patch:
            record[key] = patch[key]
    record["updated_at"] = now_ts()
    state.sessions[session_id] = record
    return record


def append_message(session_id: str, payload: dict) -> dict | None:
    """Append a message to a session. Returns the message record.

    将会话追加一条消息。返回消息记录。
    """
    record = state.sessions.get(session_id)
    if record is None:
        return None
    message = _build_message(session_id, payload)
    record.setdefault("messages", []).append(message)
    record["updated_at"] = now_ts()
    state.sessions[session_id] = record
    return message


def list_messages(session_id: str) -> list[dict] | None:
    """List all messages in a session.

    列出会话中的所有消息。
    """
    record = state.sessions.get(session_id)
    if record is None:
        return None
    return list(record.get("messages", []))


def delete_message(session_id: str, message_id: str) -> bool | None:
    """Delete one message from a session.

    Returns ``None`` when the session is missing, ``False`` when the message is
    missing, ``True`` when it was removed.

    删除会话中的一条消息。会话不存在返回 ``None``，消息不存在返回 ``False``，
    删除成功返回 ``True``。
    """
    record = state.sessions.get(session_id)
    if record is None:
        return None
    messages = record.get("messages", [])
    for index, message in enumerate(messages):
        if message.get("id") == message_id:
            del messages[index]
            record["updated_at"] = now_ts()
            state.sessions[session_id] = record
            return True
    return False


def delete(session_id: str) -> bool:
    """Delete a session. Returns True if it existed.

    删除会话。存在则返回 True。
    """
    return state.sessions.pop(session_id, None) is not None


def export_markdown(session_id: str) -> str | None:
    """Render a session as Markdown for backup / sharing.

    将会话渲染为 Markdown，用于备份 / 分享。
    """
    record = state.sessions.get(session_id)
    if record is None:
        return None
    lines = [f"# {record.get('title') or '新会话'}", ""]
    lines.append(f"- 会话 ID：{record.get('id', session_id)}")
    if record.get("character_id"):
        lines.append(f"- 角色：{record['character_id']}")
    if record.get("world_id"):
        lines.append(f"- 世界：{record['world_id']}")
    lines.append(f"- 创建时间：{_format_ts(record.get('created_at'))}")
    lines.append(f"- 消息条数：{len(record.get('messages', []))}")
    lines.append("")
    for message in record.get("messages", []):
        role = _ROLE_LABELS.get(message.get("role"), message.get("role") or "消息")
        lines.append(f"## {role} · {_format_ts(message.get('created_at'))}")
        lines.append("")
        lines.append(message.get("content") or "")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def import_sessions(items: list) -> dict:
    """Create sessions from a migration payload.

    Each entry is shaped like a session record minus the server-side ids; the
    ``messages`` list keeps its order and per-message ``created_at`` when the
    caller supplies one.  Non-dict entries (and messages without a string
    ``content``) are counted in ``skipped`` instead of aborting the whole
    import, because a single malformed record must not cost the user the rest of
    their history.

    从迁移负载创建会话。每个条目的形状类似会话记录（去掉服务端 id）；
    ``messages`` 保持原有顺序，调用方给了 ``created_at`` 就沿用。非 dict 条目
    （以及缺少字符串 ``content`` 的消息）计入 ``skipped`` 而不是中断整次导入，
    因为一条坏记录不该让用户丢掉其余历史。
    """
    created: list[dict] = []
    skipped = 0
    for item in items:
        if not isinstance(item, dict):
            skipped += 1
            continue
        record = create(
            {
                "title": item.get("title"),
                "character_id": item.get("character_id"),
                "world_id": item.get("world_id"),
            }
        )
        created_at = item.get("created_at")
        if isinstance(created_at, int):
            record["created_at"] = created_at
        messages = item.get("messages")
        if isinstance(messages, list):
            for raw in messages:
                if not isinstance(raw, dict) or not isinstance(raw.get("content"), str):
                    skipped += 1
                    continue
                payload = {"role": raw.get("role"), "content": raw["content"]}
                if isinstance(raw.get("xijian"), dict):
                    payload["xijian"] = raw["xijian"]
                record["messages"].append(_build_message(record["id"], payload, raw.get("created_at")))
        record["updated_at"] = now_ts()
        state.sessions[record["id"]] = record
        created.append(record)
    return {
        "object": "list",
        "data": created,
        "count": len(created),
        "skipped": skipped,
    }


__all__ = [
    "MAX_IMPORT_SESSIONS",
    "UPDATABLE_FIELDS",
    "append_message",
    "create",
    "delete",
    "delete_message",
    "export_markdown",
    "get",
    "import_sessions",
    "list_all",
    "list_messages",
    "update",
]
