"""NPC thinker — active NPCs decide what to do next, one JSON intent at a time.
NPC 思考器 — 活跃档 NPC 每轮决定下一步做什么，产物是一个 JSON 意图。

Design §4.5.  Before v2, ``npcs.tick_world`` only moved tiers and wrote
log rows: an NPC never *did* anything.  This module turns a scheduler
visit into a real behaviour step:
设计 §4.5。v2 之前 ``npcs.tick_world`` 只调档位、写日志，NPC 从来没
真正做过任何事。本模块把一次调度访问变成一次真实的行为推进：

* read the NPC record plus a small world snapshot (environment, last
  five events, other NPCs in the same POI)
* 读 NPC 记录与世界快照（环境、最近五条事件、同 POI 的其他 NPC）
* ask the model for one strict-JSON intent (160 tokens, temperature
  0.6, no character context, no recall pipeline)
* 让模型输出一个严格 JSON 意图（160 token、温度 0.6，不注入角色上下文、
  不走召回管线）
* whitelist the result: unknown keys dropped, out-of-range values
  clamped, a non-JSON answer abandons the round
* 白名单校验：认不出的键丢掉、越界的值夹回、非 JSON 放弃本轮
* apply through ``npcs.apply_npc_state_effect`` / ``pois`` / ``events``;
  ``speak`` and ``act`` leave one ``visibility="private"`` short-term
  memory entry for the NPC
* 通过 ``npcs.apply_npc_state_effect`` / ``pois`` / ``events`` 应用；
  ``speak`` 与 ``act`` 给 NPC 留一条 ``visibility="private"`` 的短期记忆
* every round writes ``npc_scheduling_log(action="think")`` and bumps
  ``last_think_at``
* 每轮写 ``npc_scheduling_log(action="think")`` 并更新 ``last_think_at``

Failure policy / 失败策略
------------------------
The scheduler must never die because the model is slow, missing, or
chatty.  A backend error, the 8 s hard timeout and non-JSON output all
fall back to a deterministic static action (energy decay plus a
stable-hash move to a neighbouring POI).  Timeouts get a ``timeout``
log row on top of the ``degraded_static`` one.  No exception escapes
``think_once`` to the tick loop.
调度不能因为模型慢、缺失或胡言乱语而死掉。模型报错、8 秒硬超时、非
JSON 输出一律降级为确定性静态动作（energy 衰减 + 稳定哈希选相邻 POI
移动）。超时在 ``degraded_static`` 之外再补一条 ``timeout`` 日志。
``think_once`` 不会有异常逃到 tick 循环。

Environment flags / 环境变量
---------------------------
``XIJIAN_NPC_THINK``          — ``0`` disables thinking in the scheduler
                                (the test suite sets it to 0).
``XIJIAN_NPC_THINK``          — ``0`` 时调度器不思考（测试套件置 0）。
``XIJIAN_NPC_THINK_SECONDS``  — seconds between two think passes of the
                                same world, default 60.
``XIJIAN_NPC_THINK_SECONDS``  — 同一世界两轮思考之间的秒数，默认 60。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import math
import os
from typing import Any, Callable

from xijian_api.utils.time import now_ts

_LOGGER = logging.getLogger("xijian_api.npc_thinker")

#: Environment flags / interval knobs.
#: 环境变量开关与间隔参数。
ENV_FLAG = "XIJIAN_NPC_THINK"
INTERVAL_ENV = "XIJIAN_NPC_THINK_SECONDS"
DEFAULT_INTERVAL_SECONDS = 60.0
_MIN_INTERVAL_SECONDS = 1.0

#: Hard timeout for one model round-trip (``concurrent.futures`` wraps
#: the call so a stuck backend cannot hold the tick thread).
#: 单次模型往返的硬超时（用 ``concurrent.futures`` 包一层，卡住的后端
#: 不会拖死 tick 线程）。
THINK_TIMEOUT_S = 8.0

#: Generation knobs — small and cheap on purpose; the intent is one line.
#: 生成参数 —— 刻意小而便宜，产物只有一行意图。
MAX_TOKENS = 160
TEMPERATURE = 0.6

#: Intent whitelist (design §4.5).  Anything else is clamped to ``idle``.
#: 意图白名单（设计 §4.5）。其它值一律夹回 ``idle``。
INTENTS: tuple[str, ...] = ("idle", "move", "speak", "act", "trade", "react")

#: ``say`` is capped at 80 characters per the design.
#: ``say`` 按设计上限 80 字。
SAY_MAX_CHARS = 80
NOTE_MAX_CHARS = 200

#: ``state_delta`` accepts these keys only, each clamped to ±20.
#: ``state_delta`` 只接受这些键，各自夹到 ±20。
STATE_DELTA_FIELDS: tuple[str, ...] = ("mood", "energy", "alert")
STATE_DELTA_LIMIT = 20

#: Snapshot sizes fed into the prompt (kept small so the prompt stays
#: under ~1500 tokens).
#: 拼进 prompt 的快照规模（保持小，让 prompt 稳定在约 1500 token 内）。
RECENT_EVENT_LIMIT = 5
PROMPT_POI_LIMIT = 12
PROMPT_PEER_LIMIT = 5
PROMPT_EVENT_LIMIT = 8

#: Static degradation: energy lost per abandoned round.
#: 静态降级：每轮放弃的思考扣多少 energy。
DEGRADED_ENERGY_DECAY = 3.0

_SYSTEM_PROMPT = """你是这个世界里的一个普通 NPC。根据眼下的处境，决定你接下来做什么。
只输出一个 JSON 对象，不要解释，不要 Markdown 代码块。

