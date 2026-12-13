// 隙间 WebUI — 世界详情
//
// 路由 #/worlds/<id>/<tab>。设计 §2.6 / §4 的五个标签：
//   overview  环境 + 算力 + NPC 计数 + 文档路径，底部是导演历史
//   pois      POI 三级树（map / region / leaf）+ 交通方式 + 场景互动
//   npcs      NPC 列表 + 档位切换 + 世界预算
//   events    事件库 + 已触发实例 + 分类开关
//   plot      剧情运行时列表 + 节点进度 + 手动推进
//
// 所有数据都来自 Core 现有路由；读不到的段落在原处说明原因，不伪造内容。

import { api } from "../api.js";
import { TABS } from "../core/router.js";
import {
  asList,
  badge,
  button,
  clear,
  el,
  emptyNote,
  groupTitle,
  smallButton,
} from "../core/dom.js";
import { errorMessage } from "../core/errors.js";
import { endpoints } from "../core/endpoints.js";

const TAB_LABELS = {
  overview: "概览",
  pois: "地点",
  npcs: "角色",
  events: "事件",
  plot: "剧情",
};

const POI_KINDS = [
  ["map", "地图"],
  ["region", "区域"],
  ["leaf", "地点"],
];

const NPC_TIERS = [
  ["high_active", "高频活跃"],
  ["low_active", "低频活跃"],
  ["idle", "空闲"],
];

const EVENT_KINDS = [
  ["common", "普通事件"],
  ["custom", "自定义事件"],
  ["incident", "突发事件"],
];

const TARGET_TYPES = [
  ["npc", "NPC"],
  ["object", "物件"],
  ["mechanism", "机关"],
];

const PLOT_STATUS_LABELS = {
  running: "运行中",
  paused: "已暂停",
  completed: "已完成",
  failed: "已失败",
};

const INSTANCE_STATUS_LABELS = {
  open: "待处理",
  resolved: "已处理",
  lost_priority_race: "同批未触发",
};

// ---------------------------------------------------------------- 小工具

function formNote(text = "", kind = "") {
  return el("p", {
    class: `form-status ${kind}`.trim(),
    role: "status",
    "aria-live": "polite",
    text,
  });
}

function isMissingEndpoint(error) {
  return /HTTP 404/.test(String(error?.message ?? error));
}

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

function kindLabel(kind, table) {
  return table.find(([value]) => value === kind)?.[1] ?? kind ?? "—";
}

function triggerSummary(trigger) {
  if (!trigger || typeof trigger !== "object") return "无触发器";
  if (trigger.type === "time") {
    const hour = String(trigger.hour ?? 0).padStart(2, "0");
    const minute = String(trigger.minute ?? 0).padStart(2, "0");
    return `每天 ${hour}:${minute}`;
  }
  if (trigger.type === "interval") return `每 ${trigger.seconds} 秒`;
  if (trigger.type === "probability") return `每次 tick ${trigger.per_tick}`;
  if (trigger.type === "condition") return `${trigger.field} ${trigger.op} ${trigger.value}`;
  return String(trigger.type);
}

function flattenTree(tree, depth = 0, output = []) {
  for (const node of tree) {
    output.push({ ...node, depth });
    if (Array.isArray(node.children) && node.children.length) {
      flattenTree(node.children, depth + 1, output);
    }
  }
  return output;
}

// ---------------------------------------------------------------- 主入口

