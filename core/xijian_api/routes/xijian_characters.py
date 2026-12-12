"""``/v1/xijian/characters/*`` 路由。

在现有角色 CRUD 之上叠加的 A3.2 状态端点。
保留旧的 ``GET/POST /<id>/state`` 端点以向后兼容 —
它们暴露 v1 字段（``affection`` / ``mood`` / ``recent_memory_summary``），
现在也呈现 A3.2 数字字段（``hunger`` / ``thirst`` / ``health`` / ``mood`` /
``status`` / ``can_dialogue`` / ``active_behavior``）。

新增 A3.2 端点：

* ``GET  /<id>/state/config``        — 读取衰减 / 阈值 / 绑定配置
* ``PATCH /<id>/state/config``       — 更新衰减速率、阈值、绑定
* ``GET  /<id>/state/log``           — 读取只追加的变更日志
* ``POST /<id>/state/tick``          — 手动触发一次 tick（仅限开发）
* ``POST /<id>/state/recover``       — 管理员强制从 Critical 恢复
* ``POST /<id>/state/recovering``    — 事件驱动的 Sick → Recovering
* ``PUT  /<id>/state/modifier``      — 设置运行时时间 / 活动 / 世界修正器
* ``DELETE /<id>/state/modifier``    — 清除运行时修正器
"""

from __future__ import annotations

import os

from flask import Blueprint, jsonify, request

from xijian_api.errors import ApiError
from xijian_api.pagination import paginate
from xijian_api.stubs import character_motion_select as motion_select_stub
from xijian_api.stubs import character_state as cs_stub
from xijian_api.stubs import characters as chars_stub
from xijian_api.stubs import dialogue_style as ds_stub
from xijian_api.stubs import interactions as inter_stub
from xijian_api.stubs import safety as prot_stub


bp = Blueprint("xijian_characters", __name__)


def _character_error(exc: chars_stub.CharacterError) -> ApiError:
    """Translate a stub-level :class:`CharacterError` into an ApiError.

    ``code`` / ``param`` travel verbatim so clients can branch on the
    stable identifiers (e.g. ``world_not_found``).
    把存根层的 :class:`CharacterError` 转成 ApiError；
    ``code`` / ``param`` 原样透传，客户端可据稳定标识分支（如
    ``world_not_found``）。
    """
    return ApiError(400, str(exc), "invalid_request_error",
                    code=exc.code, param=exc.param)


