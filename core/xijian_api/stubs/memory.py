"""Stub memory service — entries CRUD + decay + recall_search + async ops.

This module backs ``/v1/xijian/memory/*`` and is also the data source for
the forced recall pipeline described in the A1.2 spec of
``docs/Dev. Function List功能清单v2.md``.

Data model (per A1.2 §技术视角)
--------------------------------

Each entry carries:

* ``type``: ``"long"`` or ``"short"``
* ``importance``: 0.0–1.0 (REAL in SQL)
* ``decay_score``: 0.0–1.0, dynamic for ``short`` entries
* ``access_count`` / ``last_access_at``: bumped on every successful recall
* ``source``: ``dialogue`` / ``manual`` / ``world_event`` / ``derived``
* ``visibility``: ``"private"`` / ``"shared"`` / ``"user"`` — 可见性三档
  (设计 §3.4)，缺省 ``shared``；``private`` 只在该角色自己的读取路径里可见
* ``deleted_at``: soft-delete marker.  Entries carrying it are hidden from
  every read path except ``list_all(include_deleted=True)``, and
  :func:`purge_expired_deletions` removes them once the 7-day undo window
  (:data:`SOFT_DELETE_RETENTION_SECONDS`) has elapsed.
* ``source_ref_id``: optional link back to the originating conversation /
  event
* ``tags``: JSON array
* ``embedding``: ``list[float]`` — dense vector of ``content``, written
  at create/update time when an embedding backend is available (see
  :func:`_try_embed`); ``None`` when the backend is unavailable
  (keyword-only fallback, never blocks memory writes)
* ``embedding_model``: ``str | None`` — model tag that produced the
  embedding (from the backend envelope's ``model`` field)

Backward compatibility
----------------------

The old ``attributes`` field (``{importance: "high", decay: "slow", ...}``)
is still accepted on :func:`create` and surfaces in :func:`get` / :func:`list_all`
records so the route layer keeps working.  New code should rely on the
typed fields above.

Seeding
-------

:func:`seed_default` populates three demo entries (long-term identity,
short-term preference, short-term fact containing the keyword "冰淇淋"
so search tests have something to find).  Reset hooks in
:func:`xijian_api.stubs.state.reset_for_testing` re-run this on every
test boundary.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from typing import Any

from xijian_api.stubs import state
from xijian_api.utils.ids import gen_memory_id
from xijian_api.utils.time import now_ts


_LOGGER = logging.getLogger("xijian_api.memory")


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------


#: Default character id used when seeded entries don't belong to a
#: specific character.  Matches the convention used by other stubs
#: (e.g. ``char_yuki`` is the canonical demo character).
_DEFAULT_CHARACTER = "char_yuki"

#: 间隔效应：每多回忆一次，遗忘速度就慢一点。人类记忆里被反复取回的东西
#: 忘得比只见过一次的慢，这里用稳定度乘数近似
#: （有效衰减率 = rate / (1 + 0.5 × access_count)）。
DEFAULT_SPACING_FACTOR = 0.5

#: 每次成功回忆给强度回补多少。刻意小：一次回忆不该让记忆立刻满血。
DEFAULT_RECALL_BOOST = 0.15

#: 整合（睡眠期整理）时，强度低于这个值且不重要就归档。
DEFAULT_ARCHIVE_FLOOR = 0.05

#: Per-character default for ``short_term_decay_rate`` (per spec: 0.05/hour).
DEFAULT_SHORT_TERM_DECAY_RATE = 0.05

#: Per-character default for ``short_term_importance_min`` (per spec: 0.3).
DEFAULT_SHORT_TERM_IMPORTANCE_MIN = 0.3

#: Per-character default for ``long_term_importance_min`` (per spec: 0.6).
DEFAULT_LONG_TERM_IMPORTANCE_MIN = 0.6

#: 软删除条目的保留时长（秒）。用户删除后条目只写 ``deleted_at``，在回收站里
#: 保留 7 天可恢复，之后由清理作业永久移除。
#: How long a soft-deleted entry survives its 7-day undo window.
SOFT_DELETE_RETENTION_SECONDS = 7 * 24 * 3600

#: 清理作业的最小扫描间隔（秒）。挂在 ``create`` / ``record_dialogue`` /
#: ``list_all`` 的入口上顺带跑，不新起线程。
#: Minimum interval between opportunistic cleanup passes, in seconds.
_PURGE_MIN_INTERVAL_SECONDS = 60

#: 可见性三档（设计 §3.4）：``private`` 仅角色自己可见、``shared`` 同世界角色
#: 可见、``user`` 面向用户的事件记忆。
#: Visibility tiers — private (character only), shared, user-facing events.
VISIBILITY_VALUES = ("private", "shared", "user")

#: 缺省可见性。老条目没有这个键，按它处理，行为与 v2 之前一致。
#: Default visibility; legacy records without the key behave as ``shared``.
DEFAULT_VISIBILITY = "shared"


class MemoryValidationError(ValueError):
    """Invalid memory payload — carries a stable code / param for the route layer.

    记忆负载校验失败。携带稳定的 ``code`` / ``param``，路由层据此转成
    ``ApiError``，错误码对客户端保持稳定。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_memory",
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param


# ---------------------------------------------------------------------------
# Helpers — coercion from old payload shapes
# ---------------------------------------------------------------------------


def _coerce_visibility(raw: Any) -> str:
    """Normalise ``visibility`` to one of ``private`` / ``shared`` / ``user``.

    将 ``visibility`` 归一为三档之一。缺省、``None`` 或空串落到
    :data:`DEFAULT_VISIBILITY`（``shared``，与老条目行为一致）；其它取值抛
    :class:`MemoryValidationError`，由路由转成 400。

    不接受任意字符串：可见性决定一条记忆会不会被别的角色看到，静默兜底等于
    把写错的可见性悄悄放宽成 shared。
    """
    if raw is None:
        return DEFAULT_VISIBILITY
    if isinstance(raw, str):
        key = raw.strip().lower()
        if not key:
            return DEFAULT_VISIBILITY
        if key in VISIBILITY_VALUES:
            return key
    raise MemoryValidationError(
        "`visibility` must be one of: private / shared / user",
        code="invalid_visibility",
        param="visibility",
    )


def _coerce_importance(raw: Any, *, default: float = 0.5) -> float:
    """Best-effort coerce an importance value into ``[0.0, 1.0]``.

    Accepts the legacy string form (``"high"`` / ``"normal"`` / ``"low"``)
    as well as floats / ints.  Out-of-range numbers are clamped.
    """
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return max(0.0, min(1.0, float(raw)))
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in {"high", "h"}:
            return 0.9
        if key in {"normal", "n", "medium", "med", "default"}:
            return 0.5
        if key in {"low", "l"}:
            return 0.2
        try:
            return max(0.0, min(1.0, float(raw)))
        except ValueError:
            return default
    return default


