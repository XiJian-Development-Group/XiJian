// core/ 基础设施的单元测试：store、router、format、errors、presets、dom。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore, shallowEqual } from "../assets/core/store.js";
import { DETAIL_VIEWS, TABS, VIEWS, createRouter, parseRoute, routeHash } from "../assets/core/router.js";
import {
  formatClock,
  formatCurrency,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTime,
} from "../assets/core/format.js";
import { describeError, errorMessage, isAbort } from "../assets/core/errors.js";
import { presetByBaseURL, presetByID, presetGroups, presetOptions } from "../assets/core/presets.js";
import {
  asList,
  badge,
  button,
  clear,
  el,
  emptyNote,
  groupTitle,
  keyedRow,
  listRow,
  settingsRow,
  svg,
  toast,
} from "../assets/core/dom.js";
import { installDOM } from "./helpers/fake-dom.mjs";

const env = installDOM();
const { document } = env;

function resetDocument() {
  document.body.childNodes = [];
}

// --------------------------------------------------------------------- store

test("store.get 返回内部对象本身，set 合并进同一个引用", () => {
  const store = createStore({ a: 1, b: 2 });
  const state = store.get();
  store.set({ b: 3, c: 4 });
  assert.equal(store.get(), state);
  assert.deepEqual({ ...store.get() }, { a: 1, b: 3, c: 4 });
});

test("selector 结果没变就不触发订阅", () => {
  const store = createStore({ count: 0, other: 0 });
  const seen = [];
  store.subscribe((state) => state.count, (value) => seen.push(value));
  store.set({ other: 1 });
  assert.deepEqual(seen, []);
  store.set({ count: 1 });
  store.set({ count: 1 });
  assert.deepEqual(seen, [1]);
});

test("selector 返回数组时按浅比较判断变化", () => {
  const store = createStore({ items: [] });
  let runs = 0;
  store.subscribe((state) => state.items, () => {
    runs += 1;
  });
  store.set({ items: [] });
  assert.equal(runs, 0, "同内容的空数组不该触发");
  store.set({ items: ["a"] });
  assert.equal(runs, 1);
  store.set({ items: ["a"] });
  assert.equal(runs, 1, "同内容数组不该触发");
  store.set({ items: ["a", "b"] });
  assert.equal(runs, 2);
});

test("退订之后不再收到通知", () => {
  const store = createStore({ n: 0 });
  let runs = 0;
  const off = store.subscribe((state) => state.n, () => {
    runs += 1;
  });
  store.set({ n: 1 });
  off();
  store.set({ n: 2 });
  assert.equal(runs, 1);
});

test("batch 期间的修改只在结束时通知一次", () => {
  const store = createStore({ a: 0, b: 0 });
  const seen = [];
  store.subscribe((state) => state.a, (value) => seen.push(value));
  store.batch(() => {
    store.set({ a: 1 });
    store.set({ a: 2 });
  });
  assert.deepEqual(seen, [2]);
});

test("就地改过 state 之后 refresh 能补一次通知", () => {
  const store = createStore({ list: [] });
  let runs = 0;
  store.subscribe((state) => state.list, () => {
    runs += 1;
  });
  store.get().list = ["就地改的"];
  assert.equal(runs, 0);
  store.refresh();
  assert.equal(runs, 1);
});

test("shallowEqual 的边界", () => {
  assert.equal(shallowEqual(1, 1), true);
  assert.equal(shallowEqual([1, 2], [1, 2]), true);
  assert.equal(shallowEqual([1, 2], [2, 1]), false);
  assert.equal(shallowEqual({ a: 1 }, { a: 1 }), true);
  assert.equal(shallowEqual({ a: 1 }, { a: 2 }), false);
  assert.equal(shallowEqual({ a: 1 }, { a: 1, b: 2 }), false);
  assert.equal(shallowEqual(null, {}), false);
});

// -------------------------------------------------------------------- router

