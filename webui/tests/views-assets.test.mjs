// 资源包、桌面、设置三个视图：空 / 一条 / 多条，以及各自的表单与控制项。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as packs from "../assets/views/packs.js";
import * as desktop from "../assets/views/desktop.js";
import * as settings from "../assets/views/settings.js";
import { child, makeCtx, makeView, resetBody, routes, setupDOM, stubFetch } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

// ----------------------------------------------------------------------- packs

function packsShell() {
  const section = makeView(document, { tag: "section", id: "view-packs" });
  child(section, { tag: "button", id: "installPackButton" });
  child(section, { tag: "button", id: "rescanPacksButton" });
  const body = child(section, { id: "packsBody" });
  return { section, body };
}

test("资源包：空列表提示安装位置", async () => {
  resetBody();
  const { body } = packsShell();
  const restore = stubFetch(() => ({ data: [] }));
  const { ctx } = makeCtx(createStore({}));
  await packs.render(body, ctx);
  restore.restore();
  assert.match(body.textContent, /还没有安装资源包/);
});

test("资源包：一条显示名字与版本徽章", async () => {
  resetBody();
  const { body } = packsShell();
  const restore = stubFetch(() => ({
    data: [{ package_id: "pack_1", name: "雾港角色包", version: "1.2.0", kind: "character" }],
  }));
  const { ctx } = makeCtx(createStore({}));
  await packs.render(body, ctx);
  restore.restore();

  const row = body.querySelector(".list-row");
  assert.match(row.querySelector(".list-row-title").textContent, /雾港角色包/);
  assert.match(row.querySelector(".list-row-title").textContent, /1\.2\.0/);
  assert.match(row.querySelector(".list-row-sub").textContent, /pack_1/);
  assert.deepEqual(
    [...row.querySelectorAll(".list-row-actions .button")].map((node) => node.textContent),
    ["卸载"],
  );
});

test("资源包：多条渲染，卸载要确认后调接口", async () => {
  resetBody();
  const { body } = packsShell();
  let uninstalled = null;
  const restore = stubFetch((path, options) => {
    if (options.method === "DELETE") {
      uninstalled = path;
      return { ok: true };
    }
    return {
      data: [
        { package_id: "pack_1", name: "甲", version: "1.0.0" },
        { package_id: "pack_2", name: "乙", version: "2.0.0" },
        { package_id: "pack_3", name: "丙", version: "3.0.0" },
      ],
    };
  });
  const { ctx, calls } = makeCtx(createStore({}), { confirmResult: true });
  await packs.render(body, ctx);
  assert.equal(body.querySelectorAll(".list-row").length, 3);
  body.querySelectorAll(".list-row")[1].querySelector(".button").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  restore.restore();

  assert.deepEqual(calls.confirmSheet.map((item) => item.title), ["卸载「乙」？"]);
  assert.match(uninstalled, /packs\/pack_2$/);
});

test("资源包：安装浮层有文件选择、路径输入与安装按钮", () => {
  resetBody();
  const { section } = packsShell();
  const { ctx } = makeCtx(createStore({}));
  packs.mount(section, ctx);
  section.querySelector("#installPackButton").click();

  const dialog = document.body.querySelector("dialog.sheet");
  assert.ok(dialog, "点安装要打开浮层");
  assert.equal(dialog.querySelector("h2").textContent, "安装资源包");
  assert.equal(dialog.querySelectorAll("input[type]").length >= 1, true);
  const labels = [...dialog.querySelectorAll(".field label")].map((node) => node.textContent);
  assert.deepEqual(labels, ["归档文件", "服务器路径"]);
  dialog.querySelector(".sheet-foot .button").click();
});

// --------------------------------------------------------------------- desktop

function desktopShell() {
  const section = makeView(document, { tag: "section", id: "view-desktop" });
  child(section, { tag: "button", id: "addPetButton" });
  child(section, { tag: "button", id: "addWallpaperButton" });
  const body = child(section, { id: "desktopBody" });
  return { section, body };
}

test("桌面：没有桌宠与壁纸时给两段说明", async () => {
  resetBody();
  const { body } = desktopShell();
  const restore = stubFetch((path) => (path.includes("pets") ? { data: [] } : { data: [] }));
  const { ctx } = makeCtx(createStore({ characters: [] }));
  await desktop.render(body, ctx);
  restore.restore();

  const groups = [...body.querySelectorAll(".group-title")].map((node) => node.textContent);
  assert.deepEqual(groups, ["桌宠", "壁纸"]);
  assert.match(body.textContent, /还没有桌宠/);
  assert.match(body.textContent, /还没有壁纸/);
});

