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

from xijian_api.memory import vector_index as vector_index_mod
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

#: 规则打分的基础分与上下限（设计 §3.7）。
#: Base score and clamp bounds for the rule-based importance scoring.
DEFAULT_IMPORTANCE_SCORE = 0.5
IMPORTANCE_MIN = 0.1
IMPORTANCE_MAX = 0.95

#: 设计 §3.7 打分表的信号词表。承诺类 +0.2、情绪类 +0.1、纯寒暄 -0.2。
#: Signal vocabularies for the §3.7 importance table.
_PROMISE_WORDS = ("答应", "保证", "约定", "记住", "生日", "纪念日")
_EMOTION_WORDS = ("喜欢", "讨厌", "难过", "开心")
_GREETING_TOKENS = frozenset(
    {
        "你好", "您好", "在吗", "嗯", "哦", "嗯嗯", "哦哦", "哈喽",
        "hi", "hello", "hey",
    }
)

#: 来自世界事件 / 剧情节点的记忆固定 0.6（设计 §3.7）。
#: Sources that pin importance at 0.6 regardless of other signals.
_WORLD_EVENT_SOURCES = frozenset({"world_event", "plot", "plot_node", "plot_event"})

#: 语义去重的「长度相近」判据：两条内容长度差不超过较长者的 20%。
#: Length-similarity window for the semantic dedup merge (§3.7).
_SEMANTIC_DEDUP_LENGTH_RATIO = 0.2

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


# ---------------------------------------------------------------------------
# Vector index integration (设计 §3.5)
# ---------------------------------------------------------------------------
#
# 召回从「对全部记忆逐条算余弦」换成「向量索引取候选 + 现有打分公式精排」。
# 索引是进程内设施（:mod:`xijian_api.memory.vector_index`），这里只负责：
#
# * 按角色懒加载索引，模型 / 维度 / 条目数对不上时触发后台重建；
# * 写入路径（create / update / delete / 整合作业）同步做增量 add / remove；
# * 索引不可用、未就绪、正在重建或维度不符时，召回完全走原来的全量路径。
#
# 索引状态本身不落 DictDB —— 它可以从 ``state.memory`` 重建，没有第二条事实源。

#: :func:`_try_embed` 现在总是用这个模型标签写入向量（``embedding.embed``
#: 的 ``model`` 参数默认值）。索引头与条目上的 ``embedding_model`` 都用它比对。
#: Model tag written by :func:`_try_embed` today.
_EMBEDDING_MODEL_TAG = "stub-embedding"

#: 索引注册表与重建线程去重标记（模块级，进程内）。测试通过
#: :func:`reset_for_testing` 清空。
#: Per-process index registry and in-flight rebuild markers.
_INDEX_REGISTRY_LOCK = threading.RLock()
_INDEXES: dict[str, vector_index_mod.VectorIndex] = {}
_INDEX_REBUILDING: set[str] = set()

#: 最近一次召回的候选统计。性能测试与诊断读它，按「扫描条数 / 打分条数」
#: 断言索引确实缩小了候选集，不依赖机器绝对时间。
#: Candidate statistics of the most recent recall (diagnostics / perf tests).
_LAST_RECALL_STATS: dict[str, int] = {
    "scanned": 0,
    "candidates": 0,
    "indexed": 0,
}


def last_recall_stats() -> dict[str, int]:
    """Return candidate statistics of the most recent :func:`recall_search`.

    返回最近一次召回的候选统计（``scanned`` 参与过滤的条数、``candidates``
    实际打分的条数、``indexed`` 是否走了向量索引）。
    """
    return dict(_LAST_RECALL_STATS)


def _embedding_signature() -> tuple[str, int]:
    """Current embedding backend signature — ``(model_tag, dimensions)``.

    当前嵌入后端的签名：模型标签与维度。维度在后端不报告时为 ``0``，
    由已有条目的向量长度推断（见 :func:`_resolve_index_shape`）。
    """
    try:
        from xijian_api.stubs import embedding as embedding_stub

        dimensions = int(embedding_stub.dimensions() or 0)
    except Exception:  # noqa: BLE001 — 后端探测失败只意味着「不知道维度」
        dimensions = 0
    return _EMBEDDING_MODEL_TAG, dimensions


