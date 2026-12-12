// 隙间 WebUI — 世界详情
//
// 路由 #/worlds/<id>/<tab>。三个标签页的数据来源都是 Core 现有路由：
//   overview  环境（天气 / 时刻 / 光照）+ 算力配置 + 导演最近几轮
//   npcs      这个世界里的 NPC 列表（档位 / 重要度 / 是否存活）
//   events    事件库与实例的汇总、分类开关

import { api } from "../api.js";
import { TABS } from "../core/router.js";
import { asList, badge, button, clear, el, emptyNote, groupTitle } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";
import { endpoints } from "../core/endpoints.js";

const TAB_LABELS = { overview: "概览", npcs: "NPC", events: "事件" };

function tabNav(worldID, current, ctx) {
  const nav = el("div", { class: "tab-bar", role: "tablist" });
  for (const tab of TABS.worlds) {
    nav.append(
      el("button", {
        class: "tab",
        type: "button",
        role: "tab",
        text: TAB_LABELS[tab] ?? tab,
        "aria-selected": tab === current ? "true" : "false",
        "data-tab": tab,
        onClick: () => ctx.navigate({ view: "worlds", id: worldID, tab }),
      }),
    );
  }
  return nav;
}

function stateGrid(cells) {
  return el(
    "div",
    { class: "state-grid" },
    ...cells.map(([key, value]) =>
      el(
        "div",
        { class: "state-cell" },
        el("div", { class: "k", text: key }),
        el("div", { class: "v", text: String(value ?? "—") }),
      ),
    ),
  );
}

export async function render(root, ctx) {
  const route = ctx.route?.() ?? {};
  const id = route.id;
  if (!id) {
    clear(root);
    return;
  }
  clear(root);
  root.append(emptyNote("正在读取世界状态…"));

  let state;
  try {
    state = await endpoints.world(id);
  } catch (error) {
    clear(root);
    root.append(emptyNote(`世界读不出来：${errorMessage(error)}`));
    return;
  }
  let summary = null;
  try {
    summary = await endpoints.worldEventsSummary(id);
  } catch {
    summary = null;
  }

  const tab = TABS.worlds.includes(route.tab) ? route.tab : TABS.worlds[0];
  clear(root);
  root.append(
    el(
      "div",
      { class: "detail-head" },
      el("h2", { text: state.name || id }),
      el("span", { class: "list-row-sub", text: state.id || id }),
      el(
        "div",
        { class: "detail-actions" },
        button("返回列表", () => ctx.navigate({ view: "worlds" })),
        state.is_active
          ? badge("当前世界", "active")
          : button("设为当前", async () => {
              try {
                await api.switchWorld(id);
                ctx.toast("已切换当前世界");
                await render(root, ctx);
              } catch (error) {
                ctx.toast(errorMessage(error), "error");
              }
            }),
      ),
    ),
    tabNav(id, tab, ctx),
  );

  const panel = el("div", { class: "tab-panel", role: "tabpanel" });
  root.append(panel);
  if (tab === "overview") await renderOverview(panel, id, state, ctx);
  if (tab === "npcs") await renderNpcs(panel, id, ctx);
  if (tab === "events") await renderEvents(panel, summary, ctx);
}

async function renderOverview(panel, id, state, ctx) {
  panel.append(
    groupTitle("环境"),
    stateGrid([
      ["天气", state.environment?.weather],
      ["时刻", ctx.format.clock(state.environment?.time_of_day)],
      ["光照", state.environment?.light_level],
      ["环境音", state.environment?.ambient_audio],
      ["NPC", state.npc_count ?? 0],
      ["更新", ctx.format.time(state.last_active_at ?? state.updated_at)],
    ]),
  );

  let compute = null;
  try {
    compute = await endpoints.worldCompute(id);
  } catch {
    compute = null;
  }
  if (compute) {
    const cells = Object.entries(compute)
      .filter(([, value]) => typeof value !== "object")
      .slice(0, 8);
    panel.append(groupTitle("算力配置"));
    panel.append(cells.length ? stateGrid(cells) : emptyNote("这个世界的算力还没配置。"));
  }

  let director = null;
  try {
    director = await endpoints.worldDirector(id);
  } catch {
    director = null;
  }
  panel.append(groupTitle("导演"));
  const history = asList(director?.history);
  if (!director) {
    panel.append(emptyNote("读不到导演状态。"));
    return;
  }
  panel.append(
    el("p", {
      class: "prose",
      text: [
        `调度器：${director.scheduler?.running ? "运行中" : "未运行"}`,
        director.scheduler?.interval_s ? `间隔 ${director.scheduler.interval_s} 秒` : "",
        director.interval_hint_s ? `建议 ${director.interval_hint_s} 秒` : "",
      ]
        .filter(Boolean)
        .join(" · "),
    }),
  );
  if (history.length === 0) {
    panel.append(emptyNote("导演还没有跑过。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const entry of history.slice(0, 10)) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: entry.summary || entry.action || entry.kind || "" }),
          el("div", {
            class: "list-row-sub",
            text: [entry.weather, ctx.format.time(entry.created_at ?? entry.at)].filter(Boolean).join(" · "),
          }),
        ),
      ),
    );
  }
  panel.append(list);
}

async function renderNpcs(panel, id, ctx) {
  panel.append(groupTitle("NPC"));
  let payload;
  try {
    payload = await endpoints.worldNpcs(id);
  } catch (error) {
    panel.append(emptyNote(`NPC 读不出来：${errorMessage(error)}`));
    return;
  }
  const npcs = asList(payload?.npcs ?? payload);
  if (npcs.length === 0) {
    panel.append(emptyNote("这个世界还没有 NPC。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const npc of npcs) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title" }, npc.name || npc.id, npc.is_alive === false ? badge("已故", "muted") : null),
          el("div", {
            class: "list-row-sub",
            text: [
              npc.activity_tier ? `档位 ${npc.activity_tier}` : "",
              npc.importance !== undefined ? `重要度 ${Number(npc.importance).toFixed(2)}` : "",
              npc.current_poi_id ? `位置 ${npc.current_poi_id}` : "",
            ]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
      ),
    );
  }
  panel.append(list);
}

async function renderEvents(panel, summary, ctx) {
  panel.append(groupTitle("事件"));
  if (!summary) {
    panel.append(emptyNote("事件汇总读不出来。"));
    return;
  }
  panel.append(
    stateGrid([
      ["事件总数", summary.events_total ?? 0],
      ["已启用", summary.events_enabled ?? 0],
      ["已触发", summary.instances_total ?? 0],
      ["关闭的分类", (summary.categories_disabled ?? []).length ? summary.categories_disabled.join("、") : "无"],
    ]),
  );

  const recent = asList(summary.recent_instances);
  if (recent.length === 0) {
    panel.append(emptyNote("还没有触发过事件。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const instance of recent) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: instance.event_name || instance.event_id || instance.id || "" }),
          el("div", {
            class: "list-row-sub",
            text: [instance.status, ctx.format.time(instance.triggered_at ?? instance.created_at)]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
      ),
    );
  }
  panel.append(list);
}

export function mount() {
  // 详情页的按钮在渲染时绑定，不需要一次性挂载。
}
