"""Asynchronous memory writer (design §3.7).

The chat pipeline used to call :func:`xijian_api.stubs.memory.record_dialogue`
synchronously before returning the completion, so every reply paid the
embedding cost (and any disk latency) before the user saw a token.
This module turns that write into a queued job:

* One bounded :class:`queue.Queue` (``QUEUE_MAXSIZE``) drained by a single
  daemon worker thread — memory writes stay serial, which keeps the vector
  index and the DictDB bucket consistent without extra locking.
* ``enqueue()`` never blocks the caller.  When the queue is full the oldest
  lowest-importance job is dropped with a WARNING; a failing embed / persist
  is logged and the worker moves on to the next job.
* ``XIJIAN_MEMORY_WRITER=0`` (tests set this) makes ``enqueue()`` call
  :func:`memory.record_dialogue` inline — the pre-3.7 behaviour.
* The same worker owns the 24h auto-consolidation check
  (``XIJIAN_MEMORY_CONSOLIDATE`` / ``XIJIAN_MEMORY_CONSOLIDATE_SECONDS``) so
  the module never starts a second thread elsewhere.

设计 §3.7 的异步记忆写入：一个上限 1000 的有界队列 + 单个 daemon worker，
``enqueue()`` 不阻塞调用方；队列满时丢掉最旧的低重要性作业并记 WARNING；
嵌入 / 落盘失败只记日志不中断；``XIJIAN_MEMORY_WRITER=0`` 时退回同步调用。
24 小时自动整合检查也挂在这同一个 worker 上，不另起线程。
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
import uuid
from typing import Any

from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state as state_stub
from xijian_api.utils.time import now_ts

_LOGGER = logging.getLogger("xijian_api.memory_writer")

#: Environment switches — see the module docstring.
#: 环境开关 —— 见模块文档。
ENV_ENABLED = "XIJIAN_MEMORY_WRITER"
ENV_CONSOLIDATE = "XIJIAN_MEMORY_CONSOLIDATE"
ENV_CONSOLIDATE_SECONDS = "XIJIAN_MEMORY_CONSOLIDATE_SECONDS"

#: Queue capacity from design §3.7 (any more and the queue itself becomes
#: the memory pressure problem it is meant to absorb).
#: 设计 §3.7 规定的队列容量。
QUEUE_MAXSIZE = 1000

#: Default consolidation interval: once per character per 24 hours.
#: 默认整合间隔：每角色每 24 小时一次。
DEFAULT_CONSOLIDATE_SECONDS = 86400

#: How long the idle worker sleeps between consolidation checks.  Short
#: enough that a test can observe a 1s interval, long enough that the idle
#: loop is free.
#: 空闲 worker 的轮询间隔。
_IDLE_POLL_SECONDS = 1.0

_LOCK = threading.RLock()

#: The transport queue.  Created eagerly at import so ``status()`` can
#: report a size before the first ``enqueue`` (the worker is still started
#: lazily — importing this module must not spawn threads).
#: 传输队列；worker 仍是懒启动，导入本模块不起线程。
_QUEUE: queue.Queue = queue.Queue(maxsize=QUEUE_MAXSIZE)

_WORKER: threading.Thread | None = None

#: Epoch token — bumping it makes an old worker exit on its next wake-up
#: (used by :func:`reset_for_testing`; a daemon thread blocked on the old
#: queue would otherwise outlive the test that created it).
#: 世代令牌 —— 自增后旧 worker 在下次醒来时退出。
_WORKER_EPOCH = 0

#: dedup_key → job, limited to jobs that are still waiting in the queue.
#: The worker removes a job from here as soon as it starts processing it.
#: dedup_key → 作业，只含仍在排队中的作业；worker 取走即删。
_PENDING: dict[str, dict[str, Any]] = {}

#: Monotonic sequence so "oldest" is well defined even within one second.
#: 单调序号，让「最旧」在一秒内的多次入队也能定序。
_SEQ = 0

#: Jobs taken from the queue but not yet finished — ``flush()`` waits for
#: these too, otherwise it could return while an embed is still running.
#: 已出队但未完成的作业数 —— ``flush()`` 也要等它们。
_INFLIGHT = 0

_STATS: dict[str, int] = {
    "enqueued": 0,
    "processed": 0,
    "failed": 0,
    "dropped": 0,
    "deduped": 0,
    "sync_writes": 0,
}

_LAST_ERROR: str | None = None
_LAST_PROCESSED_AT: int | None = None
_LAST_DROPPED: dict[str, Any] | None = None

#: Monotonic time of the last consolidation sweep (process-local — a fresh
#: process treats every character as due, which is the correct reading of
#: "we don't know when it last ran").
#: 上一次整合扫描的时间（进程内；新进程把每个角色都视为到期）。
_CONSOLIDATE_LAST_CHECK: float | None = None

#: character_id → monotonic time of its last automatic consolidation.
#: 角色 → 上次自动整合时间。
_CONSOLIDATE_LAST_BY_CHARACTER: dict[str, float] = {}

#: Test hook: when ``False`` ``enqueue`` does not auto-start the worker so a
#: test can inspect / fill the queue deterministically.  Production code
#: never touches it.
#: 测试钩子：置 False 时入队不自动启动 worker，便于确定性地检查队列。
_AUTOSTART = True


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def _env_flag(name: str, *, default: bool) -> bool:
    """Read a boolean-ish env var (``0`` / ``false`` / ``no`` / ``off`` = off).

    读取布尔型环境变量；未设置时返回 ``default``。
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def writer_enabled() -> bool:
    """Return whether the asynchronous writer is enabled.

    返回异步写入是否启用（``XIJIAN_MEMORY_WRITER``，默认启用）。
    """
    return _env_flag(ENV_ENABLED, default=True)


