// 详情类视图：角色详情四个子页、世界详情三个子页。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as characterDetail from "../assets/views/character-detail.js";
import * as worldDetail from "../assets/views/world-detail.js";
import { child, makeCtx, makeView, resetBody, routes, setupDOM, stubFetch } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

function findByText(root, label) {
  return root.querySelectorAll("button").find((node) => node.textContent === label) ?? null;
}

const CHARACTER = {
  id: "c1",
  display_name: "林晚",
  description: "夜里写字的女孩",
  language_style: "句子短，偶尔带语气词",
  persona_doc: "她住在雾港。",
  default_emotion: "shy",
};

// -------------------------------------------------------------- character detail

test("角色详情：没有 id 时面板收起并清空", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: null, tab: null } });
  await characterDetail.render(panel, ctx);
  assert.equal(panel.hidden, true);
  assert.equal(panel.textContent, "");
});

test("角色详情：人设页回填五个字段，保存时一起 PATCH", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  let patched = null;
  const restore = stubFetch((path, options) => {
    if (options.method === "PATCH") {
      patched = JSON.parse(options.body);
      return { ...CHARACTER };
    }
    return CHARACTER;
  });
  const store = createStore({ characters: [CHARACTER] });
  const { ctx, calls } = makeCtx(store, { route: { view: "characters", id: "c1", tab: "persona" } });
  await characterDetail.render(panel, ctx);

  assert.equal(panel.hidden, false);
  assert.equal(panel.querySelector(".detail-head h2").textContent, "林晚");
  const tabs = [...panel.querySelectorAll(".tab-bar .tab")].map((node) => node.textContent);
  assert.deepEqual(tabs, ["人设", "形象", "记忆", "状态"]);
  assert.equal(panel.querySelector('.tab[aria-selected="true"]').textContent, "人设");

  const inputs = panel.querySelectorAll("[data-field]");
  assert.equal(inputs.length, 5);
  assert.equal(panel.querySelector('[data-field="display_name"] input').value, "林晚");
  assert.equal(panel.querySelector('[data-field="description"] textarea').value, "夜里写字的女孩");
  assert.equal(panel.querySelector('[data-field="language_style"] input').value, "句子短，偶尔带语气词");
  assert.equal(panel.querySelector('[data-field="persona_doc"] textarea').value, "她住在雾港。");
  assert.equal(panel.querySelector('[data-field="default_emotion"] select').value, "shy");

  findByText(panel, "保存").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  restore.restore();

  assert.deepEqual(patched, {
    display_name: "林晚",
    description: "夜里写字的女孩",
    language_style: "句子短，偶尔带语气词",
    persona_doc: "她住在雾港。",
    default_emotion: "shy",
  });
  assert.deepEqual(calls.toast.map((item) => item.text), ["已保存"]);
  assert.equal(calls.reloadCharacters, 1);
});

test("角色详情：子页签跳转带上 tab", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch(() => CHARACTER);
  const { ctx, calls } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "persona" },
  });
  await characterDetail.render(panel, ctx);
  restore.restore();

  panel.querySelectorAll(".tab")[3].click();
  assert.deepEqual(calls.navigate.at(-1), { view: "characters", id: "c1", tab: "state" });
});

test("角色详情：形象页空态给出三块说明", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/c1")) return CHARACTER;
    return { data: [] };
  });
  const { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: "c1", tab: "assets" } });
  await characterDetail.render(panel, ctx);
  restore.restore();

  const titles = [...panel.querySelectorAll(".group-title")].map((node) => node.textContent);
  assert.deepEqual(titles, ["形象", "动作", "声音"]);
  assert.match(panel.textContent, /还没有 3D 模型/);
  assert.match(panel.textContent, /还没有动作/);
  assert.match(panel.textContent, /还没有声音/);
});

