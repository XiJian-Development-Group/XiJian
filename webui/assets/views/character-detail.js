// 隙间 WebUI — 角色详情
//
// 路由 #/characters/<id>/<tab>。设计 §2.6 的六个标签：
//   persona  显示名 / 简介 / 语言风格 / 人设 / 默认情绪      GET+PATCH /characters/<id>
//   speech   speech_style 五字段 + 对话风格参考（§5.4）      同上 + /dialogue-style
//   assets   3D 模型 / 动作 / 表情映射检查                   .../models .../motions
//   voice    声音列表 + 试听                                 .../voices + /v1/audio/speech
//   memory   这个角色的记忆条目 + 记忆配置                   /memory/entries、/memory/config
//   state    四项数值 + 衰减 / 阈值 / 行为绑定 + 变更日志     .../state、.../state/config、.../state/log
//
// 约定：保存只 PATCH 变更字段；先更新界面再持久化；错误就地显示，不清整页。
// Core 还没有的路由（对话风格参考）在界面上直接说明，不伪造数据。

import { api, speechAudio } from "../api.js";
import { endpoints } from "../core/endpoints.js";
import { TABS } from "../core/router.js";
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

const TAB_LABELS = {
  persona: "人设",
  speech: "说话方式",
  assets: "形象",
  voice: "声音",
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

const SENTENCE_STYLES = [
  ["short", "短句"],
  ["mixed", "混合"],
  ["long", "长句"],
];

const PERSONA_LABELS = {
  display_name: "显示名",
  description: "简介",
  language_style: "语言风格",
  persona_doc: "人设",
  default_emotion: "默认情绪",
};

const MEMORY_CONFIG_FIELDS = [
  ["max_long_term", "长期记忆上限"],
  ["long_term_importance_min", "长期记忆最低重要度"],
  ["max_short_term", "短期记忆上限"],
  ["short_term_decay_rate", "短期记忆衰减率"],
  ["short_term_importance_min", "短期记忆最低重要度"],
  ["max_context_tokens", "回忆块 token 预算"],
  ["reserve_tokens_for_reply", "回复预留 token"],
  ["force_recall_on_history", "每轮强制回忆"],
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

function toLines(text) {
  return String(text ?? "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function fromLines(list) {
  return (Array.isArray(list) ? list : []).join("\n");
}

function numberText(value) {
  const number = Number(value);
  return Number.isFinite(number) ? String(number) : "";
}

function boolValue(value, fallback) {
  if (value === undefined || value === null) return fallback;
  if (typeof value === "string") return value === "1" || value === "true";
  return Boolean(value);
}

function isSame(previous, next) {
  if (previous === undefined || previous === null) return String(next ?? "") === "";
  return String(previous) === String(next ?? "");
}

function unsupportedList(updated, patch, labels) {
  return Object.keys(patch).filter((key) => {
    if (!(key in updated)) return true;
    return String(updated[key] ?? "") !== String(patch[key] ?? "");
  }).map((key) => labels[key] ?? key);
}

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

function keyedObjectGrid(object) {
  const entries = Object.entries(object ?? {}).filter(([, value]) => typeof value !== "object");
  if (entries.length === 0) return emptyNote("没有这一项。");
  return stateGrid(entries.map(([key, value]) => [key, String(value)]));
}

// ---------------------------------------------------------------- 主入口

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
  const title = el("h2", { text: ctx.characterName(character) });
  clear(root);
  root.append(
    el(
      "div",
      { class: "detail-head" },
      title,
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

  if (tab === "persona") await renderPersona(panel, character, ctx, title);
  if (tab === "speech") await renderSpeech(panel, character, ctx);
  if (tab === "assets") await renderAssets(panel, character, ctx);
  if (tab === "voice") await renderVoice(panel, character, ctx);
  if (tab === "memory") await renderMemory(panel, character, ctx);
  if (tab === "state") await renderState(panel, character, ctx);
  root.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
}

async function refresh(panel, ctx) {
  if (panel.parentElement) await render(panel.parentElement, ctx);
}

// ---------------------------------------------------------------- 人设

async function renderPersona(panel, character, ctx, title) {
  const inputs = {
    display_name: el("input", { class: "text-input", type: "text" }),
    description: el("textarea", { class: "text-area", rows: 3 }),
    language_style: el("input", { class: "text-input", type: "text" }),
    persona_doc: el("textarea", { class: "text-area", rows: 8 }),
    default_emotion: el("select", { class: "text-input" }),
  };
  inputs.display_name.value = character.display_name ?? "";
  inputs.description.value = character.description ?? "";
  inputs.language_style.value = character.language_style ?? "";
  inputs.persona_doc.value = character.persona_doc ?? "";
  for (const [value, label] of EMOTIONS) {
    inputs.default_emotion.append(el("option", { value, text: label }));
  }
  const emotion = character.default_emotion ?? "neutral";
  inputs.default_emotion.value = EMOTIONS.some(([value]) => value === emotion) ? emotion : "neutral";
  inputs.language_style.placeholder = "例如：句子短，少用书面语，偶尔带语气词";

  const initial = {
    display_name: character.display_name ?? "",
    description: character.description ?? "",
    language_style: character.language_style ?? "",
    persona_doc: character.persona_doc ?? "",
    default_emotion: inputs.default_emotion.value,
  };
  const hasDescription = Object.prototype.hasOwnProperty.call(character, "description");
  const hasLanguageStyle = Object.prototype.hasOwnProperty.call(character, "language_style");

  const status = formNote();
  const saveButton = button("保存", () => save(), "primary");

  async function save() {
    const patch = {};
    for (const [key, input] of Object.entries(inputs)) {
      const next = String(input.value ?? "");
      if (!isSame(initial[key], next)) patch[key] = next;
    }
    if (Object.keys(patch).length === 0) {
      status.className = "form-status";
      status.textContent = "没有改动。";
      return;
    }
    // 先刷新界面：标题立即用新名字，再持久化。
    Object.assign(character, patch);
    title.textContent = ctx.characterName(character);
    status.className = "form-status";
    status.textContent = "正在保存…";
    saveButton.disabled = true;
    try {
      const updated = await api.updateCharacter(character.id, patch);
      Object.assign(character, updated);
      Object.assign(initial, patch);
      const dropped = unsupportedList(updated, patch, PERSONA_LABELS);
      if (dropped.length) {
        status.className = "form-status warn";
        status.textContent = `已提交，但当前 Core 不保存这些字段：${dropped.join("、")}`;
      } else {
        status.className = "form-status";
        status.textContent = "已保存。";
      }
      ctx.toast("已保存");
      await ctx.reloadCharacters();
      title.textContent = ctx.characterName(character);
    } catch (error) {
      status.className = "form-status error";
      status.textContent = `保存失败：${errorMessage(error)}`;
      ctx.toast(`保存失败：${errorMessage(error)}`, "error");
    } finally {
      saveButton.disabled = false;
    }
  }

  panel.append(
    field("显示名", inputs.display_name, null, "display_name"),
    field(
      "简介",
      inputs.description,
      hasDescription
        ? "列表卡片上的一两句话，留空表示没有简介。"
        : "当前 Core 的角色记录还没有这个字段（设计 §2.6）；保存后会提示是否写入。",
      "description",
    ),
    field(
      "语言风格",
      inputs.language_style,
      hasLanguageStyle
        ? "写给模型的说话要求，会进入对话上下文。"
        : "当前 Core 的角色记录还没有这个字段（设计 §2.6）；保存后会提示是否写入。",
      "language_style",
    ),
    field("人设", inputs.persona_doc, "性格、背景、说话习惯。支持 Markdown。", "persona_doc"),
    field("默认情绪", inputs.default_emotion, null, "default_emotion"),
    status,
    el(
      "div",
      { class: "detail-actions" },
      saveButton,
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
            status.className = "form-status error";
            status.textContent = `删除失败：${errorMessage(error)}`;
            ctx.toast(`删除失败：${errorMessage(error)}`, "error");
          }
        },
        "danger",
      ),
    ),
  );
}

// ---------------------------------------------------------------- 说话方式

async function renderSpeech(panel, character, ctx) {
  const style = character.speech_style ?? {};
  const inputs = {
    enabled: el("select", { class: "text-input" }),
    allow_praise_opener: el("select", { class: "text-input" }),
    sentence_style: el("select", { class: "text-input" }),
    banned_phrases: el("textarea", { class: "text-area", rows: 4 }),
    quirks: el("textarea", { class: "text-area", rows: 4 }),
  };
  inputs.enabled.append(el("option", { value: "1", text: "开启" }), el("option", { value: "0", text: "关闭" }));
  inputs.enabled.value = boolValue(style.enabled, true) ? "1" : "0";
  inputs.allow_praise_opener.append(
    el("option", { value: "0", text: "不允许开场客套" }),
    el("option", { value: "1", text: "允许一句回应再进正题" }),
  );
  inputs.allow_praise_opener.value = boolValue(style.allow_praise_opener, false) ? "1" : "0";
  for (const [value, label] of SENTENCE_STYLES) {
    inputs.sentence_style.append(el("option", { value, text: label }));
  }
  const sentence = SENTENCE_STYLES.some(([value]) => value === style.sentence_style)
    ? style.sentence_style
    : "mixed";
  inputs.sentence_style.value = sentence;
  inputs.banned_phrases.value = fromLines(style.banned_phrases);
  inputs.quirks.value = fromLines(style.quirks);

  const initial = {
    enabled: inputs.enabled.value,
    allow_praise_opener: inputs.allow_praise_opener.value,
    sentence_style: inputs.sentence_style.value,
    banned_phrases: inputs.banned_phrases.value,
    quirks: inputs.quirks.value,
  };

  const status = formNote();
  const saveButton = button(
    "保存说话方式",
    async () => {
      const next = {
        enabled: inputs.enabled.value === "1",
        allow_praise_opener: inputs.allow_praise_opener.value === "1",
        sentence_style: inputs.sentence_style.value,
        banned_phrases: toLines(inputs.banned_phrases.value),
        quirks: toLines(inputs.quirks.value),
      };
      const before = {
        enabled: style.enabled,
        allow_praise_opener: style.allow_praise_opener,
        sentence_style: style.sentence_style,
        banned_phrases: style.banned_phrases,
        quirks: style.quirks,
      };
      if (JSON.stringify(next) === JSON.stringify(before)) {
        status.className = "form-status";
        status.textContent = "没有改动。";
        return;
      }
      // 先刷新界面：本地记录立刻采用新规则。
      character.speech_style = next;
      status.className = "form-status";
      status.textContent = "正在保存…";
      saveButton.disabled = true;
      try {
        const updated = await api.updateCharacter(character.id, { speech_style: next });
        Object.assign(character, updated);
        Object.assign(style, character.speech_style ?? next);
        Object.assign(initial, {
          enabled: inputs.enabled.value,
          allow_praise_opener: inputs.allow_praise_opener.value,
          sentence_style: inputs.sentence_style.value,
          banned_phrases: inputs.banned_phrases.value,
          quirks: inputs.quirks.value,
        });
        status.className = "form-status";
        status.textContent = "已保存。";
        ctx.toast("已保存");
        await ctx.reloadCharacters();
      } catch (error) {
        status.className = "form-status error";
        status.textContent = `保存失败：${errorMessage(error)}`;
        ctx.toast(`保存失败：${errorMessage(error)}`, "error");
      } finally {
        saveButton.disabled = false;
      }
    },
    "primary",
  );

  panel.append(
    groupTitle("语感规则"),
    field("语感约束", inputs.enabled, "关掉之后不再对回复做语感后处理。", "speech_enabled"),
    field("开场客套", inputs.allow_praise_opener, null, "allow_praise_opener"),
    field("句子长短", inputs.sentence_style, null, "sentence_style"),
    field("禁用短语", inputs.banned_phrases, "一行一条。角色不会说这些短语。", "banned_phrases"),
    field("口癖", inputs.quirks, "一行一条。提醒模型在自然处用上。", "quirks"),
    status,
    el("div", { class: "detail-actions" }, saveButton),
  );

  await renderDialogueStyle(panel, character, ctx);
}

async function renderDialogueStyle(panel, character, ctx) {
  panel.append(groupTitle("对话风格参考"));
  let profile;
  try {
    profile = await api.characterDialogueStyle(character.id);
  } catch (error) {
    if (isMissingEndpoint(error)) {
      panel.append(
        emptyNote("当前 Core 还没有对话风格参考接口（设计 §5.4）。升级 Core 后，这里可以维护风格文档、禁用词与样例对话。"),
      );
      return;
    }
    panel.append(emptyNote(`对话风格读不出来：${errorMessage(error)}`));
    return;
  }

  const status = formNote();
  const styleDoc = el("textarea", { class: "text-area", rows: 5 });
  styleDoc.value = profile.style_doc ?? "";
  const forbidden = el("textarea", { class: "text-area", rows: 3 });
  forbidden.value = fromLines(profile.forbidden_words);
  const catchphrases = el("textarea", { class: "text-area", rows: 3 });
  catchphrases.value = fromLines(profile.catchphrases);
  const enabled = el("select", { class: "text-input" });
  enabled.append(el("option", { value: "1", text: "启用" }), el("option", { value: "0", text: "停用" }));
  enabled.value = profile.enabled ? "1" : "0";
  const samples = asList(profile.samples);

  const saveProfile = button(
    "保存风格档案",
    async () => {
      const next = {
        style_doc: styleDoc.value,
        forbidden_words: toLines(forbidden.value),
        catchphrases: toLines(catchphrases.value),
        enabled: enabled.value === "1",
      };
      // 先刷新界面：本地档案立刻采用新值。
      Object.assign(profile, next);
      status.className = "form-status";
      status.textContent = "正在保存…";
      try {
        const saved = await api.saveDialogueStyle(character.id, next);
        Object.assign(profile, saved ?? next);
        status.className = "form-status";
        status.textContent = "已保存。";
        ctx.toast("已保存");
      } catch (error) {
        status.className = "form-status error";
        const message = errorMessage(error);
        status.textContent = /insufficient_samples/.test(message)
          ? `保存失败：启用至少需要 ${profile.min_samples ?? 8} 条已审核样例。${message}`
          : `保存失败：${message}`;
        ctx.toast(status.textContent, "error");
      }
    },
    "primary",
  );

  const generate = button("生成样例", async () => {
    status.className = "form-status";
    status.textContent = "正在生成样例…";
    generate.disabled = true;
    try {
      const result = await api.generateDialogueSamples(character.id, {});
      const created = asList(result).length;
      status.className = "form-status";
      status.textContent = created ? `生成了 ${created} 条样例，审核后才会用于对话。` : "后端没有返回样例。";
      await refresh(panel, ctx);
    } catch (error) {
      status.className = "form-status error";
      status.textContent = `生成失败：${errorMessage(error)}`;
      ctx.toast(status.textContent, "error");
      generate.disabled = false;
    }
  });

  const addSample = button("添加样例", async () => {
    const values = await ctx.openForm({
      title: "添加对话样例",
      fields: [
        { name: "user", label: "用户说", type: "textarea", rows: 2 },
        { name: "assistant", label: "角色回应", type: "textarea", rows: 3 },
        { name: "scene", label: "场景", value: "日常", placeholder: "日常 / 冲突 / 安慰 …" },
      ],
      submitLabel: "添加",
    });
    if (!values?.user || !values?.assistant) {
      if (values) {
        status.className = "form-status error";
        status.textContent = "用户台词和角色回应都要填。";
      }
      return;
    }
    try {
      await api.addDialogueSample(character.id, {
        user: values.user,
        assistant: values.assistant,
        scene: values.scene || "日常",
      });
      ctx.toast("样例已添加，记得审核");
      await refresh(panel, ctx);
    } catch (error) {
      status.className = "form-status error";
      status.textContent = `添加失败：${errorMessage(error)}`;
      ctx.toast(status.textContent, "error");
    }
  });

  panel.append(
    field("风格文档", styleDoc, "整体说话风格的描述，写清楚这个角色怎么讲话。", "style_doc"),
    field("禁用词", forbidden, "一行一个。与语感规则里的禁用短语合并生效。", "forbidden_words"),
    field("口癖", catchphrases, "一行一个。与语感规则里的口癖合并生效。", "catchphrases"),
    field(
      "启用",
      enabled,
      `启用需要至少 ${profile.min_samples ?? 8} 条已审核样例。当前 ${samples.filter((s) => s.reviewed).length} 条已审核。`,
      "dialogue_enabled",
    ),
    status,
    el("div", { class: "detail-actions" }, saveProfile, generate, addSample),
  );

  panel.append(groupTitle("样例对话"));
  if (samples.length === 0) {
    panel.append(emptyNote("还没有样例。可以生成一批，或者手动添加。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const sample of samples) {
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
            `${sample.scene || "日常"} · ${sample.reviewed ? "已审核" : "待审核"}`,
            sample.reviewed ? badge("已审核", "active") : badge("待审核", "pending"),
          ),
          el("div", { class: "list-row-sub", text: `用户：${sample.user ?? ""}` }),
          el("div", { class: "list-row-sub", text: `回应：${sample.assistant ?? ""}` }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          smallButton(
            sample.reviewed ? "取消审核" : "通过审核",
            async () => {
              try {
                await api.patchDialogueSample(character.id, sample.id, { reviewed: !sample.reviewed });
                ctx.toast(sample.reviewed ? "已取消审核" : "已通过审核");
                await refresh(panel, ctx);
              } catch (error) {
                status.className = "form-status error";
                status.textContent = `审核失败：${errorMessage(error)}`;
                ctx.toast(status.textContent, "error");
              }
            },
          ),
          smallButton(
            "删除",
            async () => {
              try {
                await api.deleteDialogueSample(character.id, sample.id);
                ctx.toast("样例已删除");
                await refresh(panel, ctx);
              } catch (error) {
                status.className = "form-status error";
                status.textContent = `删除失败：${errorMessage(error)}`;
                ctx.toast(status.textContent, "error");
              }
            },
            "text-button danger",
          ),
        ),
      ),
    );
  }
  panel.append(list);
}

