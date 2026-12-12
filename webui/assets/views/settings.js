// 隙间 WebUI — 设置
//
// 七个分类：连接与更新 / AI 后端 / 模型 / Core 参数 / 外观与语言 / 数据与备份 / 帮助。
// 分类是路由的一部分（#/settings/<category>），所以刷新后仍停在同一个面板。
// Core 参数的草稿、分组、搜索词只属于本视图，放在模块里，不进全局 store。

import { api } from "../api.js";
import { getLanguage, setLanguage } from "../i18n.js";
import { presetByBaseURL, presetByID, presetOptions } from "../core/presets.js";
import { clear, el, groupTitle, settingsRow, smallButton } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

export const SETTINGS_CATEGORIES = [
  { id: "connection", label: "连接与更新" },
  { id: "backends", label: "AI 后端" },
  { id: "models", label: "模型" },
  { id: "core", label: "Core 参数" },
  { id: "appearance", label: "外观与语言" },
  { id: "data", label: "数据与备份" },
  { id: "help", label: "帮助" },
];

const local = {
  config: null,
  group: null,
  filter: "",
  drafts: {},
};

// ---------------------------------------------------------------- 入口

export async function render(root, ctx) {
  const route = ctx.route?.() ?? {};
  const category = SETTINGS_CATEGORIES.some((item) => item.id === route.tab)
    ? route.tab
    : SETTINGS_CATEGORIES[0].id;

  const url = root.querySelector("#settingsURL");
  if (url) url.textContent = location.origin;
  const version = root.querySelector("#settingsVersion");
  if (version) version.textContent = ctx.state?.version ? `v${ctx.state.version}` : "—";
  const model = root.querySelector("#settingsModel");
  const selected = document.querySelector("#modelSelect")?.selectedOptions?.[0]?.textContent ?? "";
  if (model) model.textContent = selected || "—";

  renderCategories(root, category, ctx);
  await showCategory(category, root, ctx);
}

function renderCategories(root, category, ctx) {
  const nav = root.querySelector("#settingsCategories");
  const select = root.querySelector("#settingsCategorySelect");
  if (!nav) return;
  clear(nav);
  if (select) clear(select);
  for (const item of SETTINGS_CATEGORIES) {
    nav.append(
      el("button", {
        class: "settings-category",
        type: "button",
        text: item.label,
        "data-category": item.id,
        "aria-current": item.id === category ? "page" : "false",
        onClick: () => ctx.navigate({ view: "settings", tab: item.id }),
      }),
    );
    if (select) select.append(el("option", { value: item.id, text: item.label }));
  }
  if (select) select.value = category;
}

async function showCategory(category, root, ctx) {
  for (const pane of root.querySelectorAll(".settings-pane")) {
    pane.hidden = pane.dataset.pane !== category;
  }
  if (category === "backends") renderBackends(root, ctx);
  if (category === "models") renderModels(root, ctx);
  if (category === "core") {
    await loadCoreConfig(ctx);
    renderCoreSettings(root, ctx);
  }
  if (category === "appearance") syncAppearance(root);
  if (category === "data") await renderDataSettings(root, ctx);
  if (category === "help") syncAbout(root, ctx);
}

function syncAppearance(root) {
  const select = root.querySelector("#languageSelect");
  if (select) select.value = getLanguage();
}

function syncAbout(root, ctx) {
  const version = root.querySelector("#settingsAboutVersion");
  const apiVersion = root.querySelector("#settingsAboutApi");
  if (version) version.textContent = ctx.state?.version ? `v${ctx.state.version}` : "—";
  if (apiVersion) apiVersion.textContent = ctx.state?.apiVersion ?? "—";
}

