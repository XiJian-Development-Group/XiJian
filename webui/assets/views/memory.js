// 隙间 WebUI — 记忆
//
// 设计 §2.6 / §3.10 / §3.6：
//   筛选     角色（路由参数）/ 长期短期 / 正常归档已删除 / 来源
//   批量     归档 / 删除 / 提升为长期，另一组「遗忘」走 memory/forget
//   单条详情 衰减分、访问次数、来源引用、嵌入模型、引用记录
//   配置面板 八项参数 + 三项新增（Core 没有的项按能力检测禁用并说明）
//   其它     整合按钮、页面级引用记录
//
// 后端还没落地的能力（归档字段、引用记录路由、配置新增三项）都在界面上
// 直接说明「当前 Core 不支持」，不回填假数据。筛选在客户端做，因为
// /memory/entries 目前只接受 character_id / importance / tag。

import { api } from "../api.js";
import { endpoints } from "../core/endpoints.js";
import { openNodeSheet } from "../components/sheet.js";
import {
  asList,
  badge,
  button,
  clear,
  el,
  emptyNote,
  field,
  groupTitle,
  smallButton,
} from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

// 视图自己的筛选条件：不进全局 store，换视图再回来仍保留。
const filters = { characterID: "", query: "", type: "", status: "normal", source: "" };
const selection = new Set();
let lastOpenedEntry = null;
// 批量操作后要重画列表，状态行会被重建；先用一条待显示的消息把它带过去。
let pendingNote = null;

const TYPE_OPTIONS = [
  ["", "全部类型"],
  ["long", "长期"],
  ["short", "短期"],
];

const STATUS_OPTIONS = [
  ["normal", "正常"],
  ["all", "全部状态"],
  ["archived", "已归档"],
  ["deleted", "已删除"],
];

const SOURCE_OPTIONS = [
  ["", "全部来源"],
  ["dialogue", "对话"],
  ["manual", "手动"],
  ["world_event", "世界事件"],
  ["derived", "派生"],
];

const CONFIG_FIELDS = [
  { key: "max_long_term", label: "长期记忆上限", type: "number", min: 0, max: 100000, step: 1, hint: "超出后按重要度淘汰。" },
  { key: "long_term_importance_min", label: "长期记忆最低重要度", type: "number", min: 0, max: 1, step: 0.01, hint: "达到这个值才允许晋升为长期。" },
  { key: "max_short_term", label: "短期记忆上限", type: "number", min: 0, max: 100000, step: 1, hint: "短期记忆最多保留多少条。" },
  { key: "short_term_decay_rate", label: "短期记忆衰减率", type: "number", min: 0, max: 1, step: 0.005, hint: "每小时衰减的强度比例。" },
  { key: "short_term_importance_min", label: "短期记忆最低重要度", type: "number", min: 0, max: 1, step: 0.01, hint: "低于它的条目不进入回忆块。" },
  { key: "max_context_tokens", label: "回忆块 token 预算", type: "number", min: 0, max: 200000, step: 128, hint: "装进对话上下文的记忆块上限。" },
  { key: "reserve_tokens_for_reply", label: "回复预留 token", type: "number", min: 0, max: 200000, step: 128, hint: "给模型回复留出的空间。" },
  { key: "force_recall_on_history", label: "每轮强制回忆", type: "select", options: [["1", "开启"], ["0", "关闭"]], hint: "每轮对话都走一次召回。" },
];

// 设计 §3.10 的三项新增。Core 返回里没有这个键时不写入，只显示说明。
const CONFIG_NEW_FIELDS = [
  { key: "auto_consolidate", label: "参与自动整合", type: "select", options: [["1", "开启"], ["0", "关闭"]], hint: "设计 §3.10 新增项。" },
  { key: "dedup_semantic_threshold", label: "语义去重余弦阈值", type: "number", min: 0, max: 1, step: 0.01, hint: "设计 §3.10 新增项。" },
  { key: "importance_boost_on_citation", label: "被引用时的重要性加成", type: "number", min: 0, max: 1, step: 0.01, hint: "设计 §3.10 新增项。" },
];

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

