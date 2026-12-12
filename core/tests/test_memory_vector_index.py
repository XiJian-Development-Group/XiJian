"""Tests for the memory vector index and citation records (design §3.5 / §3.6).

记忆向量索引与引用落库的测试（设计 §3.5 / §3.6）。

覆盖：

* ``VectorIndex`` 的基本增删查、L2 归一化 + 内积、快照往返（HNSW / 暴力）、
  头部比对（模型 / 维度 / 条目数）与后台重建期间 ``search`` 返回 ``None``；
* ``memory.recall_search`` 走索引时结果与全量线性路径一致，关键词命中不被
  向量候选截断，软删 / 归档 / private 过滤在索引路径下同样成立；
* 写入 / 更新 / 删除的增量索引同步；
* 模型 / 维度变化触发 ``rebuild_needed``、期间回退线性路径、重算嵌入后
  恢复索引；
* ``citations.record_citations`` 的落库、类型校验与 FIFO 裁剪，以及
  ``chat._record_recall_citations`` 的收尾接线。
"""

from __future__ import annotations

import hashlib
import logging
import time

import pytest

from xijian_api.ai.base import BackendUnavailable
from xijian_api.memory import vector_index as vector_index_mod
from xijian_api.stubs import chat as chat_stub
from xijian_api.stubs import citations as citations_stub
from xijian_api.stubs import embedding as embedding_stub
from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import state
from xijian_api.utils.time import now_ts


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_index(tmp_path, monkeypatch):
    """Point snapshots at a temp dir and clear the process-wide registry.

    指向临时目录并清空进程内索引注册表，保证用例之间不串。
    """
    monkeypatch.setenv("XIJIAN_MEMORY_INDEX_DIR", str(tmp_path / "index"))
    memory_stub.reset_for_testing()
    yield
    memory_stub.reset_for_testing()


class _VectorEmbedder:
    """Deterministic embedder: explicit table first, hashed vector otherwise.

    确定性嵌入桩：表里有的文本返回指定向量，其余按内容哈希生成固定向量。
    """

    def __init__(self, dimensions: int = 4) -> None:
        self._dimensions = dimensions
        self.table: dict[str, list[float]] = {}

    def dimensions(self) -> int:
        return self._dimensions

    def embed(self, texts, *, model_id=None):  # noqa: ANN001 - duck-typed backend
        out: list[list[float]] = []
        for text in texts:
            if text in self.table:
                out.append([float(v) for v in self.table[text]])
                continue
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            out.append(
                [digest[i] / 255.0 + 0.01 for i in range(self._dimensions)]
            )
        return out


@pytest.fixture
def embedder(monkeypatch):
    """Install a deterministic embedding backend and return it.

    安装确定性嵌入后端并返回实例。
    """
    backend = _VectorEmbedder(4)
    monkeypatch.setattr(
        embedding_stub, "get_embedding_backend", lambda *a, **kw: backend
    )
    return backend


def _make_entries(
    embedder: _VectorEmbedder,
    character_id: str,
    count: int,
    *,
    importance: float = 0.5,
    entry_type: str = "long",
) -> list[dict]:
    """Create ``count`` semantic entries with descending similarity to 查询.

    创建 ``count`` 条语义条目，与「查询」的相似度随序号递减。
    """
    records: list[dict] = []
    for index in range(count):
        content = f"entry-{index}"
        embedder.table[content] = [1.0, index * 0.05, 0.0, 0.0]
        records.append(
            memory_stub.create(
                {
                    "character_id": character_id,
                    "type": entry_type,
                    "content": content,
                    "importance": importance,
                }
            )
        )
    embedder.table["查询"] = [1.0, 0.0, 0.0, 0.0]
    return records


def _ids(hits: list[dict]) -> list[str]:
    return [hit["entry"]["id"] for hit in hits]


# ---------------------------------------------------------------------------
# VectorIndex — unit behaviour
# ---------------------------------------------------------------------------


def test_index_search_orders_by_similarity_and_normalises(tmp_path):
    """L2 归一化后内积等价余弦：排第一的永远是最近的向量。"""
    index = vector_index_mod.VectorIndex("char_a", 3, "m1", directory=tmp_path)
    index.add("near", [5.0, 0.0, 0.0])     # 未归一化，长度 5
    index.add("adjacent", [0.9, 0.1, 0.0])
    index.add("far", [0.0, 1.0, 0.0])

    hits = index.search([1.0, 0.0, 0.0], k=3)
    assert hits is not None
    assert [entry_id for entry_id, _ in hits] == ["near", "adjacent", "far"]
    assert hits[0][1] == pytest.approx(1.0, abs=1e-6)


