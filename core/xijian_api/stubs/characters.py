"""Stub character service — in-memory CRUD.
角色存根服务 — 内存中的增删改查。

The store starts with one demo character (``char_yuki``) so endpoints
that exercise the canonical scenario (load/unload, state, interactions,
…) have a known id to work with.  Operators add their own characters
via ``POST /v1/xijian/characters``; the demo record is intentionally
*not* removed automatically so dev workflows can rely on it.

存储以一个人物 (``char_yuki``) 开始，以便执行规范场景
(加载/卸载、状态、互动等) 的端点有已知 ID 可用。
运营者通过 ``POST /v1/xijian/characters`` 添加自己的人物；
演示记录有意*不*自动删除，以便开发工作流可依赖它。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_character_id
from xijian_api.utils.time import now_ts


#: Canonical demo character id used across the spec / docs / tests.
#: 贯穿规范 / 文档 / 测试的规范演示人物 ID。
DEFAULT_CHARACTER_ID = "char_yuki"


class CharacterError(ValueError):
    """Raised on character validation errors. 角色校验失败时抛出。

    ``code`` and ``param`` are stable identifiers: the route layer
    copies them verbatim into the API error envelope, and clients /
    tests branch on them.
    ``code`` 与 ``param`` 是稳定标识：路由层原样复制进 API 错误信封，
    客户端与测试据此分支。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "character_error",
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param


def _optional_str(raw: Any) -> str | None:
    """Normalise an optional string field. 归一可选字符串字段。

    ``None`` and the empty string both mean “not set” and collapse to
    ``None``; anything else is coerced with :class:`str`.
    ``None`` 与空串都表示「未设置」，归一为 ``None``；其余转成 ``str``。
    """
    if raw is None:
        return None
    text = raw if isinstance(raw, str) else str(raw)
    return text or None


def _assert_world_exists(world_id: str | None) -> None:
    """Validate ``assigned_world`` against the world table.

    Raises :class:`CharacterError` with ``code="world_not_found"`` and
    ``param="assigned_world"`` when the id does not resolve.  An empty
    or missing id is legal — it means “not bound”.
    校验 ``assigned_world``：指向不存在的世界时抛
    ``code="world_not_found"``、``param="assigned_world"`` 的
    :class:`CharacterError`。空值合法，表示未绑定。
    """
    if not world_id:
        return
    # Lazy import — worlds imports this module back for binding cleanup.
    # 惰性导入 —— worlds 反向导入本模块做绑定清理。
    from xijian_api.stubs import worlds as worlds_stub

    if worlds_stub.get(world_id) is None:
        raise CharacterError(
            f"world {world_id!r} not found",
            code="world_not_found",
            param="assigned_world",
        )


def seed_default() -> None:
    """Populate the canonical demo character ``char_yuki``.

    Idempotent: if a record already exists under ``char_yuki`` we leave
    it untouched.  Any user-created characters are likewise preserved.
    填充规范演示人物 ``char_yuki``。
    幂等：如果 ``char_yuki`` 下已存在记录，我们不触碰它。
    任何用户创建的人物同样保留。
    """
    if DEFAULT_CHARACTER_ID in state.characters:
        return
    now = now_ts()
    record = {
        "id": DEFAULT_CHARACTER_ID,
        "object": "character",
        "name": "Yuki",
        "display_name": "Yuki",
        "persona_doc": (
            "Yuki 是主人的 AI 助手，性格温和、细心，喜欢猫和安静的氛围。"
            "她会用轻柔的语气回应主人的日常点滴，偶尔主动问候。"
        ),
        "voice_profile": "melo_zh_female_warm_v1",
        "default_emotion": "neutral",
        "tags": ["demo", "default", "ai-companion"],
        "loaded": False,
        "created_at": now,
        "updated_at": now,
    }
    state.characters[DEFAULT_CHARACTER_ID] = record


