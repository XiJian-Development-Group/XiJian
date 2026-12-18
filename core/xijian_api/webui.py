"""WebUI hosting: static assets, browser sessions, and the page shell.

WebUI 托管：静态资源、浏览器会话与页面外壳。

The Core process serves the WebUI itself so the browser is a first-class
client.  Programmatic clients keep using ``Authorization: Bearer``; the
browser gets an HttpOnly session cookie issued only to loopback requests.

Core 进程自己托管 WebUI，浏览器因此成为一等客户端。程序化客户端继续用
``Authorization: Bearer``；浏览器拿到的是只发给回环请求的 HttpOnly 会话
cookie。

Security model / 安全模型
------------------------

* The server binds ``127.0.0.1`` by default; a session cookie is only
  issued when the request arrives from a loopback address.
* Any process running as the same user can already read the token file
  (mode 600), so a loopback-cookie session does not lower the bar.
* Cookie-authenticated writes require a same-origin ``Origin`` header
  when the browser sends one.

* 服务默认只绑定 ``127.0.0.1``；只有来自回环地址的请求才会被下发会话
  cookie。
* 同一用户的任何进程本来就能读到 token 文件（权限 600），所以回环 cookie
  会话并不会降低门槛。
* 带 cookie 的写请求在浏览器发送 ``Origin`` 时必须同源。
"""

from __future__ import annotations

import os
import secrets
import sys
import threading
import time
from pathlib import Path

from flask import Blueprint, Flask, Response, jsonify, make_response, request, send_from_directory

from xijian_api._version import CORE_VERSION_NORMALIZED
from xijian_api.config import API_VERSION
from xijian_api.utils.log import get_logger

_LOGGER = get_logger()

#: Cookie name carrying the opaque browser session id.
#: 保存浏览器会话 id 的 cookie 名。
SESSION_COOKIE = "xijian_web_session"

#: Sessions live for 30 days; a restart invalidates them (the map is in
#: memory), and the next visit to ``/`` issues a fresh one.
#: 会话保留 30 天；进程重启即失效（map 在内存里），下次访问 ``/`` 会重新下发。
SESSION_TTL_SECONDS = 30 * 24 * 3600

#: Hard cap so a stuck client cannot grow the map without bound.
#: 上限，避免异常客户端把 map 撑大。
_SESSION_MAX = 64

_sessions: dict[str, float] = {}
_session_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Session handling
# 会话处理
# ---------------------------------------------------------------------------

_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}


def is_loopback(addr: str | None) -> bool:
    """Return whether ``addr`` is a loopback peer address.

    返回 ``addr`` 是否为回环对端地址。
    """
    if not addr:
        return False
    return addr in _LOOPBACK


