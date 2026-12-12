// 记忆视图：筛选、批量操作、单条详情、配置面板、引用记录。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as memory from "../assets/views/memory.js";
import { makeCtx, makeView, resetBody, setupDOM, stubFetch } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

const CONFIG = () => ({
  character_id: "c1",
  max_long_term: 200,
  long_term_importance_min: 0.6,
  max_short_term: 50,
  short_term_decay_rate: 0.05,
  short_term_importance_min: 0.3,
  max_context_tokens: 8000,
  reserve_tokens_for_reply: 2000,
  force_recall_on_history: 1,
  updated_at: 1,
});

const CHARACTERS = [{ id: "c1", display_name: "林晚" }];

function wait(ms = 10) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function makeShell() {
  resetBody();
  return makeView(document, { id: "memoryBody" });
}

function configFields(root) {
  return [...root.querySelectorAll("[data-field]")].filter((node) =>
    String(node.getAttribute("data-field") ?? "").startsWith("config_"),
  );
}

function findByText(root, label) {
  return root.querySelectorAll("button").find((node) => node.textContent === label) ?? null;
}

test("记忆：空列表给提示，三个筛选器都在", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) return { data: [] };
    return undefined;
  });
  const store = createStore({ characters: CHARACTERS });
  const { ctx } = makeCtx(store, { route: { view: "memory", query: {} } });
  await memory.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /还没有记忆/);
  assert.match(body.textContent, /读到 0 条，当前筛选 0 条/);
  assert.equal(body.querySelectorAll(".filter-bar select").length, 3);
  assert.equal(body.querySelectorAll(".row-select").length, 0);
});

test("记忆：一条显示内容、类型、来源与嵌入模型，并给配置面板与引用说明", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return {
        data: [
          {
            id: "m1",
            content: "她喜欢在雨里写字",
            character_id: "c1",
            type: "long",
            source: "dialogue",
            importance: 0.8,
            decay_score: 0.93,
            access_count: 3,
            embedding_model: "bge-small",
            source_ref_id: "msg_1",
            tags: ["雨天"],
          },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/memory/config/")) return CONFIG();
    if (path.startsWith("/v1/xijian/memory/citations")) return undefined; // 404
    return undefined;
  });
  const store = createStore({ characters: CHARACTERS });
  const { ctx } = makeCtx(store, { route: { view: "memory", query: { character: "c1" } } });
  await memory.render(body, ctx);
  await wait();
  restore.restore();

  const row = body.querySelector(".memory-list .list-row");
  assert.match(row.querySelector(".list-row-title").textContent, /她喜欢在雨里写字/);
  const sub = row.querySelector(".list-row-sub").textContent;
  assert.match(sub, /林晚/);
  assert.match(sub, /长期/);
  assert.match(sub, /重要度 0\.80/);
  assert.match(sub, /衰减 0\.93/);
  assert.match(sub, /访问 3 次/);
  assert.match(sub, /嵌入 bge-small/);
  assert.match(body.textContent, /#雨天/);

  const fields = configFields(body);
  assert.equal(fields.length, 11, "八项 + 新增三项都占位");
  assert.match(body.textContent, /长期记忆上限/);
  assert.match(body.textContent, /当前 Core 没有：参与自动整合/);
  assert.match(body.textContent, /当前 Core 还没有引用记录接口/);
});

test("记忆：多条时默认只看正常条目", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return {
        data: [
          { id: "m1", content: "正常的一条", type: "short", source: "manual", importance: 0.4 },
          { id: "m2", content: "归档的一条", type: "long", archived: true, importance: 0.9 },
          { id: "m3", content: "删除的一条", type: "short", deleted_at: 1700000000, importance: 0.2 },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/memory/citations")) return undefined;
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);
  await wait();
  restore.restore();

  assert.equal(body.querySelectorAll(".memory-list .list-row").length, 1);
  assert.match(body.textContent, /正常的一条/);
  assert.doesNotMatch(body.textContent, /归档的一条/);
  assert.match(body.textContent, /读到 3 条，当前筛选 1 条/);
});