function characterLabel(entry, ctx) {
  const character = ctx.characterByID?.(entry.character_id);
  return character ? ctx.characterName(character) : entry.character_id || "未绑定角色";
}

function typeLabel(entry) {
  return entry.type === "long" ? "长期" : "短期";
}

function sourceLabel(source) {
  return SOURCE_OPTIONS.find(([value]) => value === source)?.[1] ?? source ?? "未知来源";
}

function entryMeta(entry, ctx) {
  const importance = Number(entry.importance ?? 0);
  const decay = entry.decay_score === undefined ? null : Number(entry.decay_score);
  return [
    characterLabel(entry, ctx),
    typeLabel(entry),
    sourceLabel(entry.source),
    importance > 0 ? `重要度 ${importance.toFixed(2)}` : "",
    decay !== null ? `衰减 ${decay.toFixed(2)}` : "",
    entry.access_count !== undefined ? `访问 ${entry.access_count} 次` : "",
    entry.embedding_model ? `嵌入 ${entry.embedding_model}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

function entryBadges(entry) {
  const badges = [];
  if (entry.deleted_at) badges.push(badge("已删除", "muted"));
  else if (entry.archived) badges.push(badge("已归档", "muted"));
  else if (entry.type === "long") badges.push(badge("长期", "active"));
  return badges;
}

function applyFilters(list) {
  return list.filter((entry) => {
    if (filters.type && entry.type !== filters.type) return false;
    if (filters.status === "archived" && !entry.archived) return false;
    if (filters.status === "deleted" && !entry.deleted_at) return false;
    if (filters.status === "normal" && (entry.archived || entry.deleted_at)) return false;
    if (filters.source && entry.source !== filters.source) return false;
    return true;
  });
}

function syncFilterFromRoute(ctx) {
  const route = ctx.route?.() ?? {};
  if (route.view !== "memory") return;
  const character = route.query?.character ?? "";
  if (character !== filters.characterID) filters.characterID = character;
}

// ---------------------------------------------------------------- 顶部筛选框

function fillCharacterFilter(ctx) {
  const select = document.querySelector("#memoryCharacterFilter");
  if (!select) return;
  clear(select);
  select.append(el("option", { value: "", text: "全部角色" }));
  for (const character of ctx.state?.characters ?? []) {
    select.append(el("option", { value: character.id, text: ctx.characterName(character) }));
  }
  select.value = filters.characterID || "";
}

function renderFilterBar(root, ctx) {
  const bar = el("div", { class: "filter-bar" });

  const typeSelect = el("select", { class: "model-select", "aria-label": "记忆类型" });
  for (const [value, label] of TYPE_OPTIONS) typeSelect.append(el("option", { value, text: label }));
  typeSelect.value = filters.type;

  const statusSelect = el("select", { class: "model-select", "aria-label": "记忆状态" });
  for (const [value, label] of STATUS_OPTIONS) statusSelect.append(el("option", { value, text: label }));
  statusSelect.value = filters.status;

  const sourceSelect = el("select", { class: "model-select", "aria-label": "记忆来源" });
  for (const [value, label] of SOURCE_OPTIONS) sourceSelect.append(el("option", { value, text: label }));
  sourceSelect.value = filters.source;

  typeSelect.addEventListener("change", () => {
    filters.type = typeSelect.value;
    selection.clear();
    render(root, ctx);
  });
  statusSelect.addEventListener("change", () => {
    filters.status = statusSelect.value;
    selection.clear();
    render(root, ctx);
  });
  sourceSelect.addEventListener("change", () => {
    filters.source = sourceSelect.value;
    selection.clear();
    render(root, ctx);
  });

  bar.append(typeSelect, statusSelect, sourceSelect);
  root.append(bar);
}

// ---------------------------------------------------------------- 主入口

export async function render(root, ctx) {
  if (!root) return;
  syncFilterFromRoute(ctx);
  fillCharacterFilter(ctx);
  clear(root);

  const query = { limit: 200, include_deleted: 1 };
  if (filters.characterID) query.character_id = filters.characterID;

  let entries;
  try {
    if (filters.query) {
      const hits = asList(
        await endpoints.memorySearch({
          query: filters.query,
          character_id: filters.characterID || null,
          top_k: 50,
        }),
      );
      entries = hits.map((hit) => hit.entry ?? hit);
    } else {
      entries = asList(await api.memoryEntries(query));
    }
  } catch (error) {
    root.append(emptyNote(`记忆读不出来：${errorMessage(error)}`));
    return;
  }

  renderFilterBar(root, ctx);
  const visible = applyFilters(entries);
  const selectedVisible = () => visible.filter((entry) => selection.has(entry.id)).length;
  const countLine = el("p", {
    class: "form-status",
    text: `读到 ${entries.length} 条，当前筛选 ${visible.length} 条，已选 ${selectedVisible()} 条。`,
  });
  root.append(countLine);

  // 批量操作条
  const batchStatus = formNote();
  if (pendingNote) {
    batchStatus.className = `form-status ${pendingNote.kind ?? ""}`.trim();
    batchStatus.textContent = pendingNote.text;
    pendingNote = null;
  }
  const selectAll = el("input", { type: "checkbox", "aria-label": "全选当前列表" });
  const archiveButton = button("归档", () => runBatch("archive", visible, batchStatus, ctx, root), "");
  const promoteButton = button("提升为长期", () => runBatch("promote", visible, batchStatus, ctx, root), "");
  const deleteButton = button("删除", () => runBatch("delete", visible, batchStatus, ctx, root), "danger");
  const forgetButton = button("遗忘", () => runBatch("forget", visible, batchStatus, ctx, root), "danger");
  const clearButton = smallButton("清空选择", () => {
    selection.clear();
    selectAll.checked = false;
    for (const checkbox of root.querySelectorAll(".row-select")) checkbox.checked = false;
    refreshCount();
  });

  function refreshCount() {
    countLine.textContent = `读到 ${entries.length} 条，当前筛选 ${visible.length} 条，已选 ${selectedVisible()} 条。`;
    const has = selectedVisible() > 0;
    for (const node of [archiveButton, promoteButton, deleteButton, forgetButton]) node.disabled = !has;
  }

  selectAll.addEventListener("change", () => {
    for (const checkbox of root.querySelectorAll(".row-select")) {
      checkbox.checked = selectAll.checked;
      if (selectAll.checked) selection.add(checkbox.value);
      else selection.delete(checkbox.value);
    }
    refreshCount();
  });

  root.append(
    el(
      "div",
      { class: "memory-toolbar" },
      el("label", { class: "inline-label" }, selectAll, el("span", { text: "全选" })),
      archiveButton,
      promoteButton,
      deleteButton,
      forgetButton,
      clearButton,
    ),
    batchStatus,
  );
  refreshCount();

  if (visible.length === 0) {
    root.append(
      emptyNote(
        entries.length === 0
          ? "还没有记忆。聊过的东西会慢慢记下来，也可以手动加。"
          : "没有符合当前筛选的记忆。",
      ),
    );
  } else {
    const list = el("div", { class: "list memory-list" });
    for (const entry of visible) {
      const checkbox = el("input", { type: "checkbox", class: "row-select", "aria-label": "选择这条记忆" });
      checkbox.value = entry.id;
      checkbox.checked = selection.has(entry.id);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selection.add(entry.id);
        else selection.delete(entry.id);
        refreshCount();
      });
      list.append(
        el(
          "div",
          { class: "list-row" },
          el("div", { class: "check-cell" }, checkbox),
          el(
            "div",
            { class: "list-row-main" },
            el("div", { class: "list-row-title" }, entry.content ?? "", ...entryBadges(entry)),
            el("div", { class: "list-row-sub", text: entryMeta(entry, ctx) }),
            (entry.tags ?? []).length
              ? el("div", { class: "list-row-sub", text: entry.tags.map((tag) => `#${tag}`).join(" ") })
              : null,
          ),
          el(
            "div",
            { class: "list-row-actions" },
            smallButton("详情", () => openEntryDetail(entry, ctx, () => render(root, ctx))),
            smallButton("编辑", () => editMemory(entry, root, ctx)),
          ),
        ),
      );
    }
    root.append(list);
  }

  await renderConfig(root, ctx);
  await renderCitations(root, ctx);

  // 从角色详情跳过来时直接打开那条记忆。
  const wanted = ctx.route?.()?.query?.entry ?? "";
  if (wanted && wanted !== lastOpenedEntry) {
    let entry = entries.find((item) => item.id === wanted) ?? null;
    if (!entry) {
      // 列表可能只取了前几页，单独把这一条读回来。
      try {
        entry = await api.memoryEntry(wanted);
      } catch {
        entry = null;
      }
    }
    if (entry) {
      lastOpenedEntry = wanted;
      openEntryDetail(entry, ctx, () => render(root, ctx));
    }
  }
}

