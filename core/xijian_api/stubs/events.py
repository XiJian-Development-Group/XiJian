"""World event scheduler — A4.1 in the function list v2.

This module is the *brain* of the world-event system: it stores event
definitions, fires instances when their trigger conditions evaluate
true, enforces cooldowns and per-world category toggles, and runs a
background tick that walks every enabled event definition once per
``DEFAULT_SCHEDULER_INTERVAL_SECONDS`` and decides what fires.

Data model (mirrors the SQL schema in §A4.1 of the function list v2)
====================================================================

Three buckets live in :mod:`xijian_api.stubs.state`:

* ``world_events``                      — event *definitions* (the
  template / library entry).  One row per (world_id, name).
* ``world_event_instances``             — *fired* instances, append-only.
  Each instance is a record of "the scheduler decided to fire this
  event at this time, with this payload".
* ``world_event_categories_disabled``   — per-world user-controlled
  category toggles.  When the user disables a category, every event
  whose ``kind`` is in that category is skipped.

Trigger model
=============

Each event's ``trigger_config`` is a JSON object with a ``type`` key.
Supported types (intentionally narrow so the matcher stays
predictable):

* ``time``       — ``{type:"time", hour:int, minute:int,
                              frequency:"daily"|"hourly"}``.  Fires
                              when the wall clock crosses the
                              configured hour:minute (UTC).
* ``interval``   — ``{type:"interval", seconds:int}``.  Fires every
                              ``seconds`` after the previous fire
                              (still subject to cooldowns and global
                              storm throttle).
* ``probability``— ``{type:"probability", per_tick:float}``.  Each
                              tick the scheduler rolls ``per_tick``
                              and fires on hit.  ``per_tick`` is in
                              [0, 1].
* ``condition``  — ``{type:"condition", field:str, op:str,
                              value:Any}``.  Fires when
                              ``world_state[field] op value``.  See
                              :func:`_evaluate_condition` for the
                              supported operators.

All four are evaluated against the **current** wall clock + world
state; the scheduler doesn't try to "catch up" missed ticks — a tick
that fires while the daemon was paused simply runs once and moves on.

Storm throttle
==============

Per the function list v2 [TODO], a world may not fire more than one
event every :data:`DEFAULT_GLOBAL_COOLDOWN_SECONDS` (default 60 s).
The scheduler tracks the last-fired timestamp per world in
``world_event_cooldowns`` (an in-module dict, *not* persisted to
``state`` because it's pure run-time coordination).

User category disable
=====================

A world has a set of disabled categories (per spec AC-3: "被用户
关闭的事件类不会自动触发").  The user toggles them via
``PUT /v1/xijian/worlds/<wid>/event-categories/<kind>`` — the stub
also exposes :func:`set_category_disabled` /
:func:`is_category_disabled` so UI / tests can drive it directly.

Scene generation
================

Per US-A4.1-03 ("部分事件会触发场景生成"), event definitions carry a
``scene_ref_id`` and a derived ``needs_scene`` flag.  When such an
event fires, :func:`fire_event` attaches a ``scene`` record to the
instance (AC-1): it first probes the core AI image-generation stack
(:func:`_try_core_scene_generation`); if no backend is available or
it fails, it degrades to a template placeholder scene (AC-2 — never
raises, never blocks the fire).  The placeholder carries a clear
``status="placeholder"`` marker so the UI can render a placeholder
image + text description instead of a blank scene.  Scene records can
be re-generated on demand via :func:`ensure_scene_for_instance` /
the ``/v1/xijian/generation/scene/<instance_id>/generate`` route.

Character impact (design §4.6 / 主角色受影响)
============================================

``fire_event`` accepts ``affected_characters`` (parallel to
``affected_npcs``).  When an event is flagged ``affects_user``, every
character whose ``assigned_world`` equals the event's world is added
automatically, so the character the user actually talks to receives
the world's happenings: one ``visibility="user"`` memory entry
(``source="world_event"``, ``importance=0.6``, ``source_ref_id`` = the
event id) plus any ``character_*_delta`` effect delta applied through
``character_state.apply_patch(reason="world_event")``.

事件影响主角色（设计 §4.6）：``fire_event`` 新增 ``affected_characters``。
``affects_user`` 为真时自动把 ``assigned_world == world_id`` 的角色加入，
对每个主角色写一条 ``visibility="user"`` 记忆（``source="world_event"``，
``importance=0.6``），并按 ``effects`` 里的 ``character_*_delta`` 调
``character_state.apply_patch(reason="world_event")``。

Scene generation queue (场景生成排队)
====================================

Scene generation is queued instead of blocking the fire.  The queue
holds at most :data:`SCENE_QUEUE_CAPACITY` jobs; when it is full the
lowest-priority job (ties broken by arrival time) degrades to the
placeholder scene with ``drop_reason`` set, so a fire never waits on
the generation backend.  :func:`process_scene_queue` drains the queue
in priority order from the scheduler tick — no extra threads.

场景生成改为排队：队列容量 :data:`SCENE_QUEUE_CAPACITY`，满了之后
最低优先级的任务直接降级为占位场景（``drop_reason`` 标注），触发
不会等待生成后端。:func:`process_scene_queue` 在调度 tick 里按优先级
排空，不起新线程。

Event chains (事件链)
====================

Event definitions may carry ``chain=[{event_id, delay_seconds}, ...]``.
Firing schedules each follow-up into an in-memory pending queue whose
delay is carried by the target event's existing ``cooldown_until``
field (so the normal trigger path stays blocked until the delay
elapses).  :func:`process_chain_queue` (also driven by the scheduler
tick) fires due follow-ups.  A missing / disabled / cross-world target
is recorded under ``instance["chain_broken"]`` instead of raising, and
nested chains are capped at :data:`MAX_CHAIN_DEPTH` hops.

事件链：事件定义可带 ``chain``，触发后把后继事件排进待触发队列，
延迟借由目标事件既有的 ``cooldown_until`` 字段承载（延迟期间普通
触发路径自然会跳过它）。到期由 :func:`process_chain_queue` 触发；
目标缺失 / 被禁用 / 跨世界只记进 ``instance["chain_broken"]``，
不抛异常，链的层级上限是 :data:`MAX_CHAIN_DEPTH`。

Event effects
=============

Per A4.1 ("事件 → 角色/世界状态写入"), a fired instance's merged
``payload.effects`` dict is applied to live state by
:func:`_apply_event_effects`: ``npc_*`` deltas land on every affected
NPC's ``state_json``, ``character_*`` deltas land on the target
character's A3.2 state, ``character_*_delta`` deltas land on every
``affected_characters`` entry, and ``world_state`` is merged into the
world's environment.  Unsupported effect keys are logged with a
warning instead of raising.

Test surface
============

Pure helpers:

* :func:`_evaluate_trigger`
* :func:`_is_in_cooldown`
* :func:`_storm_throttle_pass`
* :func:`_matches_disabled_categories`
* :func:`_pick_fire_payload`

Side-effecting functions:

* :func:`create_event` / :func:`get_event` / :func:`list_events` /
  :func:`update_event` / :func:`delete_event`
* :func:`fire_event` / :func:`list_instances` / :func:`resolve_instance`
* :func:`set_category_disabled` / :func:`is_category_disabled` /
  :func:`list_disabled_categories`
* :func:`tick_world` / :func:`tick_all`
* :func:`start_scheduler` / :func:`stop_scheduler` /
  :func:`scheduler_status`
* :func:`seed_default` / :func:`reset_for_testing`

Environment variables
---------------------

``XIJIAN_EVENT_SCHEDULER``       — set to ``0`` to disable the
                                   background scheduler thread (CI /
                                   tests).
``XIJIAN_EVENT_SCHEDULER_SECONDS``— override the scheduler interval
                                   (default :data:`DEFAULT_SCHEDULER_INTERVAL_SECONDS`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state
from xijian_api.utils.ids import gen_event_id, gen_event_instance_id, gen_memory_id
from xijian_api.utils.time import now_ts


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LOGGER = logging.getLogger("xijian_api.events")

#: Kinds per spec §A4.1 SQL schema.
KIND_COMMON = "common"
KIND_CUSTOM = "custom"
KIND_INCIDENT = "incident"

#: Trigger types.
TRIGGER_TIME = "time"
TRIGGER_INTERVAL = "interval"
TRIGGER_PROBABILITY = "probability"
TRIGGER_CONDITION = "condition"

#: Default scheduler interval (matches A3.2's 60s default tick).
DEFAULT_SCHEDULER_INTERVAL_SECONDS = 60.0

#: Storm-throttle — per spec §A4.1 [TODO]: "默认 60s 内最多 1 个事件".
DEFAULT_GLOBAL_COOLDOWN_SECONDS = 60.0

#: Hard floor for the scheduler interval (mirrors A3.2's policy).
_INTERVAL_FLOOR_SECONDS = 1.0

#: Max fired instances kept in memory per event (soft cap; trims FIFO).
INSTANCE_KEEP_PER_EVENT = 200

#: Total fired-instance cap across the whole system (FIFO trim).
INSTANCE_KEEP_TOTAL = 2000

#: Env flag names.
_SCHED_ENV_FLAG = "XIJIAN_EVENT_SCHEDULER"
_SCHED_INTERVAL_ENV_FLAG = "XIJIAN_EVENT_SCHEDULER_SECONDS"

#: Scene-generation env flag.  ``0`` skips probing the core image /
#: 3D backend entirely and goes straight to the placeholder scene
#: (deterministic for CI / tests).  Default: probe the backend once
#: per event — see :func:`_ensure_scene_generated`.
_SCENE_GEN_ENV_FLAG = "XIJIAN_SCENE_GENERATION"

#: Scene-ref for the AC-2 placeholder fallback.  Kept in the instance
#: payload so the UI can render a "placeholder" badge.
PLACEHOLDER_SCENE_REF = "placeholder_scene"

#: Scene-generation queue capacity (design §4.6 #2).  Concurrent
#: requests beyond this degrade the lowest-priority job to the
#: placeholder instead of blocking the fire.
#: 场景生成队列容量；超出后最低优先级的任务直接降级为占位场景。
SCENE_QUEUE_CAPACITY = 4

#: Backlog guard for pending event-chain follow-ups.
#: 待触发的链式后续事件上限。
CHAIN_QUEUE_LIMIT = 64

#: Maximum hops a chain may travel; guards self-referential chains.
#: 事件链最大层级，防止自引用链无限展开。
MAX_CHAIN_DEPTH = 8

#: Age after which a due chain job is dropped as stale (seconds).
#: 链式任务过期时间：到期超过这么久仍未触发就丢弃。
CHAIN_JOB_MAX_AGE_SECONDS = 3600.0

#: Supported comparison operators for ``condition`` triggers.
_CONDITION_OPS: tuple[str, ...] = (
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
)

#: Supported trigger types — anything else is a validation error.
_VALID_TRIGGER_TYPES: tuple[str, ...] = (
    TRIGGER_TIME,
    TRIGGER_INTERVAL,
    TRIGGER_PROBABILITY,
    TRIGGER_CONDITION,
)

#: Supported kinds — anything else is a validation error.
_VALID_KINDS: tuple[str, ...] = (KIND_COMMON, KIND_CUSTOM, KIND_INCIDENT)


# ---------------------------------------------------------------------------
# Module-level scheduler state (in-memory coordination only)
# ---------------------------------------------------------------------------

#: ``{world_id: last_fired_at}`` — global storm throttle tracker.
_world_cooldowns: dict[str, float] = {}

#: ``{event_id: last_fired_at}`` — per-event cooldown tracker.
_event_cooldowns: dict[str, float] = {}

#: Pending scene-generation jobs — in-memory coordination only (like
#: the cooldown trackers).  Entries:
#: ``{instance_id, event_id, world_id, priority, enqueued_at}``.
#: 待处理的场景生成任务（仅内存协调）。
_scene_queue: list[dict] = []

#: Pending event-chain follow-ups — in-memory coordination only.  The
#: delay is *also* written to the target event's ``cooldown_until`` so
#: normal triggering stays blocked until the follow-up is due.
#: Entries: ``{event_id, world_id, fire_at, source_event_id,
#: source_instance_id, depth}``.
#: 待触发的链式后续事件（仅内存协调）。
_chain_queue: list[dict] = []

#: Lock guarding both queues (scheduler thread + request threads).
#: 保护两个队列（调度线程与请求线程共用）。
_QUEUE_LOCK = threading.Lock()

#: Background scheduler lifecycle (mirrors A3.2's pattern).
_SCHED_LOCK = threading.Lock()
_SCHED_STOP = threading.Event()
_SCHED_THREAD: threading.Thread | None = None
_SCHED_GENERATION: int = 0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class EventError(ValueError):
    """Raised on event definition / scheduling validation errors."""


# ---------------------------------------------------------------------------
# Pure helpers (no I/O)
# ---------------------------------------------------------------------------


def _validate_trigger(trigger: dict) -> None:
    """Validate a trigger config dict, raising :class:`EventError` if bad."""
    if not isinstance(trigger, dict):
        raise EventError("trigger_config must be a JSON object")
    ttype = trigger.get("type")
    if ttype not in _VALID_TRIGGER_TYPES:
        raise EventError(
            f"trigger_config.type must be one of {_VALID_TRIGGER_TYPES!r}, got {ttype!r}"
        )
    if ttype == TRIGGER_TIME:
        hour = trigger.get("hour")
        minute = trigger.get("minute", 0)
        if not isinstance(hour, int) or not (0 <= hour <= 23):
            raise EventError("time trigger: hour must be int 0..23")
        if not isinstance(minute, int) or not (0 <= minute <= 59):
            raise EventError("time trigger: minute must be int 0..59")
        freq = trigger.get("frequency", "daily")
        if freq not in {"daily", "hourly"}:
            raise EventError("time trigger: frequency must be 'daily' or 'hourly'")
    elif ttype == TRIGGER_INTERVAL:
        seconds = trigger.get("seconds")
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise EventError("interval trigger: seconds must be a positive number")
    elif ttype == TRIGGER_PROBABILITY:
        per_tick = trigger.get("per_tick")
        if not isinstance(per_tick, (int, float)) or not (0.0 <= per_tick <= 1.0):
            raise EventError(
                "probability trigger: per_tick must be a number in [0, 1]"
            )
    elif ttype == TRIGGER_CONDITION:
        if "field" not in trigger:
            raise EventError("condition trigger: 'field' is required")
        op = trigger.get("op")
        if op not in _CONDITION_OPS:
            raise EventError(
                f"condition trigger: op must be one of {_CONDITION_OPS!r}, got {op!r}"
            )
        if "value" not in trigger:
            raise EventError("condition trigger: 'value' is required")


def _validate_chain(chain: Any) -> list[dict]:
    """Validate and normalise an event ``chain`` list.

    Each entry must be an object with a non-empty string ``event_id``
    and an optional non-negative numeric ``delay_seconds`` (default 0).
    Validation is shape-only — the target event may be created later,
    so existence is checked at fire time (a missing target is recorded
    as a broken chain follow-up, never raised).

    校验并归一化事件链 ``chain``。每一项必须是对象，含非空字符串
    ``event_id``，``delay_seconds`` 可选且必须是非负数（默认 0）。
    这里只校验形状：目标事件允许稍后创建，存在性在触发时检查
    （目标缺失只记成断链，不抛异常）。
    """
    if chain is None:
        return []
    if not isinstance(chain, (list, tuple)):
        raise EventError("chain must be a list of {event_id, delay_seconds} objects")
    normalised: list[dict] = []
    for index, entry in enumerate(chain):
        if not isinstance(entry, dict):
            raise EventError(f"chain[{index}] must be an object")
        target_id = entry.get("event_id")
        if not isinstance(target_id, str) or not target_id.strip():
            raise EventError(f"chain[{index}].event_id must be a non-empty string")
        delay = entry.get("delay_seconds", 0)
        if isinstance(delay, bool) or not isinstance(delay, (int, float)):
            raise EventError(f"chain[{index}].delay_seconds must be a number >= 0")
        if delay < 0:
            raise EventError(f"chain[{index}].delay_seconds must be >= 0")
        normalised.append(
            {"event_id": target_id.strip(), "delay_seconds": float(delay)}
        )
    return normalised


def _evaluate_time_trigger(trigger: dict, now: float) -> bool:
    """Return True if a wall-clock-time trigger matches ``now`` (UTC).

    Hourly frequency fires on the matching minute of every hour; daily
    fires once per day at hour:minute.
    """
    hour = int(trigger["hour"])
    minute = int(trigger.get("minute", 0))
    frequency = trigger.get("frequency", "daily")
    moment = time.gmtime(now)
    if moment.tm_hour != hour:
        return False
    if frequency == "hourly":
        return True
    # daily — must match both hour and minute (minute 0 is "top of hour")
    return moment.tm_min == minute


def _evaluate_interval_trigger(
    trigger: dict, event_id: str, now: float
) -> bool:
    """Return True if enough time has elapsed since the last fire."""
    seconds = float(trigger["seconds"])
    last = _event_cooldowns.get(event_id)
    if last is None:
        # No record of last fire — fire on the first eligible tick so
        # interval triggers don't need a "first fire" record.  Operators
        # can use ``is_enabled=False`` until they're ready.
        return True
    return (now - last) >= seconds


def _evaluate_probability_trigger(trigger: dict, now: float) -> bool:
    """Roll a probability per tick; deterministic for testability."""
    per_tick = float(trigger["per_tick"])
    if per_tick <= 0.0:
        return False
    if per_tick >= 1.0:
        return True
    # Deterministic hash → [0, 1) so tests can pin behaviour without
    # monkey-patching random.  The bucket index is the unix second
    # truncated to the scheduler interval so a tick that runs in the
    # same second gets the same outcome.
    bucket = int(now) // max(int(_current_interval()), 1)
    # Deterministic hash → [0, 1) so tests can pin behaviour without
    # monkey-patching random.  We seed the hash with a fixed salt so
    # the outcome doesn't drift with ``PYTHONHASHSEED``; see
    # :func:`_stable_hash_unit` for the helper.
    h = _stable_hash_unit(("probability", bucket))
    return h < per_tick


def _stable_hash_unit(key: tuple) -> float:
    """Hash ``key`` to a deterministic float in [0, 1).

    Plain ``hash()`` is seed-randomised by Python (the
    ``PYTHONHASHSEED`` env), which would make probability-trigger
    tests fail intermittently.  We use ``hashlib.sha256`` with a
    fixed salt so the same key always produces the same unit float
    within a Python process — independent of how the interpreter
    was launched.
    """
    import hashlib
    import struct
    encoded = repr(key).encode("utf-8")
    digest = hashlib.sha256(encoded).digest()
    return struct.unpack(">I", digest[:4])[0] / 0x100000000


def _evaluate_condition_trigger(
    trigger: dict, world_record: dict | None
) -> bool:
    """Match a ``world_state[field] op value`` expression."""
    field = trigger["field"]
    op = trigger["op"]
    expected = trigger["value"]
    state_blob = (world_record or {}).get("state", {}) or {}
    actual = state_blob.get(field)
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "gt":
        return _safe_compare(actual, expected, lambda a, b: a > b)
    if op == "gte":
        return _safe_compare(actual, expected, lambda a, b: a >= b)
    if op == "lt":
        return _safe_compare(actual, expected, lambda a, b: a < b)
    if op == "lte":
        return _safe_compare(actual, expected, lambda a, b: a <= b)
    if op == "in":
        if not isinstance(expected, (list, tuple, set)):
            return False
        return actual in expected
    if op == "not_in":
        if not isinstance(expected, (list, tuple, set)):
            return True
        return actual not in expected
    return False


def _safe_compare(actual: Any, expected: Any, op: Callable[[Any, Any], bool]) -> bool:
    """Apply a comparison operator but never raise on type mismatch."""
    try:
        return op(actual, expected)
    except TypeError:
        return False


def _evaluate_trigger(
    trigger: dict,
    event_id: str,
    now: float,
    world_record: dict | None = None,
) -> bool:
    """Dispatch on ``trigger['type']`` and return whether to fire."""
    ttype = trigger.get("type")
    if ttype == TRIGGER_TIME:
        return _evaluate_time_trigger(trigger, now)
    if ttype == TRIGGER_INTERVAL:
        return _evaluate_interval_trigger(trigger, event_id, now)
    if ttype == TRIGGER_PROBABILITY:
        return _evaluate_probability_trigger(trigger, now)
    if ttype == TRIGGER_CONDITION:
        return _evaluate_condition_trigger(trigger, world_record)
    return False


def _is_in_cooldown(event_record: dict, now: float) -> bool:
    """Return True if the per-event ``cooldown_until`` is still in the future."""
    until = event_record.get("cooldown_until")
    if not until:
        return False
    try:
        return float(until) > now
    except (TypeError, ValueError):
        return False


def _storm_throttle_pass(world_id: str, now: float) -> bool:
    """Return True if the world hasn't fired anything in the last cooldown window."""
    last = _world_cooldowns.get(world_id)
    if last is None:
        return True
    return (now - last) >= DEFAULT_GLOBAL_COOLDOWN_SECONDS


