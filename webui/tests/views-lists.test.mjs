// 列表类视图：角色、世界、记忆、收件箱。每个都覆盖空 / 一条 / 多条。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as characters from "../assets/views/characters.js";
import * as worlds from "../assets/views/worlds.js";
import * as memory from "../assets/views/memory.js";
import * as inbox from "../assets/views/inbox.js";
import { child, makeCtx, makeView, resetBody, routes, setupDOM, stubFetch } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

// ------------------------------------------------------------------ characters

function characterSection() {
  const section = makeView(document, { tag: "section", id: "view-characters" });
  child(section, { id: "characterDetail" });
  child(section, { id: "characterGrid" });
  const empty = child(section, { tag: "p", id: "charactersEmpty" });
  empty.hidden = true;
  return section;
}

function charactersStore(list) {
  return createStore({ characters: list, currentCharacterID: list[0]?.id ?? null });
}

test("角色：空列表显示空态提示", () => {
  resetBody();
  const section = characterSection();
  const { ctx } = makeCtx(charactersStore([]));
  characters.render(section, ctx);
  assert.equal(section.querySelector("#characterGrid").children.length, 0);
  assert.equal(section.querySelector("#charactersEmpty").hidden, false);
  assert.equal(section.querySelector("#characterDetail").hidden, true);
});

test("角色：一条显示一张卡片，点开走详情路由", () => {
  resetBody();
  const section = characterSection();
  const { ctx, calls } = makeCtx(
    charactersStore([{ id: "c1", display_name: "林晚", description: "夜里写字的女孩" }]),
  );
  characters.render(section, ctx);

  const cards = section.querySelectorAll("#characterGrid .character-card");
  assert.equal(cards.length, 1);
  assert.equal(cards[0].querySelector(".name").textContent, "林晚");
  assert.equal(cards[0].querySelector(".desc").textContent, "夜里写字的女孩");
  assert.equal(cards[0].querySelector(".portrait").textContent, "林");
  assert.equal(section.querySelector("#charactersEmpty").hidden, true);

  cards[0].click();
  assert.deepEqual(calls.navigate[0], { view: "characters", id: "c1", tab: "persona" });
});

test("角色：多条按顺序铺开，没有简介的给默认文案", () => {
  resetBody();
  const section = characterSection();
  const { ctx } = makeCtx(
    charactersStore([
      { id: "c1", display_name: "甲" },
      { id: "c2", display_name: "乙", description: "有简介" },
      { id: "c3", display_name: "丙" },
    ]),
  );
  characters.render(section, ctx);
  const cards = section.querySelectorAll("#characterGrid .character-card");
  assert.equal(cards.length, 3);
  assert.equal(cards[0].querySelector(".desc").textContent, "没有简介");
  assert.equal(cards[1].querySelector(".desc").textContent, "有简介");
});

test("角色：封面图走背景图，初始化用 avatar_url", () => {
  resetBody();
  const section = characterSection();
  const { ctx } = makeCtx(
    charactersStore([{ id: "c1", display_name: "甲", avatar_url: "https://example.test/a.png" }]),
  );
  characters.render(section, ctx);
  const portrait = section.querySelector("#characterGrid .portrait");
  assert.match(portrait.style.backgroundImage, /a\.png/);
});

// ---------------------------------------------------------------------- worlds

test("世界：空列表给新建提示", async () => {
  resetBody();
  const body = child(document.body, { id: "worldsBody" });
  const restore = stubFetch(routes([["/v1/xijian/worlds", { data: [] }]]));
  const { ctx } = makeCtx(createStore({}));
  await worlds.render(body, ctx);
  restore.restore();
  assert.match(body.textContent, /还没有世界/);
});

test("世界：一条显示名字、ID 与当前标记", async () => {
  resetBody();
  const body = child(document.body, { id: "worldsBody" });
  const restore = stubFetch(
    routes([
      [
        "/v1/xijian/worlds",
        { data: [{ id: "w1", name: "雾港", is_active: true, updated_at: 1700000000 }] },
      ],
    ]),
  );
  const { ctx } = makeCtx(createStore({}));
  await worlds.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 1);
  assert.match(rows[0].querySelector(".list-row-title").textContent, /雾港/);
  assert.match(rows[0].querySelector(".list-row-title").textContent, /当前/);
  assert.match(rows[0].querySelector(".list-row-sub").textContent, /ID w1/);
});