def test_index_remove_excludes_entry(tmp_path):
    """移除的条目不再出现在检索结果里。"""
    index = vector_index_mod.VectorIndex("char_a", 3, "m1", directory=tmp_path)
    index.add("a", [1.0, 0.0, 0.0])
    index.add("b", [0.0, 1.0, 0.0])
    assert index.remove("a") is True

    hits = index.search([1.0, 0.0, 0.0], k=5)
    assert hits is not None
    assert [entry_id for entry_id, _ in hits] == ["b"]
    assert index.remove("a") is False


def test_index_add_wrong_dimension_raises(tmp_path):
    """维度与索引不符的写入抛 VectorIndexError，并带稳定错误码。"""
    index = vector_index_mod.VectorIndex("char_a", 3, "m1", directory=tmp_path)
    index.add("ok", [1.0, 0.0, 0.0])
    with pytest.raises(vector_index_mod.VectorIndexError) as excinfo:
        index.add("bad", [1.0, 0.0])
    assert excinfo.value.code == "dimension_mismatch"


def test_snapshot_round_trip_fallback(tmp_path, monkeypatch):
    """暴力后端（无 hnswlib）的快照能原样加载回来。"""
    monkeypatch.setattr(vector_index_mod, "_hnswlib", None)
    index = vector_index_mod.VectorIndex("char_snap", 4, "m1", directory=tmp_path)
    index.add("a", [1.0, 0.0, 0.0, 0.0])
    index.add("b", [0.0, 1.0, 0.0, 0.0])
    header = index.snapshot()
    assert header["entry_count"] == 2
    assert (tmp_path / "memory_char_snap.json").exists()

    loaded = vector_index_mod.VectorIndex("char_snap", 4, "m1", directory=tmp_path)
    assert loaded.load() is True
    assert loaded.header["embedding_model"] == "m1"
    assert loaded.header["dimensions"] == 4
    assert loaded.entry_count == 2
    hits = loaded.search([1.0, 0.0, 0.0, 0.0], k=2)
    assert hits is not None and hits[0][0] == "a"


def test_snapshot_round_trip_hnsw(tmp_path):
    """装了 hnswlib 时二进制快照同样能加载（缺依赖则跳过）。"""
    if not vector_index_mod.hnsw_available():
        pytest.skip("hnswlib not installed")
    index = vector_index_mod.VectorIndex("char_hnsw", 4, "m1", directory=tmp_path)
    index.add("a", [1.0, 0.0, 0.0, 0.0])
    index.add("b", [0.0, 1.0, 0.0, 0.0])
    index.snapshot()
    assert (tmp_path / "memory_char_hnsw.hnsw").exists()

    loaded = vector_index_mod.VectorIndex("char_hnsw", 4, "m1", directory=tmp_path)
    assert loaded.load() is True
    hits = loaded.search([1.0, 0.0, 0.0, 0.0], k=2)
    assert hits is not None and hits[0][0] == "a"


def test_needs_rebuild_on_model_change(tmp_path):
    """快照头部记录的模型与当前后端不一致 → rebuild_needed，检索停用。"""
    index = vector_index_mod.VectorIndex("char_m", 4, "old-model", directory=tmp_path)
    index.add("a", [1.0, 0.0, 0.0, 0.0])
    index.snapshot()

    loaded = vector_index_mod.VectorIndex("char_m", 4, "new-model", directory=tmp_path)
    assert loaded.load() is True
    assert loaded.needs_rebuild("new-model", 4, 1) is True
    assert "embedding_model_changed" in loaded.rebuild_reason
    assert loaded.rebuild_needed is True
    assert loaded.is_ready() is False
    assert loaded.search([1.0, 0.0, 0.0, 0.0], k=1) is None


def test_needs_rebuild_on_dimension_and_count_change(tmp_path):
    """维度或条目数与快照不一致同样触发重建。"""
    index = vector_index_mod.VectorIndex("char_d", 4, "m1", directory=tmp_path)
    index.add("a", [1.0, 0.0, 0.0, 0.0])
    index.snapshot()

    loaded = vector_index_mod.VectorIndex("char_d", 7, "m1", directory=tmp_path)
    assert loaded.load() is True
    assert loaded.needs_rebuild("m1", 7, 1) is True
    assert "dimensions_changed" in loaded.rebuild_reason

    count_mismatch = vector_index_mod.VectorIndex(
        "char_d", 4, "m1", directory=tmp_path
    )
    assert count_mismatch.load() is True
    assert count_mismatch.needs_rebuild("m1", 4, 5) is True
    assert "entry_count_changed" in count_mismatch.rebuild_reason


