// 隙间舞台页 — 运行在 Hermes 桌面插件 SandboxedFrame 里的独立页面
//
// 页面处于 opaque origin，读不到宿主存储与 cookie；启动时用 URL hash 里的
// 一次性票据向 Core 换短时只读 token，再用 Bearer 拉角色 / 环境并连 WebSocket。
// 对话字幕与说话状态由插件页通过 postMessage 推过来。

import {
  mountCallScene,
  pickCallModel,
  resolveModelURL,
} from "./stage/call-stage.js";

const CORE_ORIGIN = new URL(location.href).origin;

const root = document.getElementById("stage");
const mount = document.getElementById("stage-mount");
const dot = document.getElementById("stage-dot");
const characterNode = document.getElementById("stage-character");
const worldNode = document.getElementById("stage-world");
const statusNode = document.getElementById("stage-status");
const errorNode = document.getElementById("stage-error");
const captionNode = document.getElementById("stage-caption");
const captionSpeaker = document.getElementById("stage-caption-speaker");
const captionText = document.getElementById("stage-caption-text");

const SEASON_LABELS = { spring: "春", summer: "夏", autumn: "秋", winter: "冬" };
const WEATHER_LABELS = {
  clear: "晴",
  cloudy: "多云",
  overcast: "阴",
  rain: "雨",
  storm: "暴雨",
  snow: "雪",
  fog: "雾",
  windy: "大风",
};

let token = "";
let character = null;
let worldId = "";
let worldName = "";
let environment = null;
let scene = null;
let socket = null;
let socketRetry = null;
let disposed = false;
let closing = false;

function post(payload) {
  try {
    window.parent.postMessage(payload, "*");
  } catch {
    /* parent 不可用时静默 */
  }
}

function setState(state) {
  root.dataset.state = state;
}

function setStatus(text) {
  statusNode.textContent = text;
}

function showError(text) {
  errorNode.hidden = false;
  errorNode.textContent = text;
  setState("error");
}

function formatClock(value) {
  let minutes = 12 * 60;
  if (typeof value === "number" && Number.isFinite(value)) {
    minutes = Math.round(value);
  } else if (typeof value === "string" && value.trim()) {
    const match = value.trim().match(/^(\d{1,2}):(\d{2})/);
    if (match) {
      minutes = Math.max(0, Math.min(23, Number(match[1]))) * 60 + Math.min(59, Number(match[2]));
    } else {
      const numeric = Number(value);
      if (Number.isFinite(numeric)) minutes = Math.round(numeric);
    }
  }
  const normalized = ((minutes % 1440) + 1440) % 1440;
  const hours = String(Math.floor(normalized / 60)).padStart(2, "0");
  const mins = String(normalized % 60).padStart(2, "0");
  return `${hours}:${mins}`;
}

function environmentLabel(env) {
  if (!env) return "";
  const parts = [];
  if (env.day) parts.push(`第 ${env.day} 天`);
  if (env.season) parts.push(SEASON_LABELS[env.season] || env.season);
  parts.push(formatClock(env.time_of_day));
  const weather = WEATHER_LABELS[env.weather] || env.weather;
  if (weather) parts.push(weather);
  if (env.paused) parts.push("已暂停");
  return parts.join(" · ");
}

function renderWorldLabel() {
  const label = environmentLabel(environment);
  const prefix = worldName ? `${worldName} · ` : "";
  if (!label && !worldName) {
    worldNode.hidden = true;
    return;
  }
  worldNode.hidden = false;
  worldNode.textContent = `${prefix}${label}`;
}

function applyEnvironment(env) {
  environment = env && typeof env === "object" ? env : null;
  renderWorldLabel();
  if (scene?.setEnvironment) scene.setEnvironment(environment || {});
  post({ type: "xijian:stage-environment", world_id: worldId, environment });
}

function setCaption(text, speaking) {
  const value = String(text || "").trim();
  if (!value) {
    captionNode.hidden = true;
    captionText.textContent = "";
    return;
  }
  captionNode.hidden = false;
  captionSpeaker.textContent = character?.display_name || character?.name || "角色";
  captionText.textContent = value;
  captionNode.style.opacity = speaking ? "1" : "0.94";
}

function parseHash() {
  const hash = new URLSearchParams(location.hash.replace(/^#/, ""));
  return {
    ticket: hash.get("ticket") || "",
    characterId: hash.get("character") || "",
    worldId: hash.get("world") || "",
  };
}

async function coreJSON(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(`${CORE_ORIGIN}${path}`, {
    method: options.method || "GET",
    headers,
    body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
  });
  if (!response.ok) {
    let detail = "";
    try {
      detail = await response.text();
    } catch {
      /* 忽略错误正文读取失败 */
    }
    throw new Error(`HTTP ${response.status}${detail ? `：${detail.slice(0, 240)}` : ""}`);
  }
  if (response.status === 204) return null;
  return response.json();
}

async function exchangeTicket(ticket) {
  const response = await fetch(`${CORE_ORIGIN}/v1/xijian/plugin/stage-ticket/exchange`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticket }),
  });
  if (!response.ok) {
    throw new Error(response.status === 401 ? "舞台票据无效或已过期" : `票据兑换失败（HTTP ${response.status}）`);
  }
  const data = await response.json();
  if (!data?.token) throw new Error("Core 没有返回舞台令牌");
  return data.token;
}

