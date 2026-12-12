// 隙间 WebUI — 应用外壳
// 无构建步骤，原生 ES 模块。状态尽量少，能算的都算出来。

import { api, streamChat } from "./api.js";
import { connectRealtime } from "./realtime.js";
import {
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
const STORE_ACTIVE = "xijian.web.activeConversation";

const state = {
  view: "chat",
  characters: [],
  models: [],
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
  for (const name of ["chat", "worlds", "memory", "inbox", "packs", "characters", "settings"]) {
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
    option.textContent = model.id;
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

function escapeHTML(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

/** 只支持段落、行内代码、围栏代码和粗体，够用且不会注入 HTML。 */
function renderMarkdown(text) {
  const blocks = String(text).split(/```/);
  return blocks
    .map((block, index) => {
      if (index % 2 === 1) {
        return `<pre><code>${escapeHTML(block.replace(/^\w*\n/, ""))}</code></pre>`;
      }
      return block
        .split(/\n{2,}/)
        .map((paragraph) => {
          if (!paragraph.trim()) return "";
          const inline = escapeHTML(paragraph)
            .replace(/`([^`]+)`/g, "<code>$1</code>")
            .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
            .replace(/\n/g, "<br>");
          return `<p>${inline}</p>`;
        })
        .join("");
    })
    .join("");
}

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
    thread.append(messageNode(message.role, message.content, character));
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

function renderSettings() {
  $("#settingsURL").textContent = location.origin;
  $("#settingsVersion").textContent = state.version ? `v${state.version}` : "—";
  const activeModel = $("#modelSelect").value;
  $("#settingsModel").textContent = activeModel || "—";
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
      showThreadError("这次没有生成任何内容。");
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
        renderThread();
      }
    } else {
      showThreadError(`发送失败：${error.message}`);
    }
  } finally {
    setStreaming(false);
    state.abortController = null;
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

async function boot() {
  loadConversations();

  try {
    const ping = await api.ping();
    state.version = ping.version ?? "";
    setStatus(true, `已连接 · 端口 ${ping.port ?? location.port}`);
  } catch (error) {
    setStatus(false, "Core 未连接");
    showThreadError(
      "连不上 Core。确认服务在运行：终端执行 xijian status；需要界面时执行 xijian web。"
    );
  }

  await Promise.all([loadModels(), loadCharacters()]);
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