test("桌面：一条在桌面上的桌宠给「收起」，壁纸显示图片路径", async () => {
  resetBody();
  const { body } = desktopShell();
  const restore = stubFetch((path) => {
    if (path.includes("pets")) {
      return { data: [{ id: "pet_1", character_id: "c1", is_active: true }] };
    }
    return { data: [{ id: "wp_1", character_id: "c1", is_active: true, env_settings: { image_path: "/tmp/a.jpg" } }] };
  });
  const { ctx } = makeCtx(createStore({ characters: [{ id: "c1", display_name: "林晚" }] }));
  await desktop.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 2);
  assert.equal(rows[0].querySelector(".list-row-title").textContent, "林晚");
  assert.equal(rows[0].querySelector(".list-row-sub").textContent, "在桌面上");
  assert.deepEqual(
    [...rows[0].querySelectorAll(".text-button")].map((node) => node.textContent),
    ["收起", "删除"],
  );
  assert.equal(rows[1].querySelector(".list-row-sub").textContent, "/tmp/a.jpg");
});

test("桌面：多条桌宠与壁纸分别渲染", async () => {
  resetBody();
  const { body } = desktopShell();
  const restore = stubFetch((path) => {
    if (path.includes("pets")) {
      return {
        data: [
          { id: "pet_1", character_id: "c1", is_active: false },
          { id: "pet_2", character_id: "c2", is_active: true },
        ],
      };
    }
    return {
      data: [
        { id: "wp_1", character_id: "c1", is_active: true, env_settings: { image_path: "/tmp/a.jpg" } },
        { id: "wp_2", character_id: "c2", is_active: false, env_settings: {} },
      ],
    };
  });
  const { ctx } = makeCtx(
    createStore({
      characters: [
        { id: "c1", display_name: "林晚" },
        { id: "c2", display_name: "白鹭" },
      ],
    }),
  );
  await desktop.render(body, ctx);
  restore.restore();

  const rows = body.querySelectorAll(".list-row");
  assert.equal(rows.length, 4);
  assert.equal(rows[0].querySelector(".list-row-sub").textContent, "未显示");
  assert.equal(rows[0].querySelector(".text-button").textContent, "显示");
  assert.equal(rows[3].querySelector(".list-row-sub").textContent, "未设置图片");
});

test("桌面：桌宠显示失败时把 Agent 的原因说出来", async () => {
  resetBody();
  const { body } = desktopShell();
  const restore = stubFetch((path) => {
    if (path.includes("activate")) return { id: "pet_1", desktop: { shown: false, reason: "agent_down" } };
    if (path.includes("pets")) return { data: [{ id: "pet_1", character_id: "c1", is_active: false }] };
    return { data: [] };
  });
  const { ctx, calls } = makeCtx(createStore({ characters: [{ id: "c1", display_name: "林晚" }] }));
  await desktop.render(body, ctx);
  body.querySelector(".list-row .text-button").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  restore.restore();

  const errorToasts = calls.toast.filter((item) => item.kind === "error");
  assert.equal(errorToasts.length, 1);
  assert.match(errorToasts[0].text, /Agent 没有运行/);
});

// -------------------------------------------------------------------- settings

function settingsShell() {
  const section = makeView(document, { tag: "section", id: "view-settings" });
  child(section, { id: "settingsURL" });
  child(section, { id: "settingsVersion" });
  child(section, { id: "settingsModel" });
  const nav = child(section, { id: "settingsCategories" });
  child(section, { tag: "select", id: "settingsCategorySelect" });
  const panes = {};
  for (const name of settings.SETTINGS_CATEGORIES) {
    const pane = child(section, { classes: ["settings-pane"] });
    pane.dataset.pane = name.id;
    pane.hidden = true;
    panes[name.id] = pane;
  }
  child(panes.backends, { id: "settingsBackends" });
  child(panes.models, { id: "settingsModels" });
  child(panes.core, { id: "settingsCore" });
  child(panes.core, { id: "coreGroupsNav" });
  child(panes.data, { id: "settingsDataPath" });
  child(panes.data, { id: "settingsLogPath" });
  child(panes.data, { id: "settingsConfigPath" });
  child(panes.appearance, { tag: "select", id: "languageSelect" });
  child(panes.help, { id: "settingsAboutVersion" });
  child(panes.help, { id: "settingsAboutApi" });
  child(panes.connection, { id: "restartStatus" });
  child(panes.connection, { tag: "button", id: "restartCoreButton" });
  return { section, panes, nav };
}