def _prune_locked(now: float) -> None:
    expired = [key for key, expires in _sessions.items() if expires <= now]
    for key in expired:
        _sessions.pop(key, None)
    if len(_sessions) > _SESSION_MAX:
        # Drop the oldest half rather than evicting one at a time.
        # 超限时一次丢掉最旧的一半，避免逐条淘汰。
        ordered = sorted(_sessions.items(), key=lambda item: item[1])
        for key, _ in ordered[: max(1, len(ordered) // 2)]:
            _sessions.pop(key, None)


def issue_session() -> str:
    """Create a new session id and register it.

    创建并登记一个新的会话 id。
    """
    session_id = secrets.token_urlsafe(32)
    now = time.time()
    with _session_lock:
        _prune_locked(now)
        _sessions[session_id] = now + SESSION_TTL_SECONDS
    return session_id


def has_valid_session() -> bool:
    """Return whether the request carries a live browser session.

    返回当前请求是否携带有效的浏览器会话。
    """
    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id:
        return False
    now = time.time()
    with _session_lock:
        expires = _sessions.get(session_id)
        if expires is None:
            return False
        if expires <= now:
            _sessions.pop(session_id, None)
            return False
    return True


def reset_for_testing() -> None:
    """Clear all sessions (tests only).

    清空全部会话（仅测试使用）。
    """
    with _session_lock:
        _sessions.clear()


# ---------------------------------------------------------------------------
# Request classification used by the auth middleware
# 供认证中间件使用的请求分类
# ---------------------------------------------------------------------------

#: Paths that may be served without any credential: the shell itself and
#: its assets contain no user data.
#: 不需要任何凭据即可访问的路径：外壳本身与静态资源不含用户数据。
_PUBLIC_PATHS = {
    "/",
    "/stage",
    "/favicon.ico",
    "/manifest.webmanifest",
    "/apple-touch-icon.png",
    "/help.html",
}
_PUBLIC_PREFIXES = ("/assets/",)


def is_public_request() -> bool:
    """Return whether the current request may bypass authentication.

    返回当前请求是否可跳过认证。

    ``GET /`` is only public when the client is a browser asking for the
    shell; API clients still get the authenticated JSON envelope.

    只有浏览器要页面时 ``GET /`` 才是公共的；API 客户端仍走认证后的 JSON。
    """
    if request.method != "GET":
        return False
    path = request.path
    if path == "/":
        return wants_html()
    return path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES)


def is_same_origin() -> bool:
    """Check ``Origin`` against the Host header for cookie-authenticated writes.

    对带 cookie 的写请求，将 ``Origin`` 与 Host 对比。
    """
    origin = request.headers.get("Origin")
    if not origin:
        # curl-style clients authenticate with a bearer token, not a cookie.
        # curl 类客户端用 bearer token 而不是 cookie。
        return True
    host = request.headers.get("Host", "")
    allowed = {f"http://{host}", f"https://{host}"}
    return origin in allowed


# ---------------------------------------------------------------------------
# Asset location
# 资源定位
# ---------------------------------------------------------------------------

def webui_dir() -> Path | None:
    """Return the directory that holds ``index.html``.

    返回包含 ``index.html`` 的目录。

    Resolution order / 解析顺序:

    1. ``$XIJIAN_WEBUI_DIR`` (tests, custom layouts)
    2. ``<executable dir>/webui`` (PyInstaller onedir bundle)
    3. ``<repo root>/webui`` (development checkout)
    """
    override = os.environ.get("XIJIAN_WEBUI_DIR")
    if override:
        candidate = Path(override).expanduser()
        if (candidate / "index.html").is_file():
            return candidate
    if getattr(sys, "frozen", False):
        candidate = Path(sys.executable).resolve().parent / "webui"
        if (candidate / "index.html").is_file():
            return candidate
    candidate = Path(__file__).resolve().parents[2] / "webui"
    if (candidate / "index.html").is_file():
        return candidate
    return None


# ---------------------------------------------------------------------------
# Blueprint
# 蓝图
# ---------------------------------------------------------------------------

webui_bp = Blueprint("webui", __name__)

_NO_STORE = {
    "Cache-Control": "no-store, max-age=0",
    "X-Content-Type-Options": "nosniff",
}


def render_index_response() -> Response:
    """Return the shell HTML, issuing a session for loopback browsers.

    返回外壳 HTML；对回环浏览器下发会话。
    """
    root = webui_dir()
    if root is None:
        return Response(
            "WebUI 资源缺失：找不到 webui/index.html。请重新安装或重新构建 Core。\n",
            status=500,
            mimetype="text/plain; charset=utf-8",
        )
    html = (root / "index.html").read_text(encoding="utf-8")
    response = make_response(Response(html, mimetype="text/html"))
    response.headers.update(_NO_STORE)
    if is_loopback(request.remote_addr) and not has_valid_session():
        response.set_cookie(
            SESSION_COOKIE,
            issue_session(),
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="Strict",
            path="/",
        )
    return response


def wants_html() -> bool:
    """Return whether the client is a browser asking for a page.

    返回客户端是否是想要页面的浏览器。

    ``curl`` and API clients send ``Accept: */*``; browsers send an
    explicit ``text/html`` entry.  Only the latter gets the shell, so
    existing JSON consumers of ``GET /`` keep working.

    ``curl`` 与 API 客户端发送 ``Accept: */*``；浏览器会显式列出
    ``text/html``。只有后者拿到外壳，``GET /`` 的既有 JSON 消费方不受影响。
    """
    raw = request.headers.get("Accept", "")
    return "text/html" in raw and "application/json" not in raw


@webui_bp.get("/stage")
def stage_page() -> Response:
    """Standalone 3D stage shell embedded by the Hermes desktop plugin.

    由 Hermes 桌面插件嵌入的独立 3D 舞台外壳；本身不含用户数据，认证由
    舞台页用一次性票据换到的短时只读 token 完成。
    """
    root = webui_dir()
    if root is None or not (root / "stage.html").is_file():
        return Response("舞台页缺失", status=404, mimetype="text/plain; charset=utf-8")
    html = (root / "stage.html").read_text(encoding="utf-8")
    response = make_response(Response(html, mimetype="text/html"))
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/help.html")
def help_page() -> Response:
    """使用文档。静态页，不依赖会话。"""
    root = webui_dir()
    if root is None or not (root / "help.html").exists():
        return Response("使用文档缺失", status=404, mimetype="text/plain; charset=utf-8")
    response = make_response(send_from_directory(root, "help.html", conditional=True))
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/favicon.ico")
def favicon() -> Response:
    """浏览器标签页图标。"""
    root = webui_dir()
    if root is None:
        return Response("", status=404, mimetype="image/x-icon")
    path = root / "assets/icons/favicon.ico"
    if not path.exists():
        return Response("", status=404, mimetype="image/x-icon")
    response = make_response(send_from_directory(root / "assets/icons", "favicon.ico", conditional=True))
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/apple-touch-icon.png")
def apple_touch_icon() -> Response:
    """添加到主屏时用的图标。"""
    root = webui_dir()
    if root is None:
        return Response("", status=404, mimetype="image/png")
    path = root / "assets/icons/apple-touch-icon.png"
    if not path.exists():
        return Response("", status=404, mimetype="image/png")
    response = make_response(
        send_from_directory(root / "assets/icons", "apple-touch-icon.png", conditional=True)
    )
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/assets/<path:relative>")
def asset(relative: str) -> Response:
    """Serve a static asset from ``webui/assets``.

    从 ``webui/assets`` 提供静态资源。
    """
    root = webui_dir()
    if root is None:
        return Response("WebUI 资源缺失", status=404, mimetype="text/plain; charset=utf-8")
    response = make_response(send_from_directory(root / "assets", relative, conditional=True))
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/manifest.webmanifest")
def manifest() -> Response:
    """Minimal web app manifest so the page can be pinned cleanly.

    最小 web app manifest，便于把页面固定成独立窗口。
    """
    payload = {
        "name": "隙间 XiJian",
        "short_name": "隙间",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f1012",
        "theme_color": "#0f1012",
        "icons": [
            {
                "src": "/assets/icons/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/assets/icons/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
        ],
    }
    response = make_response(jsonify(payload))
    response.headers.update(_NO_STORE)
    return response


@webui_bp.get("/v1/xijian/web/ping")
def ping() -> Response:
    """Authenticated identity check used by the shell on load.

    外壳加载时使用的、需要认证的身份检查。
    """
    return jsonify(
        {
            "ok": True,
            # 界面显示构建版本；协议版本单独给，避免把 1.1.0 当成程序版本。
            "version": CORE_VERSION_NORMALIZED,
            "api_version": API_VERSION,
            "port": request.environ.get("SERVER_PORT"),
            "loopback": is_loopback(request.remote_addr),
        }
    )


def register_webui(app: Flask) -> None:
    """Attach the WebUI blueprint to ``app``.

    将 WebUI 蓝图挂到 ``app``。
    """
    app.register_blueprint(webui_bp)
    _LOGGER.info("WebUI 已挂载（资源目录：%s）", webui_dir() or "缺失")


__all__ = [
    "SESSION_COOKIE",
    "SESSION_TTL_SECONDS",
    "has_valid_session",
    "is_loopback",
    "is_public_request",
    "is_same_origin",
    "issue_session",
    "register_webui",
    "reset_for_testing",
    "webui_dir",
]