def _indexable_entries(
    character_id: str,
    model_tag: str | None = None,
    dimensions: int | None = None,
) -> list[dict]:
    """Entries of one character that may enter the vector index.

    该角色可进索引的条目：未归档、未软删、有向量，且 ``embedding_model``
    与当前后端一致、维度对得上。``embedding_model`` 不一致的条目不进索引
    （避免污染），等重建时的重算流程把它们补上。
    """
    if model_tag is None or dimensions is None:
        tag, dims = _embedding_signature()
        model_tag = tag if model_tag is None else model_tag
        dimensions = dims if dimensions is None else dimensions
    entries: list[dict] = []
    for entry in state.memory.values():
        if entry.get("character_id") != character_id:
            continue
        if entry.get("archived") or entry.get("deleted_at"):
            continue
        vector = entry.get("embedding")
        if not isinstance(vector, list) or not vector:
            continue
        if model_tag and entry.get("embedding_model") != model_tag:
            continue
        if dimensions and len(vector) != dimensions:
            continue
        entries.append(entry)
    return entries


def _resolve_index_shape(character_id: str) -> tuple[str, int, list[dict]]:
    """Resolve the index signature and the entries that should be in it.

    解析索引形状：``(模型标签, 维度, 可索引条目)``。维度优先用后端报告的
    值，后端不报告时取已有向量长度 —— ``hnswlib`` 建图必须知道维度，
    「后端不说」不能变成「永远没有索引」。
    """
    tag, reported = _embedding_signature()
    entries = _indexable_entries(character_id, tag, reported)
    dimensions = reported
    if not dimensions:
        for entry in entries:
            vector = entry.get("embedding")
            if isinstance(vector, list) and vector:
                dimensions = len(vector)
                break
    return tag, dimensions, entries


def _get_index(character_id: str | None) -> vector_index_mod.VectorIndex | None:
    """Return a ready index for ``character_id``, or ``None`` to stay linear.

    取该角色可用的索引；没有、加载中、待重建或签名不符时返回 ``None``，
    调用方继续走全量路径。首次访问会懒加载快照，快照缺失/不一致则起一个
    daemon 线程重建，当前这次请求不等它。

    热路径（索引已就绪）只比对嵌入签名，不再扫描 ``state.memory`` ——
    召回本身不该为了「确认索引还在」多付一次全量遍历。
    """
    if not character_id or not vector_index_mod.index_enabled():
        return None
    tag, reported = _embedding_signature()
    with _INDEX_REGISTRY_LOCK:
        index = _INDEXES.get(character_id)
    if index is not None:
        dimensions = reported or index.dimensions
        if index.model != tag or (
            index.dimensions and dimensions and index.dimensions != dimensions
        ):
            # 运行期换了嵌入后端：旧向量作废，后台重算 + 重建。
            index.mark_rebuild_needed("embedding_signature_changed")
            _spawn_index_rebuild(character_id, index, reembed=True)
            return None
        if index.is_ready():
            return index
        return None

    tag, dimensions, entries = _resolve_index_shape(character_id)
    if dimensions <= 0:
        return None
    with _INDEX_REGISTRY_LOCK:
        # 首次访问可能被并发召回抢跑，注册表里已经有同一个角色的索引。
        existing = _INDEXES.get(character_id)
        if existing is not None:
            return existing if existing.is_ready() else None
        index = vector_index_mod.VectorIndex(character_id, dimensions, tag)
        _INDEXES[character_id] = index
    if not index.load():
        index.mark_rebuild_needed("missing_snapshot")
        _spawn_index_rebuild(character_id, index, reembed=False)
        return None
    if index.needs_rebuild(tag, dimensions, len(entries)):
        _spawn_index_rebuild(character_id, index, reembed=False)
        return None
    return index