async function renderDataSettings(root, ctx) {
  const dataPath = root.querySelector("#settingsDataPath");
  const logPath = root.querySelector("#settingsLogPath");
  const configPath = root.querySelector("#settingsConfigPath");
  if (!dataPath || !logPath || !configPath) return;
  dataPath.textContent = "…";
  logPath.textContent = "…";
  configPath.textContent = local.config?.path ?? "…";
  try {
    const info = await api.core.info();
    dataPath.textContent = info.data_path ?? "—";
    logPath.textContent = info.log_path ?? "—";
    configPath.textContent = info.config_path ?? local.config?.path ?? "—";
  } catch {
    dataPath.textContent = "—";
    logPath.textContent = "—";
  }
}

// ---------------------------------------------------------------- AI 后端

function renderBackends(root, ctx) {
  const box = root.querySelector("#settingsBackends");
  if (!box) return;
  clear(box);
  box.append(groupTitle("AI 后端"));
  const backends = ctx.state?.backends ?? [];
  if (backends.length === 0) {
    box.append(
      el("p", {
        class: "prose",
        text: "还没有配置 AI 后端。添加一个 OpenAI 兼容的服务，就能在对话里选它的模型。",
      }),
    );
  }
  for (const backend of backends) {
    const subtitle = `${backend.base_url}${backend.has_api_key ? "" : " · 未填密钥"}`;
    box.append(
      settingsRow(backend.name, subtitle, [
        smallButton("编辑", () => openBackendForm(backend, root, ctx)),
        smallButton("删除", () => removeBackend(backend, root, ctx), "text-button danger-text"),
      ]),
    );
  }
  box.append(smallButton("添加后端", () => openBackendForm(null, root, ctx), "button"));
}

async function openBackendForm(backend, root, ctx) {
  await ctx.reloadPresets?.();
  const presets = ctx.state?.presets ?? [];
  const matched = backend ? presetByBaseURL(presets, backend.base_url) : null;
  const values = await ctx.openForm({
    title: backend ? "编辑 AI 后端" : "添加 AI 后端",
    submitLabel: backend ? "保存" : "添加",
    fields: [
      {
        name: "provider",
        label: "提供商",
        type: "select",
        value: matched?.id ?? "custom",
        options: presetOptions(presets),
        onChange: (value, inputs, dialog) => {
          const preset = presetByID(presets, value);
          const note = dialog.querySelector('[data-field="provider_note"] .field-note');
          if (!preset) {
            if (note) note.textContent = "自己填 Base URL 与模型名。";
            return;
          }
          inputs.get("name").value = preset.name;
          inputs.get("base_url").value = preset.base_url;
          if (note) {
            note.textContent = `模型名示例：${preset.model_hint}${preset.note ? ` · ${preset.note}` : ""}`;
          }
        },
      },
      {
        name: "provider_note",
        label: "",
        type: "note",
        value: matched
          ? `模型名示例：${matched.model_hint}${matched.note ? ` · ${matched.note}` : ""}`
          : "自己填 Base URL 与模型名。",
      },
      { name: "name", label: "名称", value: backend?.name ?? "", placeholder: "例如 本地 Ollama" },
      {
        name: "type",
        label: "类型",
        type: "select",
        value: backend?.type ?? "openai_compatible",
        options: [
          { value: "openai_compatible", label: "OpenAI 兼容" },
          { value: "openai", label: "OpenAI" },
        ],
      },
      {
        name: "base_url",
        label: "Base URL",
        value: backend?.base_url ?? "",
        placeholder: "http://127.0.0.1:11434/v1",
      },
      {
        name: "api_key",
        label: backend?.has_api_key ? "API Key（留空表示不修改）" : "API Key",
        type: "password",
        value: "",
        placeholder: "可选",
      },
      {
        name: "is_default",
        label: "设为默认",
        type: "select",
        value: backend?.is_default ? "yes" : "no",
        options: [
          { value: "no", label: "否" },
          { value: "yes", label: "是" },
        ],
      },
    ],
  });
  if (!values) return;
  try {
    const payload = {
      name: values.name,
      type: values.type,
      base_url: values.base_url,
      is_default: values.is_default === "yes",
    };
    if (values.api_key) payload.api_key = values.api_key;
    const preset = presetByID(presets, values.provider);
    if (preset?.headers && Object.keys(preset.headers).length) payload.headers = preset.headers;
    if (backend) await api.backends.update(backend.id, payload);
    else await api.backends.create(payload);
    await ctx.reloadAiModels();
    await ctx.reloadModels();
    await ctx.reloadBackends();
    renderBackends(root, ctx);
    ctx.toast(backend ? "后端已更新" : "后端已添加");
  } catch (error) {
    ctx.toast(`保存失败：${errorMessage(error)}`, "error");
  }
}

