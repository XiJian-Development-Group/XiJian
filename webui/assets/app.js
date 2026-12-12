// 隙间 WebUI — 应用外壳
// 无构建步骤，原生 ES 模块。状态尽量少，能算的都算出来。

import { api, streamChat } from "./api.js";
import { connectRealtime } from "./realtime.js";
import { renderMarkdown } from "./markdown.js";
import { initLanguage, setLanguage, getLanguage } from "./i18n.js";
import EN_DICTIONARY from "./locale.en.js";
import {
  confirmSheet,
  openForm,
  createMemoryDialog,
  createWorldDialog,
  installPackDialog,
  refreshInboxBadge,
  renderCharacterDetail,
  renderInbox,
  renderMemory,
  renderPacks,
  renderWorlds,
  setMemoryFilter,
  toast,
} from "./views.js";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

const STORE_CONVERSATIONS = "xijian.web.conversations";
const STORE_MIGRATED = "xijian.web.conversations.migrated";
const STORE_ACTIVE = "xijian.web.activeConversation";
// 服务端会话是主数据源，本地缓存只是离线兜底；一次取满一页（上限 100）。
const SESSION_PAGE_LIMIT = 100;

const state = {
  view: "chat",
  characters: [],
  models: [],
  aiModels: [],
  backends: [],
  pets: [],
  wallpapers: [],
  coreConfig: null,
  coreConfigFilter: "",
  coreGroup: null,
  coreDrafts: {},
  settingsCategory: "connection",
  presets: [],
  appSettings: {},
  apiVersion: "",
  currentCharacterID: null,
  conversations: [],
  activeConversationID: null,
  streaming: false,
  abortController: null,
  requestID: null,
};

// ---------------------------------------------------------------------------
// 存储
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
    title: character?.displayName || "新对话",
    messages: [],
    updatedAt: Date.now(),
  };
  state.conversations.push(conversation);
  state.activeConversationID = conversation.id;
  saveConversations();
  return conversation;
}

function touchConversation(conversation) {
  conversation.updatedAt = Date.now();
  saveConversations();
}

// ---------------------------------------------------------------------------
// 会话同步：Core 是主数据源，localStorage 只是离线兜底
// ---------------------------------------------------------------------------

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
      await api.appendMessage(sessionID, message.role, message.content, message.xijian ?? null);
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
  renderThread();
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

