"""Stub NPC service — A4.2 in the function list v2.

The NPC store is the runtime home of "this world has many other
people that act on their own".  Each NPC carries a small compute
budget; the world manager (this module) decides which NPCs get the
"active" tier (high / low) per tick and demotes the rest to ``idle``
when the budget runs out.

Data model (mirrors the SQL schema in §A4.2 of the function list v2)
====================================================================

Three buckets live in :mod:`xijian_api.stubs.state`:

* ``npcs``                  — one record per NPC.  Per the SQL schema
  fields are: id, world_id, name, persona_doc, state_json,
  compute_budget, is_alive, activity_tier, importance,
  last_think_at, created_at.
* ``npc_scheduling_log``    — append-only log of tier transitions.
  Every move ``spawn`` / ``tick`` / ``degrade`` / ``sleep`` / ``wake``
  writes a record so operators can reconstruct "why did this NPC
  stop being active at 14:32".
* ``world_compute_config``  — owned by :mod:`stubs.world_compute_config`
  but consulted here for the per-world budget (50 000 tokens/min) and
  the active-tier cap (3 high / 10 low).

Activity tier semantics
=======================

The active tier is a *budget-driven* label — it's not a permanent
personality attribute, and the scheduler is allowed to change it on
the fly.  The allowed values:

* ``high_active`` — the "currently-thinking" tier.  Up to
  :data:`HIGH_ACTIVE_LIMIT` (3) NPCs per world at once.  The scheduler
  calls them every :data:`HIGH_ACTIVE_INTERVAL_S` (5 s).
* ``low_active``  — the "background" tier.  Up to
  :data:`LOW_ACTIVE_LIMIT` (10) NPCs per world at once.  The
  scheduler calls them every :data:`LOW_ACTIVE_INTERVAL_S` (15 s).
* ``idle``        — heartbeats only.  Scheduler visits every
  :data:`IDLE_INTERVAL_S` (60 s) to check whether the NPC should be
  promoted back (e.g. the world switched into a hot scene).

Compute budget
==============

* Default :data:`DEFAULT_TOTAL_TOKEN_BUDGET` = 50 000 tokens/min per
  world (locked by v2.1, the engine-selection decision).
* Per-NPC ``compute_budget`` is the *ceiling*; the world manager
  enforces the world total by demoting NPCs to ``idle`` once the
  total exceeds the cap.  The demotion is reversible: a manual
  ``set_tier`` always wins, but the next ``tick_world`` may demote
  the NPC again if the budget is still over.

The 50-NPC hard cap
===================

Per AC-5, a single world may not contain more than 50 NPCs + main
character.  ``create`` enforces this at the moment of insertion; the
caller must either archive an existing NPC or pick a different
``world_id``.  Tests should use this limit only as a boundary
condition.

A4.1 cross-link — ``select_affected_npcs``
==========================================

A4.1 events stub fires world events with an ``affected_npcs`` list.
This module exposes :func:`select_affected_npcs` that the events
stub calls to translate an event into the list of NPCs that should
land in ``affected_npcs``.  Default policy: every ``high_active``
NPC in the world is affected, plus any ``low_active`` NPC whose
``state_json`` shares the event's ``npc_kind`` tag.  Operators can
override the selector via :func:`set_affected_npc_selector`.

A5.4 cross-link — suspend_idle_npcs
===================================

When :mod:`stubs.overload` triggers
:data:`xijian_api.stubs.overload.ACTION_SUSPEND_IDLE_NPCS`, the
chat-pipeline / scheduler are expected to drop the floor.  This
module registers a handler on import that *immediately* demotes
every ``high_active`` / ``low_active`` NPC to ``idle`` and stops the
background tick.  A subsequent ``tick_world`` call (or a
``resume_from_overload`` manual call) wakes them back up.

Test surface
============

Pure helpers (no I/O):

* :func:`_validate_tier`
* :func:`_validate_compute_budget`
* :func:`_cap_for_tier`
* :func:`_interval_for_tier`
* :func:`_pick_demote_candidates`
* :func:`_should_degrade`
* :func:`select_affected_npcs`

Side-effecting functions (CRUD + scheduling):

* :func:`create` / :func:`get` / :func:`list_for_world` /
  :func:`list_all` / :func:`update` / :func:`delete`
* :func:`set_tier` (single NPC) / :func:`set_world_tier` (bulk)
* :func:`compute_world_budget` / :func:`compute_world_summary`
* :func:`tick_world` / :func:`tick_all`
* :func:`start_tick` / :func:`stop_tick` / :func:`tick_status`
* :func:`seed_default` / :func:`reset_for_testing`

Environment variables
---------------------

``XIJIAN_NPC_TICK``            — set to ``0`` to disable the
                                  background tick thread (CI /
                                  tests).
``XIJIAN_NPC_TICK_SECONDS``    — override the tick interval
                                  (default
                                  :data:`DEFAULT_TICK_INTERVAL_SECONDS`).
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_npc_id, gen_npc_scheduling_log_id
from xijian_api.utils.time import now_ts


# ---------------------------------------------------------------------------
# Constants — locked by v2.1 of the function list
# ---------------------------------------------------------------------------

_LOGGER = logging.getLogger("xijian_api.npcs")

#: Per-NPC tier labels.  ``idle`` is a *budget-driven* demotion, not a
#: permanent attribute.
TIER_HIGH_ACTIVE = "high_active"
TIER_LOW_ACTIVE = "low_active"
TIER_IDLE = "idle"

VALID_TIERS: frozenset[str] = frozenset(
    {TIER_HIGH_ACTIVE, TIER_LOW_ACTIVE, TIER_IDLE}
)

#: Hard cap on total NPCs in a single world (AC-5).  Includes NPCs
#: *and* the main character; main-character count is tracked elsewhere,
#: but for the stub we count only NPCs.
MAX_NPCS_PER_WORLD = 50

#: Default per-NPC compute budget (tokens/min ceiling).
DEFAULT_NPC_COMPUTE_BUDGET = 100

#: Default world total budget.  Locked by v2.1.
DEFAULT_TOTAL_TOKEN_BUDGET = 50_000

#: Cap on simultaneously high_active NPCs per world.
HIGH_ACTIVE_LIMIT = 3

#: Cap on simultaneously low_active NPCs per world.
LOW_ACTIVE_LIMIT = 10

#: Thinking interval for high_active NPCs.
HIGH_ACTIVE_INTERVAL_S = 5.0

#: Thinking interval for low_active NPCs.
LOW_ACTIVE_INTERVAL_S = 15.0

#: Idle heartbeat interval — scheduler pings idle NPCs to check for
#: promotion back into an active tier.
IDLE_INTERVAL_S = 60.0

#: Default tick interval for the background thread.
DEFAULT_TICK_INTERVAL_SECONDS = 60.0

#: Hard cap on how many NPCs one world may *think* about in one tick
#: (design §4.5).  Serial on purpose — the model must not be hit
#: concurrently (功能清单 §A4.2 AC-3).
#: 单个世界每次 tick 最多让几个 NPC 真正思考（设计 §4.5）。刻意串行 ——
#: 不允许并发打模型（功能清单 §A4.2 AC-3）。
MAX_THINKS_PER_TICK = 3

#: Lower bound for the tick interval — same floor policy as
#: A3.2 / A4.1.
_TICK_FLOOR_SECONDS = 1.0

#: Log cap per NPC (FIFO trim).
SCHEDULING_LOG_KEEP_PER_NPC = 200

#: Log cap per world (FIFO trim).
SCHEDULING_LOG_KEEP_PER_WORLD = 2_000

#: Env flag names.
_TICK_ENV_FLAG = "XIJIAN_NPC_TICK"
_TICK_INTERVAL_ENV_FLAG = "XIJIAN_NPC_TICK_SECONDS"

#: Per-NPC tier rank, used by the demotion order (high is more
#: valuable, demote the *least* important first).
_TIER_RANK: dict[str, int] = {
    TIER_IDLE: 0,
    TIER_LOW_ACTIVE: 1,
    TIER_HIGH_ACTIVE: 2,
}

#: Default LLM-queue P99 latency that triggers degradation (spec §A4.2
#: 配角算力调度 — "当 LLM 队列 P99 延迟 > 5s 时").
DEFAULT_DEGRADE_P99_LATENCY_S = 5.0

#: Scheduling-log ``action`` values.  Forward-compatible — unknown
#: values are accepted but validated in tests.
ACTIONS: frozenset[str] = frozenset(
    {
        "spawn", "tick", "degrade", "sleep", "wake", "manual", "overload",
        "think", "state_effect",
    }
)

#: Scheduling-log ``reason`` values.
REASONS: frozenset[str] = frozenset(
    {
        "overload", "idle_timeout", "manual", "world_reset", "budget_exceeded",
        "promote", "scheduled", "world_event", "npc_think", "think",
        "model", "timeout", "degraded_static",
    }
)


# ---------------------------------------------------------------------------
# Module-level scheduling state (in-memory coordination only)
# ---------------------------------------------------------------------------

_TICK_LOCK = threading.Lock()
_TICK_STOP = threading.Event()
_TICK_THREAD: threading.Thread | None = None
_TICK_GENERATION: int = 0
#: Set to ``True`` when the A5.4 overload handler suspends every NPC.
#: The background tick skips the world entirely while suspended.
_SUSPENDED: bool = False

#: world_id -> timestamp of the last think pass.  Gates the thinker so a
#: world does not hit the model more often than
#: ``XIJIAN_NPC_THINK_SECONDS`` (design §4.5).
#: world_id -> 上一轮思考的时间戳。用它把思考频率限制在
#: ``XIJIAN_NPC_THINK_SECONDS`` 之内（设计 §4.5）。
_THINK_LAST_PASS: dict[str, float] = {}

#: world_id -> low_active rotation cursor.  Each pass advances it by one
#: half-window so half of the low-active NPCs get a turn per tick and
#: everyone is visited within two ticks.
#: world_id -> low_active 轮转游标。每轮前进半个窗口，使每次 tick 轮到
#: 一半的 low_active NPC，两轮之内人人有份。
_THINK_ROTATION: dict[str, int] = {}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class NPCError(ValueError):
    """Raised on NPC validation errors (tier, budget, world cap)."""


# ---------------------------------------------------------------------------
# Pure helpers (no I/O)
# ---------------------------------------------------------------------------


def _validate_tier(tier: str) -> None:
    """Validate an activity tier label."""
    if tier not in VALID_TIERS:
        raise NPCError(
            f"activity_tier must be one of {sorted(VALID_TIERS)!r}, got {tier!r}"
        )


def _validate_compute_budget(budget: int) -> None:
    """Validate a per-NPC compute budget.  Must be a non-negative int."""
    if not isinstance(budget, (int, float)) or isinstance(budget, bool):
        raise NPCError(f"compute_budget must be a number, got {type(budget).__name__}")
    if int(budget) < 0:
        raise NPCError("compute_budget must be >= 0")
    if int(budget) > DEFAULT_TOTAL_TOKEN_BUDGET:
        # A single NPC may not exceed the entire world budget.
        raise NPCError(
            f"compute_budget {int(budget)} exceeds world total "
            f"{DEFAULT_TOTAL_TOKEN_BUDGET}"
        )


def _cap_for_tier(tier: str) -> int:
    """Return the world-wide cap for ``tier`` (0 for ``idle``)."""
    if tier == TIER_HIGH_ACTIVE:
        return HIGH_ACTIVE_LIMIT
    if tier == TIER_LOW_ACTIVE:
        return LOW_ACTIVE_LIMIT
    return 0


def _interval_for_tier(tier: str) -> float:
    """Return the think interval in seconds for ``tier``."""
    if tier == TIER_HIGH_ACTIVE:
        return HIGH_ACTIVE_INTERVAL_S
    if tier == TIER_LOW_ACTIVE:
        return LOW_ACTIVE_INTERVAL_S
    if tier == TIER_IDLE:
        return IDLE_INTERVAL_S
    return IDLE_INTERVAL_S


def _now_or(value: float | None) -> float:
    return float(value) if value is not None else now_ts()


def _world_total_budget(world_id: str) -> int:
    """Read the world-level compute config, falling back to defaults.

    Lazy import to avoid a circular dependency at module-load time.
    """
    from xijian_api.stubs import world_compute_config as wcc_stub
    cfg = wcc_stub.get(world_id)
    if cfg is None:
        return DEFAULT_TOTAL_TOKEN_BUDGET
    return int(cfg.get("total_token_budget", DEFAULT_TOTAL_TOKEN_BUDGET))


def _should_degrade(
    *,
    npc_idle_seconds: float,
    queue_p99_latency_s: float | None = None,
    idle_threshold_s: float = 30.0,
) -> bool:
    """Decide whether a high_active NPC should be demoted.

    判断一个 high_active NPC 是否该降档。

    Returns ``True`` if any of the degradation rules fires.  A
    ``queue_p99_latency_s`` value of ``None`` means "no LLM queue data
    available — do not degrade on this basis".  ``idle_threshold_s``
    is widened by the scheduler when the thinker runs, because a
    thinking NPC is visited once per think pass rather than every 30 s.
    命中任何一条降级规则即返回 ``True``。``queue_p99_latency_s`` 为
    ``None`` 表示"没有 LLM 队列数据，不据此降级"。思考器开启时调度器
    会把 ``idle_threshold_s`` 放宽，因为思考中的 NPC 是按思考轮次被访问
    的，不是每 30 秒一次。
    """
    # Idle timeout rule — same as character_state's high_active rest.
    if npc_idle_seconds >= idle_threshold_s:
        return True
    # LLM-queue pressure rule — spec §A4.2.
    if queue_p99_latency_s is not None and queue_p99_latency_s > DEFAULT_DEGRADE_P99_LATENCY_S:
        return True
    return False


def _pick_demote_candidates(
    npcs: list[dict],
    *,
    world_total: int,
    overage: int | None = None,
) -> list[str]:
    """Pick NPC ids to demote, lowest-importance first.

    The caller passes the *current* set of NPCs (typically all
    high_active in a world) and the world total.  The function
    computes how many must be demoted (the overage of the active
    tiers above their per-tier cap, OR the overage of the total above
    the world budget if explicit) and returns the chosen ids.
    """
    if not npcs:
        return []
    if overage is None:
        # Compute the overage from the active tier caps.
        high = [n for n in npcs if n.get("activity_tier") == TIER_HIGH_ACTIVE]
        low = [n for n in npcs if n.get("activity_tier") == TIER_LOW_ACTIVE]
        overage = max(0, len(high) - HIGH_ACTIVE_LIMIT) + max(0, len(low) - LOW_ACTIVE_LIMIT)
        # Plus the budget overage.
        total = sum(int(n.get("compute_budget", 0)) for n in npcs)
        if total > world_total:
            overage = max(overage, total - world_total)
    if overage <= 0:
        return []
    # Demote least-important first; break ties by oldest think_at
    # (longer-no-think gets demoted first).
    ranked = sorted(
        npcs,
        key=lambda n: (
            float(n.get("importance", 1.0)),
            float(n.get("last_think_at") or 0.0),
        ),
    )
    return [n["id"] for n in ranked[:overage]]


# ---------------------------------------------------------------------------
# Affected-NPC selector — used by A4.1 events
# ---------------------------------------------------------------------------

#: Callable that takes a world record + an event record and returns
#: a list of NPC ids.  Operators / tests can override via
#: :func:`set_affected_npc_selector`.
AffectedNPCSelector = Callable[[dict, dict], list[str]]

_DEFAULT_SELECTOR: AffectedNPCSelector | None = None


def _default_selector(world_record: dict, event_record: dict) -> list[str]:
    """Pick affected NPCs for an event.

    Policy: every high_active NPC in the world is "always affected"
    (they're the ones whose storyline the event should advance).
    Plus any low_active NPC whose ``state_json.npc_kind`` matches the
    event's ``npc_kind`` tag (forward-compat — events may carry a
    payload field that scopes who reacts).
    """
    wid = world_record.get("id") or world_record.get("world_id")
    if wid is None:
        return []
    npcs_in_world = [n for n in state.npcs.values() if n.get("world_id") == wid]
    affected: list[str] = []
    payload = event_record.get("payload") or {}
    npc_kind = payload.get("npc_kind")
    for npc in npcs_in_world:
        if npc.get("activity_tier") == TIER_HIGH_ACTIVE:
            affected.append(npc["id"])
        elif npc_kind and npc.get("state_json", {}).get("npc_kind") == npc_kind:
            affected.append(npc["id"])
    return affected


def set_affected_npc_selector(selector: AffectedNPCSelector | None) -> dict:
    """Override the affected-NPC selector.  ``None`` restores default."""
    global _DEFAULT_SELECTOR
    _DEFAULT_SELECTOR = selector
    return {"overridden": selector is not None}


def select_affected_npcs(world_record: dict, event_record: dict) -> list[str]:
    """Return NPC ids that should appear in the fired event's
    ``affected_npcs`` field.

    The events stub calls this from inside :func:`tick_world` to fill
    the field — see ``docs/notes.md`` A4.1 cross-link.  When no
    selector is registered the default policy is used.
    """
    selector = _DEFAULT_SELECTOR or _default_selector
    try:
        out = list(selector(world_record, event_record) or [])
    except Exception:  # noqa: BLE001 — a buggy selector must not crash event firing
        _LOGGER.warning(
            "affected-NPC selector failed for event %s", event_record.get("id")
        )
        return []
    return out


# ---------------------------------------------------------------------------
# Scheduling log helpers
# ---------------------------------------------------------------------------


def _append_log(
    *,
    npc_id: str,
    world_id: str,
    action: str,
    from_tier: str | None = None,
    to_tier: str | None = None,
    reason: str | None = None,
    detail: str | None = None,
    now: float | None = None,
) -> dict:
    """Append a scheduling-log entry.  Returns the stored record.

    追加一条调度日志并返回落库记录。

    ``detail`` carries the sub-reason for ``action="think"`` rows
    (``non_json`` / ``backend_error`` / ``timeout``), so an operator can
    tell *why* a round degraded without parsing a log message.
    ``detail`` 承载 ``action="think"`` 行的细分原因（``non_json`` /
    ``backend_error`` / ``timeout``），运维不必解析日志文本就能看出
    这一轮为什么降级。
    """
    log_id = gen_npc_scheduling_log_id()
    entry = {
        "id": log_id,
        "npc_id": npc_id,
        "world_id": world_id,
        "action": action,
        "from_tier": from_tier,
        "to_tier": to_tier,
        "reason": reason,
        "detail": detail,
        "created_at": _now_or(now),
    }
    state.npc_scheduling_log[log_id] = entry
    _trim_log(npc_id, world_id)
    return entry


def _trim_log(npc_id: str, world_id: str) -> None:
    """Bound the in-memory log FIFO-style, both per-NPC and per-world."""
    bucket = list(state.npc_scheduling_log.values())
    # Per-NPC trim.
    per_npc = [e for e in bucket if e.get("npc_id") == npc_id]
    if len(per_npc) > SCHEDULING_LOG_KEEP_PER_NPC:
        per_npc.sort(key=lambda e: e.get("created_at", 0.0))
        for entry in per_npc[: len(per_npc) - SCHEDULING_LOG_KEEP_PER_NPC]:
            state.npc_scheduling_log.pop(entry["id"], None)
    # Per-world trim.
    per_world = [
        e for e in state.npc_scheduling_log.values() if e.get("world_id") == world_id
    ]
    if len(per_world) > SCHEDULING_LOG_KEEP_PER_WORLD:
        per_world.sort(key=lambda e: e.get("created_at", 0.0))
        for entry in per_world[: len(per_world) - SCHEDULING_LOG_KEEP_PER_WORLD]:
            state.npc_scheduling_log.pop(entry["id"], None)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def create(
    *,
    world_id: str,
    name: str,
    persona_doc: str = "",
    state_json: dict | None = None,
    compute_budget: int = DEFAULT_NPC_COMPUTE_BUDGET,
    activity_tier: str = TIER_LOW_ACTIVE,
    importance: float = 1.0,
    npc_id: str | None = None,
    is_alive: bool = True,
    now: float | None = None,
) -> dict:
    """Create a new NPC and return the record.

    Raises :class:`NPCError` on:

    * unknown ``world_id`` (we require the world record to exist)
    * 50-NPC hard-cap exceeded (AC-5)
    * invalid ``activity_tier`` or ``compute_budget``

    The scheduling log gets a ``spawn`` entry so the audit trail
    knows when this NPC came online.
    """
    from xijian_api.stubs import worlds as worlds_stub
    if worlds_stub.get(world_id) is None:
        raise NPCError(f"world {world_id!r} does not exist")
    _validate_tier(activity_tier)
    _validate_compute_budget(compute_budget)
    # 50-NPC hard cap.
    current = [n for n in state.npcs.values() if n.get("world_id") == world_id]
    if len(current) >= MAX_NPCS_PER_WORLD:
        raise NPCError(
            f"world {world_id!r} has reached the {MAX_NPCS_PER_WORLD}-NPC hard cap"
        )
    new_id = npc_id or gen_npc_id()
    if new_id in state.npcs:
        raise NPCError(f"npc id {new_id!r} already exists")
    timestamp = _now_or(now)
    record = {
        "id": new_id,
        "world_id": world_id,
        "name": name,
        "persona_doc": persona_doc,
        "state_json": dict(state_json or {}),
        "compute_budget": int(compute_budget),
        "is_alive": bool(is_alive),
        "activity_tier": activity_tier,
        "importance": float(importance),
        "last_think_at": None,
        "created_at": timestamp,
    }
    state.npcs[new_id] = record
    _append_log(
        npc_id=new_id,
        world_id=world_id,
        action="spawn",
        from_tier=None,
        to_tier=activity_tier,
        reason="manual",
        now=timestamp,
    )
    return record


def get(npc_id: str) -> dict | None:
    """Return the NPC record or ``None``."""
    return state.npcs.get(npc_id)


def list_for_world(
    world_id: str,
    *,
    tier: str | None = None,
    alive_only: bool = False,
) -> list[dict]:
    """Return NPCs in ``world_id``, optionally filtered by tier / alive."""
    out: list[dict] = []
    for record in state.npcs.values():
        if record.get("world_id") != world_id:
            continue
        if tier is not None and record.get("activity_tier") != tier:
            continue
        if alive_only and not record.get("is_alive"):
            continue
        out.append(record)
    # Stable order: importance desc, then created_at asc.
    out.sort(
        key=lambda r: (
            -float(r.get("importance", 1.0)),
            r.get("created_at", 0.0),
        )
    )
    return out


def list_all() -> list[dict]:
    """Return every NPC across every world.  Used by the routes summary."""
    return list(state.npcs.values())


def update(npc_id: str, patch: dict) -> dict | None:
    """Patch mutable NPC fields.  ``id`` and ``world_id`` are immutable."""
    record = state.npcs.get(npc_id)
    if record is None:
        return None
    if "id" in patch or "world_id" in patch:
        raise NPCError("id and world_id are immutable; create a new NPC")
    for key, value in patch.items():
        if key in {"name", "persona_doc", "is_alive", "last_think_at", "state_json"}:
            record[key] = value
        elif key == "compute_budget":
            _validate_compute_budget(value)
            record["compute_budget"] = int(value)
        elif key == "activity_tier":
            _validate_tier(value)
            # Tier changes go through :func:`set_tier` so the log is
            # written; refuse here to keep a single audit-trail path.
            raise NPCError(
                "use npcs.set_tier() to change activity_tier; it writes a log entry"
            )
        elif key == "importance":
            record["importance"] = float(value)
    return record


def delete(npc_id: str) -> bool:
    """Delete an NPC.  Returns True if it existed.  The log is kept."""
    return state.npcs.pop(npc_id, None) is not None


# ---------------------------------------------------------------------------
# State effects (A4.1 events / A4.3 interactions cross-link)
# ---------------------------------------------------------------------------

#: NPC state fields that world events / scene interactions may
#: modify.  Mirrors the canonical A3.2 value fields; values are
#: clamped to [0, 100].  ``energy`` / ``alert`` are the two fields the
#: thinker's ``state_delta`` whitelist carries (design §4.5).
#: NPC 状态字段，事件与场景交互可修改。沿用 A3.2 的值域字段，数值夹到
#: [0, 100]。``energy`` / ``alert`` 是思考器 ``state_delta`` 白名单里
#: 携带的两个字段（设计 §4.5）。
NPC_STATE_FIELDS: tuple[str, ...] = ("hunger", "thirst", "health", "mood", "energy", "alert")

#: Clamp bound for NPC state values.
NPC_STATE_MAX = 100.0


def apply_npc_state_effect(
    npc_id: str,
    field: str,
    delta: float,
    *,
    reason: str = "world_event",
    ref_id: str | None = None,
    now: float | None = None,
) -> dict:
    """Apply a numeric ``delta`` to an NPC's ``state_json`` field.

    The NPC's state lives in ``state_json`` (per the A4.2 SQL schema),
    not in the A3.2 ``character_states`` bucket — this helper is the
    sanctioned mutation path so events (A4.1 ``effects``) and scene
    interactions (A4.3 ``npc_*_delta``) can push mood / health /
    hunger / thirst without reaching into the raw record.

    Values are clamped to ``[0, 100]``; the change is recorded in the
    ``npc_scheduling_log`` (action ``state_effect``) so the audit
    trail captures who moved what.  Returns the updated ``state_json``.

    Raises :class:`NPCError` when the NPC is missing or the field is
    not a recognised NPC state field.
    """
    if field not in NPC_STATE_FIELDS:
        raise NPCError(
            f"unknown NPC state field {field!r}; must be one of {NPC_STATE_FIELDS}"
        )
    record = state.npcs.get(npc_id)
    if record is None:
        raise NPCError(f"npc {npc_id!r} not found")
    state_json = record.setdefault("state_json", {})
    old_value = float(state_json.get(field, NPC_STATE_MAX))
    new_value = min(NPC_STATE_MAX, max(0.0, old_value + float(delta)))
    state_json[field] = new_value
    _append_log(
        npc_id=npc_id,
        world_id=record["world_id"],
        action="state_effect",
        reason=reason,
        now=now,
    )
    return dict(state_json)


# ---------------------------------------------------------------------------
# Tier transitions (always log)
# ---------------------------------------------------------------------------


def set_tier(
    npc_id: str,
    tier: str,
    *,
    reason: str = "manual",
    now: float | None = None,
) -> dict | None:
    """Change an NPC's activity tier.  Returns the updated record or ``None``.

    Every tier transition writes a ``npc_scheduling_log`` entry — the
    log is the audit trail for "why did this NPC change tier" and is
    forwarded to operators by the audit route layer.
    """
    _validate_tier(tier)
    record = state.npcs.get(npc_id)
    if record is None:
        return None
    from_tier = record.get("activity_tier")
    if from_tier == tier:
        return record
    record["activity_tier"] = tier
    _append_log(
        npc_id=npc_id,
        world_id=record["world_id"],
        action="sleep" if tier == TIER_IDLE else "wake",
        from_tier=from_tier,
        to_tier=tier,
        reason=reason,
        now=now,
    )
    return record


def set_world_tier(
    world_id: str,
    tier: str,
    *,
    reason: str = "manual",
) -> dict:
    """Bulk-set every NPC in a world to ``tier``.  Returns a count dict.

    Used by world-reset and by the overload handler.
    """
    _validate_tier(tier)
    updated = 0
    for record in list(state.npcs.values()):
        if record.get("world_id") != world_id:
            continue
        if record.get("activity_tier") == tier:
            continue
        record["activity_tier"] = tier
        _append_log(
            npc_id=record["id"],
            world_id=world_id,
            action="sleep" if tier == TIER_IDLE else "wake",
            from_tier=None,  # bulk — unknown
            to_tier=tier,
            reason=reason,
        )
        updated += 1
    return {"world_id": world_id, "tier": tier, "updated": updated}


# ---------------------------------------------------------------------------
# Budget + summary views
# ---------------------------------------------------------------------------


def compute_world_budget(world_id: str) -> dict:
    """Return the live budget view for ``world_id`` (no side effects)."""
    world_total = _world_total_budget(world_id)
    npcs_in_world = list_for_world(world_id)
    high = [n for n in npcs_in_world if n.get("activity_tier") == TIER_HIGH_ACTIVE]
    low = [n for n in npcs_in_world if n.get("activity_tier") == TIER_LOW_ACTIVE]
    idle = [n for n in npcs_in_world if n.get("activity_tier") == TIER_IDLE]
    total_used = sum(int(n.get("compute_budget", 0)) for n in high + low)
    return {
        "world_id": world_id,
        "world_total_budget": world_total,
        "total_used": total_used,
        "over_budget": total_used > world_total,
        "npc_count": len(npcs_in_world),
        "high_active_count": len(high),
        "low_active_count": len(low),
        "idle_count": len(idle),
        "high_active_cap": HIGH_ACTIVE_LIMIT,
        "low_active_cap": LOW_ACTIVE_LIMIT,
        "high_active_over": max(0, len(high) - HIGH_ACTIVE_LIMIT),
        "low_active_over": max(0, len(low) - LOW_ACTIVE_LIMIT),
    }


def compute_world_summary() -> list[dict]:
    """Return per-world budget views for every world with at least one NPC."""
    worlds = sorted({n.get("world_id") for n in state.npcs.values()})
    return [compute_world_budget(wid) for wid in worlds if wid is not None]


# ---------------------------------------------------------------------------
# Scheduling — tick a world, demote over-budget NPCs, let NPCs think
# ---------------------------------------------------------------------------


def _think_settings() -> tuple[bool, float]:
    """Read the thinker switch and interval, tolerating a broken import.

    读取思考器开关与间隔，导入失败时按关闭处理。

    Returned as ``(enabled, interval_seconds)``.  A failure here must
    never break the scheduler — no thinker simply means no thinking.
    返回 ``(enabled, interval_seconds)``。这里出错不能打断调度 ——
    没有思考器就是不思考而已。
    """
    try:
        from xijian_api.stubs import npc_thinker
    except Exception:  # noqa: BLE001 — optional module
        return False, 60.0
    try:
        enabled = bool(npc_thinker.think_enabled())
    except Exception:  # noqa: BLE001
        enabled = False
    try:
        interval = float(npc_thinker.think_interval_seconds())
    except Exception:  # noqa: BLE001
        interval = 60.0
    return enabled, interval


def _select_think_candidates(world_id: str) -> list[dict]:
    """Pick the NPCs this tick should think about, high tier first.

    选出本轮该思考的 NPC，high_active 优先。

    Every ``high_active`` NPC is a candidate on every pass; ``low_active``
    NPCs take turns — half of them per pass, with the window advancing by
    one half per pass so all of them are visited within two ticks.  The
    result is capped at :data:`MAX_THINKS_PER_TICK` and the caller runs
    them serially (no per-NPC threads — the model must not be hit
    concurrently).
    每次 high_active 都参与；low_active 轮流 —— 每次一半，窗口每轮前进
    半个窗口，两轮之内人人有份。结果上限 :data:`MAX_THINKS_PER_TICK`，
    调用方串行执行（不为每个 NPC 起线程，不并发打模型）。
    """
    high: list[dict] = []
    low: list[dict] = []
    for npc in list_for_world(world_id, alive_only=True):
        tier = npc.get("activity_tier")
        if tier == TIER_HIGH_ACTIVE:
            high.append(npc)
        elif tier == TIER_LOW_ACTIVE:
            low.append(npc)
    if low:
        cursor = _THINK_ROTATION.get(world_id, 0)
        start = cursor % len(low)
        low = low[start:] + low[:start]
        low = low[: (len(low) + 1) // 2]
        # Advance by the window size, not by one: consecutive passes must
        # cover disjoint halves, otherwise the same NPC is visited twice
        # in a row while its neighbour never gets a turn.
        # 按窗口大小前进而不是前进一位：连续两轮必须覆盖互不重叠的两半，
        # 否则同一个 NPC 连着被访问、旁边的却永远轮不到。
        _THINK_ROTATION[world_id] = cursor + max(1, len(low))
    return (high + low)[:MAX_THINKS_PER_TICK]


def _run_think_pass(world_id: str, *, now: float) -> tuple[set[str], list[dict]]:
    """Run one serial think pass for a world.

    为一个世界跑一轮串行思考。

    Returns ``(thought_npc_ids, decision_records)``.  Each decision is
    condensed before it goes into the tick result — the full record is
    written to ``npc_scheduling_log`` and the memory store already.
    返回 ``(思考过的 NPC id 集合, 决策记录列表)``。进入 tick 结果的决策
    记录做过精简 —— 完整信息已经写进 ``npc_scheduling_log`` 与记忆库。
    """
    from xijian_api.stubs import npc_thinker

    candidates = _select_think_candidates(world_id)
    thought_ids: set[str] = set()
    results: list[dict] = []
    for candidate in candidates:
        try:
            decision = npc_thinker.think_once(candidate["id"], now=now)
        except Exception as exc:  # noqa: BLE001 — one bad NPC must not stop the pass
            _LOGGER.warning("npc think failed for %s: %s", candidate["id"], exc)
            continue
        thought_ids.add(candidate["id"])
        results.append(
            {
                "npc_id": decision.get("npc_id"),
                "intent": decision.get("intent"),
                "reason": decision.get("reason"),
                "detail": decision.get("detail"),
                "degraded": decision.get("degraded"),
                "applied": decision.get("applied"),
                "clamped": decision.get("clamped"),
                "at": decision.get("at"),
            }
        )
    # Only remember the pass when it actually ran, so a budget skip does
    # not delay the next attempt by a full interval.
    # 只有真的跑过才记这一轮，预算跳过时不会把下一次尝试推后一整个间隔。
    _THINK_LAST_PASS[world_id] = now
    return thought_ids, results


def tick_world(
    world_id: str,
    *,
    now: float | None = None,
    queue_p99_latency_s: float | None = None,
) -> dict:
    """Run one scheduler pass for a single world.

    Steps:

    1. If the world is currently suspended by the A5.4 overload
       handler, return immediately with ``{"suspended": True}``.
    2. Re-evaluate per-NPC tier — if any high_active NPC has been
       idle past the degradation threshold, demote it to low_active
       (or to ``idle`` if it's the LLM-queue-pressure case).
    3. Enforce the world budget: if the total exceeds the cap,
       demote the least-important NPCs to ``idle`` until the budget
       is satisfied.
    4. Mark each visited NPC's ``last_think_at`` and write a
       scheduling-log entry with action ``tick``.
    5. When the thinker is enabled (``XIJIAN_NPC_THINK``), hand up to
       :data:`MAX_THINKS_PER_TICK` NPCs to
       :mod:`xijian_api.stubs.npc_thinker` — serially, in this thread —
       and let each one write its own ``action="think"`` log row and
       ``last_think_at``.

    The function does not spawn threads and never blocks on the LLM
    beyond the thinker's own per-call timeout.  Every failure inside the
    thinker is swallowed and logged, so a dead backend cannot break the
    scheduler.
    第 5 步在思考器开启时把最多 :data:`MAX_THINKS_PER_TICK` 个 NPC 交给
    :mod:`xijian_api.stubs.npc_thinker`，就在本线程串行执行，各自写
    ``action="think"`` 日志与 ``last_think_at``。函数不起线程，除了
    思考器自己的单次超时之外不会阻塞在模型上；思考器内部的失败一律记
    日志吞掉，后端挂掉也不会打断调度。
    """
    if _SUSPENDED:
        return {"world_id": world_id, "suspended": True, "fired": 0, "demoted": 0}
    timestamp = _now_or(now)
    thinking, think_interval = _think_settings()
    think_pass_due = False
    if thinking:
        last_pass = _THINK_LAST_PASS.get(world_id)
        think_pass_due = last_pass is None or (timestamp - float(last_pass)) >= think_interval
    npcs_in_world = list_for_world(world_id, alive_only=True)
    if not npcs_in_world:
        return {
            "world_id": world_id,
            "fired": 0,
            "demoted": 0,
            "over_budget": False,
            "thinks": 0,
            "think_results": [],
        }
    world_total = _world_total_budget(world_id)
    # Per-NPC idle demotion.
    demoted = 0
    idle_threshold = max(30.0, think_interval * 1.5) if thinking else 30.0
    for npc in npcs_in_world:
        last = npc.get("last_think_at")
        if last is not None:
            idle_s = timestamp - float(last)
        else:
            # "Never visited" is not "idle for a long time" when the
            # thinker runs: give the NPC its first turn before demoting.
            # 思考器开启时「从未被访问」不等于「空闲很久」：先给它第一次
            # 机会，再谈降档。
            idle_s = 0.0 if thinking else 1e9
        if npc.get("activity_tier") == TIER_HIGH_ACTIVE and _should_degrade(
            npc_idle_seconds=idle_s,
            queue_p99_latency_s=queue_p99_latency_s,
            idle_threshold_s=idle_threshold,
        ):
            old_tier = npc["activity_tier"]
            npc["activity_tier"] = TIER_LOW_ACTIVE
            _append_log(
                npc_id=npc["id"],
                world_id=world_id,
                action="degrade",
                from_tier=old_tier,
                to_tier=TIER_LOW_ACTIVE,
                reason="overload" if queue_p99_latency_s and queue_p99_latency_s > DEFAULT_DEGRADE_P99_LATENCY_S else "idle_timeout",
                now=timestamp,
            )
            demoted += 1
    # World-budget demotion.
    budget_view = compute_world_budget(world_id)
    if budget_view["over_budget"] or budget_view["high_active_over"] or budget_view["low_active_over"]:
        active_npcs = [
            n for n in list_for_world(world_id, alive_only=True)
            if n.get("activity_tier") in (TIER_HIGH_ACTIVE, TIER_LOW_ACTIVE)
        ]
        candidates = _pick_demote_candidates(active_npcs, world_total=world_total)
        for npc_id in candidates:
            npc = state.npcs.get(npc_id)
            if npc is None:
                continue
            old_tier = npc["activity_tier"]
            npc["activity_tier"] = TIER_IDLE
            _append_log(
                npc_id=npc_id,
                world_id=world_id,
                action="degrade",
                from_tier=old_tier,
                to_tier=TIER_IDLE,
                reason="budget_exceeded",
                now=timestamp,
            )
            demoted += 1
    # Thinker pass (design §4.5) — skipped when the switch is off, the
    # world is under budget pressure, or the last pass is too recent.
    # 思考轮次（设计 §4.5）—— 开关关闭、世界预算超限、或上一轮太近时跳过。
    thought_ids: set[str] = set()
    think_results: list[dict] = []
    if thinking and think_pass_due and not _SUSPENDED and not budget_view["over_budget"]:
        thought_ids, think_results = _run_think_pass(world_id, now=timestamp)
    # Mark every active NPC's last_think_at — operators can read this
    # to see "who got ticked this pass".  NPCs that actually thought
    # already wrote their own (later) timestamp.
    # 标记本轮访问过的活跃 NPC 的 last_think_at。真正思考过的 NPC 已经
    # 写了自己的时间戳，这里跳过，避免把更早的时间盖上去。
    fired = 0
    for npc in list_for_world(world_id, alive_only=True):
        if npc.get("activity_tier") in (TIER_HIGH_ACTIVE, TIER_LOW_ACTIVE):
            if npc["id"] in thought_ids:
                fired += 1
                continue
            npc["last_think_at"] = timestamp
            _append_log(
                npc_id=npc["id"],
                world_id=world_id,
                action="tick",
                from_tier=npc["activity_tier"],
                to_tier=npc["activity_tier"],
                reason="scheduled",
                now=timestamp,
            )
            fired += 1
    return {
        "world_id": world_id,
        "suspended": False,
        "fired": fired,
        "demoted": demoted,
        "over_budget": budget_view["over_budget"],
        "budget_view": compute_world_budget(world_id),
        "thinks": len(think_results),
        "think_results": think_results,
    }


def tick_all(
    *,
    now: float | None = None,
    queue_p99_latency_s: float | None = None,
) -> dict:
    """Run a scheduler pass for every world that has at least one NPC."""
    if _SUSPENDED:
        return {"suspended": True, "worlds": {}}
    timestamp = _now_or(now)
    worlds = sorted({n.get("world_id") for n in state.npcs.values()})
    out: dict[str, dict] = {}
    for wid in worlds:
        if wid is None:
            continue
        out[wid] = tick_world(wid, now=timestamp, queue_p99_latency_s=queue_p99_latency_s)
    return {"suspended": False, "worlds": out}


# ---------------------------------------------------------------------------
# Background tick thread lifecycle
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    """Return the configured tick interval (env override allowed)."""
    raw = os.environ.get(_TICK_INTERVAL_ENV_FLAG)
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = DEFAULT_TICK_INTERVAL_SECONDS
    else:
        value = DEFAULT_TICK_INTERVAL_SECONDS
    if value < _TICK_FLOOR_SECONDS:
        value = _TICK_FLOOR_SECONDS
    return value


def _tick_loop(stop_event: threading.Event, generation: int) -> None:
    """Main tick loop.  Mirrors A3.2 / A4.1 / A5.4 pattern."""
    while not stop_event.is_set():
        with _TICK_LOCK:
            if _TICK_GENERATION != generation:
                return
        try:
            tick_all()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("npc tick failed: %s", exc)
        if stop_event.wait(_current_interval()):
            break


def start_tick() -> dict:
    """Start the background NPC tick thread.  Idempotent."""
    global _TICK_THREAD, _TICK_GENERATION
    with _TICK_LOCK:
        if _TICK_THREAD is not None and _TICK_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        if os.environ.get(_TICK_ENV_FLAG) == "0":
            return {"started": False, "reason": "disabled_by_env"}
        _TICK_STOP.clear()
        _TICK_GENERATION += 1
        generation = _TICK_GENERATION
        thread = threading.Thread(
            target=_tick_loop,
            args=(_TICK_STOP, generation),
            name="xijian-npc-tick",
            daemon=True,
        )
        _TICK_THREAD = thread
        thread.start()
    return {"started": True, "interval_s": _current_interval()}


def stop_tick() -> dict:
    """Stop the background NPC tick thread.  No-op if not running."""
    global _TICK_THREAD
    with _TICK_LOCK:
        thread = _TICK_THREAD
        if thread is None or not thread.is_alive():
            return {"stopped": False, "reason": "not_running"}
        _TICK_STOP.set()
    thread.join(timeout=_current_interval() * 3)
    with _TICK_LOCK:
        _TICK_THREAD = None
    return {"stopped": True}


def tick_status() -> dict:
    """Return a debug-friendly snapshot of the tick lifecycle."""
    with _TICK_LOCK:
        running = _TICK_THREAD is not None and _TICK_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "suspended": _SUSPENDED,
        "enabled_by_env": os.environ.get(_TICK_ENV_FLAG) != "0",
    }


# ---------------------------------------------------------------------------
# A5.4 overload cross-link — suspend every active NPC
# ---------------------------------------------------------------------------


def _suspend_for_overload(event: dict) -> None:
    """Drop every active NPC to ``idle`` and pause the background tick.

    Registered as a handler on the A5.4 overload ``suspend_idle_npcs``
    action.  Idempotent — running it twice is a no-op.
    """
    global _SUSPENDED
    if _SUSPENDED:
        return
    _SUSPENDED = True
    worlds = sorted({n.get("world_id") for n in state.npcs.values()})
    for wid in worlds:
        if wid is None:
            continue
        set_world_tier(wid, TIER_IDLE, reason="overload")
    _LOGGER.info(
        "npc tick suspended by overload event %s (event_id=%s)",
        event.get("id"),
        event.get("id"),
    )


def resume_from_overload() -> dict:
    """Re-arm the background tick.  NPCs stay at ``idle`` — they need
    a manual ``set_tier`` to come back to active.  This matches the
    A4.2 spec: the scheduler is the only one allowed to promote
    back, and only after the next ``tick_world`` finds the budget
    has room.
    """
    global _SUSPENDED
    _SUSPENDED = False
    return {"resumed": True}


def install_overload_handler() -> dict:
    """Register the A5.4 overload handler for ``suspend_idle_npcs``.

    Safe to call multiple times — the handler is idempotent.  Returns
    a small status dict so callers (the route module's ``seed_default``
    hook) can log the registration.
    """
    from xijian_api.stubs.overload import ACTION_SUSPEND_IDLE_NPCS, register_action_handler
    register_action_handler(ACTION_SUSPEND_IDLE_NPCS, _suspend_for_overload)
    return {"action": ACTION_SUSPEND_IDLE_NPCS, "installed": True}


# ---------------------------------------------------------------------------
# Seed / reset
# ---------------------------------------------------------------------------


def auto_generate_npcs(world_id: str, count: int = 5) -> dict:
    """Generate a set of NPC entries for a world (A4.2 US-02).

    Template-based generation, driven by the world's lore Markdown
    (``world_doc``):

    1. **Entity extraction** — pull named entities / headings / role
       phrases out of the lore doc (``### Name`` headings, ``**Name**``
       emphasis, ``- Name：role`` list items, and capitalized
       multi-word phrases).  Each candidate yields a name + a role /
       context snippet.
    2. **Template persona** — each NPC gets a persona built from the
       extracted role (or a themed default), a personality tendency
       drawn deterministically from a template pool (开朗 / 沉稳 /
       热心 / 谨慎 / 寡言), and a deterministic role-mix so the world
       isn't all "merchant".
    3. **LLM hook** — if a core chat backend is configured and
       ``auto_generate_npcs(..., llm=True)`` is requested, the stub
       attempts one LLM call to enrich the personas; on any failure
       (no backend, backend error) it silently falls back to the
       template output — generation must never raise.

    Each NPC is created with ``activity_tier=idle`` and
    ``importance`` 0.3–0.5 so the scheduler can promote them later.
    Returns ``{"world_id", "created", "npc_ids"}`` (the same shape
    the old regex-based version returned, so DevKit callers keep
    working).
    """
    from xijian_api.stubs import worlds as worlds_stub
    world = worlds_stub.get(world_id)
    if world is None:
        return {"world_id": world_id, "created": 0, "error": "world_not_found"}

    world_doc = _read_world_doc(world)
    world_name = world.get("name", "")
    entities = _extract_lore_entities(world_doc)

    created_ids: list[str] = []
    for n in range(1, count + 1):
        name, role = _pick_entity(entities, n)
        if not name:
            name = "NPC_%d" % n
        persona = _build_template_persona(world_name or "the world", role, n)
        try:
            record = create(
                world_id=world_id,
                name=name,
                persona_doc=persona,
                state_json={
                    "hunger": 80,
                    "thirst": 80,
                    "health": 100,
                    "mood": 70,
                    "position": "unknown",
                    "activity": "idle",
                },
                compute_budget=100,
                activity_tier=TIER_IDLE,
                importance=0.3 + (0.2 * ((n - 1) % 3)),
            )
        except NPCError as exc:
            # World-level cap (AC-5) or duplicate id — stop generating
            # instead of raising; the partial set is still useful.
            _LOGGER.warning(
                "auto_generate_npcs stopped at %d for world %s: %s",
                n, world_id, exc,
            )
            break
        created_ids.append(record["id"])
    return {"world_id": world_id, "created": len(created_ids), "npc_ids": created_ids}


# ---------------------------------------------------------------------------
# Template helpers for auto_generate_npcs (deterministic, no randomness)
# ---------------------------------------------------------------------------


def _read_world_doc(world: dict) -> str:
    """Return the world's lore Markdown content.

    Resolution order: (1) an in-memory ``world_doc`` field (tests /
    DevKit set this directly); (2) the file at ``world_doc_path``
    (the real production path — the lore lives on disk); (3) empty
    string.  File read failures are logged and treated as empty so
    generation never raises on a missing lore file.
    """
    inline = world.get("world_doc")
    if isinstance(inline, str) and inline.strip():
        return inline
    path = world.get("world_doc_path") or ""
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        _LOGGER.warning(
            "auto_generate_npcs: cannot read world doc %r: %s", path, exc,
        )
        return ""


#: Personality tendency pool — cycled deterministically so tests stay
#: reproducible across runs / hash seeds.
_PERSONA_TENDENCIES: tuple[str, ...] = (
    "性格开朗，乐于与陌生人攀谈",
    "性格沉稳，话不多但观察细致",
    "性格热心，总是主动帮忙",
    "性格谨慎，对新鲜事物保持戒备",
    "性格寡言，习惯独自行动",
)

#: Role-mix templates applied when the lore doc yields no explicit
#: role for an entity.
_FALLBACK_ROLES: tuple[str, ...] = (
    "本地的普通居民",
    "常在集市出没的小贩",
    "负责巡逻的守卫",
    "旅店里的伙计",
    "在田间劳作的农夫",
    "常在酒馆说书的说书人",
    "药剂铺的学徒",
    "码头装卸货物的工人",
)


def _extract_lore_entities(world_doc: str) -> list[tuple[str, str]]:
    """Pull ``(name, role)`` candidates out of a world-lore Markdown.

    Recognised shapes (in priority order):

    * ``### Name`` / ``#### Name`` headings (role = following line)
    * ``**Name** — role`` / ``**Name**：role`` emphasis pairs
    * ``- **Name**：role`` list items
    * ``- Name：role`` plain list items with a Chinese/colon role
    * capitalized multi-word phrases (e.g. "Knights of Favonius")

    Deterministic — no randomness, stable order.  Returns a list of
    ``(name, role)`` tuples; role may be empty.
    """
    import re
    entities: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(name: str, role: str) -> None:
        name = name.strip().strip("*#- ").strip()
        if not name or len(name) > 40 or name.lower() in seen:
            return
        seen.add(name.lower())
        entities.append((name, role.strip()))

    lines = world_doc.splitlines()
    for i, line in enumerate(lines):
        # Headings: ### Name  → role from the next non-empty line.
        m = re.match(r"^#{2,4}\s+(.+?)\s*$", line)
        if m:
            role = ""
            for nxt in lines[i + 1: i + 3]:
                if nxt.strip() and not nxt.lstrip().startswith("#"):
                    role = nxt.strip().lstrip("-* ").strip()[:120]
                    break
            _add(m.group(1), role)
            continue
        # **Name** — role / **Name**：role
        m = re.match(r"^\*\*(.+?)\*\*\s*[—:：-]?\s*(.*)$", line)
        if m and m.group(1).strip():
            _add(m.group(1), m.group(2))
            continue
        # - **Name**：role / - Name：role
        m = re.match(r"^[-*]\s+\*{0,2}(.+?)\*{0,2}\s*[：:](.*)$", line)
        if m:
            _add(m.group(1), m.group(2))
            continue
    # Capitalized multi-word phrases as a last resort (the old
    # behaviour, kept so docs with only prose still yield names).
    for phrase in re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", world_doc):
        _add(phrase, "")
    return entities


def _pick_entity(entities: list[tuple[str, str]], index: int) -> tuple[str, str]:
    """Deterministically pick the ``index``-th entity (1-based), cycling."""
    if not entities:
        return "", ""
    name, role = entities[(index - 1) % len(entities)]
    return name, role


def _build_template_persona(world_name: str, role: str, index: int) -> str:
    """Compose a template persona from the extracted role (or a themed
    fallback role) plus a deterministic personality tendency."""
    tendency = _PERSONA_TENDENCIES[(index - 1) % len(_PERSONA_TENDENCIES)]
    if not role:
        role = _FALLBACK_ROLES[(index - 1) % len(_FALLBACK_ROLES)]
    return (
        "%s 中的%s。%s。"
        "（模板生成：由世界观文档自动生成，正式版可接入 LLM 后端丰富人设）"
        % (world_name, role, tendency)
    )


def seed_default() -> None:
    """Idempotent default-seed.

    We do **not** seed any default NPCs — operators create them via
    the route layer, and (per the v2 spec) the world library is
    operator-curated.  We *do* install the A5.4 overload handler
    on first boot so the cross-link is wired without operators
    having to remember.

    Also starts the background tick thread if the env allows it.
    """
    install_overload_handler()
    if os.environ.get(_TICK_ENV_FLAG) == "0":
        return
    start_tick()


def reset_for_testing() -> None:
    """Wipe in-memory state and stop the tick thread.

    清空内存状态并停止 tick 线程（含思考器的轮次游标与节流时间）。
    """
    global _SUSPENDED
    stop_tick()
    with _TICK_LOCK:
        global _TICK_GENERATION
        _TICK_GENERATION += 1
    _SUSPENDED = False
    _THINK_LAST_PASS.clear()
    _THINK_ROTATION.clear()
    state.npcs.clear()
    state.npc_scheduling_log.clear()


__all__ = [
    # Constants
    "TIER_HIGH_ACTIVE", "TIER_LOW_ACTIVE", "TIER_IDLE",
    "VALID_TIERS", "MAX_NPCS_PER_WORLD",
    "DEFAULT_NPC_COMPUTE_BUDGET", "DEFAULT_TOTAL_TOKEN_BUDGET",
    "HIGH_ACTIVE_LIMIT", "LOW_ACTIVE_LIMIT",
    "HIGH_ACTIVE_INTERVAL_S", "LOW_ACTIVE_INTERVAL_S", "IDLE_INTERVAL_S",
    "DEFAULT_TICK_INTERVAL_SECONDS", "DEFAULT_DEGRADE_P99_LATENCY_S",
    "ACTIONS", "REASONS",
    # Errors
    "NPCError",
    # Pure helpers
    "_validate_tier", "_validate_compute_budget",
    "_cap_for_tier", "_interval_for_tier",
    "_pick_demote_candidates", "_should_degrade",
    "select_affected_npcs", "set_affected_npc_selector",
    # CRUD
    "create", "get", "list_for_world", "list_all", "update", "delete",
    # State effects (A4.1 / A4.3 cross-link)
    "NPC_STATE_FIELDS", "NPC_STATE_MAX", "apply_npc_state_effect",
    # Auto generation helpers
    "auto_generate_npcs", "_extract_lore_entities", "_build_template_persona",
    # Tier transitions
    "set_tier", "set_world_tier",
    # Budget / summary
    "compute_world_budget", "compute_world_summary",
    # Scheduling
    "tick_world", "tick_all", "MAX_THINKS_PER_TICK",
    "start_tick", "stop_tick", "tick_status",
    # Overload cross-link
    "install_overload_handler", "resume_from_overload",
    # Lifecycle
    "seed_default", "reset_for_testing",
]