def _spawn_index_rebuild(
    character_id: str,
    index: vector_index_mod.VectorIndex,
    *,
    reembed: bool,
) -> bool:
    """Start a background (re)build once per character.

    每个角色只允许一个后台重建在跑：重复的召回不该堆出一排线程。返回是否
    真的起了线程。
    """
    with _INDEX_REGISTRY_LOCK:
        if character_id in _INDEX_REBUILDING:
            return False
        if index.rebuild_status()["state"] == "rebuilding":
            return False
        _INDEX_REBUILDING.add(character_id)
    thread = threading.Thread(
        target=_index_rebuild_worker,
        args=(character_id, index, reembed),
        name=f"memory-index-rebuild-{character_id}",
        daemon=True,
    )
    thread.start()
    return True


def _reembed_entries(character_id: str) -> int:
    """Recompute embeddings for entries whose model / dimensions are stale.

    给模型或维度对不上的条目重算嵌入并写回存储，返回更新条数。嵌入失败
    （后端不可用）的条目保持原样 —— 重建会自动跳过它们，召回继续走线性
    路径，不阻塞也不报错。
    """
    tag, dimensions = _embedding_signature()
    updated = 0
    for entry in list(state.memory.values()):
        if entry.get("character_id") != character_id:
            continue
        if entry.get("archived") or entry.get("deleted_at"):
            continue
        vector = entry.get("embedding")
        needs = (
            not isinstance(vector, list)
            or not vector
            or (tag and entry.get("embedding_model") != tag)
            or bool(dimensions and len(vector) != dimensions)
        )
        if not needs:
            continue
        new_vector, new_model = _try_embed(entry.get("content"))
        if not new_vector:
            continue
        entry["embedding"] = new_vector
        entry["embedding_model"] = new_model
        entry["updated_at"] = now_ts()
        # DictDB 的缓存 dict 改了不等于 SQLite 里有，显式写回。
        state.memory[entry["id"]] = entry
        updated += 1
    return updated


def _index_rebuild_worker(
    character_id: str,
    index: vector_index_mod.VectorIndex,
    reembed: bool,
) -> None:
    """Background worker: optionally re-embed, then rebuild the index.

    后台重建线程：需要时先重算嵌入，再把条目交给索引重建。任何异常都只
    记日志并清除「正在重建」标记 —— 索引坏了召回仍能走线性路径。
    """
    try:
        if reembed:
            try:
                _reembed_entries(character_id)
            except Exception as exc:  # noqa: BLE001 — 重算失败不阻塞重建流程
                _LOGGER.warning(
                    "memory index %s: re-embedding failed: %s", character_id, exc
                )
        tag, dimensions, entries = _resolve_index_shape(character_id)
        index.rebuild(
            entries,
            model=tag,
            dimensions=dimensions or index.dimensions,
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "memory index %s: rebuild scheduling failed: %s", character_id, exc
        )
    finally:
        with _INDEX_REGISTRY_LOCK:
            _INDEX_REBUILDING.discard(character_id)


def _index_add_entry(record: dict) -> None:
    """Incrementally index one freshly written record (best effort).

    写入后增量更新索引。索引还没建、正在重建、模型不符或向量缺失时静默
    跳过 —— 下一次重建会把这条补进去。
    """
    try:
        character_id = record.get("character_id")
        if not character_id:
            return
        vector = record.get("embedding")
        if not isinstance(vector, list) or not vector:
            return
        tag, dimensions = _embedding_signature()
        if record.get("embedding_model") != tag:
            return
        if dimensions and len(vector) != dimensions:
            return
        with _INDEX_REGISTRY_LOCK:
            index = _INDEXES.get(character_id)
        if index is None or not index.is_ready():
            return
        if index.model != tag or (index.dimensions and index.dimensions != len(vector)):
            return
        index.add(record["id"], vector)
        index.save_if_due()
    except Exception as exc:  # noqa: BLE001 — 索引更新失败绝不拖累记忆写入
        _LOGGER.debug("memory index incremental add failed: %s", exc)


