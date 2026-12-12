"""``/v1/xijian/config`` — Core 底层配置的读写。

只开放一组白名单键：端口、默认生成长度、GGUF 线程、功能开关这些。
``config.toml`` 是唯一事实源；写入时整份 TOML 重新生成（tomli_w），
用临时文件 + ``os.replace`` 保证不会留下半个文件。
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request

from xijian_api.config import _config_search_paths
from xijian_api.errors import ApiError

bp = Blueprint("xijian_config", __name__)


#: 每个可编辑项的类型与范围。``restart`` 表示改完要重启 Core 才生效。
FIELDS: dict[str, dict[str, Any]] = {
    "server.port": {"type": "int", "min": 1024, "max": 65535, "restart": True, "label": "端口"},
    "server.host": {
        "type": "enum", "values": ["127.0.0.1"], "restart": True, "label": "监听地址",
    },
    "ai.default_max_new_tokens": {
        "type": "int", "min": 1, "max": 32768, "label": "默认最大生成长度",
    },
    "ai.default_context_length": {
        "type": "int", "min": 512, "max": 131072, "label": "默认上下文长度",
    },
    "ai.gguf_n_ctx": {"type": "int", "min": 512, "max": 131072, "label": "GGUF 上下文长度"},
    "ai.gguf_n_threads": {"type": "int", "min": 0, "max": 128, "label": "GGUF 线程数"},
    "ai.gguf_n_gpu_layers": {"type": "int", "min": 0, "max": 999, "label": "GGUF GPU 层数"},
    "features.seed_default_data": {"type": "bool", "label": "首次启动写入示例数据"},
    "features.protection_module": {"type": "bool", "label": "保护模块"},
    "features.rate_limit": {"type": "bool", "label": "请求限流"},
    "features.dev_test_emit": {"type": "bool", "label": "开发测试事件接口"},
    "snapshots.compression_backend": {
        "type": "enum", "values": ["auto", "zstd", "zlib"], "label": "快照压缩方式",
    },
    "overload.monitor": {"type": "bool", "label": "过载监控"},
    "overload.tier": {"type": "enum", "values": ["low", "medium", "high"], "label": "过载档位"},
}


def config_path() -> Path | None:
    for candidate in _config_search_paths():
        if candidate and candidate.exists():
            return candidate
    return None


def _read(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fp:
            return tomllib.load(fp)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ApiError(
            500, f"读取配置失败：{exc}", "server_error", code="config_read_failed"
        ) from exc


def _get(data: dict[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _set(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _coerce(key: str, spec: dict[str, Any], raw: Any) -> Any:
    kind = spec["type"]
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.lower() in {"true", "false"}:
            return raw.lower() == "true"
        raise ApiError(400, f"{key} 需要布尔值", "invalid_request_error", code="invalid_value", param=key)
    if kind == "int":
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise ApiError(400, f"{key} 需要整数", "invalid_request_error", code="invalid_value", param=key)
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, f"{key} 需要整数", "invalid_request_error", code="invalid_value", param=key) from exc
        if value < spec.get("min", -(10**9)) or value > spec.get("max", 10**9):
            raise ApiError(
                400,
                f"{key} 超出范围 {spec.get('min')}–{spec.get('max')}",
                "invalid_request_error",
                code="out_of_range",
                param=key,
            )
        return value
    if kind == "enum":
        text = str(raw)
        if text not in spec["values"]:
            raise ApiError(
                400,
                f"{key} 只能是 {'、'.join(spec['values'])}",
                "invalid_request_error",
                code="invalid_value",
                param=key,
            )
        return text
    raise ApiError(400, f"未知字段类型：{kind}", "invalid_request_error", code="invalid_value")


def _snapshot(data: dict[str, Any]) -> dict[str, Any]:
    return {key: _get(data, key) for key in FIELDS}


@bp.get("/v1/xijian/config")
def get_config():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")
    data = _read(path)
    return jsonify(
        {
            "path": str(path),
            "values": _snapshot(data),
            "fields": {
                key: {k: v for k, v in spec.items() if k in {"type", "min", "max", "values", "restart", "label"}}
                for key, spec in FIELDS.items()
            },
        }
    )


@bp.patch("/v1/xijian/config")
def patch_config():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "请求体必须是 JSON 对象", "invalid_request_error", code="invalid_body")

    patch = body.get("values", body)
    if not isinstance(patch, dict) or not patch:
        raise ApiError(400, "没有要修改的字段", "invalid_request_error", code="empty_patch")

    try:
        import tomli_w
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出清楚原因
        raise ApiError(500, "缺少 tomli-w，无法写入配置", "server_error", code="tomli_w_missing") from exc

    data = _read(path)
    applied: dict[str, Any] = {}
    restart = False
    changed_any = False
    for key, raw in patch.items():
        spec = FIELDS.get(key)
        if spec is None:
            raise ApiError(
                400, f"不支持修改 {key}", "invalid_request_error", code="unknown_field", param=key
            )
        value = _coerce(key, spec, raw)
        changed = _get(data, key) != value
        changed_any = changed_any or changed
        _set(data, key, value)
        applied[key] = value
        # 只有真的改了才要求重启：界面上把全部字段一起提交时，
        # 端口没变就不该提示「重启生效」。
        restart = restart or (changed and bool(spec.get("restart")))

    if not changed_any:
        return jsonify(
            {"path": str(path), "applied": {}, "values": _snapshot(data), "restart_required": False}
        )

    # 第一次改写前留一份原文，TOML 注释不会随重写保留，至少能找回。
    backup = path.with_name(f"{path.name}.bak")
    if not backup.exists():
        try:
            backup.write_bytes(path.read_bytes())
        except OSError:
            pass

    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        with tmp.open("wb") as fp:
            tomli_w.dump(data, fp)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ApiError(500, f"写入配置失败：{exc}", "server_error", code="config_write_failed") from exc

    return jsonify({"path": str(path), "applied": applied, "values": _snapshot(data), "restart_required": restart})


__all__ = ["bp"]