def test_rebuild_is_background_and_search_returns_none_until_done(
    tmp_path, monkeypatch
):
    """重建期间 search 返回 None（调用方走旧路径），完成后恢复。"""
    index = vector_index_mod.VectorIndex("char_rb", 3, "m1", directory=tmp_path)
    index.build([
        {"id": "a", "embedding": [1.0, 0.0, 0.0]},
        {"id": "b", "embedding": [0.0, 1.0, 0.0]},
    ])

    original = index._rebuild_worker

    def slow_worker(collected, model, dimensions):
        time.sleep(0.05)
        original(collected, model, dimensions)

    monkeypatch.setattr(index, "_rebuild_worker", slow_worker)
    assert index.rebuild([
        {"id": "a", "embedding": [1.0, 0.0, 0.0]},
        {"id": "b", "embedding": [0.0, 1.0, 0.0]},
        {"id": "c", "embedding": [0.0, 0.0, 1.0]},
    ]) is True

    status = index.rebuild_status()
    assert status["state"] == "rebuilding"
    assert index.search([1.0, 0.0, 0.0], k=3) is None

    assert index.wait_for_rebuild(5.0) is True
    hits = index.search([1.0, 0.0, 0.0], k=3)
    assert hits is not None
    assert {entry_id for entry_id, _ in hits} == {"a", "b", "c"}
    assert index.rebuild_status()["state"] == "ready"


def test_index_disabled_env_short_circuits(monkeypatch, embedder):
    """XIJIAN_MEMORY_VECTOR_INDEX=0 时彻底不建索引，召回走线性路径。"""
    monkeypatch.setenv("XIJIAN_MEMORY_VECTOR_INDEX", "0")
    memory_stub.create(
        {"character_id": "char_off", "content": "查询", "type": "long"}
    )
    memory_stub.recall_search(character_id="char_off", query="查询", top_k=3)
    stats = memory_stub.last_recall_stats()
    assert stats["indexed"] == 0
    assert memory_stub.index_status("char_off") is None


# ---------------------------------------------------------------------------
# recall_search integration — parity with the linear path
# ---------------------------------------------------------------------------


def test_recall_matches_linear_when_index_ready(embedder):
    """索引路径与全量线性路径返回的 top-k 集合一致（允许顺序差异）。"""
    character_id = "char_parity"
    _make_entries(embedder, character_id, 40)
    built = memory_stub.build_index_now(character_id)
    assert built["built"] is True and built["entry_count"] == 40

    indexed = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=5, bump_access=False
    )
    indexed_stats = memory_stub.last_recall_stats()
    assert indexed_stats["indexed"] == 1
    # 40 条里只给 top_k*3 = 15 条候选打分。
    assert indexed_stats["candidates"] == 15

    original_get_index = memory_stub._get_index
    memory_stub._get_index = lambda cid: None  # 强制线性路径
    try:
        linear = memory_stub.recall_search(
            character_id=character_id, query="查询", top_k=5, bump_access=False
        )
        linear_stats = memory_stub.last_recall_stats()
    finally:
        memory_stub._get_index = original_get_index

    assert linear_stats["indexed"] == 0
    assert linear_stats["candidates"] == 40
    assert _ids(indexed) == _ids(linear)


def test_keyword_hit_survives_index_pruning(embedder):
    """关键词命中不在向量候选里时也要保留（与旧行为一致）。"""
    character_id = "char_kw"
    _make_entries(embedder, character_id, 40)
    # 关键词条目的向量落在第三轴，与查询轴正交；查询文本是它的子串，
    # 所以它只能靠关键词进结果，进不了向量 top-15 候选。
    embedder.table["我喜欢冰淇淋"] = [0.0, 0.0, 1.0, 0.0]
    keyword_entry = memory_stub.create(
        {
            "character_id": character_id,
            "type": "long",
            "content": "我喜欢冰淇淋",
            "importance": 0.9,
        }
    )
    memory_stub.build_index_now(character_id)

    hits = memory_stub.recall_search(
        character_id=character_id, query="冰淇淋", top_k=5, bump_access=False
    )
    assert keyword_entry["id"] in _ids(hits)
    assert hits[0]["entry"]["id"] == keyword_entry["id"]


