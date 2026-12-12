"""World director — one dedicated AI pass that keeps the world self-consistent.
世界导演 — 用一次独立的 AI 调用维持世界的自洽（A4，设计 §4.7）。

The world is not a bag of static fields: weather, time of day, NPC mood and
the events in flight have to agree with each other.  A dedicated director does
that one job:
世界不是一堆静态字段：天气、时段、NPC 的状态、正在发生的事彼此要对得上。
这里放一个专门的「导演」，只干这一件事：

* every tick it reads one world snapshot: environment, economy, recent fired
  events, POIs and a short NPC roster
* 每轮读一次世界快照：环境、经济、最近触发的事件、POI 与精简后的 NPC 名单
* the model answers with one JSON patch and nothing else
* 模型只输出一个 JSON 补丁，别的都不收
* strict validation: unknown keys dropped, out-of-range values clamped, a
  non-JSON answer abandons the round
* 严格校验：认不出的键丢掉、越界的值夹回、非 JSON 放弃这一轮
* it applies through ``world_environment`` / ``npcs`` / ``events`` and never
  writes character state or advances a plot on its own
* 应用走 ``world_environment`` / ``npcs`` / ``events``，自己不写角色状态、
  不推进剧情
* every decision lands in ``state.world_audit_log`` (action ``director``).
  The module keeps no authoritative history of its own — a process restart
  loses nothing.
* 每次决策写进 ``state.world_audit_log``（action 为 ``director``）。模块
  自己不保存权威历史，进程重启不丢任何东西。

Writable fields / 可改字段
--------------------------
``weather`` / ``time_of_day`` (already there), plus ``note``, ``season``
(only when the current day has already crossed into that season), a bounded
``npc_state_hint`` (``{npc_id: {"mood": delta}}``, at most 3 NPCs, delta in
[-20, 20]) and ``event_hint`` (one event id that already exists in this world
and is enabled — the director cannot invent events).
``weather`` / ``time_of_day``（原有），外加 ``note``、``season``（仅当
当前日期已经跨进那一季时）、有界的 ``npc_state_hint``
（``{npc_id: {"mood": delta}}``，最多 3 个 NPC，delta ∈ [-20, 20]）与
``event_hint``（一个本世界已存在且启用的事件 id，导演不能自己造事件）。

Prompt budget / prompt 预算
--------------------------
The prompt is capped by construction: 5 NPCs, 80 characters of persona each,
12 POIs, 5 recent events.  A world library can grow without bound and the
prompt stays around 1500 tokens.
prompt 由结构限死：NPC 5 个、persona 各 80 字、POI 12 个、最近事件 5 条。
世界库再大，prompt 也稳定在 1500 token 左右。

Environment variables / 环境变量
--------------------------------
``XIJIAN_WORLD_DIRECTOR=0`` — disable the scheduler (the test suite sets 0)
``XIJIAN_WORLD_DIRECTOR=0`` — 关掉调度器（测试套件置 0）
``XIJIAN_WORLD_DIRECTOR_SECONDS`` — interval in seconds, default 300
``XIJIAN_WORLD_DIRECTOR_SECONDS`` — 间隔秒数，默认 300
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from typing import Any

from xijian_api.utils.time import now_ts

_LOGGER = logging.getLogger("xijian_api.world_director")

_SCHED_ENV_FLAG = "XIJIAN_WORLD_DIRECTOR"
_SCHED_ENV_SECONDS = "XIJIAN_WORLD_DIRECTOR_SECONDS"
DEFAULT_INTERVAL_SECONDS = 300

#: Maximum audit entries read back per world.
#: 每个世界最多读回的审计条目数。
MAX_LOG_ENTRIES = 200

#: Prompt caps (design §4.7 prompt slimming).
#: prompt 上限（设计 §4.7 prompt 瘦身）。
MAX_PROMPT_NPCS = 5
MAX_PROMPT_POIS = 12
MAX_PROMPT_EVENTS = 5
PERSONA_PROMPT_CHARS = 80
DESCRIPTION_PROMPT_CHARS = 240
NAME_PROMPT_CHARS = 40

#: Bounds on the director's NPC mood nudge.
#: 导演对 NPC 心情的微调边界。
MAX_NPC_HINTS = 3
NPC_HINT_MAX_DELTA = 20

#: Maximum characters kept in ``note``.
#: ``note`` 保留的最大字符数。
MAX_NOTE_CHARS = 200

#: Allowed weather values.  A closed set — a model that invents a word must
#: not be able to break the frontend renderer.
#: 允许的天气值。闭集 —— 防止模型造词把前端搞坏。
WEATHER_VALUES = ("clear", "cloudy", "overcast", "rain", "storm", "snow", "fog", "windy")

#: Allowed season values.  Kept in sync with ``world_environment.SEASON_ORDER``
#: by a test — ``parse_directive`` stays a pure function and does not import
#: the environment stub.
#: 允许的季节值。由测试保证与 ``world_environment.SEASON_ORDER`` 一致；
#: ``parse_directive`` 因此保持纯函数，不引入环境存根。
SEASON_VALUES = ("spring", "summer", "autumn", "winter")

#: Audit action under which decisions are persisted.
#: 决策落盘使用的审计 action。
AUDIT_ACTION = "director"

_TICK_THREAD: threading.Thread | None = None
_TICK_STOP = threading.Event()
_TICK_LOCK = threading.Lock()

_DIRECTOR_PROMPT = """你是这个世界的导演，负责让世界状态前后自洽。
只输出一个 JSON 对象，不要解释，不要 Markdown 代码块。