test("记忆：批量归档在当前 Core 上明确提示不支持", async () => {
  const body = makeShell();
  let body1 = null;
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "PATCH" && path.includes("/memory/entries/m1")) {
      body1 = JSON.parse(options.body);
      return { id: "m1", content: "一条", type: "short" };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return { data: [{ id: "m1", content: "一条", type: "short", source: "manual", importance: 0.4 }] };
    }
    if (path.startsWith("/v1/xijian/memory/citations")) return undefined;
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  const checkbox = body.querySelector(".row-select");
  checkbox.checked = true;
  checkbox.dispatchEvent({ type: "change", target: checkbox });
  findByText(body, "归档").click();
  await wait();
  restore.restore();

  assert.deepEqual(body1, { archived: true });
  assert.match(body.textContent, /当前 Core 不接受归档字段/);
});

test("记忆：批量提升为长期成功", async () => {
  const body = makeShell();
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "PATCH" && path.includes("/memory/entries/m1")) {
      return { id: "m1", content: "一条", type: "long" };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return { data: [{ id: "m1", content: "一条", type: "short", importance: 0.5 }] };
    }
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  const checkbox = body.querySelector(".row-select");
  checkbox.checked = true;
  checkbox.dispatchEvent({ type: "change", target: checkbox });
  findByText(body, "提升为长期").click();
  await wait();
  restore.restore();

  assert.match(body.textContent, /已处理 1 条/);
});

test("记忆：批量删除走 DELETE，并给出条数", async () => {
  const body = makeShell();
  const deleted = [];
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "DELETE" && path.includes("/memory/entries/m1")) {
      deleted.push(path);
      return { httpStatus: 204, body: {} };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return { data: [{ id: "m1", content: "一条", importance: 0.5 }] };
    }
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  const checkbox = body.querySelector(".row-select");
  checkbox.checked = true;
  checkbox.dispatchEvent({ type: "change", target: checkbox });
  findByText(body, "删除").click();
  await wait();
  restore.restore();

  assert.equal(deleted.length, 1);
  assert.match(body.textContent, /已删除 1 条/);
});

test("记忆：单条详情给衰减分、访问次数、来源引用与嵌入模型", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return {
        data: [
          {
            id: "m1",
            content: "她记得那天下了雨",
            type: "short",
            source: "dialogue",
            importance: 0.7,
            decay_score: 0.456,
            access_count: 3,
            embedding_model: "bge-small",
            source_ref_id: "msg_9",
            visibility: "private",
            created_at: 1700000000,
          },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/memory/citations")) return undefined;
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  findByText(body, "详情").click();
  await wait();
  restore.restore();

  const dialog = document.querySelector("dialog");
  assert.ok(dialog, "详情浮层打开");
  assert.match(dialog.textContent, /记忆详情/);
  assert.match(dialog.textContent, /衰减分/);
  assert.match(dialog.textContent, /0\.456/);
  assert.match(dialog.textContent, /访问次数/);
  assert.match(dialog.textContent, /来源引用/);
  assert.match(dialog.textContent, /msg_9/);
  assert.match(dialog.textContent, /嵌入模型/);
  assert.match(dialog.textContent, /bge-small/);
  assert.match(dialog.textContent, /当前 Core 还没有引用记录接口/);
});

test("记忆：地址里的 entry 直接打开对应详情", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return { data: [{ id: "m9", content: "从角色详情跳来的", importance: 0.5 }] };
    }
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: { character: "c1", entry: "m9" } },
  });
  await memory.render(body, ctx);
  await wait();
  restore.restore();

  const dialog = document.querySelector("dialog");
  assert.ok(dialog);
  assert.match(dialog.textContent, /从角色详情跳来的/);
});

test("记忆：配置面板保存八项，新增三项不写入", async () => {
  const body = makeShell();
  let saved = null;
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "PUT" && path.includes("/memory/config/c1")) {
      saved = JSON.parse(options.body);
      return { ...CONFIG(), ...saved };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) return { data: [] };
    if (path.startsWith("/v1/xijian/memory/config/")) return CONFIG();
    if (path.startsWith("/v1/xijian/memory/citations")) return undefined;
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: { character: "c1" } },
  });
  await memory.render(body, ctx);

  body.querySelector('[data-field="config_max_long_term"] input').value = "300";
  findByText(body, "保存配置").click();
  await wait();
  restore.restore();

  assert.equal(saved.max_long_term, 300);
  assert.deepEqual(Object.keys(saved).sort(), [
    "force_recall_on_history",
    "long_term_importance_min",
    "max_context_tokens",
    "max_long_term",
    "max_short_term",
    "reserve_tokens_for_reply",
    "short_term_decay_rate",
    "short_term_importance_min",
  ]);
  assert.match(body.textContent, /已保存/);
});