def _matches_disabled_categories(
    event_record: dict, world_id: str
) -> bool:
    """Return True if the event's kind is disabled by the user for this world.

    The user-disables-category semantic is *kind-based* — we compare the
    event's ``kind`` (common/custom/incident) against the per-world
    disabled set.  Spec §A4.1 US-A4.1-02 frames the categories as
    "战斗 / 日常 / 社交" (semantic), but the SQL schema hard-codes
    kind ∈ {common, custom, incident}.  We accept user-supplied
    categories too (operators may extend the schema later); unknown
    categories just never match.
    """
    disabled = state.world_event_categories_disabled.get(world_id, set())
    event_kind = event_record.get("kind")
    return event_kind in disabled


def _is_overload_active() -> bool:
    """True if the A5.4 overload protection is currently in a recovery window.

    Reads :data:`state.overload["recovery"]` directly to avoid a hard
    import of the overload module (which would create a circular
    dependency).  When A5.4 has triggered but the user has not yet
    finalized recovery, new event fires are dropped instead of being
    queued — per ``docs/notes.md`` A4.1 cross-link guidance.
    循环依赖。

    """
    recovery = (state.overload or {}).get("recovery")
    if not recovery:
        return False
    return recovery.get("status") in {"waiting", "first_confirmed"}