def test_first_recall_loads_matching_snapshot(embedder):
    """重启后首次召回直接加载条目数匹配的快照，不触发重建。"""
    character_id = "char_load"
    _make_entries(embedder, character_id, 5)
    built = memory_stub.build_index_now(character_id)
    assert built["built"] is True and built["entry_count"] == 5

    # 模拟进程重启：只清进程内注册表，快照文件保留在临时目录里。
    memory_stub.reset_for_testing()
    assert memory_stub.index_status(character_id) is None

    hits = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=3, bump_access=False
    )
    assert hits
    assert memory_stub.last_recall_stats()["indexed"] == 1
    status = memory_stub.index_status(character_id) or {}
    assert status["state"] == "ready"
    assert status["rebuild_needed"] is False
    assert status["entry_count"] == 5


def test_index_path_respects_deleted_and_archived(embedder):
    """索引里残留的已删除 / 已归档 id 不会出现在召回结果里。"""
    character_id = "char_hidden"
    records = _make_entries(embedder, character_id, 6)
    memory_stub.build_index_now(character_id)

    # 直接改状态，模拟「索引还没收到删除通知」的陈旧候选。
    records[0]["deleted_at"] = now_ts()
    records[1]["archived"] = True
    state.memory[records[0]["id"]] = records[0]
    state.memory[records[1]["id"]] = records[1]

    hits = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=10, bump_access=False
    )
    returned = set(_ids(hits))
    assert records[0]["id"] not in returned
    assert records[1]["id"] not in returned


def test_index_path_respects_private_visibility(embedder):
    """private 条目只对角色本人可见。"""
    owner = "char_owner"
    _make_entries(embedder, owner, 3)
    embedder.table["私有秘密"] = [1.0, 0.0, 0.0, 0.0]
    private = memory_stub.create(
        {
            "character_id": owner,
            "type": "long",
            "content": "私有秘密",
            "importance": 0.9,
            "visibility": "private",
        }
    )
    memory_stub.build_index_now(owner)

    own_hits = memory_stub.recall_search(
        character_id=owner, query="查询", top_k=5, bump_access=False
    )
    assert private["id"] in _ids(own_hits)

    other_hits = memory_stub.recall_search(
        character_id="char_stranger", query="查询", top_k=5, bump_access=False
    )
    assert private["id"] not in _ids(other_hits)


def test_create_and_delete_update_index_incrementally(embedder):
    """写入 / 软删除后索引计数同步变化，不需要整次重建。"""
    character_id = "char_inc"
    _make_entries(embedder, character_id, 3)
    memory_stub.build_index_now(character_id)
    assert memory_stub.index_status(character_id)["entry_count"] == 3

    embedder.table["新记忆"] = [1.0, 0.0, 0.0, 0.0]
    created = memory_stub.create(
        {
            "character_id": character_id,
            "type": "long",
            "content": "新记忆",
            "importance": 0.8,
        }
    )
    assert memory_stub.index_status(character_id)["entry_count"] == 4
    hits = memory_stub.recall_search(
        character_id=character_id, query="新记忆", top_k=2, bump_access=False
    )
    assert created["id"] in _ids(hits)

    assert memory_stub.delete(created["id"]) is True
    assert memory_stub.index_status(character_id)["entry_count"] == 3


def test_update_reembeds_and_reindexes(embedder):
    """改内容时重算向量、替换索引里的旧向量，召回按新内容命中。"""
    character_id = "char_upd"
    embedder.table["旧内容"] = [0.0, 1.0, 0.0, 0.0]
    record = memory_stub.create(
        {
            "character_id": character_id,
            "type": "long",
            "content": "旧内容",
            "importance": 0.6,
        }
    )
    memory_stub.build_index_now(character_id)
    assert memory_stub.index_status(character_id)["entry_count"] == 1

    embedder.table["新内容"] = [1.0, 0.0, 0.0, 0.0]
    embedder.table["查询"] = [1.0, 0.0, 0.0, 0.0]
    memory_stub.update(record["id"], {"content": "新内容"})
    assert memory_stub.index_status(character_id)["entry_count"] == 1

    hits = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=3, bump_access=False
    )
    assert _ids(hits)[0] == record["id"]
    assert hits[0]["score"] > 0.0