function backgroundURL(url) {
  return `url("${String(url).replace(/["\\\n]/g, "")}")`;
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
// 渲染：导航
// ---------------------------------------------------------------------------

function setView(view) {
  state.view = view;
  $$(".nav-item").forEach((item) => {
    const current = item.dataset.view === view;
    if (current) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
  for (const name of ["chat", "worlds", "memory", "inbox", "packs", "characters", "desktop", "settings"]) {
    const section = $(`#view-${name}`);
    if (section) section.hidden = name !== view;
  }
  switch (view) {
    case "characters":
      $("#characterDetail").hidden = true;
      renderCharacterGrid();
      break;
    case "worlds":
      renderWorlds($("#worldsBody"), ctx);
      break;
    case "memory":
      renderMemory($("#memoryBody"), ctx);
      break;
    case "inbox":
      renderInbox($("#inboxBody"), ctx);
      break;
    case "packs":
      renderPacks($("#packsBody"));
      break;
    case "desktop":
      renderDesktop();
      break;
    case "settings":
      renderSettings();
      break;
    default:
      renderThread();
  }
}

function renderRecent() {
  const list = $("#recentList");
  list.textContent = "";
  const ordered = [...state.conversations].sort((a, b) => b.updatedAt - a.updatedAt).slice(0, 12);
  for (const conversation of ordered) {
    const button = document.createElement("button");
    button.className = "recent-item";
    button.textContent = conversation.title || "新对话";
    if (conversation.id === state.activeConversationID) {
      button.setAttribute("aria-current", "true");
    }
    button.addEventListener("click", () => {
      state.activeConversationID = conversation.id;
      saveConversations();
      setView("chat");
      syncCharacterSelect();
      renderThread();
      renderRecent();
      retryConversationSync(conversation);
    });
    list.append(button);
  }
}

function syncCharacterSelect() {
  const select = $("#characterSelect");
  select.textContent = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "选择一个角色";
  select.append(placeholder);

  for (const character of state.characters) {
    const option = document.createElement("option");
    option.value = character.id;
    option.textContent = characterName(character);
    select.append(option);
  }
  select.value = state.currentCharacterID ?? "";

  const modelSelect = $("#modelSelect");
  modelSelect.textContent = "";
  for (const model of state.models) {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = model.name || model.id;
    modelSelect.append(option);
  }
  if (state.models.length === 0) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "没有可用模型";
    modelSelect.append(option);
  } else {
    modelSelect.value = defaultModelID();
  }

  const sub = $("#characterSub");
  const character = characterByID(state.currentCharacterID);
  sub.textContent = character ? characterDescription(character).slice(0, 40) : "";
}

// ---------------------------------------------------------------------------
// 渲染：消息
// ---------------------------------------------------------------------------

function messageNode(role, text, character) {
  const template = $("#messageTemplate");
  const node = template.content.firstElementChild.cloneNode(true);
  node.classList.add(role);
  const avatar = node.querySelector(".avatar");
  const body = node.querySelector(".bubble-text");
  body.innerHTML = renderMarkdown(text);

  if (role === "user") {
    avatar.textContent = "我";
    avatar.style.background = "var(--text-secondary)";
  } else {
    const portrait = character ? characterAvatar(character) : "";
    if (portrait) {
      avatar.textContent = "";
      avatar.style.backgroundImage = backgroundURL(portrait);
    } else {
      avatar.textContent = character ? characterName(character).slice(0, 1) : "隙";
    }
  }
  return node;
}

function renderThread() {
  const thread = $("#thread");
  const empty = $("#emptyChat");
  const conversation = activeConversation();
  const messages = conversation?.messages ?? [];

  thread.textContent = "";
  if (messages.length === 0) {
    empty.hidden = false;
    thread.hidden = true;
    renderStarters();
    return;
  }
  empty.hidden = true;
  thread.hidden = false;

  const character = characterByID(conversation.characterID);
  for (const message of messages) {
    const node = messageNode(message.role, message.content, character);
    if (message.unsynced) {
      // 写服务端失败的消息留个标记，下次进会话时重试上传。
      const badge = document.createElement("span");
      badge.textContent = "未同步";
      badge.style.display = "inline-block";
      badge.style.marginTop = "6px";
      badge.style.fontSize = "12px";
      badge.style.color = "var(--text-secondary)";
      node.querySelector(".bubble").append(badge);
    }
    thread.append(node);
  }
  thread.scrollTop = thread.scrollHeight;
}

function renderStarters() {
  const grid = $("#starterGrid");
  grid.textContent = "";
  const character = characterByID(state.currentCharacterID);
  const prompts = character
    ? [`${characterName(character)}，在吗？`, "今天过得怎么样？", "跟我说说你的事吧"]
    : ["你好，介绍一下自己", "今天过得怎么样？", "陪我聊一会儿"];
  for (const prompt of prompts) {
    const button = document.createElement("button");
    button.className = "starter";
    button.type = "button";
    button.textContent = prompt;
    button.addEventListener("click", () => {
      $("#input").value = prompt;
      $("#input").focus();
      autoGrow();
    });
    grid.append(button);
  }
}

// ---------------------------------------------------------------------------
// 渲染：角色与设置
// ---------------------------------------------------------------------------

function renderCharacterGrid() {
  const grid = $("#characterGrid");
  const empty = $("#charactersEmpty");
  grid.textContent = "";
  empty.hidden = state.characters.length > 0;

  for (const character of state.characters) {
    const card = document.createElement("button");
    card.className = "character-card";
    card.type = "button";

    const portrait = document.createElement("div");
    portrait.className = "portrait";
    const source = characterAvatar(character);
    if (source) {
      portrait.style.backgroundImage = backgroundURL(source);
    } else {
      portrait.textContent = characterName(character).slice(0, 1);
    }

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = characterName(character);

    const desc = document.createElement("div");
    desc.className = "desc";
    desc.textContent = characterDescription(character) || "没有简介";

    card.append(portrait, name, desc);
    card.addEventListener("click", () => {
      renderCharacterDetail($("#characterDetail"), character, ctx);
    });
    grid.append(card);
  }
}

const ctx = {
  state,
  api,
  characterName,
  characterByID,
  openChat: (characterID) => {
    if (characterID) selectCharacter(characterID);
    setView("chat");
    $("#input").focus();
  },
  reloadCharacters: async () => {
    await loadCharacters();
    syncCharacterSelect();
    renderCharacterGrid();
  },
};

async function renderDesktop() {
  const body = $("#desktopBody");
  body.textContent = "";
  await loadDesktop();

  body.append(groupTitle("桌宠"));
  if (state.pets.length === 0) {
    const empty = document.createElement("p");
    empty.className = "prose";
    empty.textContent = "还没有桌宠。选一个角色放到桌面，它会在屏幕角落待着，点一下打开隙间。";
    body.append(empty);
  }
  for (const pet of state.pets) {
    const character = characterByID(pet.character_id);
    const name = character ? characterName(character) : pet.character_id;
    const actions = pet.is_active
      ? [smallButton("收起", () => setPetActive(pet, false))]
      : [smallButton("显示", () => setPetActive(pet, true))];
    actions.push(smallButton("删除", () => removePet(pet), "text-button danger-text"));
    body.append(settingsRow(name, pet.is_active ? "在桌面上" : "未显示", actions));
  }

  body.append(groupTitle("壁纸"));
  if (state.wallpapers.length === 0) {
    const empty = document.createElement("p");
    empty.className = "prose";
    empty.textContent = "还没有壁纸。给壁纸填一张本机图片的完整路径，应用后桌面会换成它。";
    body.append(empty);
  }
  for (const wallpaper of state.wallpapers) {
    const character = characterByID(wallpaper.character_id);
    const name = character ? characterName(character) : wallpaper.character_id;
    const path = wallpaper.env_settings?.image_path ?? "未设置图片";
    const actions = wallpaper.is_active
      ? [smallButton("还原", () => setWallpaperActive(wallpaper, false))]
      : [smallButton("应用", () => setWallpaperActive(wallpaper, true))];
    actions.push(smallButton("删除", () => removeWallpaper(wallpaper), "text-button danger-text"));
    body.append(settingsRow(name, path, actions));
  }
}

async function setPetActive(pet, active) {
  try {
    const result = active
      ? await api.desktop.pets.activate(pet.id)
      : await api.desktop.pets.deactivate(pet.id);
    const desktop = result?.desktop ?? {};
    if (active && desktop.shown === false) {
      toast(
        desktop.reason === "headless"
          ? "Agent 在无界面模式下运行，桌宠不会显示"
          : "已激活，但 Agent 没有运行，桌面上暂时看不到",
        "error"
      );
    } else {
      toast(active ? "已放到桌面" : "已收起");
    }
    renderDesktop();
  } catch (error) {
    toast(`操作失败：${error.message}`, "error");
  }
}

async function setWallpaperActive(wallpaper, active) {
  try {
    const result = active
      ? await api.desktop.wallpapers.activate(wallpaper.id)
      : await api.desktop.wallpapers.deactivate(wallpaper.id);
    const desktop = result?.desktop ?? {};
    if (active && desktop.set === false) {
      toast(
        desktop.reason === "headless"
          ? "Agent 在无界面模式下运行，壁纸没有真的换"
          : "已激活，但 Agent 没有运行，壁纸没有真的换",
        "error"
      );
    } else {
      toast(active ? "壁纸已应用" : "壁纸已还原");
    }
    renderDesktop();
  } catch (error) {
    toast(`操作失败：${error.message}`, "error");
  }
}

async function removePet(pet) {
  const ok = await confirmSheet({ title: "删除桌宠", message: "把它从桌面移除？", confirmLabel: "删除" });
  if (!ok) return;
  try {
    await api.desktop.pets.remove(pet.id);
    renderDesktop();
    toast("已删除");
  } catch (error) {
    toast(`删除失败：${error.message}`, "error");
  }
}

async function removeWallpaper(wallpaper) {
  const ok = await confirmSheet({ title: "删除壁纸", message: "删除这条壁纸记录？", confirmLabel: "删除" });
  if (!ok) return;
  try {
    await api.desktop.wallpapers.remove(wallpaper.id);
    renderDesktop();
    toast("已删除");
  } catch (error) {
    toast(`删除失败：${error.message}`, "error");
  }
}

async function addPet() {
  if (state.characters.length === 0) {
    toast("先创建一个角色");
    return;
  }
  const values = await openForm({
    title: "添加桌宠",
    submitLabel: "添加",
    fields: [
      {
        name: "character_id",
        label: "角色",
        type: "select",
        value: state.currentCharacterID ?? state.characters[0].id,
        options: state.characters.map((item) => ({ value: item.id, label: characterName(item) })),
      },
    ],
  });
  if (!values) return;
  try {
    await api.desktop.pets.create({ character_id: values.character_id, is_active: false });
    renderDesktop();
    toast("已添加，点「显示」放到桌面");
  } catch (error) {
    toast(`添加失败：${error.message}`, "error");
  }
}

async function addWallpaper() {
  if (state.characters.length === 0) {
    toast("先创建一个角色");
    return;
  }
  const values = await openForm({
    title: "添加壁纸",
    submitLabel: "添加",
    fields: [
      {
        name: "character_id",
        label: "角色",
        type: "select",
        value: state.currentCharacterID ?? state.characters[0].id,
        options: state.characters.map((item) => ({ value: item.id, label: characterName(item) })),
      },
      {
        name: "image_path",
        label: "图片路径",
        placeholder: "/Users/你/Pictures/wallpaper.jpg",
      },
    ],
  });
  if (!values) return;
  try {
    await api.desktop.wallpapers.create({
      character_id: values.character_id,
      env_settings: { image_path: values.image_path },
      is_active: false,
    });
    renderDesktop();
    toast("已添加，点「应用」换壁纸");
  } catch (error) {
    toast(`添加失败：${error.message}`, "error");
  }
}

const SETTINGS_CATEGORIES = [
  { id: "connection", label: "连接与更新" },
  { id: "backends", label: "AI 后端" },
  { id: "models", label: "模型" },
  { id: "core", label: "Core 参数" },
  { id: "appearance", label: "外观与语言" },
  { id: "data", label: "数据与备份" },
  { id: "help", label: "帮助" },
];

async function renderSettings() {
  $("#settingsURL").textContent = location.origin;
  $("#settingsVersion").textContent = state.version ? `v${state.version}` : "—";
  const activeModel = $("#modelSelect").selectedOptions[0]?.textContent ?? "";
  $("#settingsModel").textContent = activeModel || "—";
  renderSettingsCategories();
  await loadCoreConfig();
  showSettingsCategory(state.settingsCategory);
}

function renderSettingsCategories() {
  const nav = $("#settingsCategories");
  nav.textContent = "";
  const select = $("#settingsCategorySelect");
  select.textContent = "";
  for (const category of SETTINGS_CATEGORIES) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "settings-category";
    button.textContent = category.label;
    button.dataset.category = category.id;
    button.setAttribute(
      "aria-current",
      category.id === state.settingsCategory ? "page" : "false",
    );
    button.addEventListener("click", () => showSettingsCategory(category.id));
    nav.append(button);

    const option = document.createElement("option");
    option.value = category.id;
    option.textContent = category.label;
    select.append(option);
  }
  select.value = state.settingsCategory;
}

async function showSettingsCategory(category) {
  if (!SETTINGS_CATEGORIES.some((item) => item.id === category)) return;
  state.settingsCategory = category;
  for (const button of document.querySelectorAll(".settings-category")) {
    button.setAttribute(
      "aria-current",
      button.dataset.category === category ? "page" : "false",
    );
  }
  const select = $("#settingsCategorySelect");
  if (select) select.value = category;
  for (const pane of document.querySelectorAll(".settings-pane")) {
    pane.hidden = pane.dataset.pane !== category;
  }
  if (category === "backends") renderBackendSettings();
  if (category === "models") renderModelSettings();
  if (category === "core") {
    await loadCoreConfig();
    renderCoreSettings();
  }
  if (category === "appearance") syncAppearanceSettings();
  if (category === "data") await renderDataSettings();
  if (category === "help") syncAboutSettings();
}

function syncAppearanceSettings() {
  const select = $("#languageSelect");
  if (select) select.value = getLanguage();
}

function syncAboutSettings() {
  const version = $("#settingsAboutVersion");
  const api = $("#settingsAboutApi");
  if (version) version.textContent = state.version ? `v${state.version}` : "—";
  if (api) api.textContent = state.apiVersion ?? "—";
}

async function renderDataSettings() {
  const dataPath = $("#settingsDataPath");
  const logPath = $("#settingsLogPath");
  const configPath = $("#settingsConfigPath");
  if (!dataPath || !logPath || !configPath) return;
  dataPath.textContent = "…";
  logPath.textContent = "…";
  configPath.textContent = state.coreConfig?.path ?? "…";
  try {
    const info = await api.core.info();
    dataPath.textContent = info.data_path ?? "—";
    logPath.textContent = info.log_path ?? "—";
    configPath.textContent = info.config_path ?? state.coreConfig?.path ?? "—";
  } catch {
    dataPath.textContent = "—";
    logPath.textContent = "—";
  }
}

async function loadCoreConfig() {
  try {
    state.coreConfig = await api.config.get();
  } catch {
    state.coreConfig = null;
  }
}

function renderCoreSettings() {
  const box = $("#settingsCore");
  const nav = $("#coreGroupsNav");
  box.textContent = "";
  nav.textContent = "";
  const config = state.coreConfig;
  if (!config) {
    box.append(groupTitle("Core 参数"));
    const empty = document.createElement("p");
    empty.className = "prose";
    empty.textContent = "读不到 config.toml。确认 Core 是以安装版运行，或检查数据目录里的配置文件。";
    box.append(empty);
    return;
  }

  if (!state.coreGroup || !config.groups.some((group) => group.id === state.coreGroup)) {
    state.coreGroup = config.groups[0]?.id ?? null;
  }

  for (const group of config.groups) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "core-group-item";
    button.textContent = group.title;
    button.dataset.group = group.id;
    button.setAttribute(
      "aria-current",
      group.id === state.coreGroup ? "page" : "false",
    );
    button.addEventListener("click", () => {
      state.coreGroup = group.id;
      renderCoreSettings();
    });
    nav.append(button);
  }

  const group = config.groups.find((item) => item.id === state.coreGroup);
  if (!group) return;

  const head = document.createElement("div");
  head.className = "config-head";
  const hint = document.createElement("div");
  hint.className = "config-path";
  hint.textContent = `配置文件：${config.path}`;
  const actions = document.createElement("div");
  actions.className = "config-actions";
  actions.append(
    smallButton("全部恢复默认", resetAllCoreConfig),
    smallButton("从备份恢复", restoreCoreConfigBackup),
  );
  head.append(hint, actions);
  box.append(head);

  const search = document.createElement("input");
  search.className = "text-input config-search";
  search.type = "search";
  search.placeholder = "搜索参数（名称、键名、说明）";
  search.value = state.coreConfigFilter ?? "";
  search.addEventListener("input", () => {
    state.coreConfigFilter = search.value;
    renderCoreSettings();
  });
  box.append(search);

  const needle = (state.coreConfigFilter ?? "").trim().toLowerCase();
  const fields = group.fields.filter((field) => {
    if (!needle) return true;
    return [field.label, field.key, field.description, group.title]
      .filter(Boolean)
      .some((text) => String(text).toLowerCase().includes(needle));
  });

  if (fields.length === 0) {
    const none = document.createElement("p");
    none.className = "prose";
    none.textContent = "没有匹配的参数。";
    box.append(none);
  }

  for (const spec of fields) {
    const current = Object.prototype.hasOwnProperty.call(state.coreDrafts, spec.key)
      ? state.coreDrafts[spec.key]
      : config.values[spec.key];
    box.append(configFieldRow(spec, current));
  }

  const footer = document.createElement("div");
  footer.className = "config-footer";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "button primary";
  save.textContent = "保存改动";
  save.addEventListener("click", saveCoreConfig);
  footer.append(save);
  const dirty = document.createElement("span");
  dirty.className = "field-note";
  dirty.textContent = "只提交有变化的项；密钥留空表示保持原值";
  footer.append(dirty);
  box.append(footer);
}

