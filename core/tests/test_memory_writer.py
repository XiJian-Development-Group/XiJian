"""异步记忆写入器（设计 §3.7）的用例。

Covers: non-blocking enqueue, dedup keys, the queue-full drop policy,
flush-to-disk, the synchronous fallback switch, worker resilience and the
automatic consolidation check.
"""

from __future__ import annotations

import time

import pytest

from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import memory_config as memory_config_stub
from xijian_api.stubs import memory_writer as writer

CHAR = "char_yuki"


@pytest.fixture(autouse=True)
def _clean_writer(monkeypatch):
    """每个用例前后都复位写入器，避免 worker 线程跨用例串状态。"""
    monkeypatch.setenv("XIJIAN_MEMORY_WRITER", "1")
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE", "0")
    writer.reset_for_testing()
    yield
    writer.reset_for_testing()


def test_enqueue_does_not_block_on_a_slow_write(monkeypatch):
    """异步入队不等待嵌入：慢写入 0.5 秒，入队必须在 200ms 内返回。"""
    calls: list[tuple] = []

    def _slow_record(*args, **kwargs):
        time.sleep(0.5)
        calls.append(args)
        return {"id": "mem_slow"}

    monkeypatch.setattr(memory_stub, "record_dialogue", _slow_record)

    started = time.monotonic()
    job_id = writer.enqueue(
        {"character_id": CHAR, "user_text": "晚安", "assistant_text": "晚安呀"}
    )
    elapsed = time.monotonic() - started

    assert elapsed < 0.2, f"enqueue blocked for {elapsed:.3f}s"
    assert job_id.startswith("mw_")
    assert writer.flush(5.0) is True
    assert len(calls) == 1
    assert writer.status()["counters"]["processed"] == 1


def test_duplicate_payload_is_queued_only_once(monkeypatch):
    """dedup_key 命中时同一内容只留一条排队作业，返回同一个 job_id。"""
    monkeypatch.setattr(writer, "_AUTOSTART", False)
    calls: list[tuple] = []

    def _record(*args, **kwargs):
        calls.append(args)
        return {"id": "mem_x"}

    monkeypatch.setattr(memory_stub, "record_dialogue", _record)

    first = writer.enqueue(
        {"character_id": CHAR, "user_text": "重复  内容", "assistant_text": "好"}
    )
    second = writer.enqueue(
        {"character_id": CHAR, "user_text": "重复 内容", "assistant_text": "好"}
    )

    assert first == second
    assert writer.status()["pending"] == 1
    assert writer.status()["counters"]["deduped"] == 1

    monkeypatch.setattr(writer, "_AUTOSTART", True)
    writer._ensure_worker()
    assert writer.flush(5.0) is True
    assert len(calls) == 1


def test_queue_full_drops_the_oldest_low_importance_job(monkeypatch):
    """队列满时丢最旧的低重要性作业，并记一条 WARNING 可见记录。"""
    monkeypatch.setattr(writer, "_AUTOSTART", False)

    low_importance_job: str | None = None
    for index in range(writer.QUEUE_MAXSIZE):
        job_id = writer.enqueue(
            {
                "character_id": CHAR,
                "user_text": f"排队消息 {index}",
                "assistant_text": "好",
                "importance": 0.2 if index == 0 else 0.9,
            }
        )
        if index == 0:
            low_importance_job = job_id

    assert writer.status()["queue_size"] == writer.QUEUE_MAXSIZE
    assert writer.status()["pending"] == writer.QUEUE_MAXSIZE

    writer.enqueue(
        {
            "character_id": CHAR,
            "user_text": "新来的消息",
            "assistant_text": "好",
            "importance": 0.5,
        }
    )
    status = writer.status()
    assert status["counters"]["dropped"] == 1
    assert status["last_dropped"] is not None
    assert status["last_dropped"]["job_id"] == low_importance_job
    assert status["last_dropped"]["importance"] == 0.2
    # 低重要性那条被换出去，新作业补进来，队列长度保持上限。
    assert status["queue_size"] == writer.QUEUE_MAXSIZE
    assert status["pending"] == writer.QUEUE_MAXSIZE

    monkeypatch.setattr(
        memory_stub, "record_dialogue", lambda *a, **k: {"id": "mem_q"}
    )
    monkeypatch.setattr(writer, "_AUTOSTART", True)
    writer._ensure_worker()
    assert writer.flush(10.0) is True


def test_incoming_lowest_importance_job_is_dropped(monkeypatch):
    """新作业比队列里所有作业都不值钱时，丢新作业而不是挤掉旧的。"""
    monkeypatch.setattr(writer, "_AUTOSTART", False)
    for index in range(writer.QUEUE_MAXSIZE):
        writer.enqueue(
            {
                "character_id": CHAR,
                "user_text": f"高价值消息 {index}",
                "assistant_text": "好",
                "importance": 0.9,
            }
        )

    incoming = writer.enqueue(
        {
            "character_id": CHAR,
            "user_text": "不重要的一句话",
            "assistant_text": "好",
            "importance": 0.1,
        }
    )
    status = writer.status()
    assert status["last_dropped"]["job_id"] == incoming
    assert status["queue_size"] == writer.QUEUE_MAXSIZE


