// 隙间 WebUI — 应用外壳
//
// 拆分之后这里只剩四件事：启动、全局 store、全局事件绑定、WS 分派。
//   core/     与业务无关的基础设施（store / dom / router / 格式化 / 错误）
//   views/    每个视图一个模块，导出 render(root, ctx)，需要顶部按钮的再导出 mount
//   components/ 跨视图复用（浮层）
//
// 会话数据以 Core 为主数据源，localStorage 只是离线兜底；这部分逻辑留在外壳里，
// 因为它是「应用级服务」，不属于任何单个视图。
// 无构建步骤，原生 ES 模块。

import { api, streamChat } from "./api.js";
import { connectRealtime, createDispatcher } from "./realtime.js";
import { initLanguage } from "./i18n.js";
import EN_DICTIONARY from "./locale.en.js";
import { createStore } from "./core/store.js";
import { createRouter, parseRoute } from "./core/router.js";
import { clear, el, toast } from "./core/dom.js";
import { confirmSheet, openForm } from "./components/sheet.js";
import { format } from "./core/format.js";
import { errorMessage, isAbort } from "./core/errors.js";
import { presetByID, presetOptions } from "./core/presets.js";
import * as chatView from "./views/chat.js";
import * as charactersView from "./views/characters.js";
import * as characterDetailView from "./views/character-detail.js";
import * as worldsView from "./views/worlds.js";
import * as worldDetailView from "./views/world-detail.js";
import * as memoryView from "./views/memory.js";
import * as inboxView from "./views/inbox.js";
import * as packsView from "./views/packs.js";
import * as desktopView from "./views/desktop.js";
import * as settingsView from "./views/settings.js";
import * as callView from "./views/call.js";
import { createStage } from "./stage/stage.js";

const $ = (selector) => document.querySelector(selector);

const STORE_CONVERSATIONS = "xijian.web.conversations";
const STORE_MIGRATED = "xijian.web.conversations.migrated";
const STORE_ACTIVE = "xijian.web.activeConversation";
// 服务端会话是主数据源，本地缓存只是离线兜底；一次取满一页（上限 100）。
const SESSION_PAGE_LIMIT = 100;

const VIEW_NAMES = ["chat", "worlds", "memory", "inbox", "packs", "characters", "desktop", "settings"];

// ---------------------------------------------------------------------------
// 全局 store
// ---------------------------------------------------------------------------

const store = createStore({
  view: "chat",
  characters: [],
  models: [],
  aiModels: [],
  backends: [],
  presets: [],
  conversations: [],
  activeConversationID: null,
  currentCharacterID: null,
  streaming: false,
  version: "",
  apiVersion: "",
  appSettings: {},
});

// 同一个引用：视图与外壳都读这一份，写入统一走 store.set / store.refresh。
const state = store.get();

// 3D 舞台：全局一个实例，chat 与角色形象页共用。没有 WebGL 时内部退化为立绘。
const stage = createStage({ api });

// 不属于界面状态的东西留在模块里。
let abortController = null;
let realtime = null;
// 待发送附件：上传成功后只留服务端返回的元数据。
let pendingAttachments = [];

// ---------------------------------------------------------------------------
// 会话：本地缓存 + 服务端同步
// ---------------------------------------------------------------------------

function loadConversations() {
  try {
    const raw = localStorage.getItem(STORE_CONVERSATIONS);
    state.conversations = raw ? JSON.parse(raw) : [];
  } catch {
    state.conversations = [];
  }
  state.activeConversationID = localStorage.getItem(STORE_ACTIVE);
}

function saveConversations() {
  localStorage.setItem(STORE_CONVERSATIONS, JSON.stringify(state.conversations.slice(-60)));
  if (state.activeConversationID) {
    localStorage.setItem(STORE_ACTIVE, state.activeConversationID);
  } else {
    localStorage.removeItem(STORE_ACTIVE);
  }
}

function activeConversation() {
  return state.conversations.find((item) => item.id === state.activeConversationID) ?? null;
}

function createConversation(characterID) {
  const character = characterByID(characterID);
  const conversation = {
    id: crypto.randomUUID(),
    characterID: characterID ?? null,
    title: character ? characterName(character) : "新对话",
    messages: [],
    updatedAt: Date.now(),
  };
  state.conversations.push(conversation);
  state.activeConversationID = conversation.id;
  saveConversations();
  store.refresh();
  return conversation;
}

function touchConversation(conversation) {
  conversation.updatedAt = Date.now();
  saveConversations();
  store.refresh();
}

/** 服务端记录 → 本地会话对象。本地字段是驼峰，服务端是下划线。 */
function serverSessionToConversation(record) {
  const messages = Array.isArray(record.messages) ? record.messages : [];
  return {
    id: record.id,
    characterID: record.character_id ?? null,
    worldID: record.world_id ?? null,
    title: record.title || "新对话",
    messages: messages.map((message) => ({
      role: message.role,
      content: message.content,
      ...(message.xijian ? { xijian: message.xijian } : {}),
      ...(Array.isArray(message.attachments) && message.attachments.length
        ? { attachments: message.attachments }
        : {}),
    })),
    // 服务端已有的消息都算已同步；syncedCount 之后的才是待上传的尾巴。
    syncedCount: messages.length,
    updatedAt: (record.updated_at ?? 0) * 1000,
    onServer: true,
  };
}