// ---------------------------------------------------------------- 单条详情

async function openEntryDetail(entry, ctx, reload) {
  const body = el("div", { class: "sheet-body" });
  body.append(
    el("p", { class: "prose", text: entry.content ?? "" }),
    el(
      "div",
      { class: "state-grid" },
      ...[
        ["类型", typeLabel(entry)],
        ["来源", sourceLabel(entry.source)],
        ["重要度", entry.importance === undefined ? "—" : Number(entry.importance).toFixed(2)],
        ["衰减分", entry.decay_score === undefined ? "—" : Number(entry.decay_score).toFixed(3)],
        ["访问次数", entry.access_count ?? "—"],
        ["上次访问", ctx.format.dateTime(entry.last_access_at) || "—"],
        ["来源引用", entry.source_ref_id || "无"],
        ["嵌入模型", entry.embedding_model || "未嵌入"],
        ["可见性", entry.visibility || "private"],
        ["归档", entry.archived ? entry.archived_reason || "已归档" : "否"],
        ["删除时间", ctx.format.dateTime(entry.deleted_at) || "否"],
        ["创建", ctx.format.dateTime(entry.created_at) || "—"],
        ["更新", ctx.format.dateTime(entry.updated_at) || "—"],
        ["ID", entry.id],
      ].map(([key, value]) =>
        el(
          "div",
          { class: "state-cell" },
          el("div", { class: "k", text: key }),
          el("div", { class: "v", text: String(value ?? "—") }),
        ),
      ),
    ),
  );

  body.append(groupTitle("引用记录"));
  const citationBox = el("div", { class: "list" });
  body.append(citationBox);
  loadCitations(citationBox, { entry_id: entry.id }, ctx);

  const footer = el(
    "div",
    { class: "sheet-foot" },
    el("button", { class: "button", type: "button", text: "关闭", onClick: () => sheet.close() }),
    el("button", {
      class: "button",
      type: "button",
      text: "提升为长期",
      onClick: async () => {
        try {
          await api.updateMemory(entry.id, { type: "long" });
          ctx.toast("已提升为长期");
          sheet.close();
          await reload();
        } catch (error) {
          ctx.toast(`提升失败：${errorMessage(error)}`, "error");
        }
      },
    }),
  );
  const sheet = openNodeSheet({ title: "记忆详情", node: body, footer });
}