def _index_remove_entry(entry_id: str) -> None:
    """Drop one entry from whichever index holds it (best effort).

    从索引里移除一条记忆（删除 / 软删 / 归档 / 过载压缩）。索引不存在时
    什么都不做。
    """
    try:
        with _INDEX_REGISTRY_LOCK:
            indexes = list(_INDEXES.values())
        for index in indexes:
            if index.remove(entry_id):
                index.save_if_due()
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("memory index incremental remove failed: %s", exc)


def index_status(character_id: str) -> dict | None:
    """Return the live index status for ``character_id`` (``None`` if absent).

    返回该角色索引的状态；还没建过索引时返回 ``None``。UI 可以据此显示
    「记忆索引重建中」。
    """
    with _INDEX_REGISTRY_LOCK:
        index = _INDEXES.get(character_id)
    return index.rebuild_status() if index is not None else None


def build_index_now(character_id: str) -> dict:
    """Build the index synchronously — tests and explicit warm-up.

    同步构建该角色的索引（测试与显式预热用），返回构建结果摘要。没有可用
    向量时返回 ``{"built": False}``，不抛异常。
    """
    tag, dimensions, entries = _resolve_index_shape(character_id)
    if dimensions <= 0:
        return {"built": False, "reason": "no_embeddings", "entry_count": 0}
    index = vector_index_mod.VectorIndex(character_id, dimensions, tag)
    count = index.build(entries, model=tag, dimensions=dimensions)
    with _INDEX_REGISTRY_LOCK:
        _INDEXES[character_id] = index
    return {
        "built": True,
        "entry_count": count,
        "dimensions": dimensions,
        "backend": index.rebuild_status()["backend"],
    }


def rebuild_index(
    character_id: str,
    *,
    reembed: bool = False,
    wait: bool = False,
) -> dict:
    """Trigger a background index rebuild (``reembed`` also recomputes vectors).

    触发后台重建；``reembed=True`` 时先重算嵌入（换模型 / 换维度的场景）。
    ``wait=True`` 只给测试用：等重建线程结束。
    """
    with _INDEX_REGISTRY_LOCK:
        index = _INDEXES.get(character_id)
    if index is None:
        return {"scheduled": False, "reason": "no_index"}
    scheduled = _spawn_index_rebuild(character_id, index, reembed=reembed)
    if wait and scheduled:
        # 重建分两段（可选的重算嵌入 + 索引构建），两段的标志不同；等到
        # 「既没有后台工作线程、索引也不在 rebuilding」才算完成。
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            with _INDEX_REGISTRY_LOCK:
                worker_busy = character_id in _INDEX_REBUILDING
            if not worker_busy and index.rebuild_status()["state"] != "rebuilding":
                break
            time.sleep(0.02)
    status = index.rebuild_status()
    return {"scheduled": scheduled, **status}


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
        # 设计 §3.7 / §3.8：重要性理由、长期记忆过期标记、合并来源。
        "importance_reason": payload.get("importance_reason"),
        "expired_at": payload.get("expired_at"),
        "merged_from": list(payload.get("merged_from") or []),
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
        _index_remove_entry(key)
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
    _index_add_entry(record)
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
    vector_changed = False
    if "content" in patch:
        record["content"] = patch["content"]
        # Content changed → re-embed so the stored vector stays
        # consistent with the text (best-effort; degrades to None).
        embedding, embedding_model = _try_embed(record["content"])
        record["embedding"] = embedding
        record["embedding_model"] = embedding_model
        vector_changed = True
    if "embedding" in patch:
        record["embedding"] = (
            patch["embedding"] if isinstance(patch["embedding"], list) else None
        )
        vector_changed = True
    if "embedding_model" in patch:
        record["embedding_model"] = patch["embedding_model"]
        vector_changed = True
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
    if vector_changed:
        # 向量变了：先从索引摘掉旧向量，再按新向量放回去（维度 / 模型不符
        # 时 _index_add_entry 会自己跳过）。
        _index_remove_entry(entry_id)
        _index_add_entry(record)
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
    _index_remove_entry(entry_id)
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
    except Exception as exc:  # noqa: BLE001 — semantic path is optional
        # 嵌入后端不可用不是错误：本次召回退到纯关键词。记 debug 是为了
        # 「搜不到相关记忆」时有据可查（以前这里是静默的）。
        _LOGGER.debug(
            "memory recall: query embedding failed (%s); keyword-only recall", exc
        )
        query_embedding = None

    # ---- 向量索引粗召回（设计 §3.5） --------------------------------------
    # 索引只负责把候选缩到 top_k*3；是否命中、如何排序仍由下面的打分公式
    # 决定。索引不可用 / 未就绪 / 正在重建 / 维度不符时整段跳过，走回原来
    # 的全量余弦路径，行为与今天一致。
    candidate_entries: list[dict] | None = None
    index = _get_index(character_id) if query_embedding else None
    if index is not None and query_embedding:
        index_hits = index.search(query_embedding, k=max(1, int(top_k)) * 3)
        if index_hits is not None:
            candidate_ids = {entry_id for entry_id, _ in index_hits}
            # 关键词命中与向量候选取并集：索引只按语义裁剪，关键词命中不能
            # 被截断，否则结果集合会与旧路径产生差异。
            for entry in items:
                if _text_match_score(query, entry) > 0.0:
                    candidate_ids.add(entry["id"])
            candidate_entries = [
                it for it in items if it.get("id") in candidate_ids
            ]
    if candidate_entries is None:
        candidate_entries = items
        _LAST_RECALL_STATS.update(
            {"scanned": len(items), "candidates": len(items), "indexed": 0}
        )
    else:
        _LAST_RECALL_STATS.update(
            {
                "scanned": len(items),
                "candidates": len(candidate_entries),
                "indexed": 1,
            }
        )

    hits: list[dict] = []
    for entry in candidate_entries:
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