test("世界：多条时非当前世界有「设为当前」，详情按钮跳概览页", async () => {
  resetBody();
  const body = child(document.body, { id: "worldsBody" });
  const restore = stubFetch(
    routes([
      [
        "/v1/xijian/worlds",
        {
          data: [
            { id: "w1", name: "雾港", is_active: true, updated_at: 1700000000 },
            { id: "w2", name: "沙城", is_active: false, updated_at: 1700000100 },
          ],
        },
      ],
    ]),
  );
  const { ctx, calls } = makeCtx(createStore({}));
  await worlds.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 2);
  const w2Buttons = rows[1].querySelectorAll(".list-row-actions .button") ?? [];
  const labels = [...w2Buttons].map((node) => node.textContent);
  assert.deepEqual(labels, ["详情", "设为当前", "删除"]);

  rows[1].querySelector(".list-row-actions .button").click();
  assert.deepEqual(calls.navigate[0], { view: "worlds", id: "w2", tab: "overview" });
});

test("世界：接口失败时把原因写在页面上", async () => {
  resetBody();
  const body = child(document.body, { id: "worldsBody" });
  const restore = stubFetch(routes([[/v1\/xijian\/worlds/, { httpStatus: 500, body: { error: { message: "炸了" } } }]]));
  const { ctx } = makeCtx(createStore({}));
  await worlds.render(body, ctx);
  restore.restore();
  assert.match(body.textContent, /世界列表读不出来/);
});

// ---------------------------------------------------------------------- memory

function memoryShell() {
  const section = makeView(document, { tag: "section", id: "view-memory" });
  child(section, { tag: "select", id: "memoryCharacterFilter" });
  child(section, { tag: "input", id: "memorySearch" });
  child(section, { tag: "button", id: "newMemoryButton" });
  const body = child(section, { id: "memoryBody" });
  return { section, body };
}

test("记忆：空列表给提示，角色筛选框填好选项", async () => {
  resetBody();
  const { body } = memoryShell();
  const restore = stubFetch(routes([["/v1/xijian/memory/entries", { data: [] }]]));
  const store = createStore({ characters: [{ id: "c1", display_name: "林晚" }] });
  const { ctx } = makeCtx(store, { route: { view: "memory", id: null, tab: null, query: {} } });
  await memory.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /还没有记忆/);
  const filter = document.querySelector("#memoryCharacterFilter");
  assert.equal(filter.children.length, 2, "全部角色 + 一个角色");
  assert.equal(filter.value, "");
});

test("记忆：一条显示内容、角色名与重要度", async () => {
  resetBody();
  const { body } = memoryShell();
  const restore = stubFetch(
    routes([
      [
        "/v1/xijian/memory/entries",
        {
          data: [
            {
              id: "m1",
              content: "她喜欢在雨里写字",
              character_id: "c1",
              source: "chat",
              importance: 0.8,
              decay_score: 0.93,
              tags: ["雨天"],
            },
          ],
        },
      ],
    ]),
  );
  const store = createStore({ characters: [{ id: "c1", display_name: "林晚" }] });
  const { ctx } = makeCtx(store, { route: { view: "memory", query: {} } });
  await memory.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 1);
  assert.equal(rows[0].querySelector(".list-row-title").textContent, "她喜欢在雨里写字");
  const sub = rows[0].querySelectorAll(".list-row-sub");
  assert.match(sub[0].textContent, /林晚/);
  assert.match(sub[0].textContent, /重要度 0\.80/);
  assert.match(sub[0].textContent, /衰减 0\.93/);
  assert.match(sub[1].textContent, /#雨天/);
});

test("记忆：多条渲染，路由里的 character 变成筛选条件", async () => {
  resetBody();
  const { body } = memoryShell();
  const calls = [];
  const restore = stubFetch((path) => {
    calls.push(path);
    return {
      data: [
        { id: "m1", content: "第一条", character_id: "c1", importance: 0.5 },
        { id: "m2", content: "第二条", character_id: "c1", importance: 0.2 },
      ],
    };
  });
  const store = createStore({ characters: [{ id: "c1", display_name: "林晚" }] });
  const { ctx } = makeCtx(store, { route: { view: "memory", query: { character: "c1" } } });
  await memory.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelectorAll(".memory-list .list-row").length, 2);
  assert.match(calls[0], /character_id=c1/);
  assert.equal(document.querySelector("#memoryCharacterFilter").value, "c1");
});

test("记忆：搜索框防抖后走 /memory/search 并渲染结果", async () => {
  resetBody();
  const { section, body } = memoryShell();
  const seen = [];
  const restore = stubFetch((path, options) => {
    seen.push({ path, body: options.body });
    if (path.startsWith("/v1/xijian/memory/search")) {
      return { data: [{ entry: { id: "m9", content: "搜到的", importance: 0.4 }, score: 0.9 }] };
    }
    return { data: [] };
  });
  const store = createStore({ characters: [] });
  const { ctx } = makeCtx(store, { route: { view: "memory", query: {} } });
  memory.mount(section, ctx);
  await memory.render(body, ctx);

  const search = section.querySelector("#memorySearch");
  search.value = "雨";
  search.dispatchEvent({ type: "input", target: search });
  // mount 里是 280ms 防抖。
  await new Promise((resolve) => setTimeout(resolve, 320));
  restore.restore();

  const last = seen[seen.length - 1];
  assert.match(last.path, /\/v1\/xijian\/memory\/search$/);
  assert.deepEqual(JSON.parse(last.body), { query: "雨", character_id: null, top_k: 50 });
  assert.match(body.textContent, /搜到的/);
});