def _normalise_speech_style(raw: Any) -> dict:
    """把 ``speech_style`` 归一成已知字段的 dict。

    只收认识的键，避免模型或前端塞进任意结构后被原样回显。
    非 dict 一律当成「没配置」。
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    if "allow_praise_opener" in raw:
        out["allow_praise_opener"] = bool(raw["allow_praise_opener"])
    if isinstance(raw.get("banned_phrases"), list):
        out["banned_phrases"] = [str(p) for p in raw["banned_phrases"] if str(p).strip()]
    if isinstance(raw.get("quirks"), list):
        out["quirks"] = [str(q) for q in raw["quirks"] if str(q).strip()]
    if raw.get("sentence_style") in ("short", "long", "mixed"):
        out["sentence_style"] = raw["sentence_style"]
    return out


def create(payload: dict) -> dict:
    """Create a new character record. 创建新的人物记录。

    Beyond the v1 fields this accepts the world-facing ones
    (``description`` / ``language_style`` / ``assigned_world`` /
    ``avatar_url`` / ``current_poi_id``) because the chat pipeline
    reads them (design §5.1/§5.3).  ``assigned_world`` must reference
    an existing world, otherwise :class:`CharacterError` is raised.
    除 v1 字段外还接受面向世界的 ``description`` / ``language_style`` /
    ``assigned_world`` / ``avatar_url`` / ``current_poi_id``，聊天管线会读
    这些字段（设计 §5.1/§5.3）。``assigned_world`` 必须指向已存在的世界，
    否则抛 :class:`CharacterError`。
    """
    assigned_world = _optional_str(payload.get("assigned_world"))
    _assert_world_exists(assigned_world)
    character_id = gen_character_id()
    record = {
        "id": character_id,
        "object": "character",
        "name": payload.get("name", "Unnamed"),
        "display_name": payload.get("display_name", payload.get("name", "Unnamed")),
        "description": _optional_str(payload.get("description")) or "",
        "persona_doc": payload.get("persona_doc", ""),
        "language_style": _optional_str(payload.get("language_style")) or "",
        "assigned_world": assigned_world,
        "avatar_url": _optional_str(payload.get("avatar_url")),
        "current_poi_id": _optional_str(payload.get("current_poi_id")),
        "voice_profile": payload.get("voice_profile"),
        # 语感层（A2）：角色自己的说话方式约束，见 stubs/speech_style.py
        "speech_style": _normalise_speech_style(payload.get("speech_style")),
        "default_emotion": payload.get("default_emotion", "neutral"),
        "tags": list(payload.get("tags", [])),
        "loaded": False,
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    state.characters[character_id] = record
    return record


def list_all() -> list[dict]:
    """List all character records. 列出所有人物记录。"""
    return list(state.characters.values())


def get(character_id: str) -> dict | None:
    """Get a character record by id. 通过 ID 获取人物记录。"""
    return state.characters.get(character_id)


#: Text fields ``update`` stores as plain strings (empty string when cleared).
#: ``update`` 以普通字符串保存的文本字段（清空时写空串）。
_UPDATABLE_TEXT_FIELDS = ("description", "language_style")

#: Optional fields ``update`` accepts ``None`` for (``None`` clears them).
#: ``update`` 接受 ``None`` 的可选字段（传 ``None`` 即清空）。
_UPDATABLE_OPTIONAL_FIELDS = ("assigned_world", "avatar_url", "current_poi_id")


def update(character_id: str, patch: dict) -> dict | None:
    """Update a character record with patch fields. 用补丁字段更新人物记录。

    The world-facing fields are honoured too: ``description`` /
    ``language_style`` take strings, and ``assigned_world`` /
    ``avatar_url`` / ``current_poi_id`` accept ``None`` to clear.
    ``assigned_world`` is validated before anything is written, so a
    rejected patch leaves the record untouched.
    同样处理面向世界的字段：``description`` / ``language_style`` 收字符串，
    ``assigned_world`` / ``avatar_url`` / ``current_poi_id`` 传 ``None`` 即清空。
    ``assigned_world`` 在写入前校验，被拒的补丁不会改动记录。
    """
    record = state.characters.get(character_id)
    if record is None:
        return None
    # Validate before mutating so a rejected binding is a no-op.
    # 先校验再写，绑定被拒时记录保持原样。
    if "assigned_world" in patch:
        assigned_world = _optional_str(patch["assigned_world"])
        _assert_world_exists(assigned_world)
    for key in ("name", "display_name", "persona_doc", "voice_profile",
                "default_emotion", "tags"):
        if key in patch:
            record[key] = patch[key]
    for key in _UPDATABLE_TEXT_FIELDS:
        if key in patch:
            record[key] = _optional_str(patch[key]) or ""
    for key in _UPDATABLE_OPTIONAL_FIELDS:
        if key in patch:
            record[key] = _optional_str(patch[key])
    if "speech_style" in patch:
        record["speech_style"] = _normalise_speech_style(patch["speech_style"])
    record["updated_at"] = now_ts()
    # DictDB: an in-place mutation must be written back to persist.
    # DictDB：原地修改必须显式写回才落盘。
    state.characters[character_id] = record
    return record


def clear_world_bindings(world_id: str) -> int:
    """Clear ``assigned_world`` on every character bound to ``world_id``.

    Called when a world is reset or deleted: the character records and
    their memories stay intact, only the binding is dropped.  Returns
    the number of characters that were bound to the world.
    把所有 ``assigned_world == world_id`` 的角色的绑定清空并落盘。
    世界重置或删除时调用：角色记录与其记忆保留，只解除绑定。
    返回受影响角色数。
    """
    if not world_id:
        return 0
    affected = 0
    for character_id in list(state.characters.keys()):
        record = state.characters.get(character_id)
        if not record or record.get("assigned_world") != world_id:
            continue
        record["assigned_world"] = None
        record["updated_at"] = now_ts()
        # DictDB: explicit write-back is what reaches SQLite.
        # DictDB：显式写回才落到 SQLite。
        state.characters[character_id] = record
        affected += 1
    return affected


def delete(character_id: str) -> bool:
    """Delete a character record by id. 通过 ID 删除人物记录。"""
    return state.characters.pop(character_id, None) is not None


def set_loaded(character_id: str, loaded: bool) -> dict | None:
    """Set the loaded flag on a character. 设置人物的 loaded 标志。"""
    record = state.characters.get(character_id)
    if record is None:
        return None
    was_loaded = bool(record.get("loaded"))
    record["loaded"] = loaded
    record["updated_at"] = now_ts()
    # A1.1 auto-backup trigger: the first load of a character
    # initiates an automatic backup (spec §自动备份策略: 角色首次加载).
    # A1.1 自动备份触发器：角色首次加载时自动备份
    # (规范 §自动备份策略：角色首次加载)。
    if loaded and not was_loaded:
        try:
            from xijian_api.stubs import manual_backups as mb_stub
            mb_stub.notify_first_load(character_id)
        except Exception:  # noqa: BLE001 — trigger must never break load
            pass
    return record


def get_state(character_id: str) -> dict | None:
    """Return the character state, delegating to the A3.2 state stub.

    Kept for backward compatibility with the v1 character state
    endpoints (``affection`` / ``mood`` / ``recent_memory_summary``).
    The A3.2 numeric fields are merged in when present so the old
    endpoint gains them for free.

    返回人物状态，委托给 A3.2 状态存根。
    为与 v1 人物状态端点向后兼容而保留。
    A3.2 数值字段在存在时被合并，以便旧端点免费获得它们。
    """
    record = state.characters.get(character_id)
    if record is None:
        return None
    # Lazy import to avoid a circular dependency at module-load time.
    # 惰性导入以避免模块加载时的循环依赖。
    from xijian_api.stubs import character_state as cs_stub

    summary = cs_stub.summary(character_id) or {}
    return {
        "character_id": character_id,
        # Legacy fields — preserved verbatim so the v1 test suite
        # (``test_character_state_round_trip``) keeps passing.
        # 旧版字段 — 原样保留，以便 v1 测试套件继续通过。
        "affection": 50,
        "mood": "neutral",
        "recent_memory_summary": f"最近的互动：与 {record.get('display_name', '?')} 的若干对话。",
        "updated_at": now_ts(),
        # A3.2 fields — present whenever the character has a state
        # record; absent otherwise so a never-touched character
        # returns the v1 shape exactly.
        # A3.2 字段 — 人物有状态记录时存在；否则不存在，
        # 以便从未被触碰的人物精确返回 v1 形状。
        **(
            {
                "values": summary.get("values"),
                "max": summary.get("max"),
                "status": summary.get("status"),
                "can_dialogue": summary.get("can_dialogue"),
                "active_behavior": summary.get("active_behavior"),
            }
            if summary
            else {}
        ),
    }


def update_state(character_id: str, patch: dict, *, protection_enabled: bool) -> tuple[dict | None, str | None]:
    """Apply ``patch`` to the character state.

    Returns ``(state_record, error_key)``.  When ``protection_enabled``
    is ``False`` the function refuses with ``error_key="protection_disabled"``.

    Legacy fields (``affection`` / ``mood`` / ``recent_memory_summary``)
    are still supported for backward compatibility; numeric A3.2
    fields (``hunger`` / ``thirst`` / ``health`` / ``mood_value``) are
    forwarded to the state stub which performs clamping, log writes,
    and status-machine updates.

    将 ``patch`` 应用到人物状态。
    返回 ``(state_record, error_key)``。当 ``protection_enabled``
    为 ``False`` 时，函数以 ``error_key="protection_disabled"`` 拒绝。
    旧版字段仍受支持以保持向后兼容；数值型 A3.2 字段
    被转发到状态存根，由它执行钳制、日志写入和状态机更新。
    """
    record = state.characters.get(character_id)
    if record is None:
        return None, "not_found"
    if not protection_enabled:
        return None, "protection_disabled"
    # Lazy import — same circular-dependency concern as in get_state.
    # 惰性导入 — 与 get_state 中相同的循环依赖问题。
    from xijian_api.stubs import character_state as cs_stub

    # A3.2 numeric fields.  ``mood_value`` is the v1-friendly name
    # callers can use to set the numeric mood without clashing with
    # the legacy ``mood`` text field.
    # A3.2 数值字段。``mood_value`` 是 v1 友好的名称，
    # 调用者可以用它设置数值情绪而不会与旧版文本 ``mood`` 字段冲突。
    numeric_patch: dict = {}
    for key in ("hunger", "thirst", "health"):
        if key in patch:
            numeric_patch[key] = patch[key]
    if "mood_value" in patch:
        numeric_patch["mood"] = patch["mood_value"]
    if numeric_patch:
        cs_stub.apply_patch(
            character_id,
            numeric_patch,
            reason=patch.get("reason", "dialogue"),
            ref_id=patch.get("ref_id"),
        )

    state_record = get_state(character_id)
    for key in ("affection", "mood", "recent_memory_summary"):
        if key in patch:
            state_record[key] = patch[key]
    state_record["updated_at"] = now_ts()
    return state_record, None


# ---------------------------------------------------------------------------
# Resource field validation 资源字段校验
# ---------------------------------------------------------------------------

#: Animation container formats the stage can load (design §5.5).
#: 舞台可加载的动画容器格式（设计 §5.5）。
VALID_MOTION_FORMATS: frozenset[str] = frozenset({"vrma", "glb", "fbx", "bvh"})

#: Business emotions the stage resolves to model expressions (design §2.4).
#: 舞台解析成模型表情的业务情绪（设计 §2.4）。
BUSINESS_EMOTIONS: tuple[str, ...] = (
    "neutral", "happy", "sad", "angry", "shy", "excited", "tired",
)

#: VRM 1.0 standard expression names (design §2.4).
#: VRM 1.0 标准表情名（设计 §2.4）。
VRM_EXPRESSIONS: frozenset[str] = frozenset({
    "happy", "angry", "sad", "relaxed", "surprised",
    "aa", "ih", "ou", "ee", "oh",
    "blink", "blinkLeft", "blinkRight",
    "lookUp", "lookDown", "lookLeft", "lookRight", "neutral",
})

#: Handwriting statuses reachable through the API this release (design §5.7).
#: 本版本 API 允许的笔迹状态（设计 §5.7）。
ALLOWED_HANDWRITING_STATUSES: frozenset[str] = frozenset({"disabled"})


def _url_or_path_suffix(ref: Any) -> str | None:
    """Return the lower-case file suffix of a path or URL.

    返回路径或 URL 的小写文件扩展名（不含点），没有则返回 ``None``。
    """
    if not isinstance(ref, str) or not ref.strip():
        return None
    leaf = ref.strip().split("?", 1)[0].rsplit("/", 1)[-1]
    if "." not in leaf:
        return None
    return leaf.rsplit(".", 1)[-1].lower() or None


def _storage_base_path() -> Path:
    """Resolve the storage root the same way the API config does.

    按 API 配置相同的方式解析存储根目录。
    ``XIJIAN_DATA_DIR`` wins over the TOML ``storage.base_dir``; a
    config that fails to parse falls back to the documented default so
    a file probe can never raise.

    ``XIJIAN_DATA_DIR`` 优先于 TOML 的 ``storage.base_dir``；配置解析失败时
    回落到文档默认值，保证文件探测不会抛异常。
    """
    try:
        from xijian_api.config import Config

        return Config.from_env().storage.base_path
    except Exception:  # noqa: BLE001 — a probe must never explode
        base = (
            os.environ.get("XIJIAN_DATA_DIR")
            or "~/Library/Application Support/XiJian/Core"
        )
        return Path(os.path.expanduser(base))


def _normalise_motion_format(raw: Any, animation_ref: Any) -> str | None:
    """Validate ``format``; infer it from ``animation_ref`` when omitted.

    校验 ``format``；省略时从 ``animation_ref`` 的扩展名推断。
    Unrecognised values raise :class:`CharacterError` with
    ``code="invalid_motion_format"``.
    非法值抛 ``code="invalid_motion_format"`` 的 :class:`CharacterError`。
    """
    if raw is None:
        suffix = _url_or_path_suffix(animation_ref)
        return suffix if suffix in VALID_MOTION_FORMATS else None
    if not isinstance(raw, str) or raw.strip().lower() not in VALID_MOTION_FORMATS:
        raise CharacterError(
            "format must be one of %s, got %r" % (sorted(VALID_MOTION_FORMATS), raw),
            code="invalid_motion_format",
            param="format",
        )
    return raw.strip().lower()


def _normalise_duration_ms(raw: Any, *, default: int = 0) -> int:
    """Validate a non-negative integer duration. 校验非负整数时长。"""
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise CharacterError(
            "duration_ms must be an integer >= 0, got %r" % (raw,),
            code="invalid_duration_ms",
            param="duration_ms",
        )
    return raw


def _normalise_trigger_tags(raw: Any, *, default: list[str] | None = None) -> list[str]:
    """Validate a list of non-empty trigger tags. 校验非空字符串组成的触发标签列表。"""
    if raw is None:
        return list(default or [])
    if not isinstance(raw, list):
        raise CharacterError(
            "trigger_tags must be a list of strings, got %r" % (raw,),
            code="invalid_trigger_tags",
            param="trigger_tags",
        )
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise CharacterError(
                "trigger_tags entries must be non-empty strings, got %r" % (item,),
                code="invalid_trigger_tags",
                param="trigger_tags",
            )
        out.append(item.strip())
    return out


def _normalise_priority(raw: Any, *, default: int = 0) -> int:
    """Validate an integer priority. 校验整数优先级。"""
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise CharacterError(
            "priority must be an integer, got %r" % (raw,),
            code="invalid_priority",
            param="priority",
        )
    return raw


def _normalise_loop(raw: Any, *, default: bool = False) -> bool:
    """Validate a boolean loop flag. 校验布尔循环标志。"""
    if raw is None:
        return default
    if not isinstance(raw, bool):
        raise CharacterError(
            "loop must be a boolean, got %r" % (raw,),
            code="invalid_loop",
            param="loop",
        )
    return raw


def _normalise_rig_meta(raw: Any) -> dict | None:
    """Validate ``rig_meta`` against the A3.1 shape (design §5.5).

    按 A3.1 形状校验 ``rig_meta``（设计 §5.5）。
    ``None`` stays ``None``; a dict may carry ``expression_map`` /
    ``bone_map`` as dicts and ``blendshape_names`` as a list of strings.
    Anything else raises ``code="invalid_rig_meta"`` so a malformed
    payload is a 400 instead of being stored verbatim.
    ``None`` 原样保留；dict 内 ``expression_map`` / ``bone_map`` 必须是
    dict、``blendshape_names`` 必须是字符串列表。其余结构抛
    ``code="invalid_rig_meta"``，让错形状变成 400 而不是原样落盘。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CharacterError(
            "rig_meta must be an object or null, got %r" % (raw,),
            code="invalid_rig_meta",
            param="rig_meta",
        )
    out = dict(raw)
    for key in ("expression_map", "bone_map"):
        if key in out:
            value = out[key]
            if not isinstance(value, dict) or any(
                not isinstance(k, str) or not isinstance(v, str)
                for k, v in value.items()
            ):
                raise CharacterError(
                    "rig_meta.%s must be an object of string values" % key,
                    code="invalid_rig_meta",
                    param=key,
                )
    if "blendshape_names" in out:
        names = out["blendshape_names"]
        if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
            raise CharacterError(
                "rig_meta.blendshape_names must be a list of strings",
                code="invalid_rig_meta",
                param="blendshape_names",
            )
    return out