test("角色详情：形象页一个模型可启用，动作与声音各一条", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  let activated = null;
  const restore = stubFetch((path) => {
    if (path.endsWith("/c1/activate") || path.includes("/activate")) {
      activated = path;
      return { ok: true };
    }
    if (path.endsWith("/c1")) return CHARACTER;
    if (path.endsWith("/models")) {
      return { data: [{ id: "m1", kind: "vrm", display_name: "夏日", activated: false }] };
    }
    if (path.endsWith("/motions")) {
      return { data: [{ id: "mo1", name: "打招呼", kind: "action", category: "greeting" }] };
    }
    return { data: [{ id: "v1", name: "轻语", engine: "tts", is_default: true }] };
  });
  const { ctx, calls } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "assets" },
  });
  await characterDetail.render(panel, ctx);

  const rows = panel.querySelectorAll(".list-row");
  assert.equal(rows.length, 3);
  assert.equal(rows[0].querySelector(".list-row-title").textContent, "夏日");
  assert.match(rows[0].querySelector(".list-row-sub").textContent, /vrm/);
  assert.equal(rows[1].querySelector(".list-row-title").textContent, "打招呼");
  assert.equal(rows[2].querySelector(".list-row-title").textContent, "轻语");

  const enable = findByText(panel, "启用");
  enable.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  restore.restore();

  assert.match(activated, /characters\/c1\/models\/m1\/activate$/);
  assert.deepEqual(calls.toast.map((item) => item.text), ["已启用"]);
});

test("角色详情：形象页多条时已启用的显示「使用中」", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/c1")) return CHARACTER;
    if (path.endsWith("/models")) {
      return {
        data: [
          { id: "m1", kind: "vrm", display_name: "甲", activated: true },
          { id: "m2", kind: "vrm", display_name: "乙", activated: false },
          { id: "m3", kind: "usdz", display_name: "丙", activated: false },
        ],
      };
    }
    return { data: [] };
  });
  const { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: "c1", tab: "assets" } });
  await characterDetail.render(panel, ctx);
  restore.restore();

  const modelRows = panel.querySelectorAll(".list");
  assert.equal(modelRows[0].children.length, 3);
  assert.match(modelRows[0].children[0].textContent, /使用中/);
  assert.equal(findByText(modelRows[0].children[1], "启用") !== null, true);
});

test("角色详情：记忆页空 / 一条", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/c1")) return CHARACTER;
    return { data: [] };
  });
  let { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: "c1", tab: "memory" } });
  await characterDetail.render(panel, ctx);
  assert.match(panel.textContent, /还没有记忆/);

  const restore2 = stubFetch((path) => {
    if (path.endsWith("/c1")) return CHARACTER;
    return {
      data: [{ id: "mem_1", content: "她记得那天下了雨", source: "chat", importance: 0.7 }],
    };
  });
  ({ ctx } = makeCtx(createStore({}), { route: { view: "characters", id: "c1", tab: "memory" } }));
  await characterDetail.render(panel, ctx);
  restore.restore();
  restore2.restore();

  const row = panel.querySelector(".list-row");
  assert.equal(row.querySelector(".list-row-title").textContent, "她记得那天下了雨");
  assert.match(row.querySelector(".list-row-sub").textContent, /重要度 0\.70/);
});

test("角色详情：状态页给四项数值、配置与变更日志", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/c1")) return CHARACTER;
    if (path.endsWith("/state/config")) return { hunger_decay: 0.02, sleep_threshold: 10 };
    if (path.endsWith("/state/log")) {
      // 服务端把这个列表包在 entries 里（不是 data），行里的字段是 old_value/new_value。
      return {
        entries: [
          {
            id: "log_1",
            field: "hunger",
            old_value: 82.2,
            new_value: 82,
            reason: "decay",
            created_at: 1700000000,
          },
        ],
      };
    }
    if (path.endsWith("/state")) {
      return { values: { hunger: 82, thirst: 60, health: 97, mood: 74 } };
    }
    return { data: [] };
  });
  const { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: "c1", tab: "state" } });
  await characterDetail.render(panel, ctx);
  restore.restore();

  const cells = [...panel.querySelectorAll(".state-cell")].map((node) => node.textContent);
  assert.equal(cells.length >= 4, true);
  assert.match(panel.textContent, /饥饿/);
  assert.match(panel.textContent, /82/);
  assert.match(panel.textContent, /hunger_decay/);
  // 日志标题是 reason，副标题给出字段与前后值。
  assert.match(panel.textContent, /decay/);
  assert.match(panel.textContent, /hunger · 82\.2 → 82/);
});

// ------------------------------------------------------------------ world detail

const WORLD = {
  id: "w1",
  name: "雾港",
  is_active: true,
  last_active_at: 1700000000,
  environment: { weather: "clear", time_of_day: 510, light_level: 0.8, ambient_audio: "waves" },
  npc_count: 2,
};

