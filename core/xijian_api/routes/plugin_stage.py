"""Desktop plugin stage tickets / 桌面插件舞台票据.

插件页面在 Hermes Desktop 里渲染，3D 舞台页放在 ``SandboxedFrame`` 的
opaque origin iframe 中，读不到 cookie 与 localStorage。舞台页因此走一次性
票据换只读短令牌的路径：

``POST /v1/xijian/plugin/stage-ticket``
    由插件后端（主 Bearer token）签发，绑定角色与世界。
``POST /v1/xijian/plugin/stage-ticket/exchange``
    舞台页启动时用票据换一张短时只读 token；票据一次性消费。
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from xijian_api import auth
from xijian_api.errors import ApiError
from xijian_api.stubs import characters as chars_stub
from xijian_api.stubs import worlds as worlds_stub

bp = Blueprint("plugin_stage", __name__)


@bp.post("/v1/xijian/plugin/stage-ticket")
def issue_stage_ticket():
    """Issue a one-time stage ticket for one character and world.

    为一个角色和世界签发一次性舞台票据。
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(400, "request body must be a JSON object", "invalid_request_error", code="invalid_body")
    character_id = str(payload.get("character_id") or "").strip()
    world_id = str(payload.get("world_id") or "").strip()
    if not character_id:
        raise ApiError(400, "`character_id` is required", "invalid_request_error", code="missing_character_id")
    if not world_id:
        raise ApiError(400, "`world_id` is required", "invalid_request_error", code="missing_world_id")
    if chars_stub.get(character_id) is None:
        raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
    if worlds_stub.get(world_id) is None:
        raise ApiError(404, "world not found", "not_found_error", code="world_not_found")
    ticket = auth.issue_stage_ticket()
    return jsonify({
        "ticket": ticket,
        "expires_in": 60,
        "character_id": character_id,
        "world_id": world_id,
    })


@bp.post("/v1/xijian/plugin/stage-ticket/exchange")
def exchange_stage_ticket():
    """Exchange a one-time ticket for a short-lived read-only token.

    用一次性票据换短时只读 token。
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(400, "request body must be a JSON object", "invalid_request_error", code="invalid_body")
    ticket = payload.get("ticket")
    token = auth.exchange_stage_ticket(ticket if isinstance(ticket, str) else "")
    if not token:
        raise ApiError(
            401,
            "invalid or expired stage ticket",
            "authentication_error",
            code="invalid_stage_ticket",
        )
    return jsonify({"token": token, "expires_in": int(auth._STAGE_TOKEN_TTL)})


__all__ = ["bp"]