def _normalise_handwriting_status(raw: Any, *, default: str = "disabled") -> str:
    """Validate the handwriting status; only ``disabled`` is accepted.

    校验笔迹状态；本阶段只接受 ``disabled``（设计 §5.7）。
    """
    if raw is None:
        return default
    if not isinstance(raw, str) or raw not in ALLOWED_HANDWRITING_STATUSES:
        raise CharacterError(
            "handwriting status is limited to %s in this release, got %r"
            % (sorted(ALLOWED_HANDWRITING_STATUSES), raw),
            code="handwriting_disabled",
            param="status",
        )
    return raw


def _normalise_voice_engine(raw: Any, *, default: str = "tts_engine_v1") -> str:
    """Validate the TTS engine name. 校验 TTS 引擎名。"""
    if raw is None:
        return default
    if not isinstance(raw, str) or not raw.strip():
        raise CharacterError(
            "engine must be a non-empty string, got %r" % (raw,),
            code="invalid_engine",
            param="engine",
        )
    return raw.strip()


def _normalise_params_json(raw: Any) -> Any:
    """Accept engine params as an object, a JSON string, or null.

    引擎参数接受对象、JSON 字符串或 null（规格列名为 ``params_json``）。
    """
    if raw is None or isinstance(raw, dict) or isinstance(raw, str):
        return raw
    raise CharacterError(
        "params_json must be an object, a JSON string, or null, got %r" % (raw,),
        code="invalid_params_json",
        param="params_json",
    )