// ---------------------------------------------------------------- 形象

function assetList(items, { title, describe, actions = () => [], emptyText }) {
  const box = el("div", { class: "group" });
  box.append(groupTitle(title));
  if (items.length === 0) {
    box.append(el("p", { class: "prose", text: emptyText }));
    return box;
  }
  const list = el("div", { class: "list" });
  for (const item of items) {
    const info = describe(item);
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title", text: info.title }),
          el("div", { class: "list-row-sub", text: info.subtitle }),
        ),
        el("div", { class: "list-row-actions" }, ...actions(item)),
      ),
    );
  }
  box.append(list);
  return box;
}

function expressionNames(rigMeta) {
  const raw = rigMeta?.expressions ?? rigMeta?.expression_map ?? rigMeta?.blendshapes;
  if (!raw) return [];
  if (Array.isArray(raw)) {
    return raw.map((item) => (typeof item === "string" ? item : item?.name)).filter(Boolean);
  }
  if (typeof raw === "object") return Object.keys(raw);
  return [];
}

function modelActive(model) {
  return Boolean(model.is_active ?? model.activated);
}

async function renderAssets(panel, character, ctx) {
  const [models, motions] = await Promise.all([
    endpoints.characterModels(character.id).then(asList).catch(() => []),
    endpoints.characterMotions(character.id).then(asList).catch(() => []),
  ]);

  panel.append(
    assetList(models, {
      title: "3D 模型",
      emptyText: "还没有 3D 模型。导入 VRM / USDZ 后会出现在这里。",
      describe: (model) => {
        const rigKeys = Object.keys(model.rig_meta ?? {});
        return {
          title: model.display_name || model.name || model.kind || model.id,
          subtitle: [
            model.kind,
            `版本 ${model.version ?? 1}`,
            modelActive(model) ? "已启用" : "未启用",
            (model.texture_paths ?? []).length ? `${model.texture_paths.length} 张贴图` : "无贴图",
            rigKeys.length ? `绑定信息 ${rigKeys.join("、")}` : "无绑定元数据",
            model.id,
          ].join(" · "),
        };
      },
      actions: (model) =>
        modelActive(model)
          ? [badge("使用中", "active")]
          : [
              button("启用", async () => {
                try {
                  await endpoints.activateCharacterModel(character.id, model.id);
                  ctx.toast("已启用");
                  await refresh(panel, ctx);
                } catch (error) {
                  ctx.toast(`启用失败：${errorMessage(error)}`, "error");
                }
              }),
            ],
    }),
    assetList(motions, {
      title: "动作库",
      emptyText: "还没有动作。动作库会随模型或资源包一起导入。",
      describe: (motion) => ({
        title: motion.name || motion.id,
        subtitle: [motion.kind, motion.category, motion.id].filter(Boolean).join(" · "),
      }),
      actions: (motion) => [
        button("预览", async () => {
          if (!ctx.stage?.playMotionRecord) {
            ctx.toast("舞台还没有初始化", "error");
            return;
          }
          const played = await ctx.stage.playMotionRecord(motion);
          if (!played) {
            ctx.toast("这个动作没有可播放的动画文件", "error");
            return;
          }
          ctx.toast(`正在播放：${motion.name || motion.id}`);
        }),
      ],
    }),
  );

  // 舞台实时预览：与对话视图共用同一个舞台实例，切到别的标签页时停 rAF。
  const preview = el("div", { class: "group" });
  preview.append(groupTitle("舞台预览"));
  const holder = el("div", {
    class: "stage stage-inline",
    id: "stagePreview",
    "aria-hidden": "true",
  });
  const stageStatus = el("p", {
    class: "stage-status",
    id: "stagePreviewStatus",
    "aria-live": "polite",
  });
  preview.append(holder, stageStatus);
  panel.append(preview);
  if (ctx.stage) {
    ctx.stage.mount(holder, { statusElement: stageStatus });
    ctx.stage.show(character, { models, motions, force: true });
  } else {
    stageStatus.textContent = "舞台没有初始化";
  }

  // 表情映射检查：拿当前启用模型的 rig_meta 里声明的表情，对照默认情绪。
  panel.append(groupTitle("表情映射检查"));
  const active = models.find(modelActive) ?? null;
  if (!active) {
    panel.append(emptyNote("没有启用的模型，无法检查表情映射。"));
    return;
  }
  const names = expressionNames(active.rig_meta);
  if (names.length === 0) {
    panel.append(
      emptyNote(`「${active.display_name || active.id}」的 rig_meta 里没有表情映射信息，无法检查。`),
    );
    return;
  }
  const emotion = character.default_emotion ?? "neutral";
  const matched = names.some((name) => String(name).toLowerCase() === String(emotion).toLowerCase());
  panel.append(
    stateGrid([
      ["模型", active.display_name || active.id],
      ["映射数", String(names.length)],
      ["表情", names.slice(0, 12).join("、")],
      ["默认情绪", emotion],
    ]),
  );
  panel.append(
    matched
      ? el("p", { class: "form-status", text: `默认情绪「${emotion}」在映射里有对应项。` })
      : el("p", {
          class: "form-status warn",
          text: `默认情绪「${emotion}」在映射里找不到对应项，舞台上可能退回中性表情。`,
        }),
  );
}