可用字段（都可以省略）：
- "weather": 取值为 {weathers} 之一
- "time_of_day": 0 到 1439 的整数，表示当天第几分钟
- "season": 只有当「今天」已经跨进新一季、而记录还停在上一季时才填；取值为 {seasons} 之一
- "npc_state_hint": {{"<npc_id>": {{"mood": delta}}}}，最多 {max_npcs} 个 NPC，delta 取 -{delta} 到 {delta}
- "event_hint": 一个本世界已存在且启用的事件 id，表示建议现在触发它
- "note": 一句话说明你为什么这样调整（给维护者看，不会展示给用户）

规则：
- 只在世界确实需要一个新状态时才改动；不需要改动就给 {{}}。
- 不要一次跨度太大（比如几分钟内从清晨跳到深夜）。
- 不要写角色台词、不要推进剧情、不要编造 NPC id 或事件 id。"""


def _clamp_time(value: Any) -> int | None:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    return minutes % 1440


def _parse_npc_hints(raw: Any) -> dict[str, dict[str, float]]:
    """Normalise the ``npc_state_hint`` block; invalid entries are dropped.

    规范化 ``npc_state_hint`` 区块；非法条目直接丢掉。

    Only ``mood`` deltas are accepted, at most :data:`MAX_NPC_HINTS` NPCs,
    each delta clamped into ``[-NPC_HINT_MAX_DELTA, +NPC_HINT_MAX_DELTA]``.
    只接受 ``mood`` 增量，最多 :data:`MAX_NPC_HINTS` 个 NPC，每个增量
    夹进 ``[-NPC_HINT_MAX_DELTA, +NPC_HINT_MAX_DELTA]``。
    """
    if not isinstance(raw, dict):
        return {}
    hints: dict[str, dict[str, float]] = {}
    for npc_id, spec in raw.items():
        if len(hints) >= MAX_NPC_HINTS:
            break
        if not isinstance(npc_id, str) or not npc_id.strip():
            continue
        if not isinstance(spec, dict):
            continue
        delta = spec.get("mood")
        if isinstance(delta, bool) or not isinstance(delta, (int, float)):
            continue
        value = float(delta)
        if not math.isfinite(value):
            continue
        value = max(-float(NPC_HINT_MAX_DELTA), min(float(NPC_HINT_MAX_DELTA), value))
        hints[npc_id.strip()] = {"mood": round(value, 3)}
    return hints


def parse_directive(text: str) -> dict[str, Any]:
    """Parse the model output into a legal patch; ``{}`` when unparseable.
    把模型输出解析成合法补丁；解析不出来就返回 ``{}``。

    Tolerates one outer ```json fence; beyond that it never guesses.  Unknown
    keys are dropped, ``time_of_day`` wraps into a day, ``season`` must be in
    :data:`SEASON_VALUES`, NPC hints are bounded and event hints are kept as
    bare ids (existing/enabled/world checks need state and happen in
    :func:`run_once`).
    容忍外面包一层 ```json，除此之外不做猜测。认不出的键丢掉，
    ``time_of_day`` 按一天取模，``season`` 必须在 :data:`SEASON_VALUES` 里，
    NPC 提示做夹回，事件提示只保留裸 id（是否存在、是否启用、是否属于本
    世界需要读状态，放在 :func:`run_once` 里判断）。
    """
    if not isinstance(text, str):
        return {}
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`")
        if body.startswith("json"):
            body = body[4:]
        body = body.strip()
    start = body.find("{")
    end = body.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        raw = json.loads(body[start:end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(raw, dict):
        return {}

    directive: dict[str, Any] = {}
    weather = raw.get("weather")
    if isinstance(weather, str) and weather in WEATHER_VALUES:
        directive["weather"] = weather
    minutes = _clamp_time(raw.get("time_of_day"))
    if minutes is not None:
        directive["time_of_day"] = minutes
    season = raw.get("season")
    if isinstance(season, str) and season in SEASON_VALUES:
        directive["season"] = season
    hints = _parse_npc_hints(raw.get("npc_state_hint"))
    if hints:
        directive["npc_state_hint"] = hints
    event_hint = raw.get("event_hint")
    if isinstance(event_hint, str) and event_hint.strip():
        directive["event_hint"] = event_hint.strip()[:64]
    note = raw.get("note")
    if isinstance(note, str) and note.strip():
        directive["note"] = note.strip()[:MAX_NOTE_CHARS]
    return directive


def _minutes_ago(fired_at: Any, now: float) -> str:
    """Human-readable "how long ago" for one fired event.
    为一条已触发事件给出可读的「多久以前」。
    """
    try:
        delta = now - float(fired_at)
    except (TypeError, ValueError):
        return "时间未知"
    if delta < 60:
        return "刚刚"
    return f"{int(delta // 60)} 分钟前"


def build_prompt(world_id: str, *, now: float | None = None) -> str:
    """Assemble the snapshot the director sees this round.
    拼出导演这一轮看到的快照。

    Contents: world name/description, season + day, environment, economy
    (inflation / liquidity), the five most recently fired events, at most
    twelve POIs (name + kind) and at most five NPCs (persona truncated to 80
    characters).  Reading the economy bucket never materialises a record — a
    prompt must not have side effects.
    内容包括：世界名与描述、季节与天数、环境、经济（通胀率 / 流动性）、
    最近五条已触发事件、最多十二个 POI（名称 + kind）、最多五个 NPC
    （persona 截断 80 字）。读取经济桶不会物化记录 —— prompt 不能有副作用。
    """
    from xijian_api.stubs import events as events_stub
    from xijian_api.stubs import pois as pois_stub
    from xijian_api.stubs import state
    from xijian_api.stubs import world_economy_state as economy_state
    from xijian_api.stubs import world_environment, worlds

    timestamp = float(now) if now is not None else float(now_ts())
    world = worlds.get(world_id) or {}
    env = world_environment.ensure_environment(world_id)
    description = (world.get("description") or "（无描述）")[:DESCRIPTION_PROMPT_CHARS]
    day = env.get("day", 1)
    season = env.get("season") or "unknown"

    economy = state.world_economy_state.get(world_id) or {}
    inflation = economy.get("inflation_rate", economy_state.DEFAULT_INFLATION_RATE)
    liquidity = economy.get("liquidity_index", economy_state.DEFAULT_LIQUIDITY_INDEX)

    lines = [
        f"世界：{world.get('name', world_id)}",
        f"世界观：{description}",
        f"季节：{season}（第 {day} 天）",
        f"当前天气：{env.get('weather', 'unknown')}",
        f"当前时间（分钟）：{env.get('time_of_day', 0)}（1440 分钟制）",
        f"光照：{env.get('light_level', 0.5)}",
        f"经济：通胀率 {inflation}，流动性 {liquidity}",
    ]

    instances = events_stub.list_instances(world_id=world_id, limit=MAX_PROMPT_EVENTS)
    lines.append("最近事件：")
    if instances:
        for instance in instances[:MAX_PROMPT_EVENTS]:
            event_key = instance.get("event_id")
            event_record = (
                events_stub.get_event(event_key) if isinstance(event_key, str) else None
            ) or {}
            name = (event_record.get("name") or event_key or "未知事件")
            affected = instance.get("affected_npcs") or []
            lines.append(
                f"- {str(name)[:NAME_PROMPT_CHARS]}：{_minutes_ago(instance.get('fired_at'), timestamp)}，"
                f"影响 {len(affected)} 个 NPC"
            )
    else:
        lines.append("- （无）")

    poi_list = pois_stub.list_for_world(world_id)[:MAX_PROMPT_POIS]
    lines.append(f"地点（最多 {MAX_PROMPT_POIS} 个）：")
    if poi_list:
        for poi in poi_list:
            lines.append(
                f"- {str(poi.get('name') or poi.get('id'))[:NAME_PROMPT_CHARS]}（{poi.get('kind', 'unknown')}）"
            )
    else:
        lines.append("- （无）")

    npc_list = [n for n in state.npcs.values() if n.get("world_id") == world_id]
    lines.append(f"世界里的 NPC（最多 {MAX_PROMPT_NPCS} 个）：")
    if npc_list:
        for npc in npc_list[:MAX_PROMPT_NPCS]:
            lines.append(
                f"- {npc.get('name', npc.get('id'))}："
                f"{(npc.get('persona_doc') or '')[:PERSONA_PROMPT_CHARS]}"
            )
    else:
        lines.append("- （无）")
    return "\n".join(lines)


def run_once(world_id: str, *, complete=None, now: float | None = None) -> dict[str, Any]:
    """Run one director round: snapshot → model → validate → apply.
    跑一轮导演：取快照 → 问模型 → 校验 → 应用。

    ``complete`` injects a fake completion function (tests): it takes the
    message list and returns text.  State-dependent whitelists live here, not
    in :func:`parse_directive`: NPC hints must point at NPCs of this world,
    and an event hint must be an existing, enabled event of this world.
    ``season`` is accepted only when the current day has already crossed into
    that season — the director repairs a stale season record, it never moves
    the calendar.
    ``complete`` 允许注入一个假的补全函数（测试用），接收消息列表、返回文本。
    需要读状态的白名单放在这里而不是 :func:`parse_directive` 里：NPC 提示
    必须指向本世界的 NPC，事件提示必须是本世界已存在且启用的事件。``season``
    只在当前日期已经跨进那一季时才接受 —— 导演修正的是滞后的季节记录，
    它不能改日历。
    """
    from xijian_api.stubs import npcs as npcs_stub
    from xijian_api.stubs import state
    from xijian_api.stubs import world_environment

    timestamp = float(now) if now is not None else float(now_ts())
    prompt = build_prompt(world_id, now=timestamp)
    system = _DIRECTOR_PROMPT.format(
        weathers=", ".join(WEATHER_VALUES),
        seasons=", ".join(SEASON_VALUES),
        max_npcs=MAX_NPC_HINTS,
        delta=NPC_HINT_MAX_DELTA,
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    raw_text = ""
    try:
        if complete is None:
            raw_text = _ask_model(messages)
        else:
            raw_text = complete(messages) or ""
    except Exception as exc:  # noqa: BLE001 - backend unavailable must not kill the tick thread
        _LOGGER.warning("world director backend failed for %s: %s", world_id, exc)
        return _record(world_id, {"applied": {}, "error": str(exc)}, now=timestamp)

    directive = parse_directive(raw_text)
    env = world_environment.ensure_environment(world_id)
    dropped: list[dict[str, Any]] = []
    applied: dict[str, Any] = {}

    patch: dict[str, Any] = {}
    for key in ("weather", "time_of_day"):
        if key in directive:
            patch[key] = directive[key]
    season_hint = directive.get("season")
    if season_hint is not None:
        try:
            current_day = int(env.get("day") or 1)
        except (TypeError, ValueError):
            current_day = 1
        canonical = world_environment.season_for_day(current_day)
        if season_hint != canonical:
            dropped.append({
                "key": "season",
                "value": season_hint,
                "reason": "season_does_not_match_day",
            })
        elif env.get("season") != season_hint:
            patch["season"] = season_hint
    if patch:
        world_environment.patch_environment(world_id, patch, now=timestamp)
        applied.update(patch)

    npc_hints: dict[str, dict[str, float]] = {}
    for npc_id, spec in (directive.get("npc_state_hint") or {}).items():
        npc_record = state.npcs.get(npc_id)
        if npc_record is None or npc_record.get("world_id") != world_id:
            dropped.append({"key": "npc_state_hint", "npc_id": npc_id, "reason": "unknown_npc"})
            continue
        delta = spec.get("mood")
        try:
            npcs_stub.apply_npc_state_effect(
                npc_id, "mood", float(delta), reason="director", now=timestamp
            )
        except Exception as exc:  # noqa: BLE001 - one bad hint must not lose the round
            _LOGGER.debug("director mood hint for %s failed: %s", npc_id, exc)
            dropped.append({"key": "npc_state_hint", "npc_id": npc_id, "reason": "apply_failed"})
            continue
        npc_hints[npc_id] = {"mood": float(delta)}

    event_result: dict[str, Any] | None = None
    event_id = directive.get("event_hint")
    if event_id:
        event_record = state.world_events.get(event_id)
        if event_record is None:
            dropped.append({"key": "event_hint", "value": event_id, "reason": "unknown_event"})
        elif event_record.get("world_id") != world_id:
            dropped.append({"key": "event_hint", "value": event_id, "reason": "other_world"})
        elif not event_record.get("is_enabled"):
            dropped.append({"key": "event_hint", "value": event_id, "reason": "disabled"})
        else:
            from xijian_api.stubs import events as events_stub

            instance = events_stub.fire_event(event_id, now=timestamp)
            if instance is None:
                dropped.append({"key": "event_hint", "value": event_id, "reason": "fire_failed"})
            else:
                event_result = {
                    "event_id": event_id,
                    "instance_id": instance.get("id"),
                }

    entry = {
        "applied": applied,
        "note": directive.get("note"),
        "raw": raw_text[:400],
        "npc_state_hint": npc_hints,
        "event_hint": event_result,
        "dropped": dropped,
    }
    return _record(world_id, entry, now=timestamp)


def _ask_model(messages: list[dict]) -> str:
    """Ask the chat pipeline for one JSON object, with minimal parameters.
    走聊天管线要一段 JSON，用最小参数，不注入角色上下文。
    """
    from xijian_api.stubs import chat as chat_stub

    response = chat_stub.complete(messages, max_tokens=400, temperature=0.4)
    if isinstance(response, tuple):  # 安全层拦下时返回 (body, status)
        return ""
    try:
        return response["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _audit_entries(world_id: str) -> list[dict]:
    """Read the persisted decision history, newest first.
    读取已落盘的决策历史，新者优先。

    The audit log is the source of truth.  ``seq`` (written into the payload)
    breaks ties when two rounds land inside the same clock tick.
    审计日志是唯一权威。payload 里的 ``seq`` 在同一时钟刻内落两轮时做次序
    判据。
    """
    from xijian_api.stubs import world_audit

    rows = world_audit.list_log(
        world_id=world_id, action=AUDIT_ACTION, limit=MAX_LOG_ENTRIES
    )
    entries: list[dict] = []
    for row in rows:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        entry = dict(payload)
        entry.setdefault("at", row.get("created_at"))
        entry["audit_id"] = row.get("id")
        entry["seq"] = int(payload.get("seq") or 0)
        entries.append(entry)
    entries.sort(
        key=lambda e: (float(e.get("at") or 0.0), int(e.get("seq") or 0)),
        reverse=True,
    )
    return entries


def _next_seq(world_id: str) -> int:
    """Next ordering number for this world's decision history.
    这个世界决策历史的下一序号。
    """
    top = 0
    for entry in _audit_entries(world_id):
        seq = entry.get("seq")
        if isinstance(seq, int) and seq > top:
            top = seq
    return top + 1


def _record(world_id: str, entry: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Persist one decision to the world audit log and return it.
    把一次决策落进世界审计日志并返回它。

    ``state.world_audit_log`` is the authoritative store; nothing here keeps
    a module-level copy that a restart could silently lose.
    ``state.world_audit_log`` 是权威存储；这里不保留任何会在重启后悄悄
    丢失的模块级副本。
    """
    from xijian_api.stubs import world_audit

    timestamp = float(now) if now is not None else float(now_ts())
    entry = dict(entry)
    entry.setdefault("at", timestamp)
    entry["seq"] = _next_seq(world_id)
    world_audit.record(
        world_id=world_id,
        action=AUDIT_ACTION,
        actor="scheduler",
        payload=entry,
        now=timestamp,
    )
    return entry