def _coerce_decay_score(raw: Any, *, default: float = 1.0) -> float:
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return max(0.0, min(1.0, float(raw)))
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in {"fast"}:
            return 0.3
        if key in {"slow"}:
            return 0.95
        if key in {"normal", "default"}:
            return 0.7
        try:
            return max(0.0, min(1.0, float(raw)))
        except ValueError:
            return default
    return default


def _normalise_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(t) for t in raw if t]
    if isinstance(raw, str):
        # Allow comma-separated strings.
        return [t.strip() for t in raw.split(",") if t.strip()]
    return [str(raw)]


# ---------------------------------------------------------------------------
# Record creation
# ---------------------------------------------------------------------------


def _try_embed(content: Any) -> tuple[list[float] | None, str | None]:
    """Best-effort embedding of ``content``; never raises.

    Returns ``(embedding, embedding_model)``.  When no embedding
    backend is available (or the call fails for any reason) both are
    ``None`` so memory writes degrade gracefully to keyword-only
    search — a vectorization failure must never block a memory write.
    """
    if not content or not isinstance(content, str):
        return None, None
    try:
        from xijian_api.stubs import embedding as embedding_stub
        payload = embedding_stub.embed([content])
        data = payload.get("data") or []
        if not data:
            return None, None
        vector = data[0].get("embedding")
        if not isinstance(vector, list) or not vector:
            return None, None
        return [float(v) for v in vector], payload.get("model")
    except Exception:  # noqa: BLE001 — embedding must never block memory writes
        return None, None


def _new_entry(payload: dict) -> dict:
    """Build a fully-typed memory record from a payload.

    The legacy ``attributes`` block (string ``importance`` / ``decay``)
    is preserved on the record for callers that still read it; new
    readers should prefer the typed fields.

    Embedding: when the payload carries a precomputed ``embedding``
    (list[float]) it is stored as-is; otherwise we attempt to embed
    the content via the configured embedding backend (best-effort —
    degrades to ``None`` when no backend is available).
    """
    legacy_attributes = (payload.get("attributes") or {}).copy()
    importance = payload.get("importance")
    if importance is None:
        importance = legacy_attributes.get("importance")
    importance_f = _coerce_importance(importance)

    decay = payload.get("decay_score")
    if decay is None:
        decay = legacy_attributes.get("decay")
    decay_f = _coerce_decay_score(decay)

    entry_type = payload.get("type")
    if entry_type not in {"long", "short"}:
        # Infer from importance: high importance → long, else short.
        entry_type = "long" if importance_f >= DEFAULT_LONG_TERM_IMPORTANCE_MIN else "short"

    source = payload.get("source") or legacy_attributes.get("category") or "manual"
    visibility = _coerce_visibility(payload.get("visibility"))

    record = {
        "id": gen_memory_id(),
        "object": "memory.entry",
        "character_id": payload.get("character_id"),
        "visibility": visibility,
        "type": entry_type,
        "content": payload.get("content", ""),
        "importance": importance_f,
        "source": source,
        "source_ref_id": payload.get("source_ref_id"),
        "tags": _normalise_tags(payload.get("tags")),
        "access_count": int(payload.get("access_count", 0) or 0),
        "last_access_at": payload.get("last_access_at"),
        "decay_score": decay_f,
        "created_at": now_ts(),
        "updated_at": now_ts(),
        "deleted_at": None,
        "embedding": None,
        "embedding_model": None,
        # Legacy compatibility — keep the old shape available so the
        # existing route layer (and any callers reading ``attributes``)
        # keep working without forcing an immediate migration.
        "attributes": legacy_attributes or {
            "importance": (
                "high" if importance_f >= 0.7
                else "low" if importance_f <= 0.3
                else "normal"
            ),
            "decay": (
                "slow" if decay_f >= 0.9
                else "fast" if decay_f <= 0.4
                else "normal"
            ),
            "category": source,
        },
    }
    embedding = payload.get("embedding")
    embedding_model = payload.get("embedding_model")
    if not isinstance(embedding, list) or not embedding:
        # No precomputed vector → try the embedding backend (best-effort).
        embedding, embedding_model = _try_embed(record["content"])
    record["embedding"] = embedding
    record["embedding_model"] = embedding_model
    return record


# ---------------------------------------------------------------------------
# Soft-delete cleanup (设计 §3.8)
# ---------------------------------------------------------------------------

#: 模块级清理节流状态。用 ``time.monotonic()`` 计时，系统时钟回拨不会让清理
#: 停摆；``None`` 表示本次进程还没扫过。
#: Throttle state for the opportunistic cleanup pass.
_purge_lock = threading.Lock()
_last_purge_at: float | None = None


def purge_expired_deletions(now: int | None = None) -> int:
    """Permanently remove entries whose soft-delete window has elapsed.

    永久移除软删除保留期已过的条目，返回删除条数。

    ``deleted_at`` 早于 ``now - SOFT_DELETE_RETENTION_SECONDS`` 的条目被移出
    存储；时间戳正好落在边界上的保留（用 ``<`` 而不是 ``<=``，7 天整仍可恢复）。
    非数字的坏 ``deleted_at`` 跳过并留给人工处理，一条坏数据不该让整轮清理作废。

    未删除的条目完全不碰：这条路径只处理 ``deleted_at`` 非空的记录。
    """
    ts = int(now if now is not None else now_ts())
    cutoff = ts - SOFT_DELETE_RETENTION_SECONDS
    expired: list[str] = []
    for key, entry in list(state.memory.items()):
        deleted_at = entry.get("deleted_at")
        if not deleted_at:
            continue
        try:
            deleted_ts = int(deleted_at)
        except (TypeError, ValueError):
            _LOGGER.warning(
                "memory entry %s has a non-numeric deleted_at %r; skipping purge",
                key,
                deleted_at,
            )
            continue
        if deleted_ts < cutoff:
            expired.append(key)
    for key in expired:
        state.memory.pop(key, None)
    if expired:
        _LOGGER.info(
            "purged %d soft-deleted memory entries (retention %ds)",
            len(expired),
            SOFT_DELETE_RETENTION_SECONDS,
        )
    return len(expired)


def _maybe_purge(now: int | None = None) -> int:
    """Run :func:`purge_expired_deletions` at most once every 60 seconds.

    以 60 秒为最小间隔顺带跑一次清理，返回本轮删除的条数。

    之所以节流而不是每次都扫：清理挂在 ``create`` / ``record_dialogue`` /
    ``list_all`` 的入口上，全量扫描跟着每次读写跑会把延迟摊到每个请求上。
    不新起线程 —— 后台线程的生命周期没人管，测试里还会在断言之后偷偷改状态。
    """
    global _last_purge_at
    clock = time.monotonic()
    with _purge_lock:
        if (
            _last_purge_at is not None
            and clock - _last_purge_at < _PURGE_MIN_INTERVAL_SECONDS
        ):
            return 0
        _last_purge_at = clock
    return purge_expired_deletions(now=now)