// ---------------------------------------------------------------- 声音

async function renderVoice(panel, character, ctx) {
  let voices;
  try {
    voices = asList(await endpoints.characterVoices(character.id));
  } catch (error) {
    panel.append(emptyNote(`声音列表读不出来：${errorMessage(error)}`));
    return;
  }
  if (voices.length === 0) {
    panel.append(emptyNote("还没有声音。声音挂在角色上，用于朗读与通话。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const voice of voices) {
    const isDefault = Boolean(voice.is_default);
    const sampleText = `你好，我是${ctx.characterName(character)}。`;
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
            voice.name || voice.id,
            isDefault ? badge("默认", "active") : null,
          ),
          el("div", {
            class: "list-row-sub",
            text: [voice.engine, voice.voice_ref_path || voice.profile_ref, voice.id]
              .filter(Boolean)
              .join(" · "),
          }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          button("试听", async () => {
            if (typeof Audio === "undefined" || typeof URL?.createObjectURL !== "function") {
              ctx.toast("这个浏览器不能播放语音", "error");
              return;
            }
            try {
              const blob = await speechAudio({
                input: sampleText,
                voice: voice.voice_ref_path || voice.profile_ref || voice.id,
              });
              const url = URL.createObjectURL(blob);
              const audio = new Audio(url);
              audio.addEventListener?.("ended", () => URL.revokeObjectURL(url));
              // 有舞台时让口型跟着这段语音走；没有舞台也不影响播放。
              ctx.stage?.attachAudio?.(audio);
              await audio.play();
            } catch (error) {
              ctx.toast(`试听失败：${errorMessage(error)}`, "error");
            }
          }),
        ),
      ),
    );
  }
  panel.append(list);
}

