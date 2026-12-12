// 详情类视图：角色详情六个子页、世界详情五个子页。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as characterDetail from "../assets/views/character-detail.js";
import * as worldDetail from "../assets/views/world-detail.js";
import { makeCtx, makeView, resetBody, setupDOM, stubFetch } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

function findByText(root, label) {
  return root.querySelectorAll("button").find((node) => node.textContent === label) ?? null;
}

function tick() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

// -------------------------------------------------------------- character detail

const CHARACTER = {
  id: "c1",
  display_name: "林晚",
  description: "夜里写字的女孩",
  language_style: "句子短，偶尔带语气词",
  persona_doc: "她住在雾港。",
  default_emotion: "shy",
  speech_style: {
    enabled: true,
    allow_praise_opener: false,
    banned_phrases: [],
    quirks: [],
    sentence_style: "mixed",
  },
};

test("角色详情：没有 id 时面板收起并清空", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const { ctx } = makeCtx(createStore({}), { route: { view: "characters", id: null, tab: null } });
  await characterDetail.render(panel, ctx);
  assert.equal(panel.hidden, true);
  assert.equal(panel.textContent, "");
});

test("角色详情：六个标签，人设页回填五个字段，保存只 PATCH 变更字段", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  let patched = null;
  const restore = stubFetch((path, options) => {
    if (options.method === "PATCH") {
      patched = JSON.parse(options.body);
      return { ...CHARACTER, ...patched };
    }
    return CHARACTER;
  });
  const store = createStore({ characters: [CHARACTER] });
  const { ctx, calls } = makeCtx(store, {
    route: { view: "characters", id: "c1", tab: "persona" },
  });
  await characterDetail.render(panel, ctx);

  assert.equal(panel.hidden, false);
  assert.equal(panel.querySelector(".detail-head h2").textContent, "林晚");
  const tabs = [...panel.querySelectorAll(".tab-bar .tab")].map((node) => node.textContent);
  assert.deepEqual(tabs, ["人设", "说话方式", "形象", "声音", "记忆", "状态"]);
  assert.equal(panel.querySelector('.tab[aria-selected="true"]').textContent, "人设");

  assert.equal(panel.querySelector('[data-field="display_name"] input').value, "林晚");
  assert.equal(panel.querySelector('[data-field="description"] textarea').value, "夜里写字的女孩");
  assert.equal(panel.querySelector('[data-field="default_emotion"] select').value, "shy");

  // 只改名：请求体里只有 display_name。
  panel.querySelector('[data-field="display_name"] input').value = "林晚晚";
  findByText(panel, "保存").click();
  await tick();
  restore.restore();

  assert.deepEqual(patched, { display_name: "林晚晚" });
  assert.deepEqual(calls.toast.map((item) => item.text), ["已保存"]);
  assert.equal(panel.querySelector(".detail-head h2").textContent, "林晚晚");
});

test("角色详情：保存时服务端丢掉的字段就地提示，不清空面板", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path, options) => {
    if (options.method === "PATCH") {
      // 当前 Core 的 PATCH 白名单里没有 description。
      return { id: "c1", display_name: "林晚", persona_doc: "她住在雾港。" };
    }
    return CHARACTER;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "persona" },
  });
  await characterDetail.render(panel, ctx);

  panel.querySelector('[data-field="description"] textarea').value = "新的简介";
  findByText(panel, "保存").click();
  await tick();
  restore.restore();

  assert.match(panel.textContent, /当前 Core 不保存这些字段：简介/);
  assert.equal(panel.querySelector('[data-field="description"] textarea').value, "新的简介");
});

test("角色详情：保存失败时错误显示在表单里，输入还在", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path, options) => {
    if (options.method === "PATCH") return { httpStatus: 500, body: { error: { message: "写盘失败" } } };
    return CHARACTER;
  });
  const { ctx, calls } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "persona" },
  });
  await characterDetail.render(panel, ctx);

  panel.querySelector('[data-field="display_name"] input').value = "改了";
  findByText(panel, "保存").click();
  await tick();
  restore.restore();

  assert.match(panel.querySelector(".form-status.error").textContent, /保存失败/);
  assert.match(panel.querySelector(".form-status.error").textContent, /写盘失败/);
  assert.equal(panel.querySelector('[data-field="display_name"] input').value, "改了");
  assert.ok(calls.toast.some((item) => item.kind === "error"));
});