test("记忆：配置保存失败时就地显示原因", async () => {
  const body = makeShell();
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "PUT" && path.includes("/memory/config/c1")) {
      return { httpStatus: 400, body: { error: { message: "值超出范围" } } };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) return { data: [] };
    if (path.startsWith("/v1/xijian/memory/config/")) return CONFIG();
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: { character: "c1" } },
  });
  await memory.render(body, ctx);

  body.querySelector('[data-field="config_max_long_term"] input').value = "350";
  findByText(body, "保存配置").click();
  await wait();
  restore.restore();

  assert.match(body.querySelector(".form-status.error").textContent, /保存失败/);
  assert.match(body.textContent, /值超出范围/);
  // 保存失败时界面停在用户刚改的值上，不回退成服务端旧值。
  assert.equal(body.querySelector('[data-field="config_max_long_term"] input').value, "350");
});

test("记忆：整合按钮把任务入队", async () => {
  const body = makeShell();
  let posted = null;
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "POST" && path.endsWith("/memory/consolidate")) {
      posted = JSON.parse(options.body);
      return { job_id: "job_1", status: "queued" };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) return { data: [] };
    if (path.startsWith("/v1/xijian/memory/config/")) return CONFIG();
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: { character: "c1" } },
  });
  await memory.render(body, ctx);

  findByText(body, "整合记忆").click();
  await wait();
  restore.restore();

  assert.deepEqual(posted, { character_id: "c1" });
  assert.match(body.textContent, /已入队（任务 job_1）/);
});

test("记忆：遗忘走 forget 接口", async () => {
  const body = makeShell();
  let posted = null;
  const restore = stubFetch((path, options = {}) => {
    if (options.method === "POST" && path.endsWith("/memory/forget")) {
      posted = JSON.parse(options.body);
      return { forgotten: 1, by: "ids" };
    }
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return { data: [{ id: "m1", content: "一条", importance: 0.4 }] };
    }
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  const checkbox = body.querySelector(".row-select");
  checkbox.checked = true;
  checkbox.dispatchEvent({ type: "change", target: checkbox });
  findByText(body, "遗忘").click();
  await wait();
  restore.restore();

  assert.deepEqual(posted, { entry_ids: ["m1"] });
  assert.match(body.textContent, /已遗忘 1 条/);
});

test("记忆：读列表失败时显示原因", async () => {
  const body = makeShell();
  const restore = stubFetch(() => ({ httpStatus: 500, body: { error: { message: "数据库坏了" } } }));
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /记忆读不出来/);
  assert.match(body.textContent, /数据库坏了/);
});

test("记忆：类型 / 状态 / 来源筛选都在客户端生效", async () => {
  const body = makeShell();
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return {
        data: [
          { id: "m1", content: "短期对话", type: "short", source: "dialogue", importance: 0.4 },
          { id: "m2", content: "长期手动", type: "long", source: "manual", importance: 0.7 },
          { id: "m3", content: "长期归档", type: "long", archived: true, importance: 0.9 },
          { id: "m4", content: "短期删除", type: "short", deleted_at: 1700000000 },
        ],
      };
    }
    return undefined;
  });
  const { ctx } = makeCtx(createStore({ characters: CHARACTERS }), {
    route: { view: "memory", query: {} },
  });
  await memory.render(body, ctx);

  const setFilter = async (label, value) => {
    const select = body.querySelector(`[aria-label="${label}"]`);
    select.value = value;
    select.dispatchEvent({ type: "change", target: select });
    await wait();
  };

  assert.equal(body.querySelectorAll(".memory-list .list-row").length, 2, "默认只有正常条目");

  await setFilter("记忆类型", "long");
  let rows = body.querySelectorAll(".memory-list .list-row");
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /长期手动/);

  await setFilter("记忆类型", "");
  await setFilter("记忆状态", "deleted");
  rows = body.querySelectorAll(".memory-list .list-row");
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /短期删除/);

  await setFilter("记忆状态", "archived");
  rows = body.querySelectorAll(".memory-list .list-row");
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /长期归档/);

  await setFilter("记忆状态", "all");
  await setFilter("记忆来源", "dialogue");
  rows = body.querySelectorAll(".memory-list .list-row");
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /短期对话/);
  restore.restore();
});