async function removeBackend(backend, root, ctx) {
  const ok = await ctx.confirmSheet({
    title: "删除后端",
    message: `删除「${backend.name}」？它的模型也会一起消失，已下载的文件不会删。`,
    confirmLabel: "删除",
  });
  if (!ok) return;
  try {
    await api.backends.remove(backend.id);
    await ctx.reloadAiModels();
    await ctx.reloadModels();
    await ctx.reloadBackends();
    renderBackends(root, ctx);
    ctx.toast("后端已删除");
  } catch (error) {
    ctx.toast(`删除失败：${errorMessage(error)}`, "error");
  }
}

// ---------------------------------------------------------------- 模型

function renderModels(root, ctx) {
  const box = root.querySelector("#settingsModels");
  if (!box) return;
  clear(box);
  box.append(groupTitle("模型"));
  const backends = ctx.state?.backends ?? [];
  const models = ctx.state?.aiModels ?? [];
  if (models.length === 0) {
    box.append(el("p", { class: "prose", text: "还没有模型。先添加后端，再给它加一个模型。" }));
  }
  for (const model of models) {
    const backend = backends.find((item) => item.id === model.backend_id);
    const subtitle = [backend ? backend.name : model.backend_id, model.filename].filter(Boolean).join(" · ");
    box.append(
      settingsRow(model.name || model.id, subtitle, [
        smallButton("删除", () => removeModel(model, root, ctx), "text-button danger-text"),
      ]),
    );
  }
  const add = smallButton("添加模型", () => openModelForm(root, ctx), "button");
  add.disabled = backends.length === 0;
  box.append(add);
}

async function openModelForm(root, ctx) {
  const backends = ctx.state?.backends ?? [];
  if (backends.length === 0) {
    ctx.toast("先添加一个 AI 后端");
    return;
  }
  const values = await ctx.openForm({
    title: "添加模型",
    submitLabel: "添加",
    fields: [
      { name: "name", label: "名称", placeholder: "例如 Qwen2.5 7B" },
      {
        name: "backend_id",
        label: "后端",
        type: "select",
        value: backends.find((item) => item.is_default)?.id ?? backends[0].id,
        options: backends.map((item) => ({ value: item.id, label: item.name })),
      },
      { name: "filename", label: "模型标识", placeholder: "例如 qwen2.5:7b" },
    ],
  });
  if (!values) return;
  try {
    await api.aiModels.create({
      name: values.name,
      backend_id: values.backend_id,
      filename: values.filename,
    });
    await ctx.reloadAiModels();
    await ctx.reloadModels();
    renderModels(root, ctx);
    ctx.toast("模型已添加");
  } catch (error) {
    ctx.toast(`添加失败：${errorMessage(error)}`, "error");
  }
}

async function removeModel(model, root, ctx) {
  const ok = await ctx.confirmSheet({
    title: "删除模型",
    message: `删除模型「${model.name || model.id}」？`,
    confirmLabel: "删除",
  });
  if (!ok) return;
  try {
    await api.aiModels.remove(model.id);
    await ctx.reloadAiModels();
    await ctx.reloadModels();
    renderModels(root, ctx);
    ctx.toast("模型已删除");
  } catch (error) {
    ctx.toast(`删除失败：${errorMessage(error)}`, "error");
  }
}

