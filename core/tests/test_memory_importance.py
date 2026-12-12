"""重要性规则打分、去重与过期标记（设计 §3.7 / §3.8 / §3.10）的用例。"""

from __future__ import annotations

import pytest

from xijian_api.stubs import memory as memory_stub
from xijian_api.stubs import memory_config as memory_config_stub

CHAR = "char_yuki"


# ---------------------------------------------------------------------------
# score_importance —— 打分表逐条
# ---------------------------------------------------------------------------


def test_plain_message_keeps_the_base_score():
    score, reason = memory_stub.score_importance({"user_text": "今天天气不错"})
    assert score == 0.5
    assert "base=0.50" in reason


def test_long_user_message_adds_ten_points():
    score, reason = memory_stub.score_importance({"user_text": "长" * 81})
    assert score == 0.6
    assert "长度>80" in reason


def test_short_user_message_gets_no_length_bonus():
    score, _ = memory_stub.score_importance({"user_text": "长" * 80})
    assert score == 0.5


def test_promise_words_add_twenty_points():
    score, reason = memory_stub.score_importance(
        {"user_text": "我答应你，生日那天一定到"}
    )
    assert score == 0.7
    assert "承诺类词" in reason


def test_emotion_words_add_ten_points():
    score, reason = memory_stub.score_importance(
        {"user_text": "我真的很喜欢你送的那幅画"}
    )
    assert score == 0.6
    assert "情绪词" in reason


def test_pure_greeting_subtracts_twenty_points():
    score, reason = memory_stub.score_importance({"user_text": "你好！"})
    assert score == 0.3
    assert "纯寒暄" in reason


def test_greeting_prefix_is_not_pure_chatter():
    score, _ = memory_stub.score_importance(
        {"user_text": "你好，我想问问明天的安排"}
    )
    assert score == 0.5


def test_citation_block_adds_fifteen_points():
    score, reason = memory_stub.score_importance(
        {"user_text": "上次我们聊到的那件事", "citation_blocked": True}
    )
    assert score == 0.65
    assert "引用审查拦截" in reason


def test_world_event_source_is_pinned_at_six_tenths():
    score, reason = memory_stub.score_importance(
        {"source": "world_event", "user_text": "答应我，一定要来"}
    )
    assert score == 0.6
    assert "世界事件" in reason


def test_upper_clamp_caps_at_ninety_five():
    score, reason = memory_stub.score_importance(
        {
            "user_text": "答应" + "长" * 90 + "喜欢",
            "citation_blocked": True,
        }
    )
    assert score == 0.95
    assert "clamp" in reason


def test_lower_clamp_floors_at_ten():
    score, reason = memory_stub.score_importance({"user_text": "嗯"}, base=0.0)
    assert score == 0.1
    assert "clamp" in reason


# ---------------------------------------------------------------------------
# record_dialogue —— importance_reason 落库
# ---------------------------------------------------------------------------


def test_record_dialogue_writes_importance_reason():
    entry = memory_stub.record_dialogue(CHAR, "我保证下周三前把稿子给你", "好，我等你")
    assert entry["importance"] == 0.7
    assert "承诺类词" in (entry["importance_reason"] or "")


def test_record_dialogue_accepts_explicit_importance():
    entry = memory_stub.record_dialogue(CHAR, "这条由调用方指定", "好", importance=0.42)
    assert entry["importance"] == 0.42
    assert entry["importance_reason"] == "explicit"


def test_record_dialogue_clamps_explicit_importance():
    entry = memory_stub.record_dialogue(CHAR, "越界的重要性", "好", importance=2.0)
    assert entry["importance"] == 0.95


# ---------------------------------------------------------------------------
# 去重 —— 文本命中 reinforce / 语义命中合并归档
# ---------------------------------------------------------------------------


def test_exact_duplicate_reinforces_instead_of_creating():
    first = memory_stub.record_dialogue(CHAR, "重复的话", "好")
    second = memory_stub.record_dialogue(CHAR, "重复的话", "好")

    assert second["id"] == first["id"]
    assert second["access_count"] == 1


