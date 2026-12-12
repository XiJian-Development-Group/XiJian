// 隙间 WebUI — 动作选择与播放
//
// 选择规则来自设计 §5.5：按 trigger_tags 匹配 → priority 降序 → 同优先级
// loop 优先 → 兜底 idle。后端 select_motion 还没合并进 v2/webui 时，舞台用
// 这里的本地规则算；两种来源的字段形状一致。
//
// 播放走 three.js AnimationMixer，切换用 crossFadeTo，默认 0.25s。
// selectMotion 是纯函数，node 里能测；mixer 部分无法在 node 里验，测试里显式跳过。

export const DEFAULT_FADE_SECONDS = 0.25;

function asNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function tagList(motion) {
  const raw = motion?.trigger_tags ?? motion?.tags ?? [];
  if (Array.isArray(raw)) return raw.map((tag) => String(tag).trim()).filter(Boolean);
  if (typeof raw === "string") {
    return raw
      .split(/[,\s]+/)
      .map((tag) => tag.trim())
      .filter(Boolean);
  }
  return [];
}

function motionName(motion) {
  return String(motion?.name ?? motion?.id ?? "").trim();
}

function isLoop(motion) {
  if (motion?.loop === false || motion?.loop === 0) return false;
  if (motion?.loop === true || motion?.loop === 1) return true;
  return true;
}

function matchesWanted(motion, wanted) {
  if (wanted.size === 0) return false;
  return tagList(motion).some((tag) => wanted.has(tag.toLowerCase()));
}

function compareMotions(left, right) {
  const priority = asNumber(right?.priority) - asNumber(left?.priority);
  if (priority !== 0) return priority;
  const loop = Number(isLoop(right)) - Number(isLoop(left));
  if (loop !== 0) return loop;
  return motionName(left).localeCompare(motionName(right));
}

/**
 * 从动作库里挑一个动作。
 *
 * @param {object[]} motions character_motions 记录
 * @param {object} options
 * @param {string|null} options.emotion 业务情绪，也算一个匹配标签
 * @param {string[]} options.tags 额外标签
 * @param {string|null} options.behavior 状态行为名（character_state 的 behavior.name）
 * @param {string} options.fallback 兜底动作名，默认 idle
 * @returns {object|null}
 */
export function selectMotion(motions, {
  emotion = null,
  tags = [],
  behavior = null,
  fallback = "idle",
} = {}) {
  const list = Array.isArray(motions) ? motions.filter((item) => item && typeof item === "object") : [];
  if (list.length === 0) return null;

  const wanted = new Set();
  for (const tag of [...tags, behavior, emotion]) {
    const value = String(tag ?? "").trim().toLowerCase();
    if (value) wanted.add(value);
  }

  const matched = list.filter((motion) => matchesWanted(motion, wanted)).sort(compareMotions);
  if (matched.length > 0) return matched[0];

  const idleName = String(fallback ?? "idle").trim().toLowerCase();
  const idle = list
    .filter((motion) => {
      const name = motionName(motion).toLowerCase();
      if (name === idleName || String(motion?.id ?? "").toLowerCase() === idleName) return true;
      return tagList(motion).some((tag) => tag.toLowerCase() === idleName);
    })
    .sort(compareMotions);
  return idle[0] ?? null;
}

/** 动作记录的播放地址。 */
export function motionURL(motion) {
  const raw = motion?.animation_ref ?? motion?.file_path ?? motion?.url ?? "";
  return typeof raw === "string" ? raw.trim() : "";
}

/**
 * 动画播放器。
 *
 * @param {import("three").AnimationMixer} mixer
 * @param {object} options
 * @param {number} options.fade 交叉淡入秒数
 * @param {number|null} options.LoopRepeat three 的循环常量
 * @param {number|null} options.LoopOnce three 的单次常量
 */
export function createMotionPlayer(mixer, {
  fade = DEFAULT_FADE_SECONDS,
  LoopRepeat = null,
  LoopOnce = null,
} = {}) {
  let current = null;
  let currentKey = null;
  let previousKey = null;
  let currentLoop = true;

  function play(key, clip, { loop = true, fadeSeconds = fade } = {}) {
    if (!mixer || !clip) return null;
    if (key === currentKey && current?.isRunning?.()) return current;

    const action = mixer.clipAction(clip);
    action.reset();
    if (loop && LoopRepeat !== null) action.setLoop(LoopRepeat, Infinity);
    if (!loop && LoopOnce !== null) {
      action.setLoop(LoopOnce, 1);
      action.clampWhenFinished = true;
    }
    action.setEffectiveTimeScale(1);
    action.setEffectiveWeight(1);
    action.play();

    if (current && current !== action) current.crossFadeTo(action, fadeSeconds, false);
    else action.fadeIn(fadeSeconds);

    previousKey = currentKey;
    current = action;
    currentKey = key;
    currentLoop = Boolean(loop);
    return action;
  }

  function stop(fadeSeconds = fade) {
    if (!current) return;
    current.fadeOut(fadeSeconds);
    previousKey = currentKey;
    current = null;
    currentKey = null;
  }

  function getCurrentKey() {
    return currentKey;
  }

  function getPreviousKey() {
    return previousKey;
  }

  /** 当前动作是不是循环播放。非循环动作播完要回待机。 */
  function getCurrentLoop() {
    return currentLoop;
  }

  return { play, stop, getCurrentKey, getPreviousKey, getCurrentLoop };
}