def test_dimension_change_triggers_reembed_and_rebuild(embedder, monkeypatch):
    """维度变化：标 rebuild_needed、期间走线性，重算后索引恢复可用。"""
    character_id = "char_dims"
    _make_entries(embedder, character_id, 4)
    memory_stub.build_index_now(character_id)
    assert (memory_stub.index_status(character_id) or {})["dimensions"] == 4

    # 换一个 6 维后端，模拟「换了嵌入模型 / 维度」。
    wider = _VectorEmbedder(6)
    for index in range(4):
        wider.table[f"entry-{index}"] = [1.0, index * 0.05, 0.0, 0.0, 0.0, 0.0]
    wider.table["查询"] = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    monkeypatch.setattr(
        embedding_stub, "get_embedding_backend", lambda *a, **kw: wider
    )

    # 触发一次召回：签名不符 → 标 rebuild_needed、返回线性结果。
    hits = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=3, bump_access=False
    )
    assert hits  # 旧路径仍然给结果
    assert memory_stub.last_recall_stats()["indexed"] == 0

    # 等后台重算 + 重建完成（reembed 路径；可能已由召回触发）。
    memory_stub.rebuild_index(character_id, reembed=True, wait=True)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        status = memory_stub.index_status(character_id) or {}
        if status.get("state") == "ready" and not status.get("rebuild_needed"):
            break
        time.sleep(0.02)

    status = memory_stub.index_status(character_id) or {}
    assert status["dimensions"] == 6
    assert status["state"] == "ready"
    assert status["entry_count"] == 4
    for entry in state.memory.values():
        if entry.get("character_id") != character_id:
            continue
        assert len(entry["embedding"]) == 6

    memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=3, bump_access=False
    )
    assert memory_stub.last_recall_stats()["indexed"] == 1


def test_model_change_marks_rebuild_needed_and_falls_back(embedder, monkeypatch):
    """模型标签变化：索引标脏并回退线性，结果仍与关键词路径一致。"""
    character_id = "char_model"
    records = _make_entries(embedder, character_id, 5)
    memory_stub.build_index_now(character_id)
    assert (memory_stub.index_status(character_id) or {})["state"] == "ready"

    # 重建线程在本用例里不真的跑：断言的是「标脏 + 本次回退」这条同步行为。
    monkeypatch.setattr(
        memory_stub, "_spawn_index_rebuild", lambda *a, **kw: False
    )
    monkeypatch.setattr(
        memory_stub, "_embedding_signature", lambda: ("other-model", 4)
    )
    hits = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=3, bump_access=False
    )
    assert hits
    assert memory_stub.last_recall_stats()["indexed"] == 0
    status = memory_stub.index_status(character_id) or {}
    assert status["rebuild_needed"] is True
    assert "embedding_signature_changed" in status["reason"]

    # 没有任何记忆的自然语言匹配时，关键词路径仍能命中（行为与旧路径一致）。
    keyword_hits = memory_stub.recall_search(
        character_id=character_id, query="entry-0", top_k=3, bump_access=False
    )
    assert records[0]["id"] in _ids(keyword_hits)


def test_query_embedding_failure_logs_debug(caplog):
    """查询嵌入失败不再静默：DEBUG 日志里留一条原因。"""

    def _boom(*a, **kw):
        raise BackendUnavailable("no embedding backend")

    original = embedding_stub.get_embedding_backend
    embedding_stub.get_embedding_backend = _boom  # type: ignore[assignment]
    try:
        memory_stub.create(
            {"character_id": "char_nolog", "content": "冰淇淋", "type": "long"}
        )
        with caplog.at_level(logging.DEBUG, logger="xijian_api.memory"):
            memory_stub.recall_search(
                character_id="char_nolog", query="冰淇淋", top_k=2
            )
    finally:
        embedding_stub.get_embedding_backend = original  # type: ignore[assignment]

    assert any(
        "query embedding failed" in record.getMessage() for record in caplog.records
    )


# ---------------------------------------------------------------------------
# Citation records (design §3.6)
# ---------------------------------------------------------------------------