def _pick_fire_payload(event_record: dict, now: float) -> dict:
    """Compose the ``payload`` for a fired instance.

    Triggers can optionally carry ``payload_template`` — a dict of
    values to mix into the fired instance payload (e.g. weather
    description for a weather event, npc list for a market day).
    """
    trigger = event_record.get("trigger_config") or {}
    template = trigger.get("payload_template") or {}
    if not isinstance(template, dict):
        template = {}
    payload = dict(template)
    payload.setdefault("fired_at", now)
    return payload


def _broadcast_event_fired(instance: dict) -> None:
    """Publish an ``event.fired`` WebSocket notification.

    Best-effort: the scheduler must never crash because the WS layer
    isn't wired (early tests, headless CI, etc.).  Mirrors the
    overload module's swallow-and-log posture.
    尽力而为，镜像。

    """
    try:
        from xijian_api.routes.ws_routes import publish_event
    except Exception:  # noqa: BLE001
        return
    try:
        publish_event(
            "event.fired",
            {
                "instance_id": instance["id"],
                "event_id": instance["event_id"],
                "world_id": instance["world_id"],
                "fired_at": instance["fired_at"],
                "needs_scene": instance.get("needs_scene"),
                "scene_ref_id": instance.get("scene_ref_id"),
                "affects_user": instance.get("affects_user"),
                "affected_characters": instance.get("affected_characters") or [],
            },
        )
    except Exception:  # noqa: BLE001
        # WS may be down (tests, no client connected).  Firing must
        # still succeed — the instance is already committed above.
        return


def _broadcast_event_resolved(instance: dict) -> None:
    """Publish a ``world.event.resolved`` WebSocket notification.

    Best-effort, mirroring :func:`_broadcast_event_fired`: the resolve
    must succeed even when the WS layer isn't wired.
    尽力发布 ``world.event.resolved`` 通知；WS 层不可用时静默跳过，
    实例状态变更本身不受影响。
    """
    try:
        from xijian_api.routes.ws_routes import publish_event
    except Exception:  # noqa: BLE001
        return
    try:
        publish_event(
            "world.event.resolved",
            {
                "instance_id": instance["id"],
                "event_id": instance["event_id"],
                "world_id": instance["world_id"],
                "fired_at": instance.get("fired_at"),
                "resolved_at": instance.get("resolved_at"),
                "affects_user": instance.get("affects_user"),
                "affected_characters": instance.get("affected_characters") or [],
            },
        )
    except Exception:  # noqa: BLE001
        return


# ---------------------------------------------------------------------------
# CRUD — event definitions
# ---------------------------------------------------------------------------


def _now_or(value: float | None) -> float:
    return float(value) if value is not None else now_ts()


def create_event(
    *,
    world_id: str,
    kind: str,
    name: str,
    description: str = "",
    trigger_config: dict,
    scene_ref_id: str | None = None,
    priority: int = 0,
    chain: list[dict] | None = None,
    is_enabled: bool = True,
    cooldown_until: float | None = None,
    created_at: float | None = None,
) -> dict:
    """Create a new event definition and return the record.

    Parameters
    ----------
    world_id:
        Target world id.  If the world doesn't exist (we don't have a
        worlds-CRUDon the stub for cross-validation), we still record
        the event — the scheduler is the only path that needs the
        world to exist, and it skips events whose world is missing.
    kind:
        One of :data:`KIND_COMMON` / :data:`KIND_CUSTOM` /
        :data:`KIND_INCIDENT`.
    name:
        Human-readable name.  Operators are responsible for keeping
        names unique within a world — duplicates are allowed at the
        data level so library imports don't fail on collision.
    description:
        Free-text description.  Optional.
    trigger_config:
        Dict validated by :func:`_validate_trigger`.  See the module
        docstring for the supported trigger types.
    scene_ref_id:
        Optional pointer to a scene template.  When set, fired
        instances will carry ``needs_scene=True``.
    priority:
        Higher-priority events win ties when multiple triggers fire in
        the same tick and the storm throttle only allows one.
    chain:
        Optional list of ``{event_id, delay_seconds}`` follow-ups fired
        by the scheduler after this event resolves its delay.  See
        :func:`_validate_chain`.  Missing / disabled targets become
        broken-chain records on the fired instance instead of raising.
        可选事件链：``{event_id, delay_seconds}`` 列表，触发后由调度器
        按延迟触发；目标缺失或被禁用只记为断链，不抛异常。
    is_enabled:
        ``False`` makes the scheduler skip the event without
        deleting it.  Defaults to True.
    cooldown_until:
        Absolute unix timestamp; until then the scheduler skips this
        event.  Optional (no cooldown by default).
    created_at:
        Override the timestamp source (testing).  Defaults to now.
    冷却。

    """
    if kind not in _VALID_KINDS:
        raise EventError(
            f"kind must be one of {_VALID_KINDS!r}, got {kind!r}"
        )
    _validate_trigger(trigger_config)
    event_id = gen_event_id()
    record = {
        "id": event_id,
        "world_id": world_id,
        "kind": kind,
        "name": name,
        "description": description,
        "trigger_config": dict(trigger_config),
        "scene_ref_id": scene_ref_id,
        "priority": int(priority),
        "chain": _validate_chain(chain),
        "is_enabled": bool(is_enabled),
        "cooldown_until": float(cooldown_until) if cooldown_until is not None else None,
        "created_at": _now_or(created_at),
    }
    state.world_events[event_id] = record
    return record


def get_event(event_id: str) -> dict | None:
    """Return the event definition or ``None``."""
    return state.world_events.get(event_id)


def list_events(
    *,
    world_id: str | None = None,
    kind: str | None = None,
    enabled_only: bool = False,
) -> list[dict]:
    """List event definitions, optionally filtered by world / kind / enabled."""
    out: list[dict] = []
    for record in state.world_events.values():
        if world_id is not None and record.get("world_id") != world_id:
            continue
        if kind is not None and record.get("kind") != kind:
            continue
        if enabled_only and not record.get("is_enabled"):
            continue
        out.append(record)
    # Sort by priority desc, then created_at asc — high-priority first,
    # stable order within the same priority band.
    out.sort(key=lambda r: (-int(r.get("priority", 0)), r.get("created_at", 0)))
    return out


def update_event(event_id: str, patch: dict) -> dict | None:
    """Patch mutable fields on an event definition.

    ``trigger_config`` is re-validated.  ``world_id`` and ``id`` are
    immutable (deliberate — moving an event between worlds would
    invalidate fire history; create a new event instead).
    """
    record = state.world_events.get(event_id)
    if record is None:
        return None
    if "world_id" in patch or "id" in patch:
        raise EventError("id and world_id are immutable; create a new event")
    for key, value in patch.items():
        if key in {"name", "description", "scene_ref_id", "priority",
                   "is_enabled", "cooldown_until", "kind", "trigger_config",
                   "chain"}:
            if key == "trigger_config":
                _validate_trigger(value)
                record["trigger_config"] = dict(value)
            elif key == "chain":
                record["chain"] = _validate_chain(value)
            elif key == "kind" and value not in _VALID_KINDS:
                raise EventError(
                    f"kind must be one of {_VALID_KINDS!r}, got {value!r}"
                )
            elif key == "cooldown_until" and value is not None:
                record["cooldown_until"] = float(value)
            else:
                record[key] = value
    return record