# ---------------------------------------------------------------------------
# Public CRUD
# ---------------------------------------------------------------------------


def create(payload: dict) -> dict:
    """Create a memory entry and return the stored record.

    创建一条记忆条目并返回落库后的记录。

    入口顺带跑一次清理（节流到 60 秒一次），这样长期在线的进程不需要额外的
    调度器也能把过期软删条目收掉。``visibility`` 非法时抛
    :class:`MemoryValidationError`，不落任何数据。
    """
    _maybe_purge()
    record = _new_entry(payload)
    state.memory[record["id"]] = record
    _notify_modified(record.get("character_id"))
    return record


def _notify_modified(character_id: str | None) -> None:
    """A1.1 auto-backup hook: count memory mutations per character.

    Crossing the 50-edit threshold triggers an automatic backup
    (spec §自动备份策略).  Lazy import keeps the module graph acyclic.
    """
    if not character_id:
        return
    try:
        from xijian_api.stubs import manual_backups as mb_stub
        mb_stub.notify_memory_modified(character_id)
    except Exception:  # noqa: BLE001 — backup trigger must never break CRUD
        pass


def list_all(
    *,
    character_id: str | None = None,
    tags: list[str] | None = None,
    importance: str | None = None,
    type: str | None = None,  # noqa: A002 — match SQL column name
    include_deleted: bool = False,
    include_private: bool = False,
) -> list[dict]:
    """List memory entries, hiding soft-deleted and foreign-private records.

    列出记忆条目；默认隐藏软删除的条目与不属于该角色的可见性为 ``private``
    的条目。

    Parameters
    ----------
    include_deleted:
        ``True`` 时把 ``deleted_at`` 非空的条目也返回（回收站视图）。默认
        ``False`` —— 软删除的条目不该出现在任何普通列表里。
    include_private:
        ``True`` 时不做可见性过滤。默认 ``False``，此时 ``visibility ==
        "private"`` 的条目只在 ``character_id`` 明确匹配时出现：private 的
        语义是「仅角色自己」，旁人或全局列表不该看到。

    入口顺带跑一次清理（节流到 60 秒一次），过期的软删条目在这里被真正收掉。
    """
    _maybe_purge()
    items = list(state.memory.values())
    if not include_deleted:
        items = [it for it in items if not it.get("deleted_at")]
    if not include_private:
        items = [
            it
            for it in items
            if it.get("visibility") != "private"
            or (character_id is not None and it.get("character_id") == character_id)
        ]
    if character_id:
        items = [it for it in items if it.get("character_id") == character_id]
    if tags:
        items = [it for it in items if any(t in (it.get("tags") or []) for t in tags)]
    if importance:
        items = [
            it
            for it in items
            if (it.get("attributes") or {}).get("importance") == importance
        ]
    if type:
        items = [it for it in items if it.get("type") == type]
    return items


def get(entry_id: str) -> dict | None:
    return state.memory.get(entry_id)


def update(entry_id: str, patch: dict) -> dict | None:
    record = state.memory.get(entry_id)
    if record is None:
        return None
    if "content" in patch:
        record["content"] = patch["content"]
        # Content changed → re-embed so the stored vector stays
        # consistent with the text (best-effort; degrades to None).
        embedding, embedding_model = _try_embed(record["content"])
        record["embedding"] = embedding
        record["embedding_model"] = embedding_model
    if "embedding" in patch:
        record["embedding"] = (
            patch["embedding"] if isinstance(patch["embedding"], list) else None
        )
    if "embedding_model" in patch:
        record["embedding_model"] = patch["embedding_model"]
    if "tags" in patch:
        record["tags"] = _normalise_tags(patch["tags"])
    if "attributes" in patch:
        record["attributes"] = {**(record.get("attributes") or {}), **patch["attributes"]}
    # Allow the new typed fields to be patched directly.
    if "importance" in patch:
        record["importance"] = _coerce_importance(patch["importance"])
    if "decay_score" in patch:
        record["decay_score"] = _coerce_decay_score(patch["decay_score"])
    if "type" in patch and patch["type"] in {"long", "short"}:
        record["type"] = patch["type"]
    if "visibility" in patch:
        record["visibility"] = _coerce_visibility(patch["visibility"])
    record["updated_at"] = now_ts()
    # DictDB 的读返回缓存里同一个 dict，但只有 __setitem__ 会写进 SQLite；
    # 显式写回，PATCH 的结果在进程重启后仍然在。
    state.memory[entry_id] = record
    _notify_modified(record.get("character_id"))
    return record


def delete(entry_id: str) -> bool:
    """Soft-delete a memory entry by setting ``deleted_at``.

    通过写入 ``deleted_at`` 软删除一条记忆，返回条目是否存在。

    Returns ``True`` if the entry existed and was marked as deleted,
    ``False`` if it was not found.  Soft-deleted entries are retained
    in the store for :data:`SOFT_DELETE_RETENTION_SECONDS` (7 days)
    before :func:`purge_expired_deletions` removes them permanently,
    so the recycle bin can still restore them inside the undo window.

    Hard ``pop`` is avoided so that A1.1 backup/restore can still
    reference soft-deleted entries during the 7-day undo window.

    这里刻意不做 ``pop``：7 天撤销窗口内 A1.1 的备份/恢复还要能引用这些条目。
    软删除的条目从此不再进入任何普通读取路径（``list_all`` / ``search`` /
    ``recall_search`` / ``load_context`` / ``consolidate``），只有显式的
    ``include_deleted=True`` 能看到。
    """
    record = state.memory.get(entry_id)
    if record is None:
        return False
    record["deleted_at"] = now_ts()
    record["updated_at"] = now_ts()
    # 写回落盘：DictDB 的缓存 dict 改了不等于 SQLite 里有。
    state.memory[entry_id] = record
    _notify_modified(record.get("character_id"))
    return True


def search(
    *,
    query: str,
    character_id: str | None = None,
    top_k: int = 5,
    min_score: float = 0.0,
) -> list[dict]:
    """Legacy keyword search — kept for route-level ``POST /memory/search``.

    New callers should prefer :func:`recall_search`, which applies the
    importance / decay ranking defined in the A1.2 spec.

    旧关键词搜索，按匹配分排序。软删除（``deleted_at`` 非空）与已归档的条目
    一律跳过；可见性过滤不在这里做（这个入口按 ``character_id`` 收窄，调用方
    自己决定是谁在搜），``recall_search`` / ``load_context`` 才做 private 过滤。
    """
    q = (query or "").lower()
    items = list(state.memory.values())
    if character_id:
        items = [it for it in items if it.get("character_id") == character_id]

    hits: list[dict] = []
    for it in items:
        if it.get("archived") or it.get("deleted_at"):
            continue
        content = (it.get("content") or "").lower()
        if not content:
            continue
        score = 0.95 if q and q in content else 0.6 + random.random() * 0.25
        if score < min_score:
            continue
        hits.append({"entry": it, "score": round(score, 3)})

    hits.sort(key=lambda h: h["score"], reverse=True)
    return hits[: max(1, top_k)]


