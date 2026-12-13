// 隙间 WebUI — 对话视图
//
// 负责消息流、空态与开场提示的 DOM；会话数据与流式请求在 app.js，
// 这里只按 ctx 里的状态画出来。

import { renderMarkdown } from "../markdown.js";
import { clear, el } from "../core/dom.js";

function backgroundURL(url) {
  return `url("${String(url).replace(/["\\\n]/g, "")}")`;
}

/** 一条消息节点。role 为 user / assistant。 */
export function messageNode(role, text, character, ctx, attachments = []) {
  const template = document.querySelector("#messageTemplate");
  let node;
  if (template?.content?.firstElementChild) {
    node = template.content.firstElementChild.cloneNode(true);
  } else {
    node = el(
      "div",
      { class: "message" },
      el("div", { class: "avatar", "aria-hidden": "true" }),
      el("div", { class: "bubble" }, el("div", { class: "bubble-text" })),
    );
  }
  node.classList.add(role);
  const avatar = node.querySelector(".avatar");
  const body = node.querySelector(".bubble-text");
  // markdown.js 自己转义，唯一允许写 innerHTML 的地方。
  body.innerHTML = renderMarkdown(text ?? "");
  const files = Array.isArray(attachments) ? attachments.filter(Boolean) : [];
  if (files.length > 0) body.append(attachmentList(files));

  if (role === "user") {
    avatar.textContent = "我";
    avatar.style.background = "var(--text-secondary)";
  } else {
    // 有形象图就用图，没有就用名字首字，再没有就写个「隙」。
    const portrait = character ? ctx.characterAvatar?.(character) : "";
    if (portrait) avatar.style.backgroundImage = backgroundURL(portrait);
    else avatar.textContent = character ? String(ctx.characterName(character)).slice(0, 1) : "隙";
  }
  return node;
}

/** 附件列表：图片直接显示缩略图，其他文件显示可下载的条目。 */
function attachmentList(files) {
  const wrap = el("div", { class: "message-attachments" });
  for (const file of files) {
    const name = file.filename || file.name || "附件";
    const url = file.url || (file.id ? `/v1/files/${encodeURIComponent(file.id)}/content` : "");
    const type = String(file.content_type || file.mime || "");
    if (type.startsWith("image/") && url) {
      wrap.append(
        el("a", {
          class: "message-attachment-image",
          href: url,
          target: "_blank",
          rel: "noreferrer",
          title: name,
        }, el("img", { src: url, alt: name, loading: "lazy" })),
      );
      continue;
    }
    wrap.append(
      el(
        "a",
        {
          class: "message-attachment-file",
          href: url || undefined,
          target: url ? "_blank" : undefined,
          rel: "noreferrer",
          download: url ? name : undefined,
        },
        el("span", { class: "message-attachment-name", text: name }),
        el("span", { class: "message-attachment-size", text: file.size ? formatSize(file.size) : "" }),
      ),
    );
  }
  return wrap;
}

function formatSize(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function conversationOf(ctx) {
  return ctx.activeConversation?.() ?? null;
}

/** 重画消息流：有消息显示消息流，没消息显示空态与开场提示。 */
export function renderThread(root, ctx) {
  const thread = root.querySelector("#thread");
  const empty = root.querySelector("#emptyChat");
  if (!thread || !empty) return;
  const conversation = conversationOf(ctx);
  const messages = conversation?.messages ?? [];

  clear(thread);
  if (messages.length === 0) {
    empty.hidden = false;
    thread.hidden = true;
    renderStarters(root, ctx);
    return;
  }
  empty.hidden = true;
  thread.hidden = false;

  const character = ctx.characterByID?.(conversation.characterID) ?? null;
  for (const message of messages) {
    const node = messageNode(
      message.role,
      message.content,
      character,
      ctx,
      message.attachments,
    );
    if (message.unsynced) node.querySelector(".bubble").append(unsyncedBadge());
    thread.append(node);
  }
  thread.scrollTop = thread.scrollHeight;
}

function unsyncedBadge() {
  // 写服务端失败的消息留个标记，下次进会话时重试上传。
  const badge = el("span", { text: "未同步" });
  badge.style.display = "inline-block";
  badge.style.marginTop = "6px";
  badge.style.fontSize = "12px";
  badge.style.color = "var(--text-secondary)";
  return badge;
}

/** 空态里的开场提示。 */
export function renderStarters(root, ctx) {
  const grid = root.querySelector("#starterGrid");
  if (!grid) return;
  clear(grid);
  const character = ctx.characterByID?.(ctx.state?.currentCharacterID) ?? null;
  const prompts = character
    ? [`${ctx.characterName(character)}，在吗？`, "今天过得怎么样？", "跟我说说你的事吧"]
    : ["你好，介绍一下自己", "今天过得怎么样？", "陪我聊一会儿"];
  for (const prompt of prompts) {
    grid.append(
      el("button", {
        class: "starter",
        type: "button",
        text: prompt,
        onClick: () => {
          const input = root.querySelector("#input");
          if (!input) return;
          input.value = prompt;
          input.focus();
          ctx.autoGrow?.();
        },
      }),
    );
  }
}

/**
 * 追加一个「正在输入」的助手气泡，返回句柄：
 * setText 更新内容，remove 删掉，finish 去掉光标动画。
 */
export function appendStreamingBubble(root, character, ctx) {
  const thread = root.querySelector("#thread");
  if (!thread) return { node: null, body: null, setText() {}, finish() {}, remove() {} };
  const node = messageNode("assistant", "", character, ctx);
  const body = node.querySelector(".bubble-text");
  body.classList.add("typing");
  emptyStateOff(root);
  thread.append(node);
  thread.scrollTop = thread.scrollHeight;
  return {
    node,
    body,
    setText(text) {
      body.innerHTML = renderMarkdown(text ?? "");
      thread.scrollTop = thread.scrollHeight;
    },
    finish() {
      body.classList.remove("typing");
    },
    remove() {
      node.remove();
    },
  };
}

function emptyStateOff(root) {
  const thread = root.querySelector("#thread");
  const empty = root.querySelector("#emptyChat");
  if (thread) thread.hidden = false;
  if (empty) empty.hidden = true;
}

/** 在消息流末尾追加一条错误提示。 */
export function showThreadError(root, text) {
  const thread = root.querySelector("#thread");
  if (!thread) return;
  emptyStateOff(root);
  thread.append(el("div", { class: "message-error", text }));
  thread.scrollTop = thread.scrollHeight;
}

/** 发送按钮与停止按钮的状态跟着流式开关走。 */
export function setComposerState(root, { streaming = false, hasText = false } = {}) {
  const send = root.querySelector("#sendButton");
  const stop = root.querySelector("#stopButton");
  if (send) send.disabled = streaming || !hasText;
  if (stop) stop.hidden = !streaming;
}

/** 输入框自动增高。 */
export function autoGrowInput(root) {
  const input = root.querySelector("#input");
  if (!input) return;
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 168)}px`;
}

/** 对话视图入口。 */
export function render(root, ctx) {
  renderThread(root, ctx);
}