/** 把本地缓存里标记为未同步的尾巴接回服务端记录，避免刷新丢消息。 */
function mergeUnsyncedTail(conversation, cached) {
  if (!cached || !Array.isArray(cached.messages)) return conversation;
  const tail = cached.messages.filter((message) => message && message.unsynced);
  if (tail.length === 0) return conversation;
  conversation.messages.push(...tail.map((message) => ({ ...message, unsynced: true })));
  conversation.updatedAt = Math.max(conversation.updatedAt, cached.updatedAt ?? 0);
  return conversation;
}

/** 用服务端列表替换本地状态；缓存顺序保持「旧在前」，与 saveConversations 的截取一致。 */
function adoptServerSessions(records, cached) {
  const cacheByID = new Map((cached ?? []).map((conversation) => [conversation.id, conversation]));
  const serverIDs = new Set(records.map((record) => record.id));
  const conversations = records.map((record) =>
    mergeUnsyncedTail(serverSessionToConversation(record), cacheByID.get(record.id))
  );
  // 服务端还没有、本地却有内容的会话原样留在内存里：它们会在进入时补传，
  // 直接丢掉等于清空用户的旧对话。
  for (const conversation of cached ?? []) {
    if (!conversation || serverIDs.has(conversation.id)) continue;
    if (!Array.isArray(conversation.messages) || conversation.messages.length === 0) continue;
    conversations.push({ ...conversation, onServer: false, syncedCount: 0 });
  }
  state.conversations = conversations.sort((a, b) => a.updatedAt - b.updatedAt);
  const stored = localStorage.getItem(STORE_ACTIVE);
  state.activeConversationID = state.conversations.some((conversation) => conversation.id === stored)
    ? stored
    : state.conversations[state.conversations.length - 1]?.id ?? null;
  saveConversations();
  store.refresh();
  return state.conversations.length > 0;
}

/**
 * 服务端没有会话、本地有旧数据时导入一次。
 * 成功才把 STORE_CONVERSATIONS 改名到 STORE_MIGRATED；失败原样保留，下次启动再试。
 */
async function migrateLocalConversations() {
  if (localStorage.getItem(STORE_MIGRATED)) return false;
  const raw = localStorage.getItem(STORE_CONVERSATIONS);
  if (!raw) return false;
  let cached = [];
  try {
    cached = JSON.parse(raw);
  } catch {
    return false;
  }
  if (!Array.isArray(cached) || cached.length === 0) return false;
  const sessions = cached
    .filter(
      (conversation) =>
        conversation && Array.isArray(conversation.messages) && conversation.messages.length > 0
    )
    .map((conversation) => ({
      title: conversation.title || "新对话",
      character_id: conversation.characterID ?? null,
      world_id: conversation.worldID ?? null,
      messages: conversation.messages
        .filter((message) => message && typeof message.content === "string")
        .map((message) => ({
          role: message.role || "user",
          content: message.content,
          ...(message.xijian ? { xijian: message.xijian } : {}),
          ...(Array.isArray(message.attachments) && message.attachments.length
            ? { attachments: message.attachments }
            : {}),
        })),
    }))
    .filter((session) => session.messages.length > 0);
  if (sessions.length === 0) return false;
  await api.importSessions(sessions);
  localStorage.setItem(STORE_MIGRATED, raw);
  localStorage.removeItem(STORE_CONVERSATIONS);
  return true;
}

/** 启动时优先读服务端；服务端为空且本地有数据则先迁移一次再读。 */
async function loadRemoteConversations() {
  const cached = state.conversations;
  const page = await api.listSessions({ limit: SESSION_PAGE_LIMIT, order: "desc" });
  const records = Array.isArray(page?.data) ? page.data : [];
  if (records.length === 0 && (await migrateLocalConversations())) {
    const after = await api.listSessions({ limit: SESSION_PAGE_LIMIT, order: "desc" });
    return adoptServerSessions(Array.isArray(after?.data) ? after.data : [], []);
  }
  return adoptServerSessions(records, cached);
}

/** 本地新建的会话在第一次上传时补建服务端记录，并把 id 换成服务端 id。 */
async function ensureServerSession(conversation) {
  if (conversation.onServer) return conversation.id;
  const record = await api.createSession(conversation.title || "新对话", {
    character_id: conversation.characterID ?? null,
    world_id: conversation.worldID ?? null,
  });
  if (!record?.id) throw new Error("服务端没有返回会话 id");
  const previousID = conversation.id;
  conversation.id = record.id;
  conversation.onServer = true;
  if (state.activeConversationID === previousID) {
    state.activeConversationID = record.id;
  }
  saveConversations();
  return record.id;
}

// 正在上传的会话 id；同一个会话的并发 flush 交给已在跑的那一次处理
// （循环里每次都重读 messages.length，后加的消息会被同一轮带上）。
const syncingConversations = new Set();

/**
 * 把 syncedCount 之后的消息逐条写到服务端。
 * 失败时把剩下的消息标成 unsynced（界面显示「未同步」），下一次进会话再重试。
 */