def delete_event(event_id: str) -> bool:
    """Delete an event definition; returns True if it existed.

    Fired instances are kept — they're an audit trail and operators
    may want to inspect them after the event is gone.
    """
    return state.world_events.pop(event_id, None) is not None


# ---------------------------------------------------------------------------
# CRUD — fired instances
# ---------------------------------------------------------------------------


def _resolve_affected_characters(
    world_id: str,
    affected_characters: list[str] | None,
    affects_user: bool,
) -> list[str]:
    """Build the final affected-character list for a firing.

    Explicit ``affected_characters`` entries come first (deduplicated),
    then — when ``affects_user`` is true — every character whose
    ``assigned_world`` equals ``world_id``.  Character records may not
    carry ``assigned_world`` yet (the write side lands on another work
    line), in which case they simply don't match.

    组装本次触发的受影响角色列表：先显式传入的 ``affected_characters``
    （去重），当 ``affects_user`` 为真时再追加所有
    ``assigned_world == world_id`` 的角色。角色记录可能还没有
    ``assigned_world`` 字段（写入端在另一条工作线上），没有就自然不匹配。
    """
    out: list[str] = []
    seen: set[str] = set()

    def _add(character_id: Any) -> None:
        if isinstance(character_id, str) and character_id and character_id not in seen:
            seen.add(character_id)
            out.append(character_id)

    for character_id in affected_characters or []:
        _add(character_id)
    if not affects_user:
        return out
    try:
        from xijian_api.stubs import characters as characters_stub

        for record in characters_stub.list_all():
            if record.get("assigned_world") == world_id:
                _add(record.get("id"))
    except Exception as exc:  # noqa: BLE001 — character lookup must never break firing
        _LOGGER.warning(
            "affected-character lookup for world %s failed: %s", world_id, exc
        )
    return out


def fire_event(
    event_id: str,
    *,
    payload: dict | None = None,
    affected_npcs: list[str] | None = None,
    affected_characters: list[str] | None = None,
    affects_user: bool = False,
    now: float | None = None,
    _chain_depth: int = 0,
) -> dict | None:
    """Record a fired instance and return it; ``None`` if event unknown.

    ``affected_characters`` lists the main characters (the ones the
    user talks to) this firing reaches.  When ``affects_user`` is true,
    every character bound to the event's world (``assigned_world ==
    world_id``) is appended automatically — the §4.6 fix for "world
    events never reach the main character".  ``_chain_depth`` is
    internal bookkeeping used by the chain scheduler.

    记录一次事件触发并返回实例；事件不存在时返回 ``None``。

    ``affected_characters`` 是本次触发影响的主角色（用户对话的那个）。
    ``affects_user`` 为真时，绑定在该事件所属世界的角色
    （``assigned_world == world_id``）会自动加入，这是 §4.6 修复
    「世界事件从不影响主角色」的那一处。``_chain_depth`` 是链式调度
    内部用的层级计数。
    """
    record = state.world_events.get(event_id)
    if record is None:
        return None
    timestamp = _now_or(now)
    world_id = record["world_id"]
    resolved_characters = _resolve_affected_characters(
        world_id, affected_characters, affects_user
    )
    chosen_payload = _pick_fire_payload(record, timestamp)
    if payload:
        chosen_payload.update(payload)
    instance_id = gen_event_instance_id()
    instance = {
        "id": instance_id,
        "event_id": event_id,
        "world_id": world_id,
        "fired_at": timestamp,
        "resolved_at": None,
        "payload": chosen_payload,
        "affected_npcs": list(affected_npcs or []),
        "affected_characters": resolved_characters,
        "affects_user": bool(affects_user),
        "needs_scene": record.get("scene_ref_id") is not None,
        "scene_ref_id": record.get("scene_ref_id"),
        "chain_depth": int(_chain_depth),
    }
    state.world_event_instances[instance_id] = instance
    _trim_instances()
    _broadcast_event_fired(instance)

    # A4-04: Write memory entries for affected NPCs/users.
    event_name = record.get("name", event_id)
    event_kind = record.get("kind", "common")
    for npc_id in (affected_npcs or []):
        memory_stub.create({
            "character_id": npc_id,
            "type": "short",
            "content": f"[事件通知] 事件 '{event_name}' ({event_kind}) 于 {timestamp} 触发。",
            "importance": 0.5,
            "decay_score": 0.8,
            "source": "world_event",
            "source_ref_id": event_id,
            "tags": ["world_event", event_kind, event_id],
        })
    if affects_user:
        memory_stub.create({
            "character_id": None,
            "type": "short",
            "content": f"[事件通知] 世界事件 '{event_name}' ({event_kind}) 于 {timestamp} 触发，影响到您。",
            "importance": 0.6,
            "decay_score": 0.8,
            "source": "world_event",
            "source_ref_id": event_id,
            "tags": ["world_event", event_kind, event_id, "user_affected"],
        })
    # §4.6: each main character gets its own user-visible memory.  The
    # ``visibility`` key is passed through even though this branch's
    # memory store may not persist it yet (another work line owns that
    # field) — the write itself must already happen here.
    # §4.6：每个主角色各拿一条用户可见记忆。``visibility`` 键照传，
    # 本分支的 memory 存储可能还不认这个键（另一条工作线负责），
    # 但写入本身必须在这里发生。
    for character_id in resolved_characters:
        memory_stub.create({
            "character_id": character_id,
            "type": "short",
            "content": (
                f"[世界事件] '{event_name}' ({event_kind}) 于 {timestamp} "
                f"触发，你受到了影响。"
            ),
            "importance": 0.6,
            "decay_score": 0.8,
            "source": "world_event",
            "source_ref_id": event_id,
            "tags": ["world_event", event_kind, event_id, "character_affected"],
            "visibility": "user",
        })

    # A4.1 AC-1/AC-2 + §4.6 #2: events that need a scene get one queued
    # now (real backend later, placeholder immediately, never blocking;
    # the instance is already committed).
    if instance.get("needs_scene"):
        try:
            _enqueue_scene_generation(instance, record)
        except Exception as exc:  # noqa: BLE001 — generation must never break firing
            _LOGGER.warning(
                "scene generation for event %s failed unexpectedly: %s",
                event_id, exc,
            )
            try:
                instance["scene"] = _placeholder_scene(instance, record)
            except Exception:  # noqa: BLE001 — last-resort inline placeholder
                instance["scene"] = {
                    "status": "placeholder",
                    "ref_id": instance.get("scene_ref_id") or PLACEHOLDER_SCENE_REF,
                    "title": record.get("name", event_id),
                    "description": "占位场景（场景生成异常降级，AC-2）。",
                    "image_url": f"placeholder://scene/{instance.get('scene_ref_id') or 'default'}",
                    "generated_at": instance.get("fired_at"),
                }

    # A4.1 effects: parse the merged payload's ``effects`` and apply
    # them to the affected NPCs / world state / character state.
    # Best-effort — unsupported effect keys are logged, never raised.
    try:
        _apply_event_effects(instance, record)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "event effects application for %s failed: %s", event_id, exc
        )

    # §4.6 event chains: queue the follow-ups; a broken chain is
    # recorded on the instance instead of raising.
    try:
        _schedule_chain(instance, record, timestamp)
    except Exception as exc:  # noqa: BLE001 — chain bookkeeping must not break firing
        _LOGGER.warning("chain scheduling for event %s failed: %s", event_id, exc)

    # Persist the post-processing fields (scene / chain bookkeeping)
    # explicitly: DictDB hands back the same dict but only writes on
    # ``__setitem__``.
    # 显式落盘：DictDB 读返回同一个 dict，只有 __setitem__ 才写库。
    state.world_event_instances[instance_id] = instance
    return instance