const DIRECTOR = {
  scheduler: { running: true, interval_s: 300 },
  interval_hint_s: 300,
  history: [{ id: "d1", summary: "改成雨天", weather: "rain", created_at: 1700000000 }],
};

test("世界详情：没有 id 时不画任何东西", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const { ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: null, tab: null } });
  await worldDetail.render(body, ctx);
  assert.equal(body.children.length, 0);
});

test("世界详情：概览页给环境、算力与导演历史", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) return { events_total: 3 };
    if (path.endsWith("/compute")) return { active_tier: "standard", npc_budget: 12 };
    if (path.endsWith("/director")) return DIRECTOR;
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  const { ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "overview" } });
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelector(".detail-head h2").textContent, "雾港");
  const tabs = [...body.querySelectorAll(".tab")].map((node) => node.textContent);
  assert.deepEqual(tabs, ["概览", "NPC", "事件"]);
  assert.match(body.textContent, /clear/);
  assert.match(body.textContent, /08:30/);
  assert.match(body.textContent, /算力配置/);
  assert.match(body.textContent, /active_tier/);
  assert.match(body.textContent, /调度器：运行中/);
  assert.match(body.textContent, /改成雨天/);
});

test("世界详情：NPC 页空 / 一条 / 多条", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });

  let restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) return {};
    if (path.endsWith("/npcs")) return { world_id: "w1", npcs: [] };
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  let { ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "npcs" } });
  await worldDetail.render(body, ctx);
  assert.match(body.textContent, /这个世界还没有 NPC/);

  restore.restore();
  restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) return {};
    if (path.endsWith("/npcs")) {
      return { world_id: "w1", npcs: [{ id: "npc_1", name: "老周", activity_tier: "B", importance: 0.6 }] };
    }
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  ({ ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "npcs" } }));
  await worldDetail.render(body, ctx);
  assert.equal(body.querySelectorAll(".list-row").length, 1);
  assert.match(body.textContent, /老周/);
  assert.match(body.textContent, /档位 B/);

  restore.restore();
  restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) return {};
    if (path.endsWith("/npcs")) {
      return {
        world_id: "w1",
        npcs: [
          { id: "npc_1", name: "甲", activity_tier: "A", importance: 0.9 },
          { id: "npc_2", name: "乙", activity_tier: "B", importance: 0.5, is_alive: false },
          { id: "npc_3", name: "丙", activity_tier: "C", importance: 0.1, current_poi_id: "poi_1" },
        ],
      };
    }
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  ({ ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "npcs" } }));
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelectorAll(".list-row").length, 3);
  assert.match(body.querySelectorAll(".list-row")[1].textContent, /已故/);
  assert.match(body.querySelectorAll(".list-row")[2].textContent, /位置 poi_1/);
});

test("世界详情：事件页给汇总与最近实例，没有实例时说明", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  let restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) {
      return {
        events_total: 5,
        events_enabled: 3,
        instances_total: 0,
        categories_disabled: ["weather"],
        recent_instances: [],
      };
    }
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  let { ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "events" } });
  await worldDetail.render(body, ctx);
  assert.match(body.textContent, /事件总数/);
  assert.match(body.textContent, /weather/);
  assert.match(body.textContent, /还没有触发过事件/);

  restore.restore();
  restore = stubFetch((path) => {
    if (path.endsWith("/events/summary")) {
      return {
        events_total: 5,
        events_enabled: 3,
        instances_total: 2,
        categories_disabled: [],
        recent_instances: [
          { id: "i1", event_id: "e1", event_name: "港口起雾", status: "resolved", triggered_at: 1700000000 },
          { id: "i2", event_id: "e2", event_name: "夜里的船", status: "open", triggered_at: 1700000100 },
        ],
      };
    }
    if (path.endsWith("/w1")) return WORLD;
    return {};
  });
  ({ ctx } = makeCtx(createStore({}), { route: { view: "worlds", id: "w1", tab: "events" } }));
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelectorAll(".list-row").length, 2);
  assert.match(body.querySelectorAll(".list-row")[0].textContent, /港口起雾/);
  assert.match(body.textContent, /关闭的分类/);
  assert.match(body.textContent, /无/);
});