def test_semantic_duplicate_merges_and_archives(monkeypatch):
    existing = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "[对话] 用户: 我每天下午四点会去海边散步 | 助手: 好",
            "importance": 0.7,
            "embedding": [1.0, 0.0, 0.0],
            "embedding_model": "test",
        }
    )
    monkeypatch.setattr(
        memory_stub, "_try_embed", lambda content: ([1.0, 0.0, 0.01], "test")
    )

    merged = memory_stub.record_dialogue(CHAR, "每天下午四点去海边走走", "知道了")

    assert merged["id"] == existing["id"]
    entries = memory_stub.list_all(character_id=CHAR, include_deleted=True)
    archived = [entry for entry in entries if entry.get("archived_reason") == "duplicate"]
    assert len(archived) == 1
    assert archived[0]["id"] != existing["id"]
    keeper = memory_stub.get(existing["id"])
    assert keeper.get("archived") is not True
    assert keeper["merged_from"]
    assert keeper["merged_from"][0] == (archived[0].get("source_ref_id") or archived[0]["id"])


def test_semantic_dedup_respects_the_config_threshold(monkeypatch):
    memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "[对话] 用户: 我每天下午四点会去海边散步 | 助手: 好",
            "importance": 0.7,
            "embedding": [1.0, 0.0, 0.0],
            "embedding_model": "test",
        }
    )
    memory_config_stub.upsert(CHAR, {"dedup_semantic_threshold": 1.0})
    monkeypatch.setattr(
        memory_stub, "_try_embed", lambda content: ([1.0, 0.0, 0.0], "test")
    )

    new_entry = memory_stub.record_dialogue(CHAR, "每天下午四点去海边走走", "知道了")

    assert new_entry["id"] != ""
    entries = memory_stub.list_all(character_id=CHAR, include_deleted=True)
    assert not [entry for entry in entries if entry.get("archived_reason") == "duplicate"]


def test_semantic_dedup_keeps_the_more_important_entry(monkeypatch):
    existing = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "[对话] 用户: 记得吃药 | 助手: 好",
            "importance": 0.2,
            "embedding": [1.0, 0.0, 0.0],
            "embedding_model": "test",
        }
    )
    monkeypatch.setattr(
        memory_stub, "_try_embed", lambda content: ([1.0, 0.0, 0.0], "test")
    )

    # 新条目打分 0.7（承诺类词），比已有 0.2 高 → 保留新条目。
    merged = memory_stub.record_dialogue(CHAR, "记得吃药，答应我", "好")

    assert merged["id"] != existing["id"]
    archived = memory_stub.get(existing["id"])
    assert archived.get("archived") is True
    assert archived.get("archived_reason") == "duplicate"
    assert memory_stub.get(merged["id"]).get("archived") is not True


# ---------------------------------------------------------------------------
# 长期记忆过期 —— mark_expired / restore
# ---------------------------------------------------------------------------


def test_mark_expired_hides_from_context_but_keeps_it_listed():
    entry = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "long",
            "content": "长期探针：用户的老家在海边",
            "importance": 0.9,
        }
    )
    before = memory_stub.load_context(CHAR, bump_access=False)
    assert entry["id"] in before["long_term_ids"]

    memory_stub.mark_expired(entry["id"])

    after = memory_stub.load_context(CHAR, bump_access=False)
    assert entry["id"] not in after["long_term_ids"]
    listed = memory_stub.list_all(character_id=CHAR)
    assert any(item["id"] == entry["id"] for item in listed)

    memory_stub.restore(entry["id"])
    restored = memory_stub.load_context(CHAR, bump_access=False)
    assert entry["id"] in restored["long_term_ids"]


def test_mark_expired_rejects_short_term_entries():
    entry = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "短期探针",
            "importance": 0.4,
        }
    )
    with pytest.raises(memory_stub.MemoryValidationError) as excinfo:
        memory_stub.mark_expired(entry["id"])
    assert excinfo.value.code == "not_long_term_memory"


def test_restore_missing_entry_returns_none():
    assert memory_stub.restore("mem_missing") is None
    assert memory_stub.mark_expired("mem_missing") is None


# ---------------------------------------------------------------------------
# 引用重要性加成（设计 §3.10）
# ---------------------------------------------------------------------------


def test_bump_access_applies_the_citation_boost():
    entry = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "被引用探针",
            "importance": 0.6,
        }
    )
    result = memory_stub.bump_access([entry["id"]])
    assert result["bumped"] == 1
    updated = memory_stub.get(entry["id"])
    assert updated["importance"] == pytest.approx(0.7)
    assert updated["access_count"] == 1


def test_bump_access_boost_can_be_disabled_per_character():
    memory_config_stub.upsert(CHAR, {"importance_boost_on_citation": 0.0})
    entry = memory_stub.create(
        {
            "character_id": CHAR,
            "type": "short",
            "content": "不加成探针",
            "importance": 0.6,
        }
    )
    memory_stub.bump_access([entry["id"]])
    assert memory_stub.get(entry["id"])["importance"] == pytest.approx(0.6)