function configFieldRow(spec, current) {
  const row = document.createElement("div");
  row.className = "config-field";

  const info = document.createElement("div");
  info.className = "config-field-info";
  const label = document.createElement("div");
  label.className = "config-field-label";
  label.textContent = spec.label || spec.key;
  if (spec.restart) {
    const badge = document.createElement("span");
    badge.className = "config-badge";
    badge.textContent = "需重启";
    label.append(badge);
  }
  const key = document.createElement("code");
  key.className = "config-field-key";
  key.textContent = spec.key;
  const desc = document.createElement("div");
  desc.className = "config-field-desc";
  desc.textContent = spec.description || "";
  const def = document.createElement("div");
  def.className = "config-field-default";
  def.textContent = `默认：${formatConfigValue(spec.default, spec)}`;
  info.append(label, key, desc, def);

  const control = document.createElement("div");
  control.className = "config-field-control";

  if (spec.type === "readonly") {
    const value = document.createElement("span");
    value.className = "config-readonly";
    value.textContent = formatConfigValue(current, spec);
    control.append(value);
  } else {
    let input;
    if (spec.type === "bool" || spec.type === "enum") {
      input = document.createElement("select");
      input.className = "text-input";
      const options = spec.type === "bool"
        ? [{ value: "true", text: "开启" }, { value: "false", text: "关闭" }]
        : spec.values.map((item) => ({ value: item, text: item }));
      for (const option of options) {
        const node = document.createElement("option");
        node.value = option.value;
        node.textContent = option.text;
        input.append(node);
      }
      input.value = spec.type === "bool" ? String(Boolean(current)) : String(current ?? options[0].value);
    } else if (spec.type === "json") {
      input = document.createElement("textarea");
      input.className = "text-input config-json";
      input.rows = 2;
      input.value = current && Object.keys(current).length ? JSON.stringify(current) : "";
      input.placeholder = "{}";
    } else {
      input = document.createElement("input");
      input.className = "text-input";
      if (spec.type === "int" || spec.type === "nullable_int") {
        input.type = "number";
        if (spec.min !== undefined) input.min = spec.min;
        if (spec.max !== undefined) input.max = spec.max;
      } else if (spec.type === "secret") {
        input.type = "password";
        input.placeholder = spec.has_value ? "已设置，留空保持不变" : "未设置";
      } else {
        input.type = "text";
      }
      if (spec.type === "string_list") {
        input.value = Array.isArray(current) ? current.join(", ") : (current ?? "");
        input.placeholder = "逗号分隔，留空表示不回退";
      } else {
        input.value = current ?? "";
      }
    }
    input.dataset.key = spec.key;
    const record = () => {
      let value;
      try {
        value = coreConfigPayloadValue(input, spec);
      } catch {
        return;
      }
      state.coreDrafts[spec.key] = value;
    };
    input.addEventListener("input", record);
    input.addEventListener("change", record);
    control.append(input);

    const reset = document.createElement("button");
    reset.type = "button";
    reset.className = "text-button";
    reset.textContent = "恢复默认";
    reset.addEventListener("click", () => resetCoreField(spec.key));
    control.append(reset);
  }

  row.append(info, control);
  return row;
}

