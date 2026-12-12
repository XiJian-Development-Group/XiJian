"""Dialogue-style reference — per-character few-shot style profiles.
对话风格参考 — 每角色一份的 few-shot 风格档案。

``speech_style`` states what a character must *not* say (hard rules); this
module provides the soft demonstration: a Markdown style document, word
lists, and real dialogue samples the model can imitate.  Both layers are
injected together during chat, with ``forbidden_words`` unioned into
``speech_style.banned_phrases`` and ``catchphrases`` into ``quirks``.

``speech_style`` 是「不许说什么」的硬约束；本模块提供软示范：一份
Markdown 风格文档、词表，以及可供模型模仿的真实对话样例。两层在聊天时
叠加注入，``forbidden_words`` 与 ``speech_style.banned_phrases`` 取并集，
``catchphrases`` 与 ``quirks`` 取并集。

Storage lives in :data:`xijian_api.stubs.state.character_style_profiles`
(one DictDB record per character).  The record shape follows design §5.4::

    style_profile = {
      "character_id": str,
      "style_doc": str,                 # Markdown: overall speaking style
      "forbidden_words": [str],         # words the character never says
      "catchphrases": [str],            # verbal tics
      "samples": [                      # standard dialogue samples
        {"id": "dgs_<12hex>", "user": str, "assistant": str,
         "scene": str, "reviewed": bool, "created_at": int}
      ],
      "min_samples": 8,                 # AC-1: >= 8 reviewed samples
      "enabled": bool,
      "updated_at": int,
    }

Injection is selected by the remaining token budget (design §5.4):

============ ====================================================== ==========
Tier         Content                                                Budget
============ ====================================================== ==========
``full``     full ``style_doc`` + up to 12 reviewed samples         <= 1200
``compact``  first 400 chars of ``style_doc`` + 3 samples           <= 400
``minimal``  ``forbidden_words`` + ``catchphrases`` only            <= 120
============ ====================================================== ==========

Token counts use the same character-based estimate as
:func:`xijian_api.stubs.memory._estimate_tokens` (chars / 4, rounded up);
no tokenizer dependency is introduced.  Samples are returned as
``user`` / ``assistant`` message pairs — few-shot imitation beats a prose
description, and the chat pipeline splices them into the message list
rather than into the system string.

token 估算沿用 :func:`xijian_api.stubs.memory._estimate_tokens` 的做法
（字符数 / 4，向上取整），不引入 tokenizer 依赖。样例以
``user`` / ``assistant`` 消息对返回，由聊天管线插入消息列表，而不是塞进
system 字符串。

AC-2 (review gate): a profile may only be ``enabled`` when at least
``min_samples`` samples carry ``reviewed=True``; otherwise
:class:`DialogueStyleError` with ``code="insufficient_samples"`` is raised
and the route answers 400.  Generated samples are always
``reviewed=False`` and never enter the injection pool until a human
reviews them.

AC-2（review 门禁）：只有已 review 的样例达到 ``min_samples`` 时档案才能
``enabled``，否则抛 ``code="insufficient_samples"`` 的
:class:`DialogueStyleError`，路由返回 400。自动生成的样例如一律
``reviewed=False``，人工 review 之前不会进入注入池。
"""

from __future__ import annotations

import copy
import json
import re
import threading
from typing import Any, Callable

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_dialogue_sample_id
from xijian_api.utils.time import now_ts


#: AC-1 — minimum number of reviewed samples before a profile may be enabled.
#: AC-1 — 档案启用前所需的最少已 review 样例数。
DEFAULT_MIN_SAMPLES = 8

#: Upper bounds that keep a single record cheap to persist and inject.
#: 单条记录的上限，避免落盘与注入体量失控。
MAX_TOTAL_SAMPLES = 200
MAX_STYLE_DOC_CHARS = 20_000
MAX_SAMPLE_TEXT_CHARS = 8_000
MAX_WORD_ITEMS = 100
MAX_WORD_CHARS = 64
MAX_SCENE_CHARS = 40
MAX_MIN_SAMPLES = 50

#: Injection tier caps and per-tier content limits (design §5.4).
#: 注入档位上限与各档内容限制（设计 §5.4）。
FULL_TIER_TOKENS = 1200
COMPACT_TIER_TOKENS = 400
MINIMAL_TIER_TOKENS = 120
FULL_SAMPLE_LIMIT = 12
COMPACT_SAMPLE_LIMIT = 3
COMPACT_STYLE_DOC_CHARS = 400

#: Default scene tag for samples that arrive without one.
#: 未带场景标签的样例使用的默认场景。
DEFAULT_SCENE = "日常"

#: Number of samples the generator asks the model for (AC-1 baseline).
#: 生成器向模型索取的样例轮数（AC-1 基线）。
GENERATION_SAMPLE_COUNT = 8

#: Fallback model id — ``stub-model`` resolves through the configured
#: default chain, which is the mock backend on a test / local-dev config.
#: 兜底模型 ID —— ``stub-model`` 走配置的默认后端链，在测试 / 本地开发
#: 配置下即 mock 后端。
DEFAULT_GENERATION_MODEL = "stub-model"