# ---------------------------------------------------------------------------
# Decay algorithm (A1.2 §技术视角 → 遗忘算法)
# ---------------------------------------------------------------------------


def reinforce(
    entry: dict,
    *,
    now: int | None = None,
    rate: float = DEFAULT_SHORT_TERM_DECAY_RATE,
    boost: float = DEFAULT_RECALL_BOOST,
) -> dict:
    """回忆一次：先结算到此刻的强度，再回补一点，然后把「上次想起」拨到现在。

    这就是间隔效应的另一半：取回既让记忆变强（``boost``），又让后续遗忘变慢
    （``access_count`` 抬高稳定度）。长期记忆不衰减，只补访问计数。

    顺序不能反：先算强度再改时钟，否则 Δt 归零，回补就成了重置。
    """
    if now is None:
        now = now_ts()
    entry["access_count"] = int(entry.get("access_count", 0) or 0) + 1
    if (entry.get("type") or "short") != "long":
        live = compute_decay_score(entry, now=now, rate=rate)
        entry["decay_score"] = max(0.0, min(1.0, live + boost))
    entry["last_access_at"] = now
    if should_promote_to_long(entry):
        promote_to_long(entry["id"])
    return entry


def compute_decay_score(
    entry: dict,
    *,
    now: int | None = None,
    rate: float = DEFAULT_SHORT_TERM_DECAY_RATE,
) -> float:
    """Return ``decay_score(t) = decay_score(t₀) × exp(-rate × Δh)``.

    ``t₀`` is the more recent of ``last_access_at`` and ``created_at``.
    ``Δh`` is the number of hours between ``t₀`` and ``now`` (clamped to
    non-negative).  Long-term entries are not subject to decay — their
    score stays at 1.0 — matching the spec's "长期记忆永不衰减".
    """
    if (entry.get("type") or "short") == "long":
        return 1.0
    if now is None:
        now = now_ts()
    t0 = entry.get("last_access_at") or entry.get("created_at") or now
    delta_h = max(0.0, (now - t0) / 3600.0)
    base = float(entry.get("decay_score", 1.0) or 1.0)
    # 间隔效应：回忆次数越多，遗忘越慢（同一段时间里衰减得更少）。
    access_count = max(0, int(entry.get("access_count", 0) or 0))
    stability = 1.0 + DEFAULT_SPACING_FACTOR * access_count
    return base * math.exp(-(rate / stability) * delta_h)


def should_promote_to_long(
    entry: dict,
    *,
    threshold: float = DEFAULT_SHORT_TERM_IMPORTANCE_MIN,
    importance_min: float = 0.5,
) -> bool:
    """Per spec: a short-term entry whose decay score drops below the
    threshold AND has fewer than 2 accesses AND importance ≥ 0.5 is a
    long-term promotion candidate."""
    if (entry.get("type") or "short") != "short":
        return False
    if float(entry.get("access_count", 0) or 0) >= 2:
        return False
    if float(entry.get("importance", 0.0) or 0.0) < importance_min:
        return False
    score = float(entry.get("decay_score", 1.0) or 1.0)
    return score < threshold


def promote_to_long(entry_id: str) -> dict | None:
    """Promote an entry to ``type="long"`` and reset its decay_score."""
    record = state.memory.get(entry_id)
    if record is None:
        return None
    record["type"] = "long"
    record["decay_score"] = 1.0
    record["updated_at"] = now_ts()
    return record


# ---------------------------------------------------------------------------
# Recall search (A1.2 §强制调用规则)
# ---------------------------------------------------------------------------


#: Semantic scores below this cosine threshold don't count as a match.
#: Guards against unrelated entries (whose cosine against the query is
#: small-but-positive) flooding the recall result set.
_SEMANTIC_MATCH_FLOOR = 0.2


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length vectors, clamped to [-1, 1].

    Zero-length / ragged inputs yield 0.0 (never raises)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na**0.5 * nb**0.5)))


def _text_match_score(query: str, entry: dict) -> float:
    q = (query or "").lower().strip()
    if not q:
        return 0.0
    content = (entry.get("content") or "").lower()
    tags = " ".join(entry.get("tags") or []).lower()
    haystack = f"{content}\n{tags}"
    if q in haystack:
        return 1.0
    q_words = {w for w in q.split() if w}
    if not q_words:
        return 0.0
    c_words = set(haystack.split())
    overlap = len(q_words & c_words)
    if not overlap:
        return 0.0
    return min(1.0, overlap / len(q_words))


def _recency_bonus(entry: dict, *, now: int | None = None) -> float:
    """Light recency weighting so very recent entries rank slightly higher.

    The bonus is at most +0.1 and decays linearly over 30 days.  Long
    memory doesn't get it (it never decays anyway).
    """
    if (entry.get("type") or "short") == "long":
        return 0.0
    if now is None:
        now = now_ts()
    ts = entry.get("created_at") or now
    age_days = max(0.0, (now - ts) / 86400.0)
    if age_days >= 30:
        return 0.0
    return 0.1 * (1.0 - age_days / 30.0)


def apply_decay_and_promote(
    *,
    character_id: str | None = None,
    rate: float = DEFAULT_SHORT_TERM_DECAY_RATE,
    now: int | None = None,
) -> dict:
    """Apply live decay scores to all short-term entries and promote eligible ones.

    This function should be called periodically (e.g. after recall_search or
    via a heartbeat) to keep decay scores current and automatically promote
    high-importance short-term entries to long-term storage.

    Returns a dict with ``promoted`` (list of entry ids that were promoted)
    and ``updated`` (total number of short-term entries whose score was
    recomputed).
    """
    if now is None:
        now = now_ts()
    promoted: list[str] = []
    updated: int = 0
    for entry in state.memory.values():
        if character_id and entry.get("character_id") != character_id:
            continue
        # 软删除的条目不参与衰减结算，也不能被晋升回长期记忆 —— 用户已经删了它。
        if entry.get("deleted_at"):
            continue
        if (entry.get("type") or "short") != "short":
            continue
        live_decay = compute_decay_score(entry, now=now, rate=rate)
        entry["decay_score"] = live_decay
        entry["updated_at"] = now
        updated += 1
        if should_promote_to_long(entry):
            promote_to_long(entry["id"])
            promoted.append(entry["id"])
    return {"promoted": promoted, "updated": updated}


