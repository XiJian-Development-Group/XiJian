// 外壳启动冒烟：把 index.html 装进假 DOM，让 app.js 完整跑一次 boot。
//
// 目的不是替代浏览器手测，而是把「id 写错、挂载漏了、路由不通」这类问题挡在
// 提交之前：骨架里的每个容器都真的被 app.js 找过一遍、每个视图都真的画过一次。
//
// 假网络在整个文件里一直挂着，不在单个用例结束时撤掉：app.js 的启动是异步的，
// 中途换回真 fetch 会让实时连接的票据请求失败，重连定时器一直排下去，进程不退出。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { installDOM } from "./helpers/fake-dom.mjs";
import { buildDOMFromHTML } from "./helpers/html.mjs";
import { routes, stubFetch } from "./helpers/harness.mjs";

const INDEX_HTML = readFileSync(new URL("../index.html", import.meta.url), "utf8");

const CHARACTER = { id: "c1", display_name: "林晚", description: "夜里写字的女孩" };

const BOOT_ROUTES = routes([
  ["/v1/xijian/ws-ticket", { ticket: "test-ticket" }],
  ["/v1/xijian/web/ping", { version: "2.0.6", api_version: "v1", ok: true, port: 18500 }],
  ["/v1/models", { data: [{ id: "mock/model", name: "Mock 模型" }] }],
  ["/v1/xijian/models", { data: [] }],
  ["/v1/xijian/backends", { data: [] }],
  ["/v1/xijian/characters/c1", CHARACTER],
  ["/v1/xijian/characters", { data: [CHARACTER] }],
  [
    "/v1/xijian/backend-presets",
    {
      data: [
        {
          id: "openai",
          name: "OpenAI",
          group: "intl",
          base_url: "https://api.openai.com/v1",
          model_hint: "gpt-4o-mini",
        },
      ],
    },
  ],
  ["/v1/xijian/sessions", { data: [] }],
  ["/v1/xijian/settings", { onboarding_completed: true }],
  ["/v1/xijian/initiated-actions", { data: [] }],
  ["/v1/xijian/worlds", { data: [] }],
  ["/v1/xijian/memory/entries", { data: [] }],
  ["/v1/xijian/packs", { data: [] }],
  ["/v1/xijian/desktop/pets", { data: [] }],
  ["/v1/xijian/desktop/wallpapers", { data: [] }],
  ["/v1/xijian/config", { httpStatus: 500, body: { error: { message: "没有配置文件" } } }],
  ["/v1/xijian/core/info", { data_path: "/data", log_path: "/logs", config_path: "/config.toml" }],
]);

// 整个文件共用一张假网络表。
const network = stubFetch(BOOT_ROUTES);

// WebSocket 在 node 里不存在；连接器只换票并开会话，这里给个不响应的桩。
class FakeSocket {
  constructor() {
    this.listeners = new Map();
  }
  addEventListener(type, listener) {
    this.listeners.set(type, listener);
  }
  close() {}
}

function installShell(hash = "") {
  const env = installDOM();
  buildDOMFromHTML(INDEX_HTML, env.document);
  if (hash) env.location.hash = hash;
  globalThis.WebSocket = FakeSocket;
  return env;
}

function settle(ms = 30) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

test("app.js 在 index.html 的骨架上启动：无未处理异常、默认落在对话视图", async () => {
  const env = installShell();
  const rejections = [];
  const onRejection = (reason) => rejections.push(reason);
  process.on("unhandledRejection", onRejection);
  try {
    await import("../assets/app.js");
    await settle();
  } finally {
    process.off("unhandledRejection", onRejection);
  }
  const document = env.document;

  assert.deepEqual(rejections, [], `启动过程中有未处理的异常：${rejections.map(String).join("；")}`);

  // 地址栏补上了默认路由，刷新后能回到同一个视图。
  assert.equal(env.location.hash, "#/chat");
  assert.equal(document.querySelector("#view-chat").hidden, false);
  for (const name of ["worlds", "memory", "inbox", "packs", "characters", "desktop", "settings"]) {
    assert.equal(document.querySelector(`#view-${name}`).hidden, true, `${name} 不该同时显示`);
  }

  // 顶栏与侧栏都吃到了真实数据。
  assert.match(document.querySelector("#statusText").textContent, /已连接/);
  assert.equal(document.querySelector("#characterSelect").value, "c1");
  assert.equal(document.querySelector("#modelSelect").value, "mock/model");
  assert.equal(document.querySelector("#emptyChat").hidden, false, "没有会话时显示空态");

  // 没有服务端会话、也没有旧缓存：启动补了一个本地会话，但不该画出消息。
  assert.equal(document.querySelector("#thread").children.length, 0);
  assert.equal(document.querySelector("#recentList").children.length, 1);
  assert.match(document.querySelector("#recentList").children[0].textContent, /林晚/);

  // 引导已经完成过，不该弹出来。
  assert.equal(document.querySelector("#onboarding").hidden, true);
});

test("导航与 hash 路由：点侧栏、改地址都能切视图，⌘K 回到对话", async () => {
  const env = installShell();
  await import("../assets/app.js?nav=1");
  await settle();
  const document = env.document;

  // 点侧栏「记忆」：事件从 nav 冒泡上来，target 是被点的项。
  const memoryNav = document.querySelectorAll(".nav-item").find((node) => node.dataset.view === "memory");
  document
    .querySelector("#nav")
    .dispatchEvent({ type: "click", target: memoryNav, preventDefault() {}, stopPropagation() {} });
  await settle();
  assert.equal(env.location.hash, "#/memory");
  assert.equal(document.querySelector("#view-memory").hidden, false);
  assert.equal(document.querySelector("#view-chat").hidden, true);
  assert.match(document.querySelector("#memoryBody").textContent, /还没有记忆/);

  // 改地址切到设置
  env.location.hash = "#/settings/backends";
  env.window.dispatch("hashchange");
  await settle();
  assert.equal(document.querySelector("#view-settings").hidden, false);
  const categories = document.querySelectorAll("#settingsCategories .settings-category");
  assert.equal(categories.length, 7);
  assert.equal(document.querySelector("#settingsCategorySelect").value, "backends");

  // ⌘K 回到对话并聚焦输入框
  env.window.dispatch("keydown", { metaKey: true, ctrlKey: false, key: "k" });
  await settle();
  assert.equal(env.location.hash, "#/chat");
  assert.equal(document.querySelector("#view-chat").hidden, false);
  assert.equal(document.activeElement?.id, "input");
});

test("角色详情可以靠地址直接打开（刷新不丢位置）", async () => {
  const env = installShell("#/characters/c1/persona");
  await import("../assets/app.js?detail=1");
  await settle();

  const document = env.document;
  assert.equal(document.querySelector("#view-characters").hidden, false);
  const panel = document.querySelector("#characterDetail");
  assert.equal(panel.hidden, false);
  assert.equal(panel.querySelector(".detail-head h2").textContent, "林晚");
  assert.deepEqual(
    [...panel.querySelectorAll(".tab")].map((node) => node.textContent),
    ["人设", "说话方式", "形象", "声音", "记忆", "状态"],
  );
  // 列表也在同一页，详情在上、卡片在下。
  assert.equal(document.querySelectorAll("#characterGrid .character-card").length, 1);
});

// 整个文件跑完后撤掉假网络（进程本来也会退出，这样更干净）。
test.after(() => network.restore());
