"""Relative performance guards for the memory vector index (design §3.5).

记忆向量索引的相对性能守卫（设计 §3.5）。

这里不按机器绝对时间做硬断言 —— 那只能在特定机器上成立，换一台就红。
断言的是机制的结构事实：

* 索引路径真正参与业务打分的候选是 ``top_k * 3``，与记忆总量无关；
* 线性回退路径的候选数等于全部条目数；
* 两者之比随数据量增长（200 → 800 条时索引候选不变）。

装了 ``hnswlib`` 时再补一条相对耗时对比（索引调用 vs 线性调用），没有
依赖就跳过。
"""

from __future__ import annotations

import time

import pytest

from xijian_api.memory import vector_index as vector_index_mod
from xijian_api.stubs import embedding as embedding_stub
from xijian_api.stubs import memory as memory_stub


_DIMENSIONS = 16


class _WideTableEmbedder:
    """Wide deterministic embedder backed by an explicit content → vector table.

    宽维度确定性嵌入桩：内容到向量的显式表，便于构造可预测的相似度梯度。
    """

    def __init__(self, dimensions: int = _DIMENSIONS) -> None:
        self._dimensions = dimensions
        self.table: dict[str, list[float]] = {}

    def dimensions(self) -> int:
        return self._dimensions

    def embed(self, texts, *, model_id=None):  # noqa: ANN001 - duck-typed backend
        return [list(self.table.get(text, [0.0] * self._dimensions)) for text in texts]


@pytest.fixture
def embedder(monkeypatch):
    """Install the wide embedder with a 查询 query vector.

    安装宽维度嵌入桩，并把查询向量固定到第一根轴。
    """
    backend = _WideTableEmbedder()
    backend.table["查询"] = [1.0] + [0.0] * (_DIMENSIONS - 1)
    monkeypatch.setattr(
        embedding_stub, "get_embedding_backend", lambda *a, **kw: backend
    )
    memory_stub.reset_for_testing()
    yield backend
    memory_stub.reset_for_testing()


def _seed(embedder: _WideTableEmbedder, character_id: str, count: int) -> None:
    """Create ``count`` long-term entries whose similarity decreases with index.

    创建 ``count`` 条长期记忆，相似度随序号递减（importance 相同、长期不
    衰减，打分排序等价于向量相似度排序）。
    """
    for index in range(count):
        content = f"item-{index}"
        ramp = index * 1e-4
        embedder.table[content] = [1.0] + [ramp] * (_DIMENSIONS - 1)
        memory_stub.create(
            {
                "character_id": character_id,
                "type": "long",
                "content": content,
                "importance": 0.5,
            }
        )


def test_index_scores_three_times_top_k_candidates(embedder, tmp_path, monkeypatch):
    """索引路径打分的候选是 top_k*3；线性路径打分全部 N 条。"""
    monkeypatch.setenv("XIJIAN_MEMORY_INDEX_DIR", str(tmp_path))
    character_id = "char_perf"
    total = 300
    _seed(embedder, character_id, total)
    built = memory_stub.build_index_now(character_id)
    assert built["built"] is True
    assert built["entry_count"] == total

    indexed = memory_stub.recall_search(
        character_id=character_id, query="查询", top_k=5, bump_access=False
    )
    indexed_stats = memory_stub.last_recall_stats()
    assert indexed_stats["indexed"] == 1
    assert indexed_stats["scanned"] == total
    assert indexed_stats["candidates"] == 15
    assert len(indexed) == 5

    original = memory_stub._get_index
    memory_stub._get_index = lambda cid: None  # 强制线性路径
    try:
        linear = memory_stub.recall_search(
            character_id=character_id, query="查询", top_k=5, bump_access=False
        )
        linear_stats = memory_stub.last_recall_stats()
    finally:
        memory_stub._get_index = original

    assert linear_stats["indexed"] == 0
    assert linear_stats["candidates"] == total
    assert {hit["entry"]["id"] for hit in indexed} == {
        hit["entry"]["id"] for hit in linear
    }
    # 候选缩减比：300 / 15 = 20x；给足余量只断言一个数量级。
    assert linear_stats["candidates"] / indexed_stats["candidates"] >= 10


def test_index_candidates_do_not_grow_with_dataset(embedder, tmp_path, monkeypatch):
    """数据量翻四倍，索引候选仍是 top_k*3（线性路径跟着涨）。"""
    monkeypatch.setenv("XIJIAN_MEMORY_INDEX_DIR", str(tmp_path))
    small, large = "char_small", "char_large"
    _seed(embedder, small, 200)
    _seed(embedder, large, 800)
    memory_stub.build_index_now(small)
    memory_stub.build_index_now(large)

    memory_stub.recall_search(
        character_id=small, query="查询", top_k=5, bump_access=False
    )
    small_stats = memory_stub.last_recall_stats()
    memory_stub.recall_search(
        character_id=large, query="查询", top_k=5, bump_access=False
    )
    large_stats = memory_stub.last_recall_stats()

    assert small_stats["candidates"] == 15
    assert large_stats["candidates"] == 15
    assert large_stats["scanned"] == 800


@pytest.mark.skipif(
    not vector_index_mod.hnsw_available(), reason="hnswlib 未安装，跳过耗时对比"
)
def test_hnsw_search_faster_than_linear_scan(embedder, tmp_path, monkeypatch):
    """装了 hnswlib 时，索引检索应明显快于全量线性打分（相对比）。"""
    monkeypatch.setenv("XIJIAN_MEMORY_INDEX_DIR", str(tmp_path))
    character_id = "char_hnsw_perf"
    total = 2000
    _seed(embedder, character_id, total)
    memory_stub.build_index_now(character_id)

    def _time_recall(monkeypatch_target: bool) -> float:
        if monkeypatch_target:
            original = memory_stub._get_index
            memory_stub._get_index = lambda cid: None
            try:
                started = time.perf_counter()
                for _ in range(3):
                    memory_stub.recall_search(
                        character_id=character_id,
                        query="查询",
                        top_k=5,
                        bump_access=False,
                    )
                return time.perf_counter() - started
            finally:
                memory_stub._get_index = original
        started = time.perf_counter()
        for _ in range(3):
            memory_stub.recall_search(
                character_id=character_id, query="查询", top_k=5, bump_access=False
            )
        return time.perf_counter() - started

    indexed_elapsed = _time_recall(False)
    linear_elapsed = _time_recall(True)
    assert indexed_elapsed < linear_elapsed * 0.9
