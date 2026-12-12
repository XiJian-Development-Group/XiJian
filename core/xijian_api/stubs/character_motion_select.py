"""Motion selection for the 3D stage — design §5.5.
3D 舞台的动作选择 —— 设计 §5.5。

The stage has three motion sources (chat reply tag, active behaviour
binding, idle).  This module turns the latter two into a concrete
``character_motions`` record: ``character_state.get_active_behavior()``
returns ``{name, motion, trigger}`` whose ``motion`` is a business name,
and the stage resolves it here — when nothing resolves, the stage only
changes the expression.

舞台有三类动作来源（聊天回复标签、活跃行为绑定、待机）。本模块把后两类
解析成具体的 ``character_motions`` 记录：``get_active_behavior()`` 的
``motion`` 是业务名，舞台从这里取记录；解析不到时只改表情、不改动作。
"""

from __future__ import annotations

from typing import Iterable

from xijian_api.stubs import state


#: Business name of the fallback loop motion. 兜底循环动作的业务名。
IDLE_MOTION_NAME = "idle"


def _motion_sort_key(motion: dict) -> tuple[int, int, str, str]:
    """Order motions by priority desc, loop first, then name / id.

    按优先级降序、同级循环优先排序，最后用名称与 ID 保证稳定。
    """
    priority = motion.get("priority")
    if isinstance(priority, bool) or not isinstance(priority, int):
        priority = 0
    return (
        -priority,
        0 if motion.get("loop") else 1,
        str(motion.get("name") or ""),
        str(motion.get("id") or ""),
    )


def _requested_tags(
    *,
    emotion: str | None,
    tags: Iterable[str] | None,
    behavior: str | None,
) -> set[str]:
    """Build the trigger-tag set a caller is asking for.

    构造调用方期望匹配的触发标签集合。
    ``emotion`` becomes ``emotion:<x>``; every supplied tag matches
    literally and, when it has no prefix, also as ``gesture:<x>``;
    ``behavior`` matches ``behavior:<x>`` and is additionally resolved by
    motion name in :func:`select_motion`.

    ``emotion`` 转成 ``emotion:<x>``；每个标签按原样匹配，无前缀时同时
    匹配 ``gesture:<x>``；``behavior`` 匹配 ``behavior:<x>``，并在
    :func:`select_motion` 中另外按动作名解析。
    """
    wanted: set[str] = set()
    if isinstance(emotion, str) and emotion.strip():
        wanted.add("emotion:%s" % emotion.strip())
    if isinstance(behavior, str) and behavior.strip():
        wanted.add("behavior:%s" % behavior.strip())
    for tag in tags or ():
        if not isinstance(tag, str) or not tag.strip():
            continue
        text = tag.strip()
        wanted.add(text)
        if ":" not in text:
            wanted.add("gesture:%s" % text)
    return wanted


def select_motion(
    character_id: str,
    *,
    emotion: str | None = None,
    tags: Iterable[str] | None = None,
    behavior: str | None = None,
) -> dict | None:
    """Pick the best motion record for the requested emotion / tags.

    按期望的情绪与标签挑选最合适的动作记录。
    Resolution order (design §5.5):

    1. an explicit behaviour name (``behavior``) that matches a motion's
       ``name`` wins outright — the state machine asked for that motion;
    2. otherwise motions whose ``trigger_tags`` intersect the requested
       ``emotion:<x>`` / ``gesture:<x>`` / literal tags are ranked by
       ``priority`` descending, loop motions first within one priority;
    3. otherwise the ``idle`` motion is the fallback;
    4. no motion at all returns ``None`` so the caller only changes the
       expression.

    解析顺序（设计 §5.5）：

    1. ``behavior`` 与某个动作的 ``name`` 相同则直接胜出 —— 状态机点名要它；
    2. 否则在 ``trigger_tags`` 与期望的 ``emotion:<x>`` / ``gesture:<x>``
       / 原样标签相交的动作中，按 ``priority`` 降序、同级 loop 优先；
    3. 再否则兜底 ``idle`` 动作；
    4. 一个都没有返回 ``None``，调用方只改表情。
    """
    bucket = state.character_motions.get(character_id, {}) or {}
    motions = [m for m in bucket.values() if isinstance(m, dict)]
    if not motions:
        return None
    ordered = sorted(motions, key=_motion_sort_key)

    if isinstance(behavior, str) and behavior.strip():
        wanted_name = behavior.strip()
        for motion in ordered:
            if motion.get("name") == wanted_name:
                return motion

    wanted = _requested_tags(emotion=emotion, tags=tags, behavior=behavior)
    if wanted:
        for motion in ordered:
            trigger_tags = motion.get("trigger_tags")
            if not isinstance(trigger_tags, list):
                continue
            if any(isinstance(t, str) and t in wanted for t in trigger_tags):
                return motion

    for motion in ordered:
        if motion.get("name") == IDLE_MOTION_NAME:
            return motion
    return None


def select_motion_for_behavior(character_id: str, behavior: dict | None) -> dict | None:
    """Resolve one ``get_active_behavior()`` entry into a motion record.

    把一条 ``get_active_behavior()`` 条目解析成动作记录。
    The entry carries ``{name, motion, trigger}``.  The requested motion
    name is tried first, then the behaviour name (bindings often name the
    motion after the behaviour), and the trigger tag participates in both
    attempts.  An unresolvable entry returns ``None``.

    条目带 ``{name, motion, trigger}``。先按 ``motion`` 里的动作名匹配，再按
    行为名匹配（绑定常把动作名写成行为名），两次都带上触发标签。
    解析不到返回 ``None``。
    """
    if not isinstance(behavior, dict):
        return None
    trigger = behavior.get("trigger")
    tag_list = [trigger] if isinstance(trigger, str) and trigger.strip() else None
    for key in ("motion", "name"):
        candidate = behavior.get(key)
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        record = select_motion(character_id, tags=tag_list, behavior=candidate)
        if record is not None:
            return record
    return select_motion(character_id, tags=tag_list)


__all__ = ["IDLE_MOTION_NAME", "select_motion", "select_motion_for_behavior"]
