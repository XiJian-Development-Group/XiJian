"""隙间记忆 Provider for Hermes Agent.

把 Hermes 的对话记忆（prefetch / sync_turn / memory tools）接到隙间 Core 的
``/v1/xijian/memory/*`` 接口。数据仍由 Core 的 SQLite 记忆库持有，Hermes 不再
另存一份；每个 profile 通过 ``plugins.xijian.character_id`` 绑定一个角色。

配置（profile 的 config.yaml）：::

    memory:
      provider: xijian
    plugins:
      enabled: [xijian]
      xijian:
        core_url: http://127.0.0.1:18500
        character_id: char_xxxx
        world_id: world_xxxx   # 可选，供工具读取世界状态
        core_token_env: XIJIAN_CORE_TOKEN
        core_token: ""         # 不推荐写明文；优先放 profile 的 .env

Hermes 每次启动时加载本目录，``register(ctx)`` 返回 Provider 实例（也可以直接
按 ``MemoryProvider`` 子类发现）。所有网络请求都带 4 秒超时；召回失败只返回空串，
不能拖垮对话。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from agent.memory_provider import MemoryProvider, RecallStatus

try:  # Hermes 的配置读取器；直接独立加载本文件时允许缺省
    from hermes_cli.config import cfg_get, load_config_readonly
except Exception:  # pragma: no cover - fallback for unit probes
    cfg_get = load_config_readonly = None


DEFAULT_TIMEOUT = 4.0


def _load_plugin_config() -> dict[str, Any]:
    """Read ``plugins.xijian`` from the active Hermes profile config."""
    try:
        if load_config_readonly is not None and cfg_get is not None:
            config = load_config_readonly()
            value = cfg_get(config, "plugins", "xijian", default={})
            if isinstance(value, Mapping):
                return dict(value)
    except Exception:
        pass
    # 直接读 YAML 的探测器（例如在容器外测 provider 时）不依赖 Hermes 配置层。
    try:
        import yaml  # type: ignore
        home = os.environ.get("HERMES_HOME", "")
        if home:
            path = os.path.join(home, "config.yaml")
            with open(path, encoding="utf-8") as handle:
                config = yaml.safe_load(handle) or {}
            value = ((config.get("plugins") or {}).get("xijian") or {})
            if isinstance(value, Mapping):
                return dict(value)
    except Exception:
        pass
    return {}


def _json_response(response) -> Any:
    raw = response.read().decode("utf-8", "replace")
    if not raw.strip():
        return {}
    return json.loads(raw)


class XijianMemoryProvider(MemoryProvider):
    """Hermes memory provider backed by XiJian Core's character memory store."""

    def __init__(self, config: dict[str, Any] | None = None):
        self._config: dict[str, Any] = dict(config or _load_plugin_config())
        self._session_id = ""
        self._character_id = ""
        self._character_name = ""
        self._world_id = ""
        self._core_url = ""
        self._token = ""
        self._agent_context = "primary"
        self._last_count = 0
        self._last_label = "隙间记忆"
        self._cache_lock = threading.Lock()
        self._cache_key: tuple[str, str] | None = None
        self._cache_text = ""
        self._cache_at = 0.0

    # -- MemoryProvider core -------------------------------------------------

    @property
    def name(self) -> str:
        return "xijian"

    def is_available(self) -> bool:
        self._resolve_credentials()
        return bool(self._core_url and self._character_id and self._token)

    def unavailable_reason(self) -> str:
        if not self._character_id:
            return "plugins.xijian.character_id 未配置，无法连接隙间记忆"
        if not self._core_url:
            return "plugins.xijian.core_url 未配置，无法连接隙间 Core"
        if not self._token:
            return "未找到 XIJIAN_CORE_TOKEN 或 plugins.xijian.core_token"
        return ""

    def initialize(self, session_id: str, **kwargs) -> None:
        self._session_id = session_id
        self._agent_context = str(kwargs.get("agent_context") or "primary")
        hermes_home = kwargs.get("hermes_home") or os.environ.get("HERMES_HOME") or ""
        if hermes_home:
            self._load_from_home(str(hermes_home))
        else:
            self._config = {**_load_plugin_config(), **self._config}
        self._resolve_credentials()
        try:
            if self._character_id and self._core_url and self._token:
                record = self._request("GET", f"/v1/xijian/characters/{urllib.parse.quote(self._character_id)}")
                if isinstance(record, dict):
                    self._character_name = str(record.get("name") or "")
                    if not self._world_id:
                        self._world_id = str(record.get("world_id") or "")
        except Exception:
            # Provider 激活不因 Core 暂时不可达而失败；后面每次请求都会重试。
            pass

    def _load_from_home(self, hermes_home: str) -> None:
        path = os.path.join(hermes_home, "config.yaml")
        try:
            import yaml  # type: ignore
            with open(path, encoding="utf-8") as handle:
                config = yaml.safe_load(handle) or {}
            value = ((config.get("plugins") or {}).get("xijian") or {})
            if isinstance(value, Mapping):
                self._config = {**self._config, **value}
        except Exception:
            pass
        env_path = os.path.join(hermes_home, ".env")
        try:
            with open(env_path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, value = line.partition("=")
                    key = key.strip()
                    if key in ("XIJIAN_CORE_URL", "XIJIAN_CORE_TOKEN", "XIJIAN_CHARACTER_ID", "XIJIAN_WORLD_ID") and key not in os.environ:
                        os.environ[key] = value.strip().strip('"').strip("'")
        except OSError:
            pass

    def _resolve_credentials(self) -> None:
        config = dict(_load_plugin_config() if not self._config else self._config)
        self._core_url = str(config.get("core_url") or os.environ.get("XIJIAN_CORE_URL") or "").rstrip("/")
        self._character_id = str(config.get("character_id") or os.environ.get("XIJIAN_CHARACTER_ID") or "")
        self._world_id = str(config.get("world_id") or os.environ.get("XIJIAN_WORLD_ID") or "")
        token_env = str(config.get("core_token_env") or "XIJIAN_CORE_TOKEN")
        token = os.environ.get(token_env) or os.environ.get("XIJIAN_CORE_TOKEN") or ""
        if not token:
            token = str(config.get("core_token") or "")
        if not token:
            # Hermes 的 MemoryManager 可能先调 is_available() 再 initialize()；
            # 这时 profile 的 .env 还没被 load_hermes_dotenv 注入，自己补读一次。
            home = os.environ.get("HERMES_HOME", "")
            if home:
                try:
                    with open(os.path.join(home, ".env"), encoding="utf-8") as handle:
                        for line in handle:
                            key, sep, value = line.strip().partition("=")
                            if sep and key.strip() == token_env:
                                token = value.strip().strip('"').strip("'")
                                break
                except OSError:
                    pass
        self._token = token.strip()

    def _request(self, method: str, path: str, payload: Any = None) -> Any:
        if not self._core_url or not self._token:
            raise RuntimeError("Xijian core is not configured")
        url = self._core_url + path
        body = None
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT) as response:
                return _json_response(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"XiJian Core HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"XiJian Core unreachable: {exc.reason}") from exc

    # -- Recall / sync -------------------------------------------------------

    def system_prompt_block(self) -> str:
        if not self.is_available():
            return ""
        name = self._character_name or self._character_id
        return (
            "# 隙间记忆\n"
            f"当前角色：{name}。记忆由隙间 Core 持有；需要回忆过去时调用 xijian_memory_search，"
            "重要事实用 xijian_memory_add 写入。不要编造没有检索到的记忆。"
        )

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if not query or not self.is_available():
            return ""
        key = (session_id or self._session_id, query)
        now = time.monotonic()
        with self._cache_lock:
            if self._cache_key == key and now - self._cache_at < 20.0:
                self._last_count = self._count_lines(self._cache_text)
                return self._cache_text
        text = self._recall_text(query)
        with self._cache_lock:
            self._cache_key = key
            self._cache_text = text
            self._cache_at = time.monotonic()
        return text

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        if not query or not self.is_available():
            return
        key = (session_id or self._session_id, query)

        def _run() -> None:
            try:
                text = self._recall_text(query)
                with self._cache_lock:
                    self._cache_key = key
                    self._cache_text = text
                    self._cache_at = time.monotonic()
            except Exception:
                pass

        threading.Thread(target=_run, name="xijian-memory-prefetch", daemon=True).start()

    def _recall_text(self, query: str) -> str:
        try:
            data = self._request(
                "POST",
                "/v1/xijian/memory/search",
                {"query": query, "character_id": self._character_id, "top_k": 5, "min_score": 0.0},
            )
        except Exception:
            self._last_count = 0
            return ""
        raw = data.get("data") if isinstance(data, dict) else None
        hits = raw if isinstance(raw, list) else []
        lines: list[str] = []
        for hit in hits:
            entry = hit.get("entry") if isinstance(hit, dict) and isinstance(hit.get("entry"), dict) else hit
            if not isinstance(entry, dict):
                continue
            content = str(entry.get("content") or "").strip()
            if not content:
                continue
            score = hit.get("score") if isinstance(hit, dict) else None
            prefix = f"[{float(score):.2f}] " if isinstance(score, (int, float)) else ""
            lines.append(f"- {prefix}{content}")
            if len(lines) >= 5:
                break
        self._last_count = len(lines)
        if not lines:
            return ""
        name = self._character_name or self._character_id
        return f"## 隙间记忆（{name}）\n" + "\n".join(lines)

    @staticmethod
    def _count_lines(text: str) -> int:
        return sum(1 for line in text.splitlines() if line.startswith("- "))

    def recall_status(self) -> RecallStatus | None:
        if self._last_count <= 0:
            return None
        return RecallStatus(provider_label=self._last_label, count=self._last_count, glyph="◆")

    def sync_turn(
        self,
        user_content: str,
        assistant_content: str,
        *,
        session_id: str = "",
        messages: list[dict[str, Any]] | None = None,
        turn_author: dict[str, Any] | None = None,
    ) -> None:
        if self._agent_context != "primary" or not self.is_available():
            return
        user = (user_content or "").strip()
        assistant = (assistant_content or "").strip()
        if not user and not assistant:
            return
        content = f"用户：{user}\n角色：{assistant}".strip()
        payload = {
            "character_id": self._character_id,
            "content": content[:4000],
            "type": "short",
            "importance": 0.4,
            "tags": ["hermes", "dialogue"],
            "source": "dialogue",
            "visibility": "shared",
            "attributes": {
                "hermes_session_id": session_id or self._session_id,
                "provider": "xijian",
            },
        }
        try:
            self._request("POST", "/v1/xijian/memory/entries", payload)
        except Exception:
            return

    def on_memory_write(self, action: str, target: str, content: str, metadata: dict[str, Any] | None = None) -> None:
        if action != "add" or not content or not self.is_available():
            return
        try:
            self._request(
                "POST",
                "/v1/xijian/memory/entries",
                {
                    "character_id": self._character_id,
                    "content": content[:4000],
                    "type": "long",
                    "importance": 0.7,
                    "tags": ["hermes", "builtin", target or "memory"],
                    "source": "hermes_builtin",
                    "visibility": "shared",
                },
            )
        except Exception:
            return

    # -- Tools ---------------------------------------------------------------

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "xijian_memory_search",
                "description": (
                    "Search the current character's persistent memories in XiJian Core. "
                    "Use before answering questions about shared history or past events. "
                    "检索当前角色在隙间 Core 中的长期/短期记忆；回答涉及共同经历或过去事件前先查。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "What to recall / 要回忆的内容"},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Max results (default 5)"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "xijian_memory_add",
                "description": (
                    "Store a durable memory for the current character in XiJian Core. "
                    "写入当前角色在隙间 Core 中的一条持久记忆。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "Fact or event to remember / 要记住的内容"},
                        "importance": {"type": "number", "minimum": 0, "maximum": 1},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "visibility": {"type": "string", "enum": ["private", "shared", "user"]},
                    },
                    "required": ["content"],
                },
            },
        ]

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs) -> str:
        try:
            if not self.is_available():
                return json.dumps({"ok": False, "error": self.unavailable_reason()}, ensure_ascii=False)
            if tool_name == "xijian_memory_search":
                query = str((args or {}).get("query") or "").strip()
                if not query:
                    return json.dumps({"ok": False, "error": "query is required"}, ensure_ascii=False)
                top_k = int((args or {}).get("top_k") or 5)
                data = self._request(
                    "POST",
                    "/v1/xijian/memory/search",
                    {"query": query, "character_id": self._character_id, "top_k": max(1, min(top_k, 20)), "min_score": 0.0},
                )
                return json.dumps({"ok": True, **data}, ensure_ascii=False)
            if tool_name == "xijian_memory_add":
                content = str((args or {}).get("content") or "").strip()
                if not content:
                    return json.dumps({"ok": False, "error": "content is required"}, ensure_ascii=False)
                payload = {
                    "character_id": self._character_id,
                    "content": content[:4000],
                    "type": "long",
                    "importance": float((args or {}).get("importance", 0.6) or 0.6),
                    "tags": list((args or {}).get("tags") or ["hermes"]),
                    "source": "hermes_tool",
                    "visibility": (args or {}).get("visibility") or "shared",
                }
                record = self._request("POST", "/v1/xijian/memory/entries", payload)
                return json.dumps({"ok": True, "entry": record}, ensure_ascii=False)
            return json.dumps({"ok": False, "error": f"unknown tool: {tool_name}"}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    # -- Hermes setup UI / lifecycle ----------------------------------------

    def get_config_schema(self) -> list[dict[str, Any]]:
        return [
            {"key": "core_url", "description": "隙间 Core 地址（例如 http://127.0.0.1:18500）", "default": "http://127.0.0.1:18500"},
            {"key": "character_id", "description": "绑定的隙间角色 ID", "default": ""},
            {"key": "world_id", "description": "默认世界 ID（可选）", "default": ""},
            {"key": "core_token_env", "description": "读取 Bearer token 的环境变量名", "default": "XIJIAN_CORE_TOKEN"},
            {"key": "core_token", "description": "Bearer token（不推荐明文；优先用环境变量）", "default": ""},
        ]

    def save_config(self, values: dict[str, Any], hermes_home: str) -> None:
        try:
            from hermes_cli.config import save_config
            save_config({"plugins": {"xijian": dict(values)}}, merge_existing=True)
        except Exception as exc:
            raise RuntimeError(f"保存隙间配置失败: {exc}") from exc

    def shutdown(self) -> None:
        self._last_count = 0
        with self._cache_lock:
            self._cache_key = None
            self._cache_text = ""


def register(ctx: Any) -> None:
    """Hermes directory-plugin entry point."""
    try:
        ctx.register_memory_provider(XijianMemoryProvider())
    except Exception:
        # 允许旧的目录加载器直接发现 MemoryProvider 子类。
        pass


__all__ = ["XijianMemoryProvider", "register"]
