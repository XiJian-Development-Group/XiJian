// 隙间 WebUI — Core API 客户端
// 浏览器认证走 HttpOnly 会话 cookie（打开页面时由 Core 下发），
// 所以这里不需要也不应该接触 Bearer token。

async function readError(response) {
  let detail = "";
  try {
    const text = await response.text();
    if (text) {
      try {
        const parsed = JSON.parse(text);
        detail = parsed?.error?.message || parsed?.error?.code || text;
      } catch {
        detail = text;
      }
    }
  } catch {
    /* 读不出来就用状态码 */
  }
  return `HTTP ${response.status}${detail ? `：${detail.slice(0, 300)}` : ""}`;
}

export async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  if (response.status === 204) return null;
  return response.json();
}

export const api = {
  ping: () => request("/v1/xijian/web/ping"),
  models: () => request("/v1/models"),
  characters: () => request("/v1/xijian/characters?limit=100"),
  character: (id) => request(`/v1/xijian/characters/${encodeURIComponent(id)}`),
  createSession: (title) =>
    request("/v1/xijian/sessions", {
      method: "POST",
      body: JSON.stringify({ title }),
    }),
  appendMessage: (sessionID, role, content) =>
    request(`/v1/xijian/sessions/${encodeURIComponent(sessionID)}/messages`, {
      method: "POST",
      body: JSON.stringify({ role, content }),
    }),
  abort: (requestID) =>
    request("/v1/chat/abort", {
      method: "POST",
      body: JSON.stringify({ request_id: requestID }),
    }),
};

/**
 * 流式对话。逐块把增量文本交给 onDelta；返回完整文本。
 * 中止通过 AbortController 触发，随后调用方应调用 api.abort。
 */
export async function streamChat({ model, messages, characterID, signal, onDelta }) {
  const requestID = crypto.randomUUID();
  const body = {
    model,
    messages: messages.map(({ role, content }) => ({ role, content })),
    temperature: 0.7,
    max_tokens: 2048,
    stream: true,
    stream_options: { include_usage: true },
    xijian: {
      character_id: characterID ?? null,
      world_id: null,
      recall: { enabled: true },
    },
  };

  const response = await fetch("/v1/chat/completions", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      "X-XiJian-Request-Id": requestID,
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok) {
    throw new Error(await readError(response));
  }
  if (!response.body) {
    throw new Error("这个浏览器不支持流式响应");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let full = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) {
          if (line.includes("abort") || line.includes("error")) {
            return full;
          }
          continue;
        }
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (!payload || payload === "[DONE]") continue;
        try {
          const chunk = JSON.parse(payload);
          const choice = chunk.choices?.[0];
          const delta = choice?.delta?.content ?? choice?.message?.content ?? "";
          if (delta) {
            full += delta;
            onDelta(delta);
          }
        } catch {
          /* 忽略无法解析的帧 */
        }
      }
    }
  }

  return full;
}
