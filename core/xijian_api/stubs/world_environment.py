"""Per-world environment state — weather / time / light / ambient.
每世界环境状态 — 天气 / 时间 / 光照 / 氛围。

A4.2 spec defines a `world_environment` table that holds *visual /
audio ambient state* which the renderer reads to draw the scene, the
audio backend reads to mix the BGM, and the simulator reads to drive
tick-based transitions (time_of_day advances, weather drifts).

A4.2 规格定义了 `world_environment` 表，持有*视觉/音频环境状态*，
渲染器读取它来绘制场景，音频后端读取它来混合 BGM，
模拟器读取它来驱动基于 tick 的转换（time_of_day 推进、天气漂移）。

The module is intentionally simple:

本模块有意保持简单：

* One row per world.  Created lazily on first read.
  每世界一行。首次读取时惰性创建。
* Updateable via ``patch_environment`` (any subset of fields).
  可通过 ``patch_environment`` 更新（任意字段子集）。
* Time-of-day defaults to ``12:00`` (midday) for new worlds.
  新世界的时间默认到 ``12:00``（正午）。
* Light level = deterministic from time_of_day (no-op, here
  computed for callers that want it).
  光照水平由 time_of_day 确定性得出（空操作，此处为需要它的调用者计算）。

v2 additions (design §4.4):

v2 新增（设计 §4.4）：

* Weather vocabulary is the director's closed set.  ``sunny`` is
  accepted on input and normalised to ``clear`` so legacy rows and
  resource packs keep working.
  天气词表以导演的闭集为准。输入中的 ``sunny`` 归一为 ``clear``，
  使旧数据与资源包继续可用。
* Logical-clock fields (``day`` / ``season`` / ``time_scale`` /
  ``last_clock_tick_at`` / ``paused``) live on the same row and are
  advanced by :mod:`xijian_api.stubs.world_clock`.
  逻辑时钟字段（``day`` / ``season`` / ``time_scale`` /
  ``last_clock_tick_at`` / ``paused``）落在同一行，由
  :mod:`xijian_api.stubs.world_clock` 推进。
* :class:`EnvSimulator` rolls the Markov weather table once every 30
  world minutes (winter rain turns to snow, summer overcast is less
  likely to rain).
  :class:`EnvSimulator` 每 30 世界分钟按马尔可夫表掷一次天气
  （冬季的 rain 更容易转 snow，夏季的 overcast 更不容易转 rain）。
* Every observable change (weather / time / light / day / season)
  is broadcast as ``world.environment.changed``.  Broadcast failures
  are swallowed: the state write must not depend on a live WS client.
  每一次可观察变化（天气 / 时间 / 光照 / 天数 / 季节）都通过
  ``world.environment.changed`` 广播。广播失败会被吞掉：
  状态写入不能依赖有存活的 WS 客户端。
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
from typing import Any

from xijian_api.stubs import state
from xijian_api.stubs.world_director import WEATHER_VALUES
from xijian_api.utils.time import now_ts


_LOGGER = logging.getLogger("xijian_api.world_environment")

#: Default weather on world creation.  The director's closed set is the
#: single source of truth, so the default must be one of its values.
#: 创建世界时的默认天气。导演的闭集是唯一权威，默认值必须属于它。
DEFAULT_WEATHER = "clear"

#: Legacy weather spellings accepted on input and folded into the
#: canonical vocabulary.
#: 输入中接受的旧天气写法，折叠进规范词表。
WEATHER_ALIASES: dict[str, str] = {"sunny": "clear"}

#: Default time of day, in minutes-from-midnight (noon = 720).
#: 默认时间，自午夜起的分钟数（正午 = 720）。
DEFAULT_TIME_OF_DAY = 720

#: Default light level, 0..1.
#: 默认光照水平，0..1。
DEFAULT_LIGHT_LEVEL = 0.6

#: Logical-clock defaults (design §4.4).
#: 逻辑时钟默认值（设计 §4.4）。
DEFAULT_DAY = 1
DEFAULT_SEASON = "spring"
DEFAULT_TIME_SCALE = 60.0

#: Season rotation order and length.  ``season_for_day`` maps a world
#: day onto this cycle, 30 days per season.
#: 季节轮换顺序与长度。``season_for_day`` 将世界天数映射到该循环，
#: 每季 30 天。
SEASON_ORDER: tuple[str, ...] = ("spring", "summer", "autumn", "winter")
SEASON_DAYS = 30

#: EnvSimulator rolls the weather once per this many *world* minutes.
#: 环境模拟器每这么多*世界*分钟掷一次天气。
WEATHER_ROLL_INTERVAL_MINUTES = 30

#: EnvSimulator scheduler knobs (same three-piece shape as the other
#: background threads: env-var gate + stop Event + start/stop/status).
#: 环境模拟器调度参数（与其它后台线程相同的三件套：
#: 环境变量开关 + 停止 Event + start/stop/status）。
SIM_ENV_FLAG = "XIJIAN_ENV_SIM"
SIM_ENV_SECONDS = "XIJIAN_ENV_SIM_SECONDS"
DEFAULT_SIM_INTERVAL_SECONDS = 60

#: Serialises read-modify-write on environment rows.  The clock thread,
#: the simulator thread and request handlers all mutate the same record
#: objects (DictDB hands back the cached dict, not a copy), so a lost
#: update would otherwise be invisible until the next read looked wrong.
#: 串行化环境行的读-改-写。时钟线程、模拟器线程与请求处理者都修改同一批
#: 记录对象（DictDB 返回缓存字典而非副本），否则一次丢失更新要等到下次
#: 读到错值才看得出来。
_STATE_LOCK = threading.RLock()


class EnvironmentError(ValueError):
    """Raised when an environment patch carries an invalid value.
    环境补丁携带非法值时抛出。

    The route layer converts it into a stable ``400 environment_error``
    ApiError; stub callers may catch it directly.
    路由层把它转成稳定的 ``400 environment_error`` ApiError；
    存根调用者可直接捕获。
    """


def state_lock() -> threading.RLock:
    """Return the lock guarding environment records.
    返回保护环境记录的锁。

    :mod:`xijian_api.stubs.world_clock` and the simulator take it around
    their read-modify-write cycles so a tick and a PATCH cannot interleave.
    :mod:`xijian_api.stubs.world_clock` 与模拟器在各自的读-改-写周期中
    持有它，使 tick 与 PATCH 不会交错。
    """
    return _STATE_LOCK


def season_for_day(day: int) -> str:
    """Return the season for a 1-based world day.
    返回从 1 开始的世界天数对应的季节。

    Day 1..30 is spring, 31..60 summer, 61..90 autumn, 91..120 winter,
    then the cycle repeats.
    第 1..30 天为春、31..60 为夏、61..90 为秋、91..120 为冬，之后循环。
    """
    index = (max(1, int(day)) - 1) // SEASON_DAYS % len(SEASON_ORDER)
    return SEASON_ORDER[index]


def _default_record(world_id: str) -> dict:
    """Return a default environment record.
    返回默认环境记录。
    """
    return {
        "world_id": world_id,
        "weather": DEFAULT_WEATHER,
        "time_of_day": DEFAULT_TIME_OF_DAY,
        "light_level": DEFAULT_LIGHT_LEVEL,
        "ambient_audio": None,
        "env_meta": {},
        "day": DEFAULT_DAY,
        "season": DEFAULT_SEASON,
        "time_scale": DEFAULT_TIME_SCALE,
        "last_clock_tick_at": None,
        "paused": False,
        "clock_fraction_minutes": 0.0,
        "last_weather_roll_total": None,
        "updated_at": now_ts(),
    }


def ensure_clock_fields(record: dict) -> bool:
    """Fill in missing logical-clock fields on ``record``.

    Returns ``True`` when anything was added or repaired, so the caller
    can persist the row explicitly (DictDB returns the cached dict and
    only writes through on ``bucket[key] = record``).
    补齐 ``record`` 上缺失的逻辑时钟字段。

    有新增或修正时返回 ``True``，以便调用方显式落盘
    （DictDB 返回缓存字典，只有 ``bucket[key] = record`` 才写透）。
    """
    changed = False
    day = record.get("day")
    if not isinstance(day, int) or isinstance(day, bool) or day < 1:
        record["day"] = DEFAULT_DAY
        changed = True
    if record.get("season") not in SEASON_ORDER:
        record["season"] = season_for_day(int(record["day"]))
        changed = True
    scale = record.get("time_scale")
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or not math.isfinite(float(scale)) or float(scale) <= 0:
        record["time_scale"] = DEFAULT_TIME_SCALE
        changed = True
    if "paused" not in record:
        record["paused"] = False
        changed = True
    if "last_clock_tick_at" not in record:
        record["last_clock_tick_at"] = None
        changed = True
    fraction = record.get("clock_fraction_minutes")
    if not isinstance(fraction, (int, float)) or isinstance(fraction, bool):
        record["clock_fraction_minutes"] = 0.0
        changed = True
    if "last_weather_roll_total" not in record:
        record["last_weather_roll_total"] = None
        changed = True
    return changed


def normalise_weather(value: Any) -> str:
    """Fold a weather spelling into the director's closed vocabulary.

    ``sunny`` maps to ``clear``.  Anything outside
    :data:`WEATHER_VALUES` raises :class:`EnvironmentError` so a typo or
    a model-invented word never reaches the renderer.
    将天气写法折叠进导演的闭集词表。

    ``sunny`` 映射为 ``clear``。任何不在 :data:`WEATHER_VALUES` 中的值
    抛出 :class:`EnvironmentError`，使拼写错误或模型造词不会到达渲染器。
    """
    if not isinstance(value, str):
        raise EnvironmentError("weather must be a string")
    key = value.strip().lower()
    key = WEATHER_ALIASES.get(key, key)
    if key not in WEATHER_VALUES:
        raise EnvironmentError(
            f"unknown weather {value!r}; expected one of {', '.join(WEATHER_VALUES)}"
        )
    return key


def _migrate(record: dict) -> bool:
    """Repair legacy rows in place; return whether anything changed.
    就地修复旧记录；返回是否有改动。
    """
    changed = ensure_clock_fields(record)
    weather = record.get("weather")
    if isinstance(weather, str) and weather in WEATHER_ALIASES:
        record["weather"] = WEATHER_ALIASES[weather]
        changed = True
    return changed


def get(world_id: str) -> dict | None:
    """Return the environment record for ``world_id`` (creating one if absent).

    ``None`` is returned *only* for the explicit "world doesn't exist"
    case (the caller already supplies world_id from a known id, so this
    rarely matters, but we honour the contract).
    返回 ``world_id`` 的环境记录（缺失时创建）。

    仅当"世界不存在"时返回 ``None``（调用者已从已知 id 提供 world_id，
    所以这很少有关系，但我们遵守约定）。
    """
    with _STATE_LOCK:
        record = state.world_environment.get(world_id)
        if record is None:
            # Treat as "no world" so callers like the scheduler can early-exit.
            # The audit / route layer is responsible for materializing an
            # initial record via :func:`ensure_environment`.
            # 视为"无世界"，以便调度器等调用者可提前退出。
            # 审计/路由层负责通过 :func:`ensure_environment` 实现初始记录。
            return None
        if _migrate(record):
            state.world_environment[world_id] = record
        return record


def ensure_environment(world_id: str) -> dict:
    """Materialize a default environment record if absent; return it.

    Idempotent.  Called by the world-creation route and any test fixture
    that wants a deterministic environment shape.
    若不存在则物化默认环境记录；然后返回它。

    幂等。由世界创建路由和任何需要确定环境形状的测试装置调用。
    """
    with _STATE_LOCK:
        record = state.world_environment.get(world_id)
        if record is not None:
            if _migrate(record):
                state.world_environment[world_id] = record
            return record
        record = _default_record(world_id)
        state.world_environment[world_id] = record
        return record


def _observable(record: dict) -> dict:
    """Return the fields carried by ``world.environment.changed``.
    返回 ``world.environment.changed`` 携带的字段。
    """
    return {
        "weather": record.get("weather"),
        "time_of_day": record.get("time_of_day"),
        "light_level": record.get("light_level"),
        "day": record.get("day"),
        "season": record.get("season"),
    }


def environment_payload(record: dict) -> dict:
    """Public alias of :func:`_observable` used by the clock module.
    :func:`_observable` 的公开别名，供时钟模块使用。
    """
    return _observable(record)


def publish_environment_changed(world_id: str, record: dict) -> None:
    """Broadcast ``world.environment.changed`` for one world.

    Best effort: a missing WS layer or a dead client must never break a
    state write, so every failure is logged at debug level and dropped.
    为一个世界广播 ``world.environment.changed``。

    尽力而为：WS 层缺失或客户端断开都不能破坏状态写入，
    因此所有失败只记 debug 日志并丢弃。
    """
    payload = {"world_id": world_id, **_observable(record)}
    try:
        from xijian_api.routes.ws_routes import publish_event

        publish_event("world.environment.changed", payload)
    except Exception as exc:  # noqa: BLE001 - broadcast is never fatal
        _LOGGER.debug("environment broadcast failed for %s: %s", world_id, exc)


def patch_environment(
    world_id: str, patch: dict[str, Any], *, now: float | None = None
) -> dict:
    """Update a subset of the environment fields; create on first call.

    Recognised keys: ``weather`` (director vocabulary, ``sunny`` folded
    into ``clear``), ``time_of_day`` (0..1439 minutes), ``light_level``
    (0..1), ``ambient_audio`` (path string or ``None``), ``day``
    (>= 1, season follows the day), ``season``, ``time_scale``
    (> 0, real seconds per world minute) and ``paused``.  ``env_meta``
    merges.  Values outside the recognised keys are silently accepted
    into ``env_meta`` for forward-compat.

    Raises :class:`EnvironmentError` for invalid weather / day /
    season / time_scale; nothing is applied in that case.  A real
    change of an observable field broadcasts
    ``world.environment.changed``.
    更新环境字段的子集；首次调用时创建。

    识别的键：``weather``（导演词表，``sunny`` 折叠为 ``clear``）、
    ``time_of_day`` (0..1439 分钟)、``light_level`` (0..1)、
    ``ambient_audio``（路径字符串或 ``None``）、``day``（>= 1，季节随
    天数走）、``season``、``time_scale``（> 0，世界每分钟对应的现实秒数）
    与 ``paused``。``env_meta`` 做合并。识别的键之外的值被静默接受到
    ``env_meta`` 中以保持前向兼容。

    非法 weather / day / season / time_scale 抛
    :class:`EnvironmentError`，此时不做任何应用。可观察字段真的变化时
    广播 ``world.environment.changed``。
    """
    with _STATE_LOCK:
        record = ensure_environment(world_id)
        before = _observable(record)
        timestamp = float(now) if now is not None else float(now_ts())
        meta = record.get("env_meta")
        meta = dict(meta) if isinstance(meta, dict) else {}
        staged: dict[str, Any] = {}
        for key, value in patch.items():
            if key == "weather":
                staged["weather"] = normalise_weather(value)
            elif key == "ambient_audio":
                staged["ambient_audio"] = value
            elif key == "time_of_day":
                try:
                    minutes = int(value) % 1440
                except (TypeError, ValueError):
                    _LOGGER.debug("invalid time_of_day %r for world %s", value, world_id)
                    continue
                staged["time_of_day"] = minutes
                staged["light_level"] = _light_from_time(minutes)
                # An explicit time write restarts the sub-minute accumulator.
                # 显式写时间时重置不足一分钟的累加量。
                staged["clock_fraction_minutes"] = 0.0
            elif key == "light_level":
                try:
                    lvl = float(value)
                except (TypeError, ValueError):
                    continue
                staged["light_level"] = max(0.0, min(1.0, lvl))
            elif key == "day":
                try:
                    day = int(value)
                except (TypeError, ValueError):
                    raise EnvironmentError("day must be an integer") from None
                if day < 1:
                    raise EnvironmentError("day must be >= 1")
                staged["day"] = day
                staged["season"] = season_for_day(day)
            elif key == "season":
                if value not in SEASON_ORDER:
                    raise EnvironmentError(
                        f"unknown season {value!r}; expected one of {', '.join(SEASON_ORDER)}"
                    )
                staged["season"] = value
            elif key == "time_scale":
                try:
                    scale = float(value)
                except (TypeError, ValueError):
                    raise EnvironmentError("time_scale must be a number") from None
                if not math.isfinite(scale) or scale <= 0:
                    raise EnvironmentError("time_scale must be positive")
                staged["time_scale"] = scale
            elif key == "paused":
                staged["paused"] = bool(value)
            else:
                meta[key] = value
        record.update(staged)
        record["env_meta"] = meta
        record["updated_at"] = timestamp
        state.world_environment[world_id] = record
        changed = _observable(record) != before
    # Broadcast outside the lock: a slow WS client must not block writers.
    # 在锁外广播：慢的 WS 客户端不能挡住写入者。
    if changed:
        publish_environment_changed(world_id, record)
    return record


def _light_from_time(minutes: int | float) -> float:
    """Return a deterministic light level from time-of-day minutes.

    A simple sinusoidal model where noon=1.0, midnight=0.0.  Callers can
    override via ``light_level`` if they have a richer model.
    从时间分钟数返回确定性的光照水平。

    简单的正弦模型，正午=1.0，午夜=0.0。调用者若有更丰富的模型
    可通过 ``light_level`` 覆盖。
    """
    # Phase shift so peak lands at 12:00.
    # 相移使峰值落在 12:00。
    radians = ((float(minutes) - 720) / 1440.0) * 2 * math.pi
    return 0.5 + 0.5 * math.cos(radians)


def delete(world_id: str) -> bool:
    """Drop the environment record for a world.
    删除世界的环境记录。
    """
    with _STATE_LOCK:
        return state.world_environment.pop(world_id, None) is not None


# ---------------------------------------------------------------------------
# Environment simulator (design §4.4)
# 环境模拟器（设计 §4.4）
# ---------------------------------------------------------------------------

#: Markov weather transition table, straight from design §4.4.  Rows sum
#: to 1.0; seasonal corrections are applied in
#: :func:`transition_probabilities`, which also renormalises.
#: 马尔可夫天气转移表，取自设计 §4.4。每行和为 1.0；季节修正由
#: :func:`transition_probabilities` 施加并重新归一。
_TRANSITIONS: dict[str, dict[str, float]] = {
    "clear": {"clear": 0.60, "cloudy": 0.30, "windy": 0.10},
    "cloudy": {"cloudy": 0.35, "clear": 0.30, "overcast": 0.35},
    "overcast": {"rain": 0.40, "cloudy": 0.40, "overcast": 0.20},
    "rain": {"overcast": 0.50, "rain": 0.35, "storm": 0.15},
    "storm": {"rain": 0.60, "overcast": 0.40},
    "snow": {"snow": 0.60, "overcast": 0.40},
    "fog": {"cloudy": 0.60, "clear": 0.40},
    "windy": {"clear": 0.50, "cloudy": 0.50},
}


def transition_probabilities(weather: str, season: str) -> dict[str, float]:
    """Return the weather transition row for ``weather`` in ``season``.

    Seasonal corrections (design §4.4): winter adds ``rain -> snow``
    +0.5, summer lowers ``overcast -> rain`` by 0.2.  The row is
    renormalised so callers can sample it directly.  ``snow`` only
    persists in winter; in other seasons it behaves like ``overcast``.
    返回 ``season`` 下 ``weather`` 的天气转移行。

    季节修正（设计 §4.4）：冬季给 ``rain -> snow`` 加 0.5，夏季把
    ``overcast -> rain`` 减 0.2。行会重新归一，调用方可直接采样。
    ``snow`` 只在冬季持续，其它季节按 ``overcast`` 处理。
    """
    base = weather if weather in _TRANSITIONS else DEFAULT_WEATHER
    if base == "snow" and season != "winter":
        base = "overcast"
    row = dict(_TRANSITIONS[base])
    if season == "winter" and base == "rain":
        row["snow"] = row.get("snow", 0.0) + 0.5
    if season == "summer" and base == "overcast":
        row["rain"] = max(0.0, row.get("rain", 0.0) - 0.2)
    total = sum(row.values())
    if total <= 0:
        return {DEFAULT_WEATHER: 1.0}
    return {name: weight / total for name, weight in row.items() if weight > 0}


def _sample_row(row: dict[str, float], rng: random.Random) -> str:
    """Sample one weather name from a normalised transition row.

    Iteration order is sorted so a seeded :class:`random.Random` gives a
    reproducible sequence, which the tests rely on.
    从归一化转移行中采样一个天气名。

    迭代顺序固定为字典序，使给定种子的 :class:`random.Random` 产生可复现
    序列，测试依赖这一点。
    """
    roll = rng.random()
    cumulative = 0.0
    last = DEFAULT_WEATHER
    for name in sorted(row):
        last = name
        cumulative += row[name]
        if roll < cumulative:
            return name
    return last


def _current_sim_interval() -> float:
    """Read the simulator tick interval from the environment (min 1 s).
    从环境变量读取模拟器 tick 间隔（最小 1 秒）。
    """
    raw = os.environ.get(SIM_ENV_SECONDS, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_SIM_INTERVAL_SECONDS)
    return max(1.0, value)


class EnvSimulator:
    """Drift the weather of every world along the Markov table.

    One instance owns its RNG and its scheduler thread; the module-level
    singleton below is what the app seeds.  Tests construct their own
    instance with a seeded RNG and call :meth:`roll` / :meth:`step`
    directly.
    按马尔可夫表让每个世界的天气漂移。

    一个实例持有自己的随机源与调度线程；应用播种的是下面的模块级单例。
    测试可用给定种子的随机源构造自己的实例并直接调用
    :meth:`roll` / :meth:`step`。
    """

    def __init__(
        self,
        *,
        rng: random.Random | None = None,
        interval_seconds: float | None = None,
    ) -> None:
        self._rng = rng if rng is not None else random.Random()
        #: Explicit constructor interval wins; otherwise the env var is
        #: re-read on every start so operators can retune without a restart.
        #: 构造时显式给出的间隔优先；否则每次启动重读环境变量，
        #: 运营者无需重启即可调整。
        self._interval_override = (
            float(interval_seconds) if interval_seconds is not None else None
        )
        self._interval = (
            self._interval_override
            if self._interval_override is not None
            else float(DEFAULT_SIM_INTERVAL_SECONDS)
        )
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # -- simulation ---------------------------------------------------------

    def roll(
        self,
        world_id: str,
        *,
        rng: random.Random | None = None,
        force: bool = True,
    ) -> dict[str, Any] | None:
        """Roll the weather once for ``world_id`` and apply the result.

        ``force`` skips the 30-world-minute gate; :meth:`step` handles
        the gate and calls this with ``force=True`` after checking it.
        Returns a summary dict, or ``None`` when the world is unknown.
        为 ``world_id`` 掷一次天气并应用结果。

        ``force`` 跳过 30 世界分钟的门槛；:meth:`step` 先检查门槛，
        通过后以 ``force=True`` 调用这里。返回摘要字典，世界不存在时
        返回 ``None``。
        """
        with state_lock():
            world = state.worlds.get(world_id)
            if world is None:
                return None
            record = ensure_environment(world_id)
            day = int(record.get("day") or DEFAULT_DAY)
            total = day * 1440.0 + float(record.get("time_of_day") or 0.0)
            previous = record.get("weather")
            try:
                current = normalise_weather(previous if previous is not None else DEFAULT_WEATHER)
            except EnvironmentError:
                current = DEFAULT_WEATHER
            season = str(record.get("season") or season_for_day(day))
            row = transition_probabilities(current, season)
            weather = _sample_row(row, rng if rng is not None else self._rng)
            record["last_weather_roll_total"] = total
            changed = weather != previous
            if changed:
                record["weather"] = weather
                record["updated_at"] = now_ts()
            state.world_environment[world_id] = record
            result = {
                "world_id": world_id,
                "rolled": True,
                "previous": previous,
                "weather": record.get("weather"),
                "changed": changed,
                "day": day,
                "season": season,
            }
        # Broadcast outside the lock: a slow WS client must not block rolls.
        # 在锁外广播：慢的 WS 客户端不能挡住掷骰。
        if changed:
            publish_environment_changed(world_id, record)
        return result

    def step(self, world_id: str, *, force: bool = False) -> dict[str, Any] | None:
        """Advance one world by at most one weather roll.

        The gate is world time, not wall time: a roll happens once the
        record's logical clock has moved 30 minutes since the previous
        roll.  Paused and inactive worlds are skipped.  The first call
        only records the baseline so a freshly started simulator does
        not change the weather immediately.
        让一个世界最多推进一次天气掷骰。

        门槛是世界时间而非墙钟时间：记录上的逻辑时钟距上次掷骰走满
        30 分钟才掷。暂停与非活跃的世界跳过。首次调用只记录基线，
        使刚启动的模拟器不会立刻改天气。
        """
        with state_lock():
            world = state.worlds.get(world_id)
            if world is None:
                return None
            record = ensure_environment(world_id)
            if not force:
                if record.get("paused"):
                    return None
                if not world.get("is_active", True):
                    return None
            day = int(record.get("day") or DEFAULT_DAY)
            total = day * 1440.0 + float(record.get("time_of_day") or 0.0)
            last = record.get("last_weather_roll_total")
            if last is None:
                record["last_weather_roll_total"] = total
                state.world_environment[world_id] = record
                return {
                    "world_id": world_id,
                    "rolled": False,
                    "weather": record.get("weather"),
                    "changed": False,
                    "day": day,
                    "season": record.get("season"),
                    "reason": "baseline",
                }
            try:
                last_total = float(last)
            except (TypeError, ValueError):
                last_total = total
            if not force and total - last_total < WEATHER_ROLL_INTERVAL_MINUTES:
                return None
            return self.roll(world_id, force=True)

    def tick_all(self) -> list[dict[str, Any]]:
        """Step every world once; return the per-world summaries.
        对每个世界推进一次；返回逐世界摘要。
        """
        summaries: list[dict[str, Any]] = []
        for world_id in list(state.worlds.keys()):
            try:
                summary = self.step(world_id)
            except Exception as exc:  # noqa: BLE001 - one bad world must not stop the rest
                _LOGGER.warning("environment simulation failed for %s: %s", world_id, exc)
                continue
            if summary is not None:
                summaries.append(summary)
        return summaries

    # -- scheduler ----------------------------------------------------------

    def start(self) -> dict[str, Any]:
        """Start the tick thread unless the env flag disables it.
        启动 tick 线程，环境变量关闭时返回未启动。
        """
        if os.environ.get(SIM_ENV_FLAG) == "0":
            return {"started": False, "reason": "disabled_by_env"}
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return {"started": False, "reason": "already_running"}
            if self._interval_override is None:
                self._interval = _current_sim_interval()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="xijian-env-simulator", daemon=True
            )
            self._thread.start()
        return {"started": True, "interval_s": self._interval}

    def stop(self) -> dict[str, Any]:
        """Stop the tick thread and wait briefly for it to exit.
        停止 tick 线程并短暂等待其退出。
        """
        with self._lock:
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout=1.0)
        return {"stopped": True}

    def status(self) -> dict[str, Any]:
        """Return the scheduler status snapshot.
        返回调度器状态快照。
        """
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
        return {
            "running": running,
            "interval_s": self._interval,
            "enabled_by_env": os.environ.get(SIM_ENV_FLAG) != "0",
        }

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.tick_all()
            except Exception as exc:  # noqa: BLE001 - the loop must survive one bad tick
                _LOGGER.warning("environment simulator tick failed: %s", exc)


#: Module-level simulator used by the app and by the seed hook.
#: 应用与播种钩子使用的模块级模拟器。
_SIMULATOR = EnvSimulator()


def start() -> dict[str, Any]:
    """Start the module-level simulator (env-gated).
    启动模块级模拟器（受环境变量门控）。
    """
    return _SIMULATOR.start()


def stop() -> dict[str, Any]:
    """Stop the module-level simulator.
    停止模块级模拟器。
    """
    return _SIMULATOR.stop()


def status() -> dict[str, Any]:
    """Return the module-level simulator status.
    返回模块级模拟器状态。
    """
    return _SIMULATOR.status()


def start_simulator() -> dict[str, Any]:
    """Alias of :func:`start`, matching the other schedulers' naming.
    :func:`start` 的别名，与其它调度器命名一致。
    """
    return _SIMULATOR.start()


def stop_simulator() -> dict[str, Any]:
    """Alias of :func:`stop`, matching the other schedulers' naming.
    :func:`stop` 的别名，与其它调度器命名一致。
    """
    return _SIMULATOR.stop()


def simulator_status() -> dict[str, Any]:
    """Alias of :func:`status`, matching the other schedulers' naming.
    :func:`status` 的别名，与其它调度器命名一致。
    """
    return _SIMULATOR.status()


def seed_default() -> None:
    """Start the simulator thread (env-gated); idempotent.
    启动模拟器线程（受环境变量门控）；幂等。
    """
    if os.environ.get(SIM_ENV_FLAG) != "0":
        _SIMULATOR.start()


def reset_for_testing() -> None:
    """Stop the simulator and clear all environment records for testing.
    停止模拟器并清空所有环境记录用于测试。
    """
    _SIMULATOR.stop()
    with _STATE_LOCK:
        state.world_environment.clear()


__all__ = [
    "DEFAULT_WEATHER",
    "DEFAULT_TIME_OF_DAY",
    "DEFAULT_LIGHT_LEVEL",
    "DEFAULT_DAY",
    "DEFAULT_SEASON",
    "DEFAULT_TIME_SCALE",
    "SEASON_ORDER",
    "SEASON_DAYS",
    "WEATHER_ALIASES",
    "WEATHER_VALUES",
    "WEATHER_ROLL_INTERVAL_MINUTES",
    "SIM_ENV_FLAG",
    "SIM_ENV_SECONDS",
    "DEFAULT_SIM_INTERVAL_SECONDS",
    "EnvironmentError",
    "EnvSimulator",
    "get",
    "ensure_environment",
    "ensure_clock_fields",
    "normalise_weather",
    "season_for_day",
    "environment_payload",
    "publish_environment_changed",
    "patch_environment",
    "transition_probabilities",
    "state_lock",
    "start",
    "stop",
    "status",
    "start_simulator",
    "stop_simulator",
    "simulator_status",
    "seed_default",
    "delete",
    "reset_for_testing",
]