function connectSocket() {
  if (!token || disposed) return;
  try {
    const scheme = CORE_ORIGIN.startsWith("https:") ? "wss:" : "ws:";
    const host = new URL(CORE_ORIGIN).host;
    socket = new WebSocket(`${scheme}//${host}/v1/ws`, ["xijian.v1", `bearer-${token}`]);
  } catch (error) {
    scheduleSocketRetry();
    return;
  }
  socket.onopen = () => {
    setState("live");
    if (statusNode.textContent && statusNode.textContent.includes("重连")) setStatus("");
  };
  socket.onmessage = (event) => {
    let message = null;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!message || typeof message !== "object") return;
    if (message.type === "auth.failed") {
      showError("舞台连接认证失败：票据可能已过期，点「刷新舞台」重试。");
      return;
    }
    if (message.type === "auth.ok") {
      setState("live");
      return;
    }
    const data = message.data || {};
    if (message.type === "world.environment.changed") {
      const target = data.world_id || data.worldId || "";
      if (!target || target === worldId) {
        const patch = { ...(data.environment || data) };
        delete patch.world_id;
        delete patch.worldId;
        applyEnvironment({ ...(environment || {}), ...patch });
      }
      return;
    }
    if (message.type === "character.proactive_message" || message.type === "message.proactive") {
      const text = data.text || data.message || "";
      if (text) setCaption(text, true);
      return;
    }
  };
  socket.onclose = () => {
    socket = null;
    if (closing || disposed) return;
    setState("ready");
    setStatus("实时连接已断开，正在重连…");
    scheduleSocketRetry();
  };
  socket.onerror = () => {
    try {
      socket?.close();
    } catch {
      /* 忽略 */
    }
  };
}

function scheduleSocketRetry() {
  if (closing || disposed || socketRetry) return;
  socketRetry = window.setTimeout(() => {
    socketRetry = null;
    connectSocket();
  }, 2500);
}

async function boot() {
  const { ticket, characterId, worldId: requestedWorld } = parseHash();
  if (!ticket || !characterId || !requestedWorld) {
    showError("舞台缺少启动票据或绑定信息。\n请从隙间插件页重新打开。");
    post({ type: "xijian:stage-error", message: "missing launch parameters" });
    return;
  }
  worldId = requestedWorld;
  setStatus("正在连接隙间…");
  try {
    token = await exchangeTicket(ticket);
  } catch (error) {
    showError(String(error?.message || error));
    post({ type: "xijian:stage-error", message: String(error?.message || error) });
    return;
  }

  try {
    character = await coreJSON(`/v1/xijian/characters/${encodeURIComponent(characterId)}`);
  } catch (error) {
    showError(`读取角色失败：${String(error?.message || error)}`);
    post({ type: "xijian:stage-error", message: String(error?.message || error) });
    return;
  }
  const name = character?.display_name || character?.name || "角色";
  characterNode.textContent = name;
  document.title = `隙间 · ${name}`;

  try {
    const world = await coreJSON(`/v1/xijian/worlds/${encodeURIComponent(worldId)}`);
    worldName = world?.name || "";
  } catch {
    worldName = "";
  }
  try {
    applyEnvironment(await coreJSON(`/v1/xijian/worlds/${encodeURIComponent(worldId)}/environment`));
  } catch {
    applyEnvironment(null);
  }

  let modelUrl = "";
  try {
    const models = await coreJSON(`/v1/xijian/characters/${encodeURIComponent(characterId)}/models`);
    modelUrl = resolveModelURL(pickCallModel(models?.data ?? models));
  } catch {
    modelUrl = "";
  }

  setStatus("正在布置房间…");
  try {
    scene = await mountCallScene(mount, { character, modelUrl });
    if (disposed) {
      scene.dispose();
      return;
    }
    scene.setListening(false);
    if (scene.setEnvironment) scene.setEnvironment(environment || {});
    setState("ready");
    setStatus("");
    const modelError = scene.modelError || "";
    post({
      type: "xijian:stage-ready",
      character: { id: character.id || characterId, name },
      world: { id: worldId, name: worldName },
      environment,
      model_error: modelError,
    });
    connectSocket();
  } catch (error) {
    showError(`3D 房间加载失败：${String(error?.message || error)}`);
    post({ type: "xijian:stage-error", message: String(error?.message || error) });
  }
}

window.addEventListener("message", (event) => {
  if (event.source !== window.parent) return;
  const message = event.data;
  if (!message || typeof message !== "object") return;
  if (message.type === "xijian:say") {
    setCaption(message.text || "", Boolean(message.speaking));
    if (scene?.setSpeaking) scene.setSpeaking(Boolean(message.speaking));
    if (scene?.setListening) scene.setListening(false);
  } else if (message.type === "xijian:speak-end") {
    if (scene?.setSpeaking) scene.setSpeaking(false);
    captionNode.style.opacity = "0.94";
  } else if (message.type === "xijian:listening") {
    const active = Boolean(message.active);
    if (scene?.setListening) scene.setListening(active);
  } else if (message.type === "xijian:environment") {
    applyEnvironment(message.environment || null);
  } else if (message.type === "xijian:refresh-environment") {
    if (!token || !worldId) return;
    coreJSON(`/v1/xijian/worlds/${encodeURIComponent(worldId)}/environment`)
      .then(applyEnvironment)
      .catch(() => {});
  }
});

window.addEventListener("pagehide", () => {
  closing = true;
  disposed = true;
  if (socketRetry) window.clearTimeout(socketRetry);
  try {
    socket?.close();
  } catch {
    /* 忽略 */
  }
  if (scene?.dispose) scene.dispose();
  scene = null;
});

boot();