test("角色详情：说话方式五字段 + 对话风格接口缺失时说明", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  let patched = null;
  const restore = stubFetch((path, options) => {
    if (path.endsWith("/dialogue-style")) return undefined; // 404
    if (options.method === "PATCH") {
      patched = JSON.parse(options.body);
      return { ...CHARACTER, ...patched };
    }
    return CHARACTER;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "speech" },
  });
  await characterDetail.render(panel, ctx);

  assert.ok(panel.querySelector('[data-field="speech_enabled"] select'));
  assert.ok(panel.querySelector('[data-field="allow_praise_opener"] select'));
  assert.ok(panel.querySelector('[data-field="sentence_style"] select'));
  assert.ok(panel.querySelector('[data-field="banned_phrases"] textarea'));
  assert.ok(panel.querySelector('[data-field="quirks"] textarea'));
  assert.match(panel.textContent, /当前 Core 还没有对话风格参考接口/);

  panel.querySelector('[data-field="quirks"] textarea').value = "嗯\n呀";
  findByText(panel, "保存说话方式").click();
  await tick();
  restore.restore();

  assert.deepEqual(patched, {
    speech_style: {
      enabled: true,
      allow_praise_opener: false,
      banned_phrases: [],
      quirks: ["嗯", "呀"],
      sentence_style: "mixed",
    },
  });
});

test("角色详情：对话风格档案存在时可审核样例", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  let reviewed = null;
  const restore = stubFetch((path, options) => {
    if (path.endsWith("/dialogue-style/samples/s1") && options.method === "PATCH") {
      reviewed = JSON.parse(options.body);
      return { id: "s1", reviewed: true };
    }
    if (path.endsWith("/dialogue-style")) {
      return {
        character_id: "c1",
        style_doc: "说话简短，不客套。",
        forbidden_words: ["好的呢"],
        catchphrases: ["喵"],
        samples: [
          { id: "s1", user: "在吗", assistant: "在。", scene: "日常", reviewed: false },
        ],
        min_samples: 8,
        enabled: false,
        updated_at: 1,
      };
    }
    return CHARACTER;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "speech" },
  });
  await characterDetail.render(panel, ctx);

  assert.match(panel.textContent, /样例对话/);
  assert.match(panel.textContent, /用户：在吗/);
  assert.match(panel.textContent, /回应：在。/);
  findByText(panel, "通过审核").click();
  await tick();
  restore.restore();

  assert.deepEqual(reviewed, { reviewed: true });
});

test("角色详情：形象页按 is_active 显示使用中，并检查表情映射", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/models")) {
      return {
        data: [
          {
            id: "m1",
            kind: "vrm",
            version: 2,
            is_active: 1,
            texture_paths: ["body.png"],
            rig_meta: { expressions: { happy: {}, sad: {} } },
          },
        ],
      };
    }
    if (path.endsWith("/motions")) return { data: [] };
    return CHARACTER;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "assets" },
  });
  await characterDetail.render(panel, ctx);
  restore.restore();

  const titles = [...panel.querySelectorAll(".group-title")].map((node) => node.textContent);
  assert.deepEqual(titles, ["3D 模型", "动作库", "舞台预览", "表情映射检查"]);
  // 测试上下文里没有舞台实例，预览位显示占位说明而不是报错。
  assert.match(panel.querySelector("#stagePreviewStatus").textContent, /舞台没有初始化/);
  assert.match(panel.textContent, /使用中/);
  assert.match(panel.textContent, /版本 2/);
  assert.match(panel.textContent, /默认情绪「shy」在映射里找不到对应项/);
});

test("角色详情：动作库的预览按钮把记录交给舞台", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/models")) return { data: [] };
    if (path.endsWith("/motions")) {
      return { data: [{ id: "mo1", name: "挥手", animation_ref: "/assets/motions/wave.vrma" }] };
    }
    return CHARACTER;
  });
  const { ctx, calls } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "assets" },
  });
  const played = [];
  ctx.stage = {
    mount() {},
    show() {},
    playMotionRecord: async (motion) => {
      played.push(motion.id);
      return true;
    },
  };
  await characterDetail.render(panel, ctx);
  restore.restore();

  findByText(panel, "预览").click();
  await tick();

  assert.deepEqual(played, ["mo1"]);
  assert.match(calls.toast.at(-1).text, /正在播放：挥手/);
});

