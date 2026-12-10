"""世界导演 — 用一次独立的 AI 调用维持世界的自洽（A4）。

世界不是一堆静态字段：天气、时段、NPC 的状态、正在发生的事，彼此要对得上。
如果全靠角色自己在对话里随口改，世界很快就会自相矛盾（早上说是深夜、
下雨天说阳光刺眼）。所以这里放一个专门的「导演」：

* 按固定间隔读一次世界的当前快照（环境、NPC、最近事件）
* 让模型只输出一个 JSON 补丁，不允许自由发挥
* 严格校验：认不出的键丢掉，越界的值夹回范围，非 JSON 直接放弃这一轮
* 应用走既有的 ``world_environment`` / ``events`` 存根，不自己写状态
* 每次决策记一行日志，出问题时能看出是哪一轮把世界弄歪的

它刻意不做的事：不改角色状态、不推进剧情、不替角色说话。那些属于角色
自己的行为，导演只保证「世界这一层」不打架。

环境变量：

* ``XIJIAN_WORLD_DIRECTOR=0`` — 关掉调度器（测试默认关）
* ``XIJIAN_WORLD_DIRECTOR_SECONDS`` — 间隔秒数，默认 300
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from xijian_api.utils.time import now_ts

_LOGGER = logging.getLogger("xijian_api.world_director")

_SCHED_ENV_FLAG = "XIJIAN_WORLD_DIRECTOR"
_SCHED_ENV_SECONDS = "XIJIAN_WORLD_DIRECTOR_SECONDS"
DEFAULT_INTERVAL_SECONDS = 300
MAX_LOG_ENTRIES = 200

#: 允许导演设置的天气值。收敛到一个闭集，避免模型造词把前端搞坏。
WEATHER_VALUES = ("clear", "cloudy", "overcast", "rain", "storm", "snow", "fog", "windy")

_TICK_THREAD: threading.Thread | None = None
_TICK_STOP = threading.Event()
_TICK_LOCK = threading.Lock()

#: world_id -> 最近的导演决策（新的在前）
_STATE: dict[str, list[dict]] = {}
_STATE_LOCK = threading.Lock()

_DIRECTOR_PROMPT = """你是这个世界的导演，负责让世界状态前后自洽。
只输出一个 JSON 对象，不要解释，不要 Markdown 代码块。

可用字段（都可以省略）：
- "weather": 取值为 {weathers} 之一
- "time_of_day": 0 到 1439 的整数，表示当天第几分钟
- "note": 一句话说明你为什么这样调整（给维护者看，不会展示给用户）