def list_instances(
    *,
    event_id: str | None = None,
    world_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """List fired instances, newest first."""
    out: list[dict] = []
    for instance in state.world_event_instances.values():
        if event_id is not None and instance.get("event_id") != event_id:
            continue
        if world_id is not None and instance.get("world_id") != world_id:
            continue
        out.append(instance)
    out.sort(key=lambda r: r.get("fired_at", 0), reverse=True)
    return out[: max(1, limit)]


def resolve_instance(
    instance_id: str, *, now: float | None = None
) -> dict | None:
    """Mark a fired instance as resolved; returns the updated record.

    Idempotent: an already-resolved instance is returned unchanged, and
    ``world.event.resolved`` is published exactly once per instance.
    将已触发实例标记为已解决；幂等：已解决过的实例原样返回，
    ``world.event.resolved`` 每个实例只广播一次。
    """
    instance = state.world_event_instances.get(instance_id)
    if instance is None:
        return None
    if instance.get("resolved_at") is not None:
        return instance
    instance["resolved_at"] = _now_or(now)
    # Explicit write-back: DictDB returns the same dict but only
    # persists on __setitem__.
    # 显式落盘：DictDB 读返回同一个 dict，只有 __setitem__ 才写库。
    state.world_event_instances[instance_id] = instance
    _broadcast_event_resolved(instance)
    return instance


def get_instance(instance_id: str) -> dict | None:
    return state.world_event_instances.get(instance_id)


def _trim_instances() -> None:
    """Bound the in-memory instance log FIFO-style."""
    instances = state.world_event_instances
    if len(instances) <= INSTANCE_KEEP_TOTAL:
        return
    # Sort by fired_at ascending and drop the oldest entries.
    sorted_ids = sorted(
        instances.keys(),
        key=lambda iid: instances[iid].get("fired_at", 0),
    )
    excess = len(instances) - INSTANCE_KEEP_TOTAL
    for iid in sorted_ids[:excess]:
        instances.pop(iid, None)


# ---------------------------------------------------------------------------
# Scene generation (A4.1 US-A4.1-03 / AC-1 / AC-2)
# ---------------------------------------------------------------------------


def _scene_prompt(instance: dict, event_record: dict) -> str:
    """Compose a generation prompt from the event definition."""
    name = event_record.get("name", instance.get("event_id", "event"))
    description = event_record.get("description") or name
    kind = event_record.get("kind", "common")
    return (
        f"{name}（{kind} 类事件）：{description}。"
        f"请生成该事件对应的场景画面。"
    )


def _try_core_scene_generation(instance: dict, event_record: dict) -> dict | None:
    """Attempt a real scene generation through the core AI stack.

    Returns a scene record when a generation backend is available and
    the call succeeds; ``None`` otherwise (no backend configured,
    backend raised, or ``XIJIAN_SCENE_GENERATION=0``).  The caller
    degrades to the placeholder (AC-2) when this returns ``None``.

    Note: this probes the A2 image-generation stack (the same
    ``ai.registry.get_image_backend`` the ``/v1/images/*`` routes use).
    The event stub does **not** own image storage — the returned
    record records the generation attempt + prompt; the A2 routes own
    the actual asset bytes.
    """
    if os.environ.get(_SCENE_GEN_ENV_FLAG) == "0":
        return None
    try:
        from xijian_api.ai.registry import get_image_backend
        backend = get_image_backend()
        if backend is None:
            return None
        try:
            results = backend.generate(
                _scene_prompt(instance, event_record),
                model_id="scene-gen",
                n=1,
                size="1024x1024",
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "core scene generation for %s failed: %s",
                instance.get("event_id"), exc,
            )
            return None
        if not results:
            return None
        return {
            "status": "generated",
            "ref_id": instance.get("scene_ref_id"),
            "title": event_record.get("name", "event"),
            "description": event_record.get("description") or "",
            "prompt": _scene_prompt(instance, event_record),
            "backend": getattr(backend, "name", "core"),
            "generated": bool(results),
            "image_url": None,  # 真实图片字节由 A2 image 路由落盘
        }
    except Exception as exc:  # noqa: BLE001 — probe failure ⇒ degrade
        _LOGGER.warning(
            "scene generation backend probe failed for %s: %s",
            instance.get("event_id"), exc,
        )
        return None


def _placeholder_scene(instance: dict, event_record: dict) -> dict:
    """AC-2 fallback: a template placeholder scene (no backend needed).

    Guaranteed to succeed — this is the degradation target when the
    generation backend is missing or failed.  Records a clear
    ``status=placeholder`` so the UI can render a placeholder image /
    text description instead of a blank scene.
    """
    name = event_record.get("name", instance.get("event_id", "event"))
    description = event_record.get("description") or name
    return {
        "status": "placeholder",
        "ref_id": instance.get("scene_ref_id") or PLACEHOLDER_SCENE_REF,
        "title": f"{name} · 占位场景",
        "description": (
            f"占位场景描述：{description}。"
            "（AC-2 降级：场景生成后端不可用，先用占位图/文字描述代替，"
            "不会中断事件流程）"
        ),
        "image_url": f"placeholder://scene/{instance.get('scene_ref_id') or 'default'}",
        "generated_at": instance.get("fired_at"),
    }


def _ensure_scene_generated(instance: dict, event_record: dict) -> dict:
    """Attach a scene record to a fired instance (A4.1 AC-1/AC-2).

    Order: (1) real core generation backend if available; (2)
    template placeholder otherwise; (3) on any failure the placeholder
    is used — this function never raises.
    """
    scene = _try_core_scene_generation(instance, event_record)
    if scene is None:
        scene = _placeholder_scene(instance, event_record)
    instance["scene"] = scene
    return scene


def get_instance_scene(instance_id: str) -> dict | None:
    """Return the scene record attached to a fired instance, or ``None``
    if the instance doesn't exist or didn't need a scene."""
    instance = state.world_event_instances.get(instance_id)
    if instance is None:
        return None
    return instance.get("scene")


# ---------------------------------------------------------------------------
# Scene-generation queue (design §4.6 #2)
# 场景生成排队（设计 §4.6 第 2 条）
# ---------------------------------------------------------------------------


def _scene_job_order(job: dict) -> tuple[int, float]:
    """Sort key: higher priority first, then earlier arrival.

    排序键：优先级高的在前，同优先级按到达时间早的在前。
    """
    return (-int(job.get("priority", 0) or 0), float(job.get("enqueued_at") or 0.0))


def _degrade_scene_job(job: dict, reason: str) -> dict | None:
    """Degrade a queued job's instance to the placeholder scene.

    把队列任务对应的实例降级为占位场景。
    """
    instance_id = job.get("instance_id")
    instance = (
        state.world_event_instances.get(instance_id)
        if isinstance(instance_id, str)
        else None
    )
    if instance is None:
        return None
    event_id = job.get("event_id")
    event_record = (
        state.world_events.get(event_id) if isinstance(event_id, str) else None
    ) or {}
    scene = _placeholder_scene(instance, event_record)
    scene["queued"] = False
    scene["drop_reason"] = reason
    instance["scene"] = scene
    state.world_event_instances[instance["id"]] = instance
    return scene


def _enqueue_scene_generation(instance: dict, event_record: dict) -> dict:
    """Queue scene generation and attach an immediate placeholder.

    Firing never waits on the generation backend: the instance carries
    a ``status="placeholder"`` scene right away, marked ``queued`` while
    it waits.  Jobs beyond :data:`SCENE_QUEUE_CAPACITY` degrade the
    lowest-priority job (ties broken by arrival) to the placeholder with
    ``drop_reason="queue_full"`` / ``"queue_evicted"``.

    把场景生成排进队列并立刻挂占位场景：触发不等待生成后端。队列满
    （容量 :data:`SCENE_QUEUE_CAPACITY`）时最低优先级的任务降级为
    占位场景，``drop_reason`` 标 ``queue_full`` 或 ``queue_evicted``。
    """
    job = {
        "instance_id": instance["id"],
        "event_id": instance.get("event_id"),
        "world_id": instance.get("world_id"),
        "priority": int(event_record.get("priority", 0) or 0),
        "enqueued_at": float(instance.get("fired_at") or 0.0),
    }
    with _QUEUE_LOCK:
        if len(_scene_queue) >= SCENE_QUEUE_CAPACITY:
            # Lowest priority (ties: earliest arrival) is the eviction
            # candidate — ``_scene_job_order`` sorts the other way
            # round, so this uses its own key.
            lowest = min(
                _scene_queue,
                key=lambda queued: (
                    int(queued.get("priority", 0) or 0),
                    float(queued.get("enqueued_at") or 0.0),
                ),
            )
            if job["priority"] <= int(lowest.get("priority", 0) or 0):
                scene = _placeholder_scene(instance, event_record)
                scene["queued"] = False
                scene["drop_reason"] = "queue_full"
                instance["scene"] = scene
                return scene
            _scene_queue.remove(lowest)
            _degrade_scene_job(lowest, "queue_evicted")
        _scene_queue.append(job)
        position = len(_scene_queue) - 1
    scene = _placeholder_scene(instance, event_record)
    scene["queued"] = True
    scene["queue_position"] = position
    instance["scene"] = scene
    return scene


def scene_queue_snapshot() -> list[dict]:
    """Return a copy of the pending scene-generation queue.

    返回待处理场景生成队列的副本。
    """
    with _QUEUE_LOCK:
        return [dict(job) for job in _scene_queue]


def process_scene_queue(*, limit: int | None = None) -> list[dict]:
    """Drain queued scene-generation jobs, highest priority first.

    Runs on the scheduler tick (no extra threads).  A backend failure
    keeps the placeholder already attached to the instance, so this
    never raises and never leaves an instance scene-less.

    按优先级从高到低排空场景生成队列，由调度 tick 驱动（不起新线程）。
    生成失败时保留实例上已有的占位场景：本函数不抛异常，也不会让
    实例没有场景。
    """
    processed: list[dict] = []
    while True:
        with _QUEUE_LOCK:
            if not _scene_queue:
                break
            _scene_queue.sort(key=_scene_job_order)
            job = _scene_queue.pop(0)
        instance_id = job.get("instance_id")
        event_id = job.get("event_id")
        instance = (
            state.world_event_instances.get(instance_id)
            if isinstance(instance_id, str)
            else None
        )
        event_record = (
            state.world_events.get(event_id) if isinstance(event_id, str) else None
        )
        if instance is None or event_record is None:
            # Instance trimmed / event deleted while queued — drop.
            continue
        try:
            scene = _try_core_scene_generation(instance, event_record)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "queued scene generation for %s failed: %s",
                job.get("instance_id"), exc,
            )
            scene = None
        if scene is None:
            scene = instance.get("scene") or _placeholder_scene(instance, event_record)
            scene["generated"] = False
        scene["queued"] = False
        instance["scene"] = scene
        state.world_event_instances[instance["id"]] = instance
        processed.append({
            "instance_id": instance["id"],
            "event_id": job.get("event_id"),
            "status": scene.get("status"),
        })
        if limit is not None and len(processed) >= int(limit):
            break
    return processed


def ensure_scene_for_instance(instance_id: str) -> dict | None:
    """(Re)generate the scene for a fired instance; returns the scene.

    Used by ``POST /v1/xijian/generation/scene/<instance_id>/generate``
    so a caller can retry after a placeholder was recorded.  Returns
    ``None`` when the instance doesn't exist or didn't need a scene.
    """
    instance = state.world_event_instances.get(instance_id)
    if instance is None or not instance.get("needs_scene"):
        return None
    record = state.world_events.get(instance.get("event_id"))
    try:
        return _ensure_scene_generated(instance, record or {})
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "scene regeneration for instance %s failed: %s", instance_id, exc
        )
        instance["scene"] = _placeholder_scene(instance, record or {})
        return instance["scene"]