// ---------------------------------------------------------------- Core 参数

async function loadCoreConfig(ctx) {
  try {
    local.config = await api.config.get();
    // 重新读了配置，旧草稿可能已经过期，直接丢掉。
    local.drafts = {};
  } catch {
    local.config = null;
  }
  return local.config;
}

function renderCoreSettings(root, ctx) {
  const box = root.querySelector("#settingsCore");
  const nav = root.querySelector("#coreGroupsNav");
  if (!box) return;
  clear(box);
  if (nav) clear(nav);
  const config = local.config;
  if (!config) {
    box.append(groupTitle("Core 参数"));
    box.append(
      el("p", {
        class: "prose",
        text: "读不到 config.toml。确认 Core 是以安装版运行，或检查数据目录里的配置文件。",
      }),
    );
    return;
  }

  if (!local.group || !config.groups.some((group) => group.id === local.group)) {
    local.group = config.groups[0]?.id ?? null;
  }

  if (nav) {
    for (const group of config.groups) {
      nav.append(
        el("button", {
          class: "core-group-item",
          type: "button",
          text: group.title,
          "data-group": group.id,
          "aria-current": group.id === local.group ? "page" : "false",
          onClick: () => {
            local.group = group.id;
            renderCoreSettings(root, ctx);
          },
        }),
      );
    }
  }

  const group = config.groups.find((item) => item.id === local.group);
  if (!group) return;

  box.append(
    el(
      "div",
      { class: "config-head" },
      el("div", { class: "config-path", text: `配置文件：${config.path}` }),
      el(
        "div",
        { class: "config-actions" },
        smallButton("全部恢复默认", () => resetAllCoreConfig(root, ctx)),
        smallButton("从备份恢复", () => restoreCoreConfigBackup(root, ctx)),
      ),
    ),
  );

  const search = el("input", {
    class: "text-input config-search",
    type: "search",
    placeholder: "搜索参数（名称、键名、说明）",
  });
  search.value = local.filter ?? "";
  search.addEventListener("input", () => {
    local.filter = search.value;
    renderCoreSettings(root, ctx);
  });
  box.append(search);

  const needle = String(local.filter ?? "").trim().toLowerCase();
  const fields = group.fields.filter((spec) => {
    if (!needle) return true;
    return [spec.label, spec.key, spec.description, group.title]
      .filter(Boolean)
      .some((text) => String(text).toLowerCase().includes(needle));
  });
  if (fields.length === 0) box.append(el("p", { class: "prose", text: "没有匹配的参数。" }));

  for (const spec of fields) {
    const current = Object.prototype.hasOwnProperty.call(local.drafts, spec.key)
      ? local.drafts[spec.key]
      : config.values[spec.key];
    box.append(configFieldRow(spec, current, root, ctx));
  }

  box.append(
    el(
      "div",
      { class: "config-footer" },
      el("button", {
        class: "button primary",
        type: "button",
        text: "保存改动",
        onClick: () => saveCoreConfig(root, ctx),
      }),
      el("span", { class: "field-note", text: "只提交有变化的项；密钥留空表示保持原值" }),
    ),
  );
}

