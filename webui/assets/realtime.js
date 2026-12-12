// 隙间 WebUI — 与 Core 的实时连接
//
// 浏览器的 WebSocket 不能带 Authorization 头，所以先用会话 cookie 换一张
// 60 秒的票据，再把票据放进子协议里。断线自动重连，每次重连换新票据。
//
// 收消息一侧是事件表：注册过的类型交给对应处理函数，`desktop_pet.*` 这类
// 带前缀的类型用通配键匹配；没注册的类型只记一条调试日志，不抛错。

/** UI 认识（或明确忽略）的实时事件类型，含通配。 */
export const EVENT_TYPES = [
  "auth.ok",
  "auth.failed",
  "character.initiated_action",
  "character.initiated_response",
  "character.state.changed",
  "world.event.fired",
  "world.environment.changed",
  "call.state_changed",
  "call.event",
  "desktop_pet.*",
  "overload.*",
];

const WILDCARD = ".*";

function resolveHandler(handlers, type) {
  if (Object.prototype.hasOwnProperty.call(handlers, type)) return handlers[type];
  for (const key of Object.keys(handlers)) {
    if (!key.endsWith(WILDCARD)) continue;
    const prefix = key.slice(0, key.length - WILDCARD.length + 1);
    if (type.startsWith(prefix)) return handlers[key];
  }
  return null;
}

/**
 * 造一个事件分派器。
 * handlers: { "type": (data, envelope) => void, "prefix.*": (data, envelope) => void }
 * debug: 未注册事件时调一次，默认 console.debug。
 * 返回 dispatch(envelope)，true 表示这次事件有人处理。
 */
export function createDispatcher(handlers = {}, { debug = null } = {}) {
  const log = typeof debug === "function" ? debug : (message) => console.debug(message);
  return function dispatch(envelope) {
    const type = String(envelope?.type ?? "");
    if (!type) return false;
    const handler = resolveHandler(handlers, type);
    if (typeof handler !== "function") {
      log(`未注册的实时事件：${type}`);
      return false;
    }
    try {
      handler(envelope.data ?? {}, envelope);
    } catch (error) {
      console.error(`处理实时事件 ${type} 失败`, error);
    }
    return true;
  };
}

export function connectRealtime({ onEvent, onState }) {
  let socket = null;
  let attempt = 0;
  let stopped = false;
  let timer = null;

  const notifyState = (value) => {
    try {
      onState?.(value);
    } catch {
      /* 回调里的错误不影响重连 */
    }
  };

  async function ticket() {
    const response = await fetch("/v1/xijian/ws-ticket", {
      method: "POST",
      credentials: "same-origin",
    });
    if (!response.ok) throw new Error(`ticket HTTP ${response.status}`);
    const data = await response.json();
    if (!data?.ticket) throw new Error("ticket missing");
    return data.ticket;
  }

  async function open() {
    if (stopped) return;
    let value;
    try {
      value = await ticket();
    } catch {
      notifyState({ connected: false, reason: "ticket" });
      schedule();
      return;
    }
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}/v1/ws`, [
      "xijian.v1",
      `bearer-${value}`,
    ]);

    socket.addEventListener("open", () => {
      attempt = 0;
      notifyState({ connected: true });
    });

    socket.addEventListener("message", (event) => {
      let envelope;
      try {
        envelope = JSON.parse(event.data);
      } catch {
        return;
      }
      if (envelope?.type === "auth.failed") {
        notifyState({ connected: false, reason: "auth" });
        return;
      }
      if (envelope?.type) {
        try {
          onEvent?.(envelope);
        } catch {
          /* 单个事件处理失败不影响连接 */
        }
      }
    });

    socket.addEventListener("close", () => {
      notifyState({ connected: false, reason: "closed" });
      schedule();
    });

    socket.addEventListener("error", () => {
      socket?.close();
    });
  }

  function schedule() {
    if (stopped) return;
    attempt = Math.min(attempt + 1, 6);
    const delay = Math.min(30000, 1000 * 2 ** (attempt - 1));
    clearTimeout(timer);
    timer = setTimeout(open, delay);
  }

  open();

  return {
    close() {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
      socket = null;
    },
  };
}
