// 隙间 WebUI — 格式化
//
// 时间、数值、货币三类。输入缺失时返回空串或占位符，绝不返回 "NaN"。

export const EMPTY = "—";

/** 秒级时间戳 → 当天显示时刻，跨天显示「X月X日 HH:MM」。 */
export function formatTime(seconds) {
  if (!seconds) return "";
  const date = new Date(seconds * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const sameDay = date.toDateString() === now.toDateString();
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return time;
  return `${date.getMonth() + 1}月${date.getDate()}日 ${time}`;
}

/** 秒级时间戳 → 完整日期时间。 */
export function formatDateTime(seconds) {
  if (!seconds) return "";
  const date = new Date(seconds * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 世界时刻（从零点起的分钟数）→ "HH:MM"。 */
export function formatClock(minutes) {
  const total = Number(minutes);
  if (!Number.isFinite(total)) return EMPTY;
  const normalized = ((Math.round(total) % 1440) + 1440) % 1440;
  const hour = Math.floor(normalized / 60);
  const minute = normalized % 60;
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

/** 数值 → 千分位字符串；不是有限数时给占位符。 */
export function formatNumber(value, { digits = 0, fallback = EMPTY } = {}) {
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  return number.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** 0..1 的比例 → 百分比；超过 1 的值按原样当百分数。 */
export function formatPercent(value, { digits = 0, fallback = EMPTY } = {}) {
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  const percent = Math.abs(number) <= 1 ? number * 100 : number;
  return `${percent.toFixed(digits)}%`;
}

/** 金额 → "¥12.50"（默认人民币）。 */
export function formatCurrency(amount, { currency = "CNY", locale = "zh-CN", fallback = EMPTY } = {}) {
  const number = Number(amount);
  if (!Number.isFinite(number)) return fallback;
  try {
    return new Intl.NumberFormat(locale, { style: "currency", currency }).format(number);
  } catch {
    return `${number.toFixed(2)} ${currency}`;
  }
}

/** 秒级时间戳 → "刚刚 / 3 分钟前 / 2 小时前 / X月X日"。 */
export function formatRelative(since, now = Date.now()) {
  if (!since) return "";
  const seconds = Number(since);
  if (!Number.isFinite(seconds)) return "";
  const diff = Math.max(0, Math.floor(now / 1000 - seconds));
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 86400 * 7) return `${Math.floor(diff / 86400)} 天前`;
  return formatTime(seconds);
}

/** 一组给视图用的格式化函数。 */
export const format = {
  time: formatTime,
  dateTime: formatDateTime,
  clock: formatClock,
  number: formatNumber,
  percent: formatPercent,
  currency: formatCurrency,
  relative: formatRelative,
};

export default format;