def normalise_content(raw: Any) -> str:
    """Public alias of the dedup normaliser (whitespace + case folded).

    判重规范化函数的公开别名：压掉空白与大小写差异，供异步写入器的
    入队去重键复用，避免两处各写一份慢慢漂移。
    """
    return _normalise_content(raw)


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
    # 归档的条目不参与召回，索引里也不该留着它们。
    for entry in items:
        if entry.get("archived"):
            _index_remove_entry(entry["id"])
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

    Design §3.10 also asks for a citation boost: an entry that was actually
    cited by the answer gets ``importance_boost_on_citation`` added to its
    importance (clamped to :data:`IMPORTANCE_MAX`).  The boost comes from the
    character's ``character_memory_config`` so a character can opt out by
    setting it to 0.

    同时按设计 §3.10 给被引用的条目加``importance_boost_on_citation``（默认
    0.1，夹到上限）；加成读角色自己的 ``character_memory_config``，设 0 即不加。
    """
    ts = now if now is not None else now_ts()
    bumped = 0
    boost_cache: dict[str, float] = {}
    for entry_id in entry_ids or []:
        record = state.memory.get(entry_id)
        if record is None:
            continue
        character_id = str(record.get("character_id") or "")
        boost = boost_cache.get(character_id)
        if boost is None:
            try:
                cfg = memory_config_stub.get(character_id)
                boost = float(cfg.get("importance_boost_on_citation", 0.1) or 0.0)
            except Exception:  # noqa: BLE001 — a bad config must not block bookkeeping
                boost = 0.0
            boost_cache[character_id] = boost
        if boost > 0:
            current = float(record.get("importance", 0.0) or 0.0)
            record["importance"] = round(min(IMPORTANCE_MAX, current + boost), 4)
            record["updated_at"] = ts
        record["access_count"] = int(record.get("access_count", 0) or 0) + 1
        record["last_access_at"] = ts
        # DictDB 的缓存 dict 改了不等于 SQLite 里有，显式写回。
        state.memory[entry_id] = record
        bumped += 1
    return {"bumped": bumped}


def _strip_sentence_punctuation(text: str) -> str:
    """Drop surrounding sentence punctuation from ``text``.

    去掉首尾的句子标点，避免「你好！」「在吗……」匹配不上寒暄词表。
    """
    return str(text or "").strip().strip(" \t\r\n。！？!?.,，~～…\"'“”‘’")


def _is_pure_greeting(text: str) -> bool:
    """Return whether ``text`` is nothing but a greeting / filler word.

    判断一段文本是否「纯寒暄」：去掉标点后只由问候语或语气词组成。
    """
    cleaned = _strip_sentence_punctuation(text)
    if not cleaned:
        return False
    lowered = cleaned.casefold()
    if lowered in _GREETING_TOKENS:
        return True
    for separator in (" ", "\t", "\n", ",", "，", "。", ".", "!", "！", "?", "？", "~", "～", "、"):
        lowered = lowered.replace(separator, " ")
    tokens = [token for token in lowered.split(" ") if token]
    return bool(tokens) and all(token in _GREETING_TOKENS for token in tokens)


def score_importance(
    payload: dict,
    *,
    base: float = DEFAULT_IMPORTANCE_SCORE,
) -> tuple[float, str]:
    """Score a dialogue payload with the design §3.7 rule table.

    按设计 §3.7 的表给对话记忆打分，返回 ``(importance, importance_reason)``。

    Signals are additive on top of ``base``:

    * 用户消息长度 > 80 字 → +0.10
    * 含承诺类词（答应 / 保证 / 约定 / 记住 / 生日 / 纪念日）→ +0.20
    * 含情绪词（喜欢 / 讨厌 / 难过 / 开心）→ +0.10
    * 纯寒暄（你好 / 在吗 / 嗯 / 哦 …）→ -0.20
    * 助手回复被引用审查 block 过 → +0.15
    * 来自世界事件 / 剧情节点 → 固定 0.6（不再叠加其它信号）

    The result is clamped to ``[IMPORTANCE_MIN, IMPORTANCE_MAX]`` and the
    reason string lists every signal that fired, so the WebUI and debug
    tooling can explain the number.

    结果夹到 ``[IMPORTANCE_MIN, IMPORTANCE_MAX]``；``importance_reason`` 逐条
    列出命中的信号，供 UI 展示与排查。
    """
    source = str(payload.get("source") or "")
    if source in _WORLD_EVENT_SOURCES:
        return 0.6, f"source={source}（世界事件/剧情节点固定 0.6）"

    user_text = str(payload.get("user_text") or payload.get("content") or "").strip()
    importance = float(base)
    reasons = [f"base={importance:.2f}"]

    if len(user_text) > 80:
        importance += 0.1
        reasons.append("用户消息长度>80 字 +0.10")

    promise_hits = [word for word in _PROMISE_WORDS if word in user_text]
    if promise_hits:
        importance += 0.2
        reasons.append("承诺类词(" + "/".join(promise_hits) + ") +0.20")

    emotion_hits = [word for word in _EMOTION_WORDS if word in user_text]
    if emotion_hits:
        importance += 0.1
        reasons.append("情绪词(" + "/".join(emotion_hits) + ") +0.10")

    if _is_pure_greeting(user_text):
        importance -= 0.2
        reasons.append("纯寒暄 -0.20")

    if payload.get("citation_blocked"):
        importance += 0.15
        reasons.append("引用审查拦截 +0.15")

    clamped = max(IMPORTANCE_MIN, min(IMPORTANCE_MAX, importance))
    if abs(clamped - importance) > 1e-9:
        reasons.append(f"clamp→{clamped:.2f}")
    return round(clamped, 2), "; ".join(reasons)


def _lengths_similar(first: str, second: str) -> bool:
    """Return whether two texts are close enough in length for a merge.

    两条内容长度差不超过较长者的 20% 才算「长度相近」。
    """
    len_a = len(first or "")
    len_b = len(second or "")
    longest = max(len_a, len_b)
    if longest == 0:
        return False
    return abs(len_a - len_b) <= longest * _SEMANTIC_DEDUP_LENGTH_RATIO


def _find_exact_duplicate(character_id: str, normalised: str) -> dict | None:
    """Return the live entry whose normalised content matches exactly.

    在同角色的存活条目里找规范化内容完全一致的那一条。
    """
    for entry in state.memory.values():
        if entry.get("character_id") != character_id:
            continue
        if entry.get("deleted_at") or entry.get("archived"):
            continue
        if _normalise_content(entry.get("content")) == normalised:
            return entry
    return None


def _find_semantic_duplicate(
    character_id: str,
    record: dict,
    *,
    threshold: float,
) -> dict | None:
    """Return the most similar live entry above ``threshold`` (or ``None``).

    在同角色存活条目里找余弦相似度最高、超过阈值且长度相近的那一条。
    """
    embedding = record.get("embedding")
    if not embedding:
        return None
    best: tuple[float, dict] | None = None
    for entry in state.memory.values():
        if entry.get("id") == record.get("id"):
            continue
        if entry.get("character_id") != character_id:
            continue
        if entry.get("deleted_at") or entry.get("archived"):
            continue
        other = entry.get("embedding")
        if not other:
            continue
        if not _lengths_similar(
            str(record.get("content") or ""), str(entry.get("content") or "")
        ):
            continue
        similarity = _cosine_similarity(list(embedding), list(other))
        if similarity <= threshold:
            continue
        if best is None or similarity > best[0]:
            best = (similarity, entry)
    return best[1] if best else None


def _merge_duplicates(keeper: dict, loser: dict, *, now: int) -> dict:
    """Archive ``loser`` into ``keeper`` (design §3.7 duplicate merge).

    合并重复：保留重要性高的一条，另一条标 ``archived`` +
    ``archived_reason="duplicate"``，并把被合并条目的 ``source_ref_id``
    （缺失时用条目 id）记进保留条目的 ``merged_from``。
    """
    loser["archived"] = True
    loser["archived_reason"] = "duplicate"
    loser["updated_at"] = now
    state.memory[loser["id"]] = loser
    _index_remove_entry(loser["id"])
    merged_from = keeper.setdefault("merged_from", [])
    reference = loser.get("source_ref_id") or loser.get("id")
    if reference and reference not in merged_from:
        merged_from.append(reference)
    reinforce(keeper, now=now)
    keeper["updated_at"] = now
    state.memory[keeper["id"]] = keeper
    return keeper


def mark_expired(entry_id: str, *, now: int | None = None) -> dict | None:
    """Mark a long-term memory entry as expired (design §3.8).

    把一条长期记忆标记为过期：``expired_at`` 置为当前时间后它不再进入
    ``load_context``，但仍保留在列表里可恢复。只有 ``type="long"`` 的条目
    可以标记过期，否则抛 :class:`MemoryValidationError`（``code`` 稳定）。
    找不到条目返回 ``None``。
    """
    record = state.memory.get(entry_id)
    if record is None:
        return None
    if (record.get("type") or "short") != "long":
        raise MemoryValidationError(
            "只有长期记忆可以标记过期",
            code="not_long_term_memory",
            param="entry_id",
        )
    ts = int(now if now is not None else now_ts())
    record["expired_at"] = ts
    record["updated_at"] = ts
    state.memory[entry_id] = record
    return record


def restore(entry_id: str, *, now: int | None = None) -> dict | None:
    """Clear ``expired_at`` so the entry participates in context again.

    恢复一条过期记忆：清掉 ``expired_at``，下一轮 ``load_context`` 重新纳入。
    找不到条目返回 ``None``。
    """
    record = state.memory.get(entry_id)
    if record is None:
        return None
    record["expired_at"] = None
    record["updated_at"] = int(now if now is not None else now_ts())
    state.memory[entry_id] = record
    return record


def record_dialogue(
    character_id: str,
    user_text: str,
    assistant_text: str,
    *,
    source_ref_id: str | None = None,
    importance: float | None = None,
    tags: list[str] | None = None,
    citation_blocked: bool = False,
    importance_reason: str | None = None,
) -> dict:
    """Write a dialogue memory entry after a conversation.

    写入一条对话记忆（设计 §3.7）。

    * 重要性：``importance`` 显式给出时按它（``importance_reason`` 可一并
      传入）；否则调用 :func:`score_importance` 按规则打分并写
      ``importance_reason``。
    * 去重：规范化内容命中已有条目时改为 :func:`reinforce` 已有条目，不再新建；
      向量余弦超过 ``character_memory_config.dedup_semantic_threshold`` 且内容
      长度相近时合并，保留重要性高的一条，另一条归档为 ``duplicate``。
    * 清理：顺带跑一次软删除清理（节流到 60 秒一次）。

    Returns the stored entry — the newly created one, the reinforced duplicate,
    or the keeper when a semantic merge happened.
    返回落库条目：新建的那条、被强化的重复条目，或语义合并后保留的那条。
    """
    _maybe_purge()
    ts = now_ts()
    user_snip = (user_text or "").strip()[:200]
    assistant_snip = (assistant_text or "").strip()[:200]
    content = f"[对话] 用户: {user_snip or '（空）'} | 助手: {assistant_snip or '（空）'}"

    if importance is None:
        importance_f, reason = score_importance(
            {
                "character_id": character_id,
                "user_text": user_text or "",
                "assistant_text": assistant_text or "",
                "content": content,
                "source": "dialogue",
                "citation_blocked": citation_blocked,
            }
        )
    else:
        importance_f = round(
            max(IMPORTANCE_MIN, min(IMPORTANCE_MAX, float(importance))), 4
        )
        reason = importance_reason or "explicit"

    duplicate = _find_exact_duplicate(character_id, _normalise_content(content))
    if duplicate is not None:
        reinforce(duplicate, now=ts)
        duplicate["updated_at"] = ts
        state.memory[duplicate["id"]] = duplicate
        return duplicate

    record = create(
        {
            "character_id": character_id,
            "type": "short",
            "content": content,
            "importance": importance_f,
            "importance_reason": reason,
            "decay_score": 1.0,
            "source": "dialogue",
            "source_ref_id": source_ref_id,
            "tags": list(tags or ["dialogue"]),
        }
    )

    try:
        threshold = float(
            memory_config_stub.get(character_id).get("dedup_semantic_threshold", 0.92)
        )
    except Exception:  # noqa: BLE001 — a bad config falls back to the default
        threshold = 0.92
    semantic_duplicate = _find_semantic_duplicate(
        character_id, record, threshold=threshold
    )
    if semantic_duplicate is None:
        return record
    if float(semantic_duplicate.get("importance") or 0.0) >= float(
        record.get("importance") or 0.0
    ):
        keeper, loser = semantic_duplicate, record
    else:
        keeper, loser = record, semantic_duplicate
    return _merge_duplicates(keeper, loser, now=ts)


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
            _index_remove_entry(key)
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
    入口清理真正执行一次。向量索引注册表也在这里清空 —— 它与
    ``state.memory`` 的生命周期绑定，测试重置内存后旧索引必须一起作废。
    """
    global _INSTALLED, _last_purge_at
    _INSTALLED = False
    _last_purge_at = None
    with _INDEX_REGISTRY_LOCK:
        _INDEXES.clear()
        _INDEX_REBUILDING.clear()
    _LAST_RECALL_STATS.update({"scanned": 0, "candidates": 0, "indexed": 0})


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
        _index_add_entry(record)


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
            # 设计 §3.8：标记过期（expired_at）的长期记忆不进上下文，但保留可恢复。
            and not entry.get("expired_at")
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
        # 过期的长期记忆同样不进上下文（短期条目不会带 expired_at）。
        if entry.get("expired_at"):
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
    "DEFAULT_IMPORTANCE_SCORE",
    "IMPORTANCE_MIN",
    "IMPORTANCE_MAX",
    "SOFT_DELETE_RETENTION_SECONDS",
    "DEFAULT_VISIBILITY",
    "VISIBILITY_VALUES",
    "MemoryValidationError",
    "score_importance",
    "normalise_content",
    "mark_expired",
    "restore",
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
    # 向量索引（设计 §3.5）
    "last_recall_stats",
    "index_status",
    "build_index_now",
    "rebuild_index",
    # A5.4 cross-link
    "COMPRESS_DECAY_THRESHOLD",
    "COMPRESS_IMPORTANCE_THRESHOLD",
    "compress_for_overload",
    "install_overload_handler",
]