def recall_search(
    *,
    character_id: str | None,
    query: str,
    top_k: int = 5,
    now: int | None = None,
    decay_rate: float = DEFAULT_SHORT_TERM_DECAY_RATE,
    bump_access: bool = True,
) -> list[dict]:
    """Search memory for entries relevant to ``query``.

    Returns ``[{"entry": <record>, "score": <float>}, ...]`` sorted by
    score descending.  The score is computed as:

        text_match * importance * live_decay_score + recency_bonus

    where ``text_match`` fuses the legacy keyword score
    (:func:`_text_match_score`) with the vector-semantic score
    (cosine similarity against the query embedding, when both the
    query and the entry have embeddings):

        text_match = max(keyword_score, semantic_score)

    ``semantic_score`` is 0 unless the cosine similarity is at least
    :data:`_SEMANTIC_MATCH_FLOOR`, so keyword hits keep their original
    score and semantically-related-but-keyword-missing entries still
    surface.  When no embedding backend is available (or the query /
    entries have no vectors) the search falls back completely to the
    legacy keyword formula.

    ``live_decay_score`` is :func:`compute_decay_score` evaluated at
    ``now`` (i.e. transient — we don't mutate the stored score here).

    Filtering / 过滤: 已归档、已软删除（``deleted_at`` 非空）以及不属于
    ``character_id`` 的 ``private`` 条目不参与打分。``character_id`` 为
    ``None`` 时视为「不知道是谁在回忆」，private 条目一律排除。

    Side effect: when ``bump_access`` is True (default), the top
    ``top_k`` hits get their ``access_count`` incremented and
    ``last_access_at`` updated to ``now``.  This makes the recall
    behaviour visible to other readers and feeds the promotion
    heuristic.
    """
    if now is None:
        now = now_ts()
    items = list(state.memory.values())
    if character_id:
        items = [it for it in items if it.get("character_id") == character_id]
    # 归档、软删除的记忆都不再参与召回：归档是整合判定的「重复或已淡掉」，
    # 软删除是用户的明确删除（7 天撤销窗口内仍留在库里，但读不到）。
    items = [
        it
        for it in items
        if not it.get("archived") and not it.get("deleted_at")
    ]
    # private 记忆只有角色本人在召回时能看到。调用方没给 character_id 时
    # 等于「不知道是谁在回忆」，private 一律排除。
    items = [
        it
        for it in items
        if it.get("visibility") != "private"
        or (character_id is not None and it.get("character_id") == character_id)
    ]

    # Query embedding — best-effort, never blocks the keyword path.
    query_embedding: list[float] | None = None
    try:
        from xijian_api.stubs import embedding as embedding_stub
        q_payload = embedding_stub.embed([query or ""])
        q_data = q_payload.get("data") or []
        if q_data and isinstance(q_data[0].get("embedding"), list):
            query_embedding = [float(v) for v in q_data[0]["embedding"]]
    except Exception:  # noqa: BLE001 — semantic path is optional
        query_embedding = None

    hits: list[dict] = []
    for entry in items:
        text_score = _text_match_score(query, entry)
        semantic_score = 0.0
        if query_embedding:
            entry_embedding = entry.get("embedding")
            if isinstance(entry_embedding, list) and entry_embedding:
                sim = _cosine_similarity(query_embedding, entry_embedding)
                if sim >= _SEMANTIC_MATCH_FLOOR:
                    semantic_score = sim
        match_score = max(text_score, semantic_score)
        if match_score <= 0.0:
            continue
        importance = float(entry.get("importance", 0.5) or 0.5)
        decay = compute_decay_score(entry, now=now, rate=decay_rate)
        recency = _recency_bonus(entry, now=now)
        score = match_score * importance * decay + recency
        hits.append({"entry": entry, "score": round(score, 4)})

    hits.sort(key=lambda h: h["score"], reverse=True)
    sliced = hits[: max(1, top_k)]

    if bump_access:
        for h in sliced:
            reinforce(h["entry"], now=now, rate=decay_rate)

    return sliced


# ---------------------------------------------------------------------------
# Async ops
# ---------------------------------------------------------------------------


_consolidate_jobs: dict[str, dict] = {}


def _normalise_content(raw: Any) -> str:
    """用于判重的规范化文本：只留内容，压掉空白与大小写差异。"""
    return " ".join(str(raw or "").split()).casefold()


def consolidate(character_id: str | None = None, *, now: int | None = None) -> dict:
    """睡眠期整理：合并重复、转长期、归档已经淡掉的短记忆。

    人类记忆不是只增不减：重复的经历会合并成一个印象，反复想起的会稳下来，
    太久没想起又不重要的会被归档（这里不删，留个 ``archived`` 标记，怕误删）。

    结算强度时同时把 ``last_access_at`` 拨到 ``now``：只降 ``decay_score``
    而不动时钟，下次计算会拿新基准再衰减一遍，等于同一段时间算了两次。

    软删除（``deleted_at`` 非空）的条目直接不进入本轮：不合并、不结算、不归档，
    更不会被重新晋升回长期记忆。用户删掉的东西不该被整理流程复活。

    合并只在同一可见性档内进行 —— 一条 private 的 NPC 经历不该把同内容的
    shared 条目挤成 ``archived``。
    """
    ts = now if now is not None else now_ts()
    stats = {"scanned": 0, "merged": 0, "promoted": 0, "archived": 0}
    items = [
        entry for entry in state.memory.values()
        if (character_id is None or entry.get("character_id") == character_id)
        and not entry.get("deleted_at")
    ]
    stats["scanned"] = len(items)

    # 1) 合并重复：同一角色下内容一致的多条，只留信息量最大的那条
    keepers: dict[tuple[str, str], dict] = {}
    for entry in sorted(items, key=lambda e: (float(e.get("importance") or 0),
                                              e.get("created_at") or 0)):
        key = _normalise_content(entry.get("content"))
        if not key:
            continue
        merge_key = (key, entry.get("visibility") or DEFAULT_VISIBILITY)
        keeper = keepers.get(merge_key)
        if keeper is None:
            keepers[merge_key] = entry
            continue
        keeper["archived"] = True
        keeper["archived_reason"] = "duplicate"
        stats["merged"] += 1
        keepers[merge_key] = entry
        entry.pop("archived", None)

    # 2) 逐条结算：够格转长期，太弱又不要紧的归档
    for entry in items:
        if entry.get("archived"):
            continue
        if (entry.get("type") or "short") == "long":
            continue
        live = compute_decay_score(entry, now=ts)
        entry["decay_score"] = live
        entry["last_access_at"] = ts
        if should_promote_to_long(entry):
            promote_to_long(entry["id"])
            stats["promoted"] += 1
        elif live < DEFAULT_ARCHIVE_FLOOR and float(entry.get("importance") or 0) < 0.5:
            entry["archived"] = True
            entry["archived_reason"] = "faded"
            stats["archived"] += 1
    return stats