export async function render(root, ctx) {
  const route = ctx.route?.() ?? {};
  const id = route.id;
  if (!id) {
    clear(root);
    return;
  }
  clear(root);
  root.append(emptyNote("正在读取世界状态…"));

  let world;
  try {
    world = await api.worldState(id);
  } catch (error) {
    clear(root);
    root.append(emptyNote(`世界读不出来：${errorMessage(error)}`));
    return;
  }

  const tab = TABS.worlds.includes(route.tab) ? route.tab : TABS.worlds[0];
  clear(root);
  root.append(
    el(
      "div",
      { class: "detail-head" },
      el("h2", { text: world.name || id }),
      el("span", { class: "list-row-sub", text: world.world_id || id }),
      el(
        "div",
        { class: "detail-actions" },
        button("返回列表", () => ctx.navigate({ view: "worlds" })),
        world.is_active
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
  if (tab === "overview") await renderOverview(panel, id, world, ctx);
  if (tab === "pois") await renderPois(panel, id, ctx);
  if (tab === "npcs") await renderNpcs(panel, id, ctx);
  if (tab === "events") await renderEvents(panel, id, ctx);
  if (tab === "plot") await renderPlots(panel, id, ctx);
}

async function refresh(panel, ctx) {
  if (panel.parentElement) await render(panel.parentElement, ctx);
}

// ---------------------------------------------------------------- 概览

async function renderOverview(panel, id, world, ctx) {
  const envGrid = stateGrid([
    ["天气", world.environment?.weather],
    ["时刻", ctx.format.clock(world.environment?.time_of_day)],
    ["光照", world.environment?.light_level],
    ["环境音", world.environment?.ambient_audio],
    ["NPC", world.npc_count ?? 0],
    ["更新", ctx.format.time(world.last_active_at ?? world.updated_at)],
  ]);
  panel.append(groupTitle("环境"), envGrid);

  // 世界速度：倍率 = 现实 1 秒推进多少世界秒。60 表示 1 秒走 1 分钟。
  const speedSelect = el("select", { class: "model-select" });
  for (const [value, label] of [
    [1, "1×（现实时间）"],
    [10, "10×（1 秒 = 10 秒）"],
    [60, "60×（1 秒 = 1 分钟）"],
    [300, "300×（1 秒 = 5 分钟）"],
  ]) {
    speedSelect.append(el("option", { value, text: label }));
  }
  const currentScale = Number(world.environment?.time_scale) || 60;
  speedSelect.value = String([1, 10, 60, 300].includes(currentScale) ? currentScale : 60);
  speedSelect.addEventListener("change", async () => {
    const next = Number(speedSelect.value);
    try {
      await api.patchWorldEnvironment(id, { time_scale: next });
      ctx.toast(`世界速度已改为 ${next}×`);
      await refresh(panel, ctx);
    } catch (error) {
      ctx.toast(`改速度失败：${errorMessage(error)}`, "error");
    }
  });
  panel.append(
    el(
      "div",
      { class: "filter-bar" },
      el("span", { class: "list-row-sub", text: "世界速度" }),
      speedSelect,
      el("span", { class: "list-row-sub", text: "60× 时现实 1 秒走世界 1 分钟" }),
    ),
  );

  // AI 导演：把「有没有在介入」摆在概览页，而不是藏在标签页里。
  const directorBrief = el("div", { class: "card" });
  panel.append(groupTitle("AI 导演"), directorBrief);
  const paintDirector = async () => {
    let director;
    try {
      director = await endpoints.worldDirector(id);
    } catch (error) {
      clear(directorBrief);
      directorBrief.append(emptyNote(`导演状态读不出来：${errorMessage(error)}`));
      return;
    }
    const history = asList(director.history);
    const last = history[0];
    const applied = last?.applied && typeof last.applied === "object"
      ? Object.keys(last.applied).join("、")
      : "";
    const status = director.scheduler?.running ? "调度器运行中" : "调度器未运行";
    const recent = last
      ? `最近一次 ${ctx.format.time(last.at)}${applied ? `，应用了 ${applied}` : ""}`
      : "还没有跑过";
    clear(directorBrief);
    directorBrief.append(
      el("p", { class: "prose", text: `${status}；${recent}。` }),
      el("button", {
        class: "button",
        type: "button",
        text: "现在让导演决定一次",
        onClick: async (event) => {
          const button = event.currentTarget;
          button.disabled = true;
          try {
            const result = await endpoints.runWorldDirector(id);
            const keys = Object.keys(result?.applied ?? {}).join("、");
            ctx.toast(keys ? `导演已应用：${keys}` : "导演跑完，本轮没有改动");
            await paintDirector();
          } catch (error) {
            ctx.toast(`导演调用失败：${errorMessage(error)}`, "error");
          } finally {
            button.disabled = false;
          }
        },
      }),
    );
  };
  await paintDirector();

  // 世界在跑，面板也要自己动；不在当前页面时停掉，避免定时器泄漏。
  const timer = setInterval(async () => {
    if (!panel.isConnected) {
      clearInterval(timer);
      return;
    }
    try {
      const next = await api.worldState(id);
      const env = next.environment ?? {};
      const values = [
        env.weather,
        ctx.format.clock(env.time_of_day),
        env.light_level,
        env.ambient_audio,
        next.npc_count ?? 0,
        ctx.format.time(next.last_active_at ?? next.updated_at),
      ];
      envGrid.querySelectorAll(".state-cell .v").forEach((node, index) => {
        if (values[index] !== undefined) node.textContent = String(values[index] ?? "—");
      });
    } catch {
      /* 面板刷新失败不打断阅读 */
    }
  }, 5000);
  if (typeof window !== "undefined") {
    window.addEventListener("pagehide", () => clearInterval(timer), { once: true });
  }

  const compute = world.compute_config ?? {};
  const computeCells = Object.entries(compute).filter(([, value]) => typeof value !== "object");
  panel.append(groupTitle("算力配置"));
  panel.append(
    computeCells.length ? stateGrid(computeCells.map(([key, value]) => [key, value])) : emptyNote("这个世界的算力还没配置。"),
  );

  panel.append(groupTitle("文档"));
  panel.append(
    stateGrid([
      ["世界文档", world.world_doc_path || "未设置"],
      ["配置文件", world.config_path || "未设置"],
      ["状态文档", world.state_doc_path || "未设置"],
    ]),
  );

  panel.append(groupTitle("导演"));
  let director;
  try {
    director = await endpoints.worldDirector(id);
  } catch (error) {
    panel.append(emptyNote(`导演状态读不出来：${errorMessage(error)}`));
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
  const history = asList(director.history);
  if (history.length === 0) {
    panel.append(emptyNote("导演还没有跑过。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const entry of history.slice(0, 10)) {
    const applied = entry.applied;
    const appliedText =
      applied && typeof applied === "object"
        ? Object.keys(applied).join("、")
        : applied
          ? String(applied)
          : "";
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", {
            class: "list-row-title",
            text: entry.note || entry.summary || entry.reason || entry.action || entry.kind || "一轮决策",
          }),
          el("div", {
            class: "list-row-sub",
            text: [
              appliedText ? `改动 ${appliedText}` : "",
              entry.weather ? `天气 ${entry.weather}` : "",
              entry.time_of_day !== undefined ? `时刻 ${ctx.format.clock(entry.time_of_day)}` : "",
              ctx.format.time(entry.created_at ?? entry.at),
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

// ---------------------------------------------------------------- 地点

function poiTreeBox(tree, ctx, panel) {
  const box = el("div", { class: "poi-tree" });
  const renderNode = (node) => {
    const row = el(
      "div",
      { class: "tree-node" },
      el(
        "div",
        { class: "tree-row" },
        badge(kindLabel(node.kind, POI_KINDS), node.kind === "map" ? "active" : "muted"),
        el("span", { class: "list-row-title", text: node.name || node.id }),
        el("span", { class: "list-row-sub", text: node.id }),
        el("span", { class: "spacer" }),
        smallButton("删除", async () => {
          const ok = await ctx.confirmSheet({
            title: `删除地点「${node.name || node.id}」？`,
            message: "子地点会和它一起删除，不能恢复。",
          });
          if (!ok) return;
          try {
            await api.deletePoi(node.id);
            ctx.toast("地点已删除");
            await refresh(panel, ctx);
          } catch (error) {
            ctx.toast(`删除失败：${errorMessage(error)}`, "error");
          }
        }),
      ),
    );
    if (Array.isArray(node.children) && node.children.length) {
      const children = el("div", { class: "tree-children" });
      for (const child of node.children) children.append(renderNode(child));
      row.append(children);
    }
    return row;
  };
  for (const node of tree) box.append(renderNode(node));
  return box;
}

async function renderPois(panel, id, ctx) {
  const [treePayload, modesPayload, interactionsPayload] = await Promise.all([
    api.worldPoiTree(id).catch((error) => ({ error })),
    api.travelModes(id).catch((error) => ({ error })),
    api.sceneInteractions(id).catch((error) => ({ error })),
  ]);
  const tree = treePayload?.error ? [] : asList(treePayload?.tree ?? treePayload);
  const modes = modesPayload?.error ? [] : asList(modesPayload);
  const interactions = interactionsPayload?.error ? [] : asList(interactionsPayload);

  // 地点树
  panel.append(groupTitle("地点树"));
  if (treePayload?.error) {
    panel.append(emptyNote(`地点读不出来：${errorMessage(treePayload.error)}`));
  } else if (tree.length === 0) {
    panel.append(emptyNote("还没有地点。先建一张地图，再在它下面建区域和地点。"));
  } else {
    panel.append(poiTreeBox(tree, ctx, panel));
  }

  const flat = flattenTree(tree);
  const parentsFor = (kind) =>
    flat.filter((node) => node.kind === (kind === "region" ? "map" : "region"));

  async function openCreatePOI() {
    if (isMissingEndpoint(treePayload?.error)) {
      ctx.toast("当前 Core 还没有地点接口", "error");
      return;
    }
    const values = await ctx.openForm({
      title: "新建地点",
      fields: [
        { name: "name", label: "名字", placeholder: "例如：雾港码头" },
        {
          name: "kind",
          label: "类型",
          type: "select",
          value: "map",
          options: POI_KINDS.map(([value, label]) => ({ value, label })),
          onChange: (value, inputs) => {
            const parentInput = inputs.get("parent_id");
            if (!parentInput) return;
            clear(parentInput);
            if (value === "map") {
              parentInput.append(el("option", { value: "", text: "不需要上级" }));
              parentInput.value = "";
              return;
            }
            const options = parentsFor(value);
            if (options.length === 0) {
              parentInput.append(
                el("option", {
                  value: "",
                  text: `还没有可用的${value === "region" ? "地图" : "区域"}`,
                }),
              );
              parentInput.value = "";
              return;
            }
            for (const option of options) {
              parentInput.append(
                el("option", {
                  value: option.id,
                  text: `${"　".repeat(option.depth)}${option.name || option.id}`,
                }),
              );
            }
            parentInput.value = options[0].id;
          },
        },
        {
          name: "parent_id",
          label: "上级",
          type: "select",
          value: "",
          options: [{ value: "", label: "不需要上级" }],
          hint: "地图不需要上级；区域挂在地图下；地点挂在区域下。",
        },
        { name: "description", label: "说明", type: "textarea", rows: 3 },
      ],
      submitLabel: "创建",
    });
    if (!values) return;
    if (!values.name) {
      ctx.toast("地点名字不能为空", "error");
      return;
    }
    if (values.kind !== "map" && !values.parent_id) {
      ctx.toast(`先建一个${values.kind === "region" ? "地图" : "区域"}，再把它挂上去`, "error");
      return;
    }
    try {
      await api.createPoi({
        world_id: id,
        name: values.name,
        kind: values.kind,
        parent_id: values.kind === "map" ? null : values.parent_id,
        description: values.description ?? "",
      });
      ctx.toast("地点已创建");
      await refresh(panel, ctx);
    } catch (error) {
      ctx.toast(`创建失败：${errorMessage(error)}`, "error");
    }
  }

  panel.append(el("div", { class: "detail-actions" }, button("新建地点", openCreatePOI, "primary")));

  // 交通方式
  panel.append(groupTitle("交通方式"));
  if (modesPayload?.error) {
    panel.append(emptyNote(`交通方式读不出来：${errorMessage(modesPayload.error)}`));
  } else if (modes.length === 0) {
    panel.append(emptyNote("还没有交通方式。"));
  } else {
    const list = el("div", { class: "list" });
    for (const mode of modes) {
      list.append(
        el(
          "div",
          { class: "list-row" },
          el(
            "div",
            { class: "list-row-main" },
            el("div", { class: "list-row-title", text: mode.name || mode.id }),
            el("div", {
              class: "list-row-sub",
              text: [
                `速度 ${Number(mode.speed_factor ?? 1).toFixed(2)} 倍`,
                `体力 ${Number(mode.stamina_cost ?? 0).toFixed(2)}`,
                `事件概率 ${Math.round(Number(mode.event_chance ?? 0) * 100)}%`,
                mode.id,
              ].join(" · "),
            }),
          ),
          el(
            "div",
            { class: "list-row-actions" },
            smallButton("删除", async () => {
              try {
                await api.deleteTravelMode(mode.id);
                ctx.toast("交通方式已删除");
                await refresh(panel, ctx);
              } catch (error) {
                ctx.toast(`删除失败：${errorMessage(error)}`, "error");
              }
            }),
          ),
        ),
      );
    }
    panel.append(list);
  }
  panel.append(
    el(
      "div",
      { class: "detail-actions" },
      button("新建交通方式", async () => {
        const values = await ctx.openForm({
          title: "新建交通方式",
          fields: [
            { name: "name", label: "名字", placeholder: "例如：步行 / 马车" },
            { name: "speed_factor", label: "速度倍率", value: "1", hint: "大于 0 的数字，越大越快。" },
            { name: "stamina_cost", label: "体力消耗", value: "0", hint: "每次出行扣的体力。" },
            { name: "event_chance", label: "事件概率", value: "0", hint: "0 到 1 之间。" },
          ],
          submitLabel: "创建",
        });
        if (!values) return;
        if (!values.name) {
          ctx.toast("交通方式的名字不能为空", "error");
          return;
        }
        const speed = Number(values.speed_factor);
        const stamina = Number(values.stamina_cost);
        const chance = Number(values.event_chance);
        if (!Number.isFinite(speed) || speed <= 0) {
          ctx.toast("速度倍率要填大于 0 的数字", "error");
          return;
        }
        if (!Number.isFinite(stamina) || stamina < 0) {
          ctx.toast("体力消耗要填不小于 0 的数字", "error");
          return;
        }
        if (!Number.isFinite(chance) || chance < 0 || chance > 1) {
          ctx.toast("事件概率要填 0 到 1 之间的数字", "error");
          return;
        }
        try {
          await api.createTravelMode({
            world_id: id,
            name: values.name,
            speed_factor: speed,
            stamina_cost: stamina,
            event_chance: chance,
          });
          ctx.toast("交通方式已创建");
          await refresh(panel, ctx);
        } catch (error) {
          ctx.toast(`创建失败：${errorMessage(error)}`, "error");
        }
      }),
    ),
  );

  // 场景互动
  panel.append(groupTitle("场景互动"));
  if (interactionsPayload?.error) {
    panel.append(emptyNote(`场景互动读不出来：${errorMessage(interactionsPayload.error)}`));
    return;
  }
  const poiNames = new Map(flat.map((node) => [node.id, node.name || node.id]));
  if (interactions.length === 0) {
    panel.append(emptyNote("还没有场景互动。"));
  } else {
    const list = el("div", { class: "list" });
    for (const interaction of interactions) {
      list.append(
        el(
          "div",
          { class: "list-row" },
          el(
            "div",
            { class: "list-row-main" },
            el("div", { class: "list-row-title", text: interaction.action || interaction.id }),
            el("div", {
              class: "list-row-sub",
              text: [
                poiNames.get(interaction.poi_id) ?? interaction.poi_id,
                `${kindLabel(interaction.target_type, TARGET_TYPES)} ${interaction.target_id ?? ""}`.trim(),
                interaction.cooldown_sec !== undefined ? `冷却 ${interaction.cooldown_sec} 秒` : "",
                interaction.id,
              ]
                .filter(Boolean)
                .join(" · "),
            }),
          ),
          el(
            "div",
            { class: "list-row-actions" },
            smallButton("触发", async () => {
              try {
                const result = await api.triggerSceneInteraction(interaction.id);
                ctx.toast(result?.accepted ? "已触发" : `没有触发：${result?.reason ?? "未知原因"}`, result?.accepted ? "info" : "error");
                await refresh(panel, ctx);
              } catch (error) {
                ctx.toast(`触发失败：${errorMessage(error)}`, "error");
              }
            }),
            smallButton("删除", async () => {
              try {
                await api.deleteSceneInteraction(interaction.id);
                ctx.toast("场景互动已删除");
                await refresh(panel, ctx);
              } catch (error) {
                ctx.toast(`删除失败：${errorMessage(error)}`, "error");
              }
            }),
          ),
        ),
      );
    }
    panel.append(list);
  }
  panel.append(
    el(
      "div",
      { class: "detail-actions" },
      button("新建场景互动", async () => {
        if (flat.length === 0) {
          ctx.toast("先建一个地点，再添加场景互动", "error");
          return;
        }
        const values = await ctx.openForm({
          title: "新建场景互动",
          fields: [
            {
              name: "poi_id",
              label: "地点",
              type: "select",
              value: flat[0].id,
              options: flat.map((node) => ({
                value: node.id,
                label: `${"　".repeat(node.depth)}${node.name || node.id}`,
              })),
            },
            {
              name: "target_type",
              label: "作用对象",
              type: "select",
              value: "npc",
              options: TARGET_TYPES.map(([value, label]) => ({ value, label })),
            },
            { name: "target_id", label: "对象 ID", placeholder: "NPC 或物件的 id" },
            { name: "action", label: "动作", placeholder: "例如：检查货箱" },
            { name: "cooldown_sec", label: "冷却（秒）", value: "3" },
          ],
          submitLabel: "创建",
        });
        if (!values) return;
        if (!values.target_id || !values.action) {
          ctx.toast("对象 ID 和动作都要填", "error");
          return;
        }
        const cooldown = Number(values.cooldown_sec);
        if (!Number.isFinite(cooldown) || cooldown < 0) {
          ctx.toast("冷却要填不小于 0 的秒数", "error");
          return;
        }
        try {
          await api.createSceneInteraction({
            world_id: id,
            poi_id: values.poi_id,
            target_type: values.target_type,
            target_id: values.target_id,
            action: values.action,
            cooldown_sec: Math.round(cooldown),
          });
          ctx.toast("场景互动已创建");
          await refresh(panel, ctx);
        } catch (error) {
          ctx.toast(`创建失败：${errorMessage(error)}`, "error");
        }
      }),
    ),
  );
}

// ---------------------------------------------------------------- NPC

async function renderNpcs(panel, id, ctx) {
  const [payload, budget] = await Promise.all([
    api.worldNpcs(id).catch((error) => ({ error })),
    api.worldComputeSummary(id).catch(() => null),
  ]);
  if (payload?.error) {
    panel.append(emptyNote(`NPC 读不出来：${errorMessage(payload.error)}`));
    return;
  }
  if (budget) {
    const cells = Object.entries(budget).filter(([, value]) => typeof value !== "object");
    if (cells.length) {
      panel.append(groupTitle("世界预算"), stateGrid(cells.map(([key, value]) => [key, value])));
    }
  }
  const npcs = asList(payload?.npcs ?? payload);
  panel.append(groupTitle("NPC"));
  if (npcs.length === 0) {
    panel.append(emptyNote("这个世界还没有 NPC。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const npc of npcs) {
    const tierSelect = el("select", { class: "model-select" });
    for (const [value, label] of NPC_TIERS) tierSelect.append(el("option", { value, text: label }));
    tierSelect.value = NPC_TIERS.some(([value]) => value === npc.activity_tier)
      ? npc.activity_tier
      : "low_active";
    tierSelect.addEventListener("change", async () => {
      const next = tierSelect.value;
      // 先刷新界面（下拉框本身已是新值），再持久化；失败回退。
      try {
        await api.setNpcTier(npc.id, next);
        ctx.toast("档位已更新");
        await refresh(panel, ctx);
      } catch (error) {
        tierSelect.value = NPC_TIERS.some(([value]) => value === npc.activity_tier)
          ? npc.activity_tier
          : "low_active";
        ctx.toast(`档位修改失败：${errorMessage(error)}`, "error");
      }
    });
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el(
            "div",
            { class: "list-row-title" },
            npc.name || npc.id,
            npc.is_alive === false ? badge("已故", "muted") : null,
          ),
          el("div", {
            class: "list-row-sub",
            text: [
              npc.importance !== undefined ? `重要度 ${Number(npc.importance).toFixed(2)}` : "",
              npc.compute_budget !== undefined ? `预算 ${npc.compute_budget}` : "",
              npc.current_poi_id ? `位置 ${npc.current_poi_id}` : "",
              npc.id,
            ]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
        el("div", { class: "list-row-actions" }, tierSelect),
      ),
    );
  }
  panel.append(list);
}

// ---------------------------------------------------------------- 事件

async function renderEvents(panel, id, ctx) {
  const [summary, eventsPayload, instancesPayload, categoriesPayload] = await Promise.all([
    endpoints.worldEventsSummary(id).catch((error) => ({ error })),
    api.worldEvents(id).catch((error) => ({ error })),
    api.eventInstances(id).catch((error) => ({ error })),
    api.eventCategories(id).catch((error) => ({ error })),
  ]);

  panel.append(groupTitle("事件汇总"));
  if (summary?.error) {
    panel.append(emptyNote(`事件汇总读不出来：${errorMessage(summary.error)}`));
  } else {
    panel.append(
      stateGrid([
        ["事件总数", summary.events_total ?? 0],
        ["已启用", summary.events_enabled ?? 0],
        ["已触发", summary.instances_total ?? 0],
      ]),
    );
  }

  // 分类开关
  panel.append(groupTitle("分类开关"));
  let disabled = [];
  if (categoriesPayload?.error) {
    panel.append(emptyNote(`分类开关读不出来：${errorMessage(categoriesPayload.error)}`));
  } else {
    disabled = asList(categoriesPayload?.disabled);
    const box = el("div", { class: "filter-bar" });
    for (const [kind, label] of EVENT_KINDS) {
      const checkbox = el("input", { type: "checkbox", "aria-label": label });
      checkbox.checked = disabled.includes(kind);
      const item = el(
        "label",
        { class: "inline-label" },
        checkbox,
        el("span", { text: label }),
      );
      checkbox.addEventListener("change", async () => {
        const next = checkbox.checked;
        try {
          await api.setEventCategory(id, kind, next);
          ctx.toast(next ? `${label}已关闭` : `${label}已开启`);
          await refresh(panel, ctx);
        } catch (error) {
          checkbox.checked = !next;
          ctx.toast(`分类开关保存失败：${errorMessage(error)}`, "error");
        }
      });
      box.append(item);
    }
    panel.append(box);
  }

  // 事件库
  panel.append(groupTitle("事件库"));
  if (eventsPayload?.error) {
    panel.append(emptyNote(`事件库读不出来：${errorMessage(eventsPayload.error)}`));
  } else {
    const events = asList(eventsPayload);
    if (events.length === 0) {
      panel.append(emptyNote("还没有事件。事件由世界资源包或 DevKit 导入。"));
    } else {
      const list = el("div", { class: "list" });
      for (const event of events) {
        const enabled = event.is_enabled !== false;
        list.append(
          el(
            "div",
            { class: "list-row" },
            el(
              "div",
              { class: "list-row-main" },
              el(
                "div",
                { class: "list-row-title" },
                event.name || event.id,
                enabled ? badge("启用", "active") : badge("停用", "muted"),
              ),
              el("div", {
                class: "list-row-sub",
                text: [
                  kindLabel(event.kind, EVENT_KINDS),
                  triggerSummary(event.trigger_config),
                  event.priority !== undefined ? `优先级 ${event.priority}` : "",
                  event.id,
                ]
                  .filter(Boolean)
                  .join(" · "),
              }),
            ),
            el(
              "div",
              { class: "list-row-actions" },
              smallButton(enabled ? "停用" : "启用", async () => {
                try {
                  await api.updateEvent(event.id, { is_enabled: !enabled });
                  ctx.toast(enabled ? "事件已停用" : "事件已启用");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`修改失败：${errorMessage(error)}`, "error");
                }
              }),
              smallButton("删除", async () => {
                const ok = await ctx.confirmSheet({
                  title: `删除事件「${event.name || event.id}」？`,
                  message: "事件定义会从事件库里移除，已触发的实例保留。",
                });
                if (!ok) return;
                try {
                  await api.deleteEvent(event.id);
                  ctx.toast("事件已删除");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`删除失败：${errorMessage(error)}`, "error");
                }
              }),
            ),
          ),
        );
      }
      panel.append(list);
    }
  }

  // 已触发实例
  panel.append(groupTitle("已触发实例"));
  if (instancesPayload?.error) {
    panel.append(emptyNote(`实例读不出来：${errorMessage(instancesPayload.error)}`));
    return;
  }
  const instances = asList(instancesPayload);
  if (instances.length === 0) {
    panel.append(emptyNote("还没有触发过事件。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const instance of instances) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el(
            "div",
            { class: "list-row-title" },
            instance.event_name || instance.event_id || instance.id,
            instance.status === "resolved"
              ? badge("已处理", "active")
              : badge(INSTANCE_STATUS_LABELS[instance.status] ?? instance.status ?? "未处理", "pending"),
          ),
          el("div", {
            class: "list-row-sub",
            text: [ctx.format.time(instance.triggered_at ?? instance.created_at), instance.id]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          instance.status === "resolved"
            ? null
            : smallButton("标记已处理", async () => {
                try {
                  await api.resolveEventInstance(instance.id);
                  ctx.toast("已标记处理完成");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`标记失败：${errorMessage(error)}`, "error");
                }
              }),
        ),
      ),
    );
  }
  panel.append(list);
}

// ---------------------------------------------------------------- 剧情

function plotNodeTitle(node) {
  return node.title || node.name || node.label || node.id;
}

async function renderPlots(panel, id, ctx) {
  let runtimes;
  try {
    runtimes = asList(await api.plotRuntimes(id));
  } catch (error) {
    panel.append(
      isMissingEndpoint(error)
        ? emptyNote("当前 Core 还没有剧情运行时接口（设计 §4.6）。")
        : emptyNote(`剧情运行时读不出来：${errorMessage(error)}`),
    );
    return;
  }
  if (runtimes.length === 0) {
    panel.append(emptyNote("这个世界还没有剧情运行时。剧情只读，手动推进按钮在运行时卡片里。"));
    return;
  }

  for (const runtime of runtimes) {
    let nodes = [];
    let nodesError = null;
    try {
      nodes = asList(await api.plotRuntimeNodes(runtime.id));
    } catch (error) {
      nodesError = error;
    }
    const completed = Array.isArray(runtime.completed_nodes) ? runtime.completed_nodes.length : 0;
    const current = nodes.find((node) => node.is_current) ?? null;
    const card = el(
      "div",
      { class: "detail-panel" },
      el(
        "div",
        { class: "detail-head" },
        el("h2", { text: runtime.plot_id || runtime.id }),
        badge(PLOT_STATUS_LABELS[runtime.status] ?? runtime.status ?? "unknown", runtime.status === "running" ? "active" : "muted"),
        el("span", {
          class: "list-row-sub",
          text: `完成 ${completed} / ${nodes.length || "?"} 个节点`,
        }),
        el(
          "div",
          { class: "detail-actions" },
          button("推进", () => advance(runtime, nodes, ctx, panel), "primary"),
          runtime.status === "paused"
            ? button("继续", async () => {
                try {
                  await api.resumePlotRuntime(runtime.id);
                  ctx.toast("剧情已继续");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`继续失败：${errorMessage(error)}`, "error");
                }
              })
            : button("暂停", async () => {
                try {
                  await api.pausePlotRuntime(runtime.id);
                  ctx.toast("剧情已暂停");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`暂停失败：${errorMessage(error)}`, "error");
                }
              }),
          smallButton("刷新", () => refresh(panel, ctx)),
        ),
      ),
      stateGrid([
        ["当前节点", current ? plotNodeTitle(current) : runtime.current_node_id ?? "—"],
        ["创建", ctx.format.dateTime(runtime.started_at)],
        ["更新", ctx.format.dateTime(runtime.updated_at)],
        ["变量", String(Object.keys(runtime.variables ?? {}).length)],
      ]),
    );
    if (nodesError) {
      card.append(emptyNote(`节点读不出来：${errorMessage(nodesError)}`));
    } else if (nodes.length) {
      const list = el("div", { class: "list" });
      for (const node of nodes) {
        list.append(
          el(
            "div",
            { class: "list-row" },
            el(
              "div",
              { class: "list-row-main" },
              el(
                "div",
                { class: "list-row-title" },
                plotNodeTitle(node),
                node.is_current ? badge("当前", "active") : null,
                node.is_completed ? badge("已完成", "muted") : null,
                !node.is_completed && !node.is_unlocked ? badge("未解锁", "muted") : null,
              ),
              el("div", {
                class: "list-row-sub",
                text: [node.type, node.id].filter(Boolean).join(" · "),
              }),
            ),
          ),
        );
      }
      card.append(list);
    }
    panel.append(card);
  }
}

async function advance(runtime, nodes, ctx, panel) {
  const current = nodes.find((node) => node.is_current) ?? null;
  let chooseEdgeID = null;
  if (current?.type === "choice") {
    let edges = [];
    try {
      edges = asList(await api.plotRuntimeEdges(runtime.id, current.id));
    } catch (error) {
      ctx.toast(`选项读不出来：${errorMessage(error)}`, "error");
      return;
    }
    if (edges.length === 0) {
      ctx.toast("当前是选择节点，但没有可选分支", "error");
      return;
    }
    const values = await ctx.openForm({
      title: "选择分支",
      fields: [
        {
          name: "edge_id",
          label: "走向",
          type: "select",
          value: edges[0].id,
          options: edges.map((edge) => ({
            value: edge.id,
            label: edge.label || edge.title || edge.id,
          })),
        },
      ],
      submitLabel: "推进",
    });
    if (!values?.edge_id) return;
    chooseEdgeID = values.edge_id;
  }
  try {
    await api.advancePlotRuntime(runtime.id, chooseEdgeID);
    ctx.toast("剧情已推进");
    await refresh(panel, ctx);
  } catch (error) {
    ctx.toast(`推进失败：${errorMessage(error)}`, "error");
  }
}