function formatConfigValue(value, spec) {
  if (spec.type === "secret") return "未设置";
  if (value === null || value === undefined || value === "") return "空";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "无";
  if (typeof value === "object") return Object.keys(value).length ? JSON.stringify(value) : "空";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  return `${value}${spec.unit ? ` ${spec.unit}` : ""}`;
}

function coreConfigPayloadValue(input, spec) {
  const raw = input.value;
  if (spec.type === "bool") return raw === "true";
  if (spec.type === "int") return Number.parseInt(raw, 10);
  if (spec.type === "nullable_int") return raw === "" ? null : Number.parseInt(raw, 10);
  if (spec.type === "string_list") {
    return raw.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean);
  }
  if (spec.type === "json") return raw.trim() === "" ? {} : JSON.parse(raw);
  return raw;
}

async function saveCoreConfig() {
  if (!state.coreConfig) return;
  const values = {};
  for (const [key, value] of Object.entries(state.coreDrafts)) {
    const spec = state.coreConfig.fields[key];
    if (!spec || spec.type === "readonly") continue;
    const before = state.coreConfig.values[key];
    const same = JSON.stringify(before ?? null) === JSON.stringify(value ?? null);
    if (!same) values[key] = value;
  }
  if (Object.keys(values).length === 0) {
    toast("没有改动");
    return;
  }
  try {
    const result = await api.config.patch(values);
    state.coreConfig = { ...state.coreConfig, values: result.values };
    state.coreDrafts = {};
    toast(result.restart_required ? "配置已保存，重启 Core 后生效" : "配置已保存");
    await loadCoreConfig();
    renderCoreSettings();
  } catch (error) {
    toast(`保存失败：${error.message}`, "error");
  }
}

async function resetCoreField(key) {
  if (!state.coreConfig) return;
  const spec = state.coreConfig.fields[key];
  delete state.coreDrafts[key];
  try {
    const result = await api.config.patch({}, [key]);
    toast(
      result.restart_required
        ? `${spec?.label || key} 已恢复默认值，重启 Core 后生效`
        : `${spec?.label || key} 已恢复默认值`,
    );
    await loadCoreConfig();
    renderCoreSettings();
  } catch (error) {
    toast(`恢复失败：${error.message}`, "error");
  }
}

async function resetAllCoreConfig() {
  if (!state.coreConfig) return;
  if (!confirm("把所有 Core 配置改回默认值？密钥也会被清空，当前文件会先留一份 config.toml.bak。")) {
    return;
  }
  try {
    await api.config.resetAll();
    toast("已恢复全部默认值，重启 Core 后生效");
    await loadCoreConfig();
    renderCoreSettings();
  } catch (error) {
    toast(`恢复失败：${error.message}`, "error");
  }
}

async function restoreCoreConfigBackup() {
  if (!state.coreConfig) return;
  if (!confirm("用 config.toml.bak 覆盖当前配置？当前文件会先存为 config.toml.before-restore。")) {
    return;
  }
  try {
    await api.config.restoreBackup();
    toast("已从备份恢复，重启 Core 后生效");
    await loadCoreConfig();
    renderCoreSettings();
  } catch (error) {
    toast(`恢复失败：${error.message}`, "error");
  }
}

function settingsRow(title, subtitle, actions) {
  const row = document.createElement("div");
  row.className = "list-row";
  const main = document.createElement("div");
  main.className = "list-row-main";
  const heading = document.createElement("div");
  heading.className = "list-row-title";
  heading.textContent = title;
  main.append(heading);
  if (subtitle) {
    const sub = document.createElement("div");
    sub.className = "list-row-sub";
    sub.textContent = subtitle;
    main.append(sub);
  }
  const box = document.createElement("div");
  box.className = "list-row-actions";
  for (const action of actions) box.append(action);
  row.append(main, box);
  return row;
}