test("parseRoute 认得出八个视图与详情子页", () => {
  assert.deepEqual(
    { view: parseRoute("").view, tab: parseRoute("").tab },
    { view: "chat", tab: null },
  );
  assert.equal(parseRoute("#/chat").view, "chat");
  for (const view of VIEWS) assert.equal(parseRoute(`#/${view}`).view, view);

  const detail = parseRoute("#/characters/char_1/assets");
  assert.equal(detail.view, "characters");
  assert.equal(detail.id, "char_1");
  assert.equal(detail.tab, "assets");

  const world = parseRoute("#/worlds/w1/npcs");
  assert.equal(world.id, "w1");
  assert.equal(world.tab, "npcs");
});

test("parseRoute 把认不出的视图与 tab 退回默认值", () => {
  const unknown = parseRoute("#/nope/x");
  assert.equal(unknown.view, "chat");
  assert.equal(unknown.unknown, "nope");

  const badTab = parseRoute("#/characters/c1/not-a-tab");
  assert.equal(badTab.tab, TABS.characters[0]);

  // 没有 id 的详情视图不带 tab，避免渲染出半截子页。
  const noId = parseRoute("#/characters");
  assert.equal(noId.id, null);
  assert.equal(noId.tab, null);
  assert.deepEqual(DETAIL_VIEWS, ["characters", "worlds"]);

  // 设置页的 tab 不依赖 id。
  assert.equal(parseRoute("#/settings/backends").tab, "backends");
  assert.equal(parseRoute("#/settings").tab, "connection");
});

test("parseRoute 读查询串并做解码", () => {
  const route = parseRoute("#/memory?character=char%2F1&x=2");
  assert.equal(route.view, "memory");
  assert.deepEqual(route.query, { character: "char/1", x: "2" });
});

test("routeHash 与 parseRoute 互为反函数（对合法路由）", () => {
  const cases = [
    { view: "chat" },
    { view: "characters", id: "c1", tab: "assets" },
    { view: "worlds", id: "w1", tab: "events" },
    { view: "settings", tab: "core" },
    { view: "memory", query: { character: "c1" } },
  ];
  for (const route of cases) {
    const hash = routeHash(route);
    const parsed = parseRoute(hash);
    assert.equal(parsed.view, route.view, hash);
    assert.equal(parsed.id ?? null, route.id ?? null, hash);
    assert.equal(parsed.tab ?? null, route.tab ?? null, hash);
  }
  assert.equal(routeHash({ view: "characters", id: "c1" }), "#/characters/c1/persona");
  assert.equal(routeHash({ view: "characters", id: "c1", tab: "bogus" }), "#/characters/c1/persona");
});

function fakeWindow(hash = "") {
  const listeners = new Map();
  return {
    location: { hash },
    history: {
      replaced: null,
      replaceState(_state, _title, url) {
        this.replaced = url;
      },
    },
    addEventListener(type, listener) {
      listeners.set(type, listener);
    },
    removeEventListener(type) {
      listeners.delete(type);
    },
    fire(type) {
      listeners.get(type)?.();
    },
  };
}

test("router.start 在没有 hash 时补默认路由，刷新后落在同一个视图", () => {
  const win = fakeWindow("");
  const seen = [];
  const router = createRouter({ win, onChange: (route) => seen.push(route.view) });
  router.start();
  assert.equal(win.history.replaced, "#/chat");
  assert.deepEqual(seen, ["chat"]);

  const deep = fakeWindow("#/worlds/w1/npcs");
  const routesSeen = [];
  const router2 = createRouter({ win: deep, onChange: (route) => routesSeen.push(route) });
  router2.start();
  assert.deepEqual(routesSeen.map((route) => route.view), ["worlds"]);
  assert.equal(routesSeen[0].tab, "npcs");
});