规则：
- 只在世界确实需要一个新状态时才改动；不需要改动就给 {{}}。
- 不要一次跨度太大（比如几分钟内从清晨跳到深夜）。
- 不要写角色台词、不要推进剧情。"""


def _clamp_time(value: Any) -> int | None:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    return minutes % 1440


def parse_directive(text: str) -> dict[str, Any]:
    """把模型输出解析成合法补丁。解析不出来就返回 ``{}``。

    容忍外面包一层 ```json；除此之外不做猜测。
    """
    if not isinstance(text, str):
        return {}
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`")
        if body.startswith("json"):
            body = body[4:]
        body = body.strip()
    start = body.find("{")
    end = body.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        raw = json.loads(body[start:end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(raw, dict):
        return {}

    directive: dict[str, Any] = {}
    weather = raw.get("weather")
    if isinstance(weather, str) and weather in WEATHER_VALUES:
        directive["weather"] = weather
    minutes = _clamp_time(raw.get("time_of_day"))
    if minutes is not None:
        directive["time_of_day"] = minutes
    note = raw.get("note")
    if isinstance(note, str) and note.strip():
        directive["note"] = note.strip()[:200]
    return directive


def build_prompt(world_id: str) -> str:
    """拼导演这一轮看到的快照。"""
    from xijian_api.stubs import state
    from xijian_api.stubs import world_environment, worlds

    world = worlds.get(world_id) or {}
    env = world_environment.ensure_environment(world_id)
    npc_list = [n for n in state.npcs.values() if n.get("world_id") == world_id]

    lines = [
        f"世界：{world.get('name', world_id)}",
        f"世界观：{(world.get('description') or '（无描述）')[:400]}",
        f"当前天气：{env.get('weather', 'unknown')}",
        f"当前时间（分钟）：{env.get('time_of_day', 0)}（1440 分钟制）",
        f"光照：{env.get('light_level', 0.5)}",
    ]
    if npc_list:
        lines.append("世界里的 NPC：")
        for npc in npc_list[:10]:
            lines.append(f"- {npc.get('name', npc.get('id'))}：{npc.get('persona_doc', '')[:80]}")
    return "\n".join(lines)


def run_once(world_id: str, *, complete=None) -> dict[str, Any]:
    """跑一轮导演：取快照 → 问模型 → 校验 → 应用。返回这一轮的决策记录。

    ``complete`` 允许注入一个假的补全函数（测试用），签名为
    ``complete(messages: list[dict]) -> str``。
    """
    prompt = build_prompt(world_id)
    system = _DIRECTOR_PROMPT.format(weathers=", ".join(WEATHER_VALUES))
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]
    raw_text = ""
    try:
        if complete is None:
            raw_text = _ask_model(messages)
        else:
            raw_text = complete(messages) or ""
    except Exception as exc:  # noqa: BLE001 - 后端不可用不该让调度线程死掉
        _LOGGER.warning("world director backend failed for %s: %s", world_id, exc)
        return _record(world_id, {"applied": {}, "error": str(exc)})

    directive = parse_directive(raw_text)
    applied: dict[str, Any] = {}
    if directive:
        from xijian_api.stubs import world_environment

        patch = {k: v for k, v in directive.items() if k != "note"}
        if patch:
            world_environment.patch_environment(world_id, patch)
            applied = patch
    return _record(world_id, {"applied": applied, "note": directive.get("note"), "raw": raw_text[:400]})


def _ask_model(messages: list[dict]) -> str:
    """走聊天管线要一段 JSON。用最小参数，不注入角色上下文。"""
    from xijian_api.stubs import chat as chat_stub

    response = chat_stub.complete(messages, max_tokens=256, temperature=0.4)
    if isinstance(response, tuple):  # 安全层拦下时返回 (body, status)
        return ""
    try:
        return response["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _record(world_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    entry.setdefault("at", now_ts())
    with _STATE_LOCK:
        bucket = _STATE.setdefault(world_id, [])
        bucket.insert(0, entry)
        del bucket[MAX_LOG_ENTRIES:]
    return entry


def history(world_id: str, limit: int = 20) -> list[dict]:
    with _STATE_LOCK:
        return list(_STATE.get(world_id, []))[:limit]


# ---------------------------------------------------------------------------
# 调度
# ---------------------------------------------------------------------------


def _current_interval() -> float:
    raw = os.environ.get(_SCHED_ENV_SECONDS, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_INTERVAL_SECONDS)
    return max(30.0, value)


def _loop() -> None:
    while not _TICK_STOP.wait(_current_interval()):
        try:
            for world_id in _active_world_ids():
                run_once(world_id)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("world director tick failed: %s", exc)


def _active_world_ids() -> list[str]:
    from xijian_api.stubs import state

    ids: list[str] = []
    for world_id, record in list(state.worlds.items()):
        if record.get("director_enabled", True) is False:
            continue
        ids.append(world_id)
    return ids


def start_scheduler() -> dict[str, Any]:
    global _TICK_THREAD
    if os.environ.get(_SCHED_ENV_FLAG) == "0":
        return {"started": False, "reason": "disabled_by_env"}
    with _TICK_LOCK:
        if _TICK_THREAD is not None and _TICK_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        _TICK_STOP.clear()
        _TICK_THREAD = threading.Thread(target=_loop, name="xijian-world-director", daemon=True)
        _TICK_THREAD.start()
    return {"started": True, "interval_s": _current_interval()}


def stop_scheduler() -> dict[str, Any]:
    global _TICK_THREAD
    with _TICK_LOCK:
        _TICK_STOP.set()
        thread = _TICK_THREAD
        _TICK_THREAD = None
    if thread is not None:
        thread.join(timeout=1.0)
    return {"stopped": True}


def scheduler_status() -> dict[str, Any]:
    with _TICK_LOCK:
        running = _TICK_THREAD is not None and _TICK_THREAD.is_alive()
    return {
        "running": running,
        "interval_s": _current_interval(),
        "enabled_by_env": os.environ.get(_SCHED_ENV_FLAG) != "0",
    }


def seed_default() -> None:
    """启动调度线程（环境变量门控）。与其他系统级存根一致，幂等。"""
    if os.environ.get(_SCHED_ENV_FLAG) != "0":
        start_scheduler()


def reset_for_testing() -> None:
    stop_scheduler()
    with _STATE_LOCK:
        _STATE.clear()


__all__ = [
    "WEATHER_VALUES",
    "build_prompt",
    "history",
    "parse_directive",
    "reset_for_testing",
    "run_once",
    "scheduler_status",
    "seed_default",
    "start_scheduler",
    "stop_scheduler",
]