字段：
- "intent": "idle" | "move" | "speak" | "act" | "trade" | "react"
- "target_poi_id": 要去的 POI id（intent=move 时用，必须是列表里的），否则 null
- "target_npc_id": 交互对象 id（intent=trade / react 时用，必须是列表里的），否则 null
- "say": 一句话，最多 80 字，仅 intent=speak / react 时使用
- "state_delta": {"mood": -20..20, "energy": -20..20, "alert": -20..20}，可省略
- "trigger_event": 要触发的世界事件 id（必须是列表里的），否则 null
- "note": 一句话说明理由（给维护者看，不展示给用户）

规则：
- 只能从上面给出的值里选，不要发明新的 intent 或 id。
- 不写长台词，不推进剧情，不替玩家角色做任何决定。
- 没有想做的事就给 {"intent": "idle"}。"""


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class NpcThinkerError(ValueError):
    """Validation error raised by the thinker.

    思考器抛出的校验错误。

    ``code`` is stable so a route layer (or a test) can branch on it
    without parsing the message; ``param`` names the offending field.
    ``code`` 保持稳定，路由层或测试不必解析消息文本；``param`` 指认
    出错的字段。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "npc_think_invalid",
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param


class _ThinkTimeout(RuntimeError):
    """Internal marker: the model call exceeded :data:`THINK_TIMEOUT_S`.

    内部标记：模型调用超过 :data:`THINK_TIMEOUT_S`。
    """


# ---------------------------------------------------------------------------
# Scheduling knobs
# ---------------------------------------------------------------------------


def think_enabled() -> bool:
    """Return whether the scheduler should think (env-gated).

    返回调度器是否应该思考（由环境变量门控）。

    The default is on; the test suite exports ``XIJIAN_NPC_THINK=0``.
    默认开启；测试套件导出 ``XIJIAN_NPC_THINK=0``。
    """
    return os.environ.get(ENV_FLAG, "1") != "0"


def think_interval_seconds() -> float:
    """Seconds between two think passes of one world (default 60).

    同一世界两轮思考之间的秒数（默认 60）。

    ``XIJIAN_NPC_THINK_SECONDS`` overrides it; the value is floored at
    1 s so tests can drive the loop with tiny deltas without spinning.
    ``XIJIAN_NPC_THINK_SECONDS`` 可覆盖；下限 1 秒，测试可以用很小的
    时间差驱动，同时不会空转。
    """
    raw = os.environ.get(INTERVAL_ENV)
    if raw:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = DEFAULT_INTERVAL_SECONDS
    else:
        value = DEFAULT_INTERVAL_SECONDS
    if not math.isfinite(value) or value < _MIN_INTERVAL_SECONDS:
        value = _MIN_INTERVAL_SECONDS
    return value


