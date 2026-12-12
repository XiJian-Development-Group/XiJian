"""``/v1/xijian/memory/*`` 路由。"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from xijian_api.errors import ApiError
from xijian_api.pagination import paginate
from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import memory_config as memory_config_stub
from xijian_api.utils.ids import gen_audit_id
from xijian_api.utils.params import parse_float, parse_int


bp = Blueprint("xijian_memory", __name__)


def _flag(name: str) -> bool:
    """Read a query-string boolean flag (``1`` / ``true`` / ``yes``).

    读取查询串里的布尔开关：``1`` / ``true`` / ``yes`` 为真，其余（含缺省）为假。
    与 ``xijian_events`` 的写法保持一致。
    """
    return (request.args.get(name) or "").strip().lower() in {"1", "true", "yes"}


def _api_error(exc: memory_stub.MemoryValidationError) -> ApiError:
    """Translate a stub validation error into an ``ApiError``.

    把存根层的校验错误转成 ``ApiError``，错误码沿用存根给的稳定值。
    """
    return ApiError(400, str(exc), "invalid_request_error", code=exc.code, param=exc.param)


@bp.post("/v1/xijian/memory/entries")
def create_entry():
    payload = request.get_json(silent=True) or {}
    if "content" not in payload:
        raise ApiError(400, "`content` is required", "invalid_request_error", code="missing_content", param="content")
    try:
        record = memory_stub.create(payload)
    except memory_stub.MemoryValidationError as exc:
        raise _api_error(exc) from exc
    return jsonify(record), 201


@bp.get("/v1/xijian/memory/entries")
def list_entries():
    character_id = request.args.get("character_id")
    importance = request.args.get("importance")
    tags = request.args.getlist("tag") or None
    items = memory_stub.list_all(
        character_id=character_id,
        importance=importance,
        tags=tags,
        include_deleted=_flag("include_deleted"),
        include_private=_flag("include_private"),
    )
    return jsonify(paginate(items).to_dict())


@bp.get("/v1/xijian/memory/entries/<entry_id>")
def get_entry(entry_id: str):
    record = memory_stub.get(entry_id)
    if record is None:
        raise ApiError(404, "memory entry not found", "not_found_error", code="memory_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/memory/entries/<entry_id>")
def patch_entry(entry_id: str):
    try:
        record = memory_stub.update(entry_id, request.get_json(silent=True) or {})
    except memory_stub.MemoryValidationError as exc:
        raise _api_error(exc) from exc
    if record is None:
        raise ApiError(404, "memory entry not found", "not_found_error", code="memory_not_found")
    return jsonify(record)


@bp.delete("/v1/xijian/memory/entries/<entry_id>")
def delete_entry(entry_id: str):
    if not memory_stub.delete(entry_id):
        raise ApiError(404, "memory entry not found", "not_found_error", code="memory_not_found")
    return ("", 204)


@bp.post("/v1/xijian/memory/search")
def search_entries():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(400, "request body must be a JSON object", "invalid_request_error", code="invalid_body")
    if "query" not in payload:
        raise ApiError(400, "`query` is required", "invalid_request_error", code="missing_query", param="query")
    hits = memory_stub.search(
        query=payload["query"],
        character_id=payload.get("character_id"),
        top_k=parse_int(payload.get("top_k"), "top_k", 5),
        min_score=parse_float(payload.get("min_score"), "min_score", 0.0),
    )
    return jsonify(
        {
            "object": "list",
            "data": hits,
            "has_more": False,
            "first_id": None,
            "last_id": None,
        }
    )


@bp.post("/v1/xijian/memory/consolidate")
def consolidate():
    payload = request.get_json(silent=True) or {}
    job_id = gen_audit_id()  # reuse generator to get a 12-hex id
    memory_stub.schedule_consolidate(job_id, character_id=payload.get("character_id"))
    return jsonify({"job_id": job_id, "status": "queued"}), 202


@bp.post("/v1/xijian/memory/forget")
def forget():
    payload = request.get_json(silent=True) or {}
    result = memory_stub.forget(
        entry_ids=payload.get("entry_ids"),
        decay=payload.get("decay"),
    )
    return jsonify(result)


# --- 按角色记忆配置（A1.2 §character_memory_config） --------------------


@bp.get("/v1/xijian/memory/config/<character_id>")
def get_config(character_id: str):
    return jsonify(memory_config_stub.get(character_id))


@bp.put("/v1/xijian/memory/config/<character_id>")
def upsert_config(character_id: str):
    payload = request.get_json(silent=True) or {}
    record = memory_config_stub.upsert(character_id, payload)
    return jsonify(record)


@bp.delete("/v1/xijian/memory/config/<character_id>")
def delete_config(character_id: str):
    if not memory_config_stub.delete(character_id):
        # 幂等 — 删除不存在的配置时 :func:`get` 返回默认值，
        # 这里也保持一致。
        return jsonify(memory_config_stub.get(character_id))
    return ("", 204)


__all__ = ["bp"]