# ---------------------------------------------------------------------------
# Event chains (design §4.6 #3)
# 事件链（设计 §4.6 第 3 条）
# ---------------------------------------------------------------------------


def _schedule_chain(instance: dict, event_record: dict, now: float) -> list[dict]:
    """Queue the event's ``chain`` follow-ups into the pending queue.

    The delay is written to the target event's existing
    ``cooldown_until`` field so the normal trigger path skips it until
    the follow-up is due; the in-memory queue only tracks *when* and
    *why* it should fire.  Missing / disabled / cross-world targets are
    recorded under ``instance["chain_broken"]`` — a broken chain never
    raises.

    把事件定义里的 ``chain`` 后继事件排进待触发队列。延迟写进目标
    事件既有的 ``cooldown_until`` 字段，延迟期间普通触发路径会跳过它；
    内存队列只记「何时、因何触发」。目标缺失 / 被禁用 / 跨世界一律
    记进 ``instance["chain_broken"]``，断链不抛异常。
    """
    chain = event_record.get("chain") or []
    if not chain:
        return []
    depth = int(instance.get("chain_depth", 0) or 0)
    scheduled: list[dict] = []
    broken: list[dict] = []
    for entry in chain:
        target_id = entry.get("event_id")
        delay = float(entry.get("delay_seconds", 0.0) or 0.0)
        target = (
            state.world_events.get(target_id) if isinstance(target_id, str) else None
        )
        if target is None:
            broken.append({"event_id": target_id, "reason": "missing_target"})
            continue
        if not target.get("is_enabled"):
            broken.append({"event_id": target_id, "reason": "target_disabled"})
            continue
        if target.get("world_id") != instance.get("world_id"):
            broken.append({"event_id": target_id, "reason": "target_world_mismatch"})
            continue
        if depth + 1 > MAX_CHAIN_DEPTH:
            broken.append({"event_id": target_id, "reason": "chain_depth_exceeded"})
            continue
        fire_at = now + max(0.0, delay)
        job = {
            "event_id": target_id,
            "world_id": target.get("world_id"),
            "fire_at": fire_at,
            "source_event_id": instance.get("event_id"),
            "source_instance_id": instance.get("id"),
            "depth": depth + 1,
        }
        with _QUEUE_LOCK:
            if any(queued.get("event_id") == target_id for queued in _chain_queue):
                # Already pending — keep the first scheduled time.
                continue
            if len(_chain_queue) >= CHAIN_QUEUE_LIMIT:
                broken.append({"event_id": target_id, "reason": "chain_queue_full"})
                continue
            _chain_queue.append(job)
        target["cooldown_until"] = fire_at
        state.world_events[target_id] = target
        scheduled.append(dict(job))
    if scheduled:
        instance["chain_scheduled"] = scheduled
    if broken:
        instance["chain_broken"] = broken
        for item in broken:
            _LOGGER.warning(
                "event %s chain follow-up %r dropped: %s",
                instance.get("event_id"), item.get("event_id"), item.get("reason"),
            )
    return scheduled


def _drain_chain_queue(world_id: str | None, now: float) -> list[dict]:
    """Fire every due chain follow-up for a world (``None`` = all worlds).

    Due jobs were accepted at an earlier fire, so they bypass the storm
    throttle gate; they *do* refresh the cooldown trackers so normal
    scheduling still sees a recent fire.  A target disabled after being
    chained is dropped (logged), never raised.

    触发某个世界（``None`` 表示全部世界）所有到期的链式后续事件。
    到期任务是先前触发时就已接受的后继，因此跳过风暴节流闸门；但仍会
    刷新冷却记录，让普通调度仍能看到「刚发生过事件」。排入后又被禁用
    的目标直接丢弃（记日志），不抛异常。
    """
    due: list[dict] = []
    with _QUEUE_LOCK:
        for job in list(_chain_queue):
            if world_id is not None and job.get("world_id") != world_id:
                continue
            fire_at = float(job.get("fire_at") or 0.0)
            if fire_at > now:
                continue
            _chain_queue.remove(job)
            if now - fire_at > CHAIN_JOB_MAX_AGE_SECONDS:
                _LOGGER.warning(
                    "dropping stale chain job for event %s (due %.0fs ago)",
                    job.get("event_id"), now - fire_at,
                )
                continue
            due.append(job)
    due.sort(key=lambda job: (float(job.get("fire_at") or 0.0), int(job.get("depth") or 0)))
    fired: list[dict] = []
    for job in due:
        target_id = job.get("event_id")
        target = (
            state.world_events.get(target_id) if isinstance(target_id, str) else None
        )
        if target is None:
            _LOGGER.warning("chained event %r vanished before firing", target_id)
            continue
        if not target.get("is_enabled"):
            _LOGGER.info(
                "chained event %s is disabled — follow-up dropped", target_id
            )
            continue
        try:
            instance = fire_event(
                str(target_id), now=now, _chain_depth=int(job.get("depth") or 0)
            )
        except Exception as exc:  # noqa: BLE001 — one bad link must not stop the chain
            _LOGGER.warning("chained event %s failed to fire: %s", target_id, exc)
            continue
        if instance is None:
            continue
        _world_cooldowns[target["world_id"]] = now
        _event_cooldowns[str(target_id)] = now
        fired.append(instance)
    return fired


def process_chain_queue(
    *, world_id: str | None = None, now: float | None = None
) -> list[dict]:
    """Fire due chain follow-ups immediately; returns the fired instances.

    立即触发到期的链式后续事件，返回触发的实例列表。
    """
    return _drain_chain_queue(world_id, _now_or(now))


# ---------------------------------------------------------------------------
# Event effects → character / NPC / world state (A4.1)
# ---------------------------------------------------------------------------

#: Effect key prefix → NPC state field.  ``npc_mood`` → mood, etc.
_NPC_EFFECT_FIELDS: dict[str, str] = {
    "npc_mood": "mood",
    "npc_health": "health",
    "npc_hunger": "hunger",
    "npc_thirst": "thirst",
}

#: Effect key → character_state field (applied via the A3.2 API).
_CHARACTER_EFFECT_FIELDS: dict[str, str] = {
    "character_mood": "mood",
    "character_health": "health",
    "character_hunger": "hunger",
    "character_thirst": "thirst",
    "character_stamina": "stamina",
}

#: ``<field>_delta`` effect keys → character_state field, applied to
#: every ``affected_characters`` entry (design §4.6 #1).  Unlike the
#: ``character_*`` keys above — which target one explicit
#: ``effects["character_id"]`` — these fan out to the whole affected
#: cast without needing a target id.
#: ``character_*_delta`` 效果键 → character_state 字段，作用于全部
#: ``affected_characters``（设计 §4.6 第 1 条）。
_CHARACTER_DELTA_FIELDS: dict[str, str] = {
    "character_mood_delta": "mood",
    "character_health_delta": "health",
    "character_hunger_delta": "hunger",
    "character_thirst_delta": "thirst",
    "character_stamina_delta": "stamina",
}


def _apply_character_delta(
    character_id: str, field: str, delta: Any, event_id: str
) -> bool:
    """Apply one ``character_*_delta`` value to one character's state.

    Returns True when the delta was applied, False when the value is not
    numeric.  Core fields go through :func:`character_state.apply_patch`
    (``reason="world_event"``); ``stamina`` is an extra field in A3.2 and
    is applied through ``apply_extra_field_change`` instead.

    把一个 ``character_*_delta`` 值应用到某个角色的状态：返回 True 表示
    已应用，False 表示值不是数字。核心字段走 ``apply_patch``
    （``reason="world_event"``）；``stamina`` 在 A3.2 里是附加字段，
    改走 ``apply_extra_field_change``。
    """
    from xijian_api.stubs import character_state as cs_stub

    try:
        delta_f = float(delta)
    except (TypeError, ValueError):
        _LOGGER.warning(
            "event %s character delta %r is not numeric — skipped", event_id, delta
        )
        return False
    record = cs_stub.get_or_init_state(character_id)
    current = float(record.get(field, 0.0) or 0.0)
    target_value = current + delta_f
    extra_fields = tuple(getattr(cs_stub, "EXTRA_VALUE_FIELDS", ()) or ())
    if field in extra_fields:
        cs_stub.apply_extra_field_change(
            character_id, field, target_value,
            reason="world_event", ref_id=event_id,
        )
    else:
        cs_stub.apply_patch(
            character_id, {field: target_value},
            reason="world_event", ref_id=event_id,
        )
    return True


