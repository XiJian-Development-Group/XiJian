"""语感层：默认压掉场面话，角色可以自带口癖或显式允许先夸人。"""

from __future__ import annotations

import pytest

from xijian_api.stubs import characters as characters_stub
from xijian_api.stubs import chat as chat_stub
from xijian_api.stubs import speech_style


# ---------------------------------------------------------------------------
# 规则归一
# ---------------------------------------------------------------------------


def test_default_rules_disallow_praise_opener():
    rules = speech_style.character_rules({"id": "c1"})
    assert rules["enabled"] is True
    assert rules["allow_praise_opener"] is False
    assert rules["sentence_style"] == "mixed"


def test_character_can_opt_into_praise_opener_and_quirks():
    rules = speech_style.character_rules({
        "speech_style": {
            "allow_praise_opener": True,
            "quirks": ["句尾带「喵」"],
            "sentence_style": "short",
        }
    })
    assert rules["allow_praise_opener"] is True
    assert rules["quirks"] == ["句尾带「喵」"]
    assert rules["sentence_style"] == "short"


def test_unknown_sentence_style_falls_back_to_mixed():
    rules = speech_style.character_rules({"speech_style": {"sentence_style": "poetic"}})
    assert rules["sentence_style"] == "mixed"


# ---------------------------------------------------------------------------
# 提示层
# ---------------------------------------------------------------------------


def test_style_block_absent_without_character():
    assert speech_style.build_style_block(None) is None


def test_style_block_respects_disabled():
    block = speech_style.build_style_block({"speech_style": {"enabled": False}})
    assert block is None


def test_style_block_mentions_banned_openers_by_default():
    block = speech_style.build_style_block({"id": "c1"})
    assert block is not None
    assert "不要先夸对方" in block
    assert "首先" in block


def test_style_block_switches_wording_when_praise_allowed():
    block = speech_style.build_style_block({
        "speech_style": {"allow_praise_opener": True}
    })
    assert block is not None
    assert "可以先用一句话回应对方" in block
    assert "不要先夸对方" not in block


def test_style_block_lists_quirks_and_custom_bans():
    block = speech_style.build_style_block({
        "speech_style": {
            "quirks": ["句尾带「喵」"],
            "banned_phrases": ["嘛"],
        }
    })
    assert "口癖" in block
    assert "喵" in block
    assert "这个角色不会说" in block


# ---------------------------------------------------------------------------
# 后处理
# ---------------------------------------------------------------------------


def test_strips_leading_praise_but_keeps_answer():
    rules = speech_style.character_rules(None)
    text = "好问题！这个设定里，她其实一直在等你说出口。"
    out = speech_style.finalize_reply(text, rules)
    assert out.startswith("这个设定里")
    assert "好问题" not in out


def test_keeps_praise_when_it_is_all_there_is():
    rules = speech_style.character_rules(None)
    text = "你说得对。"
    assert speech_style.finalize_reply(text, rules) == text


def test_character_allowed_to_praise_keeps_opener():
    rules = speech_style.character_rules({"speech_style": {"allow_praise_opener": True}})
    text = "好问题！她其实一直在等你。"
    assert speech_style.finalize_reply(text, rules) == text


def test_strips_trailing_customer_service_line():
    rules = speech_style.character_rules(None)
    text = "她把杯子推到你面前。希望对你有帮助。"
    out = speech_style.finalize_reply(text, rules)
    assert out == "她把杯子推到你面前。"


def test_disabled_rules_leave_text_untouched():
    rules = speech_style.character_rules({"speech_style": {"enabled": False}})
    text = "好问题！她笑了一下。希望对你有帮助。"
    assert speech_style.finalize_reply(text, rules) == text


def test_finalize_response_rewrites_every_choice():
    response = {
        "choices": [
            {"message": {"role": "assistant", "content": "当然可以。她在门口等你。"}},
            {"message": {"role": "assistant", "content": "没有问题。"}},
        ]
    }
    speech_style.finalize_response(response, {"id": "c1"})
    assert response["choices"][0]["message"]["content"] == "她在门口等你。"
    assert response["choices"][1]["message"]["content"] == "没有问题。"


def test_finalize_response_ignores_missing_content():
    response = {"choices": [{"message": {"role": "assistant"}}]}
    speech_style.finalize_response(response, {"id": "c1"})
    assert "content" not in response["choices"][0]["message"]


# ---------------------------------------------------------------------------
# 角色记录与聊天上下文接线
# ---------------------------------------------------------------------------


@pytest.fixture()
def character_id():
    record = characters_stub.create({
        "name": "speech-style-test",
        "persona_doc": "一个话不多的看店人。",
        "speech_style": {"quirks": ["句尾带「喵」"], "sentence_style": "short"},
    })
    yield record["id"]
    characters_stub.delete(record["id"])


def test_speech_style_survives_create_and_update(character_id):
    record = characters_stub.get(character_id)
    assert record is not None
    assert record["speech_style"]["sentence_style"] == "short"

    characters_stub.update(character_id, {"speech_style": {"allow_praise_opener": True}})
    updated = characters_stub.get(character_id)
    assert updated is not None
    assert updated["speech_style"]["allow_praise_opener"] is True
    # 没给的字段不该残留上一次的值
    assert "sentence_style" not in updated["speech_style"]


def test_character_context_carries_style_block(character_id):
    context = chat_stub._build_character_context(character_id)
    assert context is not None
    assert "语感约束" in context
    assert "喵" in context
