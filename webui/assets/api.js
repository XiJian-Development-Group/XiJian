// 隙间 WebUI — Core API 客户端
// 浏览器认证走 HttpOnly 会话 cookie（打开页面时由 Core 下发），
// 所以这里不需要也不应该接触 Bearer token。

const jsonBody = (body) => JSON.stringify(body);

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

// 纯文本响应（会话导出走 Markdown，不是 JSON）。
async function requestText(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.text();
}

export const api = {
  ping: () => request("/v1/xijian/web/ping"),
  uploadFile: async (file, purpose = "user_data") => {
    const form = new FormData();
    form.append("file", file, file.name || "upload.bin");
    form.append("purpose", purpose);
    const response = await fetch("/v1/files", {
      method: "POST",
      credentials: "same-origin",
      body: form,
    });
    if (!response.ok) throw new Error(await readError(response));
    return response.json();
  },
  models: () => request("/v1/models"),
  backends: {
    list: () => request("/v1/xijian/backends"),
    create: (body) => request("/v1/xijian/backends", { method: "POST", body: jsonBody(body) }),
    update: (id, body) => request(`/v1/xijian/backends/${id}`, { method: "PATCH", body: jsonBody(body) }),
    remove: (id) => request(`/v1/xijian/backends/${id}`, { method: "DELETE" }),
  },
  backendPresets: () => request("/v1/xijian/backend-presets"),
  provider: {
    models: (body) => request("/v1/xijian/provider/models", { method: "POST", body: jsonBody(body) }),
  },
  settings: {
    get: () => request("/v1/xijian/settings"),
    patch: (values) => request("/v1/xijian/settings", { method: "PATCH", body: jsonBody(values) }),
  },
  agent: {
    status: () => request("/v1/xijian/agent/status"),
  },
  core: {
    info: () => request("/v1/xijian/core/info"),
    restart: () => request("/v1/xijian/core/restart", { method: "POST", body: "{}" }),
    restartStatus: (id) => request(`/v1/xijian/core/restart/${encodeURIComponent(id)}`),
  },
  config: {
    get: () => request("/v1/xijian/config"),
    patch: (values, reset = []) => request("/v1/xijian/config", {
      method: "PATCH",
      body: jsonBody({ values, reset }),
    }),
    resetAll: () => request("/v1/xijian/config/reset-all", { method: "POST", body: "{}" }),
    restoreBackup: () => request("/v1/xijian/config/restore-backup", { method: "POST", body: "{}" }),
  },
  desktop: {
    pets: {
      list: () => request("/v1/xijian/desktop/pets"),
      create: (body) => request("/v1/xijian/desktop/pets", { method: "POST", body: jsonBody(body) }),
      activate: (id) => request(`/v1/xijian/desktop/pets/${encodeURIComponent(id)}/activate`, { method: "POST", body: "{}" }),
      deactivate: (id) => request(`/v1/xijian/desktop/pets/${encodeURIComponent(id)}/deactivate`, { method: "POST", body: "{}" }),
      remove: (id) => request(`/v1/xijian/desktop/pets/${encodeURIComponent(id)}`, { method: "DELETE" }),
    },
    wallpapers: {
      list: () => request("/v1/xijian/desktop/wallpapers"),
      create: (body) => request("/v1/xijian/desktop/wallpapers", { method: "POST", body: jsonBody(body) }),
      activate: (id) => request(`/v1/xijian/desktop/wallpapers/${encodeURIComponent(id)}/activate`, { method: "POST", body: "{}" }),
      deactivate: (id) => request(`/v1/xijian/desktop/wallpapers/${encodeURIComponent(id)}/deactivate`, { method: "POST", body: "{}" }),
      remove: (id) => request(`/v1/xijian/desktop/wallpapers/${encodeURIComponent(id)}`, { method: "DELETE" }),
    },
  },
  aiModels: {
    list: () => request("/v1/xijian/models"),
    create: (body) => request("/v1/xijian/models", { method: "POST", body: jsonBody(body) }),
    remove: (id) => request(`/v1/xijian/models/${id}`, { method: "DELETE" }),
  },
  characters: () => request("/v1/xijian/characters?limit=100"),
  character: (id) => request(`/v1/xijian/characters/${encodeURIComponent(id)}`),
  voiceCalls: {
    create: (characterId, body = {}) =>
      request("/v1/xijian/voice-calls", {
        method: "POST",
        body: JSON.stringify({ character_id: characterId, ...body }),
      }),
    accept: (id) =>
      request(`/v1/xijian/voice-calls/${encodeURIComponent(id)}/accept`, {
        method: "POST",
      }),
    end: (id) =>
      request(`/v1/xijian/voice-calls/${encodeURIComponent(id)}/end`, {
        method: "POST",
      }),
    reject: (id) =>
      request(`/v1/xijian/voice-calls/${encodeURIComponent(id)}/reject`, {
        method: "POST",
      }),
    speech: (id, body) =>
      request(`/v1/xijian/voice-calls/${encodeURIComponent(id)}/speech`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    events: (id, limit = 100) =>
      request(`/v1/xijian/voice-calls/${encodeURIComponent(id)}/events?limit=${limit}`),
  },
  createSession: (title, extra = {}) =>
    request("/v1/xijian/sessions", {
      method: "POST",
      body: JSON.stringify({ title, ...extra }),
    }),
  appendMessage: (sessionID, role, content, xijian = null, attachments = null) =>
    request(`/v1/xijian/sessions/${encodeURIComponent(sessionID)}/messages`, {
      method: "POST",
      body: JSON.stringify({
        role,
        content,
        ...(xijian ? { xijian } : {}),
        ...(attachments?.length ? { attachments } : {}),
      }),
    }),
  // 会话列表：query 支持 character_id / world_id / limit / order / after / before。
  listSessions: (query = {}) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === "") continue;
      params.set(key, String(value));
    }
    const suffix = params.toString() ? `?${params.toString()}` : "";
    return request(`/v1/xijian/sessions${suffix}`);
  },
  getSession: (sessionID) => request(`/v1/xijian/sessions/${encodeURIComponent(sessionID)}`),
  patchSession: (sessionID, patch) =>
    request(`/v1/xijian/sessions/${encodeURIComponent(sessionID)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteMessage: (sessionID, messageID) =>
    request(
      `/v1/xijian/sessions/${encodeURIComponent(sessionID)}/messages/${encodeURIComponent(messageID)}`,
      { method: "DELETE" }
    ),
  exportSession: (sessionID) =>
    requestText(`/v1/xijian/sessions/${encodeURIComponent(sessionID)}/export`),
  importSessions: (sessions) =>
    request("/v1/xijian/sessions/import", {
      method: "POST",
      body: JSON.stringify({ sessions }),
    }),
  worlds: () => request("/v1/xijian/worlds?limit=100"),
  world: (id) => request(`/v1/xijian/worlds/${encodeURIComponent(id)}`),
  worldState: (id) => request(`/v1/xijian/worlds/${encodeURIComponent(id)}/state`),
  switchWorld: (id) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(id)}/switch`, { method: "POST", body: "{}" }),
  createWorld: (name) =>
    request("/v1/xijian/worlds", { method: "POST", body: JSON.stringify({ name }) }),
  deleteWorld: (id) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // 世界详情：地点 / 交通 / 互动 / 事件 / 剧情。路径与 Core 路由表一一对应。
  worldComputeSummary: (id) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(id)}/compute/summary`),
  worldNpcs: (id) => request(`/v1/xijian/worlds/${encodeURIComponent(id)}/npcs`),
  setNpcTier: (npcID, tier) =>
    request(`/v1/xijian/npcs/${encodeURIComponent(npcID)}/tier`, {
      method: "PUT",
      body: JSON.stringify({ activity_tier: tier }),
    }),

  worldPoiTree: (worldID) =>
    request(`/v1/xijian/scenes/pois/tree?world_id=${encodeURIComponent(worldID)}`),
  createPoi: (body) =>
    request("/v1/xijian/scenes/pois", { method: "POST", body: JSON.stringify(body) }),
  deletePoi: (id) =>
    request(`/v1/xijian/scenes/pois/${encodeURIComponent(id)}`, { method: "DELETE" }),

  travelModes: (worldID) =>
    request(`/v1/xijian/scenes/travel-modes?world_id=${encodeURIComponent(worldID)}&limit=100`),
  createTravelMode: (body) =>
    request("/v1/xijian/scenes/travel-modes", { method: "POST", body: JSON.stringify(body) }),
  deleteTravelMode: (id) =>
    request(`/v1/xijian/scenes/travel-modes/${encodeURIComponent(id)}`, { method: "DELETE" }),

  sceneInteractions: (worldID) =>
    request(`/v1/xijian/scenes/interactions?world_id=${encodeURIComponent(worldID)}&limit=100`),
  createSceneInteraction: (body) =>
    request("/v1/xijian/scenes/interactions", { method: "POST", body: JSON.stringify(body) }),
  deleteSceneInteraction: (id) =>
    request(`/v1/xijian/scenes/interactions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  triggerSceneInteraction: (id, body = {}) =>
    request(`/v1/xijian/scenes/interactions/${encodeURIComponent(id)}/trigger`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  worldEvents: (worldID) =>
    request(`/v1/xijian/events?world_id=${encodeURIComponent(worldID)}&limit=100`),
  updateEvent: (id, patch) =>
    request(`/v1/xijian/events/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteEvent: (id) =>
    request(`/v1/xijian/events/${encodeURIComponent(id)}`, { method: "DELETE" }),
  eventInstances: (worldID) =>
    request(`/v1/xijian/events/instances?world_id=${encodeURIComponent(worldID)}&limit=50`),
  resolveEventInstance: (id) =>
    request(`/v1/xijian/events/instances/${encodeURIComponent(id)}/resolve`, {
      method: "POST",
      body: "{}",
    }),
  eventCategories: (worldID) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(worldID)}/event-categories`),
  setEventCategory: (worldID, category, disabled) =>
    request(
      `/v1/xijian/worlds/${encodeURIComponent(worldID)}/event-categories/${encodeURIComponent(category)}`,
      { method: "PUT", body: JSON.stringify({ disabled: Boolean(disabled) }) },
    ),

  plotRuntimes: (worldID) =>
    request(`/v1/xijian/plots/runtime?world_id=${encodeURIComponent(worldID)}&limit=50`),
  plotRuntimeNodes: (runtimeID) =>
    request(`/v1/xijian/plots/runtime/${encodeURIComponent(runtimeID)}/nodes`),
  plotRuntimeEdges: (runtimeID, nodeID) => {
    const suffix = nodeID ? `?node_id=${encodeURIComponent(nodeID)}` : "";
    return request(`/v1/xijian/plots/runtime/${encodeURIComponent(runtimeID)}/edges${suffix}`);
  },
  advancePlotRuntime: (runtimeID, chooseEdgeID = null) =>
    request(`/v1/xijian/plots/runtime/${encodeURIComponent(runtimeID)}/advance`, {
      method: "POST",
      body: JSON.stringify(chooseEdgeID ? { choose_edge_id: chooseEdgeID } : {}),
    }),
  pausePlotRuntime: (runtimeID) =>
    request(`/v1/xijian/plots/runtime/${encodeURIComponent(runtimeID)}/pause`, {
      method: "POST",
      body: "{}",
    }),
  resumePlotRuntime: (runtimeID) =>
    request(`/v1/xijian/plots/runtime/${encodeURIComponent(runtimeID)}/resume`, {
      method: "POST",
      body: "{}",
    }),

  memoryEntries: (query = {}) => {
    const params = new URLSearchParams({ limit: "100", ...query });
    return request(`/v1/xijian/memory/entries?${params}`);
  },
  memoryEntry: (id) => request(`/v1/xijian/memory/entries/${encodeURIComponent(id)}`),
  updateMemory: (id, patch) =>
    request(`/v1/xijian/memory/entries/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteMemory: (id) =>
    request(`/v1/xijian/memory/entries/${encodeURIComponent(id)}`, { method: "DELETE" }),
  memoryConfig: (characterID) =>
    request(`/v1/xijian/memory/config/${encodeURIComponent(characterID)}`),
  saveMemoryConfig: (characterID, values) =>
    request(`/v1/xijian/memory/config/${encodeURIComponent(characterID)}`, {
      method: "PUT",
      body: JSON.stringify(values ?? {}),
    }),
  // 引用记录（设计 §3.6）。Core 还没有这个路由时返回 404，界面按「未落地」提示。
  memoryCitations: (query = {}) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === "") continue;
      params.set(key, String(value));
    }
    const suffix = params.toString() ? `?${params.toString()}` : "";
    return request(`/v1/xijian/memory/citations${suffix}`);
  },

  initiatedActions: (query = {}) => {
    const params = new URLSearchParams({ limit: "100", ...query });
    return request(`/v1/xijian/initiated-actions?${params}`);
  },
  respondInitiated: (id, response) =>
    request(`/v1/xijian/initiated-actions/${encodeURIComponent(id)}/respond`, {
      method: "POST",
      body: JSON.stringify({ user_response: response }),
    }),
  scanInitiated: () =>
    request("/v1/xijian/initiated-actions/scan", { method: "POST", body: "{}" }),

  packs: () => request("/v1/xijian/packs"),
  uninstallPack: (id) =>
    request(`/v1/xijian/packs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  installPackPath: (path) =>
    request("/v1/xijian/packs/install", { method: "POST", body: JSON.stringify({ path }) }),
  rescanPacks: () => request("/v1/xijian/packs/rescan", { method: "POST", body: "{}" }),

  createCharacter: (payload) =>
    request("/v1/xijian/characters", { method: "POST", body: JSON.stringify(payload) }),
  updateCharacter: (id, patch) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteCharacter: (id) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // 3D 舞台：模型 / 动作 / 行为触发 / 世界环境。
  // selectCharacterMotion 对应 POST /motions/select；旧 Core 没有该路由时
  // 返回 404，舞台会退回本地 selectMotion 规则。
  characterModels: (id) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/models`),
  characterMotions: (id) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/motions`),
  selectCharacterMotion: (id, body = {}) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/motions/select`, {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),
  characterBehavior: (id) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/state/behavior`),
  worldEnvironment: (id) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(id)}/environment`),
  patchWorldEnvironment: (id, body) =>
    request(`/v1/xijian/worlds/${encodeURIComponent(id)}/environment`, {
      method: "PATCH",
      body: JSON.stringify(body ?? {}),
    }),

  // 说话方式：对话风格参考（设计 §5.4）。Core 没有这些路由时返回 404。
  characterDialogueStyle: (id) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style`),
  saveDialogueStyle: (id, body) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style`, {
      method: "PUT",
      body: JSON.stringify(body ?? {}),
    }),
  addDialogueSample: (id, body) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style/samples`, {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),
  patchDialogueSample: (id, sampleID, body) =>
    request(
      `/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style/samples/${encodeURIComponent(sampleID)}`,
      { method: "PATCH", body: JSON.stringify(body ?? {}) },
    ),
  deleteDialogueSample: (id, sampleID) =>
    request(
      `/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style/samples/${encodeURIComponent(sampleID)}`,
      { method: "DELETE" },
    ),
  generateDialogueSamples: (id, body = {}) =>
    request(`/v1/xijian/characters/${encodeURIComponent(id)}/dialogue-style/generate`, {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    }),

  abort: (requestID) =>
    request("/v1/chat/abort", {
      method: "POST",
      body: JSON.stringify({ request_id: requestID }),
    }),
};

