// 隙间 WebUI — 记忆
//
// 列表 / 搜索 / 新建 / 编辑 / 删除。角色筛选走路由参数
// #/memory?character=<id>，刷新后仍在同一个角色的记忆上。

import { api } from "../api.js";
import { endpoints } from "../core/endpoints.js";
import { asList, button, clear, el, emptyNote } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

// 视图自己的筛选条件：不进全局 store，换视图再回来仍保留（同一个模块实例）。
const filters = { characterID: "", query: "" };

const IMPORTANCE_OPTIONS = [
  { value: "30", label: "低" },
  { value: "60", label: "中" },
  { value: "90", label: "高" },
];

/** 路由参数优先：地址栏里的 character 就是当前筛选。 */
function syncFilterFromRoute(ctx) {
  const route = ctx.route?.() ?? {};
  if (route.view !== "memory") return;
  const character = route.query?.character ?? "";
  if (character !== filters.characterID) filters.characterID = character;
}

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

function metaLine(entry, ctx) {
  const character = ctx.characterByID?.(entry.character_id);
  const importance = Number(entry.importance ?? 0);
  return [
    character ? ctx.characterName(character) : entry.character_id ?? "未绑定角色",
    entry.source ?? "",
    importance > 0 ? `重要度 ${importance.toFixed(2)}` : "",
    entry.decay_score !== undefined ? `衰减 ${Number(entry.decay_score).toFixed(2)}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

export async function render(root, ctx) {
  syncFilterFromRoute(ctx);
  fillCharacterFilter(ctx);
  clear(root);

  let entries;
  try {
    if (filters.query) {
      const hits = asList(await endpoints.memorySearch({
        query: filters.query,
        character_id: filters.characterID || null,
        top_k: 50,
      }));
      // 搜索接口的每一条是 {entry, score}，列表接口直接给 entry。
      entries = hits.map((hit) => hit.entry ?? hit);
    } else {
      entries = asList(await api.memoryEntries(filters.characterID ? { character_id: filters.characterID } : {}));
    }
  } catch (error) {
    root.append(emptyNote(`记忆读不出来：${errorMessage(error)}`));
    return;
  }

  if (entries.length === 0) {
    root.append(
      emptyNote(
        filters.query
          ? "没有匹配的记忆。"
          : "还没有记忆。聊过的东西会慢慢记下来，也可以手动加。",
      ),
    );
    return;
  }

  const list = el("div", { class: "list" });
  for (const entry of entries) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: entry.content ?? "" }),
          el("div", { class: "list-row-sub", text: metaLine(entry, ctx) }),
          (entry.tags ?? []).length
            ? el("div", { class: "list-row-sub", text: entry.tags.map((tag) => `#${tag}`).join(" ") })
            : null,
        ),
        el(
          "div",
          { class: "list-row-actions" },
          button("编辑", () => editMemory(entry, root, ctx)),
          button(
            "删除",
            async () => {
              const ok = await ctx.confirmSheet({ title: "删除这条记忆？", message: "删掉之后角色就不会再想起它。" });
              if (!ok) return;
              try {
                await api.deleteMemory(entry.id);
                ctx.toast("已删除");
                await render(root, ctx);
              } catch (error) {
                ctx.toast(errorMessage(error), "error");
              }
            },
            "danger",
          ),
        ),
      ),
    );
  }
  root.append(list);
}

async function editMemory(entry, root, ctx) {
  const values = await ctx.openForm({
    title: "编辑记忆",
    fields: [
      { name: "content", label: "内容", type: "textarea", value: entry.content ?? "", rows: 5 },
      {
        name: "importance",
        label: "重要度",
        type: "select",
        value: String(Math.round(Number(entry.importance ?? 0.5) * 100)),
        options: IMPORTANCE_OPTIONS,
      },
    ],
    submitLabel: "保存",
  });
  if (!values) return;
  try {
    await endpoints.memoryUpdate(entry.id, {
      content: values.content,
      importance: Number(values.importance) / 100,
    });
    ctx.toast("已保存");
    await render(root, ctx);
  } catch (error) {
    ctx.toast(errorMessage(error), "error");
  }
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
      { name: "importance", label: "重要度", type: "select", value: "60", options: IMPORTANCE_OPTIONS },
    ],
    submitLabel: "创建",
  });
  if (!values?.content) return;
  try {
    await endpoints.memoryCreate({
      content: values.content,
      character_id: values.character_id || null,
      importance: Number(values.importance) / 100,
      source: "manual",
    });
    ctx.toast("记忆已创建");
    await render(root, ctx);
  } catch (error) {
    ctx.toast(errorMessage(error), "error");
  }
}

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
      render(body, ctx);
    }, 280);
  });

  characterFilter?.addEventListener("change", () => {
    const value = characterFilter.value;
    filters.characterID = value;
    ctx.navigate({ view: "memory", query: value ? { character: value } : {} });
  });
}
