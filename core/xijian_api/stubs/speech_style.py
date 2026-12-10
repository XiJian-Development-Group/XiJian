"""语感约束 — 压掉大模型自带的那层「AI 味」（A2 语感层）。

模型的默认口吻有几样固定的东西：先夸用户一句再回答、把答案拆成
「首先／其次／最后」、结尾补一句「希望对你有帮助」。这些东西跟角色无关，
是模型的习惯。

但同一条规则不能全局硬编码：有的角色本来就会先夸人（傲娇是先刺一句，
店长是先客气一句），一律砍掉等于把这个角色的说话方式也砍平了。所以规则
挂在角色记录上（``character["speech_style"]``），缺省给一套保守的默认值，
角色自己可以覆盖：

* ``enabled`` — 关掉就完全不管（老角色迁移时留后路）
* ``allow_praise_opener`` — 这个角色允许「先夸再答」
* ``banned_phrases`` — 追加的禁用短语
* ``quirks`` — 角色自己的口癖，写进提示里提醒模型别丢
* ``sentence_style`` — ``short`` / ``long`` / ``mixed``

提示层（:func:`build_style_block`）负责「别这么写」，后处理
（:func:`finalize_reply`）只兜最机械的两处：开头那句场面话、结尾那句客套。
后处理刻意做得很窄，宁可漏也不误伤角色的话。
"""

from __future__ import annotations

import re
from typing import Any

#: 默认禁止的开场白。匹配的是「整句都是场面话」的情形，
#: 句子里还有实际内容的不会被砍。
DEFAULT_BANNED_OPENERS: tuple[str, ...] = (
    "好问题",
    "这个问题问得好",
    "好问题！",
    "你说得对",
    "你说得完全正确",
    "确实如此",
    "当然可以",
    "当然！",
    "没问题！",
    "很高兴为你",
    "很高兴能帮",
    "作为一个AI",
    "作为一个人工智能",
    "我来帮你",
    "让我来帮你",
)

#: 默认禁止的结尾客套。
DEFAULT_BANNED_CLOSERS: tuple[str, ...] = (
    "希望对你有帮助",
    "希望这能帮到你",
    "希望这些建议对你有用",
    "如果还有问题，随时问我",
    "如果还有其他问题，欢迎随时提问",
    "还有什么需要帮忙的吗",
)

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?\n])")


def character_rules(character: dict[str, Any] | None) -> dict[str, Any]:
    """把角色记录里的 ``speech_style`` 归一成完整规则。"""
    raw = {}
    if isinstance(character, dict):
        candidate = character.get("speech_style")
        if isinstance(candidate, dict):
            raw = candidate

    enabled = raw.get("enabled")
    rules: dict[str, Any] = {
        "enabled": True if enabled is None else bool(enabled),
        "allow_praise_opener": bool(raw.get("allow_praise_opener", False)),
        "banned_phrases": [str(p) for p in (raw.get("banned_phrases") or []) if str(p).strip()],
        "quirks": [str(q) for q in (raw.get("quirks") or []) if str(q).strip()],
        "sentence_style": str(raw.get("sentence_style") or "mixed"),
    }
    if rules["sentence_style"] not in ("short", "long", "mixed"):
        rules["sentence_style"] = "mixed"
    return rules