async function flushConversation(conversation) {
  if (syncingConversations.has(conversation.id)) return true;
  let index = Number.isInteger(conversation.syncedCount) ? conversation.syncedCount : 0;
  if (index >= conversation.messages.length) return true;
  // 本地新建的会话会在写第一条时换成服务端 id，锁按变更前的 id 记。
  const lockID = conversation.id;
  syncingConversations.add(lockID);
  try {
    const sessionID = await ensureServerSession(conversation);
    while (index < conversation.messages.length) {
      const message = conversation.messages[index];
      await api.appendMessage(
        sessionID,
        message.role,
        message.content,
        message.xijian ?? null,
        message.attachments ?? null,
      );
      message.unsynced = false;
      index += 1;
      conversation.syncedCount = index;
      saveConversations();
    }
    conversation.syncError = "";
    return true;
  } catch (error) {
    for (let cursor = index; cursor < conversation.messages.length; cursor += 1) {
      conversation.messages[cursor].unsynced = true;
    }
    conversation.syncedCount = index;
    conversation.syncError = error.message;
    saveConversations();
    return false;
  } finally {
    syncingConversations.delete(lockID);
  }
}

/** 进入会话时重试上传未同步的消息，重画一遍让「未同步」标记跟着消失或保留。 */
async function retryConversationSync(conversation) {
  if (!conversation) return;
  const synced = Number.isInteger(conversation.syncedCount) ? conversation.syncedCount : 0;
  if (synced >= conversation.messages.length) return;
  await flushConversation(conversation);
  renderChatThread();
}

// ---------------------------------------------------------------------------
// 数据整形
// ---------------------------------------------------------------------------

function characterName(character) {
  return character?.display_name || character?.displayName || character?.name || "未命名角色";
}

function characterDescription(character) {
  const text =
    character?.description ||
    character?.summary ||
    character?.persona_doc ||
    character?.persona ||
    character?.bio ||
    "";
  return String(text).replace(/\s+/g, " ").trim();
}

function characterAvatar(character) {
  return (
    character?.avatar_url ||
    character?.avatarUrl ||
    character?.portrait_url ||
    character?.portrait ||
    ""
  );
}

function characterByID(id) {
  return state.characters.find((item) => item.id === id) ?? null;
}

function defaultModelID() {
  const ready = state.models.find((item) => item.state === "ready" || item.loaded);
  return ready?.id || state.models[0]?.id || "";
}

// ---------------------------------------------------------------------------
// 视图注册与路由
// ---------------------------------------------------------------------------

const viewModules = {
  chat: chatView,
  characters: charactersView,
  worlds: worldsView,
  memory: memoryView,
  inbox: inboxView,
  packs: packsView,
  desktop: desktopView,
  settings: settingsView,
};

const ctx = {
  api,
  store,
  state,
  toast,
  openForm: (options) => openForm(options),
  confirmSheet: (options) => confirmSheet(options),
  format,
  errors: { message: errorMessage, isAbort },
  characterName,
  characterDescription,
  characterAvatar,
  characterByID,
  activeConversation,
  route: () => router.current(),
  navigate: (target) => router.navigate(target),
  refreshRoute,
  openChat,
  startCall,
  reloadCharacters,
  reloadModels,
  reloadAiModels,
  reloadBackends,
  reloadPresets,
  autoGrow,
  showOnboarding: () => showOnboarding(),
  stage,
};

function navigate(target) {
  return router.navigate(target);
}

let lastRouteKey = "";

function routeKey(route) {
  return [route.view, route.id ?? "", route.tab ?? "", JSON.stringify(route.query ?? {})].join("|");
}