/**
 * 语音合成：/v1/audio/speech 返回音频二进制，不是 JSON，所以单独走 fetch。
 * 失败时抛出与 request 相同形状的错误信息。
 */
export async function speechAudio({ input, voice = "default", responseFormat = "mp3" }) {
  const response = await fetch("/v1/audio/speech", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ input, voice, response_format: responseFormat }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.blob();
}

/**
 * 流式对话。逐块把增量文本交给 onDelta；返回完整文本。
 * 中止通过 AbortController 触发，随后调用方应调用 api.abort。
 */
function attachmentURL(attachment) {
  if (attachment?.url) return attachment.url;
  if (attachment?.id) return `/v1/files/${encodeURIComponent(attachment.id)}/content`;
  return "";
}

/** 把消息正文与附件拼成 OAI content：有图片就发多模态片段。 */
function chatContent(content, attachments) {
  const list = Array.isArray(attachments) ? attachments.filter(Boolean) : [];
  if (list.length === 0) return content ?? "";
  let text = String(content ?? "").trim();
  const images = [];
  for (const attachment of list) {
    const name = attachment.filename || attachment.name || "附件";
    if (attachment.text_excerpt) {
      text += `\n\n[附件 ${name} 的文本]\n${attachment.text_excerpt}`;
      continue;
    }
    const contentType = String(attachment.content_type || attachment.mime || "");
    if (contentType.startsWith("image/")) {
      const url = attachmentURL(attachment);
      if (url) {
        const absolute = typeof location !== "undefined" ? new URL(url, location.origin).href : url;
        images.push(absolute);
      }
      continue;
    }
    text += `\n[附件：${name}]`;
  }
  if (images.length === 0) return text || "（附件）";
  const parts = [{ type: "text", text: text || "看看这个。" }];
  for (const url of images) parts.push({ type: "image_url", image_url: { url } });
  return parts;
}

export async function streamChat({ model, messages, characterID, signal, onDelta }) {
  const requestID = crypto.randomUUID();
  const body = {
    model,
    messages: messages.map(({ role, content, attachments }) => ({
      role,
      content: chatContent(content, attachments),
    })),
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