def consolidation_enabled() -> bool:
    """Return whether the automatic consolidation check is enabled.

    返回自动整合检查是否启用（``XIJIAN_MEMORY_CONSOLIDATE``，默认启用）。
    """
    return _env_flag(ENV_CONSOLIDATE, default=True)


def consolidation_interval_seconds() -> int:
    """Return the per-character consolidation interval in seconds.

    返回每角色整合间隔（秒），非法值回落默认 86400。
    """
    raw = os.environ.get(ENV_CONSOLIDATE_SECONDS)
    if raw is None:
        return DEFAULT_CONSOLIDATE_SECONDS
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_CONSOLIDATE_SECONDS
    return max(0, value)


# ---------------------------------------------------------------------------
# Payload helpers
# ---------------------------------------------------------------------------


def _combined_text(payload: dict[str, Any]) -> str:
    """Concatenate the user / assistant text of a dialogue payload.

    拼接对话载荷里的用户文本与助手文本，用于计算去重键。
    """
    user_text = str(payload.get("user_text") or "")
    assistant_text = str(payload.get("assistant_text") or "")
    return f"{user_text}\n{assistant_text}"


def dedup_key(payload: dict[str, Any]) -> str:
    """Build the queue dedup key (``character_id`` + normalised content).

    计算入队去重键：``character_id`` + 规范化后的对话内容。
    """
    character_id = str(payload.get("character_id") or "")
    normalised = memory_stub.normalise_content(_combined_text(payload))
    return f"{character_id}\x00{normalised}"


def _score_for_queue(payload: dict[str, Any]) -> tuple[float, str]:
    """Return ``(importance, reason)`` for queue-drop ordering.

    返回作业的重要性与理由，供队列满时挑选被丢弃的作业。
    """
    explicit = payload.get("importance")
    if explicit is not None:
        try:
            return float(explicit), str(payload.get("importance_reason") or "explicit")
        except (TypeError, ValueError):
            pass
    return memory_stub.score_importance(payload)