_CHARS_PER_TOKEN = 4

#: Guards against two concurrent generator runs for the same character
#: appending duplicate sample sets.  Module-level by design (single
#: process, no persistence needed) and cleared by
#: :func:`reset_for_testing`.
#: 防止同一角色并发生成两次、写入两套重复样例。模块级状态（单进程即可，
#: 无需持久化），由 :func:`reset_for_testing` 清除。
_generation_inflight: set[str] = set()
_generation_lock = threading.Lock()


class DialogueStyleError(ValueError):
    """Raised on dialogue-style validation errors.
    对话风格校验失败时抛出。

    ``code`` / ``param`` / ``status`` are stable identifiers: the route
    layer copies them verbatim into the API error envelope, and clients /
    tests branch on them.
    ``code`` / ``param`` / ``status`` 是稳定标识：路由层原样复制进 API
    错误信封，客户端与测试据此分支。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "dialogue_style_error",
        param: str | None = None,
        status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param
        self.status = status


def estimate_tokens(text: str) -> int:
    """Best-effort token estimate for ``text`` (chars / 4, rounded up).

    对 ``text`` 的尽力 token 估算（字符数 / 4，向上取整）。

    Mirrors :func:`xijian_api.stubs.memory._estimate_tokens` so the
    dialogue-style budget behaves like the memory-context budget.  It is
    intentionally conservative and not a real tokenizer.
    与 :func:`xijian_api.stubs.memory._estimate_tokens` 一致，使对话风格
    预算与记忆上下文预算同一套口径。它刻意偏保守，不是真实 tokenizer。
    """
    if not text:
        return 0
    return max(1, -(-len(text) // _CHARS_PER_TOKEN))


# ---------------------------------------------------------------------------
# Record helpers / 记录辅助
# ---------------------------------------------------------------------------


def _blank_profile(character_id: str) -> dict[str, Any]:
    """Return an empty profile record for ``character_id``.
    返回 ``character_id`` 的空档案记录。"""
    return {
        "character_id": character_id,
        "style_doc": "",
        "forbidden_words": [],
        "catchphrases": [],
        "samples": [],
        "min_samples": DEFAULT_MIN_SAMPLES,
        "enabled": False,
        "updated_at": 0,
    }


def blank_profile(character_id: str) -> dict[str, Any]:
    """Return a fresh, unsaved profile record. 返回一份未保存的空档案。

    The route layer uses this to answer ``GET`` for a character that has
    not configured a style profile yet, so clients always receive the
    documented shape instead of ``null``.
    路由层用它为尚未配置风格档案的角色返回 ``GET`` 结果，让客户端始终
    拿到文档约定的形状，而不是 ``null``。
    """
    return _blank_profile(character_id)


def _assert_character(character_id: str) -> dict[str, Any]:
    """Return the character record or raise ``character_not_found``.
    返回角色记录，不存在时抛 ``character_not_found``。"""
    if not isinstance(character_id, str) or not character_id:
        raise DialogueStyleError(
            "character id is required",
            code="character_not_found",
            param="character_id",
            status=404,
        )
    from xijian_api.stubs.characters import get as get_character

    character = get_character(character_id)
    if character is None:
        raise DialogueStyleError(
            f"character {character_id!r} not found",
            code="character_not_found",
            param="character_id",
            status=404,
        )
    return character


def _save(character_id: str, record: dict[str, Any]) -> dict[str, Any]:
    """Stamp ``updated_at`` and persist the record through DictDB.
    写入 ``updated_at`` 并通过 DictDB 持久化记录。"""
    record["character_id"] = character_id
    record["updated_at"] = now_ts()
    # 显式写回 — DictDB 读返回同一对象，原地改不会落盘（guide 坑 1）。
    state.character_style_profiles[character_id] = record
    return record


def _reviewed_count(record: dict[str, Any]) -> int:
    """Count samples carrying ``reviewed=True``. 统计已 review 的样例数。"""
    return sum(1 for sample in record.get("samples") or [] if sample.get("reviewed"))


def _enforce_review_gate(record: dict[str, Any], *, param: str = "enabled") -> None:
    """Raise ``insufficient_samples`` when an enabled profile is under quota.
    启用中的档案样例不足 ``min_samples`` 时抛 ``insufficient_samples``。"""
    if not record.get("enabled"):
        return
    minimum = int(record.get("min_samples") or DEFAULT_MIN_SAMPLES)
    reviewed = _reviewed_count(record)
    if reviewed < minimum:
        raise DialogueStyleError(
            f"enabled profiles require at least {minimum} reviewed samples "
            f"(got {reviewed})",
            code="insufficient_samples",
            param=param,
        )


def _clean_word_list(raw: Any, *, param: str) -> list[str]:
    """Validate and normalise a word list (strings, deduped, bounded).
    校验并归一码表（字符串、去重、有上限）。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise DialogueStyleError(
            f"`{param}` must be a list of strings",
            code=f"invalid_{param}",
            param=param,
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise DialogueStyleError(
                f"`{param}` entries must be strings",
                code=f"invalid_{param}",
                param=param,
            )
        word = item.strip()
        if not word:
            continue
        if len(word) > MAX_WORD_CHARS:
            raise DialogueStyleError(
                f"`{param}` entries must be <= {MAX_WORD_CHARS} characters",
                code=f"invalid_{param}",
                param=param,
            )
        if word in seen:
            continue
        seen.add(word)
        cleaned.append(word)
        if len(cleaned) > MAX_WORD_ITEMS:
            raise DialogueStyleError(
                f"`{param}` accepts at most {MAX_WORD_ITEMS} entries",
                code=f"invalid_{param}",
                param=param,
            )
    return cleaned


def _require_text(raw: Any, *, param: str) -> str:
    """Validate a required sample text field. 校验样例的必填文本字段。"""
    if not isinstance(raw, str) or not raw.strip():
        raise DialogueStyleError(
            f"`{param}` is required and must be a non-empty string",
            code=f"invalid_{param}",
            param=param,
        )
    text = raw.strip()
    if len(text) > MAX_SAMPLE_TEXT_CHARS:
        raise DialogueStyleError(
            f"`{param}` must be <= {MAX_SAMPLE_TEXT_CHARS} characters",
            code=f"invalid_{param}",
            param=param,
        )
    return text


def _normalise_scene(raw: Any) -> str:
    """Normalise an optional scene tag. 归一可选的场景标签。"""
    if raw is None:
        return DEFAULT_SCENE
    if not isinstance(raw, str):
        raise DialogueStyleError(
            "`scene` must be a string",
            code="invalid_scene",
            param="scene",
        )
    scene = raw.strip() or DEFAULT_SCENE
    if len(scene) > MAX_SCENE_CHARS:
        raise DialogueStyleError(
            f"`scene` must be <= {MAX_SCENE_CHARS} characters",
            code="invalid_scene",
            param="scene",
        )
    return scene


def _find_sample(record: dict[str, Any], sample_id: str) -> dict[str, Any] | None:
    """Return the sample with ``sample_id`` or ``None``.
    返回 ``sample_id`` 对应的样例，没有则返回 ``None``。"""
    for sample in record.get("samples") or []:
        if sample.get("id") == sample_id:
            return sample
    return None


def _guarded_profile(character_id: str) -> dict[str, Any] | None:
    """Return the stored profile without creating one.
    读取已存在的档案，不创建新记录。"""
    if not isinstance(character_id, str) or not character_id:
        return None
    record = state.character_style_profiles.get(character_id)
    if not isinstance(record, dict):
        return None
    return record


# ---------------------------------------------------------------------------
# Profile CRUD / 档案读写
# ---------------------------------------------------------------------------


def get_profile(character_id: str) -> dict[str, Any] | None:
    """Return the style profile for ``character_id``, or ``None``.
    返回 ``character_id`` 的风格档案，没有时返回 ``None``。

    The returned dict is the live DictDB object (same convention as the
    other stubs).  Callers that mutate it must write it back explicitly.
    返回的是 DictDB 中的同一对象（与其它存根一致）。调用方原地修改后必须
    显式写回。
    """
    return _guarded_profile(character_id)


def upsert_profile(character_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a style profile. 创建或更新风格档案。

    Accepts ``style_doc`` / ``forbidden_words`` / ``catchphrases`` /
    ``min_samples`` / ``enabled``.  Samples are managed through
    :func:`add_sample` and friends.  Enabling a profile validates AC-2
    (reviewed samples >= ``min_samples``).
    接受 ``style_doc`` / ``forbidden_words`` / ``catchphrases`` /
    ``min_samples`` / ``enabled``。样例通过 :func:`add_sample` 等函数管理。
    启用档案时校验 AC-2（已 review 样例 >= ``min_samples``）。
    """
    _assert_character(character_id)
    payload = payload or {}
    # Work on a deep copy: a validation failure must not leave the live
    # DictDB record half-updated (DictDB returns the cached object).
    # 在深拷贝上修改：校验失败时不能把 DictDB 缓存里的记录改成半截。
    stored = _guarded_profile(character_id)
    record = copy.deepcopy(stored) if stored is not None else _blank_profile(character_id)

    if "style_doc" in payload:
        raw_doc = payload.get("style_doc")
        if raw_doc is None:
            raw_doc = ""
        if not isinstance(raw_doc, str):
            raise DialogueStyleError(
                "`style_doc` must be a string",
                code="invalid_style_doc",
                param="style_doc",
            )
        if len(raw_doc) > MAX_STYLE_DOC_CHARS:
            raise DialogueStyleError(
                f"`style_doc` must be <= {MAX_STYLE_DOC_CHARS} characters",
                code="invalid_style_doc",
                param="style_doc",
            )
        record["style_doc"] = raw_doc.strip()

    if "forbidden_words" in payload:
        record["forbidden_words"] = _clean_word_list(
            payload.get("forbidden_words"), param="forbidden_words"
        )
    if "catchphrases" in payload:
        record["catchphrases"] = _clean_word_list(
            payload.get("catchphrases"), param="catchphrases"
        )

    if "min_samples" in payload:
        raw_min = payload.get("min_samples")
        if isinstance(raw_min, bool) or not isinstance(raw_min, int):
            raise DialogueStyleError(
                "`min_samples` must be an integer",
                code="invalid_min_samples",
                param="min_samples",
            )
        if not 1 <= raw_min <= MAX_MIN_SAMPLES:
            raise DialogueStyleError(
                f"`min_samples` must be in [1, {MAX_MIN_SAMPLES}]",
                code="invalid_min_samples",
                param="min_samples",
            )
        record["min_samples"] = raw_min

    if "enabled" in payload:
        raw_enabled = payload.get("enabled")
        if not isinstance(raw_enabled, bool):
            raise DialogueStyleError(
                "`enabled` must be a boolean",
                code="invalid_enabled",
                param="enabled",
            )
        record["enabled"] = raw_enabled

    _enforce_review_gate(record, param="enabled")
    return _save(character_id, record)


def add_sample(character_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Append a dialogue sample to the character's profile.
    向角色档案追加一条对话样例。

    ``user`` and ``assistant`` are required; ``scene`` defaults to
    ``日常`` and ``reviewed`` defaults to ``False`` (AC-2).
    ``user`` 与 ``assistant`` 必填；``scene`` 默认 ``日常``，
    ``reviewed`` 默认 ``False``（AC-2）。
    """
    _assert_character(character_id)
    payload = payload or {}
    record = _guarded_profile(character_id) or _blank_profile(character_id)
    samples = record.get("samples")
    if not isinstance(samples, list):
        samples = []
        record["samples"] = samples
    if len(samples) >= MAX_TOTAL_SAMPLES:
        raise DialogueStyleError(
            f"a profile accepts at most {MAX_TOTAL_SAMPLES} samples",
            code="too_many_samples",
            param="samples",
        )

    reviewed = payload.get("reviewed", False)
    if not isinstance(reviewed, bool):
        raise DialogueStyleError(
            "`reviewed` must be a boolean",
            code="invalid_reviewed",
            param="reviewed",
        )
    sample = {
        "id": gen_dialogue_sample_id(),
        "user": _require_text(payload.get("user"), param="user"),
        "assistant": _require_text(payload.get("assistant"), param="assistant"),
        "scene": _normalise_scene(payload.get("scene")),
        "reviewed": reviewed,
        "created_at": now_ts(),
    }
    samples.append(sample)
    _save(character_id, record)
    return sample


def update_sample(
    character_id: str,
    sample_id: str,
    payload: dict[str, Any] | None = None,
    *,
    reviewed: bool | None = None,
) -> dict[str, Any] | None:
    """Update one sample; return it, or ``None`` when not found.
    更新一条样例；返回它，找不到时返回 ``None``。

    ``reviewed`` may be passed either in ``payload`` or as the keyword
    argument.  Un-reviewing a sample that the enabled profile still needs
    raises ``insufficient_samples`` so the AC-2 invariant cannot be
    broken through an edit.
    ``reviewed`` 可放在 ``payload`` 里或作为关键字参数传入。把启用中的
    档案仍需要的样例改成未 review 会抛 ``insufficient_samples``，
    防止通过编辑破坏 AC-2 不变量。
    """
    _assert_character(character_id)
    record = _guarded_profile(character_id)
    if record is None:
        return None
    sample = _find_sample(record, sample_id)
    if sample is None:
        return None

    payload = payload or {}
    original = dict(sample)
    try:
        if "user" in payload:
            sample["user"] = _require_text(payload.get("user"), param="user")
        if "assistant" in payload:
            sample["assistant"] = _require_text(payload.get("assistant"), param="assistant")
        if "scene" in payload:
            sample["scene"] = _normalise_scene(payload.get("scene"))
        effective_reviewed = reviewed if reviewed is not None else payload.get("reviewed")
        if effective_reviewed is not None:
            if not isinstance(effective_reviewed, bool):
                raise DialogueStyleError(
                    "`reviewed` must be a boolean",
                    code="invalid_reviewed",
                    param="reviewed",
                )
            sample["reviewed"] = effective_reviewed

        _enforce_review_gate(record, param="reviewed")
    except DialogueStyleError:
        # Roll the live record back — a rejected edit must not linger in
        # the DictDB cache (it is visible to readers before _save anyway).
        # 回滚缓存里的记录 —— 被拒绝的修改不能留在 DictDB 缓存中。
        sample.clear()
        sample.update(original)
        raise

    _save(character_id, record)
    return sample


def delete_sample(character_id: str, sample_id: str) -> bool:
    """Delete one sample; return whether it existed.
    删除一条样例；返回它是否曾经存在。

    Deleting a reviewed sample an enabled profile still depends on raises
    ``insufficient_samples`` (AC-2 invariant).
    删除启用中的档案仍依赖的已 review 样例会抛 ``insufficient_samples``
    （AC-2 不变量）。
    """
    _assert_character(character_id)
    record = _guarded_profile(character_id)
    if record is None:
        return False
    samples = record.get("samples")
    if not isinstance(samples, list):
        return False
    target = next((s for s in samples if s.get("id") == sample_id), None)
    if target is None:
        return False
    index = samples.index(target)
    samples.remove(target)
    try:
        _enforce_review_gate(record, param="samples")
    except DialogueStyleError:
        samples.insert(index, target)
        raise
    _save(character_id, record)
    return True


def list_samples(
    character_id: str,
    *,
    reviewed: bool | None = None,
    scene: str | None = None,
) -> list[dict[str, Any]]:
    """List samples with optional ``reviewed`` / ``scene`` filters.
    列出样例，可按 ``reviewed`` / ``scene`` 过滤。
    """
    record = _guarded_profile(character_id)
    if record is None:
        return []
    out: list[dict[str, Any]] = []
    for sample in record.get("samples") or []:
        if reviewed is not None and bool(sample.get("reviewed")) != reviewed:
            continue
        if scene is not None and sample.get("scene") != scene:
            continue
        out.append(sample)
    return out


# ---------------------------------------------------------------------------
# Generation / 自动生成
# ---------------------------------------------------------------------------

_GENERATION_SYSTEM = (
    "你是一个角色对话风格采样助手。你只输出 JSON 数组，不写解释、不写代码块标记。"
    "所有台词必须贴合给定人设，不得使用通用 AI 助手口吻。"
)

_GENERATION_INSTRUCTION = """请为角色「{name}」生成 {count} 轮标准对话样例。

角色人设：
{persona}

{style_hint}场景分布：日常 3 轮、冲突 2 轮、安慰 2 轮、调情 1 轮。

每轮一个对象，字段固定为：
- "user"：用户会说的话
- "assistant"：该角色本人会说的话（必须符合人设与口吻）
- "scene"：场景标签，取值 日常 / 冲突 / 安慰 / 调情 之一

要求：
1. 只输出 JSON 数组，不要 Markdown 代码块、不要解释。
2. {count} 轮话题互不重复，每句 15~80 字，语气自然。
3. assistant 不得出现「作为一个 AI」「希望对你有帮助」这类通用助手用语。"""


def _persona_material(character: dict[str, Any]) -> str:
    """Return the persona text used to drive generation.
    返回驱动生成的人设文本。

    ``persona_doc`` is the primary source; characters created through the
    API before stage 1 may only carry ``description`` / ``language_style``,
    so those two are used as a fallback rather than failing outright.
    以 ``persona_doc`` 为主；阶段 1 之前通过 API 建的角色可能只有
    ``description`` / ``language_style``，因此这两项作为兜底，
    而不是直接拒绝。
    """
    persona = str(character.get("persona_doc") or "").strip()
    if persona:
        return persona
    description = str(character.get("description") or "").strip()
    language_style = str(character.get("language_style") or "").strip()
    return "\n".join(part for part in (description, language_style) if part)


def _generation_messages(character: dict[str, Any], profile: dict[str, Any],
                         count: int) -> list[dict[str, str]]:
    """Build the prompt used by the sample generator.
    构造样例生成器使用的提示。"""
    name = str(character.get("display_name") or character.get("name") or character.get("id"))
    persona = _persona_material(character)
    style_doc = str(profile.get("style_doc") or "").strip()
    style_hint = f"已知风格说明：\n{style_doc}\n\n" if style_doc else ""
    return [
        {"role": "system", "content": _GENERATION_SYSTEM},
        {
            "role": "user",
            "content": _GENERATION_INSTRUCTION.format(
                name=name, persona=persona, style_hint=style_hint, count=count
            ),
        },
    ]


def _extract_content(raw: Any) -> str:
    """Pull the text content out of a completion result.
    从补全结果中取出文本内容。"""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        choices = raw.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    return "".join(
                        str(part.get("text") or "")
                        for part in content
                        if isinstance(part, dict)
                    )
    raise DialogueStyleError(
        "the model returned no text content",
        code="generation_failed",
        param="complete",
    )


def _default_complete(messages: list[dict[str, str]], *, model: str | None = None) -> Any:
    """Call the chat backend with the generation prompt.
    用生成提示调用聊天后端。"""
    from xijian_api.stubs import chat as chat_stub

    return chat_stub.complete(messages, model=model or DEFAULT_GENERATION_MODEL)


_JSON_ARRAY = re.compile(r"\[.*\]", re.S)


def _parse_generated_samples(text: str, *, count: int) -> list[dict[str, str]]:
    """Parse and validate the model's JSON array of samples.
    解析并校验模型返回的样例 JSON 数组。"""
    body = (text or "").strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body).strip()
    match = _JSON_ARRAY.search(body)
    if match is None:
        raise DialogueStyleError(
            "the model did not return a JSON array",
            code="generation_failed",
            param="complete",
        )
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise DialogueStyleError(
            f"the model returned invalid JSON: {exc}",
            code="generation_failed",
            param="complete",
        ) from exc
    if not isinstance(parsed, list):
        raise DialogueStyleError(
            "the model did not return a JSON array",
            code="generation_failed",
            param="complete",
        )

    rows: list[dict[str, str]] = []
    for index, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise DialogueStyleError(
                f"sample #{index + 1} is not an object",
                code="generation_failed",
                param="complete",
            )
        user = item.get("user")
        assistant = item.get("assistant")
        if not isinstance(user, str) or not user.strip():
            raise DialogueStyleError(
                f"sample #{index + 1} has no `user` text",
                code="generation_failed",
                param="complete",
            )
        if not isinstance(assistant, str) or not assistant.strip():
            raise DialogueStyleError(
                f"sample #{index + 1} has no `assistant` text",
                code="generation_failed",
                param="complete",
            )
        rows.append(
            {
                "user": user.strip(),
                "assistant": assistant.strip(),
                "scene": _normalise_scene(item.get("scene")),
            }
        )
    if len(rows) < count:
        raise DialogueStyleError(
            f"the model returned {len(rows)} samples, expected {count}",
            code="generation_failed",
            param="complete",
        )
    return rows[:count]


def generate_samples(
    character_id: str,
    complete: Callable[[list[dict[str, str]]], Any] | None = None,
    *,
    model: str | None = None,
    count: int = GENERATION_SAMPLE_COUNT,
) -> list[dict[str, Any]]:
    """Generate standard dialogue samples from the character's persona.
    依据角色人设生成标准对话样例。

    All generated samples are stored with ``reviewed=False`` — AC-2
    requires a human to review them before they may enter the injection
    pool.  A backend failure or a non-JSON reply raises
    :class:`DialogueStyleError` (``code="generation_unavailable"`` /
    ``"generation_failed"``); no placeholder sample is ever written.
    全部生成样例以 ``reviewed=False`` 落盘 —— AC-2 要求人工 review 后
    才能进入注入池。后端不可用或回复非 JSON 时抛
    :class:`DialogueStyleError`（``code="generation_unavailable"`` /
    ``"generation_failed"``），绝不写入占位样例。
    """
    character = _assert_character(character_id)
    if count < 1:
        raise DialogueStyleError(
            "`count` must be >= 1", code="invalid_count", param="count"
        )
    if not _persona_material(character):
        raise DialogueStyleError(
            "the character has no persona_doc / description to generate from",
            code="persona_doc_empty",
            param="persona_doc",
        )
    profile = _guarded_profile(character_id) or _blank_profile(character_id)

    with _generation_lock:
        if character_id in _generation_inflight:
            raise DialogueStyleError(
                "sample generation is already running for this character",
                code="generation_in_progress",
                param="character_id",
                status=409,
            )
        _generation_inflight.add(character_id)

    try:
        messages = _generation_messages(character, profile, count)
        try:
            if complete is not None:
                raw = complete(messages)
            else:
                raw = _default_complete(messages, model=model)
        except DialogueStyleError:
            raise
        except Exception as exc:  # noqa: BLE001 — 后端故障统一转稳定错误码
            raise DialogueStyleError(
                f"sample generation backend is unavailable: {exc}",
                code="generation_unavailable",
                param="complete",
                status=503,
            ) from exc

        rows = _parse_generated_samples(_extract_content(raw), count=count)

        samples = profile.get("samples")
        if not isinstance(samples, list):
            samples = []
            profile["samples"] = samples
        if len(samples) + len(rows) > MAX_TOTAL_SAMPLES:
            raise DialogueStyleError(
                f"a profile accepts at most {MAX_TOTAL_SAMPLES} samples",
                code="too_many_samples",
                param="samples",
            )
        created: list[dict[str, Any]] = []
        for row in rows:
            sample = {
                "id": gen_dialogue_sample_id(),
                "user": row["user"],
                "assistant": row["assistant"],
                "scene": row["scene"],
                "reviewed": False,
                "created_at": now_ts(),
            }
            samples.append(sample)
            created.append(sample)
        _save(character_id, profile)
        return created
    finally:
        with _generation_lock:
            _generation_inflight.discard(character_id)


# ---------------------------------------------------------------------------
# Injection / 注入
# ---------------------------------------------------------------------------


def _merge_words(profile: dict[str, Any], character: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Union profile word lists with the character's ``speech_style``.
    将档案词表与角色的 ``speech_style`` 取并集。

    ``forbidden_words`` joins ``banned_phrases`` and ``catchphrases``
    joins ``quirks``.  The character record is never modified — the
    unions are fresh lists.
    ``forbidden_words`` 并入 ``banned_phrases``，``catchphrases`` 并入
    ``quirks``。不修改角色记录，并集是新列表。
    """
    from xijian_api.stubs import speech_style

    rules = speech_style.character_rules(character)
    words: list[str] = []
    phrases: list[str] = []
    for word in list(profile.get("forbidden_words") or []) + list(rules.get("banned_phrases") or []):
        if isinstance(word, str) and word.strip() and word.strip() not in words:
            words.append(word.strip())
    for phrase in list(profile.get("catchphrases") or []) + list(rules.get("quirks") or []):
        if isinstance(phrase, str) and phrase.strip() and phrase.strip() not in phrases:
            phrases.append(phrase.strip())
    return words, phrases


def _render_system(
    style_doc: str,
    words: list[str],
    catchphrases: list[str],
    *,
    minimal: bool = False,
) -> str:
    """Render the system-prompt part of the injection.
    渲染注入内容中的 system 提示部分。"""
    lines: list[str] = []
    doc = (style_doc or "").strip()
    if not minimal and doc:
        lines.append("## 对话风格参考")
        lines.append(doc)
    if words or catchphrases:
        lines.append("## 用词约束" if minimal else "### 用词约束")
        if words:
            lines.append("- 绝不使用：" + "、".join(words))
        if catchphrases:
            lines.append("- 常用口癖：" + "、".join(catchphrases))
    return "\n".join(lines).strip()


def _select_samples(samples: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Pick up to ``limit`` samples, round-robin across scenes.
    跨场景轮转地挑选至多 ``limit`` 条样例。

    Scenes are visited in first-seen order so ``compact`` gets one
    representative per scene before a second sample from any scene.
    场景按首次出现顺序轮转，``compact`` 因此先拿到每个场景各一条。
    """
    if limit <= 0 or not samples:
        return []
    by_scene: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for sample in samples:
        scene = sample.get("scene") or DEFAULT_SCENE
        if scene not in by_scene:
            by_scene[scene] = []
            order.append(scene)
        by_scene[scene].append(sample)
    picked: list[dict[str, Any]] = []
    depth = 0
    while len(picked) < limit:
        added = False
        for scene in order:
            bucket = by_scene[scene]
            if depth < len(bucket):
                picked.append(bucket[depth])
                added = True
                if len(picked) >= limit:
                    break
        if not added:
            break
        depth += 1
    return picked


def _sample_messages(samples: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Turn samples into ``user`` / ``assistant`` few-shot message pairs.
    把样例转成 ``user`` / ``assistant`` 的 few-shot 消息对。"""
    messages: list[dict[str, str]] = []
    for sample in samples:
        messages.append({"role": "user", "content": str(sample.get("user") or "")})
        messages.append({"role": "assistant", "content": str(sample.get("assistant") or "")})
    return messages


def _compose(
    style_doc: str,
    words: list[str],
    catchphrases: list[str],
    samples: list[dict[str, Any]],
    *,
    minimal: bool,
) -> tuple[str, list[dict[str, str]], int]:
    """Compose one candidate injection and its token estimate.
    组合一份候选注入内容及其 token 估算。"""
    system = _render_system(style_doc, words, catchphrases, minimal=minimal)
    messages = _sample_messages(samples)
    tokens = estimate_tokens(system) + sum(
        estimate_tokens(message["content"]) for message in messages
    )
    return system, messages, tokens


def _fit_injection(
    *,
    cap: int,
    style_doc: str,
    words: list[str],
    catchphrases: list[str],
    samples: list[dict[str, Any]],
    minimal: bool,
) -> dict[str, Any] | None:
    """Trim content until it fits ``cap`` tokens; ``None`` when empty.
    裁剪内容直到不超过 ``cap`` tokens；内容为空时返回 ``None``。"""
    system, messages, tokens = _compose(
        style_doc, words, catchphrases, samples, minimal=minimal
    )
    # Drop samples first: the style document is the primary signal.
    # 先丢样例：风格文档才是主要信号。
    while messages and tokens > cap:
        samples = samples[:-1]
        system, messages, tokens = _compose(
            style_doc, words, catchphrases, samples, minimal=minimal
        )
    # Then shorten the style document, one estimate-step at a time.
    # 再逐步截短风格文档。
    while style_doc and tokens > cap:
        over = tokens - cap
        cut = max(1, over * _CHARS_PER_TOKEN)
        style_doc = style_doc[: max(0, len(style_doc) - cut)]
        system, messages, tokens = _compose(
            style_doc, words, catchphrases, samples, minimal=minimal
        )
    # Finally trim the word lists (the minimal tier has nothing else).
    # 最后裁剪词表（minimal 档只剩词表）。
    while tokens > cap and (words or catchphrases):
        if words and len(words) >= len(catchphrases):
            words = words[:-1]
        elif catchphrases:
            catchphrases = catchphrases[:-1]
        system, messages, tokens = _compose(
            style_doc, words, catchphrases, samples, minimal=minimal
        )
    if tokens > cap or not system:
        return None
    return {
        "system": system,
        "messages": messages,
        "tokens": tokens,
        "forbidden_words": list(words),
        "catchphrases": list(catchphrases),
        "sample_count": len(samples),
    }


def build_injection(character_id: str, *, budget_tokens: int) -> dict[str, Any] | None:
    """Build the dialogue-style injection for ``character_id``.
    为 ``character_id`` 构造对话风格注入内容。

    Returns ``None`` when there is nothing safe to inject: no profile,
    ``enabled=False``, fewer than ``min_samples`` reviewed samples, a
    budget below the minimal tier, or empty content after trimming.
    Otherwise returns::

        {"tier": "full" | "compact" | "minimal",
         "system": str,            # appended to the system prompt
         "messages": [...],        # user/assistant few-shot pairs
         "tokens": int,            # estimated, never above the tier cap
         "forbidden_words": [...],  # merged with speech_style.banned_phrases
         "catchphrases": [...],     # merged with speech_style.quirks
         "sample_count": int}

    无档案、``enabled=False``、已 review 样例少于 ``min_samples``、
    预算低于 minimal 档、或裁剪后内容为空时返回 ``None``。
    """
    budget = int(budget_tokens or 0)
    if budget >= FULL_TIER_TOKENS:
        tier, cap = "full", FULL_TIER_TOKENS
    elif budget >= COMPACT_TIER_TOKENS:
        tier, cap = "compact", COMPACT_TIER_TOKENS
    elif budget >= MINIMAL_TIER_TOKENS:
        tier, cap = "minimal", MINIMAL_TIER_TOKENS
    else:
        return None

    profile = _guarded_profile(character_id)
    if profile is None or not profile.get("enabled"):
        return None

    minimum = int(profile.get("min_samples") or DEFAULT_MIN_SAMPLES)
    reviewed = [s for s in (profile.get("samples") or []) if s.get("reviewed")]
    if len(reviewed) < minimum:
        # The invariant is enforced on writes; a legacy / hand-edited
        # record that violates it must not inject half a profile.
        # 不变量在写入时校验；历史或手改记录若违反它，宁可不注入，
        # 也不能注入半份档案。
        return None

    character = _assert_character(character_id)
    words, catchphrases = _merge_words(profile, character)
    style_doc = str(profile.get("style_doc") or "")

    if tier == "minimal":
        injected = _fit_injection(
            cap=cap,
            style_doc="",
            words=words,
            catchphrases=catchphrases,
            samples=[],
            minimal=True,
        )
    elif tier == "compact":
        injected = _fit_injection(
            cap=cap,
            style_doc=style_doc[:COMPACT_STYLE_DOC_CHARS],
            words=words,
            catchphrases=catchphrases,
            samples=_select_samples(reviewed, COMPACT_SAMPLE_LIMIT),
            minimal=False,
        )
    else:
        injected = _fit_injection(
            cap=cap,
            style_doc=style_doc,
            words=words,
            catchphrases=catchphrases,
            samples=_select_samples(reviewed, FULL_SAMPLE_LIMIT),
            minimal=False,
        )
    if injected is None:
        return None
    injected["tier"] = tier
    return injected


# ---------------------------------------------------------------------------
# Seed / reset / 播种与重置
# ---------------------------------------------------------------------------


def seed_default(character_id: str | None = None) -> dict[str, Any] | None:
    """Seed a disabled starter profile for the demo character.
    为演示角色播种一份未启用的初始档案。

    The profile carries a style document derived from the character's
    persona / language style and no samples: AC-2 forbids enabling it
    without human review, so the seed never fabricates reviewed samples.
    档案带一份从人设 / 语言风格推导的风格文档，不含任何样例：AC-2 不允许
    未经人工 review 就启用，因此播种不会伪造已 review 样例。
    """
    from xijian_api.stubs.characters import DEFAULT_CHARACTER_ID, get as get_character

    target = character_id or DEFAULT_CHARACTER_ID
    character = get_character(target)
    if character is None:
        return None
    existing = _guarded_profile(target)
    if existing is not None:
        return existing

    name = str(character.get("display_name") or character.get("name") or target)
    parts: list[str] = [f"{name} 的对话风格参考。"]
    language_style = str(character.get("language_style") or "").strip()
    if language_style:
        parts.append(f"语言风格：{language_style}")
    persona = str(character.get("persona_doc") or "").strip()
    if persona:
        parts.append(f"人设依据：{persona}")
    record = _blank_profile(target)
    record["style_doc"] = "\n".join(parts)
    return _save(target, record)


def reset_for_testing() -> None:
    """Clear module-level runtime state between tests.
    在测试之间清除模块级运行期状态。

    Profiles live in DictDB and are wiped by
    :func:`xijian_api.stubs.state.reset_for_testing`; this helper only
    clears the in-flight generation guard.
    档案存放在 DictDB，由 :func:`xijian_api.stubs.state.reset_for_testing`
    统一清空；本函数只清生成占用标记。
    """
    with _generation_lock:
        _generation_inflight.clear()


__all__ = [
    "DEFAULT_MIN_SAMPLES",
    "DEFAULT_SCENE",
    "DialogueStyleError",
    "FULL_TIER_TOKENS",
    "COMPACT_TIER_TOKENS",
    "MINIMAL_TIER_TOKENS",
    "build_injection",
    "blank_profile",
    "estimate_tokens",
    "generate_samples",
    "get_profile",
    "list_samples",
    "add_sample",
    "delete_sample",
    "reset_for_testing",
    "seed_default",
    "update_sample",
    "upsert_profile",
]
