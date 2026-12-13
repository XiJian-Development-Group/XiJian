// 会话服务端持久化的前端回归：api.js 的请求形状 + app.js 的同步接线。
// 跑法：node --test webui/tests
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { afterEach } from "node:test";

import { api } from "../assets/api.js";

const originalFetch = globalThis.fetch;
const APP_SOURCE = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
const CHAT_SOURCE = readFileSync(new URL("../assets/views/chat.js", import.meta.url), "utf8");

afterEach(() => {
  globalThis.fetch = originalFetch;
});

/**
 * 替换全局 fetch 并记录调用。responder 返回 { ok, status, json, text }。
 * 替换全局 fetch 并记录每次调用的路径与选项。
 */
function fakeFetch(responder) {
  const calls = [];
  globalThis.fetch = async (path, options = {}) => {
    calls.push({ path, options });
    const result = responder(path, options) ?? {};
    return {
      ok: result.ok ?? true,
      status: result.status ?? 200,
      json: async () => result.json ?? {},
      text: async () => result.text ?? "",
    };
  };
  return calls;
}

test("listSessions builds the filter query and returns the list envelope", async () => {
  const calls = fakeFetch(() => ({ json: { object: "list", data: [{ id: "sess_1" }], has_more: false } }));

  const page = await api.listSessions({ limit: 100, order: "desc", character_id: "char_1", world_id: null });

  assert.equal(calls.length, 1);
  const url = new URL(calls[0].path, "http://localhost");
  assert.equal(url.pathname, "/v1/xijian/sessions");
  assert.equal(url.searchParams.get("limit"), "100");
  assert.equal(url.searchParams.get("order"), "desc");
  assert.equal(url.searchParams.get("character_id"), "char_1");
  assert.equal(url.searchParams.has("world_id"), false);
  assert.equal(calls[0].options.method, undefined);
  assert.equal(page.data[0].id, "sess_1");
});

test("listSessions without filters omits the query string", async () => {
  const calls = fakeFetch(() => ({ json: { object: "list", data: [] } }));

  await api.listSessions();

  assert.equal(calls[0].path, "/v1/xijian/sessions");
});

test("getSession, patchSession and deleteMessage hit the documented paths", async () => {
  const calls = fakeFetch((path) => ({
    status: path.includes("/messages/") ? 204 : 200,
    json: { id: "sess_1" },
  }));

  await api.getSession("sess_1");
  await api.patchSession("sess_1", { title: "新标题" });
  const removed = await api.deleteMessage("sess_1", "msg_1");

  assert.equal(calls[0].path, "/v1/xijian/sessions/sess_1");
  assert.equal(calls[1].path, "/v1/xijian/sessions/sess_1");
  assert.equal(calls[1].options.method, "PATCH");
  assert.deepEqual(JSON.parse(calls[1].options.body), { title: "新标题" });
  assert.equal(calls[2].path, "/v1/xijian/sessions/sess_1/messages/msg_1");
  assert.equal(calls[2].options.method, "DELETE");
  assert.equal(removed, null);
});

test("exportSession reads Markdown text instead of JSON", async () => {
  const calls = fakeFetch(() => ({ text: "# 标题\n\n正文一段" }));

  const markdown = await api.exportSession("sess_1");

  assert.equal(calls[0].path, "/v1/xijian/sessions/sess_1/export");
  assert.match(markdown, /^# 标题/);
  assert.match(markdown, /正文一段/);
});

test("importSessions posts the whole session array", async () => {
  const calls = fakeFetch(() => ({ status: 201, json: { count: 1, skipped: 0 } }));

  const sessions = [{ title: "旧会话", character_id: "char_1", messages: [{ role: "user", content: "你好" }] }];
  const result = await api.importSessions(sessions);

  assert.equal(calls[0].path, "/v1/xijian/sessions/import");
  assert.equal(calls[0].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].options.body), { sessions });
  assert.equal(result.count, 1);
});