function settingsStore(overrides = {}) {
  return createStore({
    backends: [],
    aiModels: [],
    models: [],
    presets: [],
    version: "2.0.6",
    apiVersion: "1",
    ...overrides,
  });
}

test("设置：分类导航按七个分类铺开，当前分类高亮", async () => {
  resetBody();
  const { section, nav } = settingsShell();
  const restore = stubFetch(() => ({ httpStatus: 404 }));
  const { ctx } = makeCtx(settingsStore(), { route: { view: "settings", tab: "connection" } });
  await settings.render(section, ctx);
  restore.restore();

  const buttons = nav.querySelectorAll(".settings-category");
  assert.equal(buttons.length, 7);
  assert.deepEqual(
    buttons.map((node) => node.textContent),
    ["连接与更新", "AI 后端", "模型", "Core 参数", "外观与语言", "数据与备份", "帮助"],
  );
  assert.equal(buttons[0].getAttribute("aria-current"), "page");
  assert.equal(section.querySelector("#settingsURL").textContent, "http://127.0.0.1:18500");
  assert.equal(section.querySelector("#settingsVersion").textContent, "v2.0.6");
});

test("设置：AI 后端为空 / 一条 / 多条，编辑与删除都在行上", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch(() => ({ httpData: true }));

  const emptyStore = settingsStore();
  const empty = makeCtx(emptyStore, { route: { view: "settings", tab: "backends" } });
  await settings.render(section, empty.ctx);
  assert.match(panes.backends.textContent, /还没有配置 AI 后端/);

  const oneStore = settingsStore({
    backends: [{ id: "b1", name: "本地 Ollama", base_url: "http://127.0.0.1:11434/v1", has_api_key: true }],
  });
  await settings.render(section, makeCtx(oneStore, { route: { view: "settings", tab: "backends" } }).ctx);
  const oneRow = panes.backends.querySelector(".list-row");
  assert.equal(oneRow.querySelector(".list-row-title").textContent, "本地 Ollama");
  assert.equal(oneRow.querySelector(".list-row-sub").textContent, "http://127.0.0.1:11434/v1");
  assert.deepEqual(
    [...oneRow.querySelectorAll(".text-button")].map((node) => node.textContent),
    ["编辑", "删除"],
  );

  const manyStore = settingsStore({
    backends: [
      { id: "b1", name: "甲", base_url: "http://a/v1", has_api_key: false },
      { id: "b2", name: "乙", base_url: "http://b/v1", has_api_key: true },
      { id: "b3", name: "丙", base_url: "http://c/v1", has_api_key: true },
    ],
  });
  await settings.render(section, makeCtx(manyStore, { route: { view: "settings", tab: "backends" } }).ctx);
  restore.restore();
  assert.equal(panes.backends.querySelectorAll(".list-row").length, 3);
  assert.match(panes.backends.textContent, /未填密钥/);
});

test("设置：模型列表空 / 有数据，没后端时「添加模型」不可点", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch(() => ({ httpData: true }));

  await settings.render(section, makeCtx(settingsStore(), { route: { view: "settings", tab: "models" } }).ctx);
  assert.match(panes.models.textContent, /还没有模型/);
  const addButton = panes.models.querySelectorAll(".button").at(-1);
  assert.equal(addButton.disabled, true, "没有后端时不能加模型");

  const store = settingsStore({
    backends: [{ id: "b1", name: "本地", base_url: "http://a/v1" }],
    aiModels: [
      { id: "m1", name: "Qwen", backend_id: "b1", filename: "qwen2.5:7b" },
      { id: "m2", name: "Llama", backend_id: "b1", filename: "llama3:8b" },
    ],
  });
  await settings.render(section, makeCtx(store, { route: { view: "settings", tab: "models" } }).ctx);
  restore.restore();

  const rows = panes.models.querySelectorAll(".list-row");
  assert.equal(rows.length, 2);
  assert.match(rows[0].querySelector(".list-row-sub").textContent, /本地 · qwen2\.5:7b/);
  assert.equal(panes.models.querySelectorAll(".button").at(-1).disabled, false);
});