def _normalise_is_default(raw: Any) -> bool:
    """Validate the default-voice flag as a boolean. 把默认语音标志校验为布尔。"""
    if not isinstance(raw, bool):
        raise CharacterError(
            "is_default must be a boolean, got %r" % (raw,),
            code="invalid_is_default",
            param="is_default",
        )
    return raw


def _persist_resource_bucket(db: Any, character_id: str, bucket: dict) -> None:
    """Write a nested resource bucket back to its DictDB bucket.

    把嵌套资源桶显式写回对应 DictDB 桶。
    Mutating the nested dict only touches the in-process cache; an
    explicit assignment is what reaches SQLite.  An emptied bucket drops
    the top-level key instead of keeping an empty shell.

    只改嵌套字典只动到进程内缓存，显式赋值才落到 SQLite。桶被清空时
    删掉顶层键，不留空壳。
    """
    if bucket:
        db[character_id] = bucket
    else:
        db.pop(character_id, None)


# -------------------------------------------------------------------------
# A3-01 Resource table CRUD helpers  A3-01 资源表增删改查辅助函数
#
# Six resource tables store per-character asset metadata:
# 六个资源表存储每角色资产元数据：
#   character_models        — {character_id: {model_id, model_url, format, ...}}
#   character_motions       — {character_id: {motion_id, animation_ref, ...}}
#   character_voices        — {character_id: {voice_id, profile_ref, ...}}
#   character_handwritings  — {character_id: {handwriting_id, style_ref, ...}}
#   character_styles        — {character_id: {style_id, art_style_ref, ...}}
#   character_asset_cache   — {character_id: {asset_key, cached_data, ...}}
#
# Each bucket is keyed by character_id.  The value is a dict whose keys
# are resource ids (or asset keys for the cache).  CRUD follows the same
# pattern used by the other stubs: create via allocate-id + store, list by
# character, get by id, update via patch, delete by id.
# 每个桶以 character_id 为键。值是字典，其键为资源 id (或缓存的资产键)。
# CRUD 遵循其他存根使用的相同模式：通过分配 ID + 存储创建，按角色列出，
# 按 ID 获取，通过补丁更新，按 ID 删除。
# -------------------------------------------------------------------------


# ---- character_models ------------------------------------------------------

#: Valid model kinds per A3.1 §数据模型.
#: A3.1 §数据模型 规定的有效模型类型。
VALID_MODEL_KINDS: frozenset[str] = frozenset({"vrm", "fbx", "glb", "sprite"})