// ---------------------------------------------------------------- 记忆

function isDeleted(entry) {
  return Boolean(entry.deleted_at);
}

function isArchived(entry) {
  return Boolean(entry.archived);
}

async function renderMemory(panel, character, ctx) {
  panel.append(groupTitle("这个角色的记忆"));
  let entries;
  try {
    entries = asList(await api.memoryEntries({ character_id: character.id, limit: 200 }));
  } catch (error) {
    panel.append(emptyNote(`记忆读不出来：${errorMessage(error)}`));
  }

  if (entries) {
    const live = entries.filter((entry) => !isDeleted(entry) && !isArchived(entry));
    if (live.length === 0) {
      panel.append(emptyNote("还没有记忆。聊过的东西会慢慢记下来。"));
    } else {
      const list = el("div", { class: "list" });
      for (const entry of live.slice(0, 20)) {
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
                  entry.type === "long" ? "长期" : "短期",
                  entry.source ?? "",
                  importance > 0 ? `重要度 ${importance.toFixed(2)}` : "",
                  entry.decay_score !== undefined ? `衰减 ${Number(entry.decay_score).toFixed(2)}` : "",
                  entry.embedding_model ? `嵌入 ${entry.embedding_model}` : "",
                ]
                  .filter(Boolean)
                  .join(" · "),
              }),
            ),
            el(
              "div",
              { class: "list-row-actions" },
              smallButton("查看", () =>
                ctx.navigate({ view: "memory", query: { character: character.id, entry: entry.id } }),
              ),
            ),
          ),
        );
      }
      panel.append(list);
      const hidden = entries.length - live.length;
      if (hidden > 0) {
        panel.append(
          el("p", { class: "form-status", text: `另有 ${hidden} 条已归档或已删除，去记忆页筛选查看。` }),
        );
      }
    }
  }

  panel.append(groupTitle("记忆配置"));
  let config;
  try {
    config = await api.memoryConfig(character.id);
  } catch (error) {
    panel.append(emptyNote(`记忆配置读不出来：${errorMessage(error)}`));
    return;
  }
  panel.append(
    stateGrid(
      MEMORY_CONFIG_FIELDS.map(([key, label]) => [label, String(config?.[key] ?? "—")]),
    ),
  );
  panel.append(
    el(
      "div",
      { class: "detail-actions" },
      button("去记忆页调整", () =>
        ctx.navigate({ view: "memory", query: { character: character.id } }),
      ),
    ),
  );
}

