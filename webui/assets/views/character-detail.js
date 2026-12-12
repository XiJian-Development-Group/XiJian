// 隙间 WebUI — 角色详情
//
// 路由 #/characters/<id>/<tab>。四个标签页各有真实数据来源：
//   persona  显示名 / 简介 / 语言风格 / 人设 / 默认情绪   GET+PATCH /characters/<id>
//   assets   形象（模型）/ 动作 / 声音                  .../models .../motions .../voices
//   memory   这个角色的记忆条目                        /memory/entries?character_id=
//   state    四项状态数值 + 配置 + 最近变更            .../state .../state/config .../state/log

import { api } from "../api.js";
import { endpoints } from "../core/endpoints.js";
import { TABS } from "../core/router.js";
import { asList, badge, button, clear, el, emptyNote, field, groupTitle } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

const TAB_LABELS = {
  persona: "人设",
  assets: "形象",
  memory: "记忆",
  state: "状态",
};

const EMOTIONS = [
  ["neutral", "平静"],
  ["happy", "开心"],
  ["sad", "难过"],
  ["angry", "生气"],
  ["shy", "害羞"],
  ["excited", "兴奋"],
  ["tired", "疲惫"],
];

function tabNav(characterID, current, ctx) {
  const nav = el("div", { class: "tab-bar", role: "tablist" });
  for (const tab of TABS.characters) {
    nav.append(
      el("button", {
        class: "tab",
        type: "button",
        role: "tab",
        text: TAB_LABELS[tab] ?? tab,
        "aria-selected": tab === current ? "true" : "false",
        "data-tab": tab,
        onClick: () => ctx.navigate({ view: "characters", id: characterID, tab }),
      }),
    );
  }
  return nav;
}

export async function render(root, ctx) {
  const route = ctx.route?.() ?? {};
  const id = route.id;
  if (!id) {
    root.hidden = true;
    clear(root);
    return;
  }
  root.hidden = false;
  clear(root);
  root.append(emptyNote("正在读取角色…"));

  let character;
  try {
    character = await api.character(id);
  } catch (error) {
    clear(root);
    root.append(emptyNote(`角色读不出来：${errorMessage(error)}`));
    return;
  }

  const tab = TABS.characters.includes(route.tab) ? route.tab : TABS.characters[0];
  clear(root);
  root.append(
    el(
      "div",
      { class: "detail-head" },
      el("h2", { text: ctx.characterName(character) }),
      el("span", { class: "list-row-sub", text: character.id }),
      el(
        "div",
        { class: "detail-actions" },
        button("返回列表", () => ctx.navigate({ view: "characters" })),
        button("开始对话", () => ctx.openChat(character.id), "primary"),
      ),
    ),
    tabNav(character.id, tab, ctx),
  );

  const panel = el("div", { class: "tab-panel", role: "tabpanel" });
  root.append(panel);

  if (tab === "persona") await renderPersona(panel, character, ctx);
  if (tab === "assets") await renderAssets(panel, character, ctx);
  if (tab === "memory") await renderMemory(panel, character, ctx);
  if (tab === "state") await renderState(panel, character, ctx);
  root.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
}

// ---------------------------------------------------------------- 人设

async function renderPersona(panel, character, ctx) {
  const nameInput = el("input", { class: "text-input", type: "text" });
  nameInput.value = character.display_name ?? "";
  const descInput = el("textarea", { class: "text-area", rows: 3 });
  descInput.value = character.description ?? "";
  const styleInput = el("input", { class: "text-input", type: "text" });
  styleInput.value = character.language_style ?? "";
  styleInput.placeholder = "例如：句子短，少用书面语，偶尔带语气词";
  const personaInput = el("textarea", { class: "text-area", rows: 8 });
  personaInput.value = character.persona_doc ?? "";

  const emotionSelect = el("select", { class: "text-input" });
  for (const [value, label] of EMOTIONS) emotionSelect.append(el("option", { value, text: label }));
  const current = character.default_emotion ?? "neutral";
  emotionSelect.value = EMOTIONS.some(([value]) => value === current) ? current : "neutral";

  const save = async () => {
    try {
      await api.updateCharacter(character.id, {
        display_name: nameInput.value.trim(),
        description: descInput.value,
        language_style: styleInput.value,
        persona_doc: personaInput.value,
        default_emotion: emotionSelect.value,
      });
      ctx.toast("已保存");
      await ctx.reloadCharacters();
      // 名字可能改了，把详情面板按新数据重画一遍。
      if (panel.parentElement) await render(panel.parentElement, ctx);
    } catch (error) {
      ctx.toast(`保存失败：${errorMessage(error)}`, "error");
    }
  };

  panel.append(
    field("显示名", nameInput, null, "display_name"),
    field("简介", descInput, "列表卡片上的一两句话，留空表示没有简介。", "description"),
    field("语言风格", styleInput, "写给模型的说话要求，会进入对话上下文。", "language_style"),
    field("人设", personaInput, "性格、背景、说话习惯。支持 Markdown。", "persona_doc"),
    field("默认情绪", emotionSelect, null, "default_emotion"),
    el(
      "div",
      { class: "detail-actions" },
      button("保存", save, "primary"),
      button(
        "删除",
        async () => {
          const ok = await ctx.confirmSheet({
            title: `删除「${ctx.characterName(character)}」？`,
            message: "角色和它的记忆绑定会一起删掉，不能恢复。",
          });
          if (!ok) return;
          try {
            await api.deleteCharacter(character.id);
            ctx.toast("已删除");
            await ctx.reloadCharacters();
            ctx.navigate({ view: "characters" });
          } catch (error) {
            ctx.toast(`删除失败：${errorMessage(error)}`, "error");
          }
        },
        "danger",
      ),
    ),
  );
}

