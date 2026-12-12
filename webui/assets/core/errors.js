// 隙间 WebUI — 错误呈现
//
// 所有失败都从这里过一道，保证界面上看到的是同一句话：
// 带动作前缀的短句 + 后端返回的原因，绝不把 Error 对象直接丢给用户。

const DEFAULT_FALLBACK = "操作失败";

/** 从任意错误里取一句能给人看的话。 */
export function errorMessage(error, fallback = DEFAULT_FALLBACK) {
  if (!error) return fallback;
  const raw = typeof error === "string" ? error : error.message;
  const text = String(raw ?? "").trim();
  if (!text) return fallback;
  return text;
}

/** 「动作：原因」形式的一句话。 */
export function describeError(error, { action = "" } = {}) {
  const message = errorMessage(error, action ? `${action}失败` : DEFAULT_FALLBACK);
  return action ? `${action}：${message}` : message;
}

/** 判断是不是用户主动中断（AbortController）。 */
export function isAbort(error) {
  return error?.name === "AbortError";
}

export const errors = { message: errorMessage, describe: describeError, isAbort };

export default errors;