test("角色详情：声音页一条默认声音，浏览器不支持播放时就地提示", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/voices")) {
      return { data: [{ id: "v1", name: "轻语", engine: "tts", is_default: 1, voice_ref_path: "voice-1" }] };
    }
    return CHARACTER;
  });
  const { ctx, calls } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "voice" },
  });
  await characterDetail.render(panel, ctx);

  assert.match(panel.textContent, /轻语/);
  assert.match(panel.textContent, /默认/);
  findByText(panel, "试听").click();
  await tick();
  restore.restore();

  assert.match(calls.toast.at(-1).text, /不能播放语音/);
});

test("角色详情：记忆页空 / 一条，另外给记忆配置", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const config = {
    max_long_term: 200,
    long_term_importance_min: 0.6,
    max_short_term: 50,
    short_term_decay_rate: 0.05,
    short_term_importance_min: 0.3,
    max_context_tokens: 8000,
    reserve_tokens_for_reply: 2000,
    force_recall_on_history: 1,
  };
  let restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) return { data: [] };
    if (path.startsWith("/v1/xijian/memory/config/")) return config;
    return CHARACTER;
  });
  let { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "memory" },
  });
  await characterDetail.render(panel, ctx);
  assert.match(panel.textContent, /还没有记忆/);
  assert.match(panel.textContent, /长期记忆上限/);

  restore.restore();
  restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/memory/entries")) {
      return {
        data: [
          {
            id: "mem_1",
            content: "她记得那天下了雨",
            type: "long",
            source: "dialogue",
            importance: 0.7,
            decay_score: 1,
            embedding_model: "bge-small",
          },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/memory/config/")) return config;
    return CHARACTER;
  });
  ({ ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "memory" },
  }));
  await characterDetail.render(panel, ctx);
  restore.restore();

  const row = panel.querySelector(".list-row");
  assert.equal(row.querySelector(".list-row-title").textContent, "她记得那天下了雨");
  assert.match(row.querySelector(".list-row-sub").textContent, /长期/);
  assert.match(row.querySelector(".list-row-sub").textContent, /重要度 0\.70/);
  assert.match(row.querySelector(".list-row-sub").textContent, /嵌入 bge-small/);
});

test("角色详情：状态页给四项数值、衰减阈值、行为绑定与变更日志", async () => {
  resetBody();
  const panel = makeView(document, { id: "characterDetail" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/state/config")) {
      return {
        decay_per_hour: { hunger: 1.2 },
        thresholds: { hunger: 10 },
        recovery_thresholds: { hunger: 90 },
        transition_dwell_seconds: 5,
        behavior_bindings: { eat: { hunger: 20 } },
      };
    }
    if (path.endsWith("/state/log")) {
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
    return CHARACTER;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "characters", id: "c1", tab: "state" },
  });
  await characterDetail.render(panel, ctx);
  restore.restore();

  assert.match(panel.textContent, /饥饿/);
  assert.match(panel.textContent, /82/);
  assert.match(panel.textContent, /每小时衰减/);
  assert.match(panel.textContent, /hunger/);
  assert.match(panel.textContent, /1\.2/);
  assert.match(panel.textContent, /行为绑定/);
  assert.match(panel.textContent, /eat/);
  assert.match(panel.textContent, /decay/);
  assert.match(panel.textContent, /hunger · 82\.2 变为 82/);
});

// ------------------------------------------------------------------ world detail

const WORLD = {
  world_id: "w1",
  name: "雾港",
  is_active: true,
  last_active_at: 1700000000,
  world_doc_path: "/docs/world.md",
  config_path: "/docs/config.json",
  state_doc_path: "/docs/state.md",
  environment: { weather: "clear", time_of_day: 510, light_level: 0.8, ambient_audio: "waves" },
  compute_config: { active_tier: "standard", max_npcs: 20 },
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

test("世界详情：五标签，概览页给环境、算力、文档与导演历史", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const restore = stubFetch((path) => {
    if (path.endsWith("/director")) return DIRECTOR;
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "overview" },
  });
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelector(".detail-head h2").textContent, "雾港");
  const tabs = [...body.querySelectorAll(".tab")].map((node) => node.textContent);
  assert.deepEqual(tabs, ["概览", "地点", "角色", "事件", "剧情"]);
  assert.match(body.textContent, /clear/);
  assert.match(body.textContent, /08:30/);
  assert.match(body.textContent, /active_tier/);
  assert.match(body.textContent, /\/docs\/world\.md/);
  assert.match(body.textContent, /调度器：运行中/);
  assert.match(body.textContent, /改成雨天/);
});

