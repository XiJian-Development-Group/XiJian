// 隙间 WebUI — 业务情绪到 VRM 表情的映射
//
// 业务情绪（neutral / happy / sad / angry / shy / excited / tired）先查模型的
// rig_meta.expression_map；查不到就按同名直连；模型里也没有同名表情时返回
// null，由调用方静默跳过，不猜相近的表情。
//
// 这里不 import three，都是纯函数，node 里能直接测。

/** 设计 §2.4 列出的业务情绪。 */
export const BUSINESS_EMOTIONS = [
  "neutral",
  "happy",
  "sad",
  "angry",
  "shy",
  "excited",
  "tired",
];

/** VRM 1.0 的标准表情名。 */
export const VRM_EXPRESSION_NAMES = [
  "happy",
  "angry",
  "sad",
  "relaxed",
  "surprised",
  "aa",
  "ih",
  "ou",
  "ee",
  "oh",
  "blink",
  "blinkLeft",
  "blinkRight",
  "lookUp",
  "lookDown",
  "lookLeft",
  "lookRight",
  "neutral",
];

/** 中文界面文案里用的情绪名。 */
export const EMOTION_LABELS = {
  neutral: "平静",
  happy: "开心",
  sad: "难过",
  angry: "生气",
  shy: "害羞",
  excited: "兴奋",
  tired: "疲惫",
};

export function emotionLabel(emotion) {
  const key = String(emotion ?? "").trim();
  return EMOTION_LABELS[key] ?? key ?? "";
}

/** rig_meta 可能是 JSON 字符串、对象或 null。 */
export function parseRigMeta(rigMeta) {
  if (!rigMeta) return {};
  if (typeof rigMeta === "string") {
    try {
      const parsed = JSON.parse(rigMeta);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }
  return typeof rigMeta === "object" ? rigMeta : {};
}

/** 取表达式映射表：expression_map 优先，其次 expressions（对象形状）。 */
export function expressionMapOf(rigMeta) {
  const meta = parseRigMeta(rigMeta);
  const candidates = [meta.expression_map, meta.expressions];
  for (const candidate of candidates) {
    if (candidate && typeof candidate === "object" && !Array.isArray(candidate)) {
      return candidate;
    }
  }
  return {};
}

/** 模型声明的表情名列表（rig_meta 里可能以数组或对象形式出现）。 */
export function expressionNamesOf(rigMeta) {
  const meta = parseRigMeta(rigMeta);
  const raw = meta.expressions ?? meta.blend_shapes ?? meta.blendshapes;
  if (Array.isArray(raw)) {
    return raw
      .map((item) => (typeof item === "string" ? item : item?.name))
      .filter((name) => typeof name === "string" && name.trim());
  }
  if (raw && typeof raw === "object") return Object.keys(raw).filter(Boolean);
  return [];
}

function lookupCaseInsensitive(table, key) {
  if (!key) return undefined;
  if (Object.prototype.hasOwnProperty.call(table, key)) return table[key];
  const lower = key.toLowerCase();
  for (const name of Object.keys(table)) {
    if (name.toLowerCase() === lower) return table[name];
  }
  return undefined;
}

/**
 * 解析一个业务情绪应该驱动的 VRM 表情名。
 *
 * @param {string} emotion 业务情绪名
 * @param {object} options
 * @param {object|string|null} options.rigMeta 模型的 rig_meta
 * @param {string[]|Set<string>|null} options.available 模型实际拥有的表情名
 * @returns {string|null} 目标表情名；没有可用目标时返回 null
 */
export function resolveExpression(emotion, { rigMeta = null, available = null } = {}) {
  const wanted = String(emotion ?? "").trim();
  if (!wanted) return null;

  const availableList = available
    ? Array.from(available, (name) => String(name ?? "")).filter(Boolean)
    : null;

  const mapped = lookupCaseInsensitive(expressionMapOf(rigMeta), wanted);
  if (typeof mapped === "string" && mapped.trim()) {
    const target = mapped.trim();
    if (!availableList) return target;
    const present = availableList.find((name) => name === target);
    // 映射指向模型没有的表情：静默跳过，不改用别的表情。
    return present ?? null;
  }

  if (availableList) {
    const present = availableList.find((name) => name.toLowerCase() === wanted.toLowerCase());
    return present ?? null;
  }

  // 没有模型信息时只接受 VRM 标准名。
  return VRM_EXPRESSION_NAMES.includes(wanted) ? wanted : null;
}