const CORE_CONFIG = {
  path: "/tmp/config.toml",
  groups: [
    {
      id: "general",
      title: "通用",
      fields: [
        {
          key: "port",
          label: "端口",
          type: "int",
          default: 18500,
          description: "Core 监听的端口",
          min: 1,
          max: 65535,
        },
        {
          key: "safety.enabled",
          label: "安全检查",
          type: "bool",
          default: true,
          description: "是否启用安全检查",
        },
      ],
    },
    {
      id: "storage",
      title: "存储",
      fields: [
        { key: "storage.base_dir", label: "数据目录", type: "readonly", default: "~/.xijian" },
      ],
    },
  ],
  values: { port: 18500, "safety.enabled": true, "storage.base_dir": "~/.xijian" },
  fields: {},
};

test("设置：Core 参数读不到时说明原因", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch(() => ({ httpStatus: 500 }));
  await settings.render(section, makeCtx(settingsStore(), { route: { view: "settings", tab: "core" } }).ctx);
  restore.restore();
  assert.match(panes.core.textContent, /读不到 config\.toml/);
});

test("设置：Core 参数按分组渲染，搜索能过滤，只读项没有输入框", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch(() => CORE_CONFIG);
  const store = settingsStore();
  await settings.render(section, makeCtx(store, { route: { view: "settings", tab: "core" } }).ctx);

  const groups = panes.core.querySelectorAll(".core-group-item");
  assert.equal(groups.length, 2);
  assert.equal(groups[0].textContent, "通用");
  assert.equal(panes.core.querySelectorAll(".config-field").length, 2);
  const portInput = panes.core.querySelector('[data-key="port"]');
  assert.equal(portInput.value, "18500");
  assert.equal(portInput.getAttribute("min"), "1");

  // 切到只读分组：没有 input，只有 config-readonly。
  groups[1].click();
  assert.equal(panes.core.querySelectorAll('.config-field input').length, 0);
  assert.match(panes.core.textContent, /~\/\.xijian/);

  // 搜一个不存在的词，给出「没有匹配的参数」。
  const search = panes.core.querySelector(".config-search");
  search.value = "不存在的参数";
  search.dispatchEvent({ type: "input", target: search });
  assert.match(panes.core.textContent, /没有匹配的参数/);
  restore.restore();
});

test("设置：数据分类读 Core 的目录信息", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch((path) => {
    if (path.includes("/core/info")) {
      return { data_path: "/data", log_path: "/logs", config_path: "/config.toml" };
    }
    return CORE_CONFIG;
  });
  await settings.render(section, makeCtx(settingsStore(), { route: { view: "settings", tab: "data" } }).ctx);
  restore.restore();

  assert.equal(panes.data.querySelector("#settingsDataPath").textContent, "/data");
  assert.equal(panes.data.querySelector("#settingsLogPath").textContent, "/logs");
  assert.equal(panes.data.querySelector("#settingsConfigPath").textContent, "/config.toml");
});

test("设置：外观分类回填当前语言，帮助分类填版本", async () => {
  resetBody();
  const { section, panes } = settingsShell();
  const restore = stubFetch(() => CORE_CONFIG);
  await settings.render(section, makeCtx(settingsStore(), { route: { view: "settings", tab: "appearance" } }).ctx);
  assert.equal(panes.appearance.querySelector("#languageSelect").value, "zh-Hans");

  await settings.render(section, makeCtx(settingsStore(), { route: { view: "settings", tab: "help" } }).ctx);
  restore.restore();
  assert.equal(panes.help.querySelector("#settingsAboutVersion").textContent, "v2.0.6");
  assert.equal(panes.help.querySelector("#settingsAboutApi").textContent, "1");
});

test("设置：点分类按钮走路由，切分类时只显示当前面板", async () => {
  resetBody();
  const { section, panes, nav } = settingsShell();
  const restore = stubFetch(() => CORE_CONFIG);
  const store = settingsStore();
  const { ctx, calls } = makeCtx(store, { route: { view: "settings", tab: "backends" } });
  await settings.render(section, ctx);

  nav.querySelectorAll(".settings-category")[3].click();
  assert.deepEqual(calls.navigate.at(-1), { view: "settings", tab: "core" });

  // 真正的面板切换发生在路由回调重画时。
  await settings.render(section, makeCtx(store, { route: { view: "settings", tab: "core" } }).ctx);
  restore.restore();
  assert.equal(panes.backends.hidden, true);
  assert.equal(panes.core.hidden, false);
});