test("世界详情：地点树三级、交通方式与场景互动", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/scenes/pois/tree")) {
      return {
        world_id: "w1",
        tree: [
          {
            id: "p1",
            name: "雾港",
            kind: "map",
            children: [
              {
                id: "p2",
                name: "码头",
                kind: "region",
                children: [{ id: "p3", name: "灯塔", kind: "leaf", children: [] }],
              },
            ],
          },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/scenes/travel-modes")) {
      return { data: [{ id: "tm1", name: "步行", speed_factor: 1.2, stamina_cost: 3, event_chance: 0.1 }] };
    }
    if (path.startsWith("/v1/xijian/scenes/interactions")) {
      return {
        data: [
          { id: "si1", poi_id: "p3", target_type: "npc", target_id: "npc_1", action: "点灯", cooldown_sec: 5 },
        ],
      };
    }
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "pois" },
  });
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.equal(body.querySelectorAll(".tree-node").length, 3);
  assert.match(body.textContent, /雾港/);
  assert.match(body.textContent, /码头/);
  assert.match(body.textContent, /灯塔/);
  assert.match(body.textContent, /地图/);
  assert.match(body.textContent, /区域/);
  assert.match(body.textContent, /速度 1\.20 倍/);
  assert.match(body.textContent, /点灯/);
  assert.match(body.textContent, /冷却 5 秒/);
  assert.ok(findByText(body, "新建地点"));
  assert.ok(findByText(body, "新建交通方式"));
  assert.ok(findByText(body, "新建场景互动"));
});

test("世界详情：地点为空时分别给出说明", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/scenes/pois/tree")) return { world_id: "w1", tree: [] };
    if (path.startsWith("/v1/xijian/scenes/")) return { data: [] };
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "pois" },
  });
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /还没有地点/);
  assert.match(body.textContent, /还没有交通方式/);
  assert.match(body.textContent, /还没有场景互动/);
});

test("世界详情：角色页 NPC 列表与档位切换", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  let tierBody = null;
  let tierPath = null;
  const restore = stubFetch((path, options) => {
    if (path.endsWith("/npcs/npc_1/tier") && options.method === "PUT") {
      tierPath = path;
      tierBody = JSON.parse(options.body);
      return { id: "npc_1", activity_tier: tierBody.activity_tier };
    }
    if (path.endsWith("/compute/summary")) return { total_tokens: 10000 };
    if (path.endsWith("/npcs")) {
      return {
        world_id: "w1",
        npcs: [
          {
            id: "npc_1",
            name: "老周",
            activity_tier: "low_active",
            importance: 0.6,
            compute_budget: 5000,
            current_poi_id: "p3",
          },
        ],
      };
    }
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "npcs" },
  });
  await worldDetail.render(body, ctx);

  const row = body.querySelector(".list-row");
  assert.match(row.textContent, /老周/);
  assert.match(row.textContent, /重要度 0\.60/);
  assert.match(row.textContent, /预算 5000/);
  const select = body.querySelector("select");
  assert.equal(select.value, "low_active");

  select.value = "high_active";
  select.dispatchEvent({ type: "change", target: select });
  await tick();
  restore.restore();

  assert.match(tierPath, /\/v1\/xijian\/npcs\/npc_1\/tier$/);
  assert.deepEqual(tierBody, { activity_tier: "high_active" });
});

