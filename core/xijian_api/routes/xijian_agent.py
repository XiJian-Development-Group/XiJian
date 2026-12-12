"""Agent 与浏览器实时连接相关的路由。

``/v1/xijian/ws-ticket`` 给浏览器换一张短时 WebSocket 票据：浏览器的
WebSocket 不能带 Authorization 头，只能靠子协议传凭据。
``/v1/xijian/agent/*`` 把通知等请求转给本机 Agent。
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from xijian_api import agent_client, auth
from xijian_api.errors import ApiError

bp = Blueprint("xijian_agent", __name__)


@bp.post("/v1/xijian/ws-ticket")
def ws_ticket():
    ticket = auth.issue_ws_ticket()
    return jsonify({"ticket": ticket, "expires_in": 60})


@bp.get("/v1/xijian/agent/status")
def agent_status():
    return jsonify(agent_client.status())


@bp.post("/v1/xijian/agent/notify")
def agent_notify():
    payload = request.get_json(silent=True) or {}
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ApiError(400, "`title` is required", "invalid_request_error",
                       code="missing_title", param="title")
    body = payload.get("body") or ""
    subtitle = payload.get("subtitle")
    delivered = agent_client.notify(
        title.strip(),
        str(body),
        str(subtitle) if subtitle else None,
    )
    return jsonify({"delivered": delivered})