def build_style_block(
    character: dict[str, Any] | None,
    rules: dict[str, Any] | None = None,
) -> str | None:
    """生成注入系统提示的语感约束段。角色不存在或显式关闭时返回 ``None``。"""
    if character is None and rules is None:
        return None
    rules = rules or character_rules(character)
    if not rules.get("enabled", True):
        return None

    lines: list[str] = ["## 语感约束（比通用礼貌优先）"]
    if rules.get("allow_praise_opener"):
        lines.append("- 这个角色可以先用一句话回应对方，再进入正题。")
    else:
        lines.append("- 直接回答，不要先夸对方、不要复述对方的问题、不要用「当然可以」这类开场。")
    lines.append("- 不要用「首先／其次／最后」「总的来说」「综上所述」这种框架词组织回答。")
    lines.append("- 不要为了整齐把一句话拆成条目；按角色自己的说话节奏讲。")
    style = rules.get("sentence_style")
    if style == "short":
        lines.append("- 句子偏短，一次说一两句，不铺陈。")
    elif style == "long":
        lines.append("- 句子可以长，用逗号串起分句，不必切碎。")
    else:
        lines.append("- 长短句混着来，别每句都一个长度。")
    quirks = rules.get("quirks") or []
    if quirks:
        lines.append("- 这个角色的口癖：" + "、".join(quirks) + "（自然处才用，不要每句都塞）")
    phrases = rules.get("banned_phrases") or []
    if phrases:
        lines.append("- 这个角色不会说：" + "、".join(phrases))
    return "\n".join(lines)


def _normalise(text: str) -> str:
    return (text or "").strip()


def strip_opening_fluff(text: str, rules: dict[str, Any]) -> tuple[str, str | None]:
    """砍掉整句都是场面话的开头。返回 ``(新文本, 被砍掉的句子)``。

    只在「砍掉之后还有内容」时才砍；只有一句场面话的回复原样保留，
    否则会得到一个空回复。
    """
    body = _normalise(text)
    if not body:
        return text, None

    banned = list(DEFAULT_BANNED_OPENERS) + list(rules.get("banned_phrases") or [])
    sentences = [s for s in _SENTENCE_SPLIT.split(body) if s]
    removed: list[str] = []
    index = 0
    while index < len(sentences) - 1:  # 至少留一句
        sentence = sentences[index].strip()
        if not sentence:
            index += 1
            continue
        # 去掉标点后比对：整句必须只是场面话，带实际内容的不动
        bare = sentence.strip("，,。.！!？?、 \n")
        if not any(bare == opener or bare.startswith(opener) and len(bare) <= len(opener) + 2
                   for opener in banned):
            break
        removed.append(sentence)
        index += 1
    if not removed:
        return text, None
    remainder = "".join(sentences[index:]).lstrip("，,、 \n")
    if not remainder.strip():
        return text, None
    return remainder, "".join(removed).strip()


def strip_closing_fluff(text: str) -> tuple[str, str | None]:
    """砍掉结尾那句客套，同样只在前面还有内容时动手。"""
    body = _normalise(text)
    if not body:
        return text, None
    sentences = [s for s in _SENTENCE_SPLIT.split(body) if s]
    removed: list[str] = []
    while len(sentences) > 1:
        tail = sentences[-1].strip()
        bare = tail.strip("，,。.！!？?、 \n")
        if not any(bare == closer or bare.startswith(closer)
                   for closer in DEFAULT_BANNED_CLOSERS):
            break
        removed.insert(0, sentences.pop())
    if not removed:
        return text, None
    return "".join(sentences).strip(), "".join(removed).strip()


def finalize_reply(text: str, rules: dict[str, Any]) -> str:
    """按规则处理一段助手回复。规则关闭时原样返回。"""
    if not rules.get("enabled", True):
        return text
    out = text or ""
    if not rules.get("allow_praise_opener"):
        out, _ = strip_opening_fluff(out, rules)
    out, _ = strip_closing_fluff(out)
    return out


def finalize_response(response: dict[str, Any], character: dict[str, Any] | None) -> dict[str, Any]:
    """就地处理一个 OAI 完成信封的 ``choices[*].message.content``。

    传入的 dict 会被修改并返回（调用方通常在序列化前直接用它）。
    """
    if not isinstance(response, dict):
        return response
    rules = character_rules(character)
    if not rules.get("enabled", True):
        return response
    for choice in response.get("choices") or []:
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str) and content:
            message["content"] = finalize_reply(content, rules)
    return response