async function loadCitations(box, query, ctx) {
  clear(box);
  box.append(emptyNote("正在读取引用记录…"));
  let payload;
  try {
    payload = await api.memoryCitations({ ...query, limit: 50 });
  } catch (error) {
    clear(box);
    box.append(
      isMissingEndpoint(error)
        ? emptyNote("当前 Core 还没有引用记录接口（设计 §3.6）。")
        : emptyNote(`引用记录读不出来：${errorMessage(error)}`),
    );
    return;
  }
  const citations = asList(payload);
  clear(box);
  if (citations.length === 0) {
    box.append(emptyNote("还没有引用记录。"));
    return;
  }
  for (const citation of citations) {
    box.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: citation.citation_kind || "引用" }),
          el("div", {
            class: "list-row-sub",
            text: [
              citation.response_id ? `回复 ${citation.response_id}` : "",
              citation.session_id ? `会话 ${citation.session_id}` : "",
              ctx.format.dateTime(citation.created_at),
            ]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- 编辑

async function editMemory(entry, root, ctx) {
  const values = await ctx.openForm({
    title: "编辑记忆",
    fields: [
      { name: "content", label: "内容", type: "textarea", value: entry.content ?? "", rows: 5 },
      {
        name: "type",
        label: "类型",
        type: "select",
        value: entry.type === "long" ? "long" : "short",
        options: [
          { value: "short", label: "短期" },
          { value: "long", label: "长期" },
        ],
      },
      {
        name: "importance",
        label: "重要度",
        type: "select",
        value: String(Math.round(Number(entry.importance ?? 0.5) * 100)),
        options: [
          { value: "30", label: "低" },
          { value: "60", label: "中" },
          { value: "90", label: "高" },
        ],
      },
    ],
    submitLabel: "保存",
  });
  if (!values) return;
  const patch = {
    content: values.content,
    type: values.type,
    importance: Number(values.importance) / 100,
  };
  try {
    await api.updateMemory(entry.id, patch);
    ctx.toast("已保存");
    await render(root, ctx);
  } catch (error) {
    ctx.toast(`保存失败：${errorMessage(error)}`, "error");
  }
}

// ---------------------------------------------------------------- 批量操作

async function runBatch(action, visible, status, ctx, root) {
  const ids = visible.map((entry) => entry.id).filter((id) => selection.has(id));
  if (ids.length === 0) {
    status.className = "form-status error";
    status.textContent = "先在列表里勾选要处理的记忆。";
    return;
  }
  if (action === "delete") {
    const ok = await ctx.confirmSheet({
      title: `删除 ${ids.length} 条记忆？`,
      message: "删除后角色不会再想起它们；7 天内可以在「已删除」里看到。",
    });
    if (!ok) return;
  }
  if (action === "forget") {
    const ok = await ctx.confirmSheet({
      title: `遗忘 ${ids.length} 条记忆？`,
      message: "遗忘会走记忆系统的删除流程，之后无法再回忆起来。",
    });
    if (!ok) return;
  }

  status.className = "form-status";
  status.textContent = "正在处理…";
  try {
    if (action === "delete") {
      const results = await Promise.allSettled(ids.map((id) => api.deleteMemory(id)));
      const done = results.filter((item) => item.status === "fulfilled").length;
      const failed = ids.length - done;
      pendingNote = {
        kind: failed ? "warn" : "",
        text: `已删除 ${done} 条${failed ? `，${failed} 条失败` : ""}。`,
      };
      ctx.toast(`已删除 ${done} 条`);
    } else if (action === "forget") {
      const result = await endpoints.memoryForget({ entry_ids: ids });
      const done = Number(result?.forgotten ?? 0);
      pendingNote = { kind: "", text: `已遗忘 ${done} 条。` };
      ctx.toast(`已遗忘 ${done} 条`);
    } else {
      const patch = action === "archive" ? { archived: true } : { type: "long" };
      const results = await Promise.all(
        ids.map((id) =>
          api
            .updateMemory(id, patch)
            .then((record) => ({ id, record }))
            .catch((error) => ({ id, error })),
        ),
      );
      const failed = results.filter((item) => item.error);
      const applied = results.filter((item) => {
        if (!item.record) return false;
        return action === "archive" ? item.record.archived === true : item.record.type === "long";
      });
      if (applied.length === 0 && failed.length === 0) {
        pendingNote = {
          kind: "warn",
          text:
            action === "archive"
              ? "当前 Core 不接受归档字段（设计待落地），这些记忆没有改动。"
              : "当前 Core 没有接受「长期」类型，这些记忆没有改动。",
        };
      } else {
        pendingNote = {
          kind: failed.length ? "warn" : "",
          text: `已处理 ${applied.length} 条${failed.length ? `，${failed.length} 条失败` : ""}。`,
        };
        ctx.toast(`已处理 ${applied.length} 条`);
      }
    }
    selection.clear();
    await render(root, ctx);
  } catch (error) {
    status.className = "form-status error";
    status.textContent = `操作失败：${errorMessage(error)}`;
    ctx.toast(status.textContent, "error");
  }
}

// ---------------------------------------------------------------- 配置面板

function configControl(spec, value, enabled) {
  if (spec.type === "select") {
    const select = el("select", { class: "text-input" });
    for (const [optionValue, label] of spec.options) {
      select.append(el("option", { value: optionValue, text: label }));
    }
    select.value = String(value ?? spec.options[0][0]);
    select.disabled = !enabled;
    return select;
  }
  const input = el("input", { class: "text-input", type: "number" });
  input.min = String(spec.min);
  input.max = String(spec.max);
  input.step = String(spec.step);
  input.value = value === undefined || value === null ? "" : String(value);
  input.disabled = !enabled;
  return input;
}

async function renderConfig(root, ctx) {
  root.append(groupTitle("记忆配置"));
  if (!filters.characterID) {
    root.append(emptyNote("先在上面选一个角色，才能看到它的记忆配置。"));
    return;
  }
  const character = ctx.characterByID?.(filters.characterID);
  const heading = el("p", {
    class: "form-status",
    text: character ? `当前角色：${ctx.characterName(character)}` : `当前角色：${filters.characterID}`,
  });
  root.append(heading);

  let config;
  try {
    config = await api.memoryConfig(filters.characterID);
  } catch (error) {
    root.append(emptyNote(`记忆配置读不出来：${errorMessage(error)}`));
    return;
  }

  const status = formNote();
  const controls = new Map();
  const rows = [];
  for (const spec of [...CONFIG_FIELDS, ...CONFIG_NEW_FIELDS]) {
    const supported = config && Object.prototype.hasOwnProperty.call(config, spec.key);
    const control = configControl(spec, config?.[spec.key], supported);
    controls.set(spec.key, { spec, control, supported });
    rows.push(
      field(
        spec.label,
        control,
        supported ? spec.hint : "当前 Core 还没有这一项（设计 §3.10 新增），保存不会写入。",
        `config_${spec.key}`,
      ),
    );
  }
  root.append(...rows, status);

  const unsupported = [...controls.values()].filter((item) => !item.supported).map((item) => item.spec.label);

  const save = button(
    "保存配置",
    async () => {
      const values = {};
      for (const [key, item] of controls) {
        if (!item.supported) continue;
        if (item.spec.type === "select") {
          values[key] = Number(item.control.value);
          continue;
        }
        const number = Number(item.control.value);
        if (!Number.isFinite(number)) {
          status.className = "form-status error";
          status.textContent = `「${item.spec.label}」要填数字。`;
          return;
        }
        if (number < item.spec.min || number > item.spec.max) {
          status.className = "form-status error";
          status.textContent = `「${item.spec.label}」要在 ${item.spec.min} 到 ${item.spec.max} 之间。`;
          return;
        }
        values[key] = number;
      }
      // 先刷新界面：本地配置立刻采用输入值，再持久化。
      Object.assign(config, values);
      status.className = "form-status";
      status.textContent = "正在保存…";
      save.disabled = true;
      try {
        const saved = await api.saveMemoryConfig(filters.characterID, values);
        Object.assign(config, saved ?? values);
        status.className = "form-status";
        status.textContent = unsupported.length
          ? `已保存。${unsupported.join("、")} 当前 Core 不支持，没有写入。`
          : "已保存。";
        ctx.toast("已保存");
      } catch (error) {
        status.className = "form-status error";
        status.textContent = `保存失败：${errorMessage(error)}`;
        ctx.toast(status.textContent, "error");
      } finally {
        save.disabled = false;
      }
    },
    "primary",
  );

  const consolidateStatus = formNote();
  const consolidate = button("整合记忆", async () => {
    const ok = await ctx.confirmSheet({
      title: "整合这个角色的记忆？",
      message: "合并重复、把够格的短期记忆升为长期、把淡忘的条目归档。",
      confirmLabel: "开始整合",
      danger: false,
    });
    if (!ok) return;
    consolidateStatus.className = "form-status";
    consolidateStatus.textContent = "正在提交…";
    try {
      const result = await endpoints.memoryConsolidate({ character_id: filters.characterID });
      consolidateStatus.textContent = `已入队（任务 ${result?.job_id ?? "未知"}），完成后刷新页面查看结果。`;
      ctx.toast("整合任务已入队");
    } catch (error) {
      consolidateStatus.className = "form-status error";
      consolidateStatus.textContent = `整合失败：${errorMessage(error)}`;
      ctx.toast(consolidateStatus.textContent, "error");
    }
  });

  root.append(el("div", { class: "detail-actions" }, save, consolidate), consolidateStatus);
  if (unsupported.length) {
    root.append(
      el("p", {
        class: "form-status warn",
        text: `以下参数当前 Core 没有：${unsupported.join("、")}。界面上保留位置，等 Core 支持后可以直接填。`,
      }),
    );
  }
}

// ---------------------------------------------------------------- 引用记录

async function renderCitations(root, ctx) {
  root.append(groupTitle("引用记录"));
  if (!filters.characterID) {
    root.append(emptyNote("选一个角色，可以看它的记忆被哪些回复引用过。"));
    return;
  }
  const box = el("div", { class: "list" });
  root.append(box);
  await loadCitations(box, { character_id: filters.characterID }, ctx);
}

// ---------------------------------------------------------------- 挂载

export function mount(root, ctx) {
  const body = document.querySelector("#memoryBody");
  const search = document.querySelector("#memorySearch");
  const characterFilter = document.querySelector("#memoryCharacterFilter");

  root.querySelector("#newMemoryButton")?.addEventListener("click", () => createMemory(body, ctx));

  let timer = null;
  search?.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      filters.query = search.value.trim();
      selection.clear();
      render(body, ctx);
    }, 280);
  });

  characterFilter?.addEventListener("change", () => {
    const value = characterFilter.value;
    filters.characterID = value;
    selection.clear();
    ctx.navigate({ view: "memory", query: value ? { character: value } : {} });
  });
}

