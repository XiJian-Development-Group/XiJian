"""Local vector index for memory recall — HNSW with a brute-force fallback.

记忆召回的本地向量索引（设计 §3.5）。

设计目标：把 ``recall_search`` 里对全部记忆逐条算余弦的 O(N) 工作量，换成
「近似最近邻取候选 + 现有打分公式精排」。索引只在进程内使用，落盘只是一个
重启后能直接加载的快照，不引入任何外部服务。

Design goals
------------
* **Optional ANN.**  ``hnswlib`` 可用时用 HNSW（内积空间，向量写入前 L2
  归一化，内积等价余弦）。没装 ``hnswlib`` 时回退暴力检索（有 numpy 用
  numpy，否则纯 Python）——行为一致，只是慢。
* **Snapshot + rebuild.**  快照文件写到 ``CORE_ROOT/memory_<id>.hnsw``
  （HNSW 二进制）与 ``memory_<id>.meta.json``（头部 + id→label 映射）；
  暴力后端写 ``memory_<id>.json``（头部 + 归一化向量）。加载时把头部里的
  ``embedding_model`` / ``dimensions`` / ``entry_count`` 与调用方给的当前
  值比对，不一致就标 ``rebuild_needed``，由调用方触发重建。
* **Non-blocking rebuild.**  :meth:`VectorIndex.rebuild` 起 daemon 线程重建；
  重建期间 :meth:`VectorIndex.search` 返回 ``None``，调用方走自己的旧路径
  （全量余弦 / 关键词），请求不被阻塞。

The index never raises into the recall path: every failure mode (missing
module, corrupt snapshot, dimension mismatch) degrades to ``search() is
None`` so the caller falls back to the legacy linear scoring.

线程模型
--------
所有读写都由实例内的 ``RLock`` 串行化。重建线程先收集条目快照再构建，
构建完成后在锁内一次性换掉旧的内部结构，因此 ``search`` 要么看到旧索引，
要么看到新索引，不会看到半成品。
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from xijian_api.utils.time import now_ts

_LOGGER = logging.getLogger("xijian_api.memory")

#: 可选依赖：numpy 让暴力回退走向量化；hnswlib 提供近似最近邻。
#: Optional dependencies; both are absent-tolerant.
try:  # pragma: no cover - 依赖可用性随环境变化
    import numpy as _numpy
except Exception:  # noqa: BLE001 — 缺 numpy 不是错误
    _numpy = None

try:  # pragma: no cover - 依赖可用性随环境变化
    import hnswlib as _hnswlib
except Exception:  # noqa: BLE001 — 缺 hnswlib 不是错误
    _hnswlib = None


#: 快照格式版本。加载到不认识的版本按「没有快照」处理，交给重建。
#: Snapshot format version; unknown versions are treated as absent.
SNAPSHOT_VERSION = 1

#: 索引目录覆盖（测试用）。默认是 ``CORE_ROOT``，即数据库文件所在目录。
#: Override the index directory (tests).  Default: CORE_ROOT.
ENV_INDEX_DIR = "XIJIAN_MEMORY_INDEX_DIR"

#: 总开关。``0`` 关闭索引，召回完全走旧路径。
#: Master switch; ``0`` disables indexing entirely.
ENV_ENABLED = "XIJIAN_MEMORY_VECTOR_INDEX"

#: HNSW 查询时的 ef（候选队列长度）。越大越准越慢；64 对几千条记忆足够。
#: HNSW ``ef`` for queries — accuracy/speed knob.
DEFAULT_EF = 64

#: HNSW 构建参数（M / ef_construction），与常见默认值一致。
#: HNSW build parameters.
DEFAULT_M = 16
DEFAULT_EF_CONSTRUCTION = 200


class VectorIndexError(RuntimeError):
    """Vector-index misuse (e.g. adding a vector with the wrong dimension).

    向量索引用法错误（例如写入维度不符的向量）。携带稳定的 ``code`` 便于
    上层区分「实现写错了」与「依赖缺失导致的降级」。
    """

    def __init__(self, message: str, *, code: str = "vector_index_error") -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Environment / helpers
# ---------------------------------------------------------------------------


def index_enabled() -> bool:
    """Return whether the vector index is enabled (env ``XIJIAN_MEMORY_VECTOR_INDEX``).

    返回向量索引是否启用。默认启用；显式写 ``0`` 时完全走旧路径。
    """
    return (os.environ.get(ENV_ENABLED) or "1").strip() != "0"


def hnsw_available() -> bool:
    """Whether ``hnswlib`` could be imported.

    是否可用 hnswlib。导入失败只是回退暴力后端，不算错误。
    """
    return _hnswlib is not None


def numpy_available() -> bool:
    """Whether ``numpy`` could be imported.

    是否可用 numpy（暴力后端的向量化路径）。
    """
    return _numpy is not None


def default_index_dir() -> Path:
    """Resolve the directory snapshots live in.

    解析快照目录：``XIJIAN_MEMORY_INDEX_DIR`` > 数据库文件所在目录
    （即 ``CORE_ROOT``）。索引与数据库放在一起，备份/迁移时不会分家。
    """
    override = os.environ.get(ENV_INDEX_DIR)
    if override:
        return Path(override).expanduser()
    from xijian_api import store

    # ``store._db_path()`` 是存储层解析路径的唯一入口（含 XIJIAN_DB_PATH /
    # XIJIAN_DATA_DIR 两档覆盖），这里复用它，避免两套解析逻辑漂移。
    return Path(store._db_path()).expanduser().parent


def _safe_name(character_id: str) -> str:
    """Turn a character id into a filesystem-safe stem.

    把角色 id 变成文件名安全的主干：只留 ASCII 字母数字、``-``、``_``，
    其余替换成 ``_``。角色 id 通常是 ``char_xxx``，但导入的数据什么都可能。
    """
    cleaned = [
        ch if (ch.isalnum() and ch.isascii()) or ch in {"-", "_"} else "_"
        for ch in str(character_id)
    ]
    name = "".join(cleaned).strip("_")
    return name or "unknown"


def _normalise(vector: Iterable[float]) -> list[float]:
    """L2-normalise ``vector``; an all-zero vector stays zero.

    对向量做 L2 归一化。全零向量保持全零（内积为 0，本来就相似度为零）。
    """
    values = [float(v) for v in vector]
    norm = math.sqrt(sum(v * v for v in values))
    if norm <= 0.0:
        return [0.0 for _ in values]
    return [v / norm for v in values]


def _dot(left: list[float], right: list[float]) -> float:
    """Inner product of two equal-length vectors (pure-Python path).

    两个等长向量的内积（纯 Python 路径）。numpy 存在时由调用方走向量化。
    """
    return sum(x * y for x, y in zip(left, right))


def _atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (tmp file + ``os.replace``).

    原子写入：先写同目录临时文件再 ``os.replace``，进程中途被杀不会留下
    半个 JSON 快照被下一次启动当成有效数据。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _collect_vectors(items: Iterable[Any]) -> list[tuple[str, list[float]]]:
    """Pull ``(entry_id, embedding)`` pairs out of memory records.

    从记忆记录里挑出可进索引的 ``(id, 向量)``。只看 ``id`` 与 ``embedding``；
    可见性 / 软删除 / 归档过滤由调用方完成（那是业务规则，不属于索引）。
    """
    collected: list[tuple[str, list[float]]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entry_id = item.get("id")
        vector = item.get("embedding")
        if not entry_id or not isinstance(vector, (list, tuple)) or not vector:
            continue
        try:
            collected.append((str(entry_id), [float(v) for v in vector]))
        except (TypeError, ValueError):
            continue
    return collected


# ---------------------------------------------------------------------------
# VectorIndex
# ---------------------------------------------------------------------------


class VectorIndex:
    """One character's vector index (HNSW or brute force).

    单个角色的向量索引。构造参数描述期望的嵌入形状；:meth:`load` /
    :meth:`build` / :meth:`add` 之后 :meth:`search` 才可用。

    Parameters
    ----------
    character_id:
        角色 id，同时决定快照文件名。
    dimensions:
        期望维度。``0`` 表示未知，由第一次写入 / 构建的向量长度推断。
    model:
        生成向量所用嵌入模型的标签（``memory`` 条目上的 ``embedding_model``
        同源）。与当前后端不一致时上层会触发重建。
    directory:
        快照目录覆盖（测试用）。缺省走 :func:`default_index_dir`。
    """

    def __init__(
        self,
        character_id: str,
        dimensions: int,
        model: str | None,
        *,
        directory: str | Path | None = None,
    ) -> None:
        self.character_id = str(character_id)
        self.dimensions = int(dimensions or 0)
        self.model = model
        self._directory = Path(directory).expanduser() if directory is not None else None

        self._lock = threading.RLock()
        self._ready = False
        self.rebuild_needed = False
        self.rebuild_reason = ""

        #: ``"hnsw"`` or ``"brute"`` — which backend currently answers searches.
        self._backend = "hnsw" if _hnswlib is not None else "brute"

        self._id_to_label: dict[str, int] = {}
        self._label_to_id: dict[int, str] = {}
        self._next_label = 0
        self._hnsw: Any = None
        self._hnsw_capacity = 0
        #: Brute backend storage (normalised vectors).  Empty in hnsw mode.
        self._vectors: dict[str, list[float]] = {}

        self._header: dict[str, Any] = {}
        self._last_saved_at: float = 0.0
        self._dirty = False

        self._rebuilding = False
        self._rebuild_thread: threading.Thread | None = None
        self._rebuild_started_at: int | None = None
        self._rebuild_finished_at: int | None = None
        self._rebuild_error: str | None = None

    # -- paths ---------------------------------------------------------

    def _stem(self) -> Path:
        directory = self._directory or default_index_dir()
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"memory_{_safe_name(self.character_id)}"

    def _hnsw_path(self) -> Path:
        return Path(str(self._stem()) + ".hnsw")

    def _meta_path(self) -> Path:
        return Path(str(self._stem()) + ".meta.json")

    def _json_path(self) -> Path:
        return Path(str(self._stem()) + ".json")

    # -- introspection -------------------------------------------------

    @property
    def entry_count(self) -> int:
        """Number of vectors currently held by the index.

        当前索引里的向量条数。
        """
        with self._lock:
            return len(self._id_to_label)

    @property
    def header(self) -> dict[str, Any]:
        """Snapshot header read by :meth:`load` (empty when never loaded).

        :meth:`load` 读到的快照头部（没加载过时是空字典）。
        """
        with self._lock:
            return dict(self._header)

    def is_ready(self) -> bool:
        """Whether :meth:`search` can answer right now.

        现在能否检索：已加载/已构建、没有待重建标记、也没有正在重建。
        """
        with self._lock:
            return self._ready and not self.rebuild_needed and not self._rebuilding

    def mark_rebuild_needed(self, reason: str) -> None:
        """Flag the index as stale; :meth:`search` will keep returning ``None``.

        标记索引需要重建。标记之后 ``search`` 一律返回 ``None``，调用方走
        旧路径，直到重建完成。
        """
        with self._lock:
            self.rebuild_needed = True
            self.rebuild_reason = reason or self.rebuild_reason or "stale"

    def needs_rebuild(
        self,
        model: str | None,
        dimensions: int,
        entry_count: int | None = None,
    ) -> bool:
        """Compare the snapshot header against the caller's current expectations.

        把快照头部与当前嵌入签名 / 条目数比对，不一致时置
        ``rebuild_needed`` 并返回 ``True``。

        比对三个信号：``embedding_model``、``dimensions``、``entry_count``。
        头部缺失也算不一致（快照是空文件或旧版本）。
        """
        with self._lock:
            reasons: list[str] = []
            header = self._header or {}
            if not header:
                reasons.append("missing_snapshot")
            else:
                snap_model = header.get("embedding_model")
                if snap_model != model:
                    reasons.append("embedding_model_changed")
                snap_dims = int(header.get("dimensions") or 0)
                if dimensions and snap_dims and int(dimensions) != snap_dims:
                    reasons.append("dimensions_changed")
                if entry_count is not None:
                    snap_count = int(header.get("entry_count") or 0)
                    if int(entry_count) != snap_count:
                        reasons.append("entry_count_changed")
            if reasons:
                self.rebuild_needed = True
                self.rebuild_reason = ",".join(reasons)
            return bool(reasons)

    def rebuild_status(self) -> dict[str, Any]:
        """Return a small status dict for diagnostics / UI.

        返回索引状态（供诊断与「记忆索引重建中」提示使用）。
        """
        with self._lock:
            if self._rebuilding:
                state = "rebuilding"
            elif self._rebuild_error:
                state = "failed"
            elif self._ready:
                state = "ready"
            else:
                state = "idle"
            return {
                "character_id": self.character_id,
                "backend": self._backend,
                "state": state,
                "entry_count": len(self._id_to_label),
                "dimensions": self.dimensions,
                "embedding_model": self.model,
                "rebuild_needed": bool(self.rebuild_needed),
                "reason": self.rebuild_reason,
                "started_at": self._rebuild_started_at,
                "finished_at": self._rebuild_finished_at,
                "error": self._rebuild_error,
            }

    # -- construction --------------------------------------------------

    def build(
        self,
        items: Iterable[Any],
        *,
        model: str | None = None,
        dimensions: int | None = None,
    ) -> int:
        """(Re)build the index synchronously from memory records.

        同步重建：用记忆记录里的 ``embedding`` 重建整个索引并落盘，返回索引
        条数。维度不匹配的向量被跳过（记 debug），不会让整次重建失败。

        ``model`` / ``dimensions`` 给定时一并更新索引头 —— 嵌入后端在运行期
        换了模型时，重建后的索引才算与当前后端一致。
        """
        return self._build_pairs(
            _collect_vectors(items), model=model, dimensions=dimensions
        )

    def _build_pairs(
        self,
        collected: list[tuple[str, list[float]]],
        *,
        model: str | None = None,
        dimensions: int | None = None,
    ) -> int:
        """Build from already-collected ``(entry_id, vector)`` pairs (lock safe).

        用已收集好的 ``(id, 向量)`` 重建。rebuild 线程先收集一次快照，
        不能再经过 :func:`_collect_vectors`（那会把这些元组当成记录丢掉）。
        """
        with self._lock:
            if model is not None:
                self.model = model
            if dimensions:
                self.dimensions = int(dimensions)
            if not self.dimensions and collected:
                self.dimensions = len(collected[0][1])
            dims = self.dimensions
            entries = [(eid, vec) for eid, vec in collected if not dims or len(vec) == dims]
            if dims and len(entries) != len(collected):
                _LOGGER.debug(
                    "memory index %s: skipped %d vectors with mismatched dimensions",
                    self.character_id,
                    len(collected) - len(entries),
                )
            self._install_locked(entries)
            self._ready = bool(entries)
            self.rebuild_needed = False
            self.rebuild_reason = ""
            self._rebuild_error = None
            self._dirty = True
            try:
                self.snapshot()
            except Exception as exc:  # noqa: BLE001 — 落盘失败不影响进程内检索
                _LOGGER.warning(
                    "memory index %s: snapshot failed after build: %s",
                    self.character_id,
                    exc,
                )
            return len(self._id_to_label)

    def rebuild(
        self,
        items: Iterable[Any],
        *,
        model: str | None = None,
        dimensions: int | None = None,
        wait: bool = False,
    ) -> bool:
        """Rebuild in a daemon thread; ``search`` returns ``None`` until done.

        后台线程重建。重建期间 ``search`` 返回 ``None``，调用方走旧路径，
        请求不被阻塞。已经在重建时返回 ``False``（不排队第二次）。

        ``model`` / ``dimensions`` 给定时一并更新索引头（嵌入后端换模型的
        场景）；``wait=True`` 只给测试用：等线程结束后返回。
        """
        collected = _collect_vectors(items)
        with self._lock:
            if self._rebuilding:
                return False
            self._rebuilding = True
            self._ready = False
            self._rebuild_started_at = now_ts()
            self._rebuild_finished_at = None
            self._rebuild_error = None
        thread = threading.Thread(
            target=self._rebuild_worker,
            args=(collected, model, dimensions),
            name=f"memory-index-{self.character_id}",
            daemon=True,
        )
        self._rebuild_thread = thread
        thread.start()
        if wait:
            thread.join()
        return True

    def _rebuild_worker(
        self,
        collected: list[tuple[str, list[float]]],
        model: str | None,
        dimensions: int | None,
    ) -> None:
        error: str | None = None
        try:
            self._build_pairs(collected, model=model, dimensions=dimensions)
        except Exception as exc:  # noqa: BLE001 — 重建失败要落状态，不许静默
            error = str(exc) or exc.__class__.__name__
            _LOGGER.warning(
                "memory index %s: background rebuild failed: %s",
                self.character_id,
                error,
            )
        with self._lock:
            self._rebuilding = False
            self._rebuild_finished_at = now_ts()
            if error is not None:
                self._rebuild_error = error
                self._ready = False
                self.rebuild_needed = True
                self.rebuild_reason = self.rebuild_reason or "rebuild_failed"

    def wait_for_rebuild(self, timeout: float | None = None) -> bool:
        """Wait for the in-flight rebuild thread (tests / shutdown).

        等待正在进行的重建结束，返回是否已不在重建中。``timeout`` 为 ``None``
        时一直等到线程结束。
        """
        thread = self._rebuild_thread
        if thread is not None:
            thread.join(timeout)
        with self._lock:
            return not self._rebuilding

    def _install_locked(self, entries: list[tuple[str, list[float]]]) -> None:
        """Swap in a fresh backend built from ``entries`` (lock held).

        在锁内用给定向量换掉整个后端。HNSW 可用时批量建图，否则存归一化
        向量供暴力检索。
        """
        is_hnsw = _hnswlib is not None
        labels: dict[str, int] = {}
        hnsw = None
        vectors: dict[str, list[float]] = {}
        capacity = max(len(entries) + 1024, 1024)

        if is_hnsw:
            try:
                hnsw = _hnswlib.Index(space="ip", dim=self.dimensions)
                hnsw.init_index(
                    max_elements=capacity,
                    ef_construction=DEFAULT_EF_CONSTRUCTION,
                    M=DEFAULT_M,
                )
                hnsw.set_ef(DEFAULT_EF)
            except Exception as exc:  # noqa: BLE001 — 建图失败回退暴力
                _LOGGER.warning(
                    "memory index %s: hnsw init failed (%s); using brute force",
                    self.character_id,
                    exc,
                )
                hnsw = None

        next_label = 0
        if hnsw is not None and entries:
            units = [_normalise(vec) for _, vec in entries]
            ids = list(range(len(entries)))
            try:
                hnsw.add_items(units, ids)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "memory index %s: hnsw bulk add failed (%s); using brute force",
                    self.character_id,
                    exc,
                )
                hnsw = None
        if hnsw is not None:
            for entry_id, _ in entries:
                labels[entry_id] = next_label
                next_label += 1
            self._backend = "hnsw"
            self._vectors = {}
            self._hnsw = hnsw
            self._hnsw_capacity = capacity
        else:
            for entry_id, vec in entries:
                labels[entry_id] = next_label
                vectors[entry_id] = _normalise(vec)
                next_label += 1
            self._backend = "brute"
            self._vectors = vectors
            self._hnsw = None
            self._hnsw_capacity = 0

        self._id_to_label = labels
        self._label_to_id = {label: entry_id for entry_id, label in labels.items()}
        self._next_label = next_label

    # -- incremental updates ------------------------------------------

    def add(self, entry_id: str, vector: Iterable[float]) -> bool:
        """Add or replace one vector.

        写入或替换一条向量。维度与索引不一致时抛 :class:`VectorIndexError`；
        调用方（memory stub）应在写入前自己过滤，这条异常只用于抓实现写错。
        """
        if not entry_id:
            return False
        try:
            values = [float(v) for v in vector]
        except (TypeError, ValueError) as exc:
            raise VectorIndexError(
                f"memory index {self.character_id}: non-numeric vector for {entry_id}",
                code="invalid_vector",
            ) from exc
        if not values:
            return False
        with self._lock:
            if self.dimensions and len(values) != self.dimensions:
                raise VectorIndexError(
                    f"memory index {self.character_id}: expected "
                    f"{self.dimensions} dimensions, got {len(values)}",
                    code="dimension_mismatch",
                )
            if not self.dimensions:
                self.dimensions = len(values)
            unit = _normalise(values)
            if entry_id in self._id_to_label:
                self._remove_locked(entry_id)
            label = self._next_label
            self._next_label += 1
            if self._hnsw is not None:
                try:
                    self._ensure_hnsw_capacity_locked()
                    self._hnsw.add_items([unit], [label])
                except Exception as exc:  # noqa: BLE001 — 增量写坏就把索引停用
                    _LOGGER.warning(
                        "memory index %s: hnsw add failed (%s); index disabled "
                        "until rebuild",
                        self.character_id,
                        exc,
                    )
                    self._hnsw = None
                    self._backend = "brute"
                    self._vectors = {}
                    self._ready = False
                    self.rebuild_needed = True
                    self.rebuild_reason = "hnsw_add_failed"
                    return False
                self._id_to_label[entry_id] = label
                self._label_to_id[label] = entry_id
            else:
                self._id_to_label[entry_id] = label
                self._label_to_id[label] = entry_id
                self._vectors[entry_id] = unit
            self._ready = True
            self._dirty = True
            return True

    def remove(self, entry_id: str) -> bool:
        """Remove one vector (soft-delete / archive / hard pop).

        移除一条向量。HNSW 用 ``mark_deleted`` 打墓碑（图结构不重建），
        检索结果按 label 映射过滤掉墓碑。
        """
        with self._lock:
            return self._remove_locked(entry_id)

    def _remove_locked(self, entry_id: str) -> bool:
        label = self._id_to_label.pop(entry_id, None)
        existed = label is not None
        if label is not None:
            self._label_to_id.pop(label, None)
            if self._hnsw is not None:
                try:
                    self._hnsw.mark_deleted(label)
                except Exception:  # noqa: BLE001 — 墓碑失败只会让检索多滤一次
                    pass
        if self._vectors.pop(entry_id, None) is not None:
            existed = True
        if existed:
            self._dirty = True
        return existed

    def _ensure_hnsw_capacity_locked(self) -> None:
        """Grow the HNSW element capacity when the next add would overflow.

        HNSW 的容量是预分配的，写入前按需扩容（倍增），避免每次 ``add`` 都
        重新分配整张图。
        """
        if self._hnsw is None:
            return
        needed = len(self._id_to_label) + 1
        if needed <= self._hnsw_capacity:
            return
        new_capacity = max(needed, self._hnsw_capacity * 2, 1024)
        self._hnsw.resize_index(new_capacity)
        self._hnsw_capacity = new_capacity

    # -- search --------------------------------------------------------

    def search(self, vector: Iterable[float], k: int = 10) -> list[tuple[str, float]] | None:
        """Return up to ``k`` ``(entry_id, similarity)`` pairs, nearest first.

        返回至多 ``k`` 条 ``(entry_id, 相似度)``，按相似度降序。

        返回 ``None`` 表示「这个索引现在不能用」——未就绪、正在重建、待重建、
        维度不符或查询向量为空。调用方据此走旧的全量检索，行为与今天一致。
        """
        with self._lock:
            if not self._ready or self.rebuild_needed or self._rebuilding:
                return None
            if not vector:
                return None
            try:
                query = _normalise([float(v) for v in vector])
            except (TypeError, ValueError):
                return None
            if self.dimensions and len(query) != self.dimensions:
                return None
            limit = max(1, int(k or 1))
            if self._hnsw is not None:
                return self._search_hnsw_locked(query, limit)
            return self._search_brute_locked(query, limit)

    def _search_hnsw_locked(self, query: list[float], k: int) -> list[tuple[str, float]] | None:
        try:
            count = int(self._hnsw.get_current_count())
            if count <= 0:
                return []
            labels, distances = self._hnsw.knn_query([query], k=min(k, count))
        except Exception as exc:  # noqa: BLE001 — 查询失败就交给旧路径
            _LOGGER.warning(
                "memory index %s: hnsw query failed: %s", self.character_id, exc
            )
            return None
        out: list[tuple[str, float]] = []
        for label, distance in zip(list(labels[0]), list(distances[0])):
            entry_id = self._label_to_id.get(int(label))
            if entry_id is None:
                continue  # 墓碑（已删除）
            out.append((entry_id, 1.0 - float(distance)))
            if len(out) >= k:
                break
        return out

    def _search_brute_locked(self, query: list[float], k: int) -> list[tuple[str, float]]:
        if not self._vectors:
            return []
        entry_ids = list(self._vectors.keys())
        if _numpy is not None:
            matrix = _numpy.asarray(
                [self._vectors[entry_id] for entry_id in entry_ids], dtype=_numpy.float32
            )
            query_vec = _numpy.asarray(query, dtype=_numpy.float32)
            sims = matrix @ query_vec
            order = _numpy.argsort(-sims)[:k]
            return [(entry_ids[int(i)], float(sims[int(i)])) for i in order]
        scored = sorted(
            ((_dot(query, vec), entry_id) for entry_id, vec in self._vectors.items()),
            reverse=True,
        )
        return [(entry_id, float(score)) for score, entry_id in scored[:k]]

    # -- persistence ---------------------------------------------------

    def load(self) -> bool:
        """Load a snapshot from disk; return whether one was usable.

        从磁盘加载快照，返回是否可用。优先 HNSW 二进制（hnswlib 在场且文件
        存在），否则 JSON 快照（暴力后端写的）。两处都缺或损坏时返回
        ``False``，上层据此触发重建。
        """
        try:
            meta_path = self._meta_path()
            json_path = self._json_path()
            hnsw_path = self._hnsw_path()

            metadata: dict[str, Any] | None = None
            if meta_path.exists():
                metadata = json.loads(meta_path.read_text(encoding="utf-8"))
            elif json_path.exists():
                metadata = json.loads(json_path.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                return False
            if int(metadata.get("version") or 0) != SNAPSHOT_VERSION:
                return False

            labels = {
                str(key): int(value)
                for key, value in (metadata.get("labels") or {}).items()
            }
            dims = int(metadata.get("dimensions") or 0)

            if (
                _hnswlib is not None
                and hnsw_path.exists()
                and labels
                and dims > 0
            ):
                hnsw = _hnswlib.Index(space="ip", dim=dims)
                hnsw.load_index(
                    str(hnsw_path), max_elements=max(len(labels) + 1024, 1024)
                )
                hnsw.set_ef(DEFAULT_EF)
                with self._lock:
                    self._hnsw = hnsw
                    self._backend = "hnsw"
                    self.dimensions = dims
                    self.model = metadata.get("embedding_model")
                    self._header = metadata
                    self._id_to_label = labels
                    self._label_to_id = {
                        label: entry_id for entry_id, label in labels.items()
                    }
                    self._next_label = max(labels.values(), default=-1) + 1
                    self._vectors = {}
                    self._hnsw_capacity = max(len(labels) + 1024, 1024)
                    self._ready = True
                return True

            if json_path.exists():
                payload = json.loads(json_path.read_text(encoding="utf-8"))
                raw_vectors = payload.get("vectors") or {}
                payload_dims = int(payload.get("dimensions") or 0)
                vectors: dict[str, list[float]] = {}
                for entry_id, raw in raw_vectors.items():
                    if not isinstance(raw, list) or not raw:
                        continue
                    try:
                        values = [float(v) for v in raw]
                    except (TypeError, ValueError):
                        continue
                    if payload_dims and len(values) != payload_dims:
                        continue
                    vectors[str(entry_id)] = _normalise(values)
                if not vectors:
                    return False
                with self._lock:
                    self.dimensions = payload_dims or len(next(iter(vectors.values())))
                    self.model = payload.get("embedding_model")
                    self._header = payload
                    self._vectors = vectors
                    self._backend = "brute"
                    self._hnsw = None
                    self._id_to_label = {
                        entry_id: index for index, entry_id in enumerate(vectors)
                    }
                    self._label_to_id = {
                        label: entry_id for entry_id, label in self._id_to_label.items()
                    }
                    self._next_label = len(vectors)
                    self._ready = True
                return True
            return False
        except Exception as exc:  # noqa: BLE001 — 快照坏了就当没有，交给重建
            _LOGGER.warning(
                "memory index %s: failed to load snapshot: %s", self.character_id, exc
            )
            return False

    def snapshot(self) -> dict[str, Any]:
        """Persist the current index and return its header.

        把当前索引落盘并返回头部。HNSW 后端写 ``.hnsw`` + ``.meta.json``，
        暴力后端写 ``.json``（含归一化向量）。
        """
        with self._lock:
            meta: dict[str, Any] = {
                "version": SNAPSHOT_VERSION,
                "character_id": self.character_id,
                "embedding_model": self.model,
                "dimensions": self.dimensions,
                "entry_count": len(self._id_to_label),
                "labels": dict(self._id_to_label),
                "backend": self._backend,
                "saved_at": now_ts(),
            }
            _atomic_write_text(self._meta_path(), json.dumps(meta, ensure_ascii=False))
            if self._backend == "hnsw" and self._hnsw is not None:
                tmp = Path(str(self._hnsw_path()) + ".tmp")
                self._hnsw.save_index(str(tmp))
                os.replace(tmp, self._hnsw_path())
                # 旧 JSON 快照属于暴力后端，留着会挡住下次「hnsw 缺失时重建」
                # 的判定，删掉它。
                json_path = self._json_path()
                if json_path.exists():
                    try:
                        json_path.unlink()
                    except OSError:
                        pass
            else:
                payload = {**meta, "vectors": dict(self._vectors)}
                _atomic_write_text(
                    self._json_path(), json.dumps(payload, ensure_ascii=False)
                )
            self._header = meta
            self._last_saved_at = time.monotonic()
            self._dirty = False
            return meta

    def save_if_due(self, min_interval: float = 30.0) -> bool:
        """Snapshot at most once per ``min_interval`` seconds when dirty.

        增量写入后按最小间隔落盘一次：每次 ``add`` 都全量写快照的代价是
        O(N)，高频对话下不可接受；重启时条目数对不上会触发重建，正确性
        不依赖这份快照的实时性。
        """
        with self._lock:
            if not self._dirty:
                return False
            if time.monotonic() - self._last_saved_at < max(0.0, min_interval):
                return False
            dirty = self._dirty
        if not dirty:
            return False
        try:
            self.snapshot()
            return True
        except Exception as exc:  # noqa: BLE001 — 落盘失败不影响检索
            _LOGGER.warning(
                "memory index %s: snapshot failed: %s", self.character_id, exc
            )
            return False

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        status = self.rebuild_status()
        return (
            f"<VectorIndex {self.character_id} backend={status['backend']} "
            f"state={status['state']} entries={status['entry_count']} "
            f"dims={status['dimensions']}>"
        )


__all__ = [
    "DEFAULT_EF",
    "DEFAULT_EF_CONSTRUCTION",
    "DEFAULT_M",
    "ENV_ENABLED",
    "ENV_INDEX_DIR",
    "SNAPSHOT_VERSION",
    "VectorIndex",
    "VectorIndexError",
    "default_index_dir",
    "hnsw_available",
    "index_enabled",
    "numpy_available",
]