// ---------------------------------------------------------------- 状态

async function renderState(panel, character, ctx) {
  const [state, config, log] = await Promise.all([
    endpoints.characterState(character.id).catch((error) => ({ error })),
    endpoints.characterStateConfig(character.id).catch((error) => ({ error })),
    endpoints.characterStateLog(character.id).then(asList).catch((error) => ({ error })),
  ]);

  const stateError = state?.error;
  const values = !stateError ? state?.stats ?? state?.values ?? {} : {};
  if (stateError) {
    panel.append(emptyNote(`状态读不出来：${errorMessage(stateError)}`));
  } else {
    panel.append(
      groupTitle("当前状态"),
      stateGrid([
        ["饥饿", values.hunger],
        ["饮水", values.thirst],
        ["健康", values.health],
        ["心情", values.mood],
      ]),
    );
  }

  panel.append(groupTitle("状态配置"));
  if (config?.error) {
    panel.append(emptyNote(`状态配置读不出来：${errorMessage(config.error)}`));
  } else {
    if (config?.decay_per_hour) {
      panel.append(el("p", { class: "group-title", text: "每小时衰减" }), keyedObjectGrid(config.decay_per_hour));
    }
    if (config?.thresholds) {
      panel.append(el("p", { class: "group-title", text: "阈值" }), keyedObjectGrid(config.thresholds));
    }
    if (config?.recovery_thresholds) {
      panel.append(
        el("p", { class: "group-title", text: "恢复阈值" }),
        keyedObjectGrid(config.recovery_thresholds),
      );
    }
    if (config?.transition_dwell_seconds !== undefined) {
      panel.append(
        stateGrid([["状态切换停留（秒）", String(config.transition_dwell_seconds)]]),
      );
    }
    const bindings = Object.entries(config?.behavior_bindings ?? {});
    if (bindings.length) {
      panel.append(el("p", { class: "group-title", text: "行为绑定" }));
      const list = el("div", { class: "list" });
      for (const [name, binding] of bindings) {
        const detail = binding && typeof binding === "object"
          ? Object.entries(binding)
              .map(([key, value]) => `${key}: ${value}`)
              .join(" · ")
          : String(binding);
        list.append(
          el(
            "div",
            { class: "list-row" },
            el("div", { class: "list-row-main" },
              el("div", { class: "list-row-title", text: name }),
              el("div", { class: "list-row-sub", text: detail }),
            ),
          ),
        );
      }
      panel.append(list);
    }
  }

  panel.append(groupTitle("最近变更"));
  if (log?.error) {
    panel.append(emptyNote(`变更日志读不出来：${errorMessage(log.error)}`));
    return;
  }
  const rows = asList(log);
  if (rows.length === 0) {
    panel.append(emptyNote("还没有状态变更记录。"));
    return;
  }
  const list = el("div", { class: "list" });
  for (const entry of rows.slice(0, 20)) {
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
                ? `${entry.old_value} 变为 ${entry.new_value}`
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
