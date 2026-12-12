// 隙间 WebUI — 口型同步
//
// 读正在播放的音频（AnalyserNode），按帧算音量与频谱重心，映射到 VRM 的
// 五个元音表情 aa / ih / ou / ee / oh。只在语音播放与通话时启用；没有音频
// 在播时把五个权重归零。
//
// rmsLevel / visemeWeights 是纯函数，node 里能测；AnalyserNode 部分在浏览器里跑。

const TIME_WINDOW_MS = 40;

function clamp01(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return 0;
  return Math.min(1, Math.max(0, number));
}

/** 时域字节（0..255，128 为静音）→ 0..1 的 RMS 音量。 */
export function rmsLevel(bytes) {
  if (!bytes || typeof bytes.length !== "number" || bytes.length === 0) return 0;
  let sum = 0;
  for (let index = 0; index < bytes.length; index += 1) {
    const centered = (bytes[index] - 128) / 128;
    sum += centered * centered;
  }
  return clamp01(Math.sqrt(sum / bytes.length));
}

/** 频域字节 → 0..1 的频谱重心（相对 Nyquist）。 */
export function spectralCentroid(bins) {
  if (!bins || typeof bins.length !== "number" || bins.length === 0) return 0.35;
  let weighted = 0;
  let total = 0;
  for (let index = 0; index < bins.length; index += 1) {
    const magnitude = bins[index] / 255;
    weighted += magnitude * (index / bins.length);
    total += magnitude;
  }
  if (total <= 1e-6) return 0.35;
  return clamp01(weighted / total);
}

// 每个元音对应的频谱重心中心点。重心是相对值，和采样率无关。
const VOWEL_CENTERS = [
  { name: "ou", center: 0.12 },
  { name: "oh", center: 0.26 },
  { name: "aa", center: 0.42 },
  { name: "ee", center: 0.6 },
  { name: "ih", center: 0.78 },
];

export const VISEME_NAMES = VOWEL_CENTERS.map((item) => item.name);

/**
 * 由音量与频谱重心算五个元音的权重。
 * 重心落在相邻两个中心点之间时，两边各分一部分，保证口型连续。
 */
export function visemeWeights({ level = 0, centroid = 0.35, previous = null } = {}) {
  const loudness = clamp01(level);
  const target = { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };
  if (loudness > 0.015) {
    const position = clamp01(centroid);
    let lower = VOWEL_CENTERS[0];
    let upper = VOWEL_CENTERS[VOWEL_CENTERS.length - 1];
    for (let index = 0; index < VOWEL_CENTERS.length - 1; index += 1) {
      if (position >= VOWEL_CENTERS[index].center && position <= VOWEL_CENTERS[index + 1].center) {
        lower = VOWEL_CENTERS[index];
        upper = VOWEL_CENTERS[index + 1];
        break;
      }
    }
    const span = upper.center - lower.center || 1;
    const mix = clamp01((position - lower.center) / span);
    // 平方根让音量小时口型也有一点开合，不至于完全不动。
    const openness = Math.sqrt(loudness);
    target[lower.name] = openness * (1 - mix);
    target[upper.name] = openness * mix;
  }

  if (!previous) return target;

  // 攻击快、释放慢：起音及时，收尾留一点余量，避免嘴巴抖。
  const smoothed = { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };
  for (const name of VISEME_NAMES) {
    const from = clamp01(previous[name] ?? 0);
    const to = target[name];
    const rate = to > from ? 0.65 : 0.22;
    smoothed[name] = clamp01(from + (to - from) * rate);
  }
  return smoothed;
}

/**
 * 把 AnalyserNode 接到一个 <audio> / <video> 上，按帧更新 VRM 表情。
 * 只在 enabled 且音频在播时输出权重。
 */
export function createLipSync({ audioContextFactory = null } = {}) {
  let context = null;
  let analyser = null;
  let source = null;
  let element = null;
  let enabled = true;
  let playing = false;
  let timeBytes = null;
  let freqBytes = null;
  let weights = null;

  function ensureContext() {
    if (context) return context;
    const factory = audioContextFactory
      || (typeof window !== "undefined" ? window.AudioContext || window.webkitAudioContext : null);
    if (!factory) return null;
    context = new factory();
    analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.55;
    timeBytes = new Uint8Array(analyser.fftSize);
    freqBytes = new Uint8Array(analyser.frequencyBinCount);
    return context;
  }

  function onPlay() {
    playing = true;
    context?.resume?.().catch(() => {});
  }

  function onStop() {
    playing = false;
    weights = null;
  }

  function attach(audio) {
    if (!audio || typeof audio.addEventListener !== "function") return false;
    if (element === audio) return true;
    detach();
    const ctx = ensureContext();
    if (!ctx) return false;
    try {
      source = ctx.createMediaElementSource(audio);
      source.connect(analyser);
      analyser.connect(ctx.destination);
    } catch {
      // 同一个元素重复建 source 会抛错；这时保持已有连接，不阻断播放。
      source = null;
      return false;
    }
    element = audio;
    element.addEventListener("play", onPlay);
    element.addEventListener("pause", onStop);
    element.addEventListener("ended", onStop);
    element.addEventListener("emptied", onStop);
    return true;
  }

  function detach() {
    if (element) {
      element.removeEventListener("play", onPlay);
      element.removeEventListener("pause", onStop);
      element.removeEventListener("ended", onStop);
      element.removeEventListener("emptied", onStop);
    }
    try {
      source?.disconnect();
    } catch {
      /* 已断开 */
    }
    source = null;
    element = null;
    playing = false;
    weights = null;
  }

  /** 每帧调用：更新并返回权重表；没在播时返回 null。 */
  function update({ now = null } = {}) {
    if (!enabled || !playing || !analyser) return null;
    if (now !== null) {
      // 限速由调用方控制；这里只标一下时间，避免高频重复采样。
      if (update.last !== null && now - update.last < TIME_WINDOW_MS) return weights;
      update.last = now;
    }
    analyser.getByteTimeDomainData(timeBytes);
    analyser.getByteFrequencyData(freqBytes);
    const level = rmsLevel(timeBytes);
    const centroid = spectralCentroid(freqBytes);
    weights = visemeWeights({ level, centroid, previous: weights });
    return weights;
  }
  update.last = null;

  function reset(expressionManager) {
    weights = null;
    if (!expressionManager) return;
    for (const name of VISEME_NAMES) {
      try {
        expressionManager.setValue(name, 0);
      } catch {
        /* 模型没有这个表情就跳过 */
      }
    }
  }

  function setEnabled(value) {
    enabled = Boolean(value);
    if (!enabled) weights = null;
  }

  function dispose(expressionManager = null) {
    reset(expressionManager);
    detach();
    try {
      analyser?.disconnect();
    } catch {
      /* 已断开 */
    }
    analyser = null;
    try {
      context?.close?.();
    } catch {
      /* 已关闭 */
    }
    context = null;
  }

  return {
    attach,
    detach,
    update,
    reset,
    setEnabled,
    dispose,
    get playing() {
      return playing;
    },
    get enabled() {
      return enabled;
    },
  };
}