def history(world_id: str, limit: int = 20) -> list[dict]:
    """Return the persisted decision history, newest first.
    返回已落盘的决策历史，新者优先。
    """
    return _audit_entries(world_id)[:limit]


# ---------------------------------------------------------------------------
# Scheduler / 调度
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    raw = os.environ.get(_SCHED_ENV_SECONDS, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_INTERVAL_SECONDS)
    return max(30.0, value)


def _loop() -> None:
    while not _TICK_STOP.wait(_current_interval()):
        try:
            for world_id in _active_world_ids():
                run_once(world_id)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("world director tick failed: %s", exc)


def _active_world_ids() -> list[str]:
    from xijian_api.stubs import state

    ids: list[str] = []
    for world_id, record in list(state.worlds.items()):
        if record.get("director_enabled", True) is False:
            continue
        ids.append(world_id)
    return ids


def start_scheduler() -> dict[str, Any]:
    global _TICK_THREAD
    if os.environ.get(_SCHED_ENV_FLAG) == "0":
        return {"started": False, "reason": "disabled_by_env"}
    with _TICK_LOCK:
        if _TICK_THREAD is not None and _TICK_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        _TICK_STOP.clear()
        _TICK_THREAD = threading.Thread(target=_loop, name="xijian-world-director", daemon=True)
        _TICK_THREAD.start()
    return {"started": True, "interval_s": _current_interval()}