@bp.post("/v1/xijian/characters")
def create_character():
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.create(payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    return jsonify(record), 201


@bp.get("/v1/xijian/characters")
def list_characters():
    return jsonify(paginate(chars_stub.list_all()).to_dict())


@bp.get("/v1/xijian/characters/<character_id>")
def get_character(character_id: str):
    record = chars_stub.get(character_id)
    if record is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>")
def patch_character(character_id: str):
    try:
        record = chars_stub.update(character_id, request.get_json(silent=True) or {})
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    if record is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify(record)


@bp.delete("/v1/xijian/characters/<character_id>")
def delete_character(character_id: str):
    if not chars_stub.delete(character_id):
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return ("", 204)


@bp.post("/v1/xijian/characters/<character_id>/load")
def load_character(character_id: str):
    record = chars_stub.set_loaded(character_id, True)
    if record is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify(record)


@bp.post("/v1/xijian/characters/<character_id>/unload")
def unload_character(character_id: str):
    record = chars_stub.set_loaded(character_id, False)
    if record is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify(record)


@bp.post("/v1/xijian/characters/<character_id>/interact")
def interact(character_id: str):
    character = chars_stub.get(character_id)
    if character is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    payload = request.get_json(silent=True) or {}
    interaction_id = payload.get("interaction_id", "")
    if not interaction_id:
        raise ApiError(400, "`interaction_id` is required", "invalid_request_error", code="missing_interaction_id", param="interaction_id")
    nsfw_allowed = bool(payload.get("nsfw_allowed", False))
    result = inter_stub.trigger(
        interaction_id,
        character_id=character_id,
        context=payload.get("context"),
        nsfw_allowed=nsfw_allowed,
    )
    return jsonify(result)


# ---------------------------------------------------------------------------
# A3.1 角色资源（模型 / 动作 / 语音 / 笔迹）— US-A3.1-01 / US-A3.1-03
# ---------------------------------------------------------------------------
#
# 存根层（``stubs/characters.py``）早就有完整 CRUD，但一直没有 HTTP 路由，
# 客户端无法给角色绑定多套 3D 模型或切换版本。这里把四个资源表接出来。


def _require_character(character_id: str) -> dict:
    record = chars_stub.get(character_id)
    if record is None:
        raise ApiError(404, "character not found", "not_found_error",
                       code="character_not_found")
    return record


def _resource_list(character_id: str, kind: str) -> list[dict]:
    fn = {
        "models": chars_stub.list_models,
        "motions": chars_stub.list_motions,
        "voices": chars_stub.list_voices,
        "handwritings": chars_stub.list_handwritings,
    }[kind]
    return fn(character_id)


@bp.get("/v1/xijian/characters/<character_id>/models")
def list_character_models(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list", "data": chars_stub.list_models(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/models")
def create_character_model(character_id: str):
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.create_model(character_id, payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    except ValueError as exc:
        raise ApiError(400, str(exc), "invalid_request_error",
                       code="invalid_model_kind") from exc
    return jsonify(record), 201


@bp.get("/v1/xijian/characters/<character_id>/models/<model_id>")
def get_character_model(character_id: str, model_id: str):
    record = chars_stub.get_model(character_id, model_id)
    if record is None:
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>/models/<model_id>")
def patch_character_model(character_id: str, model_id: str):
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.update_model(character_id, model_id, payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    except ValueError as exc:
        raise ApiError(400, str(exc), "invalid_request_error",
                       code="invalid_model_kind") from exc
    if record is None:
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return jsonify(record)


@bp.get("/v1/xijian/characters/<character_id>/models/<model_id>/probe")
def probe_character_model_file(character_id: str, model_id: str):
    """§5.5 model file probe: exists / size / extension.

    §5.5 模型文件探测：是否存在、大小、扩展名。
    """
    info = chars_stub.probe_model_file(character_id, model_id)
    if info is None:
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return jsonify(info)


@bp.get("/v1/xijian/characters/<character_id>/models/<model_id>/expressions")
def get_character_model_expressions(character_id: str, model_id: str):
    """§5.5 expression mapping check: business emotion → VRM expression.

    §5.5 表情映射检查：业务情绪 → VRM expression，附未映射项。
    """
    result = chars_stub.resolve_expressions(character_id, model_id)
    if result is None:
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return jsonify(result)


@bp.delete("/v1/xijian/characters/<character_id>/models/<model_id>")
def delete_character_model(character_id: str, model_id: str):
    if not chars_stub.delete_model(character_id, model_id):
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return ("", 204)


@bp.post("/v1/xijian/characters/<character_id>/models/<model_id>/activate")
def activate_character_model(character_id: str, model_id: str):
    record = chars_stub.set_active_model(character_id, model_id)
    if record is None:
        raise ApiError(404, "model not found", "not_found_error",
                       code="model_not_found")
    return jsonify(record)


@bp.get("/v1/xijian/characters/<character_id>/motions")
def list_character_motions(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list", "data": chars_stub.list_motions(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/motions")
def create_character_motion(character_id: str):
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.create_motion(character_id, payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    return jsonify(record), 201


@bp.post("/v1/xijian/characters/<character_id>/motions/select")
def select_character_motion(character_id: str):
    """Pick a motion for the WebUI stage or a behaviour binding.

    为 WebUI 舞台或状态行为绑定挑选一条动作记录。请求体可带
    ``emotion`` / ``tags`` / ``behavior``；没有匹配时返回 ``data: null``，
    调用方据此退回本地规则或只改表情。
    """
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    emotion = payload.get("emotion")
    behavior = payload.get("behavior")
    tags = payload.get("tags")
    if emotion is not None and not isinstance(emotion, str):
        raise ApiError(400, "`emotion` must be a string", "invalid_request_error",
                       code="invalid_emotion", param="emotion")
    if behavior is not None and not isinstance(behavior, str):
        raise ApiError(400, "`behavior` must be a string", "invalid_request_error",
                       code="invalid_behavior", param="behavior")
    if tags is not None and (
        not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags)
    ):
        raise ApiError(400, "`tags` must be a list of strings", "invalid_request_error",
                       code="invalid_tags", param="tags")
    record = motion_select_stub.select_motion(
        character_id,
        emotion=emotion or None,
        tags=tags or None,
        behavior=behavior or None,
    )
    return jsonify({"object": "character.motion", "data": record})


@bp.get("/v1/xijian/characters/<character_id>/motions/<motion_id>")
def get_character_motion(character_id: str, motion_id: str):
    record = chars_stub.get_motion(character_id, motion_id)
    if record is None:
        raise ApiError(404, "motion not found", "not_found_error",
                       code="motion_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>/motions/<motion_id>")
def patch_character_motion(character_id: str, motion_id: str):
    try:
        record = chars_stub.update_motion(
            character_id, motion_id, request.get_json(silent=True) or {}
        )
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    if record is None:
        raise ApiError(404, "motion not found", "not_found_error",
                       code="motion_not_found")
    return jsonify(record)


@bp.delete("/v1/xijian/characters/<character_id>/motions/<motion_id>")
def delete_character_motion(character_id: str, motion_id: str):
    if not chars_stub.delete_motion(character_id, motion_id):
        raise ApiError(404, "motion not found", "not_found_error",
                       code="motion_not_found")
    return ("", 204)


@bp.get("/v1/xijian/characters/<character_id>/voices")
def list_character_voices(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list", "data": chars_stub.list_voices(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/voices")
def create_character_voice(character_id: str):
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.create_voice(character_id, payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    return jsonify(record), 201


@bp.get("/v1/xijian/characters/<character_id>/voices/<voice_id>")
def get_character_voice(character_id: str, voice_id: str):
    record = chars_stub.get_voice(character_id, voice_id)
    if record is None:
        raise ApiError(404, "voice not found", "not_found_error",
                       code="voice_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>/voices/<voice_id>")
def patch_character_voice(character_id: str, voice_id: str):
    try:
        record = chars_stub.update_voice(
            character_id, voice_id, request.get_json(silent=True) or {}
        )
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    if record is None:
        raise ApiError(404, "voice not found", "not_found_error",
                       code="voice_not_found")
    return jsonify(record)


@bp.delete("/v1/xijian/characters/<character_id>/voices/<voice_id>")
def delete_character_voice(character_id: str, voice_id: str):
    if not chars_stub.delete_voice(character_id, voice_id):
        raise ApiError(404, "voice not found", "not_found_error",
                       code="voice_not_found")
    return ("", 204)


@bp.get("/v1/xijian/characters/<character_id>/handwritings")
def list_character_handwritings(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list",
                    "data": chars_stub.list_handwritings(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/handwritings")
def create_character_handwriting(character_id: str):
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    try:
        record = chars_stub.create_handwriting(character_id, payload)
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    return jsonify(record), 201


@bp.get("/v1/xijian/characters/<character_id>/handwritings/<handwriting_id>")
def get_character_handwriting(character_id: str, handwriting_id: str):
    record = chars_stub.get_handwriting(character_id, handwriting_id)
    if record is None:
        raise ApiError(404, "handwriting not found", "not_found_error",
                       code="handwriting_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>/handwritings/<handwriting_id>")
def patch_character_handwriting(character_id: str, handwriting_id: str):
    """§5.7 handwriting get/patch: fields writable, ``status`` stays disabled.

    §5.7 笔迹 get/patch：字段可写，``status`` 固定 disabled。
    """
    try:
        record = chars_stub.update_handwriting(
            character_id, handwriting_id, request.get_json(silent=True) or {}
        )
    except chars_stub.CharacterError as exc:
        raise _character_error(exc) from exc
    if record is None:
        raise ApiError(404, "handwriting not found", "not_found_error",
                       code="handwriting_not_found")
    return jsonify(record)


# ---- character_styles / character_asset_cache（设计 §5.5 接出薄路由）----

@bp.get("/v1/xijian/characters/<character_id>/styles")
def list_character_styles(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list", "data": chars_stub.list_styles(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/styles")
def create_character_style(character_id: str):
    _require_character(character_id)
    record = chars_stub.create_style(
        character_id, request.get_json(silent=True) or {}
    )
    return jsonify(record), 201


@bp.get("/v1/xijian/characters/<character_id>/styles/<style_id>")
def get_character_style(character_id: str, style_id: str):
    record = chars_stub.get_style(character_id, style_id)
    if record is None:
        raise ApiError(404, "style not found", "not_found_error",
                       code="style_not_found")
    return jsonify(record)


@bp.patch("/v1/xijian/characters/<character_id>/styles/<style_id>")
def patch_character_style(character_id: str, style_id: str):
    record = chars_stub.update_style(
        character_id, style_id, request.get_json(silent=True) or {}
    )
    if record is None:
        raise ApiError(404, "style not found", "not_found_error",
                       code="style_not_found")
    return jsonify(record)


@bp.delete("/v1/xijian/characters/<character_id>/styles/<style_id>")
def delete_character_style(character_id: str, style_id: str):
    if not chars_stub.delete_style(character_id, style_id):
        raise ApiError(404, "style not found", "not_found_error",
                       code="style_not_found")
    return ("", 204)


@bp.get("/v1/xijian/characters/<character_id>/asset-cache")
def list_character_asset_cache(character_id: str):
    _require_character(character_id)
    return jsonify({"object": "list",
                    "data": chars_stub.list_asset_cache(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/asset-cache")
def create_character_asset_cache_entry(character_id: str):
    """Upsert one cache entry from the ``asset_key`` in the body.

    按 body 里的 ``asset_key`` 写入（或覆盖）一条缓存资产。
    """
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    asset_key = payload.get("asset_key")
    if not isinstance(asset_key, str) or not asset_key.strip():
        raise ApiError(400, "`asset_key` is required", "invalid_request_error",
                       code="missing_asset_key", param="asset_key")
    record = chars_stub.set_asset_cache(character_id, asset_key.strip(), payload)
    return jsonify(record), 201


@bp.get("/v1/xijian/characters/<character_id>/asset-cache/<asset_key>")
def get_character_asset_cache_entry(character_id: str, asset_key: str):
    record = chars_stub.get_asset_cache(character_id, asset_key)
    if record is None:
        raise ApiError(404, "asset not found", "not_found_error",
                       code="asset_not_found")
    return jsonify(record)


@bp.put("/v1/xijian/characters/<character_id>/asset-cache/<asset_key>")
def put_character_asset_cache_entry(character_id: str, asset_key: str):
    _require_character(character_id)
    record = chars_stub.set_asset_cache(
        character_id, asset_key, request.get_json(silent=True) or {}
    )
    return jsonify(record)


@bp.delete("/v1/xijian/characters/<character_id>/asset-cache/<asset_key>")
def delete_character_asset_cache_entry(character_id: str, asset_key: str):
    if not chars_stub.delete_asset_cache(character_id, asset_key):
        raise ApiError(404, "asset not found", "not_found_error",
                       code="asset_not_found")
    return ("", 204)


@bp.delete("/v1/xijian/characters/<character_id>/asset-cache")
def clear_character_asset_cache(character_id: str):
    _require_character(character_id)
    return jsonify({"deleted": chars_stub.clear_asset_cache(character_id)})


@bp.get("/v1/xijian/characters/<character_id>/generation-references")
def get_character_generation_references(character_id: str):
    """A3.1 跨模态一致性参考（姿势图 / 动作片段 / 声音样本 / 贴图）。"""
    _require_character(character_id)
    return jsonify(chars_stub.get_generation_references(character_id))


@bp.get("/v1/xijian/characters/<character_id>/state")
def get_character_state(character_id: str):
    record = chars_stub.get_state(character_id)
    if record is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify(record)


@bp.post("/v1/xijian/characters/<character_id>/state")
def update_character_state(character_id: str):
    payload = request.get_json(silent=True) or {}
    record, error_key = chars_stub.update_state(
        character_id, payload, protection_enabled=prot_stub.is_enabled()
    )
    if error_key == "not_found":
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    if error_key == "protection_disabled":
        raise ApiError(403, "protection system is disabled", "protection_error", code="protection_disabled")
    return jsonify(record)


# ---------------------------------------------------------------------------
# A3.2 — 状态配置
# ---------------------------------------------------------------------------


@bp.get("/v1/xijian/characters/<character_id>/state/config")
def get_character_state_config(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    cfg = cs_stub.get_or_init_config(character_id)
    return jsonify(cfg)


@bp.patch("/v1/xijian/characters/<character_id>/state/config")
def patch_character_state_config(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    if not prot_stub.is_enabled():
        raise ApiError(403, "protection system is disabled", "protection_error", code="protection_disabled")
    payload = request.get_json(silent=True) or {}
    cfg = cs_stub.get_or_init_config(character_id)
    # 白名单我们接受的键。``behavior_bindings`` 是
    # 整体替换的嵌套字典 — 部分深层合并会隐藏拼写错误，
    # 并静默漏掉某次绑定更新。
    for key in ("decay_per_hour", "thresholds", "recovery_thresholds", "transition_dwell_seconds"):
        if key in payload and isinstance(payload[key], dict):
            cfg[key] = dict(payload[key])
    if "behavior_bindings" in payload and isinstance(payload["behavior_bindings"], dict):
        # 按绑定名合并，使调用方可只更新一个绑定
        # 而无需重发整张表。
        merged = dict(cfg.get("behavior_bindings") or {})
        for name, value in payload["behavior_bindings"].items():
            if isinstance(value, dict):
                merged[name] = {**merged.get(name, {}), **value}
        cfg["behavior_bindings"] = merged
    return jsonify(cfg)


# ---------------------------------------------------------------------------
# A3.2 — 日志
# ---------------------------------------------------------------------------


@bp.get("/v1/xijian/characters/<character_id>/state/log")
def get_character_state_log(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    try:
        limit = int(request.args.get("limit", 50))
    except ValueError as exc:
        raise ApiError(400, "limit must be an integer", "invalid_request_error", code="bad_limit") from exc
    if limit < 1 or limit > 500:
        raise ApiError(400, "limit must be in [1, 500]", "invalid_request_error", code="bad_limit")
    return jsonify({"entries": cs_stub.list_log(character_id, limit=limit)})


# ---------------------------------------------------------------------------
# A3.2 — tick + 恢复 + 修正器
# ---------------------------------------------------------------------------


@bp.post("/v1/xijian/characters/<character_id>/state/tick")
def tick_character_state(character_id: str):
    if os.environ.get("XIJIAN_DEV") != "1":
        raise ApiError(404, "not found", "not_found_error", code="route_not_found")
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    payload = request.get_json(silent=True) or {}
    if "field" in payload and "value" in payload:
        # 开发钩子：应用单个字段变更，便于为
        # 手工 UI 测试播种特定值。
        try:
            value = float(payload["value"])
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "value must be numeric", "invalid_request_error", code="bad_value") from exc
        record = cs_stub.apply_field_change(
            character_id, payload["field"], value, reason="manual"
        )
        return jsonify({"applied": record})
    return jsonify({"tick": cs_stub.tick_character(character_id)})


@bp.post("/v1/xijian/characters/<character_id>/state/recover")
def recover_character(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    payload = request.get_json(silent=True) or {}
    record = cs_stub.force_recover(
        character_id,
        reason=payload.get("reason", "admin_recover"),
        ref_id=payload.get("ref_id"),
    )
    return jsonify(record)


@bp.post("/v1/xijian/characters/<character_id>/state/recovering")
def enter_recovering(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    payload = request.get_json(silent=True) or {}
    record = cs_stub.enter_recovering(
        character_id,
        reason=payload.get("reason", "world_recover"),
        ref_id=payload.get("ref_id"),
    )
    return jsonify(record)


@bp.put("/v1/xijian/characters/<character_id>/state/modifier")
def put_character_state_modifier(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    payload = request.get_json(silent=True) or {}
    modifiers = cs_stub.set_modifier(character_id, payload)
    return jsonify({"modifiers": modifiers})


@bp.delete("/v1/xijian/characters/<character_id>/state/modifier")
def delete_character_state_modifier(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    keys_param = request.args.get("keys", "")
    keys = tuple(k.strip() for k in keys_param.split(",") if k.strip())
    modifiers = cs_stub.clear_modifier(character_id, *keys)
    return jsonify({"modifiers": modifiers})


# ---------------------------------------------------------------------------
# A3.2 — 活跃行为（供 UI 挑选动作 / 台词使用）
# ---------------------------------------------------------------------------


@bp.get("/v1/xijian/characters/<character_id>/state/behavior")
def get_character_state_behavior(character_id: str):
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    return jsonify({"behavior": cs_stub.get_active_behavior(character_id)})


# ---------------------------------------------------------------------------
# §5.4 — 对话风格参考（style_doc / 词表 / 样例 / review 门禁 / 生成）
# ---------------------------------------------------------------------------
#
# 存根层在 ``stubs/dialogue_style.py``。这里只做 HTTP 与错误码翻译；
# 校验失败由存根抛 ``DialogueStyleError``，``code`` / ``param`` / ``status``
# 原样透传，客户端据此分支。

def _dialogue_style_error(exc: "ds_stub.DialogueStyleError") -> ApiError:
    status = int(getattr(exc, "status", 400) or 400)
    if status == 404:
        type_ = "not_found_error"
    elif status == 409:
        type_ = "conflict_error"
    elif status == 503:
        type_ = "backend_unavailable"
    else:
        type_ = "invalid_request_error"
    return ApiError(status, str(exc), type_, code=exc.code, param=exc.param)


@bp.get("/v1/xijian/characters/<character_id>/dialogue-style")
def get_character_dialogue_style(character_id: str):
    _require_character(character_id)
    profile = ds_stub.get_profile(character_id)
    if profile is None:
        profile = ds_stub.blank_profile(character_id)
    return jsonify(profile)


@bp.put("/v1/xijian/characters/<character_id>/dialogue-style")
def put_character_dialogue_style(character_id: str):
    _require_character(character_id)
    try:
        record = ds_stub.upsert_profile(
            character_id, request.get_json(silent=True) or {}
        )
    except ds_stub.DialogueStyleError as exc:
        raise _dialogue_style_error(exc) from exc
    return jsonify(record)


@bp.post("/v1/xijian/characters/<character_id>/dialogue-style/samples")
def create_character_dialogue_sample(character_id: str):
    _require_character(character_id)
    try:
        sample = ds_stub.add_sample(
            character_id, request.get_json(silent=True) or {}
        )
    except ds_stub.DialogueStyleError as exc:
        raise _dialogue_style_error(exc) from exc
    return jsonify(sample), 201


@bp.patch("/v1/xijian/characters/<character_id>/dialogue-style/samples/<sample_id>")
def patch_character_dialogue_sample(character_id: str, sample_id: str):
    _require_character(character_id)
    try:
        sample = ds_stub.update_sample(
            character_id, sample_id, request.get_json(silent=True) or {}
        )
    except ds_stub.DialogueStyleError as exc:
        raise _dialogue_style_error(exc) from exc
    if sample is None:
        raise ApiError(404, "sample not found", "not_found_error",
                       code="sample_not_found", param="sample_id")
    return jsonify(sample)


@bp.delete("/v1/xijian/characters/<character_id>/dialogue-style/samples/<sample_id>")
def delete_character_dialogue_sample(character_id: str, sample_id: str):
    _require_character(character_id)
    try:
        deleted = ds_stub.delete_sample(character_id, sample_id)
    except ds_stub.DialogueStyleError as exc:
        raise _dialogue_style_error(exc) from exc
    if not deleted:
        raise ApiError(404, "sample not found", "not_found_error",
                       code="sample_not_found", param="sample_id")
    return ("", 204)


@bp.post("/v1/xijian/characters/<character_id>/dialogue-style/generate")
def generate_character_dialogue_samples(character_id: str):
    _require_character(character_id)
    payload = request.get_json(silent=True) or {}
    model = payload.get("model")
    if model is not None and not isinstance(model, str):
        raise ApiError(400, "`model` must be a string", "invalid_request_error",
                       code="invalid_model", param="model")
    try:
        samples = ds_stub.generate_samples(character_id, model=model or None)
    except ds_stub.DialogueStyleError as exc:
        raise _dialogue_style_error(exc) from exc
    return jsonify({"object": "list", "data": samples})


__all__ = ["bp"]