def test_record_citations_persists_records():
    """引用记录落进 memory_citations，字段与设计一致。"""
    result = citations_stub.record_citations(
        response_id="chat_abc",
        session_id="sess_1",
        character_id="char_cit",
        entry_ids=["mem_1", "mem_2"],
        kinds=["direct", "inferred"],
    )
    assert result["recorded"] == 2
    assert result["pruned"] == 0

    stored = [
        citation
        for citation in state.memory_citations.values()
        if citation["response_id"] == "chat_abc"
    ]
    assert {c["entry_id"] for c in stored} == {"mem_1", "mem_2"}
    assert {c["citation_kind"] for c in stored} == {"direct", "inferred"}
    assert all(c["character_id"] == "char_cit" for c in stored)
    assert all(c["session_id"] == "sess_1" for c in stored)
    assert all(c["id"].startswith("cit_") and len(c["id"]) == 16 for c in stored)
    assert all(isinstance(c["created_at"], int) for c in stored)


def test_record_citations_requires_response_id():
    """没有 response_id 的引用记录没有审计意义，直接拒绝。"""
    with pytest.raises(citations_stub.CitationValidationError) as excinfo:
        citations_stub.record_citations(response_id="", entry_ids=["mem_1"])
    assert excinfo.value.code == "invalid_response_id"


def test_record_citations_rejects_unknown_kind():
    """未知引用类型抛校验错误，错误码稳定。"""
    with pytest.raises(citations_stub.CitationValidationError) as excinfo:
        citations_stub.record_citations(
            response_id="chat_x", entry_ids=["mem_1"], kinds=["made-up"]
        )
    assert excinfo.value.code == "invalid_citation_kind"


def test_record_citations_kind_list_length_must_match():
    """kinds 列表长度与 entry_ids 不一致时拒绝。"""
    with pytest.raises(citations_stub.CitationValidationError):
        citations_stub.record_citations(
            response_id="chat_x", entry_ids=["a", "b"], kinds=["direct"]
        )


def test_record_citations_fifo_prunes_oldest(monkeypatch):
    """每角色超过上限时按写入顺序裁掉最旧的记录。"""
    monkeypatch.setattr(citations_stub, "MAX_CITATIONS_PER_CHARACTER", 5)
    character_id = "char_fifo"

    first = citations_stub.record_citations(
        response_id="chat_1",
        character_id=character_id,
        entry_ids=["a", "b", "c"],
    )
    second = citations_stub.record_citations(
        response_id="chat_2",
        character_id=character_id,
        entry_ids=["d", "e", "f", "g"],
    )
    assert second["pruned"] == 2

    remaining = citations_stub.list_citations(character_id=character_id, limit=50)
    remaining_ids = {citation["id"] for citation in remaining}
    assert len(remaining) == 5
    # 最早两条（a / b）被裁掉，后来的都还在。
    assert first["citation_ids"][0] not in remaining_ids
    assert first["citation_ids"][1] not in remaining_ids
    assert first["citation_ids"][2] in remaining_ids
    assert set(second["citation_ids"]).issubset(remaining_ids)


def test_list_citations_newest_first():
    """列表按新到旧返回，可按 response_id 过滤。"""
    citations_stub.record_citations(
        response_id="chat_old", character_id="char_list", entry_ids=["a"], now=100
    )
    citations_stub.record_citations(
        response_id="chat_new", character_id="char_list", entry_ids=["b"], now=200
    )
    rows = citations_stub.list_citations(character_id="char_list")
    assert [row["response_id"] for row in rows] == ["chat_new", "chat_old"]

    filtered = citations_stub.list_citations(response_id="chat_old")
    assert [row["entry_id"] for row in filtered] == ["a"]


def test_chat_pipeline_records_citations():
    """chat 收尾接线：工具引用记 direct，上下文注入记 inferred。"""
    response = {
        "id": "chat_pipe",
        "xijian": {
            "recall": {"citations": ["mem_direct"]},
            "context": {"long_term_ids": ["mem_long"], "short_term_ids": ["mem_short"]},
        },
    }
    result = chat_stub._record_recall_citations(
        response, character_id="char_pipe", session_id="sess_pipe"
    )
    assert result is not None and result["recorded"] == 3

    rows = citations_stub.list_citations(response_id="chat_pipe")
    kinds = {row["entry_id"]: row["citation_kind"] for row in rows}
    assert kinds == {
        "mem_direct": "direct",
        "mem_long": "inferred",
        "mem_short": "inferred",
    }


def test_chat_pipeline_skips_citations_when_nothing_recalled():
    """没有引用也没有上下文注入时不写记录。"""
    result = chat_stub._record_recall_citations(
        {"id": "chat_empty", "xijian": {}}, character_id="char_empty"
    )
    assert result is None
    assert citations_stub.list_citations(response_id="chat_empty") == []
