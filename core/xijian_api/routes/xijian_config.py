"""``/v1/xijian/config`` — Core 底层配置的读写。

字段清单在 :mod:`xijian_api.config_schema`，这里只负责取值、校验、写回。
``config.toml`` 是唯一事实源；写入用临时文件 + ``os.replace``，
第一次改写前留一份 ``config.toml.bak``（重写会丢掉注释）。
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request

from xijian_api.config import _config_search_paths
from xijian_api.config_schema import FIELDS, GROUPS
from xijian_api.errors import ApiError

bp = Blueprint("xijian_config", __name__)


# ---------------------------------------------------------------------------
# 文件与取值
# ---------------------------------------------------------------------------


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
        raise ApiError(500, f"读取配置失败：{exc}", "server_error", code="config_read_failed") from exc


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


def _unset(data: dict[str, Any], dotted: str) -> None:
    """删除一个键；TOML 没有 null，可空项的「默认」就是不写。"""
    parts = dotted.split(".")
    node: Any = data
    for part in parts[:-1]:
        if not isinstance(node, dict) or part not in node:
            return
        node = node[part]
    if isinstance(node, dict):
        node.pop(parts[-1], None)


def _plain_values(data: dict[str, Any]) -> dict[str, Any]:
    """对外返回的值：密钥只给「有没有」，不返回明文。"""
    values: dict[str, Any] = {}
    for key, spec in FIELDS.items():
        raw = _get(data, key)
        values[key] = "" if spec["type"] == "secret" else raw
    return values


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _coerce(key: str, spec: dict[str, Any], raw: Any) -> Any:
    kind = spec["type"]

    def bad(message: str, code: str = "invalid_value") -> ApiError:
        return ApiError(400, message, "invalid_request_error", code=code, param=key)

    if kind == "readonly":
        raise bad("这个值由代码决定，不能修改", "readonly_field")

    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.lower() in {"true", "false", "1", "0", "on", "off"}:
            return raw.lower() in {"true", "1", "on"}
        raise bad(f"{key} 需要布尔值")

    if kind in {"int", "nullable_int"}:
        if raw is None or raw == "":
            if kind == "nullable_int":
                return None
            raise bad(f"{key} 需要整数")
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise bad(f"{key} 需要整数")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise bad(f"{key} 需要整数") from exc
        if value < spec.get("min", -(10**9)) or value > spec.get("max", 10**9):
            raise bad(f"{key} 超出范围 {spec.get('min')}–{spec.get('max')}", "out_of_range")
        return value

    if kind == "enum":
        text = str(raw)
        if text not in spec["values"]:
            raise bad(f"{key} 只能是 {'、'.join(spec['values'])}")
        return text

    if kind in {"string", "path", "secret"}:
        return str(raw)

    if kind == "string_list":
        if isinstance(raw, list):
            return [str(item) for item in raw if str(item).strip()]
        if isinstance(raw, str):
            return [item.strip() for item in raw.replace(",", "\n").splitlines() if item.strip()]
        raise bad(f"{key} 需要字符串列表")

    if kind == "json":
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw or "{}")
        except ValueError as exc:
            raise bad(f"{key} 需要 JSON 对象") from exc
        if not isinstance(parsed, dict):
            raise bad(f"{key} 需要 JSON 对象")
        return parsed

    raise bad(f"未知字段类型：{kind}")


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@bp.get("/v1/xijian/config")
def get_config():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")
    data = _read(path)
    values = _plain_values(data)

    groups = []
    for group in GROUPS:
        fields = []
        for field in group["fields"]:
            item = {
                key: field[key]
                for key in (
                    "key", "label", "type", "min", "max", "values",
                    "restart", "description", "unit",
                )
                if key in field
            }
            item["default"] = field.get("default")
            item["value"] = values.get(field["key"])
            if field["type"] == "secret":
                item["has_value"] = bool(_get(data, field["key"]))
            fields.append(item)
        groups.append(
            {
                "id": group["id"],
                "title": group["title"],
                "description": group["description"],
                "fields": fields,
            }
        )

    return jsonify(
        {
            "path": str(path),
            "groups": groups,
            "fields": {key: {k: v for k, v in spec.items() if k != "default"} for key, spec in FIELDS.items()},
            "values": values,
        }
    )


def _write(path: Path, data: dict[str, Any]) -> None:
    try:
        import tomli_w
    except ImportError as exc:  # pragma: no cover
        raise ApiError(500, "缺少 tomli-w，无法写入配置", "server_error", code="tomli_w_missing") from exc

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


@bp.patch("/v1/xijian/config")
def patch_config():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "请求体必须是 JSON 对象", "invalid_request_error", code="invalid_body")

    values = body.get("values") or {}
    reset = body.get("reset") or []
    if not isinstance(values, dict) or not isinstance(reset, list):
        raise ApiError(400, "values 需要对象、reset 需要数组", "invalid_request_error", code="invalid_body")
    if not values and not reset:
        raise ApiError(400, "没有要修改的字段", "invalid_request_error", code="empty_patch")

    data = _read(path)
    applied: dict[str, Any] = {}
    restart = False

    for key in reset:
        spec = FIELDS.get(key)
        if spec is None:
            raise ApiError(400, f"不支持修改 {key}", "invalid_request_error", code="unknown_field", param=key)
        if spec["type"] == "readonly":
            raise ApiError(400, f"{key} 不可修改", "invalid_request_error", code="readonly_field", param=key)
        default = spec.get("default")
        if _get(data, key) != default:
            if default is None:
                _unset(data, key)
            else:
                _set(data, key, default)
            applied[key] = default
            restart = restart or bool(spec.get("restart"))

    for key, raw in values.items():
        spec = FIELDS.get(key)
        if spec is None:
            raise ApiError(400, f"不支持修改 {key}", "invalid_request_error", code="unknown_field", param=key)
        if spec["type"] == "secret" and raw == "":
            continue  # 留空 = 保持原值
        value = _coerce(key, spec, raw)
        if _get(data, key) != value:
            _set(data, key, value)
            applied[key] = value
            restart = restart or bool(spec.get("restart"))

    if not applied:
        return jsonify(
            {
                "path": str(path),
                "applied": {},
                "values": _plain_values(data),
                "restart_required": False,
            }
        )

    _write(path, data)
    return jsonify(
        {
            "path": str(path),
            "applied": applied,
            "values": _plain_values(data),
            "restart_required": restart,
        }
    )


@bp.post("/v1/xijian/config/reset-all")
def reset_all():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")
    data = _read(path)
    for key, spec in FIELDS.items():
        if spec["type"] == "readonly":
            continue
        default = spec.get("default")
        if default is None:
            _unset(data, key)
        else:
            _set(data, key, default)
    _write(path, data)
    return jsonify({"path": str(path), "values": _plain_values(data), "restart_required": True})


@bp.post("/v1/xijian/config/restore-backup")
def restore_backup():
    path = config_path()
    if path is None:
        raise ApiError(404, "找不到 config.toml", "not_found_error", code="config_not_found")
    backup = path.with_name(f"{path.name}.bak")
    if not backup.exists():
        raise ApiError(
            404, "没有可恢复的备份（config.toml.bak）", "not_found_error", code="backup_not_found"
        )
    try:
        data = tomllib.loads(backup.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ApiError(500, f"备份无法解析：{exc}", "server_error", code="backup_invalid") from exc

    # 恢复本身也可能是误操作，先把当前文件留一份。
    try:
        path.with_name(f"{path.name}.before-restore").write_bytes(path.read_bytes())
    except OSError:
        pass

    _write(path, data)
    return jsonify({"path": str(path), "values": _plain_values(_read(path)), "restart_required": True})


__all__ = ["bp", "config_path"]