function configFieldRow(spec, current, root, ctx) {
  const info = el("div", { class: "config-field-info" });
  const label = el("div", { class: "config-field-label", text: spec.label || spec.key });
  if (spec.restart) label.append(el("span", { class: "config-badge", text: "需重启" }));
  info.append(
    label,
    el("code", { class: "config-field-key", text: spec.key }),
    el("div", { class: "config-field-desc", text: spec.description || "" }),
    el("div", { class: "config-field-default", text: `默认：${formatConfigValue(spec.default, spec)}` }),
  );

  const control = el("div", { class: "config-field-control" });
  if (spec.type === "readonly") {
    control.append(el("span", { class: "config-readonly", text: formatConfigValue(current, spec) }));
  } else {
    let input;
    if (spec.type === "bool" || spec.type === "enum") {
      input = el("select", { class: "text-input" });
      const options =
        spec.type === "bool"
          ? [
              { value: "true", text: "开启" },
              { value: "false", text: "关闭" },
            ]
          : spec.values.map((item) => ({ value: item, text: item }));
      for (const option of options) input.append(el("option", { value: option.value, text: option.text }));
      input.value = spec.type === "bool" ? String(Boolean(current)) : String(current ?? options[0].value);
    } else if (spec.type === "json") {
      input = el("textarea", { class: "text-input config-json", rows: 2 });
      input.value = current && Object.keys(current).length ? JSON.stringify(current) : "";
      input.placeholder = "{}";
    } else {
      input = el("input", { class: "text-input" });
      if (spec.type === "int" || spec.type === "nullable_int") {
        input.type = "number";
        if (spec.min !== undefined) input.min = spec.min;
        if (spec.max !== undefined) input.max = spec.max;
      } else if (spec.type === "secret") {
        input.type = "password";
        input.placeholder = spec.has_value ? "已设置，留空保持不变" : "未设置";
      } else {
        input.type = "text";
      }
      if (spec.type === "string_list") {
        input.value = Array.isArray(current) ? current.join(", ") : (current ?? "");
        input.placeholder = "逗号分隔，留空表示不回退";
      } else {
        input.value = current ?? "";
      }
    }
    input.dataset.key = spec.key;
    const record = () => {
      let value;
      try {
        value = coreConfigPayloadValue(input, spec);
      } catch {
        return;
      }
      local.drafts[spec.key] = value;
    };
    input.addEventListener("input", record);
    input.addEventListener("change", record);
    control.append(
      input,
      smallButton("恢复默认", () => resetCoreField(spec.key, root, ctx)),
    );
  }

  return el("div", { class: "config-field" }, info, control);
}

function formatConfigValue(value, spec) {
  if (spec.type === "secret") return "未设置";
  if (value === null || value === undefined || value === "") return "空";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "无";
  if (typeof value === "object") return Object.keys(value).length ? JSON.stringify(value) : "空";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  return `${value}${spec.unit ? ` ${spec.unit}` : ""}`;
}