def schedule_consolidate(job_id: str, character_id: str | None = None) -> None:
    def _run():
        try:
            stats = consolidate(character_id)
            payload = {"status": "completed", "stats": stats}
        except Exception as exc:  # noqa: BLE001 - 整合作业失败要能被看到，不能让线程静默死
            payload = {"status": "failed", "error": str(exc)}
        _consolidate_jobs[job_id] = {
            "job_id": job_id,
            "character_id": character_id,
            "finished_at": now_ts(),
            **payload,
        }
    threading.Thread(target=_run, daemon=True).start()


def consolidate_status(job_id: str) -> dict | None:
    return _consolidate_jobs.get(job_id)


def bump_access(entry_ids: list[str], *, now: int | None = None) -> dict:
    """Increment ``access_count`` / refresh ``last_access_at`` for entries.

    Called after a dialogue so the entries that actually participated in
    the conversation are seen as "accessed" (A1.2 §关键流程: 更新
    access_count / last_access_at / decay_score).  Missing ids are
    silently skipped.
    """
    ts = now if now is not None else now_ts()
    bumped = 0
    for entry_id in entry_ids or []:
        record = state.memory.get(entry_id)
        if record is None:
            continue
        record["access_count"] = int(record.get("access_count", 0) or 0) + 1
        record["last_access_at"] = ts
        bumped += 1
    return {"bumped": bumped}


def record_dialogue(
    character_id: str,
    user_text: str,
    assistant_text: str,
    *,
    source_ref_id: str | None = None,
    importance: float = 0.5,
    tags: list[str] | None = None,
) -> dict:
    """Write a short-term dialogue memory entry after a conversation.

    A1.2 §关键流程 final step: "写入新产生的短期记忆 (type=short,
    source=dialogue)".  The content stores a compact exchange summary
    so the character can recall *what was talked about* later.

    对话是记忆写入最频繁的入口，顺带在这里跑一次清理（节流到 60 秒一次），
    过期的软删条目不需要等下一次列表请求才被收掉。

    Returns the created entry.
    """
    _maybe_purge()
    user_snip = (user_text or "").strip()[:200]
    assistant_snip = (assistant_text or "").strip()[:200]
    content = f"[对话] 用户: {user_snip or '（空）'} | 助手: {assistant_snip or '（空）'}"
    entry = create(
        {
            "character_id": character_id,
            "type": "short",
            "content": content,
            "importance": importance,
            "decay_score": 1.0,
            "source": "dialogue",
            "source_ref_id": source_ref_id,
            "tags": list(tags or ["dialogue"]),
        }
    )
    return entry


def forget(*, entry_ids: list[str] | None = None, decay: str | None = None) -> dict:
    """Forget entries by id or by decay class."""
    removed = 0
    if entry_ids:
        for entry_id in entry_ids:
            if delete(entry_id):
                removed += 1
        return {"forgotten": removed, "by": "ids"}
    if decay:
        for key in list(state.memory.keys()):
            entry = state.memory[key]
            entry_decay = (entry.get("attributes") or {}).get("decay", "normal")
            if entry_decay == decay:
                delete(key)
                removed += 1
        return {"forgotten": removed, "by": "decay", "decay": decay}
    return {"forgotten": 0, "by": "noop"}


# ---------------------------------------------------------------------------
# A5.4 cross-link — compress_memory action
# ---------------------------------------------------------------------------

#: Default decay threshold for the overload compression pass — entries
#: below this decay_score are already near-forgotten by the A1.2 decay
#: model, so dropping them first is the least destructive cleanup.
COMPRESS_DECAY_THRESHOLD = 0.3

#: Default importance threshold — only entries below this importance
#: are eligible for the overload pass (never drop high-value
#: memories to save RAM).
COMPRESS_IMPORTANCE_THRESHOLD = 0.5

#: Guard against duplicate handler registration (mirrors the npcs /
#: snapshots cross-link pattern).
_INSTALLED = False


def compress_for_overload(
    *,
    decay_threshold: float = COMPRESS_DECAY_THRESHOLD,
    importance_threshold: float = COMPRESS_IMPORTANCE_THRESHOLD,
    event: dict | None = None,
) -> dict:
    """A5.4 ``compress_memory`` action: drop low-value short-term
    memories to free RAM.

    Eligible: ``type == "short"`` entries whose ``decay_score`` is
    below ``decay_threshold`` **and** whose ``importance`` is below
    ``importance_threshold`` — i.e. memories the A1.2 decay model has
    already half-forgotten and that aren't important enough to keep.
    Long-term memories and high-importance short-term memories are
    never touched by the overload pass.

    Unlike the user-facing :func:`delete` (soft delete + 7-day undo
    window), this is an **emergency hard removal** — overload
    compression exists to free RAM right now, so eligible entries are
    popped straight out of the store (they're already below the decay
    floor, so the undo window adds little value).

    Returns ``{"removed": n, "by": "overload_compress", ...}``.
    Never raises.
    """
    removed = 0
    scanned = 0
    for key in list(state.memory.keys()):
        entry = state.memory[key]
        if entry.get("type") != "short":
            continue
        scanned += 1
        try:
            decay = float(entry.get("decay_score") or 0.0)
            importance = float(entry.get("importance") or 0.0)
        except (TypeError, ValueError):
            continue
        if decay < decay_threshold and importance < importance_threshold:
            state.memory.pop(key, None)
            removed += 1
    return {
        "removed": removed,
        "scanned": scanned,
        "by": "overload_compress",
        "decay_threshold": decay_threshold,
        "importance_threshold": importance_threshold,
    }


def _compress_for_overload_handler(event: dict) -> None:
    """A5.4 action-handler wrapper — best-effort, never raises."""
    try:
        compress_for_overload(event=event)
    except Exception as exc:  # noqa: BLE001 — registry logs handler errors
        _LOGGER.warning("compress_memory handler failed: %s", exc)


def install_overload_handler() -> dict:
    """Register the A5.4 ``compress_memory`` action handler (guarded)."""
    global _INSTALLED
    if _INSTALLED:
        return {"action": "compress_memory", "installed": True, "already": True}
    from xijian_api.stubs.overload import (
        ACTION_COMPRESS_MEMORY,
        register_action_handler,
    )
    register_action_handler(ACTION_COMPRESS_MEMORY, _compress_for_overload_handler)
    _INSTALLED = True
    return {"action": ACTION_COMPRESS_MEMORY, "installed": True}