test("世界详情：事件页给汇总、分类开关、事件库与实例", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const writes = [];
  const restore = stubFetch((path, options) => {
    if (options.method === "PUT" && path.includes("/event-categories/")) {
      writes.push({ path, body: JSON.parse(options.body) });
      return { disabled: false };
    }
    if (options.method === "PATCH" && path.includes("/events/e1")) {
      writes.push({ path, body: JSON.parse(options.body) });
      return { id: "e1", is_enabled: false };
    }
    if (options.method === "POST" && path.endsWith("/events/instances/i1/resolve")) {
      writes.push({ path, body: null });
      return { id: "i1", status: "resolved" };
    }
    if (path.endsWith("/events/summary")) {
      return { events_total: 1, events_enabled: 1, instances_total: 1 };
    }
    if (path.startsWith("/v1/xijian/events?")) {
      return {
        data: [
          {
            id: "e1",
            name: "港口起雾",
            kind: "common",
            trigger_config: { type: "time", hour: 6, minute: 30 },
            priority: 1,
            is_enabled: true,
          },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/events/instances")) {
      return { data: [{ id: "i1", event_name: "港口起雾", status: "open", triggered_at: 1700000000 }] };
    }
    if (path.endsWith("/event-categories")) return { disabled: ["incident"] };
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "events" },
  });
  await worldDetail.render(body, ctx);

  assert.match(body.textContent, /每天 06:30/);
  assert.match(body.textContent, /港口起雾/);
  const checkboxes = body.querySelectorAll('input[type="checkbox"]');
  assert.equal(checkboxes.length, 3);
  assert.equal(checkboxes[2].checked, true, "突发事件被关闭");

  checkboxes[2].checked = false;
  checkboxes[2].dispatchEvent({ type: "change", target: checkboxes[2] });
  await tick();

  findByText(body, "停用").click();
  await tick();
  findByText(body, "标记已处理").click();
  await tick();
  restore.restore();

  assert.equal(writes.length, 3);
  assert.match(writes[0].path, /\/event-categories\/incident$/);
  assert.deepEqual(writes[0].body, { disabled: false });
  assert.deepEqual(writes[1].body, { is_enabled: false });
  assert.match(writes[2].path, /\/events\/instances\/i1\/resolve$/);
});

test("世界详情：剧情页给运行时进度，推进走 advance", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  let advanced = 0;
  const restore = stubFetch((path, options) => {
    if (path.includes("/plots/runtime/") && path.endsWith("/advance")) {
      advanced += 1;
      return {};
    }
    if (path.includes("/plots/runtime/") && path.endsWith("/nodes")) {
      return {
        data: [
          { id: "n1", type: "scene", is_completed: true, is_unlocked: true },
          { id: "n2", type: "scene", is_current: true, is_unlocked: true },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/plots/runtime?")) {
      return {
        data: [
          {
            id: "r1",
            plot_id: "plot_a",
            status: "running",
            current_node_id: "n2",
            completed_nodes: ["n1"],
            variables: {},
            started_at: 1700000000,
            updated_at: 1700000100,
          },
        ],
      };
    }
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "plot" },
  });
  await worldDetail.render(body, ctx);

  assert.match(body.textContent, /plot_a/);
  assert.match(body.textContent, /完成 1 \/ 2 个节点/);
  assert.match(body.textContent, /当前/);
  findByText(body, "推进").click();
  await tick();
  restore.restore();

  assert.equal(advanced, 1);
});

test("世界详情：剧情选择节点推进时带上 choose_edge_id", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  let advanceBody = null;
  const restore = stubFetch((path, options = {}) => {
    if (path.includes("/plots/runtime/") && path.endsWith("/advance")) {
      advanceBody = JSON.parse(options.body);
      return {};
    }
    if (path.includes("/plots/runtime/") && path.includes("/edges")) {
      return {
        data: [
          { id: "e1", source: "n2", target: "n3", label: "去码头" },
          { id: "e2", source: "n2", target: "n4", label: "留下" },
        ],
      };
    }
    if (path.includes("/plots/runtime/") && path.includes("/nodes")) {
      return {
        data: [
          { id: "n1", type: "scene", is_completed: true, is_unlocked: true },
          { id: "n2", type: "choice", is_current: true, is_unlocked: true },
        ],
      };
    }
    if (path.startsWith("/v1/xijian/plots/runtime?")) {
      return {
        data: [
          {
            id: "r1",
            plot_id: "plot_a",
            status: "running",
            current_node_id: "n2",
            completed_nodes: ["n1"],
            variables: {},
          },
        ],
      };
    }
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "plot" },
    formResult: { edge_id: "e2" },
  });
  await worldDetail.render(body, ctx);

  findByText(body, "推进").click();
  await tick();
  restore.restore();

  assert.deepEqual(advanceBody, { choose_edge_id: "e2" });
});

test("世界详情：剧情接口缺失时明确说明", async () => {
  resetBody();
  const body = makeView(document, { id: "worldsBody" });
  const restore = stubFetch((path) => {
    if (path.startsWith("/v1/xijian/plots/runtime?")) return undefined;
    return WORLD;
  });
  const { ctx } = makeCtx(createStore({}), {
    route: { view: "worlds", id: "w1", tab: "plot" },
  });
  await worldDetail.render(body, ctx);
  restore.restore();

  assert.match(body.textContent, /当前 Core 还没有剧情运行时接口/);
});
