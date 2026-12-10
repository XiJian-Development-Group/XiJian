"""记忆的人类向特征：间隔效应、回忆强化、睡眠期整合。

这些是行为契约，不是实现细节：
- 同一段时间里，被想起过的记忆衰减得更慢
- 一次回忆会让强度回补，但不会立刻满血
- 整合会合并重复、转长期、归档淡掉的，且不会把同一段时间衰减算两次
"""

from __future__ import annotations

from xijian_api.stubs import memory as memory_stub


def _entry(**overrides):
    payload = {
        "character_id": "char_human_mem",
        "type": "short",
        "importance": 0.6,
        "content": "她记得你说过喜欢雨天的味道。",
        "decay_score": 1.0,
    }
    payload.update(overrides)
    return memory_stub.create(payload)


# ---------------------------------------------------------------------------
# 间隔效应
# ---------------------------------------------------------------------------


def test_recalled_memory_decays_slower_than_untouched_one():
    fresh = _entry()
    recalled = _entry(content="她记得你不吃香菜。", access_count=4)

    later = (fresh["created_at"] or 0) + 10 * 3600
    fresh_score = memory_stub.compute_decay_score(fresh, now=later)
    recalled_score = memory_stub.compute_decay_score(recalled, now=later)

    assert recalled_score > fresh_score


# ---------------------------------------------------------------------------
# 回忆强化
# ---------------------------------------------------------------------------


def test_reinforce_boosts_strength_and_resets_clock():
    entry = _entry()
    # create() 自己写 created_at，这里直接改记录，模拟「五小时前留下的记忆」
    entry["created_at"] = memory_stub.now_ts() - 5 * 3600
    before = memory_stub.compute_decay_score(entry)

    memory_stub.reinforce(entry)

    assert entry["access_count"] == 1
    # 强度回补到「当前结算值 + boost」，且不会超过 1.0
    assert entry["decay_score"] > before
    assert entry["decay_score"] <= 1.0
    # 时钟拨到此刻，之后从这里重新衰减
    assert entry["last_access_at"] is not None


def test_reinforce_never_exceeds_one():
    entry = _entry()
    memory_stub.reinforce(entry, boost=0.9)
    memory_stub.reinforce(entry, boost=0.9)
    assert entry["decay_score"] <= 1.0


def test_reinforce_counts_access_for_long_term_without_touching_strength():
    entry = _entry(type="long", importance=0.9)
    memory_stub.reinforce(entry)
    assert entry["access_count"] == 1
    assert entry["decay_score"] == 1.0


def test_recall_bumps_through_reinforce():
    entry = _entry(content="她记得你怕黑。")
    hits = memory_stub.recall_search(
        character_id="char_human_mem", query="怕黑", top_k=3)
    assert hits
    assert entry["access_count"] >= 1


# ---------------------------------------------------------------------------
# 整合
# ---------------------------------------------------------------------------


def test_consolidate_merges_duplicate_content():
    memory_stub.create({
        "character_id": "char_dup", "type": "short", "importance": 0.4,
        "content": "他喜欢在雨天听歌。",
    })
    stronger = memory_stub.create({
        "character_id": "char_dup", "type": "short", "importance": 0.8,
        "content": "他喜欢在雨天听歌。  ",
    })

    stats = memory_stub.consolidate("char_dup")
    assert stats["merged"] == 1
    assert not stronger.get("archived")

    survivors = [
        e for e in memory_stub.state.memory.values()
        if e.get("character_id") == "char_dup" and not e.get("archived")
    ]
    assert len(survivors) == 1


def test_consolidate_archives_faded_unimportant_entries():
    faded = memory_stub.create({
        "character_id": "char_fade", "type": "short", "importance": 0.2,
        "content": "很久以前的一句闲聊", "decay_score": 1.0,
    })
    faded["created_at"] = memory_stub.now_ts() - 200 * 3600

    stats = memory_stub.consolidate("char_fade")
    assert stats["archived"] >= 1
    assert faded.get("archived") is True
    assert faded.get("archived_reason") == "faded"


def test_consolidate_keeps_important_faded_entry_instead_of_archiving():
    important = memory_stub.create({
        "character_id": "char_fade2", "type": "short", "importance": 0.9,
        "content": "她答应过会等你回来", "decay_score": 1.0,
    })
    important["created_at"] = memory_stub.now_ts() - 200 * 3600

    memory_stub.consolidate("char_fade2")
    assert not important.get("archived")


def test_consolidate_does_not_double_decay():
    entry = _entry(content="同一次结算不该算两遍")
    entry["created_at"] = memory_stub.now_ts() - 7200
    memory_stub.consolidate("char_human_mem")
    first = memory_stub.compute_decay_score(entry)
    # 再算一次（时间没走）不该再降
    second = memory_stub.compute_decay_score(entry)
    assert abs(first - second) < 1e-9


def test_archived_entries_are_not_recalled():
    entry = _entry(content="已经被归档的印象")
    entry["archived"] = True
    hits = memory_stub.recall_search(
        character_id="char_human_mem", query="归档", top_k=5)
    assert all(h["entry"]["id"] != entry["id"] for h in hits)


def test_consolidation_job_reports_stats():
    memory_stub.schedule_consolidate("job_1", "char_human_mem")
    job = None
    for _ in range(200):
        job = memory_stub.consolidate_status("job_1")
        if job and job.get("status") in ("completed", "failed"):
            break
        import time
        time.sleep(0.01)
    assert job is not None
    assert job["status"] == "completed"
    assert "stats" in job