def reset_for_testing() -> None:
    """Allow re-registration of the overload handler between tests.

    测试之间允许重新注册过载处理器，并清掉清理节流状态，让下一条用例的
    入口清理真正执行一次。
    """
    global _INSTALLED, _last_purge_at
    _INSTALLED = False
    _last_purge_at = None


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def seed_default(character_id: str | None = None) -> None:
    """Populate the store with three demo entries.

    The entries cover the three scenarios a typical test / smoke check
    exercises:

    1. **Long-term identity** — Yuki's name and role (type=long,
       importance 0.9, decay_score pinned at 1.0).
    2. **Short-term preference** — user's preference for cats (type=short,
       importance 0.7).
    3. **Short-term fact** — recent mention of "冰淇淋" so the keyword
       search test (``POST /v1/xijian/memory/search`` with query="冰淇淋")
       has something to find.

    Calling :func:`seed_default` is idempotent — it only seeds when the
    store is empty.
    """
    install_overload_handler()
    if state.memory:
        return
    target_char = character_id or _DEFAULT_CHARACTER
    now = now_ts()
    seeds = [
        {
            "character_id": target_char,
            "type": "long",
            "content": "Yuki 是主人的 AI 助手，性格温和、细心，喜欢猫和安静的氛围。",
            "importance": 0.9,
            "decay_score": 1.0,
            "source": "manual",
            "tags": ["identity", "persona"],
        },
        {
            "character_id": target_char,
            "type": "short",
            "content": "用户最近提到他喜欢草莓口味的冰淇淋。",
            "importance": 0.7,
            "decay_score": 0.95,
            "source": "dialogue",
            "tags": ["preference", "food"],
        },
        {
            "character_id": target_char,
            "type": "short",
            "content": "用户昨晚说有点累，今天起得比平时晚。",
            "importance": 0.4,
            "decay_score": 0.6,
            "source": "dialogue",
            "tags": ["status"],
        },
    ]
    for seed in seeds:
        record = _new_entry(seed)
        # Use deterministic timestamps so tests can reason about decay.
        record["created_at"] = now
        record["updated_at"] = now
        record["last_access_at"] = now
        state.memory[record["id"]] = record


# ---------------------------------------------------------------------------
# load_context — A1.2 §技术视角 → 自动记忆载入
# ---------------------------------------------------------------------------
#
# Mermaid step 1 from the spec:
#
#   S->>M: loadContext(character_id, budget_tokens)
#   M->>M: 1) 读取 character_memory_config
#   M->>M: 2) 选取长期记忆（按 importance + tags + recency 排序，取 top N）
#   M->>M: 3) 选取短期记忆（按 decay_score ≥ 阈值，取 top K）
#   M->>M: 4) 拼接为 system prompt + history
#   M-->>S: 返回 context 包
#
# Edge case from the spec:
#
#   上下文窗口剩余空间 < 配置的 10% → 触发"按重要性裁剪"而非全量注入。
#
# Implementation contract:
#
# * Pure function — no side effects on the memory store beyond bumping
#   ``access_count`` / ``last_access_at`` for the entries that actually
#   make it into the context.  That mirrors the recall-pipeline's
#   "successful read counts as access" behaviour so the promotion
#   heuristic stays accurate.
# * The returned ``system_message`` is a Markdown block designed to be
#   prepended to a chat as a ``system``-role message.
# * The returned envelope includes diagnostics (counts, ids, tokens,
#   ``trimmed`` flag) so callers can log / assert without re-counting.


from xijian_api.stubs import memory_config as memory_config_stub  # noqa: E402


#: Rough heuristic for token estimation when we don't have a real
#: tokenizer on hand.  Most chat models hover around 3–4 chars per
#: token for CJK text; 4 is a safe upper bound.  We add 8 tokens per
#: entry for the bullet / header overhead.
_CHARS_PER_TOKEN = 4
_TOKENS_PER_ENTRY_OVERHEAD = 8