def stop_scheduler() -> dict[str, Any]:
    global _TICK_THREAD
    with _TICK_LOCK:
        _TICK_STOP.set()
        thread = _TICK_THREAD
        _TICK_THREAD = None
    if thread is not None:
        thread.join(timeout=1.0)
    return {"stopped": True}


def scheduler_status() -> dict[str, Any]:
    with _TICK_LOCK:
        running = _TICK_THREAD is not None and _TICK_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "enabled_by_env": os.environ.get(_SCHED_ENV_FLAG) != "0",
    }


def seed_default() -> None:
    """Start the scheduler thread when the env flag allows it.  Idempotent.
    环境变量允许时启动调度线程。幂等。
    """
    if os.environ.get(_SCHED_ENV_FLAG) != "0":
        start_scheduler()


def reset_for_testing() -> None:
    """Stop the scheduler.  The persisted history is left alone on purpose.
    停止调度器。落盘的历史刻意不动。
    """
    stop_scheduler()


__all__ = [
    "AUDIT_ACTION",
    "DESCRIPTION_PROMPT_CHARS",
    "DEFAULT_INTERVAL_SECONDS",
    "MAX_LOG_ENTRIES",
    "MAX_NOTE_CHARS",
    "MAX_NPC_HINTS",
    "MAX_PROMPT_EVENTS",
    "MAX_PROMPT_NPCS",
    "MAX_PROMPT_POIS",
    "NAME_PROMPT_CHARS",
    "NPC_HINT_MAX_DELTA",
    "PERSONA_PROMPT_CHARS",
    "SEASON_VALUES",
    "WEATHER_VALUES",
    "build_prompt",
    "history",
    "parse_directive",
    "reset_for_testing",
    "run_once",
    "scheduler_status",
    "seed_default",
    "start_scheduler",
    "stop_scheduler",
]
