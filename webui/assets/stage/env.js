// 隙间 WebUI — 世界环境到舞台灯光 / 天空 / 雾
//
// 输入是 GET /v1/xijian/worlds/<id>/environment 的 environment 记录
// （weather / time_of_day / light_level）。输出是一份纯数据 profile，
// 舞台把 profile 套到灯光与雾上；WS 推来新环境时用 1s 插值过渡。
//
// 这里不 import three，颜色都是 0..1 的 [r, g, b]，node 里能直接测。

/** 一天里的四段，unit 为自午夜起的分钟数。夜里跨零点，用 wrap 表示。 */
export const TIME_SEGMENTS = [
  { name: "dawn", start: 5 * 60, end: 7 * 60, wrap: false },
  { name: "day", start: 7 * 60, end: 17 * 60, wrap: false },
  { name: "dusk", start: 17 * 60, end: 20 * 60, wrap: false },
  { name: "night", start: 20 * 60, end: 5 * 60, wrap: true },
];

/** 四段的基础 profile。 */
export const SEGMENT_PRESETS = {
  dawn: {
    skyColor: [0.98, 0.72, 0.55],
    keyColor: [1, 0.84, 0.66],
    ambientColor: [0.88, 0.8, 0.74],
    keyIntensity: 1.25,
    ambientIntensity: 0.55,
    fogDensity: 0.014,
  },
  day: {
    skyColor: [0.62, 0.8, 0.98],
    keyColor: [1, 0.97, 0.92],
    ambientColor: [0.92, 0.95, 1],
    keyIntensity: 2,
    ambientIntensity: 0.9,
    fogDensity: 0.004,
  },
  dusk: {
    skyColor: [0.99, 0.54, 0.4],
    keyColor: [1, 0.68, 0.48],
    ambientColor: [0.9, 0.74, 0.72],
    keyIntensity: 1.45,
    ambientIntensity: 0.62,
    fogDensity: 0.012,
  },
  night: {
    skyColor: [0.05, 0.08, 0.16],
    keyColor: [0.55, 0.64, 0.92],
    ambientColor: [0.3, 0.36, 0.52],
    keyIntensity: 0.55,
    ambientIntensity: 0.35,
    fogDensity: 0.008,
  },
};

/** 天气对雾密度的倍数。 */
export const WEATHER_FOG = {
  sunny: 1,
  clear: 1,
  cloudy: 1.7,
  overcast: 2,
  rain: 3.2,
  storm: 4.5,
  snow: 2.4,
  fog: 5,
};

const MINUTES_PER_DAY = 24 * 60;

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function clamp01(value) {
  return clamp(Number.isFinite(value) ? value : 0, 0, 1);
}

/** 把环境里的 time_of_day 解析成 0..1439 的分钟数。支持 720 / "18:30" / "18:30:00"。 */
export function minutesOfDay(value) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return ((Math.round(value) % MINUTES_PER_DAY) + MINUTES_PER_DAY) % MINUTES_PER_DAY;
  }
  if (typeof value === "string") {
    const match = value.trim().match(/^(\d{1,2}):(\d{2})(?::\d{2})?$/);
    if (match) {
      const hours = clamp(Number(match[1]), 0, 23);
      const minutes = clamp(Number(match[2]), 0, 59);
      return hours * 60 + minutes;
    }
    const numeric = Number(value);
    if (Number.isFinite(numeric)) return minutesOfDay(numeric);
  }
  return 12 * 60;
}

function inSegment(minutes, segment) {
  if (!segment.wrap) return minutes >= segment.start && minutes < segment.end;
  return minutes >= segment.start || minutes < segment.end;
}

/** 一天里的第几段 + 段内进度（0..1）。 */
export function timeSegment(value) {
  const minutes = minutesOfDay(value);
  for (const segment of TIME_SEGMENTS) {
    if (!inSegment(minutes, segment)) continue;
    const span = segment.wrap
      ? MINUTES_PER_DAY - segment.start + segment.end
      : segment.end - segment.start;
    const offset = segment.wrap && minutes < segment.end
      ? MINUTES_PER_DAY - segment.start + minutes
      : minutes - segment.start;
    return { name: segment.name, minutes, progress: clamp01(offset / span) };
  }
  return { name: "day", minutes, progress: 0 };
}

function weatherKey(weather) {
  const key = String(weather ?? "").trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(WEATHER_FOG, key) ? key : "sunny";
}

function mix(from, to, t) {
  return from.map((value, index) => value + (to[index] - value) * t);
}

function scaleColor(color, factor) {
  return color.map((value) => clamp01(value * factor));
}

/**
 * 环境记录 → 灯光 / 天空 / 雾的 profile。
 * light_level 0..1 同时缩放主光与环境光强度；weather 只改雾密度。
 */
export function environmentProfile(environment = {}) {
  const segment = timeSegment(environment?.time_of_day ?? 12 * 60);
  const preset = SEGMENT_PRESETS[segment.name] ?? SEGMENT_PRESETS.day;
  const weather = weatherKey(environment?.weather);
  const rawLevel = environment?.light_level;
  const lightLevel = Number.isFinite(Number(rawLevel)) ? clamp01(Number(rawLevel)) : 0.6;
  const lightScale = 0.35 + 0.9 * lightLevel;

  return {
    weather,
    phase: segment.name,
    progress: segment.progress,
    skyColor: [...preset.skyColor],
    keyColor: [...preset.keyColor],
    ambientColor: [...preset.ambientColor],
    keyIntensity: preset.keyIntensity * lightScale,
    ambientIntensity: preset.ambientIntensity * lightScale,
    fogColor: scaleColor(preset.skyColor, 0.85),
    fogDensity: preset.fogDensity * (WEATHER_FOG[weather] ?? 1),
  };
}

/** 两份 profile 之间插值，t 会被夹到 0..1。 */
export function lerpProfile(from, to, t) {
  if (!from) return { ...to };
  if (!to) return { ...from };
  const amount = clamp01(Number(t) || 0);
  return {
    weather: amount < 0.5 ? from.weather : to.weather,
    phase: amount < 0.5 ? from.phase : to.phase,
    progress: from.progress + (to.progress - from.progress) * amount,
    skyColor: mix(from.skyColor, to.skyColor, amount),
    keyColor: mix(from.keyColor, to.keyColor, amount),
    ambientColor: mix(from.ambientColor, to.ambientColor, amount),
    keyIntensity: from.keyIntensity + (to.keyIntensity - from.keyIntensity) * amount,
    ambientIntensity:
      from.ambientIntensity + (to.ambientIntensity - from.ambientIntensity) * amount,
    fogColor: mix(from.fogColor, to.fogColor, amount),
    fogDensity: from.fogDensity + (to.fogDensity - from.fogDensity) * amount,
  };
}