def _estimate_tokens(text: str) -> int:
    """Best-effort token estimate for ``text``.

    Used by :func:`load_context` to decide whether the assembled context
    fits in the budget without invoking a real tokenizer.  The estimate
    is intentionally conservative (rounded up) so we don't blow the
    budget when an exact counter would have allowed one more entry.
    """
    if not text:
        return 0
    return max(1, -(-len(text) // _CHARS_PER_TOKEN))


def _format_long_term_block(entries: list[dict]) -> str:
    """Render the long-term-memory Markdown block."""
    if not entries:
        return ""
    lines = [f"## 长期记忆（共 {len(entries)} 条）"]
    for entry in entries:
        importance = float(entry.get("importance", 0.0) or 0.0)
        lines.append(
            f"- (importance={importance:.2f}) {entry.get('content', '')}"
        )
    return "\n".join(lines)


def _format_short_term_block(entries: list[dict]) -> str:
    """Render the short-term-memory Markdown block with live decay scores."""
    if not entries:
        return ""
    lines = [f"## 短期记忆（共 {len(entries)} 条）"]
    now = now_ts()
    for entry in entries:
        importance = float(entry.get("importance", 0.0) or 0.0)
        decay = compute_decay_score(entry, now=now)
        lines.append(
            f"- (importance={importance:.2f}, decay={decay:.2f}) "
            f"{entry.get('content', '')}"
        )
    return "\n".join(lines)


def load_context(
    character_id: str | None,
    *,
    budget_tokens: int | None = None,
    now: int | None = None,
    bump_access: bool = True,
) -> dict[str, Any]:
    """Assemble the per-character memory context for a new dialogue.

    Parameters
    ----------
    character_id:
        The character to load context for.  When ``None`` the function
        returns an empty envelope — useful for the "no character set"
        case so callers don't have to special-case the path.
    budget_tokens:
        Token budget for the assembled context.  When ``None`` we
        derive it from the character's :class:`character_memory_config`
        as ``max_context_tokens - reserve_tokens_for_reply``.  Pass an
        explicit value to override (e.g. for tests or when the caller
        knows the model window is smaller).
    now:
        Override the clock (epoch ms) used for decay computation.  Tests
        use this to make decay deterministic.
    bump_access:
        When ``True`` (default), entries that survive the trim step
        have their ``access_count`` incremented and ``last_access_at``
        updated.  Disable for read-only introspection.

    Returns
    -------
    dict
        Envelope with the following keys:

        ``system_message``
            Markdown block ready to inject as a ``system``-role chat
            message.  Empty when no entries are selected.
        ``long_term_count`` / ``short_term_count``
            Number of entries that made it through trim.
        ``long_term_ids`` / ``short_term_ids``
            Entry ids, in the same order as the rendered Markdown.
        ``estimated_tokens``
            Token estimate for the assembled system_message.
        ``budget_tokens``
            Effective budget used (the resolved value, not the
            caller-supplied override if any).
        ``trimmed``
            ``True`` when the importance-based trim step kicked in.
        ``used_config``
            The :class:`character_memory_config` snapshot that drove
            the assembly — handy for debugging and assertions.
        ``empty``
            ``True`` when no character_id was supplied or no entries
            matched the configured filters.

    Visibility and soft-delete / 可见性与软删除
        两个池子都只收 ``character_id`` 明确匹配的条目，所以 ``visibility ==
        "private"`` 的记忆天然只属于角色本人；``deleted_at`` 非空的条目与
        ``archived`` 一样整条跳过 —— 软删除之后下一轮对话不会再想起它。

    确定性。

    """
    if character_id is None:
        return {
            "system_message": "",
            "long_term_count": 0,
            "short_term_count": 0,
            "long_term_ids": [],
            "short_term_ids": [],
            "estimated_tokens": 0,
            "budget_tokens": int(budget_tokens or 0),
            "trimmed": False,
            "used_config": {},
            "empty": True,
        }

    cfg = memory_config_stub.get(character_id)
    # ``reserve_tokens_for_reply`` is *already excluded* from the budget:
    # the chat pipeline guarantees room for the model's response.
    resolved_budget = int(
        budget_tokens
        if budget_tokens is not None
        else max(0, cfg["max_context_tokens"] - cfg["reserve_tokens_for_reply"])
    )

    # ---- 1. Long-term selection ------------------------------------------
    long_pool = [
        entry
        for entry in state.memory.values()
        if (entry.get("character_id") == character_id
            and not entry.get("archived")
            and not entry.get("deleted_at")
            and (entry.get("type") or "short") == "long"
            and float(entry.get("importance", 0.0) or 0.0)
            >= float(cfg["long_term_importance_min"]))
    ]
    long_pool.sort(
        key=lambda e: (
            float(e.get("importance", 0.0) or 0.0),
            int(e.get("created_at") or 0),
        ),
        reverse=True,
    )
    long_top = long_pool[: int(cfg["max_long_term"])]

    # ---- 2. Short-term selection -----------------------------------------
    short_pool: list[tuple[dict, float]] = []
    threshold = float(cfg["short_term_importance_min"])
    decay_rate = float(cfg["short_term_decay_rate"])
    for entry in state.memory.values():
        if entry.get("character_id") != character_id:
            continue
        if entry.get("archived"):
            continue
        # 软删除的条目不进上下文：删了就下一轮对话不该再想起来。
        if entry.get("deleted_at"):
            continue
        if (entry.get("type") or "short") != "short":
            continue
        importance = float(entry.get("importance", 0.0) or 0.0)
        if importance < threshold:
            continue
        live_decay = compute_decay_score(entry, now=now, rate=decay_rate)
        if live_decay < threshold:
            continue
        short_pool.append((entry, live_decay))
    # Score = decay × importance.  Tie-break by created_at so the
    # selection is stable across calls within the same instant.
    short_pool.sort(
        key=lambda pair: (
            pair[1] * float(pair[0].get("importance", 0.0) or 0.0),
            int(pair[0].get("created_at") or 0),
        ),
        reverse=True,
    )
    short_top = [pair[0] for pair in short_pool[: int(cfg["max_short_term"])]]
    short_decay = {pair[0]["id"]: pair[1] for pair in short_pool[: int(cfg["max_short_term"])]}

    # ---- 3. Assemble + estimate tokens ----------------------------------
    long_block = _format_long_term_block(long_top)
    short_block = _format_short_term_block(short_top)
    blocks = [b for b in (long_block, short_block) if b]
    system_message = "\n\n".join(blocks)
    estimated = (
        _estimate_tokens(system_message)
        + _TOKENS_PER_ENTRY_OVERHEAD * (len(long_top) + len(short_top))
    )

    # ---- 4. Importance-based trim if over budget ------------------------
    trimmed = False
    if estimated > resolved_budget:
        trimmed = True
        # Re-score every selected entry by importance (long) or
        # decay × importance (short).  Walk greedily from most
        # important down; stop when the next entry would push us
        # past the budget.  Long-term entries still get priority on
        # tie because of the tuple sort key.
        candidates: list[tuple[float, int, dict, str]] = []
        for entry in long_top:
            score = float(entry.get("importance", 0.0) or 0.0)
            candidates.append((score, 1, entry, "long"))
        for entry in short_top:
            score = short_decay[entry["id"]] * float(entry.get("importance", 0.0) or 0.0)
            candidates.append((score, 0, entry, "short"))
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)

        kept_long: list[dict] = []
        kept_short: list[dict] = []
        used = _TOKENS_PER_ENTRY_OVERHEAD  # budget for headers
        for score, _, entry, kind in candidates:
            cost = _estimate_tokens(entry.get("content", "")) + _TOKENS_PER_ENTRY_OVERHEAD
            if used + cost > resolved_budget:
                continue
            if kind == "long":
                kept_long.append(entry)
            else:
                kept_short.append(entry)
            used += cost
        long_top = kept_long
        short_top = kept_short

        long_block = _format_long_term_block(long_top)
        short_block = _format_short_term_block(short_top)
        blocks = [b for b in (long_block, short_block) if b]
        system_message = "\n\n".join(blocks)
        estimated = used

    # ---- 5. Bookkeeping -------------------------------------------------
    if bump_access:
        ts = now if now is not None else now_ts()
        for entry in long_top:
            entry["access_count"] = int(entry.get("access_count", 0) or 0) + 1
            entry["last_access_at"] = ts
        for entry in short_top:
            entry["access_count"] = int(entry.get("access_count", 0) or 0) + 1
            entry["last_access_at"] = ts

    return {
        "system_message": system_message,
        "long_term_count": len(long_top),
        "short_term_count": len(short_top),
        "long_term_ids": [e["id"] for e in long_top],
        "short_term_ids": [e["id"] for e in short_top],
        "estimated_tokens": estimated,
        "budget_tokens": resolved_budget,
        "trimmed": trimmed,
        "used_config": dict(cfg),
        "empty": not long_top and not short_top,
    }


__all__ = [
    "DEFAULT_SHORT_TERM_DECAY_RATE",
    "DEFAULT_SHORT_TERM_IMPORTANCE_MIN",
    "DEFAULT_LONG_TERM_IMPORTANCE_MIN",
    "SOFT_DELETE_RETENTION_SECONDS",
    "DEFAULT_VISIBILITY",
    "VISIBILITY_VALUES",
    "MemoryValidationError",
    "purge_expired_deletions",
    "compute_decay_score",
    "should_promote_to_long",
    "promote_to_long",
    "apply_decay_and_promote",
    "recall_search",
    "load_context",
    "seed_default",
    "create",
    "list_all",
    "get",
    "update",
    "delete",
    "search",
    "schedule_consolidate",
    "consolidate_status",
    "bump_access",
    "record_dialogue",
    "forget",
    # A5.4 cross-link
    "COMPRESS_DECAY_THRESHOLD",
    "COMPRESS_IMPORTANCE_THRESHOLD",
    "compress_for_overload",
    "install_overload_handler",
]