function groupTitle(text) {
  const node = document.createElement("div");
  node.className = "group-title";
  node.textContent = text;
  return node;
}

function smallButton(label, onClick, kind = "text-button") {
  const node = document.createElement("button");
  node.type = "button";
  node.className = kind;
  node.textContent = label;
  node.addEventListener("click", onClick);
  return node;
}

function renderBackendSettings() {
  const box = $("#settingsBackends");
  box.textContent = "";
  box.append(groupTitle("AI 后端"));
  if (state.backends.length === 0) {
    const empty = document.createElement("p");
    empty.className = "prose";
    empty.textContent = "还没有配置 AI 后端。添加一个 OpenAI 兼容的服务，就能在对话里选它的模型。";
    box.append(empty);
  }
  for (const backend of state.backends) {
    const subtitle = `${backend.base_url}${backend.has_api_key ? "" : " · 未填密钥"}`;
    box.append(
      settingsRow(backend.name, subtitle, [
        smallButton("编辑", () => openBackendForm(backend)),
        smallButton("删除", () => removeBackend(backend), "text-button danger-text"),
      ])
    );
  }
  box.append(
    smallButton("添加后端", () => openBackendForm(null), "button")
  );
}

function renderModelSettings() {
  const box = $("#settingsModels");
  box.textContent = "";
  box.append(groupTitle("模型"));
  if (state.aiModels.length === 0) {
    const empty = document.createElement("p");
    empty.className = "prose";
    empty.textContent = "还没有模型。先添加后端，再给它加一个模型。";
    box.append(empty);
  }
  for (const model of state.aiModels) {
    const backend = state.backends.find((item) => item.id === model.backend_id);
    const subtitle = [backend ? backend.name : model.backend_id, model.filename]
      .filter(Boolean)
      .join(" · ");
    box.append(
      settingsRow(model.name || model.id, subtitle, [
        smallButton("删除", () => removeModel(model), "text-button danger-text"),
      ])
    );
  }
  const disabled = state.backends.length === 0;
  const add = smallButton("添加模型", () => openModelForm(), "button");
  add.disabled = disabled;
  box.append(add);
}

async function openBackendForm(backend) {
  await loadPresets();
  const matched = backend ? presetByBaseURL(backend.base_url) : null;
  const values = await openForm({
    title: backend ? "编辑 AI 后端" : "添加 AI 后端",
    submitLabel: backend ? "保存" : "添加",
    fields: [
      {
        name: "provider",
        label: "提供商",
        type: "select",
        value: matched?.id ?? "custom",
        options: presetOptions(),
        onChange: (value, inputs, dialog) => {
          const preset = presetByID(value);
          const note = dialog.querySelector('[data-field="provider_note"] .field-note');
          if (!preset) {
            if (note) note.textContent = "自己填 Base URL 与模型名。";
            return;
          }
          inputs.get("name").value = preset.name;
          inputs.get("base_url").value = preset.base_url;
          if (note) {
            note.textContent = `模型名示例：${preset.model_hint}${preset.note ? ` · ${preset.note}` : ""}`;
          }
        },
      },
      {
        name: "provider_note",
        label: "",
        type: "note",
        value: matched
          ? `模型名示例：${matched.model_hint}${matched.note ? ` · ${matched.note}` : ""}`
          : "自己填 Base URL 与模型名。",
      },
      { name: "name", label: "名称", value: backend?.name ?? "", placeholder: "例如 本地 Ollama" },
      {
        name: "type",
        label: "类型",
        type: "select",
        value: backend?.type ?? "openai_compatible",
        options: [
          { value: "openai_compatible", label: "OpenAI 兼容" },
          { value: "openai", label: "OpenAI" },
        ],
      },
      { name: "base_url", label: "Base URL", value: backend?.base_url ?? "", placeholder: "http://127.0.0.1:11434/v1" },
      {
        name: "api_key",
        label: backend?.has_api_key ? "API Key（留空表示不修改）" : "API Key",
        type: "password",
        value: "",
        placeholder: "可选",
      },
      {
        name: "is_default",
        label: "设为默认",
        type: "select",
        value: backend?.is_default ? "yes" : "no",
        options: [
          { value: "no", label: "否" },
          { value: "yes", label: "是" },
        ],
      },
    ],
  });
  if (!values) return;
  try {
    const payload = {
      name: values.name,
      type: values.type,
      base_url: values.base_url,
      is_default: values.is_default === "yes",
    };
    if (values.api_key) payload.api_key = values.api_key;
    const preset = presetByID(values.provider);
    if (preset?.headers && Object.keys(preset.headers).length) {
      payload.headers = preset.headers;
    }
    if (backend) {
      await api.backends.update(backend.id, payload);
    } else {
      await api.backends.create(payload);
    }
    await loadBackends();
    await loadModels();
    syncCharacterSelect();
    renderSettings();
    toast(backend ? "后端已更新" : "后端已添加");
  } catch (error) {
    toast(`保存失败：${error.message}`, "error");
  }
}

async function removeBackend(backend) {
  const ok = await confirmSheet({
    title: "删除后端",
    message: `删除「${backend.name}」？它的模型也会一起消失，已下载的文件不会删。`,
    confirmLabel: "删除",
  });
  if (!ok) return;
  try {
    await api.backends.remove(backend.id);
    await loadBackends();
    await loadModels();
    syncCharacterSelect();
    renderSettings();
    toast("后端已删除");
  } catch (error) {
    toast(`删除失败：${error.message}`, "error");
  }
}

async function openModelForm() {
  if (state.backends.length === 0) {
    toast("先添加一个 AI 后端");
    return;
  }
  const values = await openForm({
    title: "添加模型",
    submitLabel: "添加",
    fields: [
      { name: "name", label: "名称", placeholder: "例如 Qwen2.5 7B" },
      {
        name: "backend_id",
        label: "后端",
        type: "select",
        value: state.backends.find((item) => item.is_default)?.id ?? state.backends[0].id,
        options: state.backends.map((item) => ({ value: item.id, label: item.name })),
      },
      { name: "filename", label: "模型标识", placeholder: "例如 qwen2.5:7b" },
    ],
  });
  if (!values) return;
  try {
    await api.aiModels.create({
      name: values.name,
      backend_id: values.backend_id,
      filename: values.filename,
    });
    await Promise.all([loadAiModels(), loadModels()]);
    syncCharacterSelect();
    renderSettings();
    toast("模型已添加");
  } catch (error) {
    toast(`添加失败：${error.message}`, "error");
  }
}

async function removeModel(model) {
  const ok = await confirmSheet({
    title: "删除模型",
    message: `删除模型「${model.name || model.id}」？`,
    confirmLabel: "删除",
  });
  if (!ok) return;
  try {
    await api.aiModels.remove(model.id);
    await Promise.all([loadAiModels(), loadModels()]);
    syncCharacterSelect();
    renderSettings();
    toast("模型已删除");
  } catch (error) {
    toast(`删除失败：${error.message}`, "error");
  }
}