// ---------------------------------------------------------------------- inbox

function inboxShell() {
  const section = makeView(document, { tag: "section", id: "view-inbox" });
  child(section, { tag: "span", id: "inboxSub" });
  child(section, { tag: "span", id: "inboxBadge" });
  child(section, { tag: "button", id: "refreshInbox" });
  child(section, { tag: "button", id: "scanInboxButton" });
  const body = child(section, { id: "inboxBody" });
  return { section, body };
}

test("收件箱：空列表给提示，角标归零", async () => {
  resetBody();
  const { section, body } = inboxShell();
  const restore = stubFetch(routes([["/v1/xijian/initiated-actions", { data: [] }]]));
  const { ctx } = makeCtx(createStore({ characters: [] }));
  await inbox.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /还没有角色主动发来的消息/);
  assert.equal(document.querySelector("#inboxSub").textContent, "没有待处理");
  assert.equal(document.querySelector("#inboxBadge").hidden, true);
  assert.equal(section.querySelector("#inboxBadge").textContent, "0");
});

test("收件箱：一条待处理显示三个动作与角标", async () => {
  resetBody();
  const { body } = inboxShell();
  const restore = stubFetch(
    routes([
      [
        "/v1/xijian/initiated-actions",
        {
          data: [
            {
              id: "a1",
              character_id: "c1",
              kind: "message",
              status: "pending",
              payload: { text: "在忙吗" },
              triggered_at: 1700000000,
            },
          ],
        },
      ],
    ]),
  );
  const store = createStore({ characters: [{ id: "c1", display_name: "林晚" }] });
  const { ctx } = makeCtx(store);
  await inbox.render(body, ctx);
  restore.restore();

  const row = body.querySelector(".list-row");
  assert.match(row.querySelector(".list-row-title").textContent, /林晚/);
  assert.match(row.querySelector(".list-row-title").textContent, /待处理/);
  assert.match(row.querySelectorAll(".list-row-sub")[0].textContent, /在忙吗/);
  const labels = [...row.querySelectorAll(".list-row-actions .button")].map((node) => node.textContent);
  assert.deepEqual(labels, ["接受", "拒绝", "忽略"]);
  assert.equal(document.querySelector("#inboxSub").textContent, "1 条待处理");
  assert.equal(document.querySelector("#inboxBadge").hidden, false);
});

test("收件箱：多条按时间倒序，已接受的有「去对话」", async () => {
  resetBody();
  const { body } = inboxShell();
  const restore = stubFetch(
    routes([
      [
        "/v1/xijian/initiated-actions",
        {
          data: [
            { id: "a1", character_id: "c1", kind: "message", status: "pending", triggered_at: 100 },
            { id: "a2", character_id: "c2", kind: "voice_call", status: "accepted", triggered_at: 300 },
          ],
        },
      ],
    ]),
  );
  const store = createStore({
    characters: [
      { id: "c1", display_name: "林晚" },
      { id: "c2", display_name: "白鹭" },
    ],
  });
  const { ctx, calls } = makeCtx(store);
  await inbox.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 2);
  assert.match(rows[0].querySelector(".list-row-title").textContent, /白鹭/, "新的在前");
  const actions = [...rows[0].querySelectorAll(".list-row-actions .button")];
  assert.deepEqual(actions.map((node) => node.textContent), ["去对话"]);
  actions[0].click();
  assert.equal(calls.openChat, "c2");
});

test("收件箱：接受动作调接口并重画", async () => {
  resetBody();
  const { body } = inboxShell();
  let responded = null;
  const restore = stubFetch((path, options) => {
    if (path.includes("/respond")) {
      responded = JSON.parse(options.body);
      return { id: "a1", status: "accepted" };
    }
    return {
      data: [
        {
          id: "a1",
          character_id: "c1",
          kind: "message",
          status: "pending",
          payload: { text: "在吗" },
          triggered_at: 100,
        },
      ],
    };
  });
  const store = createStore({ characters: [{ id: "c1", display_name: "林晚" }] });
  const { ctx, calls } = makeCtx(store);
  await inbox.render(body, ctx);
  const accept = body.querySelector(".list-row-actions .button");
  await accept.click();
  // 点击处理是 async，等一轮微任务让它跑完。
  await new Promise((resolve) => setTimeout(resolve, 0));
  restore.restore();

  assert.deepEqual(responded, { user_response: "accepted" });
  assert.deepEqual(calls.toast.map((item) => item.text), ["已接受"]);
});
