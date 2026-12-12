"""统一上下文预算（设计 §3.9）的用例。

Covers: 系统块 ≤60%、历史 ≤30%、回复预留 10%、小窗口下先裁记忆再截块、
最旧的历史先丢、最后一条用户消息保留、大窗口行为不变、预算取配置与模型窗口
的较小值、普通管线确实经过 ``_assemble_context``。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import chat as chat_stub
from xijian_api.stubs import memory as memory_stub

CHAR = "char_yuki"


def _seed_long_memories(count: int = 12, chars: int = 400) -> dict:
    """造 ``count`` 条长内容长期记忆，返回完整的 load_context 信封。"""
    for index in range(count):
        memory_stub.create(
            {
                "character_id": CHAR,
                "type": "long",
                "content": f"记忆条目 {index}：" + "很长的内容" * (chars // 5),
                "importance": 0.9,
            }
        )
    return memory_stub.load_context(CHAR, budget_tokens=200_000, bump_access=False)


# ---------------------------------------------------------------------------
# 预算来源与切分
# ---------------------------------------------------------------------------


def test_budget_takes_the_smaller_of_config_and_model_window():
    config_window = chat_stub._dialogue_style_context_tokens()
    assert chat_stub._resolve_context_budget(1000) == 1000
    assert chat_stub._resolve_context_budget(config_window * 4) == config_window
    assert chat_stub._resolve_context_budget(None) == config_window


def test_reply_reserve_is_about_ten_percent():
    small = chat_stub._assemble_context(None, [{"role": "user", "content": "hi"}], 1000)
    assert small["reserve_tokens"] == 100
    large = chat_stub._assemble_context(
        None, [{"role": "user", "content": "hi"}], 100_000
    )
    assert large["reserve_tokens"] >= int(large["budget_tokens"] * 0.1) - 1


# ---------------------------------------------------------------------------
# 小窗口：系统块与历史都被压到 60% / 30% 以内
# ---------------------------------------------------------------------------


def test_small_window_trims_the_memory_block_first():
    envelope = _seed_long_memories()
    messages = chat_stub._inject_memory_context(
        [{"role": "user", "content": "在吗"}], envelope["system_message"]
    )

    assembled = chat_stub._assemble_context(CHAR, messages, 1000)

    assert assembled["trimmed_system"] is True
    assert assembled["system_tokens"] <= assembled["system_budget_tokens"] == 600
    memory_block = assembled["messages"][0]["content"]
    assert memory_block.count("- ") < envelope["system_message"].count("- ")
    # 历史消息原样保留（只有一条且远小于 30%）。
    assert assembled["messages"][-1]["content"] == "在吗"


def test_oversized_system_block_is_truncated_to_sixty_percent():
    persona = "角色设定：" + "人设段落。" * 2000
    messages = [
        {"role": "system", "content": persona},
        {"role": "user", "content": "你好"},
    ]

    assembled = chat_stub._assemble_context("char_x", messages, 1000)

    assert assembled["trimmed_system"] is True
    assert assembled["system_tokens"] <= 600
    assert chat_stub._CONTEXT_TRUNCATION_MARKER.strip() in (
        assembled["messages"][0]["content"]
    )


def test_small_window_drops_the_oldest_history_messages():
    history: list[dict] = []
    for index in range(30):
        history.append({"role": "user", "content": f"历史 {index}：" + "内容" * 100})
        history.append({"role": "assistant", "content": f"回复 {index}：" + "好" * 100})

    assembled = chat_stub._assemble_context(None, history, 1000)

    assert assembled["trimmed_history"] is True
    assert assembled["dropped_messages"] > 0
    assert assembled["history_tokens"] <= assembled["history_budget_tokens"] == 300
    assert assembled["messages"][-1]["content"] == history[-1]["content"]


def test_oversized_final_message_is_truncated_not_dropped():
    messages = [{"role": "user", "content": "长" * 5000}]

    assembled = chat_stub._assemble_context(None, messages, 1000)

    assert assembled["trimmed_history"] is True
    assert assembled["history_tokens"] <= 300
    assert len(assembled["messages"]) == 1
    assert chat_stub._CONTEXT_TRUNCATION_MARKER.strip() in (
        assembled["messages"][0]["content"]
    )


# ---------------------------------------------------------------------------
# 大窗口：行为不变
# ---------------------------------------------------------------------------


def test_large_window_leaves_messages_untouched():
    messages = [
        {"role": "system", "content": "你是星野。"},
        {"role": "user", "content": "今天吃什么"},
        {"role": "assistant", "content": "吃面"},
        {"role": "user", "content": "好"},
    ]

    assembled = chat_stub._assemble_context(CHAR, messages, 100_000)

    assert assembled["budget_tokens"] == chat_stub._dialogue_style_context_tokens()
    assert assembled["trimmed_system"] is False
    assert assembled["trimmed_history"] is False
    assert assembled["dropped_messages"] == 0
    assert assembled["messages"] == messages


def test_system_message_order_is_preserved():
    messages = [
        {"role": "system", "content": "第一条系统消息"},
        {"role": "system", "content": "第二条系统消息"},
        {"role": "user", "content": "你好"},
    ]
    assembled = chat_stub._assemble_context(None, messages, 100_000)
    assert [m["content"] for m in assembled["messages"][:2]] == [
        "第一条系统消息",
        "第二条系统消息",
    ]


# ---------------------------------------------------------------------------
# 三条管线共用
# ---------------------------------------------------------------------------


def test_plain_pipeline_routes_through_assemble_context(
    client, auth_headers, monkeypatch
):
    calls: list[str | None] = []
    original = chat_stub._assemble_context

    def _spy(character_id, messages, model_context_length=None):
        calls.append(character_id)
        return original(character_id, messages, model_context_length)

    monkeypatch.setattr(chat_stub, "_assemble_context", _spy)

    response = client.post(
        "/v1/chat/completions",
        headers=auth_headers,
        json={
            "model": "qwen2.5-7b-mlx-4bit",
            "messages": [{"role": "user", "content": "hi"}],
            "xijian": {"character_id": CHAR},
        },
    )

    assert response.status_code == 200
    assert calls == [CHAR]


@pytest.mark.parametrize("budget", [600, 1000, 4096])
def test_budget_arithmetic_is_consistent(budget):
    assembled = chat_stub._assemble_context(
        None, [{"role": "user", "content": "hi"}], budget
    )
    assert assembled["system_budget_tokens"] == int(budget * 0.6)
    assert assembled["history_budget_tokens"] == int(budget * 0.3)
    assert (
        assembled["system_budget_tokens"]
        + assembled["history_budget_tokens"]
        + assembled["reserve_tokens"]
        == budget
    )
