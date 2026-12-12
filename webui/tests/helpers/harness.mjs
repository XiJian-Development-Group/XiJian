// 视图测试的公共脚手架：装 DOM、假 fetch、ctx。
//
// 假 fetch 走真实的 api.js（路径、请求体、错误处理都被测到），
// 只是把网络换成本地表；ctx 只提供视图需要的那几项能力。

import { installDOM, mountContainer } from "./fake-dom.mjs";
import { createStore } from "../../assets/core/store.js";
import { format } from "../../assets/core/format.js";

/** 装一套 DOM 到全局。每个测试文件在顶层调一次即可。 */
export function setupDOM(options) {
  return installDOM(options);
}

/** 清空 body，给下一个用例一个干净的壳。 */
export function resetBody(document = globalThis.document) {
  document.body.childNodes = [];
  document.activeElement = null;
}

/** 造一个带 id 的视图容器。 */
export function makeView(document, { tag = "section", id, classes = [] } = {}) {
  return mountContainer(document, { tag, id, classes });
}

/** 补子元素的小包装。 */
export function child(parent, { tag = "div", id = null, classes = [], text = null } = {}) {
  const document = parent.ownerDocument;
  const node = document.createElement(tag);
  if (id) node.id = id;
  if (classes.length) node.className = classes.join(" ");
  if (text !== null) node.textContent = text;
  parent.append(node);
  return node;
}

function jsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
    text: async () => (typeof payload === "string" ? payload : JSON.stringify(payload)),
  };
}

/**
 * 把全局 fetch 换成本地表。
 * handler(path, options) 返回：
 *   · 纯对象 → 200 + JSON（对象里可以带 status 字段，那是业务字段，不当 HTTP 状态）
 *   · { httpStatus, body } → 指定 HTTP 状态码 + JSON
 *   · "文本" → 纯文本响应
 */
export function stubFetch(handler) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path);
    calls.push({ path: url, options });
    const result = handler(url, options);
    if (result === undefined || result === null) {
      return jsonResponse({ error: { code: "not_found" } }, 404);
    }
    if (typeof result === "string") {
      return { ok: true, status: 200, json: async () => JSON.parse(result), text: async () => result };
    }
    if (result.httpStatus !== undefined) return jsonResponse(result.body ?? {}, result.httpStatus);
    return jsonResponse(result);
  };
  return {
    calls,
    restore() {
      globalThis.fetch = original;
    },
  };
}

/** 按路径前缀分发，路径里带查询串也能命中。 */
export function routes(table) {
  return (path) => {
    for (const [matcher, payload] of table) {
      if (typeof matcher === "function" && matcher(path)) return payload;
      if (typeof matcher === "string" && path.startsWith(matcher)) return payload;
      if (matcher instanceof RegExp && matcher.test(path)) return payload;
    }
    return undefined;
  };
}

/** ctx 的最小实现：渲染用不到的一律给个会记录调用的空函数。 */
export function makeCtx(store, overrides = {}) {
  const calls = { toast: [], navigate: [], openForm: [], confirmSheet: [], reloadCharacters: 0, refreshRoute: 0 };
  const state = store.get();
  const ctx = {
    store,
    state,
    api: {},
    toast: (text, kind = "info") => {
      calls.toast.push({ text, kind });
    },
    openForm: async (options) => {
      calls.openForm.push(options);
      return overrides.formResult ?? null;
    },
    confirmSheet: async (options) => {
      calls.confirmSheet.push(options);
      return overrides.confirmResult ?? true;
    },
    format,
    errors: { message: (error) => String(error?.message ?? error), isAbort: (e) => e?.name === "AbortError" },
    characterName: (character) =>
      character?.display_name || character?.displayName || character?.name || "未命名角色",
    characterDescription: (character) =>
      String(character?.description || character?.persona_doc || "").replace(/\s+/g, " ").trim(),
    characterAvatar: (character) => character?.avatar_url || character?.avatarUrl || "",
    characterByID: (id) => state.characters.find((item) => item.id === id) ?? null,
    activeConversation: () =>
      state.conversations.find((item) => item.id === state.activeConversationID) ?? null,
    route: () => overrides.route ?? { view: "chat", id: null, tab: null, query: {} },
    navigate: (target) => {
      calls.navigate.push(target);
    },
    refreshRoute: () => {
      calls.refreshRoute += 1;
    },
    openChat: (id) => {
      calls.openChat = id;
    },
    reloadCharacters: async () => {
      calls.reloadCharacters += 1;
      return state.characters;
    },
    reloadModels: async () => state.models,
    reloadAiModels: async () => state.aiModels,
    reloadBackends: async () => state.backends,
    reloadPresets: async () => state.presets,
    autoGrow: () => {},
    showOnboarding: () => {},
    ...overrides.ctx,
  };
  return { ctx, calls, store };
}

/** 别把整段文本拿来断言太脆，抽一个「有没有这段字」的判断。 */
export function textOf(node) {
  return node ? node.textContent : "";
}