// ---------------------------------------------------------------------------
// 交互
// ---------------------------------------------------------------------------

function selectCharacter(characterID) {
  state.currentCharacterID = characterID;
  const existing = [...state.conversations]
    .filter((conversation) => conversation.characterID === characterID)
    .sort((a, b) => b.updatedAt - a.updatedAt)[0];
  state.activeConversationID = existing ? existing.id : createConversation(characterID).id;
  saveConversations();
  syncCharacterSelect();
  renderThread();
  renderRecent();
  if (existing) retryConversationSync(existing);
}

function newConversation() {
  createConversation(state.currentCharacterID);
  setView("chat");
  renderThread();
  renderRecent();
  $("#input").focus();
}

function autoGrow() {
  const input = $("#input");
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 168)}px`;
  $("#sendButton").disabled = state.streaming || !input.value.trim();
}

function showThreadError(text) {
  const thread = $("#thread");
  const node = document.createElement("div");
  node.className = "message-error";
  node.textContent = text;
  thread.hidden = false;
  thread.append(node);
  thread.scrollTop = thread.scrollHeight;
}

function setStreaming(running) {
  state.streaming = running;
  $("#sendButton").disabled = running || !$("#input").value.trim();
  $("#stopButton").hidden = !running;
}

async function send() {
  const input = $("#input");
  const text = input.value.trim();
  if (!text || state.streaming) return;

  const model = $("#modelSelect").value;
  if (!model) {
    showThreadError("没有可用模型。先在设置里配置 AI 后端，或让 Core 加载一个本地模型。");
    return;
  }

  if (!state.activeConversationID) {
    createConversation(state.currentCharacterID);
  }
  const conversation = activeConversation();
  if (!conversation) return;

  // 先落用户消息，再发请求；失败时消息仍在，可以重试。
  conversation.messages.push({ role: "user", content: text });
  conversation.characterID = conversation.characterID ?? state.currentCharacterID;
  touchConversation(conversation);
  input.value = "";
  autoGrow();
  renderThread();
  renderRecent();

  const character = characterByID(conversation.characterID);
  const thread = $("#thread");
  const bubbleNode = messageNode("assistant", "", character);
  bubbleNode.querySelector(".bubble-text").classList.add("typing");
  thread.append(bubbleNode);
  thread.scrollTop = thread.scrollHeight;
  const bubbleBody = bubbleNode.querySelector(".bubble-text");

  setStreaming(true);
  state.abortController = new AbortController();
  let shown = "";
  let streamError = "";

  try {
    await streamChat({
      model,
      messages: conversation.messages,
      characterID: conversation.characterID,
      signal: state.abortController.signal,
      onDelta: (delta) => {
        shown += delta;
        bubbleBody.innerHTML = renderMarkdown(shown);
        thread.scrollTop = thread.scrollHeight;
      },
    });
    bubbleBody.classList.remove("typing");
    if (!shown.trim()) {
      bubbleNode.remove();
      streamError = "这次没有生成任何内容。";
    } else {
      conversation.messages.push({ role: "assistant", content: shown });
      touchConversation(conversation);
      bubbleBody.innerHTML = renderMarkdown(shown);
    }
  } catch (error) {
    bubbleNode.remove();
    if (error.name === "AbortError") {
      // 用户主动停止：保留已经生成的那部分。
      if (shown.trim()) {
        conversation.messages.push({ role: "assistant", content: shown });
        touchConversation(conversation);
      }
    } else {
      streamError = `发送失败：${error.message}`;
    }
  } finally {
    setStreaming(false);
    state.abortController = null;
    // 流式结束后一次性写服务端：用户消息与助手消息一起写，不按 delta 写。
    await flushConversation(conversation);
    renderThread();
    if (streamError) showThreadError(streamError);
    if (conversation.syncError) {
      showThreadError(`会话未同步：${conversation.syncError}。下次进入这个会话时会重试。`);
    }
    renderRecent();
  }
}

async function stop() {
  if (state.abortController) state.abortController.abort();
}

// ---------------------------------------------------------------------------
// 启动
// ---------------------------------------------------------------------------

async function loadModels() {
  try {
    const envelope = await api.models();
    state.models = Array.isArray(envelope?.data) ? envelope.data : Array.isArray(envelope) ? envelope : [];
  } catch {
    state.models = [];
  }
}

async function loadAiModels() {
  try {
    const envelope = await api.aiModels.list();
    state.aiModels = Array.isArray(envelope?.data) ? envelope.data : [];
  } catch {
    state.aiModels = [];
  }
}

async function loadDesktop() {
  const [pets, wallpapers] = await Promise.all([
    api.desktop.pets.list().catch(() => ({ data: [] })),
    api.desktop.wallpapers.list().catch(() => ({ data: [] })),
  ]);
  state.pets = Array.isArray(pets?.data) ? pets.data : [];
  state.wallpapers = Array.isArray(wallpapers?.data) ? wallpapers.data : [];
}

async function loadBackends() {
  try {
    const envelope = await api.backends.list();
    state.backends = Array.isArray(envelope?.data) ? envelope.data : [];
  } catch {
    state.backends = [];
  }
}

async function loadCharacters() {
  try {
    const envelope = await api.characters();
    state.characters = Array.isArray(envelope?.data) ? envelope.data : Array.isArray(envelope) ? envelope : [];
  } catch {
    state.characters = [];
  }
}

function setStatus(ok, text) {
  $("#statusDot").dataset.state = ok ? "ok" : "error";
  $("#statusText").textContent = text;
}

// ---------------------------------------------------------------------------
// 预置提供商
// ---------------------------------------------------------------------------

async function loadPresets() {
  if (state.presets.length) return state.presets;
  try {
    const payload = await api.backendPresets();
    state.presets = Array.isArray(payload?.data) ? payload.data : [];
  } catch {
    state.presets = [];
  }
  return state.presets;
}

function presetByID(id) {
  return state.presets.find((item) => item.id === id) || null;
}

function presetByBaseURL(url) {
  const normalized = String(url || "").trim().replace(/\/+$/, "");
  if (!normalized) return null;
  return (
    state.presets.find(
      (item) => String(item.base_url || "").trim().replace(/\/+$/, "") === normalized,
    ) || null
  );
}

function presetOptions() {
  const order = ["intl", "cn", "local"];
  const options = [];
  for (const group of order) {
    for (const preset of state.presets.filter((item) => item.group === group)) {
      options.push({ value: preset.id, label: preset.name });
    }
  }
  options.push({ value: "custom", label: "自定义（自己填 Base URL）" });
  return options;
}

// ---------------------------------------------------------------------------
// 重启 Core
// ---------------------------------------------------------------------------

async function restartCore() {
  const status = $("#restartStatus");
  const ok = await confirmSheet({
    title: "重启 Core？",
    message: "Core 会短暂断开，界面会自动重新连上。正在进行的对话会中断。",
    confirmLabel: "重启",
    danger: false,
  });
  if (!ok) return;
  status.hidden = false;
  status.textContent = "已请求重启，等待 Core 回来…";
  try {
    await api.core.restart();
  } catch (error) {
    if (String(error.message).includes("launchd")) {
      status.textContent = "当前 Core 不是由 launchd 启动的，请在启动它的终端里重新运行。";
      return;
    }
    status.textContent = `重启请求失败：${error.message}`;
    return;
  }
  for (let attempt = 0; attempt < 40; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 750));
    try {
      // 旧的会话 cookie 在 Core 重启后失效，先向根路径要一张新的。
      await fetch("/", { credentials: "same-origin", cache: "no-store" });
      const ping = await api.ping();
      if (ping?.ok) {
        status.textContent = "Core 已重启，正在刷新界面…";
        setTimeout(() => location.reload(), 600);
        return;
      }
    } catch {
      // 还没起来，继续等。
    }
  }
  status.textContent = "Core 还没有恢复。执行 xijian status 看状态，xijian logs 看日志。";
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
  overlay.hidden = false;
  renderOnboardingStep();
}

function hideOnboarding() {
  $("#onboarding").hidden = true;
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
  const node = document.createElement("button");
  node.type = "button";
  node.className = kind;
  node.textContent = label;
  node.addEventListener("click", onClick);
  return node;
}

function renderOnboardingStep() {
  const body = $("#onboardingBody");
  const title = $("#onboardingTitle");
  const sub = $("#onboardingSub");
  const next = $("#onboardingNext");
  const back = $("#onboardingBack");
  const skip = $("#onboardingSkip");
  body.textContent = "";
  next.textContent = "下一步";
  back.disabled = onboarding.step === 0;
  skip.hidden = onboardingStepID() === "done";

  const step = onboardingStepID();

  if (step === "welcome") {
    title.textContent = "欢迎使用隙间";
    sub.textContent = "先把 AI 接上，再决定要不要聊聊。";
    const list = document.createElement("ul");
    list.className = "onboarding-list";
    for (const item of [
      "Core 常驻在这台电脑上，浏览器就是界面，数据不出本机。",
      "接一个 OpenAI 兼容的服务商，就能开始对话。",
      "角色、世界、记忆都存在本地，随时可以改。",
    ]) {
      const line = document.createElement("li");
      line.textContent = item;
      list.append(line);
    }
    body.append(list);
    next.textContent = "开始";
  }

  if (step === "provider") {
    title.textContent = "选一个 AI 服务商";
    sub.textContent = "选好之后会自动填好 Base URL，之后还能改。";
    const select = document.createElement("select");
    select.className = "text-input";
    for (const option of presetOptions()) {
      const node = document.createElement("option");
      node.value = option.value;
      node.textContent = option.label;
      select.append(node);
    }
    select.value = onboarding.providerId;
    const note = document.createElement("p");
    note.className = "field-note";
    const hint = document.createElement("input");
    hint.className = "text-input";
    hint.placeholder = "https://api.example.com/v1";
    const sync = () => {
      const preset = presetByID(select.value);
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
    if (onboarding.providerId !== "custom" && !hint.value) {
      hint.value = onboarding.baseUrl;
    }
    sync();
  }

  if (step === "credential") {
    title.textContent = "填密钥，测一下连不连得上";
    sub.textContent = "密钥只发给你选的服务商，保存后存在系统钥匙串里。";
    const key = document.createElement("input");
    key.className = "text-input";
    key.type = "password";
    key.placeholder = "API Key（本地服务可以不填）";
    key.value = onboarding.apiKey;
    key.addEventListener("input", () => {
      onboarding.apiKey = key.value.trim();
    });
    const status = document.createElement("p");
    status.className = "field-note";
    status.textContent = onboarding.status || "";
    const test = onboardingButton("测试连接", async () => {
      status.textContent = "正在连接…";
      onboarding.error = "";
      try {
        const payload = await api.provider.models({
          base_url: onboarding.baseUrl,
          api_key: onboarding.apiKey,
          headers: presetByID(onboarding.providerId)?.headers ?? {},
        });
        const models = Array.isArray(payload?.data) ? payload.data : [];
        onboarding.modelIDs = models.map((item) => item.id).filter(Boolean);
        onboarding.status = `连上了，这个服务有 ${onboarding.modelIDs.length} 个模型`;
      } catch (error) {
        onboarding.status = "";
        onboarding.error = `连不上：${error.message}`;
        status.textContent = onboarding.error;
        return;
      }
      status.textContent = onboarding.status;
      next.disabled = false;
      next.textContent = "保存并继续";
    });
    body.append(key, status, test);
    if (onboarding.error) {
      const error = document.createElement("p");
      error.className = "field-note error-text";
      error.textContent = onboarding.error;
      body.append(error);
    }
  }

  if (step === "character") {
    title.textContent = "创建第一个角色（可选）";
    sub.textContent = "角色是人设与说话方式，也可以之后再建。";
    const name = document.createElement("input");
    name.className = "text-input";
    name.placeholder = "例如：林晚";
    const persona = document.createElement("textarea");
    persona.className = "text-area";
    persona.rows = 4;
    persona.placeholder = "人设：性格、背景、说话习惯";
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
        syncCharacterSelect();
      } catch (error) {
        onboarding.error = `创建失败：${error.message}`;
      }
      renderOnboardingStep();
    });
    body.append(name, persona, create);
    if (onboarding.status) {
      const status = document.createElement("p");
      status.className = "field-note";
      status.textContent = onboarding.status;
      body.append(status);
    }
  }

  if (step === "done") {
    title.textContent = "准备就绪";
    sub.textContent = "以后可以在设置里换服务商、改参数、看文档。";
    const list = document.createElement("ul");
    list.className = "onboarding-list";
    for (const item of [
      "设置 → AI 后端：添加或修改服务商与模型",
      "设置 → Core 参数：端口、上下文、功能开关都在那里",
      "设置 → 帮助：完整使用文档",
    ]) {
      const line = document.createElement("li");
      line.textContent = item;
      list.append(line);
    }
    body.append(list);
    next.textContent = "开始使用";
  }
}

async function saveOnboardingBackend() {
  if (onboarding.backendSaved) return true;
  const preset = presetByID(onboarding.providerId);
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
    if (preset?.headers && Object.keys(preset.headers).length) {
      payload.headers = preset.headers;
    }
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
    syncCharacterSelect();
    return true;
  } catch (error) {
    onboarding.error = `保存后端失败：${error.message}`;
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

async function boot() {
  loadConversations();
  initLanguage(EN_DICTIONARY);
  $("#settingsCategorySelect").addEventListener("change", (event) => {
    showSettingsCategory(event.target.value);
  });
  $("#languageSelect").addEventListener("change", (event) => {
    setLanguage(event.target.value);
    renderSettings();
  });
  $("#restartCoreButton").addEventListener("click", restartCore);
  $("#replayOnboardingButton").addEventListener("click", showOnboarding);
  $("#onboardingNext").addEventListener("click", onboardingNext);
  $("#onboardingBack").addEventListener("click", () => {
    onboarding.step = Math.max(0, onboarding.step - 1);
    renderOnboardingStep();
  });
  $("#onboardingSkip").addEventListener("click", completeOnboarding);
  $("#newChatFromSettings").addEventListener("click", () => setView("chat"));
  $("#addPetButton").addEventListener("click", addPet);
  $("#openHelpButton").addEventListener("click", () => window.open("/help.html", "_blank"));
  $("#addWallpaperButton").addEventListener("click", addWallpaper);

  try {
    const ping = await api.ping();
    state.version = ping.version ?? "";
    state.apiVersion = ping.api_version ?? "";
    setStatus(true, `已连接 · 端口 ${ping.port ?? location.port}`);
  } catch (error) {
    setStatus(false, "Core 未连接");
    showThreadError(
      "连不上 Core。确认服务在运行：终端执行 xijian status；需要界面时执行 xijian web。"
    );
  }

  await Promise.all([loadModels(), loadAiModels(), loadBackends(), loadCharacters(), loadPresets()]);
  try {
    // 服务端是会话的主数据源；读不到时沿用本地缓存（离线兜底），不打断启动。
    await loadRemoteConversations();
  } catch (error) {
    console.warn("读取服务端会话失败，沿用本地缓存：", error.message);
  }
  syncCharacterSelect();

  const conversation = activeConversation();
  state.currentCharacterID = conversation?.characterID ?? state.characters[0]?.id ?? null;
  if (conversation?.characterID) {
    state.currentCharacterID = conversation.characterID;
  }
  if (!state.activeConversationID && state.currentCharacterID) {
    createConversation(state.currentCharacterID);
  }
  if (!state.activeConversationID && state.characters.length > 0) {
    state.currentCharacterID = state.characters[0].id;
    createConversation(state.currentCharacterID);
  }

  syncCharacterSelect();
  renderThread();
  renderRecent();
  setView("chat");

  try {
    state.appSettings = (await api.settings.get()) || {};
  } catch {
    state.appSettings = {};
  }
  const forced = new URLSearchParams(location.search).get("onboarding") === "1";
  if (forced || !state.appSettings.onboarding_completed) {
    showOnboarding();
  }
  autoGrow();
  refreshInboxBadge();
  startRealtime();
}

let realtime = null;

function startRealtime() {
  if (realtime) return;
  realtime = connectRealtime({
    onState: (value) => {
      if (!value.connected) {
        $("#statusDot").dataset.state = "error";
      }
    },
    onEvent: (envelope) => {
      const type = envelope.type ?? "";
      if (type === "auth.ok") {
        $("#statusDot").dataset.state = "ok";
        return;
      }
      if (type === "character.initiated_action") {
        const data = envelope.data ?? {};
        const text = data.payload?.text || data.payload?.message || "想和你说话";
        const announce = () => {
          const character = characterByID(data.character_id);
          const name = character ? characterName(character) : "角色";
          toast(`${name}：${text}`);
        };
        // 事件可能来自一个还没进过列表的新角色，先补一次角色列表再显示名字。
        if (data.character_id && !characterByID(data.character_id)) {
          loadCharacters().then(() => {
            syncCharacterSelect();
            announce();
          });
        } else {
          announce();
        }
        refreshInboxBadge();
        if (state.view === "inbox") {
          renderInbox($("#inboxBody"), ctx);
        }
      }
      if (type === "character.state.changed") {
        if (state.view === "characters") renderCharacterGrid();
      }
    },
  });
}

// 事件绑定

$("#nav").addEventListener("click", (event) => {
  const item = event.target.closest(".nav-item");
  if (item) setView(item.dataset.view);
});

$("#newChatButton").addEventListener("click", newConversation);

$("#characterSelect").addEventListener("change", (event) => {
  const value = event.target.value || null;
  if (value) {
    selectCharacter(value);
  } else {
    state.currentCharacterID = null;
    saveConversations();
  }
});

$("#newCharacterButton").addEventListener("click", async () => {
  const values = await openForm({
    title: "新建角色",
    fields: [
      { name: "display_name", label: "显示名", placeholder: "例如：林晚" },
      { name: "persona_doc", label: "人设", type: "textarea", rows: 5 },
    ],
    submitLabel: "创建",
  });
  if (!values?.display_name) return;
  try {
    await api.createCharacter({
      display_name: values.display_name,
      persona_doc: values.persona_doc ?? "",
    });
    toast("角色已创建");
    await loadCharacters();
    syncCharacterSelect();
    renderCharacterGrid();
  } catch (error) {
    toast(error.message, "error");
  }
});

$("#refreshCharacters").addEventListener("click", async () => {
  await loadCharacters();
  renderCharacterGrid();
  syncCharacterSelect();
});

$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  send();
});

$("#input").addEventListener("input", autoGrow);

$("#input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (!state.streaming) send();
  }
});

$("#stopButton").addEventListener("click", stop);

// 世界
$("#newWorldButton").addEventListener("click", async () => {
  if (await createWorldDialog()) await renderWorlds($("#worldsBody"), ctx);
});
$("#refreshWorlds").addEventListener("click", () => renderWorlds($("#worldsBody"), ctx));

// 记忆
$("#newMemoryButton").addEventListener("click", async () => {
  if (await createMemoryDialog(ctx)) await renderMemory($("#memoryBody"), ctx);
});
let memorySearchTimer = null;
$("#memorySearch").addEventListener("input", (event) => {
  clearTimeout(memorySearchTimer);
  memorySearchTimer = setTimeout(() => {
    setMemoryFilter("query", event.target.value.trim(), ctx, $("#memoryBody"));
  }, 280);
});
$("#memoryCharacterFilter").addEventListener("change", (event) => {
  setMemoryFilter("characterID", event.target.value, ctx, $("#memoryBody"));
});

// 收件箱
$("#refreshInbox").addEventListener("click", () => renderInbox($("#inboxBody"), ctx));
$("#scanInboxButton").addEventListener("click", async () => {
  try {
    await api.scanInitiated();
    toast("扫描完成");
    await renderInbox($("#inboxBody"), ctx);
  } catch (error) {
    toast(error.message, "error");
  }
});

// 资源包
$("#installPackButton").addEventListener("click", () => installPackDialog(() => renderPacks($("#packsBody"))));
$("#rescanPacksButton").addEventListener("click", async () => {
  try {
    await api.rescanPacks();
    toast("已重新扫描");
    await renderPacks($("#packsBody"));
  } catch (error) {
    toast(error.message, "error");
  }
});

// ⌘K / Ctrl+K 聚焦输入框
window.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (state.view !== "chat") setView("chat");
    $("#input").focus();
  }
});

boot();