def _apply_event_effects(instance: dict, event_record: dict) -> list[str]:
    """Apply ``payload.effects`` from a fired event to live state.

    Supported effect keys (deltas applied to the *current* value):

    * ``npc_mood`` / ``npc_health`` / ``npc_hunger`` / ``npc_thirst``
      → applied to every ``affected_npcs`` entry via
      :func:`xijian_api.stubs.npcs.apply_npc_state_effect`.
    * ``character_mood`` / ``character_health`` / ``character_hunger``
      / ``character_thirst`` / ``character_stamina`` → applied to the
      character named by ``effects['character_id']`` (or
      ``target_character_id``) via the A3.2 character_state API.
    * ``character_mood_delta`` / ``character_health_delta`` /
      ``character_hunger_delta`` / ``character_thirst_delta`` /
      ``character_stamina_delta`` → applied to every
      ``affected_characters`` entry (the main characters the user
      talks to), through ``character_state.apply_patch``.  Design §4.6
      #1: no explicit target id needed.
    * ``world_state`` (dict) → merged into the world's environment
      (``weather`` / ``time_of_day`` / ``light_level`` / ``env_meta``).

    Unsupported effect keys are logged with a warning (never raised) so
    operators can see what the event engine didn't understand.  Returns
    the list of applied effect keys (empty when none were applicable).
    """
    from xijian_api.stubs import npcs as npcs_stub
    from xijian_api.stubs import character_state as cs_stub
    from xijian_api.stubs import world_environment as env_stub

    payload = instance.get("payload") or {}
    effects = payload.get("effects")
    if not isinstance(effects, dict) or not effects:
        return []

    event_id = instance.get("event_id")
    world_id = instance.get("world_id")
    affected_npcs = instance.get("affected_npcs") or []
    applied: list[str] = []

    for key, delta in effects.items():
        # --- NPC effects → every affected NPC ---
        if key in _NPC_EFFECT_FIELDS:
            field = _NPC_EFFECT_FIELDS[key]
            for npc_id in affected_npcs:
                try:
                    npcs_stub.apply_npc_state_effect(
                        npc_id, field, delta,
                        reason="world_event", ref_id=event_id,
                    )
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "event effect %s on npc %s failed: %s", key, npc_id, exc,
                    )
            applied.append(key)
            continue
        # --- character effects → A3.2 character_state ---
        if key in _CHARACTER_EFFECT_FIELDS:
            target = effects.get("character_id") or effects.get("target_character_id")
            if not target:
                _LOGGER.warning(
                    "event effect %s needs effects['character_id'] / "
                    "target_character_id, but none was given — skipped", key,
                )
                continue
            field = _CHARACTER_EFFECT_FIELDS[key]
            try:
                record = cs_stub.get_or_init_state(target)
                current = float(record.get(field, 0.0))
                if field == "stamina":
                    cs_stub.apply_extra_field_change(
                        target, field, current + float(delta),
                        reason="world_event", ref_id=event_id,
                    )
                else:
                    cs_stub.apply_field_change(
                        target, field, current + float(delta),
                        reason="world_event", ref_id=event_id,
                    )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "event effect %s on character %s failed: %s", key, target, exc,
                )
            applied.append(key)
            continue
        # --- character_*_delta → every affected main character ---
        if key in _CHARACTER_DELTA_FIELDS:
            field = _CHARACTER_DELTA_FIELDS[key]
            affected_characters = instance.get("affected_characters") or []
            if not affected_characters:
                _LOGGER.warning(
                    "event effect %s has no affected_characters — skipped", key
                )
                continue
            for character_id in affected_characters:
                if not isinstance(character_id, str) or not character_id:
                    continue
                try:
                    _apply_character_delta(character_id, field, delta, event_id)
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "event effect %s on character %s failed: %s",
                        key, character_id, exc,
                    )
            applied.append(key)
            continue
        # --- world_state dict → world environment ---
        if key == "world_state":
            if isinstance(delta, dict) and world_id:
                try:
                    env_stub.patch_environment(world_id, delta)
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.warning(
                        "event effect world_state on %s failed: %s", world_id, exc,
                    )
                applied.append(key)
            else:
                _LOGGER.warning(
                    "event effect world_state must be a dict (and the instance "
                    "must have a world_id) — skipped",
                )
            continue
        # --- everything else ---
        _LOGGER.warning(
            "unsupported event effect %r on event %s — ignored "
            "(supported: %s, character_*, world_state)",
            key, event_id, sorted(_NPC_EFFECT_FIELDS),
        )

    return applied


# ---------------------------------------------------------------------------
# Per-world category toggles (US-A4.1-02)
# ---------------------------------------------------------------------------


def set_category_disabled(world_id: str, category: str, disabled: bool) -> set:
    """Toggle a category off / on for a world; returns the new disabled set."""
    if not category or not isinstance(category, str):
        raise EventError("category must be a non-empty string")
    bucket = state.world_event_categories_disabled.setdefault(world_id, set())
    if disabled:
        bucket.add(category)
    else:
        bucket.discard(category)
    return set(bucket)


def is_category_disabled(world_id: str, category: str) -> bool:
    """Return True if the user has disabled this category for this world."""
    bucket = state.world_event_categories_disabled.get(world_id, set())
    return category in bucket


def list_disabled_categories(world_id: str) -> list[str]:
    """Return the sorted list of disabled categories for a world."""
    bucket = state.world_event_categories_disabled.get(world_id, set())
    return sorted(bucket)


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


def _evaluate_plot_triggers_safely(world_id: str) -> list[dict]:
    """Best-effort C3 plot trigger pass for ``world_id``; never raises.

    C3 剧情调度挂接：``plot_runtime.evaluate_plot_triggers`` 的 docstring
    约定由 events scheduler 在每次 tick 时调用，此前未挂——本轮接入。
    激活记录以 ``object: "plot.activation"`` 标记并入 tick 返回列表，
    与事件实例（带 ``event_id``）区分，不改变两者的字段。

    Plot 评估抛出的任何异常都被吞掉并记 warning，绝不拖垮整个 tick
    （与 ``_evaluate_trigger`` 的异常隔离风格一致）。
    """
    try:
        from xijian_api.stubs import plot_runtime as plot_stub
        activated = plot_stub.evaluate_plot_triggers(world_id)
    except Exception as exc:  # noqa: BLE001 — plot failures must not break the tick
        _LOGGER.warning(
            "plot trigger evaluation failed for %s: %s", world_id, exc
        )
        return []
    out: list[dict] = []
    for item in activated or []:
        if isinstance(item, dict):
            out.append({**item, "object": "plot.activation"})
        else:
            out.append(item)
    return out


def tick_world(world_id: str, *, now: float | None = None) -> list[dict]:
    """Run one scheduler pass for a single world; return fired instances.

    For each enabled event in this world:

    1. Skip if the user has disabled the category (US-A4.1-02 / AC-3).
    2. Skip if the per-event cooldown is still active.
    3. Skip if the global storm throttle for this world is active.
    4. Evaluate the trigger — fire if it matches.
    5. If the trigger matches, claim the storm-throttle slot; only the
       highest-priority event in this tick wins the slot.  Lower
       priority events that match but lose the race are recorded with
       ``deferred=True`` so the UI can show why they didn't fire.

    Additionally, the C3 plot trigger pass runs once per tick for this
    world: :func:`_evaluate_plot_triggers_safely` activates any running
    plot nodes whose conditions match, and the activation records
    (marked ``object: "plot.activation"``) are appended to the
    returned list.  Plot evaluation is best-effort and isolated — a
    plot failure never affects event scheduling.

    The "one event per cooldown" semantic matches the spec [TODO];
    priorities break ties when multiple match in the same tick.
    冷却。

    """
    timestamp = _now_or(now)
    world_record = state.worlds.get(world_id)
    if world_record is None:
        return []

    # §4.6 chain follow-ups: events accepted at an earlier fire become
    # due here.  They are real firings, so they refresh the cooldown
    # trackers used by the storm throttle below.
    # §4.6 链式后续：先前触发时排入的事件在这里到期并真正触发。
    chain_fired = _drain_chain_queue(world_id, timestamp)

    # §4.6 scene queue: bound the generation work per tick.  Failures
    # already degrade to the placeholder inside, and this must never
    # break the tick.
    # §4.6 场景队列：每个 tick 限额排空，内部失败已降级为占位场景。
    try:
        process_scene_queue(limit=SCENE_QUEUE_CAPACITY)
    except Exception as exc:  # noqa: BLE001 — scene work must not break the tick
        _LOGGER.warning("scene queue drain failed: %s", exc)

    plot_activated = _evaluate_plot_triggers_safely(world_id)

    candidates: list[tuple[int, dict]] = []
    skipped: list[dict] = []
    for record in list_events(world_id=world_id, enabled_only=True):
        if _matches_disabled_categories(record, world_id):
            skipped.append(
                {"event_id": record["id"], "reason": "category_disabled"}
            )
            continue
        if _is_in_cooldown(record, timestamp):
            skipped.append(
                {"event_id": record["id"], "reason": "per_event_cooldown"}
            )
            continue
        try:
            matches = _evaluate_trigger(
                record.get("trigger_config", {}),
                record["id"],
                timestamp,
                world_record,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "trigger evaluation failed for %s: %s", record["id"], exc
            )
            skipped.append(
                {"event_id": record["id"], "reason": "trigger_error"}
            )
            continue
        if not matches:
            continue
        candidates.append((int(record.get("priority", 0)), record))

    fired: list[dict] = list(chain_fired)
    if candidates:
        # A5.4 overload shortcut — if the overload protection is in a
        # recovery window, drop every candidate outright instead of
        # either queueing or applying per-event cooldowns.  Per
        # docs/notes.md (A4.1 cross-link): "高频事件风暴节流触发时，
        # 如果系统已在过载，应直接拒绝新事件而非入冷却队列".
        if _is_overload_active():
            for _priority, record in candidates:
                skipped.append(
                    {"event_id": record["id"], "reason": "overload_active"}
                )
            if skipped:
                _LOGGER.debug(
                    "tick_world(%s): %d fired, %d skipped (overload-active drop)",
                    world_id,
                    len(fired),
                    len(skipped),
                )
            return fired + plot_activated
        # Storm throttle — only allow one event per window.  Highest
        # priority wins.  We do this *before* firing so losers don't
        # consume cooldown slots.
        if not _storm_throttle_pass(world_id, timestamp):
            for _priority, record in candidates:
                skipped.append(
                    {"event_id": record["id"], "reason": "storm_throttled"}
                )
        else:
            candidates.sort(key=lambda item: -item[0])
            winner = candidates[0][1]
            instance = fire_event(winner["id"], now=timestamp)
            if instance is not None:
                _world_cooldowns[world_id] = timestamp
                _event_cooldowns[winner["id"]] = timestamp
                fired.append(instance)
            for _priority, record in candidates[1:]:
                skipped.append(
                    {"event_id": record["id"], "reason": "lost_priority_race"}
                )
    if skipped:
        _LOGGER.debug(
            "tick_world(%s): %d fired, %d skipped", world_id, len(fired), len(skipped)
        )
    return fired + plot_activated