def _timeout_seconds() -> float:
    """Return the per-call timeout, reading the module constant lazily.

    返回单次调用超时，惰性读取模块常量（测试可以改小）。
    """
    value = float(THINK_TIMEOUT_S)
    if not math.isfinite(value) or value <= 0:
        return 8.0
    return value


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _stable_index(key: str, size: int) -> int:
    """Deterministically map ``key`` onto ``[0, size)`` via SHA-256.

    用 SHA-256 把 ``key`` 确定性地映射到 ``[0, size)``。

    ``random`` is deliberately avoided: the static fallback must produce
    the same move for the same NPC in the same time slot, otherwise the
    behaviour cannot be reproduced or tested.
    刻意不用 ``random``：同一个 NPC 在同一时间槽必须移到同一处，
    否则这个降级行为既不能复现也不能测试。
    """
    if size <= 0:
        raise ValueError("size must be positive")
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % size


def _coerce_delta(value: Any) -> int | None:
    """Coerce one ``state_delta`` value into ``[-20, 20]`` or ``None``.

    把单个 ``state_delta`` 值收敛到 ``[-20, 20]``，非法值返回 ``None``。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(max(-STATE_DELTA_LIMIT, min(STATE_DELTA_LIMIT, round(number))))


def _strip_code_fence(text: str) -> str:
    """Strip an optional ```json fence around the model output.

    去掉模型输出外面可能包的 ```json 围栏。
    """
    body = text.strip()
    if not body.startswith("```"):
        return body
    body = body.strip("`")
    if body.lower().startswith("json"):
        body = body[4:]
    return body.strip()


def parse_intent(text: str) -> dict[str, Any] | None:
    """Parse one model answer into a whitelisted intent dict.

    把一段模型输出解析成白名单内的意图字典。

    Returns ``None`` when the text carries no JSON object at all — the
    caller abandons the round.  A JSON object with an unknown ``intent``
    is *not* abandoned: it is clamped to ``idle`` so a single odd word
    cannot throw away an otherwise usable answer.
    文本里完全没有 JSON 对象时返回 ``None`` —— 调用方放弃本轮。
    ``intent`` 认不出的 JSON 对象不算放弃：夹回 ``idle``，不让一个
    怪词把整份可用答案丢掉。

    Unknown keys are dropped; ``state_delta`` values are clamped to
    ±20; ``say`` is kept for ``speak`` / ``react`` only and cut to 80
    characters.
    认不出的键丢掉；``state_delta`` 数值夹到 ±20；``say`` 只在
    ``speak`` / ``react`` 时保留，并截到 80 字。
    """
    if not isinstance(text, str) or not text.strip():
        return None
    body = _strip_code_fence(text)
    start = body.find("{")
    end = body.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        raw = json.loads(body[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None

    raw_intent = raw.get("intent")
    intent = raw_intent if isinstance(raw_intent, str) and raw_intent in INTENTS else "idle"

    def _clean_id(value: Any) -> str | None:
        return value.strip() if isinstance(value, str) and value.strip() else None

    target_poi_id = _clean_id(raw.get("target_poi_id"))
    target_npc_id = _clean_id(raw.get("target_npc_id"))

    say = ""
    raw_say = raw.get("say")
    if isinstance(raw_say, str):
        say = raw_say.strip()[:SAY_MAX_CHARS]
    if intent not in ("speak", "react"):
        say = ""

    state_delta: dict[str, int] = {}
    raw_delta = raw.get("state_delta")
    if isinstance(raw_delta, dict):
        for field in STATE_DELTA_FIELDS:
            if field not in raw_delta:
                continue
            delta = _coerce_delta(raw_delta[field])
            if delta is None:
                continue
            state_delta[field] = delta

    note = ""
    raw_note = raw.get("note")
    if isinstance(raw_note, str):
        note = raw_note.strip()[:NOTE_MAX_CHARS]

    return {
        "intent": intent,
        "target_poi_id": target_poi_id,
        "target_npc_id": target_npc_id,
        "say": say,
        "state_delta": state_delta,
        "trigger_event": _clean_id(raw.get("trigger_event")),
        "note": note,
    }


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


def _format_clock(env: dict) -> str:
    """Render ``time_of_day`` minutes as ``第 N 天 HH:MM（季节）``.

    把 ``time_of_day`` 分钟渲染成 ``第 N 天 HH:MM（季节）``。
    """
    raw_minutes = env.get("time_of_day")
    minutes = int(raw_minutes) % 1440 if isinstance(raw_minutes, (int, float)) else 0
    day = env.get("day")
    day_text = f"第{int(day)}天 " if isinstance(day, int) and day > 0 else ""
    season = env.get("season")
    season_text = f"（{season}）" if isinstance(season, str) and season else ""
    return f"{day_text}{minutes // 60:02d}:{minutes % 60:02d}{season_text}"


def build_prompt(npc_id: str) -> str:
    """Build the user-side snapshot prompt for one NPC.

    为单个 NPC 拼出用户侧的快照 prompt。

    Raises :class:`NpcThinkerError` (``code="npc_not_found"``) for an
    unknown id — a route layer would translate that into a stable 404.
    未知 id 抛 :class:`NpcThinkerError`（``code="npc_not_found"``），
    路由层可据此转成稳定的 404。
    """
    from xijian_api.stubs import npcs as npcs_stub

    record = npcs_stub.get(npc_id)
    if record is None:
        raise NpcThinkerError(
            f"npc {npc_id!r} not found", code="npc_not_found", param=npc_id
        )
    return _build_prompt_for(record)


def _build_prompt_for(record: dict) -> str:
    """Render the snapshot lines for an already-loaded NPC record.

    为已加载的 NPC 记录渲染快照文本。
    """
    from xijian_api.stubs import events as events_stub
    from xijian_api.stubs import pois as pois_stub
    from xijian_api.stubs import state
    from xijian_api.stubs import world_environment, worlds

    world_id = record.get("world_id") or ""
    world = worlds.get(world_id) or {}
    try:
        env = world_environment.ensure_environment(world_id) or {}
    except Exception:  # noqa: BLE001 — a broken environment must not block thinking
        env = {}
    state_json = record.get("state_json") or {}

    lines = [
        "现在的处境：",
        f"世界：{world.get('name') or world_id}",
        f"时间：{_format_clock(env)}",
        f"天气：{env.get('weather', 'unknown')}",
        f"你：{record.get('name') or record.get('id')}，{(record.get('persona_doc') or '（无设定）')[:200]}",
        "你的状态："
        + "，".join(
            f"{field}={state_json.get(field, '未知')}" for field in ("mood", "energy", "alert")
        ),
    ]

    current_poi = _current_poi(record)
    if current_poi is not None:
        lines.append(
            f"你所在的位置：{current_poi.get('name') or current_poi.get('id')}"
            f"（{current_poi.get('id')}）"
        )
    else:
        lines.append("你所在的位置：未记录")

    peers = _peer_npcs(record)
    if peers:
        lines.append("同在这个位置的其他人：")
        for peer in peers:
            lines.append(f"- {peer.get('name') or peer.get('id')}（{peer.get('id')}）")
    else:
        lines.append("同在这个位置的其他人：无")

    instances = [
        inst for inst in state.world_event_instances.values()
        if inst.get("world_id") == world_id
    ]
    instances.sort(key=lambda inst: float(inst.get("fired_at") or 0.0), reverse=True)
    lines.append("最近发生的事：")
    if instances:
        for inst in instances[:RECENT_EVENT_LIMIT]:
            event_record = state.world_events.get(inst.get("event_id")) or {}
            lines.append(
                f"- {event_record.get('name') or inst.get('event_id')}"
                f"（{event_record.get('kind') or 'common'}）"
            )
    else:
        lines.append("- 暂无")

    world_pois = pois_stub.list_for_world(world_id)
    world_pois.sort(key=lambda poi: poi.get("id", ""))
    lines.append("可去的 POI：")
    if world_pois:
        for poi in world_pois[:PROMPT_POI_LIMIT]:
            lines.append(f"- {poi.get('id')} {poi.get('name')}（{poi.get('kind')}）")
    else:
        lines.append("- 暂无")

    enabled_events = events_stub.list_events(world_id=world_id, enabled_only=True)
    lines.append("可以触发的世界事件：")
    if enabled_events:
        for event_record in enabled_events[:PROMPT_EVENT_LIMIT]:
            lines.append(f"- {event_record.get('id')} {event_record.get('name')}")
    else:
        lines.append("- 暂无")

    lines.append("请决定你接下来要做什么，只输出 JSON。")
    return "\n".join(lines)


def _current_poi(record: dict) -> dict | None:
    """Return the POI record the NPC is currently at, if any.

    返回 NPC 当前所在的 POI 记录（可能没有）。
    """
    from xijian_api.stubs import pois as pois_stub

    poi_id = (record.get("state_json") or {}).get("poi_id")
    if not isinstance(poi_id, str) or not poi_id:
        return None
    poi = pois_stub.get(poi_id)
    if poi is None or poi.get("world_id") != record.get("world_id"):
        return None
    return poi


def _peer_npcs(record: dict) -> list[dict]:
    """Return other living NPCs standing at the same POI (cap 5).

    返回站在同一 POI 的其他活着 NPC（上限 5 个）。
    """
    from xijian_api.stubs import npcs as npcs_stub

    poi_id = (record.get("state_json") or {}).get("poi_id")
    if not isinstance(poi_id, str) or not poi_id:
        return []
    peers: list[dict] = []
    for other in npcs_stub.list_for_world(record.get("world_id") or "", alive_only=True):
        if other.get("id") == record.get("id"):
            continue
        if (other.get("state_json") or {}).get("poi_id") != poi_id:
            continue
        peers.append(other)
        if len(peers) >= PROMPT_PEER_LIMIT:
            break
    return peers


# ---------------------------------------------------------------------------
# Model call
# ---------------------------------------------------------------------------


def _build_messages(record: dict) -> list[dict]:
    """Assemble the two-message chat payload for one NPC.

    为单个 NPC 组装两条消息的聊天请求体。
    """
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": _build_prompt_for(record)},
    ]


def _default_complete(messages: list[dict]) -> str:
    """Ask the chat stub for one completion and return its text.

    向聊天存根要一次补全并返回文本。

    Deliberately the plain ``chat_stub.complete`` path: no ``xijian``
    block, therefore no character-context injection and no recall
    pipeline (design §4.5).
    刻意走最普通的 ``chat_stub.complete`` 路径：不传 ``xijian`` 块，
    因此不注入角色上下文、不走召回管线（设计 §4.5）。
    """
    from xijian_api.stubs import chat as chat_stub

    response = chat_stub.complete(
        messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE
    )
    if isinstance(response, tuple):
        # The safety layer answers ``(body, status)`` instead of a payload.
        # 安全层拦下时返回 ``(body, status)`` 而不是补全结果。
        return ""
    try:
        return response["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _call_model(
    messages: list[dict],
    complete: Callable[[list[dict]], str] | None,
) -> str:
    """Run one model round-trip under a hard timeout.

    在硬超时下跑一次模型往返。

    A fresh single-worker executor per call keeps a hung backend from
    blocking the *next* NPC: the abandoned thread is left to finish on
    its own while the tick moves on.
    每次调用用一个新的单线程执行器，卡住的后端不会堵住下一个 NPC：
    被放弃的线程自己跑完，tick 继续往下走。
    """
    timeout = _timeout_seconds()
    invoke = complete if complete is not None else _default_complete
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="xijian-npc-think"
    )
    try:
        future = pool.submit(invoke, messages)
        try:
            return future.result(timeout=timeout) or ""
        except TimeoutError as exc:
            raise _ThinkTimeout(f"think exceeded {timeout}s") from exc
    finally:
        pool.shutdown(wait=False)


# ---------------------------------------------------------------------------
# Intent application
# ---------------------------------------------------------------------------


def _write_memory(record: dict, kind: str, text: str) -> dict | None:
    """Write one private short-term memory entry for the NPC.

    给 NPC 写一条 private 的短期记忆。

    ``visibility`` is passed through even though this branch's
    ``memory.create`` does not read it yet — the key is part of the
    design, and the writer must not be the thing that drops it.
    ``visibility`` 照样传过去；本分支的 ``memory.create`` 目前还不认
    这个键，但它是设计的一部分，写的一方不该把它吞掉。
    """
    from xijian_api.stubs import memory as memory_stub

    payload = {
        "character_id": record.get("id"),
        "type": "short",
        "content": text,
        "importance": 0.35,
        "decay_score": 0.6,
        "source": "npc_think",
        "source_ref_id": record.get("id"),
        "tags": ["npc_think", kind, record.get("id")],
        "visibility": "private",
    }
    try:
        return memory_stub.create(payload)
    except Exception as exc:  # noqa: BLE001 — memory is best-effort here
        _LOGGER.warning("npc %s memory write failed: %s", record.get("id"), exc)
        return None


def _apply_intent(
    record: dict,
    intent: dict[str, Any],
    *,
    now: float,
) -> tuple[str, dict[str, Any], list[str]]:
    """Apply one whitelisted intent to the NPC and the world.

    把一份白名单内的意图应用到 NPC 与世界。

    Returns ``(effective_intent, applied, clamped)`` where ``clamped``
    lists the fields that had to be dropped because they pointed at
    something that does not exist in this world.
    返回 ``(实际生效的意图, applied, clamped)``；``clamped`` 列出因为
    指向本世界不存在的东西而被丢弃的字段。
    """
    from xijian_api.stubs import events as events_stub
    from xijian_api.stubs import npcs as npcs_stub
    from xijian_api.stubs import pois as pois_stub

    npc_id = record["id"]
    world_id = record.get("world_id") or ""
    state_json = record.setdefault("state_json", {})
    clamped: list[str] = []
    applied: dict[str, Any] = {
        "state_delta": {},
        "poi_id": None,
        "target_npc_id": None,
        "memory_id": None,
        "event_id": None,
        "event_instance_id": None,
    }
    intent_name = intent.get("intent") or "idle"

    for field, delta in (intent.get("state_delta") or {}).items():
        if not delta:
            continue
        try:
            npcs_stub.apply_npc_state_effect(
                npc_id, field, delta, reason="npc_think", ref_id=npc_id, now=now
            )
        except npcs_stub.NPCError as exc:
            _LOGGER.warning("npc %s state_delta.%s rejected: %s", npc_id, field, exc)
            clamped.append(f"state_delta.{field}")
            continue
        applied["state_delta"][field] = delta

    if intent_name == "move":
        target_id = intent.get("target_poi_id")
        target = pois_stub.get(target_id) if target_id else None
        if target is None or target.get("world_id") != world_id:
            clamped.append("target_poi_id")
            intent_name = "idle"
        else:
            state_json["poi_id"] = target["id"]
            state_json["position"] = target.get("name") or target["id"]
            state_json["activity"] = "moving"
            applied["poi_id"] = target["id"]

    if intent_name in ("speak", "react", "trade", "act"):
        target_npc_id = intent.get("target_npc_id")
        if target_npc_id:
            target_npc = npcs_stub.get(target_npc_id)
            if target_npc is None or target_npc.get("world_id") != world_id:
                clamped.append("target_npc_id")
            else:
                applied["target_npc_id"] = target_npc_id

        say = intent.get("say") or ""
        if intent_name in ("speak", "react") and not say:
            # A speak turn without words is a no-op — clamp it back.
            # 没有说话内容的 speak 是空动作 —— 夹回 idle。
            clamped.append("say")
            intent_name = "idle"
        else:
            activity = {
                "speak": "speaking",
                "react": "reacting",
                "trade": "trading",
                "act": "acting",
            }[intent_name]
            state_json["activity"] = activity
            if intent_name in ("speak", "act"):
                text = say if intent_name == "speak" else (intent.get("note") or "")
                if text:
                    entry = _write_memory(
                        record,
                        intent_name,
                        f"[{record.get('name') or npc_id}] "
                        f"{'说' if intent_name == 'speak' else '行动'}：{text}",
                    )
                    if entry is not None:
                        applied["memory_id"] = entry.get("id")

    if intent_name == "idle":
        state_json["activity"] = "idle"

    trigger_id = intent.get("trigger_event")
    if trigger_id:
        event_record = events_stub.get_event(trigger_id)
        if (
            event_record is None
            or event_record.get("world_id") != world_id
            or not event_record.get("is_enabled")
        ):
            clamped.append("trigger_event")
        else:
            try:
                instance = events_stub.fire_event(
                    trigger_id, affected_npcs=[npc_id], now=now
                )
            except Exception as exc:  # noqa: BLE001 — a bad event must not kill the round
                _LOGGER.warning("npc %s trigger_event %s failed: %s", npc_id, trigger_id, exc)
                clamped.append("trigger_event")
            else:
                if instance is not None:
                    applied["event_id"] = trigger_id
                    applied["event_instance_id"] = instance.get("id")

    return intent_name, applied, clamped


def _neighbour_pois(record: dict) -> list[dict]:
    """Return candidate POIs the NPC could step into, deterministically ordered.

    返回 NPC 可能走过去的候选 POI，顺序确定。

    Preference order: siblings under the same parent, then children of
    the current POI, then any leaf POI in the world, then anything else.
    优先顺序：同一个父节点下的兄弟、当前 POI 的子节点、世界内任意叶子
    POI，最后是其它任何 POI。
    """
    from xijian_api.stubs import pois as pois_stub

    world_id = record.get("world_id") or ""
    in_world = pois_stub.list_for_world(world_id)
    if not in_world:
        return []
    current_id = (record.get("state_json") or {}).get("poi_id")
    current = pois_stub.get(current_id) if isinstance(current_id, str) and current_id else None

    candidates: list[dict] = []
    if current is not None:
        parent_id = current.get("parent_id")
        candidates = [
            poi for poi in in_world
            if poi.get("parent_id") == parent_id and poi.get("id") != current.get("id")
        ]
        if not candidates:
            candidates = [
                poi for poi in in_world
                if poi.get("parent_id") == current.get("id")
            ]
    if not candidates:
        candidates = [
            poi for poi in in_world
            if poi.get("kind") in pois_stub.LEAF_KINDS and poi.get("id") != current_id
        ]
    if not candidates:
        candidates = [poi for poi in in_world if poi.get("id") != current_id]
    candidates.sort(key=lambda poi: poi.get("id", ""))
    return candidates


def _degraded_static(record: dict, *, now: float) -> tuple[str, dict[str, Any]]:
    """Run the deterministic fallback action (design §4.5 降级).

    执行确定性降级动作（设计 §4.5 降级）。

    Two effects, both reproducible: ``energy`` decays by
    :data:`DEGRADED_ENERGY_DECAY`, and the NPC steps to a neighbouring
    POI picked by a stable hash of ``(npc_id, time slot)``.
    两个效果都可复现：``energy`` 扣 :data:`DEGRADED_ENERGY_DECAY`，
    以及按 ``(npc_id, 时间槽)`` 的稳定哈希走到相邻 POI。
    """
    from xijian_api.stubs import npcs as npcs_stub

    npc_id = record["id"]
    state_json = record.setdefault("state_json", {})
    applied: dict[str, Any] = {"state_delta": {}, "poi_id": None}
    try:
        npcs_stub.apply_npc_state_effect(
            npc_id,
            "energy",
            -DEGRADED_ENERGY_DECAY,
            reason="degraded_static",
            ref_id=npc_id,
            now=now,
        )
    except npcs_stub.NPCError as exc:
        _LOGGER.warning("npc %s degraded energy decay failed: %s", npc_id, exc)
    else:
        applied["state_delta"]["energy"] = -DEGRADED_ENERGY_DECAY

    candidates = _neighbour_pois(record)
    if not candidates:
        state_json["activity"] = "idle"
        return "idle", applied

    slot = int(float(now) // think_interval_seconds())
    target = candidates[_stable_index(f"{npc_id}:{slot}", len(candidates))]
    state_json["poi_id"] = target["id"]
    state_json["position"] = target.get("name") or target["id"]
    state_json["activity"] = "moving"
    applied["poi_id"] = target["id"]
    return "move", applied


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def think_once(
    npc_id: str,
    *,
    complete: Callable[[list[dict]], str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Run one thinking round for ``npc_id`` and return the decision.

    为 ``npc_id`` 跑一轮思考并返回决策记录。

    ``complete`` lets tests inject a fake completion
    (``complete(messages) -> str``); the default path calls
    :func:`_default_complete`.
    ``complete`` 供测试注入假补全（``complete(messages) -> str``）；
    默认路径调 :func:`_default_complete`。

    Never raises for model trouble: backend errors, timeouts and non-JSON
    answers degrade to the static action and are logged.  The only
    exception is validation of the NPC id itself
    (:class:`NpcThinkerError`, ``code="npc_not_found"``).
    模型层面出问题不抛异常：后端报错、超时、非 JSON 一律降级为静态
    动作并记日志。唯一会抛的是 NPC id 校验
    （:class:`NpcThinkerError`，``code="npc_not_found"``）。
    """
    from xijian_api.stubs import npcs as npcs_stub
    from xijian_api.stubs import state

    record = npcs_stub.get(npc_id)
    if record is None:
        raise NpcThinkerError(
            f"npc {npc_id!r} not found", code="npc_not_found", param=npc_id
        )

    timestamp = float(now) if now is not None else now_ts()
    world_id = record.get("world_id") or ""

    if not record.get("is_alive", True):
        return {
            "npc_id": npc_id,
            "world_id": world_id,
            "intent": "idle",
            "reason": "not_alive",
            "detail": None,
            "degraded": False,
            "applied": {},
            "clamped": [],
            "at": timestamp,
            "last_think_at": record.get("last_think_at"),
        }

    intent: dict[str, Any] | None = None
    detail: str | None = None
    reason = "model"
    raw_text = ""
    try:
        raw_text = _call_model(_build_messages(record), complete)
    except _ThinkTimeout as exc:
        _LOGGER.warning("npc %s think timed out: %s", npc_id, exc)
        reason = "timeout"
        detail = "timeout"
    except Exception as exc:  # noqa: BLE001 — a dead backend degrades, never raises
        _LOGGER.warning("npc %s think backend failed: %s", npc_id, exc)
        reason = "degraded_static"
        detail = "backend_error"
    else:
        intent = parse_intent(raw_text)
        if intent is None:
            reason = "degraded_static"
            detail = "non_json"

    clamped: list[str] = []
    if intent is not None:
        effective_intent, applied, clamped = _apply_intent(record, intent, now=timestamp)
    else:
        effective_intent, applied = _degraded_static(record, now=timestamp)

    record["last_think_at"] = timestamp
    state.npcs[npc_id] = record

    npcs_stub._append_log(
        npc_id=npc_id,
        world_id=world_id,
        action="think",
        reason=reason,
        detail=detail,
        now=timestamp,
    )
    if reason == "timeout":
        # The timeout and the fallback it triggered are separate facts:
        # operators need to see both "the model hung" and "we moved on".
        # 超时和它触发的降级是两件事：运维要同时看到「模型卡住了」和
        # 「我们继续往下走了」。
        npcs_stub._append_log(
            npc_id=npc_id,
            world_id=world_id,
            action="think",
            reason="degraded_static",
            detail="timeout",
            now=timestamp,
        )

    return {
        "npc_id": npc_id,
        "world_id": world_id,
        "intent": effective_intent,
        "reason": reason,
        "detail": detail,
        "degraded": reason != "model",
        "applied": applied,
        "clamped": clamped,
        "at": timestamp,
        "last_think_at": timestamp,
    }


__all__ = [
    "ENV_FLAG",
    "INTERVAL_ENV",
    "DEFAULT_INTERVAL_SECONDS",
    "THINK_TIMEOUT_S",
    "MAX_TOKENS",
    "TEMPERATURE",
    "INTENTS",
    "SAY_MAX_CHARS",
    "STATE_DELTA_FIELDS",
    "STATE_DELTA_LIMIT",
    "DEGRADED_ENERGY_DECAY",
    "NpcThinkerError",
    "think_enabled",
    "think_interval_seconds",
    "parse_intent",
    "build_prompt",
    "think_once",
]