def test_flush_persists_the_dialogue_entry():
    """flush 结束后记忆真的落盘：能通过 list_all 查到，计数器递增。"""
    marker = "异步写入探针：下周三的约定"
    writer.enqueue(
        {"character_id": CHAR, "user_text": marker, "assistant_text": "记住了"}
    )

    assert writer.flush(10.0) is True
    contents = [entry.get("content") or "" for entry in memory_stub.list_all(character_id=CHAR)]
    assert any(marker in content for content in contents)

    status = writer.status()
    assert status["queue_size"] == 0
    assert status["pending"] == 0
    assert status["counters"]["processed"] >= 1


def test_disabled_writer_writes_synchronously(monkeypatch):
    """XIJIAN_MEMORY_WRITER=0 时入队直接同步落盘（测试与旧行为）。"""
    monkeypatch.setenv("XIJIAN_MEMORY_WRITER", "0")

    writer.enqueue(
        {"character_id": CHAR, "user_text": "同步探针：记得喝水", "assistant_text": "好"}
    )

    assert writer.status()["counters"]["sync_writes"] == 1
    contents = [entry.get("content") or "" for entry in memory_stub.list_all(character_id=CHAR)]
    assert any("同步探针" in content for content in contents)


def test_worker_survives_a_failing_job(monkeypatch):
    """一条作业抛异常只记失败，后面的作业照常处理。"""
    calls = {"count": 0}

    def _flaky(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("boom")
        return {"id": "mem_ok"}

    monkeypatch.setattr(memory_stub, "record_dialogue", _flaky)

    writer.enqueue({"character_id": CHAR, "user_text": "第一条", "assistant_text": "a"})
    writer.enqueue({"character_id": CHAR, "user_text": "第二条", "assistant_text": "b"})

    assert writer.flush(5.0) is True
    status = writer.status()
    assert status["counters"]["failed"] == 1
    assert status["counters"]["processed"] == 1
    assert "boom" in (status["last_error"] or "")


def test_worker_is_a_single_daemon_thread():
    """同一个世代只有一个 daemon worker；重复入队不会不断起新线程。"""
    import threading

    def _workers() -> set[int]:
        return {
            thread.ident
            for thread in threading.enumerate()
            if thread.name == "xijian-memory-writer" and thread.ident is not None
        }

    before = _workers()
    for index in range(3):
        writer.enqueue(
            {"character_id": CHAR, "user_text": f"线程探针 {index}", "assistant_text": "好"}
        )
        assert writer.flush(5.0) is True
        current = _workers()
        assert len(current - before) <= 1
        before = current

    # 已退休的世代在空闲轮询（1 秒）后自己退出，最终只剩一个 worker。
    deadline = time.monotonic() + 2.0
    threads = _workers()
    while len(threads) > 1 and time.monotonic() < deadline:
        time.sleep(0.05)
        threads = _workers()
    assert len(threads) <= 1
    for thread in threading.enumerate():
        if thread.name == "xijian-memory-writer":
            assert thread.daemon is True


def test_check_consolidation_merges_duplicates(monkeypatch):
    """自动整合检查（force=True）会把重复条目合并成一条。"""
    memory_stub.create(
        {"character_id": CHAR, "type": "short", "content": "重复的经历", "importance": 0.4}
    )
    memory_stub.create(
        {"character_id": CHAR, "type": "short", "content": "重复的经历", "importance": 0.4}
    )
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE", "1")
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE_SECONDS", "0")

    consolidated = writer.check_consolidation(force=True, now_mono=100.0)

    assert CHAR in consolidated
    archived = [
        entry
        for entry in memory_stub.list_all(character_id=CHAR, include_deleted=True)
        if entry.get("archived_reason") == "duplicate"
    ]
    assert archived


def test_auto_consolidate_flag_skips_the_character(monkeypatch):
    """角色配置 auto_consolidate=0 时不参与自动整合。"""
    memory_stub.create(
        {"character_id": CHAR, "type": "short", "content": "不该被整合", "importance": 0.4}
    )
    memory_config_stub.upsert(CHAR, {"auto_consolidate": 0})
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE", "1")

    assert writer.check_consolidation(force=True, now_mono=1.0) == []


def test_consolidation_respects_the_interval(monkeypatch):
    """间隔未到时同一轮不再整合；switch 关闭时连扫描都不做。"""
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE", "1")
    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE_SECONDS", "100")

    first = writer.check_consolidation(now_mono=1000.0)
    assert CHAR in first
    assert writer.check_consolidation(now_mono=1050.0) == []
    assert CHAR in writer.check_consolidation(now_mono=1200.0)

    monkeypatch.setenv("XIJIAN_MEMORY_CONSOLIDATE", "0")
    assert writer.check_consolidation(now_mono=5000.0) == []