function coreConfigPayloadValue(input, spec) {
  const raw = input.value;
  if (spec.type === "bool") return raw === "true";
  if (spec.type === "int") return Number.parseInt(raw, 10);
  if (spec.type === "nullable_int") return raw === "" ? null : Number.parseInt(raw, 10);
  if (spec.type === "string_list") {
    return raw
      .split(/[,，\n]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  if (spec.type === "json") return raw.trim() === "" ? {} : JSON.parse(raw);
  return raw;
}

async function saveCoreConfig(root, ctx) {
  if (!local.config) return;
  const values = {};
  for (const [key, value] of Object.entries(local.drafts)) {
    const spec = local.config.fields[key];
    if (!spec || spec.type === "readonly") continue;
    const before = local.config.values[key];
    const same = JSON.stringify(before ?? null) === JSON.stringify(value ?? null);
    if (!same) values[key] = value;
  }
  if (Object.keys(values).length === 0) {
    ctx.toast("没有改动");
    return;
  }
  try {
    const result = await api.config.patch(values);
    local.config = { ...local.config, values: result.values };
    local.drafts = {};
    ctx.toast(result.restart_required ? "配置已保存，重启 Core 后生效" : "配置已保存");
    await loadCoreConfig(ctx);
    renderCoreSettings(root, ctx);
  } catch (error) {
    ctx.toast(`保存失败：${errorMessage(error)}`, "error");
  }
}

async function resetCoreField(key, root, ctx) {
  if (!local.config) return;
  const spec = local.config.fields[key];
  delete local.drafts[key];
  try {
    const result = await api.config.patch({}, [key]);
    ctx.toast(
      result.restart_required
        ? `${spec?.label || key} 已恢复默认值，重启 Core 后生效`
        : `${spec?.label || key} 已恢复默认值`,
    );
    await loadCoreConfig(ctx);
    renderCoreSettings(root, ctx);
  } catch (error) {
    ctx.toast(`恢复失败：${errorMessage(error)}`, "error");
  }
}

async function resetAllCoreConfig(root, ctx) {
  if (!local.config) return;
  const ok = await ctx.confirmSheet({
    title: "全部恢复默认？",
    message: "把所有 Core 配置改回默认值？密钥也会被清空，当前文件会先留一份 config.toml.bak。",
    confirmLabel: "恢复默认",
  });
  if (!ok) return;
  try {
    await api.config.resetAll();
    ctx.toast("已恢复全部默认值，重启 Core 后生效");
    await loadCoreConfig(ctx);
    renderCoreSettings(root, ctx);
  } catch (error) {
    ctx.toast(`恢复失败：${errorMessage(error)}`, "error");
  }
}

async function restoreCoreConfigBackup(root, ctx) {
  if (!local.config) return;
  const ok = await ctx.confirmSheet({
    title: "从备份恢复？",
    message: "用 config.toml.bak 覆盖当前配置？当前文件会先存为 config.toml.before-restore。",
    confirmLabel: "恢复",
  });
  if (!ok) return;
  try {
    await api.config.restoreBackup();
    ctx.toast("已从备份恢复，重启 Core 后生效");
    await loadCoreConfig(ctx);
    renderCoreSettings(root, ctx);
  } catch (error) {
    ctx.toast(`恢复失败：${errorMessage(error)}`, "error");
  }
}

// ---------------------------------------------------------------- 重启 Core

async function restartCore(root, ctx) {
  const status = root.querySelector("#restartStatus");
  const ok = await ctx.confirmSheet({
    title: "重启 Core？",
    message: "Core 会短暂断开，界面会自动重新连上。正在进行的对话会中断。",
    confirmLabel: "重启",
    danger: false,
  });
  if (!ok) return;
  if (status) {
    status.hidden = false;
    status.textContent = "已请求重启，等待 Core 回来…";
  }
  try {
    await api.core.restart();
  } catch (error) {
    const message = errorMessage(error);
    if (status) {
      status.textContent = String(message).includes("launchd")
        ? "当前 Core 不是由 launchd 启动的，请在启动它的终端里重新运行。"
        : `重启请求失败：${message}`;
    }
    return;
  }
  for (let attempt = 0; attempt < 40; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 750));
    try {
      // 旧的会话 cookie 在 Core 重启后失效，先向根路径要一张新的。
      await fetch("/", { credentials: "same-origin", cache: "no-store" });
      const ping = await api.ping();
      if (ping?.ok) {
        if (status) status.textContent = "Core 已重启，正在刷新界面…";
        setTimeout(() => location.reload(), 600);
        return;
      }
    } catch {
      // 还没起来，继续等。
    }
  }
  if (status) status.textContent = "Core 还没有恢复。执行 xijian status 看状态，xijian logs 看日志。";
}

// ---------------------------------------------------------------- 挂载

export function mount(root, ctx) {
  root.querySelector("#settingsCategorySelect")?.addEventListener("change", (event) => {
    ctx.navigate({ view: "settings", tab: event.target.value });
  });
  root.querySelector("#languageSelect")?.addEventListener("change", (event) => {
    setLanguage(event.target.value);
    render(root, ctx);
  });
  root.querySelector("#restartCoreButton")?.addEventListener("click", () => restartCore(root, ctx));
  root.querySelector("#replayOnboardingButton")?.addEventListener("click", () => ctx.showOnboarding?.());
  root.querySelector("#openHelpButton")?.addEventListener("click", () => window.open("/help.html", "_blank"));
  root.querySelector("#newChatFromSettings")?.addEventListener("click", () => ctx.navigate({ view: "chat" }));
}