def _write_payload(
    payload: dict[str, Any],
    *,
    importance: float | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Persist one dialogue payload through :func:`memory.record_dialogue`.

    通过 ``memory.record_dialogue`` 落一条对话记忆。
    """
    return memory_stub.record_dialogue(
        str(payload.get("character_id") or ""),
        str(payload.get("user_text") or ""),
        str(payload.get("assistant_text") or ""),
        source_ref_id=payload.get("source_ref_id"),
        importance=importance if importance is not None else payload.get("importance"),
        tags=payload.get("tags"),
        citation_blocked=bool(payload.get("citation_blocked")),
        importance_reason=reason,
    )


# ---------------------------------------------------------------------------
# Queue / worker
# ---------------------------------------------------------------------------


def _ensure_worker() -> None:
    """Start the daemon worker once (no-op afterwards).

    启动单个 daemon worker（幂等）。
    """
    global _WORKER
    if not _AUTOSTART:
        return
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        epoch = _WORKER_EPOCH
        worker = threading.Thread(
            target=_worker_loop,
            args=(_QUEUE, epoch),
            name="xijian-memory-writer",
            daemon=True,
        )
        _WORKER = worker
        worker.start()


def _worker_loop(transport: queue.Queue, epoch: int) -> None:
    """Drain the queue serially; owns the consolidation check too.

    串行消费队列；自动整合检查也在这里跑。
    """
    global _INFLIGHT, _LAST_ERROR, _LAST_PROCESSED_AT
    while True:
        if epoch != _WORKER_EPOCH:
            # A newer generation replaced this queue — retire quietly.
            # 已换代，安静退出。
            return
        try:
            job = transport.get(timeout=_IDLE_POLL_SECONDS)
        except queue.Empty:
            _maybe_consolidate()
            continue
        with _LOCK:
            _PENDING.pop(job["dedup_key"], None)
            _INFLIGHT += 1
        try:
            _write_payload(
                job["payload"],
                importance=job["importance"],
                reason=job["reason"],
            )
            with _LOCK:
                _STATS["processed"] += 1
                _LAST_PROCESSED_AT = now_ts()
        except Exception as exc:  # noqa: BLE001 — one bad job must not kill the worker
            with _LOCK:
                _STATS["failed"] += 1
                _LAST_ERROR = f"{type(exc).__name__}: {exc}"
            _LOGGER.exception(
                "memory writer job %s failed (character=%s)",
                job["job_id"],
                job["payload"].get("character_id"),
            )
        finally:
            with _LOCK:
                _INFLIGHT = max(0, _INFLIGHT - 1)
            transport.task_done()
        _maybe_consolidate()


def _pick_drop_victim_locked() -> dict[str, Any] | None:
    """Return the oldest queued job with the lowest importance.

    返回排队作业里重要性最低、同重要性时最旧的那一条。
    """
    if not _PENDING:
        return None
    return min(
        _PENDING.values(),
        key=lambda job: (job["importance"], job["seq"]),
    )


def _remove_from_queue_locked(transport: queue.Queue, victim: dict[str, Any]) -> None:
    """Remove ``victim`` from the queue, keeping unfinished-task accounting sane.

    从队列里移除指定作业；每个出队项都配一次 ``task_done``，保持计数平衡。
    """
    survivors: list[dict[str, Any]] = []
    while True:
        try:
            item = transport.get_nowait()
        except queue.Empty:
            break
        transport.task_done()
        if item["job_id"] != victim["job_id"]:
            survivors.append(item)
    for item in survivors:
        transport.put_nowait(item)


def enqueue(payload: dict[str, Any]) -> str:
    """Queue one dialogue memory write; returns the job id.

    Never blocks the caller and never raises: when the writer is disabled the
    call falls through to the synchronous :func:`memory.record_dialogue`
    (pre-3.7 behaviour used by tests), when the queue is full the lowest-value
    job is dropped with a WARNING.

    入队一条对话记忆并返回作业 id。不阻塞调用方、不抛异常：开关关闭时同步
    落盘（测试与旧行为），队列满时丢最低价值作业并记 WARNING。
    """
    global _SEQ
    payload = dict(payload or {})
    job_id = f"mw_{uuid.uuid4().hex[:12]}"

    if not writer_enabled():
        with _LOCK:
            _STATS["sync_writes"] += 1
        _write_payload(payload)
        return job_id

    importance, reason = _score_for_queue(payload)
    key = dedup_key(payload)

    with _LOCK:
        existing = _PENDING.get(key)
        if existing is not None:
            _STATS["deduped"] += 1
            return str(existing["job_id"])

        _SEQ += 1
        job = {
            "job_id": job_id,
            "dedup_key": key,
            "payload": payload,
            "importance": importance,
            "reason": reason,
            "seq": _SEQ,
            "enqueued_at": now_ts(),
        }
        transport = _QUEUE
        try:
            transport.put_nowait(job)
        except queue.Full:
            victim = _pick_drop_victim_locked()
            if victim is not None and victim["importance"] <= importance:
                _remove_from_queue_locked(transport, victim)
                _PENDING.pop(victim["dedup_key"], None)
                _STATS["dropped"] += 1
                _mark_dropped(victim, reason="queue_full")
                transport.put_nowait(job)
            else:
                # The incoming job is worth less than everything queued.
                # 新作业比队列里所有作业都不值钱，直接丢它。
                _STATS["dropped"] += 1
                _mark_dropped(job, reason="queue_full")
                return job_id
        _PENDING[key] = job
        _STATS["enqueued"] += 1

    _ensure_worker()
    return job_id


def _mark_dropped(job: dict[str, Any], *, reason: str) -> None:
    """Record and log a dropped job (visible through ``status()``).

    记录被丢弃的作业并写 WARNING 日志（``status()`` 可查）。
    """
    global _LAST_DROPPED
    _LAST_DROPPED = {
        "job_id": job["job_id"],
        "importance": job["importance"],
        "reason": reason,
        "at": now_ts(),
    }
    _LOGGER.warning(
        "memory writer queue full: dropped job %s (importance=%.2f, %s)",
        job["job_id"],
        job["importance"],
        reason,
    )


def flush(timeout: float = 5.0) -> bool:
    """Wait until the queue is empty and no job is in flight.

    等待队列清空且没有在处理的作业；返回是否在超时前完成。
    """
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        transport = _QUEUE
        with _LOCK:
            drained = transport.empty() and not _PENDING and _INFLIGHT == 0
        if drained:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def status() -> dict[str, Any]:
    """Return a snapshot of the writer state for ops / the WebUI.

    返回写入器状态快照，供运维与 WebUI 展示。
    """
    transport = _QUEUE
    with _LOCK:
        return {
            "enabled": writer_enabled(),
            "queue_maxsize": QUEUE_MAXSIZE,
            "queue_size": transport.qsize(),
            "pending": len(_PENDING),
            "inflight": _INFLIGHT,
            "worker_alive": bool(_WORKER is not None and _WORKER.is_alive()),
            "counters": dict(_STATS),
            "last_error": _LAST_ERROR,
            "last_processed_at": _LAST_PROCESSED_AT,
            "last_dropped": dict(_LAST_DROPPED) if _LAST_DROPPED else None,
            "consolidate": {
                "enabled": consolidation_enabled(),
                "interval_seconds": consolidation_interval_seconds(),
                "last_check_at": _CONSOLIDATE_LAST_CHECK,
                "characters": dict(_CONSOLIDATE_LAST_BY_CHARACTER),
            },
        }


# ---------------------------------------------------------------------------
# Automatic consolidation (design §3.8 — owned by this worker)
# ---------------------------------------------------------------------------


def _memory_characters() -> list[str]:
    """Return every character that currently owns at least one live entry.

    返回当前拥有存活记忆条目的角色 id 列表。
    """
    characters: set[str] = set()
    for entry in state_stub.memory.values():
        if entry.get("deleted_at"):
            continue
        character_id = entry.get("character_id")
        if character_id:
            characters.add(str(character_id))
    return sorted(characters)


def check_consolidation(
    *,
    force: bool = False,
    now_mono: float | None = None,
) -> list[str]:
    """Run the due automatic consolidation sweep; returns consolidated characters.

    ``force`` bypasses both the global interval and the per-character
    interval (tests use it).  Each character is skipped when its
    ``character_memory_config.auto_consolidate`` is 0.  A failing
    consolidation is logged and does not stop the sweep.

    执行到期的自动整合扫描，返回本轮整合过的角色。``force`` 跳过时间判断；
    ``auto_consolidate=0`` 的角色跳过；单个失败只记日志不中断本轮。
    """
    if not force and not consolidation_enabled():
        return []

    clock = time.monotonic() if now_mono is None else float(now_mono)
    interval = consolidation_interval_seconds()

    global _CONSOLIDATE_LAST_CHECK
    with _LOCK:
        last_check = _CONSOLIDATE_LAST_CHECK
        if (
            not force
            and last_check is not None
            and interval > 0
            and clock - last_check < interval
        ):
            return []
        _CONSOLIDATE_LAST_CHECK = clock

    from xijian_api.stubs import memory_config as memory_config_stub

    consolidated: list[str] = []
    for character_id in _memory_characters():
        cfg = memory_config_stub.get(character_id)
        if not int(cfg.get("auto_consolidate", 1) or 0):
            continue
        with _LOCK:
            last_for_character = _CONSOLIDATE_LAST_BY_CHARACTER.get(character_id)
            if (
                not force
                and last_for_character is not None
                and interval > 0
                and clock - last_for_character < interval
            ):
                continue
        try:
            stats = memory_stub.consolidate(character_id)
        except Exception:  # noqa: BLE001 — one character must not stop the sweep
            _LOGGER.exception("automatic consolidation failed for %s", character_id)
            continue
        with _LOCK:
            _CONSOLIDATE_LAST_BY_CHARACTER[character_id] = clock
        consolidated.append(character_id)
        _LOGGER.info(
            "automatic consolidation for %s: scanned=%s merged=%s promoted=%s archived=%s",
            character_id,
            stats.get("scanned"),
            stats.get("merged"),
            stats.get("promoted"),
            stats.get("archived"),
        )
    return consolidated


def _maybe_consolidate() -> None:
    """Best-effort consolidation check from the worker loop.

    worker 循环里的整合检查；任何异常都不能让 worker 退出。
    """
    try:
        check_consolidation()
    except Exception:  # noqa: BLE001 — the writer must keep draining
        _LOGGER.exception("automatic consolidation check failed")


# ---------------------------------------------------------------------------
# Test support
# ---------------------------------------------------------------------------


def reset_for_testing() -> None:
    """Drop queued jobs and retire the current worker (tests only).

    清空队列并退役当前 worker（仅测试用）。
    """
    global _WORKER, _WORKER_EPOCH, _INFLIGHT, _SEQ, _LAST_ERROR
    global _LAST_PROCESSED_AT, _LAST_DROPPED, _CONSOLIDATE_LAST_CHECK, _AUTOSTART
    global _QUEUE

    flush(1.0)
    with _LOCK:
        _WORKER_EPOCH += 1
        _WORKER = None
        _QUEUE = queue.Queue(maxsize=QUEUE_MAXSIZE)
        _PENDING.clear()
        _INFLIGHT = 0
        _SEQ = 0
        for key in _STATS:
            _STATS[key] = 0
        _LAST_ERROR = None
        _LAST_PROCESSED_AT = None
        _LAST_DROPPED = None
        _CONSOLIDATE_LAST_CHECK = None
        _CONSOLIDATE_LAST_BY_CHARACTER.clear()
    _AUTOSTART = True


__all__ = [
    "ENV_ENABLED",
    "ENV_CONSOLIDATE",
    "ENV_CONSOLIDATE_SECONDS",
    "QUEUE_MAXSIZE",
    "DEFAULT_CONSOLIDATE_SECONDS",
    "writer_enabled",
    "consolidation_enabled",
    "consolidation_interval_seconds",
    "dedup_key",
    "enqueue",
    "flush",
    "status",
    "check_consolidation",
    "reset_for_testing",
]