/** 路由变化的唯一入口：切 section、画视图。 */
function applyRoute(route) {
  const key = routeKey(route);
  if (key === lastRouteKey) return;
  lastRouteKey = key;

  store.set({ view: route.view });
  for (const item of document.querySelectorAll(".nav-item")) {
    if (item.dataset.view === route.view) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  for (const name of VIEW_NAMES) {
    const section = $(`#view-${name}`);
    if (section) section.hidden = name !== route.view;
  }

  // 舞台只在对话与角色形象页可见，其余视图停 rAF。
  stage.setVisible(
    route.view === "chat"
      || (route.view === "characters" && Boolean(route.id) && (route.tab ?? "") === "assets"),
  );

  const section = $(`#view-${route.view}`);
  if (!section) return;

  if (route.view === "characters") {
    charactersView.render(section, ctx);
    const panel = section.querySelector("#characterDetail");
    if (!panel) return;
    if (route.id) characterDetailView.render(panel, ctx);
    else {
      panel.hidden = true;
      panel.textContent = "";
    }
    return;
  }
  if (route.view === "worlds") {
    const body = section.querySelector("#worldsBody");
    if (route.id) worldDetailView.render(body, ctx);
    else worldsView.render(body, ctx);
    return;
  }
  if (route.view === "memory") return void memoryView.render(section.querySelector("#memoryBody"), ctx);
  if (route.view === "inbox") return void inboxView.render(section.querySelector("#inboxBody"), ctx);
  if (route.view === "packs") return void packsView.render(section.querySelector("#packsBody"), ctx);
  if (route.view === "desktop") return void desktopView.render(section.querySelector("#desktopBody"), ctx);
  if (route.view === "settings") return void settingsView.render(section, ctx);
  chatView.render(section, ctx);
  syncChatStage();
}

/** 强制重画当前路由（数据变了但地址没变时用）。 */
function refreshRoute() {
  lastRouteKey = "";
  return applyRoute(router.current());
}

/** 把舞台接到对话视图的容器上，并显示当前角色。 */
function syncChatStage() {
  const section = $("#view-chat");
  if (!section) return;
  const holder = section.querySelector("#stage");
  const status = section.querySelector("#stageStatus");
  if (!holder) return;
  stage.mount(holder, { statusElement: status });
  stage.show(characterByID(state.currentCharacterID));
  stage.loadEnvironment();
}

const router = createRouter({ onChange: applyRoute });

// 数据变了就重画顶栏，不用每个调用点自己记得刷。
store.subscribe((value) => value.currentCharacterID, () => {
  renderChatTopbar();
  if (state.view === "chat") syncChatStage();
}, { label: "chat-character" });
store.subscribe((value) => value.characters, () => renderChatTopbar(), { label: "chat-characters" });

// ---------------------------------------------------------------------------
// 顶栏与消息流
// ---------------------------------------------------------------------------

function renderChatThread() {
  const section = $("#view-chat");
  if (section) chatView.renderThread(section, ctx);
}

function renderRecent() {
  const list = $("#recentList");
  if (!list) return;
  list.textContent = "";
  const ordered = [...state.conversations].sort((a, b) => b.updatedAt - a.updatedAt).slice(0, 12);
  for (const conversation of ordered) {
    const button = el("button", {
      class: "recent-item",
      text: conversation.title || "新对话",
      onClick: () => {
        state.activeConversationID = conversation.id;
        saveConversations();
        store.refresh();
        navigate({ view: "chat" });
        renderChatTopbar();
        renderChatThread();
        renderRecent();
        retryConversationSync(conversation);
      },
    });
    if (conversation.id === state.activeConversationID) button.setAttribute("aria-current", "true");
    list.append(button);
  }
}

function renderChatTopbar() {
  const select = $("#characterSelect");
  if (select) {
    select.textContent = "";
    select.append(el("option", { value: "", text: "选择一个角色" }));
    for (const character of state.characters) {
      select.append(el("option", { value: character.id, text: characterName(character) }));
    }
    select.value = state.currentCharacterID ?? "";
  }

  const modelSelect = $("#modelSelect");
  if (modelSelect) {
    modelSelect.textContent = "";
    for (const model of state.models) {
      modelSelect.append(el("option", { value: model.id, text: model.name || model.id }));
    }
    if (state.models.length === 0) {
      modelSelect.append(el("option", { value: "", text: "没有可用模型" }));
    } else {
      modelSelect.value = defaultModelID();
    }
  }

  const sub = $("#characterSub");
  if (sub) {
    const character = characterByID(state.currentCharacterID);
    sub.textContent = character ? characterDescription(character).slice(0, 40) : "";
  }
}

function setStatus(ok, text) {
  const dot = $("#statusDot");
  const label = $("#statusText");
  if (dot) dot.dataset.state = ok ? "ok" : "error";
  if (label) label.textContent = text;
}

function autoGrow() {
  const section = $("#view-chat");
  if (!section) return;
  chatView.autoGrowInput(section);
  chatView.setComposerState(section, {
    streaming: state.streaming,
    hasText: Boolean($("#input")?.value.trim()),
  });
}

function setStreaming(running) {
  store.set({ streaming: running });
  const section = $("#view-chat");
  if (section) {
    chatView.setComposerState(section, {
      streaming: running,
      hasText: Boolean($("#input")?.value.trim()),
    });
  }
}

// ---------------------------------------------------------------------------
// 交互
// ---------------------------------------------------------------------------

function openChat(characterID) {
  if (characterID) selectCharacter(characterID);
  navigate({ view: "chat" });
  $("#input")?.focus();
}

function selectCharacter(characterID) {
  state.currentCharacterID = characterID;
  const existing = [...state.conversations]
    .filter((conversation) => conversation.characterID === characterID)
    .sort((a, b) => b.updatedAt - a.updatedAt)[0];
  state.activeConversationID = existing ? existing.id : createConversation(characterID).id;
  saveConversations();
  store.refresh();
  renderChatTopbar();
  renderChatThread();
  renderRecent();
  syncChatStage();
  if (existing) retryConversationSync(existing);
}

function newConversation() {
  // 一个角色只有一个会话：已经有会话就切过去，不再新建。
  const existing = state.conversations.find(
    (conversation) => conversation.characterID === state.currentCharacterID,
  );
  if (existing) {
    state.activeConversationID = existing.id;
  } else {
    createConversation(state.currentCharacterID);
  }
  navigate({ view: "chat" });
  renderChatThread();
  renderRecent();
  $("#input")?.focus();
}

function renderComposerAttachments() {
  const box = $("#composerAttachments");
  if (!box) return;
  clear(box);
  box.hidden = pendingAttachments.length === 0;
  pendingAttachments.forEach((attachment, index) => {
    const name = attachment.filename || "附件";
    const chip = el(
      "span",
      { class: "composer-attachment" },
      el("span", { class: "composer-attachment-name", text: name }),
      el("button", {
        type: "button",
        class: "composer-attachment-remove",
        title: "移除",
        "aria-label": `移除 ${name}`,
        text: "×",
        onClick: () => {
          pendingAttachments.splice(index, 1);
          renderComposerAttachments();
        },
      }),
    );
    box.append(chip);
  });
}

async function uploadPendingFiles(fileList) {
  const files = Array.from(fileList || []);
  if (files.length === 0) return;
  for (const file of files) {
    try {
      const record = await api.uploadFile(file);
      pendingAttachments.push({
        id: record.id,
        filename: record.filename,
        content_type: record.content_type,
        size: record.bytes,
        ...(record.text_excerpt ? { text_excerpt: record.text_excerpt } : {}),
      });
    } catch (error) {
      toast(`上传 ${file.name} 失败：${errorMessage(error)}`, "error");
    }
  }
  renderComposerAttachments();
}

async function startCall(characterId) {
  const character = characterByID(characterId) ?? characterByID(state.currentCharacterID);
  if (!character) {
    toast("先选一个角色，再发起通话");
    return;
  }
  try {
    await callView.openCall(character, ctx);
  } catch (error) {
    toast(`通话没有打开：${errorMessage(error)}`, "error");
  }
}

async function send() {
  const input = $("#input");
  const section = $("#view-chat");
  if (!input || !section) return;
  const text = input.value.trim();
  const attachments = pendingAttachments.slice();
  if ((!text && attachments.length === 0) || state.streaming) return;

  const model = $("#modelSelect")?.value ?? "";
  if (!model) {
    chatView.showThreadError(
      section,
      "没有可用模型。先在设置里配置 AI 后端，或让 Core 加载一个本地模型。",
    );
    return;
  }

  if (!state.activeConversationID) createConversation(state.currentCharacterID);
  const conversation = activeConversation();
  if (!conversation) return;

  // 先落用户消息，再发请求；失败时消息仍在，可以重试。
  conversation.messages.push({
    role: "user",
    content: text,
    ...(attachments.length ? { attachments } : {}),
  });
  conversation.characterID = conversation.characterID ?? state.currentCharacterID;
  touchConversation(conversation);
  input.value = "";
  pendingAttachments = [];
  renderComposerAttachments();
  autoGrow();
  renderChatThread();
  renderRecent();

  const character = characterByID(conversation.characterID);
  const bubble = chatView.appendStreamingBubble(section, character, ctx);

  setStreaming(true);
  abortController = new AbortController();
  let shown = "";
  let streamError = "";

  try {
    await streamChat({
      model,
      messages: conversation.messages,
      characterID: conversation.characterID,
      signal: abortController.signal,
      onDelta: (delta) => {
        shown += delta;
        bubble.setText(shown);
      },
    });
    bubble.finish();
    if (!shown.trim()) {
      bubble.remove();
      streamError = "这次没有生成任何内容。";
    } else {
      conversation.messages.push({ role: "assistant", content: shown });
      touchConversation(conversation);
      bubble.setText(shown);
    }
  } catch (error) {
    bubble.remove();
    if (isAbort(error)) {
      // 用户主动停止：保留已经生成的那部分。
      if (shown.trim()) {
        conversation.messages.push({ role: "assistant", content: shown });
        touchConversation(conversation);
      }
    } else {
      streamError = `发送失败：${errorMessage(error)}`;
    }
  } finally {
    setStreaming(false);
    abortController = null;
    // 流式结束后一次性写服务端：用户消息与助手消息一起写，不按 delta 写。
    await flushConversation(conversation);
    renderChatThread();
    if (streamError) chatView.showThreadError(section, streamError);
    if (conversation.syncError) {
      chatView.showThreadError(section, `会话未同步：${conversation.syncError}。下次进入这个会话时会重试。`);
    }
    renderRecent();
  }
}

function stop() {
  if (abortController) abortController.abort();
}

// ---------------------------------------------------------------------------
// 加载器
// ---------------------------------------------------------------------------

async function loadModels() {
  try {
    const envelope = await api.models();
    state.models = Array.isArray(envelope?.data) ? envelope.data : Array.isArray(envelope) ? envelope : [];
  } catch {
    state.models = [];
  }
  store.refresh();
  return state.models;
}

async function loadAiModels() {
  try {
    const envelope = await api.aiModels.list();
    state.aiModels = Array.isArray(envelope?.data) ? envelope.data : [];
  } catch {
    state.aiModels = [];
  }
  store.refresh();
  return state.aiModels;
}

async function loadBackends() {
  try {
    const envelope = await api.backends.list();
    state.backends = Array.isArray(envelope?.data) ? envelope.data : [];
  } catch {
    state.backends = [];
  }
  store.refresh();
  return state.backends;
}

async function loadCharacters() {
  try {
    const envelope = await api.characters();
    state.characters = Array.isArray(envelope?.data) ? envelope.data : Array.isArray(envelope) ? envelope : [];
  } catch {
    state.characters = [];
  }
  store.refresh();
  return state.characters;
}

async function loadPresets() {
  if (state.presets.length) return state.presets;
  try {
    const payload = await api.backendPresets();
    state.presets = Array.isArray(payload?.data) ? payload.data : [];
  } catch {
    state.presets = [];
  }
  store.refresh();
  return state.presets;
}

async function reloadCharacters() {
  await loadCharacters();
  renderChatTopbar();
  const section = $("#view-characters");
  if (section) charactersView.render(section, ctx);
  return state.characters;
}

async function reloadModels() {
  await loadModels();
  renderChatTopbar();
  return state.models;
}

async function reloadAiModels() {
  return loadAiModels();
}

async function reloadBackends() {
  return loadBackends();
}

async function reloadPresets() {
  return loadPresets();
}

// ---------------------------------------------------------------------------
// 新人引导
// ---------------------------------------------------------------------------

const ONBOARDING_STEPS = ["welcome", "provider", "credential", "character", "done"];

function onboardingState() {
  return {
    step: 0,
    providerId: "custom",
    baseUrl: "",
    apiKey: "",
    modelIDs: [],
    status: "",
    error: "",
    backendSaved: false,
  };
}

let onboarding = onboardingState();

function onboardingStepID() {
  return ONBOARDING_STEPS[onboarding.step] ?? "welcome";
}

function showOnboarding() {
  onboarding = onboardingState();
  const overlay = $("#onboarding");
  if (!overlay) return;
  overlay.hidden = false;
  renderOnboardingStep();
}

function hideOnboarding() {
  const overlay = $("#onboarding");
  if (overlay) overlay.hidden = true;
}

async function completeOnboarding() {
  try {
    await api.settings.patch({ onboarding_completed: true });
    state.appSettings.onboarding_completed = true;
  } catch {
    // 记不住也不挡着用。
  }
  hideOnboarding();
}

function onboardingButton(label, onClick, kind = "button") {
  return el("button", { class: kind, type: "button", text: label, onClick });
}

function renderOnboardingStep() {
  const body = $("#onboardingBody");
  const title = $("#onboardingTitle");
  const sub = $("#onboardingSub");
  const next = $("#onboardingNext");
  const back = $("#onboardingBack");
  const skip = $("#onboardingSkip");
  if (!body) return;
  body.textContent = "";
  next.textContent = "下一步";
  back.disabled = onboarding.step === 0;
  skip.hidden = onboardingStepID() === "done";

  const step = onboardingStepID();

  if (step === "welcome") {
    title.textContent = "欢迎使用隙间";
    sub.textContent = "先把 AI 接上，再决定要不要聊聊。";
    const list = el("ul", { class: "onboarding-list" });
    for (const item of [
      "Core 常驻在这台电脑上，浏览器就是界面，数据不出本机。",
      "接一个 OpenAI 兼容的服务商，就能开始对话。",
      "角色、世界、记忆都存在本地，随时可以改。",
    ]) {
      list.append(el("li", { text: item }));
    }
    body.append(list);
    next.textContent = "开始";
  }

  if (step === "provider") {
    title.textContent = "选一个 AI 服务商";
    sub.textContent = "选好之后会自动填好 Base URL，之后还能改。";
    const select = el("select", { class: "text-input" });
    for (const option of presetOptions(state.presets)) {
      select.append(el("option", { value: option.value, text: option.label }));
    }
    select.value = onboarding.providerId;
    const note = el("p", { class: "field-note" });
    const hint = el("input", { class: "text-input", placeholder: "https://api.example.com/v1" });
    const sync = () => {
      const preset = presetByID(state.presets, select.value);
      onboarding.providerId = select.value;
      if (preset) {
        onboarding.baseUrl = preset.base_url;
        hint.value = preset.base_url;
        note.textContent = `模型名示例：${preset.model_hint}${preset.note ? ` · ${preset.note}` : ""}`;
      } else {
        onboarding.baseUrl = hint.value.trim();
        note.textContent = "自己填 Base URL 与模型名。";
      }
    };
    select.addEventListener("change", sync);
    hint.addEventListener("input", () => {
      onboarding.baseUrl = hint.value.trim();
    });
    body.append(select, hint, note);
    if (onboarding.providerId !== "custom" && !hint.value) hint.value = onboarding.baseUrl;
    sync();
  }

  if (step === "credential") {
    title.textContent = "填密钥，测一下连不连得上";
    sub.textContent = "密钥只发给你选的服务商，保存后存在系统钥匙串里。";
    const key = el("input", { class: "text-input", type: "password", placeholder: "API Key（本地服务可以不填）" });
    key.value = onboarding.apiKey;
    key.addEventListener("input", () => {
      onboarding.apiKey = key.value.trim();
    });
    const status = el("p", { class: "field-note", text: onboarding.status || "" });
    const test = onboardingButton("测试连接", async () => {
      status.textContent = "正在连接…";
      onboarding.error = "";
      try {
        const payload = await api.provider.models({
          base_url: onboarding.baseUrl,
          api_key: onboarding.apiKey,
          headers: presetByID(state.presets, onboarding.providerId)?.headers ?? {},
        });
        const models = Array.isArray(payload?.data) ? payload.data : [];
        onboarding.modelIDs = models.map((item) => item.id).filter(Boolean);
        onboarding.status = `连上了，这个服务有 ${onboarding.modelIDs.length} 个模型`;
      } catch (error) {
        onboarding.status = "";
        onboarding.error = `连不上：${errorMessage(error)}`;
        status.textContent = onboarding.error;
        return;
      }
      status.textContent = onboarding.status;
      next.disabled = false;
      next.textContent = "保存并继续";
    });
    body.append(key, status, test);
    if (onboarding.error) {
      body.append(el("p", { class: "field-note error-text", text: onboarding.error }));
    }
  }

  if (step === "character") {
    title.textContent = "创建第一个角色（可选）";
    sub.textContent = "角色是人设与说话方式，也可以之后再建。";
    const name = el("input", { class: "text-input", placeholder: "例如：林晚" });
    const persona = el("textarea", { class: "text-area", rows: 4, placeholder: "人设：性格、背景、说话习惯" });
    const create = onboardingButton("创建角色", async () => {
      if (!name.value.trim()) {
        next.disabled = false;
        return;
      }
      try {
        await api.createCharacter({
          display_name: name.value.trim(),
          persona_doc: persona.value.trim(),
        });
        onboarding.status = `角色「${name.value.trim()}」已创建`;
        await loadCharacters();
        renderChatTopbar();
      } catch (error) {
        onboarding.error = `创建失败：${errorMessage(error)}`;
      }
      renderOnboardingStep();
    });
    body.append(name, persona, create);
    if (onboarding.status) body.append(el("p", { class: "field-note", text: onboarding.status }));
  }

  if (step === "done") {
    title.textContent = "准备就绪";
    sub.textContent = "以后可以在设置里换服务商、改参数、看文档。";
    const list = el("ul", { class: "onboarding-list" });
    for (const item of [
      "设置 → AI 后端：添加或修改服务商与模型",
      "设置 → Core 参数：端口、上下文、功能开关都在那里",
      "设置 → 帮助：完整使用文档",
    ]) {
      list.append(el("li", { text: item }));
    }
    body.append(list);
    next.textContent = "开始使用";
  }
}

async function saveOnboardingBackend() {
  if (onboarding.backendSaved) return true;
  const preset = presetByID(state.presets, onboarding.providerId);
  const name = preset ? preset.name : "自定义后端";
  const baseUrl = onboarding.baseUrl.trim();
  if (!baseUrl) {
    onboarding.error = "先填一个 Base URL";
    renderOnboardingStep();
    return false;
  }
  try {
    const payload = {
      name,
      type: preset?.id === "openai" ? "openai" : "openai_compatible",
      base_url: baseUrl,
      is_default: state.backends.length === 0,
    };
    if (onboarding.apiKey) payload.api_key = onboarding.apiKey;
    if (preset?.headers && Object.keys(preset.headers).length) payload.headers = preset.headers;
    const backend = await api.backends.create(payload);
    onboarding.backendSaved = true;
    if (onboarding.modelIDs.length) {
      await api.aiModels
        .create({
          name: onboarding.modelIDs[0],
          backend_id: backend.id,
          filename: onboarding.modelIDs[0],
        })
        .catch(() => {});
    }
    await loadBackends();
    await loadAiModels();
    await loadModels();
    renderChatTopbar();
    return true;
  } catch (error) {
    onboarding.error = `保存后端失败：${errorMessage(error)}`;
    renderOnboardingStep();
    return false;
  }
}

async function onboardingNext() {
  const step = onboardingStepID();
  if (step === "credential") {
    const saved = await saveOnboardingBackend();
    if (!saved) return;
  }
  if (step === "done") {
    await completeOnboarding();
    return;
  }
  onboarding.step = Math.min(onboarding.step + 1, ONBOARDING_STEPS.length - 1);
  renderOnboardingStep();
}

// ---------------------------------------------------------------------------
// 实时事件表
// ---------------------------------------------------------------------------

/**
 * WS 事件 → 界面动作。
 * 每个类型都必须有真实反应：能刷新的刷新，能提示的提示。
 * 后端还没开始发 world.* 的两个类型，键先按设计 §2.8 注册，收到就刷新世界页。
 */
const handlers = {
  "auth.ok": () => {
    setStatus(true, `已连接 · 端口 ${location.port || "—"}`);
  },

  "character.initiated_action": (data) => {
    const text = data.payload?.text || data.payload?.message || "想和你说话";
    const announce = () => {
      const character = characterByID(data.character_id);
      const name = character ? characterName(character) : "角色";
      toast(`${name}：${text}`);
    };
    // 事件可能来自一个还没进过列表的新角色，先补一次角色列表再显示名字。
    if (data.character_id && !characterByID(data.character_id)) {
      loadCharacters().then(() => {
        renderChatTopbar();
        announce();
      });
    } else {
      announce();
    }
    inboxView.refreshInboxBadge();
    if (state.view === "inbox") refreshRoute();
  },

  "character.initiated_response": () => {
    // 别处（桌面端 / DevKit）做了应答：角标与列表跟着变。
    inboxView.refreshInboxBadge();
    if (state.view === "inbox") refreshRoute();
  },

  "character.state.changed": (data) => {
    // 状态机换了行为绑定时，舞台按绑定的 motion 切动作。
    stage.refreshBehavior({ characterId: data?.character_id ?? null });
    if (state.view === "characters") refreshRoute();
  },

  "world.event.fired": () => {
    if (state.view === "worlds") refreshRoute();
  },

  "world.environment.changed": (data) => {
    stage.applyEnvironmentEvent(data);
    if (state.view === "worlds") refreshRoute();
  },

  "call.state_changed": (data) => {
    // WebUI 没有通话界面，但收件箱里有通话邀请可以接受 / 拒绝。
    inboxView.refreshInboxBadge();
    if (state.view === "inbox") refreshRoute();
    if (["ended", "failed", "declined"].includes(String(data.state ?? ""))) {
      const character = characterByID(data.character_id);
      toast(`${character ? characterName(character) : "角色"}的通话已结束`);
    }
  },

  "call.event": () => {
    inboxView.refreshInboxBadge();
    if (state.view === "inbox") refreshRoute();
  },

  "desktop_pet.*": () => {
    if (state.view === "desktop") refreshRoute();
  },

  "wallpaper.event": () => {
    if (state.view === "desktop") refreshRoute();
  },

  "overload.*": (data) => {
    const tier = data.tier ? `（${data.tier}）` : "";
    const action = data.action ? `，已执行 ${data.action}` : "";
    toast(`系统负载过高${tier}${action}`, "error");
    if (state.view === "settings") refreshRoute();
  },
};

const dispatchEvent = createDispatcher(handlers, {
  debug: (message) => console.debug(message),
});

function startRealtime() {
  if (realtime) return;
  realtime = connectRealtime({
    onState: (value) => {
      if (!value.connected) {
        const dot = $("#statusDot");
        if (dot) dot.dataset.state = "error";
      }
    },
    onEvent: (envelope) => dispatchEvent(envelope),
  });
}

// ---------------------------------------------------------------------------
// 全局事件绑定
// ---------------------------------------------------------------------------

function bindGlobals() {
  $("#nav")?.addEventListener("click", (event) => {
    const item = event.target.closest(".nav-item");
    if (!item?.dataset.view) return;
    // 点当前所在的分组：重新画一次（数据可能变了），不产生新的历史记录。
    if (router.current().view === item.dataset.view) refreshRoute();
    else navigate({ view: item.dataset.view });
  });

  $("#newChatButton")?.addEventListener("click", newConversation);

  $("#characterSelect")?.addEventListener("change", (event) => {
    const value = event.target.value || null;
    if (value) {
      selectCharacter(value);
    } else {
      state.currentCharacterID = null;
      saveConversations();
      store.refresh();
    }
  });

  $("#composer")?.addEventListener("submit", (event) => {
    event.preventDefault();
    send();
  });

  $("#input")?.addEventListener("input", autoGrow);

  $("#input")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!state.streaming) send();
    }
  });

  $("#stopButton")?.addEventListener("click", stop);

  $("#callButton")?.addEventListener("click", () => startCall(state.currentCharacterID));

  $("#attachButton")?.addEventListener("click", () => $("#attachInput")?.click());
  $("#attachInput")?.addEventListener("change", async (event) => {
    const input = event.currentTarget;
    await uploadPendingFiles(input.files);
    input.value = "";
  });

  $("#onboardingNext")?.addEventListener("click", onboardingNext);
  $("#onboardingBack")?.addEventListener("click", () => {
    onboarding.step = Math.max(0, onboarding.step - 1);
    renderOnboardingStep();
  });
  $("#onboardingSkip")?.addEventListener("click", completeOnboarding);

  // ⌘K / Ctrl+K 聚焦输入框
  window.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (state.view !== "chat") navigate({ view: "chat" });
      $("#input")?.focus();
    }
  });
}