test("router.navigate 改地址并只通知一次，hashchange 也能推进", () => {
  const win = fakeWindow("#/chat");
  const seen = [];
  const router = createRouter({ win, onChange: (route) => seen.push(`${route.view}:${route.id ?? ""}`) });
  router.start();
  seen.length = 0;

  router.navigate({ view: "characters", id: "c1", tab: "persona" });
  assert.equal(win.location.hash, "#/characters/c1/persona");
  assert.deepEqual(seen, ["characters:c1"]);

  // 浏览器随后会派发 hashchange，同一地址不该重复通知视图。
  win.fire("hashchange");
  assert.deepEqual(seen, ["characters:c1"]);

  win.location.hash = "#/inbox";
  win.fire("hashchange");
  assert.deepEqual(seen, ["characters:c1", "inbox:"]);
});

// -------------------------------------------------------------------- format

test("formatTime 当天只给时刻，跨天带月日", () => {
  const now = new Date();
  const today = Math.floor(now.getTime() / 1000);
  assert.match(formatTime(today), /^\d{2}:\d{2}$/);

  const old = Math.floor(Date.now() / 1000) - 86400 * 3;
  assert.match(formatTime(old), /^\d{1,2}月\d{1,2}日 \d{2}:\d{2}$/);

  assert.equal(formatTime(0), "");
  assert.equal(formatTime(undefined), "");
});

test("formatClock 把从零点起的分钟数写成 HH:MM", () => {
  assert.equal(formatClock(0), "00:00");
  assert.equal(formatClock(510), "08:30");
  assert.equal(formatClock(1439), "23:59");
  assert.equal(formatClock(1440), "00:00");
  assert.equal(formatClock("bad"), "—");
});

test("数值、百分比、货币、相对时间都有兜底", () => {
  assert.equal(formatNumber(12345), "12,345");
  assert.equal(formatNumber(1.239, { digits: 2 }), "1.24");
  assert.equal(formatNumber(Number.NaN), "—");
  assert.equal(formatPercent(0.256), "26%");
  assert.equal(formatPercent(56), "56%");
  assert.equal(formatPercent("x"), "—");
  assert.match(formatCurrency(12.5), /12\.50/);
  assert.equal(formatCurrency("x"), "—");

  const now = Date.now();
  assert.equal(formatRelative(Math.floor(now / 1000) - 10), "刚刚");
  assert.equal(formatRelative(Math.floor(now / 1000) - 180), "3 分钟前");
  assert.equal(formatRelative(Math.floor(now / 1000) - 7200), "2 小时前");
});

// -------------------------------------------------------------------- errors

test("errors 把任意异常收成一句人话", () => {
  assert.equal(errorMessage(new Error("HTTP 500")), "HTTP 500");
  assert.equal(errorMessage("直说"), "直说");
  assert.equal(errorMessage(null, "操作失败"), "操作失败");
  assert.equal(describeError(new Error("HTTP 401"), { action: "保存" }), "保存：HTTP 401");
  assert.equal(describeError({}, {}), "操作失败");
  const abort = new Error("aborted");
  abort.name = "AbortError";
  assert.equal(isAbort(abort), true);
  assert.equal(isAbort(new Error("x")), false);
});

// ------------------------------------------------------------------- presets

const PRESETS = [
  { id: "local", name: "本地", group: "local", base_url: "http://127.0.0.1:11434/v1", model_hint: "qwen" },
  { id: "cn1", name: "国内甲", group: "cn", base_url: "https://api.cn1.example/v1", model_hint: "m1" },
  { id: "intl1", name: "国际甲", group: "intl", base_url: "https://api.intl.example/v1", model_hint: "m2" },
];

test("presetByID / presetByBaseURL 忽略结尾斜杠", () => {
  assert.equal(presetByID(PRESETS, "cn1").name, "国内甲");
  assert.equal(presetByID(PRESETS, "missing"), null);
  assert.equal(presetByBaseURL(PRESETS, "https://api.cn1.example/v1/").id, "cn1");
  assert.equal(presetByBaseURL(PRESETS, ""), null);
  assert.equal(presetByBaseURL(PRESETS, "https://nope.example"), null);
});