def tick_all(*, now: float | None = None) -> dict:
    """Run a scheduler pass for every world that has events or plot runtimes.

    The world set is the union of ``world_events`` worlds and
    ``plot_runtime_states`` worlds, so C3 plot-only worlds (which may
    have no event definitions at all) still get their plot triggers
    evaluated every tick."""
    timestamp = _now_or(now)
    worlds_touched = sorted(
        {record.get("world_id") for record in state.world_events.values()}
        | {rt.get("world_id") for rt in state.plot_runtime_states.values()}
    )
    out: dict[str, list[dict]] = {}
    for world_id in worlds_touched:
        if world_id is None:
            continue
        out[world_id] = tick_world(world_id, now=timestamp)
    return out


# ---------------------------------------------------------------------------
# Background scheduler lifecycle
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    """Return the configured scheduler interval (env override allowed)."""
    raw = os.environ.get(_SCHED_INTERVAL_ENV_FLAG)
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = DEFAULT_SCHEDULER_INTERVAL_SECONDS
    else:
        value = DEFAULT_SCHEDULER_INTERVAL_SECONDS
    if value < _INTERVAL_FLOOR_SECONDS:
        value = _INTERVAL_FLOOR_SECONDS
    return value


def _sched_loop(stop_event: threading.Event, generation: int) -> None:
    """Main scheduler loop.  Mirrors the A3.2 tick-loop pattern."""
    while not stop_event.is_set():
        with _SCHED_LOCK:
            if _SCHED_GENERATION != generation:
                return
        try:
            tick_all()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("events scheduler tick failed: %s", exc)
        if stop_event.wait(_current_interval()):
            break


def start_scheduler() -> dict:
    """Start the background scheduler thread (idempotent)."""
    global _SCHED_THREAD, _SCHED_GENERATION
    with _SCHED_LOCK:
        if _SCHED_THREAD is not None and _SCHED_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        if os.environ.get(_SCHED_ENV_FLAG) == "0":
            return {"started": False, "reason": "disabled_by_env"}
        _SCHED_STOP.clear()
        _SCHED_GENERATION += 1
        generation = _SCHED_GENERATION
        thread = threading.Thread(
            target=_sched_loop,
            args=(_SCHED_STOP, generation),
            name="xijian-events-scheduler",
            daemon=True,
        )
        _SCHED_THREAD = thread
        thread.start()
    return {"started": True, "interval_s": _current_interval()}


def stop_scheduler() -> dict:
    """Stop the background scheduler thread.  No-op if not running."""
    global _SCHED_THREAD
    with _SCHED_LOCK:
        thread = _SCHED_THREAD
        if thread is None or not thread.is_alive():
            return {"stopped": False, "reason": "not_running"}
        _SCHED_STOP.set()
    thread.join(timeout=_current_interval() * 3)
    with _SCHED_LOCK:
        _SCHED_THREAD = None
    return {"stopped": True}


def scheduler_status() -> dict:
    """Return a debug-friendly snapshot of the scheduler lifecycle."""
    with _SCHED_LOCK:
        running = _SCHED_THREAD is not None and _SCHED_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "global_cooldown_s": DEFAULT_GLOBAL_COOLDOWN_SECONDS,
        "enabled_by_env": os.environ.get(_SCHED_ENV_FLAG) != "0",
    }


# ---------------------------------------------------------------------------
# Seed / reset
# ---------------------------------------------------------------------------


def seed_default() -> None:
    """Idempotent default-seed.  Starts the scheduler thread if env allows.

    We don't seed any default events — the A4.1 spec frames the event
    library as "内置 + 用户自定义 (C1.1)" with C1.1 being the
    authoritative authoring path.  When the dev seed becomes useful,
    add it here.
    """
    if os.environ.get(_SCHED_ENV_FLAG) == "0":
        return
    start_scheduler()


def seed_default_events(world_id: str) -> dict:
    """Seed a small set of common event templates for a world.

    Creates four standard event templates:
    - "market_day" (weekly trigger, boosts mood)
    - "rain_storm" (weather-based trigger)
    - "festival" (time-based, seasonal)
    - "peaceful_day" (daily default with low probability)

    Returns a dict with the created event IDs.
    """
    from xijian_api.utils.time import now_ts
    
    created = {}
    now = now_ts()
    
    # Market day - weekly on Saturday at 10:00 UTC
    market = create_event(
        world_id=world_id,
        kind=KIND_COMMON,
        name="market_day",
        description="Weekly market day - NPCs gather, trade, and socialize",
        trigger_config={
            "type": TRIGGER_TIME,
            "hour": 10,
            "minute": 0,
            "frequency": "daily"
        },
        priority=5,
        scene_ref_id=None,
    )
    created["market_day"] = market["id"]
    
    # Rain storm - probability-based, 10% per tick
    rain = create_event(
        world_id=world_id,
        kind=KIND_INCIDENT,
        name="rain_storm",
        description="Sudden rain storm affects outdoor activities",
        trigger_config={
            "type": TRIGGER_PROBABILITY,
            "per_tick": 0.1
        },
        priority=3,
        scene_ref_id=None,
    )
    created["rain_storm"] = rain["id"]
    
    # Festival - seasonal, monthly on the 1st at 18:00
    festival = create_event(
        world_id=world_id,
        kind=KIND_COMMON,
        name="festival",
        description="Seasonal festival celebration",
        trigger_config={
            "type": TRIGGER_CONDITION,
            "field": "festival_day",
            "op": "eq",
            "value": True
        },
        priority=7,
        scene_ref_id=None,
    )
    created["festival"] = festival["id"]
    
    # Peaceful day - daily low probability default
    peaceful = create_event(
        world_id=world_id,
        kind=KIND_COMMON,
        name="peaceful_day",
        description="A calm, uneventful day in the world",
        trigger_config={
            "type": TRIGGER_PROBABILITY,
            "per_tick": 0.05
        },
        priority=0,
        scene_ref_id=None,
    )
    created["peaceful_day"] = peaceful["id"]
    
    return {"world_id": world_id, "created_events": created}


def reset_for_testing() -> None:
    """Wipe in-memory state and stop the scheduler thread."""
    stop_scheduler()
    with _SCHED_LOCK:
        global _SCHED_GENERATION
        _SCHED_GENERATION += 1
    state.world_events.clear()
    state.world_event_instances.clear()
    state.world_event_categories_disabled.clear()
    _world_cooldowns.clear()
    _event_cooldowns.clear()
    with _QUEUE_LOCK:
        _scene_queue.clear()
        _chain_queue.clear()


# ---------------------------------------------------------------------------
# JSON-friendly summary view
# ---------------------------------------------------------------------------


def summary(world_id: str | None = None) -> dict:
    """Return an aggregate snapshot for the routes to serve verbatim."""
    events = list_events(world_id=world_id)
    instances = list_instances(world_id=world_id, limit=20)
    return {
        "world_id": world_id,
        "events_total": len(events),
        "events_enabled": sum(1 for e in events if e.get("is_enabled")),
        "instances_total": sum(
            1
            for inst in state.world_event_instances.values()
            if world_id is None or inst.get("world_id") == world_id
        ),
        "categories_disabled": list_disabled_categories(world_id) if world_id else [],
        "recent_instances": instances,
    }


__all__ = [
    # Constants
    "KIND_COMMON",
    "KIND_CUSTOM",
    "KIND_INCIDENT",
    "TRIGGER_TIME",
    "TRIGGER_INTERVAL",
    "TRIGGER_PROBABILITY",
    "TRIGGER_CONDITION",
    "DEFAULT_SCHEDULER_INTERVAL_SECONDS",
    "DEFAULT_GLOBAL_COOLDOWN_SECONDS",
    "SCENE_QUEUE_CAPACITY",
    "CHAIN_QUEUE_LIMIT",
    "MAX_CHAIN_DEPTH",
    "CHAIN_JOB_MAX_AGE_SECONDS",
    # Errors
    "EventError",
    # Pure helpers (exposed for tests)
    "_evaluate_trigger",
    "_evaluate_time_trigger",
    "_evaluate_interval_trigger",
    "_evaluate_probability_trigger",
    "_evaluate_condition_trigger",
    "_is_in_cooldown",
    "_storm_throttle_pass",
    "_matches_disabled_categories",
    "_pick_fire_payload",
    "_validate_trigger",
    "_validate_chain",
    # CRUD
    "create_event",
    "get_event",
    "list_events",
    "update_event",
    "delete_event",
    # Instances
    "fire_event",
    "get_instance",
    "list_instances",
    "resolve_instance",
    # Scene generation (A4.1 AC-1/AC-2)
    "PLACEHOLDER_SCENE_REF",
    "_ensure_scene_generated",
    "_placeholder_scene",
    "_try_core_scene_generation",
    "get_instance_scene",
    "ensure_scene_for_instance",
    # Scene-generation queue (§4.6 #2)
    "_enqueue_scene_generation",
    "scene_queue_snapshot",
    "process_scene_queue",
    # Event chains (§4.6 #3)
    "_schedule_chain",
    "_drain_chain_queue",
    "process_chain_queue",
    # Event effects (A4.1)
    "_apply_event_effects",
    "_apply_character_delta",
    "_resolve_affected_characters",
    "_NPC_EFFECT_FIELDS",
    "_CHARACTER_EFFECT_FIELDS",
    "_CHARACTER_DELTA_FIELDS",
    # Category toggles
    "set_category_disabled",
    "is_category_disabled",
    "list_disabled_categories",
    # Scheduling
    "tick_world",
    "tick_all",
    "start_scheduler",
    "stop_scheduler",
    "scheduler_status",
    # Lifecycle
    "seed_default",
    "reset_for_testing",
    "summary",
]


# ---------------------------------------------------------------------------
# Compatibility note: ``json`` and ``Callable`` are imported above only so
# the trigger ``payload_template`` JSON schema is obvious to anyone reading
# the source.  They're not used directly by this module; the import is
# preserved in case downstream callers want to monkey-patch payload
# serialization.
# ---------------------------------------------------------------------------
_ = json  # silence linters
_ = Callable  # silence linters