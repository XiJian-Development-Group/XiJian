// app.js 里会话同步的纯逻辑回归：函数体从源码里按花括号配平抠出来，
// 在 vm 里配假 api 跑一遍。跑法：node --test webui/tests
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const APP_SOURCE = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");

/** 按花括号配平从源码里切出一个函数（含 async 头）。 */
function extractFunction(source, name) {
  const marker = `async function ${name}(`;
  const plainMarker = `function ${name}(`;
  let start = source.indexOf(marker);
  if (start < 0) start = source.indexOf(plainMarker);
  assert.ok(start >= 0, `function ${name} not found in app.js`);
  let depth = 0;
  let index = source.indexOf("{", start);
  for (; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    else if (source[index] === "}") {
      depth -= 1;
      if (depth === 0) {
        index += 1;
        break;
      }
    }
  }
  return source.slice(start, index);
}

/** 在隔离上下文里跑一个从 app.js 提取的函数，注入所需的外部依赖。 */
function loadFunction(name, scope = {}) {
  const sandbox = { ...scope };
  vm.createContext(sandbox);
  vm.runInContext(`${extractFunction(APP_SOURCE, name)}\nthis.__fn = ${name};`, sandbox);
  return { fn: sandbox.__fn, sandbox };
}

test("serverSessionToConversation maps the server record to the local shape", () => {
  const { fn } = loadFunction("serverSessionToConversation");
  const conversation = fn({
    id: "sess_1",
    title: "夜晚",
    character_id: "char_1",
    world_id: "world_1",
    updated_at: 1700000000,
    messages: [
      { role: "user", content: "你好" },
      { role: "assistant", content: "在的", xijian: { audit: { screened: true } } },
    ],
  });

  assert.equal(conversation.id, "sess_1");
  assert.equal(conversation.characterID, "char_1");
  assert.equal(conversation.worldID, "world_1");
  assert.equal(conversation.title, "夜晚");
  assert.equal(conversation.syncedCount, 2);
  assert.equal(conversation.onServer, true);
  assert.equal(conversation.updatedAt, 1700000000000);
  assert.deepEqual(JSON.parse(JSON.stringify(conversation.messages)), [
    { role: "user", content: "你好" },
    { role: "assistant", content: "在的", xijian: { audit: { screened: true } } },
  ]);
});

test("mergeUnsyncedTail only re-appends messages the server has not seen", () => {
  const { fn } = loadFunction("mergeUnsyncedTail");
  const conversation = { messages: [{ role: "user", content: "已同步" }], updatedAt: 10, syncedCount: 1 };
  const cached = {
    updatedAt: 20,
    messages: [
      { role: "user", content: "已同步" },
      { role: "assistant", content: "没传上去", unsynced: true },
    ],
  };

  const merged = fn(conversation, cached);

  assert.deepEqual(merged.messages.map((message) => message.content), ["已同步", "没传上去"]);
  assert.equal(merged.messages[1].unsynced, true);
  assert.equal(merged.updatedAt, 20);
});

test("flushConversation writes every pending message exactly once", async () => {
  const writes = [];
  const { fn, sandbox } = loadFunction("flushConversation", {
    syncingConversations: new Set(),
    saveConversations: () => {},
    ensureServerSession: async (conversation) => {
      conversation.onServer = true;
      return "sess_1";
    },
    api: {
      appendMessage: async (sessionID, role, content, xijian) => {
        writes.push({ sessionID, role, content, xijian });
        return { id: `msg_${writes.length}` };
      },
    },
  });

  const conversation = {
    id: "sess_1",
    onServer: true,
    syncedCount: 1,
    messages: [
      { role: "user", content: "第一条" },
      { role: "assistant", content: "第二条" },
      { role: "user", content: "第三条" },
    ],
  };

  const ok = await fn(conversation);

  assert.equal(ok, true);
  assert.equal(writes.length, 2);
  assert.deepEqual(writes.map((write) => write.content), ["第二条", "第三条"]);
  assert.equal(writes[0].sessionID, "sess_1");
  assert.equal(conversation.syncedCount, 3);
  assert.equal(conversation.syncError, "");
  assert.equal(sandbox.syncingConversations.size, 0);
});

test("flushConversation keeps the unsynced tail when a write fails", async () => {
  const writes = [];
  const { fn, sandbox } = loadFunction("flushConversation", {
    syncingConversations: new Set(),
    saveConversations: () => {},
    ensureServerSession: async () => "sess_1",
    api: {
      appendMessage: async (sessionID, role, content) => {
        if (content === "第二条") throw new Error("HTTP 500");
        writes.push(content);
      },
    },
  });

  const conversation = {
    id: "sess_1",
    onServer: true,
    syncedCount: 0,
    messages: [
      { role: "user", content: "第一条" },
      { role: "assistant", content: "第二条" },
      { role: "user", content: "第三条" },
    ],
  };

  const ok = await fn(conversation);

  assert.equal(ok, false);
  assert.deepEqual(writes, ["第一条"]);
  assert.equal(conversation.syncedCount, 1);
  assert.equal(conversation.syncError, "HTTP 500");
  assert.deepEqual(
    conversation.messages.map((message) => Boolean(message.unsynced)),
    [false, true, true]
  );
  assert.equal(sandbox.syncingConversations.size, 0);
});

test("flushConversation is a no-op when everything is already synced", async () => {
  const writes = [];
  const { fn } = loadFunction("flushConversation", {
    syncingConversations: new Set(),
    saveConversations: () => {},
    ensureServerSession: async () => "sess_1",
    api: {
      appendMessage: async () => {
        writes.push("写了一次");
      },
    },
  });

  const ok = await fn({ id: "sess_1", onServer: true, syncedCount: 1, messages: [{ role: "user", content: "旧" }] });

  assert.equal(ok, true);
  assert.deepEqual(writes, []);
});