async function createMemory(root, ctx) {
  const values = await ctx.openForm({
    title: "新建记忆",
    fields: [
      { name: "content", label: "内容", type: "textarea", rows: 5 },
      {
        name: "character_id",
        label: "属于哪个角色",
        type: "select",
        value: filters.characterID || "",
        options: [
          { value: "", label: "不绑定角色" },
          ...(ctx.state?.characters ?? []).map((character) => ({
            value: character.id,
            label: ctx.characterName(character),
          })),
        ],
      },
      {
        name: "type",
        label: "类型",
        type: "select",
        value: "short",
        options: [
          { value: "short", label: "短期" },
          { value: "long", label: "长期" },
        ],
      },
      {
        name: "importance",
        label: "重要度",
        type: "select",
        value: "60",
        options: [
          { value: "30", label: "低" },
          { value: "60", label: "中" },
          { value: "90", label: "高" },
        ],
      },
    ],
    submitLabel: "创建",
  });
  if (!values) return;
  if (!values.content) {
    ctx.toast("记事内容不能为空", "error");
    return;
  }
  try {
    await endpoints.memoryCreate({
      content: values.content,
      character_id: values.character_id || null,
      type: values.type,
      importance: Number(values.importance) / 100,
      source: "manual",
    });
    ctx.toast("记忆已创建");
    await render(root, ctx);
  } catch (error) {
    ctx.toast(`创建失败：${errorMessage(error)}`, "error");
  }
}