test("createSession forwards character and world ids", async () => {
  const calls = fakeFetch(() => ({ status: 201, json: { id: "sess_2" } }));

  const record = await api.createSession("新对话", { character_id: "char_1", world_id: null });

  assert.deepEqual(JSON.parse(calls[0].options.body), {
    title: "新对话",
    character_id: "char_1",
    world_id: null,
  });
  assert.equal(record.id, "sess_2");
});

test("appendMessage only sends the xijian block when one is given", async () => {
  const calls = fakeFetch(() => ({ status: 201, json: { id: "msg_1" } }));

  await api.appendMessage("sess_1", "user", "问一句");
  const xijian = { recall: { entries: [] }, audit: { screened: true } };
  await api.appendMessage("sess_1", "assistant", "答一句", xijian);

  const plain = JSON.parse(calls[0].options.body);
  assert.equal(plain.role, "user");
  assert.equal(plain.content, "问一句");
  assert.equal("xijian" in plain, false);

  const withBlock = JSON.parse(calls[1].options.body);
  assert.deepEqual(withBlock.xijian, xijian);
  assert.equal(calls[1].path, "/v1/xijian/sessions/sess_1/messages");
});

test("failed requests surface the server status", async () => {
  fakeFetch(() => ({ ok: false, status: 404, text: "not found" }));

  await assert.rejects(api.getSession("sess_missing"), /HTTP 404/);
});

test("app.js loads the server session list before falling back to localStorage", () => {
  assert.match(APP_SOURCE, /async function loadRemoteConversations\(/);
  assert.match(APP_SOURCE, /api\.listSessions\(\{ limit: SESSION_PAGE_LIMIT, order: "desc" \}\)/);
  assert.match(APP_SOURCE, /await loadRemoteConversations\(\)/);
  assert.match(APP_SOURCE, /state\.conversations = conversations\.sort/);
});

test("app.js migrates local conversations once and renames the storage key", () => {
  assert.match(APP_SOURCE, /const STORE_MIGRATED = "xijian\.web\.conversations\.migrated"/);
  assert.match(APP_SOURCE, /api\.importSessions\(sessions\)/);
  assert.match(APP_SOURCE, /localStorage\.setItem\(STORE_MIGRATED, raw\)/);
  assert.match(APP_SOURCE, /localStorage\.removeItem\(STORE_CONVERSATIONS\)/);
  // 导入失败时不能动本地数据：removeItem 必须排在 importSessions 之后。
  const importIndex = APP_SOURCE.indexOf("api.importSessions(sessions)");
  const removeIndex = APP_SOURCE.indexOf("localStorage.removeItem(STORE_CONVERSATIONS)");
  assert.ok(importIndex >= 0 && removeIndex > importIndex);
});

test("app.js writes messages to the server after the stream ends, not per delta", () => {
  assert.match(APP_SOURCE, /await flushConversation\(conversation\)/);
  assert.match(APP_SOURCE, /api\.appendMessage\(\s*sessionID,\s*message\.role,\s*message\.content/s);

  const deltaStart = APP_SOURCE.indexOf("onDelta: (delta) =>");
  assert.ok(deltaStart >= 0, "onDelta callback missing");
  const deltaBlock = APP_SOURCE.slice(deltaStart, deltaStart + 320);
  assert.doesNotMatch(deltaBlock, /appendMessage/, "per-delta server writes are forbidden");
});

test("app.js marks unsynced messages in the thread and retries on entry", () => {
  // 「未同步」标记画在对话视图里，重试逻辑留在外壳。
  assert.match(CHAT_SOURCE, /message\.unsynced/);
  assert.match(CHAT_SOURCE, /text: "未同步"/);
  assert.match(APP_SOURCE, /async function retryConversationSync\(/);
  assert.match(APP_SOURCE, /retryConversationSync\(conversation\)/);
});

test("app.js keeps localStorage as the offline fallback", () => {
  assert.match(APP_SOURCE, /function saveConversations\(\) \{/);
  assert.match(APP_SOURCE, /localStorage\.setItem\(STORE_CONVERSATIONS/);
});