// ---------------------------------------------------------------- 形象 / 声音

function assetList(items, { title, describe, actions = () => [], emptyText }) {
  const box = el("div", { class: "group" });
  box.append(groupTitle(title));
  if (items.length === 0) {
    box.append(el("p", { class: "prose", text: emptyText }));
    return box;
  }
  const list = el("div", { class: "list" });
  for (const item of items) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: describe(item).title }),
          el("div", { class: "list-row-sub", text: describe(item).subtitle }),
        ),
        el("div", { class: "list-row-actions" }, ...actions(item)),
      ),
    );
  }
  box.append(list);
  return box;
}

async function renderAssets(panel, character, ctx) {
  const [models, motions, voices] = await Promise.all([
    endpoints.characterModels(character.id).then(asList).catch(() => []),
    endpoints.characterMotions(character.id).then(asList).catch(() => []),
    endpoints.characterVoices(character.id).then(asList).catch(() => []),
  ]);

  panel.append(
    assetList(models, {
      title: "形象",
      emptyText: "还没有 3D 模型。导入 VRM / USDZ 后会出现在这里。",
      describe: (model) => ({
        title: model.display_name || model.kind || model.id,
        subtitle: [model.kind, model.activated ? "已启用" : "未启用", model.id].filter(Boolean).join(" · "),
      }),
      actions: (model) =>
        model.activated
          ? [badge("使用中", "active")]
          : [
              button("启用", async () => {
                try {
                  await endpoints.activateCharacterModel(character.id, model.id);
                  ctx.toast("已启用");
                  await render(panel.parentElement, ctx);
                } catch (error) {
                  ctx.toast(`启用失败：${errorMessage(error)}`, "error");
                }
              }),
            ],
    }),
    assetList(motions, {
      title: "动作",
      emptyText: "还没有动作。动作库会随模型或资源包一起导入。",
      describe: (motion) => ({
        title: motion.name || motion.id,
        subtitle: [motion.kind, motion.category, motion.id].filter(Boolean).join(" · "),
      }),
    }),
    assetList(voices, {
      title: "声音",
      emptyText: "还没有声音。声音挂在角色上，用于朗读与通话。",
      describe: (voice) => ({
        title: voice.name || voice.id,
        subtitle: [voice.engine, voice.is_default ? "默认" : "", voice.id].filter(Boolean).join(" · "),
      }),
    }),
  );
}

// ---------------------------------------------------------------- 记忆

async function renderMemory(panel, character, ctx) {
  panel.append(groupTitle("这个角色的记忆"));
  let entries;
  try {
    entries = asList(await api.memoryEntries({ character_id: character.id }));
  } catch (error) {
    panel.append(emptyNote(`记忆读不出来：${errorMessage(error)}`));
    return;
  }
  if (entries.length === 0) {
    panel.append(emptyNote("还没有记忆。聊过的东西会慢慢记下来。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const entry of entries) {
    const importance = Number(entry.importance ?? 0);
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: entry.content ?? "" }),
          el("div", {
            class: "list-row-sub",
            text: [
              entry.source ?? "",
              importance > 0 ? `重要度 ${importance.toFixed(2)}` : "",
              entry.decay_score !== undefined ? `衰减 ${Number(entry.decay_score).toFixed(2)}` : "",
            ]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          button("去记忆页", () => ctx.navigate({ view: "memory", query: { character: character.id } })),
        ),
      ),
    );
  }
  panel.append(list);
}

// ---------------------------------------------------------------- 状态

function statsGrid(state) {
  const stats = state?.stats ?? state?.values ?? {};
  const rows = [
    ["饥饿", stats.hunger],
    ["饮水", stats.thirst],
    ["健康", stats.health],
    ["心情", stats.mood],
  ];
  return el(
    "div",
    { class: "state-grid" },
    ...rows.map(([label, value]) =>
      el(
        "div",
        { class: "state-cell" },
        el("div", { class: "k", text: label }),
        el("div", { class: "v", text: value === undefined ? "—" : String(value) }),
      ),
    ),
  );
}

async function renderState(panel, character, ctx) {
  const [state, config, log] = await Promise.all([
    endpoints.characterState(character.id).catch(() => null),
    endpoints.characterStateConfig(character.id).catch(() => null),
    endpoints.characterStateLog(character.id).then(asList).catch(() => []),
  ]);

  if (!state) {
    panel.append(emptyNote("读不到这个角色的状态。"));
    return;
  }

  panel.append(groupTitle("当前状态"), statsGrid(state));

  if (config) {
    const entries = Object.entries(config).filter(([, value]) => typeof value !== "object");
    if (entries.length) {
      const grid = el("div", { class: "state-grid" });
      for (const [key, value] of entries) {
        grid.append(
          el(
            "div",
            { class: "state-cell" },
            el("div", { class: "k", text: key }),
            el("div", { class: "v", text: String(value) }),
          ),
        );
      }
      panel.append(groupTitle("状态配置"), grid);
    }
  }

  panel.append(groupTitle("最近变更"));
  if (log.length === 0) {
    panel.append(emptyNote("还没有状态变更记录。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const entry of log.slice(0, 20)) {
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: entry.reason || entry.kind || entry.id || "" }),
          el("div", {
            class: "list-row-sub",
            text: [
              entry.field,
              entry.old_value !== undefined && entry.new_value !== undefined
                ? `${entry.old_value} → ${entry.new_value}`
                : "",
              ctx.format.time(entry.created_at),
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