function mountViews() {
  for (const [name, module] of Object.entries(viewModules)) {
    const section = $(`#view-${name}`);
    if (!section || typeof module.mount !== "function") continue;
    module.mount(section, ctx);
  }
}

// ---------------------------------------------------------------------------
// 启动
// ---------------------------------------------------------------------------

async function boot() {
  loadConversations();
  initLanguage(EN_DICTIONARY);
  bindGlobals();
  mountViews();

  try {
    const ping = await api.ping();
    store.set({ version: ping.version ?? "", apiVersion: ping.api_version ?? "" });
    setStatus(true, `已连接 · 端口 ${ping.port ?? location.port}`);
  } catch {
    setStatus(false, "Core 未连接");
    const section = $("#view-chat");
    if (section) {
      chatView.showThreadError(
        section,
        "连不上 Core。确认服务在运行：终端执行 xijian status；需要界面时执行 xijian web。",
      );
    }
  }

  await Promise.all([loadModels(), loadAiModels(), loadBackends(), loadCharacters(), loadPresets()]);
  try {
    // 服务端是会话的主数据源；读不到时沿用本地缓存（离线兜底），不打断启动。
    await loadRemoteConversations();
  } catch (error) {
    console.warn("读取服务端会话失败，沿用本地缓存：", error.message);
  }
  renderChatTopbar();

  const conversation = activeConversation();
  state.currentCharacterID = conversation?.characterID ?? state.characters[0]?.id ?? null;
  if (conversation?.characterID) state.currentCharacterID = conversation.characterID;
  if (!state.activeConversationID && state.currentCharacterID) {
    createConversation(state.currentCharacterID);
  }
  if (!state.activeConversationID && state.characters.length > 0) {
    state.currentCharacterID = state.characters[0].id;
    createConversation(state.currentCharacterID);
  }

  store.refresh();
  renderChatTopbar();
  renderRecent();

  try {
    state.appSettings = (await api.settings.get()) || {};
  } catch {
    state.appSettings = {};
  }

  // 地址栏里的 hash 就是当前视图；刷新后回到同一个位置。
  const initialRoute = parseRoute(location.hash);
  if (initialRoute.unknown) console.debug(`未知路由 "${initialRoute.unknown}"，已回到对话`);
  router.start();

  const forced = new URLSearchParams(location.search).get("onboarding") === "1";
  if (forced || !state.appSettings.onboarding_completed) showOnboarding();
  autoGrow();
  inboxView.refreshInboxBadge();
  startRealtime();
}

boot();