def create_model(character_id: str, payload: dict) -> dict:
    """Create a new character model record. 创建新的人物模型记录。

    Accepts both the legacy fields (``model_url`` / ``format``) and the
    A3.1 spec fields (``kind`` / ``file_path`` / ``texture_paths`` /
    ``rig_meta`` / ``version`` / ``is_active``).  ``kind`` is validated
    against :data:`VALID_MODEL_KINDS` and ``rig_meta`` against
    :func:`_normalise_rig_meta`; ``is_active`` defaults to 0 and
    setting a model active clears the others.

    同时接受旧版字段（``model_url`` / ``format``）与 A3.1 规格字段
    （``kind`` / ``file_path`` / ``texture_paths`` / ``rig_meta`` /
    ``version`` / ``is_active``）。``kind`` 按 :data:`VALID_MODEL_KINDS`
    校验，``rig_meta`` 按 :func:`_normalise_rig_meta` 校验；
    ``is_active`` 默认 0，激活一个模型会清掉同角色的其他激活项。
    """
    kind = payload.get("kind", payload.get("format", "glb"))
    if kind not in VALID_MODEL_KINDS:
        raise ValueError(
            "kind must be one of %s, got %r" % (sorted(VALID_MODEL_KINDS), kind)
        )
    rig_meta = _normalise_rig_meta(payload.get("rig_meta"))
    mid = gen_character_id()  # reuse id generator 重用 ID 生成器
    bucket = state.character_models.setdefault(character_id, {})
    is_active = bool(payload.get("is_active", False))
    if is_active:
        _clear_active_models(character_id)
    record = {
        "id": mid,
        "character_id": character_id,
        "object": "character.model",
        "name": payload.get("name", "Unnamed Model"),
        "model_url": payload.get("model_url", ""),
        "format": kind,
        "kind": kind,
        "file_path": payload.get("file_path", payload.get("model_url", "")),
        "texture_paths": list(payload.get("texture_paths", [])),
        "rig_meta": rig_meta,
        "version": int(payload.get("version", 1) or 1),
        "is_active": 1 if is_active else 0,
        "tags": list(payload.get("tags", [])),
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    bucket[mid] = record
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    state.character_models[character_id] = bucket
    return record


def _clear_active_models(character_id: str) -> None:
    """Set ``is_active=0`` on every model of the character."""
    for record in (state.character_models.get(character_id, {}) or {}).values():
        record["is_active"] = 0


def set_active_model(character_id: str, model_id: str) -> dict | None:
    """Mark one model as active, clearing the others (US-A3.1-01)."""
    bucket = state.character_models.get(character_id, {})
    record = bucket.get(model_id)
    if record is None:
        return None
    _clear_active_models(character_id)
    record["is_active"] = 1
    record["updated_at"] = now_ts()
    return record


def get_active_model(character_id: str) -> dict | None:
    """Return the character's active model, or ``None``."""
    for record in (state.character_models.get(character_id, {}) or {}).values():
        if record.get("is_active"):
            return dict(record)
    return None


def auto_load_active_models() -> dict:
    """A3.1 startup scan: mark loaded every character that has an
    ``is_active=1`` model.

    Per the spec's 加载策略 (“启动时：仅加载 is_active=1 的模型 + 默认
    声音 + 默认风格”), the core startup path calls this after seeding so
    characters with an active model are immediately available without
    a manual ``POST .../load``.  Returns a summary of characters whose
    ``loaded`` flag flipped to ``True``.
    """
    loaded: list[str] = []
    for character_id in list(state.characters.keys()):
        if get_active_model(character_id) is None:
            continue
        record = state.characters.get(character_id)
        if record is not None and not record.get("loaded"):
            record["loaded"] = True
            record["updated_at"] = now_ts()
            loaded.append(character_id)
    return {"loaded": loaded, "count": len(loaded)}


def get_generation_references(character_id: str) -> dict:
    """A3.1 跨模态一致性: collect pose / motion / voice references.

    Returns a dict with the reference resources the image / video
    generation backends should inject to keep cross-modal consistency:

    * ``pose_image`` — the character's cached ``pose_image`` asset
      (``character_asset_cache`` with ``asset_kind='pose_image'``),
      falling back to the active model's first texture.
    * ``motion_clip`` — the first motion in the character's motion
      library (used as the video-generation reference clip).
    * ``voice_ref`` — the default voice sample path.
    * ``texture`` — the active model's first texture path.

    Cache-served references bump ``hit_count`` / ``last_hit_at`` on the
    asset record (design §5.5) and are written back explicitly.

    All values are ``None`` when the character has no such asset, so
    callers can treat the dict as “inject what's present”.
    由缓存提供的引用会更新资产记录上的 ``hit_count`` / ``last_hit_at``
    （设计 §5.5）并显式写回。没有对应资产时值为 ``None``，调用方可按
    「有就注入」处理。
    """
    pose_image = None
    texture = None
    hits: list[str] = []
    cache = state.character_asset_cache.get(character_id, {}) or {}
    for asset_key, asset in cache.items():
        kind = asset.get("asset_kind") or asset.get("kind")
        if kind == "pose_image" and pose_image is None:
            pose_image = asset.get("data") or asset.get("asset_ref")
            if asset_key not in hits:
                hits.append(asset_key)
        if kind == "texture" and texture is None:
            texture = asset.get("data") or asset.get("asset_ref")
            if asset_key not in hits:
                hits.append(asset_key)

    active_model = get_active_model(character_id)
    if pose_image is None and active_model:
        textures = active_model.get("texture_paths") or []
        if textures:
            pose_image = textures[0]
    if texture is None and active_model:
        textures = active_model.get("texture_paths") or []
        if textures:
            texture = textures[0]

    if hits:
        # ``cache`` is the live nested dict; mutate then write back so
        # the hit counters reach SQLite.
        # ``cache`` 是活的嵌套字典；改完写回才把命中计数落到 SQLite。
        stamp = now_ts()
        for asset_key in hits:
            asset = cache.get(asset_key)
            if not isinstance(asset, dict):
                continue
            asset["hit_count"] = int(asset.get("hit_count", 0) or 0) + 1
            asset["last_hit_at"] = stamp
        state.character_asset_cache[character_id] = cache

    motions = list((state.character_motions.get(character_id, {}) or {}).values())
    motion_clip = None
    if motions:
        first = motions[0]
        motion_clip = first.get("file_path") or first.get("animation_ref")

    voice_ref = None
    voices = list((state.character_voices.get(character_id, {}) or {}).values())
    for voice in voices:
        if voice.get("is_default") or voice_ref is None:
            voice_ref = voice.get("voice_ref_path") or voice.get("profile_ref")

    return {
        "character_id": character_id,
        "pose_image": pose_image,
        "motion_clip": motion_clip,
        "voice_ref": voice_ref,
        "texture": texture,
    }


def list_models(character_id: str) -> list[dict]:
    """List all models for a character. 列出一个角色的所有模型。"""
    bucket = state.character_models.get(character_id, {})
    return list(bucket.values())


def get_model(character_id: str, model_id: str) -> dict | None:
    """Get a specific model record. 获取特定的模型记录。"""
    bucket = state.character_models.get(character_id, {})
    return bucket.get(model_id)


def update_model(character_id: str, model_id: str, patch: dict) -> dict | None:
    """Update a model record with patch fields. 用补丁字段更新模型记录。

    ``kind`` and ``rig_meta`` are validated before anything is written,
    so a rejected patch leaves the record untouched (design §5.5).
    ``kind`` 与 ``rig_meta`` 在写任何字段之前校验，被拒的补丁不会改动记录
    （设计 §5.5）。
    """
    bucket = state.character_models.get(character_id, {})
    record = bucket.get(model_id)
    if record is None:
        return None
    if "kind" in patch and patch["kind"] not in VALID_MODEL_KINDS:
        raise ValueError(
            "kind must be one of %s, got %r" % (sorted(VALID_MODEL_KINDS), patch["kind"])
        )
    rig_meta = _normalise_rig_meta(patch["rig_meta"]) if "rig_meta" in patch else None
    for key in ("name", "model_url", "format", "tags", "kind", "file_path",
                "texture_paths", "version"):
        if key in patch:
            record[key] = patch[key]
    if "rig_meta" in patch:
        record["rig_meta"] = rig_meta
    if "is_active" in patch:
        if patch["is_active"]:
            _clear_active_models(character_id)
            record["is_active"] = 1
        else:
            record["is_active"] = 0
    record["format"] = record.get("kind", record.get("format"))
    record["updated_at"] = now_ts()
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    bucket[model_id] = record
    state.character_models[character_id] = bucket
    return record


def probe_model_file(character_id: str, model_id: str) -> dict | None:
    """Report whether a model's ``file_path`` exists on disk (design §5.5).

    报告模型 ``file_path`` 在磁盘上是否存在（设计 §5.5）。
    Creation deliberately does not check the file (it may not have been
    written yet); the WebUI calls this probe to show “file missing”.
    Relative paths resolve against ``storage.base_dir``; ``http(s)``
    URLs are reported as ``remote`` with ``exists=None`` because they
    cannot be stat'ed locally.

    创建时刻意不校验文件（可能还没落盘）；WebUI 调用本探测提示「文件缺失」。
    相对路径按 ``storage.base_dir`` 解析；``http(s)`` URL 无法本地 stat，
    返回 ``remote=True``、``exists=None``。
    """
    record = get_model(character_id, model_id)
    if record is None:
        return None
    raw_path = record.get("file_path") or record.get("model_url") or ""
    info: dict[str, Any] = {
        "character_id": character_id,
        "model_id": model_id,
        "file_path": raw_path,
        "remote": False,
        "exists": False,
        "size": None,
        "extension": None,
    }
    if isinstance(raw_path, str) and raw_path.startswith(("http://", "https://")):
        info["remote"] = True
        info["exists"] = None
        suffix = _url_or_path_suffix(raw_path)
        info["extension"] = f".{suffix}" if suffix else None
        return info
    if not raw_path:
        return info
    path = Path(str(raw_path)).expanduser()
    if not path.is_absolute():
        path = _storage_base_path() / path
    info["extension"] = path.suffix.lower() or None
    try:
        if path.is_file():
            info["exists"] = True
            info["size"] = path.stat().st_size
    except OSError:
        # An unreadable parent directory is “cannot prove it exists”.
        # 父目录不可读时只能算「无法证明存在」。
        pass
    return info


def resolve_expressions(character_id: str, model_id: str) -> dict | None:
    """Resolve business emotions to model expressions (design §5.5).

    把业务情绪解析成模型表情名（设计 §5.5）。
    Uses ``rig_meta.expression_map`` first; a business emotion missing
    from the map falls back to a same-name VRM expression when one
    exists, otherwise it is reported as unmapped so the WebUI can say
    “this model lacks a shy expression”.

    先查 ``rig_meta.expression_map``；缺项时按同名直连 VRM 标准表情，
    同名也没有则列入 ``unmapped``，WebUI 据此提示「这个模型缺少 shy 表情」。
    """
    record = get_model(character_id, model_id)
    if record is None:
        return None
    rig_meta = record.get("rig_meta")
    expression_map: dict[str, str] = {}
    if isinstance(rig_meta, dict) and isinstance(rig_meta.get("expression_map"), dict):
        expression_map = {
            str(k): str(v) for k, v in rig_meta["expression_map"].items()
            if isinstance(k, str) and isinstance(v, str)
        }
    resolved: dict[str, str | None] = {}
    sources: dict[str, str | None] = {}
    unmapped: list[str] = []
    for emotion in BUSINESS_EMOTIONS:
        mapped = expression_map.get(emotion)
        if isinstance(mapped, str) and mapped.strip():
            resolved[emotion] = mapped
            sources[emotion] = "rig_meta"
        elif emotion in VRM_EXPRESSIONS:
            resolved[emotion] = emotion
            sources[emotion] = "same_name"
        else:
            resolved[emotion] = None
            sources[emotion] = None
            unmapped.append(emotion)
    return {
        "character_id": character_id,
        "model_id": model_id,
        "business_emotions": list(BUSINESS_EMOTIONS),
        "expression_map": expression_map,
        "resolved": resolved,
        "sources": sources,
        "unmapped": unmapped,
        "vrm_expressions": sorted(VRM_EXPRESSIONS),
    }


def delete_model(character_id: str, model_id: str) -> bool:
    """Delete a model record by id. 通过 ID 删除模型记录。"""
    bucket = state.character_models.get(character_id, {})
    removed = bucket.pop(model_id, None) is not None
    if removed:
        _persist_resource_bucket(state.character_models, character_id, bucket)
    return removed


# ---- character_motions -----------------------------------------------------

def create_motion(character_id: str, payload: dict) -> dict:
    """Create a new character motion record. 创建新的人物动作记录。

    Stores the A3.1 spec fields (design §5.5): ``format`` against
    :data:`VALID_MOTION_FORMATS` (inferred from ``animation_ref`` when
    omitted), ``duration_ms`` (integer ≥ 0), ``trigger_tags``
    (non-empty strings such as ``emotion:happy`` / ``gesture:greeting``),
    ``priority`` (integer, default 0) and ``loop`` (boolean).

    保存 A3.1 规格字段（设计 §5.5）：``format`` 按
    :data:`VALID_MOTION_FORMATS` 校验（省略时从 ``animation_ref`` 推断），
    ``duration_ms``（≥ 0 的整数）、``trigger_tags``（``emotion:happy`` /
    ``gesture:greeting`` 这类非空字符串）、``priority``（整数，默认 0）、
    ``loop``（布尔）。非法值抛 :class:`CharacterError`。
    """
    animation_ref = payload.get("animation_ref", "")
    record = {
        "id": gen_character_id(),
        "character_id": character_id,
        "object": "character.motion",
        "name": payload.get("name", "Unnamed Motion"),
        "animation_ref": animation_ref,
        "format": _normalise_motion_format(payload.get("format"), animation_ref),
        "duration_ms": _normalise_duration_ms(payload.get("duration_ms")),
        "trigger_tags": _normalise_trigger_tags(payload.get("trigger_tags")),
        "priority": _normalise_priority(payload.get("priority")),
        "loop": _normalise_loop(payload.get("loop")),
        "tags": list(payload.get("tags", [])),
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    mid = record["id"]
    bucket = state.character_motions.setdefault(character_id, {})
    bucket[mid] = record
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    state.character_motions[character_id] = bucket
    return record


def list_motions(character_id: str) -> list[dict]:
    """List all motions for a character. 列出一个角色的所有动作。"""
    bucket = state.character_motions.get(character_id, {})
    return list(bucket.values())


def get_motion(character_id: str, motion_id: str) -> dict | None:
    """Get a specific motion record. 获取特定的动作记录。"""
    bucket = state.character_motions.get(character_id, {})
    return bucket.get(motion_id)


def update_motion(character_id: str, motion_id: str, patch: dict) -> dict | None:
    """Update a motion record with patch fields. 用补丁字段更新动作记录。

    Whitelist mirrors :func:`create_motion` (design §5.5).  Every field
    is validated before anything is written, so a rejected patch leaves
    the record untouched.

    白名单与 :func:`create_motion` 一致（设计 §5.5）。所有字段在写入前校验，
    被拒的补丁不会改动记录。
    """
    bucket = state.character_motions.get(character_id, {})
    record = bucket.get(motion_id)
    if record is None:
        return None
    normalised: dict[str, Any] = {}
    if "name" in patch:
        normalised["name"] = patch["name"]
    if "animation_ref" in patch:
        normalised["animation_ref"] = patch["animation_ref"]
    if "tags" in patch:
        normalised["tags"] = list(patch["tags"])
    if "format" in patch:
        normalised["format"] = _normalise_motion_format(
            patch["format"],
            patch.get("animation_ref", record.get("animation_ref")),
        )
    if "duration_ms" in patch:
        normalised["duration_ms"] = _normalise_duration_ms(patch["duration_ms"])
    if "trigger_tags" in patch:
        normalised["trigger_tags"] = _normalise_trigger_tags(patch["trigger_tags"])
    if "priority" in patch:
        normalised["priority"] = _normalise_priority(patch["priority"])
    if "loop" in patch:
        normalised["loop"] = _normalise_loop(patch["loop"])
    record.update(normalised)
    record["updated_at"] = now_ts()
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    bucket[motion_id] = record
    state.character_motions[character_id] = bucket
    return record


def delete_motion(character_id: str, motion_id: str) -> bool:
    """Delete a motion record by id. 通过 ID 删除动作记录。"""
    bucket = state.character_motions.get(character_id, {})
    removed = bucket.pop(motion_id, None) is not None
    if removed:
        _persist_resource_bucket(state.character_motions, character_id, bucket)
    return removed


# ---- character_voices ------------------------------------------------------

def create_voice(character_id: str, payload: dict) -> dict:
    """Create a new character voice record. 创建新的人物语音记录。

    Accepts both the legacy ``profile_ref`` field and the A3.1 spec
    fields (``engine`` / ``voice_ref_path`` / ``params_json`` /
    ``is_default``).  Setting ``is_default`` clears the other voices'
    default flag.
    """
    vid = gen_character_id()
    bucket = state.character_voices.setdefault(character_id, {})
    is_default = bool(payload.get("is_default", False))
    if is_default:
        for other in (bucket.values() if bucket else []):
            other["is_default"] = 0
    record = {
        "id": vid,
        "character_id": character_id,
        "object": "character.voice",
        "name": payload.get("name", "Unnamed Voice"),
        "profile_ref": payload.get("profile_ref", payload.get("voice_ref_path", "")),
        "voice_ref_path": payload.get("voice_ref_path", payload.get("profile_ref", "")),
        "engine": payload.get("engine", "tts_engine_v1"),
        "params_json": payload.get("params_json"),
        "is_default": 1 if is_default else 0,
        "tags": list(payload.get("tags", [])),
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    bucket[vid] = record
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    state.character_voices[character_id] = bucket
    return record


def list_voices(character_id: str) -> list[dict]:
    """List all voices for a character. 列出一个角色的所有语音。"""
    bucket = state.character_voices.get(character_id, {})
    return list(bucket.values())


def get_voice(character_id: str, voice_id: str) -> dict | None:
    """Get a specific voice record. 获取特定的语音记录。"""
    bucket = state.character_voices.get(character_id, {})
    return bucket.get(voice_id)


def update_voice(character_id: str, voice_id: str, patch: dict) -> dict | None:
    """Update a voice record with patch fields. 用补丁字段更新语音记录。

    Whitelist covers ``name`` / ``profile_ref`` / ``tags`` plus the
    A3.1 spec fields ``engine`` / ``voice_ref_path`` / ``params_json`` /
    ``is_default`` (design §5.6).  Setting ``is_default=True`` clears
    the other voices' flag exactly like :func:`create_voice`.

    白名单包含 ``name`` / ``profile_ref`` / ``tags`` 与 A3.1 规格字段
    ``engine`` / ``voice_ref_path`` / ``params_json`` / ``is_default``
    （设计 §5.6）。``is_default=True`` 会像 :func:`create_voice` 一样清掉
    同角色其他语音的默认标志。
    """
    bucket = state.character_voices.get(character_id, {})
    record = bucket.get(voice_id)
    if record is None:
        return None
    normalised: dict[str, Any] = {}
    if "name" in patch:
        normalised["name"] = patch["name"]
    # ``profile_ref`` and ``voice_ref_path`` are the legacy / spec names of
    # the same reference: patch one and the other follows unless both are
    # supplied explicitly.
    # ``profile_ref`` 与 ``voice_ref_path`` 是同一引用的旧名 / 规格名：
    # 只传其中一个时另一个跟着改；两个都显式给出时各按各的写。
    if "voice_ref_path" in patch and "profile_ref" not in patch:
        reference = _optional_str(patch["voice_ref_path"]) or ""
        normalised["voice_ref_path"] = reference
        normalised["profile_ref"] = reference
    elif "profile_ref" in patch and "voice_ref_path" not in patch:
        reference = _optional_str(patch["profile_ref"]) or ""
        normalised["profile_ref"] = reference
        normalised["voice_ref_path"] = reference
    else:
        if "profile_ref" in patch:
            normalised["profile_ref"] = patch["profile_ref"]
        if "voice_ref_path" in patch:
            normalised["voice_ref_path"] = _optional_str(patch["voice_ref_path"]) or ""
    if "tags" in patch:
        normalised["tags"] = list(patch["tags"])
    if "engine" in patch:
        normalised["engine"] = _normalise_voice_engine(patch["engine"])
    if "voice_ref_path" in patch:
        normalised["voice_ref_path"] = _optional_str(patch["voice_ref_path"]) or ""
    if "params_json" in patch:
        normalised["params_json"] = _normalise_params_json(patch["params_json"])
    if "is_default" in patch:
        normalised["is_default"] = 1 if _normalise_is_default(patch["is_default"]) else 0
    record.update(normalised)
    if normalised.get("is_default"):
        for other_id, other in bucket.items():
            if other_id != voice_id:
                other["is_default"] = 0
    record["updated_at"] = now_ts()
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    bucket[voice_id] = record
    state.character_voices[character_id] = bucket
    return record


def delete_voice(character_id: str, voice_id: str) -> bool:
    """Delete a voice record by id. 通过 ID 删除语音记录。"""
    bucket = state.character_voices.get(character_id, {})
    removed = bucket.pop(voice_id, None) is not None
    if removed:
        _persist_resource_bucket(state.character_voices, character_id, bucket)
    return removed


# ---- character_handwritings ------------------------------------------------

def create_handwriting(character_id: str, payload: dict) -> dict:
    """Create a new character handwriting record. 创建新的人物笔迹记录。

    Fields follow the A3.1 table (``sample_path`` / ``generated_path`` /
    ``status``) while the feature stays closed: ``status`` is fixed to
    ``disabled`` this release (design §5.7), anything else is rejected
    with ``code="handwriting_disabled"``.

    字段按 A3.1 表补齐（``sample_path`` / ``generated_path`` /
    ``status``），但功能保持不开放：本版本 ``status`` 固定为 ``disabled``
    （设计 §5.7），其他值抛 ``code="handwriting_disabled"``。
    """
    status = _normalise_handwriting_status(payload.get("status"))
    record = {
        "id": gen_character_id(),
        "character_id": character_id,
        "object": "character.handwriting",
        "name": payload.get("name", "Unnamed Handwriting"),
        "style_ref": payload.get("style_ref", ""),
        "sample_path": _optional_str(payload.get("sample_path")) or "",
        "generated_path": _optional_str(payload.get("generated_path")) or "",
        "status": status,
        "tags": list(payload.get("tags", [])),
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    hid = record["id"]
    bucket = state.character_handwritings.setdefault(character_id, {})
    bucket[hid] = record
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    state.character_handwritings[character_id] = bucket
    return record


def list_handwritings(character_id: str) -> list[dict]:
    """List all handwritings for a character. 列出一个角色的所有笔迹。"""
    bucket = state.character_handwritings.get(character_id, {})
    return list(bucket.values())


def get_handwriting(character_id: str, handwriting_id: str) -> dict | None:
    """Get a specific handwriting record. 获取特定的笔迹记录。"""
    bucket = state.character_handwritings.get(character_id, {})
    return bucket.get(handwriting_id)


def update_handwriting(character_id: str, handwriting_id: str, patch: dict) -> dict | None:
    """Update a handwriting record with patch fields. 用补丁字段更新笔迹记录。

    ``sample_path`` / ``generated_path`` are writable; ``status`` is
    validated against :data:`ALLOWED_HANDWRITING_STATUSES` so the record
    can never leave ``disabled`` this release (design §5.7).
    ``sample_path`` / ``generated_path`` 可写；``status`` 按
    :data:`ALLOWED_HANDWRITING_STATUSES` 校验，本版本记录不可能离开
    ``disabled``（设计 §5.7）。
    """
    bucket = state.character_handwritings.get(character_id, {})
    record = bucket.get(handwriting_id)
    if record is None:
        return None
    normalised: dict[str, Any] = {}
    if "name" in patch:
        normalised["name"] = patch["name"]
    if "style_ref" in patch:
        normalised["style_ref"] = patch["style_ref"]
    if "tags" in patch:
        normalised["tags"] = list(patch["tags"])
    if "sample_path" in patch:
        normalised["sample_path"] = _optional_str(patch["sample_path"]) or ""
    if "generated_path" in patch:
        normalised["generated_path"] = _optional_str(patch["generated_path"]) or ""
    if "status" in patch:
        normalised["status"] = _normalise_handwriting_status(patch["status"])
    record.update(normalised)
    record["updated_at"] = now_ts()
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    bucket[handwriting_id] = record
    state.character_handwritings[character_id] = bucket
    return record


def delete_handwriting(character_id: str, handwriting_id: str) -> bool:
    """Delete a handwriting record by id. 通过 ID 删除笔迹记录。"""
    bucket = state.character_handwritings.get(character_id, {})
    removed = bucket.pop(handwriting_id, None) is not None
    if removed:
        _persist_resource_bucket(state.character_handwritings, character_id, bucket)
    return removed


# ---- character_styles ------------------------------------------------------

def create_style(character_id: str, payload: dict) -> dict:
    """Create a new character style record. 创建新的人物风格记录。"""
    sid = gen_character_id()
    bucket = state.character_styles.setdefault(character_id, {})
    record = {
        "id": sid,
        "character_id": character_id,
        "object": "character.style",
        "name": payload.get("name", "Unnamed Style"),
        "art_style_ref": payload.get("art_style_ref", ""),
        "tags": list(payload.get("tags", [])),
        "created_at": now_ts(),
        "updated_at": now_ts(),
    }
    bucket[sid] = record
    state.character_styles[character_id] = bucket
    return record


def list_styles(character_id: str) -> list[dict]:
    """List all styles for a character. 列出一个角色的所有风格。"""
    bucket = state.character_styles.get(character_id, {})
    return list(bucket.values())


def get_style(character_id: str, style_id: str) -> dict | None:
    """Get a specific style record. 获取特定的风格记录。"""
    bucket = state.character_styles.get(character_id, {})
    return bucket.get(style_id)


def update_style(character_id: str, style_id: str, patch: dict) -> dict | None:
    """Update a style record with patch fields. 用补丁字段更新风格记录。"""
    bucket = state.character_styles.get(character_id, {})
    record = bucket.get(style_id)
    if record is None:
        return None
    for key in ("name", "art_style_ref", "tags"):
        if key in patch:
            record[key] = patch[key]
    record["updated_at"] = now_ts()
    bucket[style_id] = record
    state.character_styles[character_id] = bucket
    return record


def delete_style(character_id: str, style_id: str) -> bool:
    """Delete a style record by id. 通过 ID 删除风格记录。"""
    bucket = state.character_styles.get(character_id, {})
    removed = bucket.pop(style_id, None) is not None
    if removed:
        _persist_resource_bucket(state.character_styles, character_id, bucket)
    return removed


# ---- character_asset_cache -------------------------------------------------

def set_asset_cache(character_id: str, asset_key: str, payload: dict) -> dict:
    """Set a cached asset value. 设置缓存的资产值。

    The record carries the spec's ``asset_kind`` / ``asset_ref`` /
    ``hit_count`` / ``last_hit_at`` columns (design §5.5).  ``asset_kind``
    is normalised from either ``asset_kind`` or the legacy ``kind`` key
    so :func:`get_generation_references` no longer misses it; hit
    counters survive a refresh of the same key.
    记录带规格的 ``asset_kind`` / ``asset_ref`` / ``hit_count`` /
    ``last_hit_at`` 列（设计 §5.5）。``asset_kind`` 由 ``asset_kind`` 或旧版
    ``kind`` 键归一写入，:func:`get_generation_references` 因此不再漏读；
    同一键刷新时命中计数保留。
    """
    bucket = state.character_asset_cache.setdefault(character_id, {})
    existing = bucket.get(asset_key) or {}
    record = {
        "character_id": character_id,
        "asset_key": asset_key,
        "object": "character.asset_cache",
        "asset_kind": payload.get("asset_kind", payload.get("kind")),
        "asset_ref": payload.get("asset_ref", payload.get("data")),
        "data": payload.get("data", payload.get("asset_ref")),
        "mime_type": payload.get("mime_type", ""),
        "size_bytes": payload.get("size_bytes"),
        "hit_count": int(existing.get("hit_count", 0) or 0),
        "last_hit_at": existing.get("last_hit_at"),
        "cached_at": now_ts(),
    }
    bucket[asset_key] = record
    # DictDB: explicit write-back is what reaches SQLite.
    # DictDB：显式写回才落到 SQLite。
    state.character_asset_cache[character_id] = bucket
    return record


def get_asset_cache(character_id: str, asset_key: str) -> dict | None:
    """Get a cached asset by key. 通过键获取缓存的资产。"""
    bucket = state.character_asset_cache.get(character_id, {})
    return bucket.get(asset_key)


def list_asset_cache(character_id: str) -> list[dict]:
    """List all cached assets for a character. 列出一个角色的所有缓存资产。"""
    bucket = state.character_asset_cache.get(character_id, {})
    return list(bucket.values())


def delete_asset_cache(character_id: str, asset_key: str) -> bool:
    """Delete a cached asset by key. 通过键删除缓存的资产。"""
    bucket = state.character_asset_cache.get(character_id, {})
    removed = bucket.pop(asset_key, None) is not None
    if removed:
        _persist_resource_bucket(state.character_asset_cache, character_id, bucket)
    return removed


def clear_asset_cache(character_id: str) -> int:
    """Clear all cached assets for a character; returns count removed.
    清除角色的所有缓存资产；返回移除数量。
    """
    bucket = state.character_asset_cache.pop(character_id, {})
    return len(bucket)


__all__ = [
    "DEFAULT_CHARACTER_ID",
    "CharacterError",
    "seed_default", "create", "list_all", "get",
    "update", "delete", "set_loaded", "get_state", "update_state",
    "clear_world_bindings",
    # A3-01 resource table CRUD
    "create_model", "list_models", "get_model", "update_model", "delete_model",
    "set_active_model", "get_active_model", "auto_load_active_models",
    "get_generation_references",
    "VALID_MODEL_KINDS",
    "create_motion", "list_motions", "get_motion", "update_motion", "delete_motion",
    "create_voice", "list_voices", "get_voice", "update_voice", "delete_voice",
    "create_handwriting", "list_handwritings", "get_handwriting", "update_handwriting", "delete_handwriting",
    "create_style", "list_styles", "get_style", "update_style", "delete_style",
    "set_asset_cache", "get_asset_cache", "list_asset_cache", "delete_asset_cache", "clear_asset_cache",
    # §5.5 / §5.6 / §5.7 validation + inspection helpers
    "VALID_MOTION_FORMATS",
    "BUSINESS_EMOTIONS",
    "VRM_EXPRESSIONS",
    "ALLOWED_HANDWRITING_STATUSES",
    "probe_model_file", "resolve_expressions",
]