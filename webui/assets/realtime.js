// 隙间 WebUI — 与 Core 的实时连接
//
// 浏览器的 WebSocket 不能带 Authorization 头，所以先用会话 cookie 换一张
// 60 秒的票据，再把票据放进子协议里。断线自动重连，每次重连换新票据。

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