test("presetOptions 按国际 / 国内 / 本地排序并以自定义结尾", () => {
  const options = presetOptions(PRESETS);
  assert.deepEqual(options.map((option) => option.value), ["intl1", "cn1", "local", "custom"]);
  assert.deepEqual(
    presetGroups(PRESETS).map((group) => group.group),
    ["intl", "cn", "local"],
  );
});

// ----------------------------------------------------------------------- dom

test("el 处理 class / text / dataset / 事件 / 子节点", () => {
  const clicked = [];
  const node = el(
    "div",
    {
      class: "a b",
      dataset: { role: "row" },
      title: "标题",
      onClick: () => clicked.push("hit"),
    },
    el("span", { text: "第一段" }),
    "纯文本",
    null,
    false,
  );
  assert.equal(node.tagName, "DIV");
  assert.equal(node.className, "a b");
  assert.equal(node.getAttribute("title"), "标题");
  assert.equal(node.dataset.role, "row");
  assert.equal(node.textContent, "第一段纯文本");
  node.click();
  assert.deepEqual(clicked, ["hit"]);
});

test("clear 清空子节点，innerHTML 赋值也清空子节点", () => {
  const node = el("div", {}, el("span", { text: "x" }));
  assert.equal(node.children.length, 1);
  clear(node);
  assert.equal(node.children.length, 0);
  assert.equal(node.textContent, "");

  node.append(el("span", { text: "y" }));
  node.innerHTML = "<b>粗</b>";
  assert.equal(node.children.length, 0, "innerHTML 赋值必须替换子节点");
  assert.match(node.innerHTML, /粗/);
});

test("svg 走 createElementNS，路径一条一个 path", () => {
  const icon = svg(["M0 0", "M1 1"]);
  assert.equal(icon.namespaceURI, "http://www.w3.org/2000/svg");
  assert.equal(icon.children.length, 2);
  assert.equal(icon.children[0].tagName, "PATH");
  assert.equal(icon.getAttribute("aria-hidden"), "true");
});

test("asList 兼容数组、data、items 三种形状", () => {
  assert.deepEqual(asList([1]), [1]);
  assert.deepEqual(asList({ data: [2] }), [2]);
  assert.deepEqual(asList({ items: [3] }), [3]);
  assert.deepEqual(asList(null), []);
  assert.deepEqual(asList({ data: "no" }), []);
});

test("badge / button / groupTitle / emptyNote 的类名与文案", () => {
  assert.equal(badge("当前", "active").className, "badge active");
  assert.equal(button("保存", () => {}, "primary").className, "button primary");
  assert.equal(button("保存", () => {}).className, "button");
  assert.equal(groupTitle("分组").className, "group-title");
  assert.equal(emptyNote("空").className, "empty-note");
});

test("listRow 与 settingsRow 的结构固定", () => {
  const row = listRow({
    title: "标题",
    subtitle: "副标题",
    badges: [badge("标签")],
    actions: [button("动作", () => {})],
  });
  assert.equal(row.className, "list-row");
  assert.equal(row.querySelector(".list-row-title").textContent, "标题标签");
  assert.equal(row.querySelector(".list-row-sub").textContent, "副标题");
  assert.equal(row.querySelectorAll(".list-row-actions .button").length, 1);

  const settings = settingsRow("名字", "说明", [button("去", () => {})]);
  assert.equal(settings.querySelector(".list-row-title").textContent, "名字");
  assert.equal(settings.querySelector(".list-row-sub").textContent, "说明");

  const keyed = keyedRow("键", "值");
  assert.equal(keyed.querySelector(".k").textContent, "键");
  assert.equal(keyed.querySelector(".v").textContent, "值");
});

test("toast 把同一条文案合并，不刷屏", () => {
  resetDocument();
  const stack = el("div", { id: "toastStack" });
  document.body.append(stack);
  toast("已保存");
  toast("已保存");
  toast("失败了", "error");
  assert.equal(stack.children.length, 2);
  assert.equal(stack.children[0].dataset.count, "2");
  assert.equal(stack.children[1].className, "toast error");
});
