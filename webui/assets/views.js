// 隙间 WebUI — 世界 / 记忆 / 收件箱 / 资源包 / 角色详情的视图
// 每个 render 函数只负责把数据画进给定容器，状态留在 app.js 的 ctx 里。

import { api, request } from "./api.js";

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === "dataset") {
      Object.assign(node.dataset, value);
    } else {
      node.setAttribute(key, value);
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) {
  node.textContent = "";
}

export function toast(text, kind = "info") {
  const stack = document.querySelector("#toastStack");
  const node = el("div", { class: `toast ${kind === "error" ? "error" : ""}`, text });
  stack.append(node);
  setTimeout(() => {
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 200);
  }, kind === "error" ? 5200 : 2400);
}

export function badge(text, kind = "") {
  return el("span", { class: `badge ${kind}`, text });
}

export function button(label, onClick, kind = "") {
  return el("button", { class: `button ${kind}`, type: "button", text: label, onClick });
}

export function asList(payload) {
  if (Array.isArray(payload)) return payload;
  return Array.isArray(payload?.data) ? payload.data : [];
}

export function formatTime(seconds) {
  if (!seconds) return "";
  const date = new Date(seconds * 1000);
  const now = new Date();
  const sameDay = date.toDateString() === now.toDateString();
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return time;
  return `${date.getMonth() + 1}月${date.getDate()}日 ${time}`;
}

/**
 * 通用表单浮层。
 * fields: [{name,label,type,value,placeholder,options,rows,hint,onChange}]
 * type 支持 textarea / select / password / text / note（只显示一行说明，不是输入框）。
 */
export function openForm({ title, fields, submitLabel = "保存", onSubmit }) {
  return new Promise((resolve) => {
    const dialog = el("dialog", { class: "sheet" });
    const inputs = new Map();

    const body = el("div", { class: "sheet-body" });
    for (const field of fields) {
      if (field.type === "note") {
        const wrapper = el("div", { class: "field", "data-field": field.name });
        const note = el("p", { class: "field-note", text: field.value ?? "" });
        wrapper.append(note);
        body.append(wrapper);
        continue;
      }
      let input;
      if (field.type === "textarea") {
        input = el("textarea", { class: "text-area", rows: field.rows ?? 4 });
        input.value = field.value ?? "";
      } else if (field.type === "select") {
        input = el("select", { class: "text-input" });
        for (const option of field.options ?? []) {
          const item = el("option", { value: option.value, text: option.label });
          if (option.value === field.value) item.selected = true;
          input.append(item);
        }
      } else {
        input = el("input", {
          class: "text-input",
          type: field.type === "password" ? "password" : "text",
          placeholder: field.placeholder ?? "",
        });
        input.value = field.value ?? "";
      }
      inputs.set(field.name, input);
      const wrapper = el("div", { class: "field", "data-field": field.name });
      wrapper.append(el("label", { text: field.label }), input);
      if (field.hint) wrapper.append(el("p", { class: "field-note", text: field.hint }));
      body.append(wrapper);
      if (typeof field.onChange === "function") {
        const notify = () => field.onChange(input.value, inputs, dialog);
        input.addEventListener("change", notify);
        if (field.type !== "select") input.addEventListener("input", notify);
      }
    }

    const foot = el(
      "div",
      { class: "sheet-foot" },
      el("button", {
        class: "button",
        type: "button",
        text: "取消",
        onClick: () => {
          dialog.close();
          resolve(null);
        },
      }),
      el("button", {
        class: "button primary",
        type: "button",
        text: submitLabel,
        onClick: () => {
          const values = {};
          for (const [name, input] of inputs) values[name] = input.value.trim();
          for (const field of fields) {
            if (field.type === "note") continue;
            if (typeof field.readValue === "function") values[field.name] = field.readValue(values);
          }
          dialog.close();
          resolve(values);
        },
      })
    );

    dialog.append(
      el(
        "div",
        { class: "sheet-head" },
        el("h2", { text: title }),
        el("button", {
          class: "icon-button",
          type: "button",
          "aria-label": "关闭",
          html: '<svg viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></svg>',
          onClick: () => {
            dialog.close();
            resolve(null);
          },
        })
      ),
      body,
      foot
    );

    dialog.addEventListener("close", () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
    const first = inputs.values().next().value;
    if (first) first.focus();
  });
}

export function confirmSheet({ title, message, confirmLabel = "删除", danger = true }) {
  return new Promise((resolve) => {
    const dialog = el("dialog", { class: "sheet" });
    dialog.append(
      el(
        "div",
        { class: "sheet-head" },
        el("h2", { text: title }),
        el("span")
      ),
      el("div", { class: "sheet-body" }, el("p", { class: "prose", text: message })),
      el(
        "div",
        { class: "sheet-foot" },
        el("button", {
          class: "button",
          type: "button",
          text: "取消",
          onClick: () => {
            dialog.close();
            resolve(false);
          },
        }),
        el("button", {
          class: `button ${danger ? "danger" : "primary"}`,
          type: "button",
          text: confirmLabel,
          onClick: () => {
            dialog.close();
            resolve(true);
          },
        })
      )
    );
    dialog.addEventListener("close", () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
  });
}

function emptyNote(text) {
  return el("p", { class: "empty-note", text });
}

// ---------------------------------------------------------------------------
// 世界
// ---------------------------------------------------------------------------

export async function renderWorlds(root, ctx) {
  clear(root);
  root.append(emptyNote("正在读取世界…"));
  let worlds;
  try {
    worlds = asList(await api.worlds());
  } catch (error) {
    clear(root);
    root.append(emptyNote(`世界列表读不出来：${error.message}`));
    return;
  }
  clear(root);
  if (worlds.length === 0) {
    root.append(emptyNote("还没有世界。新建一个，给它起个名字就行。"));
    return;
  }

  const list = el("div", { class: "list" });
  for (const world of worlds) {
    const title = el(
      "div",
      { class: "list-row-title" },
      world.name || world.id,
      world.is_active ? badge("当前", "active") : null
    );
    const row = el(
      "div",
      { class: "list-row" },
      el(
        "div",
        { class: "list-row-main" },
        title,
        el("div", {
          class: "list-row-sub",
          text: `ID ${world.id} · 更新于 ${formatTime(world.updated_at)}`,
        })
      ),
      el(
        "div",
        { class: "list-row-actions" },
        button("状态", () => openWorldState(world)),
        world.is_active
          ? null
          : button("设为当前", async () => {
              try {
                await api.switchWorld(world.id);
                toast("已切换当前世界");
                await renderWorlds(root, ctx);
              } catch (error) {
                toast(error.message, "error");
              }
            }),
        button("删除", async () => {
          const ok = await confirmSheet({
            title: `删除「${world.name || world.id}」？`,
            message: "世界和它的状态会一起删掉，不能恢复。",
          });
          if (!ok) return;
          try {
            await api.deleteWorld(world.id);
            toast("已删除");
            await renderWorlds(root, ctx);
          } catch (error) {
            toast(error.message, "error");
          }
        }, "danger")
      )
    );
    list.append(row);
  }
  root.append(list);
}

async function openWorldState(world) {
  let state;
  try {
    state = await api.worldState(world.id);
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  const env = state.environment ?? {};
  const cells = [
    ["天气", env.weather ?? "—"],
    ["时刻", typeof env.time_of_day === "number" ? `${Math.floor(env.time_of_day / 60)}:${String(env.time_of_day % 60).padStart(2, "0")}` : "—"],
    ["光照", env.light_level ?? "—"],
    ["NPC", state.npc_count ?? 0],
    ["当前", state.is_active ? "是" : "否"],
    ["更新", formatTime(state.updated_at)],
  ];
  const grid = el(
    "div",
    { class: "state-grid" },
    ...cells.map(([key, value]) =>
      el("div", { class: "state-cell" }, el("div", { class: "k", text: key }), el("div", { class: "v", text: String(value) }))
    )
  );

  const dialog = el("dialog", { class: "sheet" });
  dialog.append(
    el("div", { class: "sheet-head" }, el("h2", { text: `${state.name ?? world.name} · 世界状态` }),
      el("button", {
        class: "icon-button",
        type: "button",
        "aria-label": "关闭",
        html: '<svg viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></svg>',
        onClick: () => dialog.close(),
      })
    ),
    el("div", { class: "sheet-body" }, grid),
    el("div", { class: "sheet-foot" }, el("button", { class: "button", type: "button", text: "关闭", onClick: () => dialog.close() }))
  );
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

export async function createWorldDialog() {
  const values = await openForm({
    title: "新建世界",
    fields: [{ name: "name", label: "名字", placeholder: "例如：雾港" }],
    submitLabel: "创建",
  });
  if (!values?.name) return false;
  try {
    await api.createWorld(values.name);
    toast("世界已创建");
    return true;
  } catch (error) {
    toast(error.message, "error");
    return false;
  }
}

// ---------------------------------------------------------------------------
// 记忆
// ---------------------------------------------------------------------------

const memoryFilters = { characterID: "", query: "" };

export async function renderMemory(root, ctx) {
  clear(root);
  const toolbar = document.querySelector("#memoryCharacterFilter");
  if (toolbar) {
    const current = toolbar.value;
    clear(toolbar);
    toolbar.append(el("option", { value: "", text: "全部角色" }));
    for (const character of ctx.state.characters) {
      toolbar.append(el("option", { value: character.id, text: ctx.characterName(character) }));
    }
    toolbar.value = current || memoryFilters.characterID || "";
  }

  let entries;
  try {
    if (memoryFilters.query) {
      const hits = asList(
        await request("/v1/xijian/memory/search", {
          method: "POST",
          body: JSON.stringify({
            query: memoryFilters.query,
            character_id: memoryFilters.characterID || null,
            top_k: 50,
          }),
        })
      );
      // 搜索接口的每一条是 {entry, score}，列表接口直接给 entry。
      entries = hits.map((hit) => hit.entry ?? hit);
    } else {
      const query = new URLSearchParams({ limit: "100" });
      if (memoryFilters.characterID) query.set("character_id", memoryFilters.characterID);
      entries = asList(await request(`/v1/xijian/memory/entries?${query}`));
    }
  } catch (error) {
    root.append(emptyNote(`记忆读不出来：${error.message}`));
    return;
  }

  if (entries.length === 0) {
    root.append(emptyNote(memoryFilters.query ? "没有匹配的记忆。" : "还没有记忆。聊过的东西会慢慢记下来，也可以手动加。"));
    return;
  }

  const list = el("div", { class: "list" });
  for (const entry of entries) {
    const character = ctx.characterByID(entry.character_id);
    const importance = Number(entry.importance ?? 0);
    const meta = [
      character ? ctx.characterName(character) : entry.character_id ?? "未绑定角色",
      entry.source ?? "",
      importance > 0 ? `重要度 ${importance.toFixed(2)}` : "",
      entry.decay_score !== undefined ? `衰减 ${Number(entry.decay_score).toFixed(2)}` : "",
    ]
      .filter(Boolean)
      .join(" · ");

    const row = el(
      "div",
      { class: "list-row" },
      el(
        "div",
        { class: "list-row-main" },
        el("div", { class: "list-row-title", text: entry.content ?? "" }),
        el("div", { class: "list-row-sub", text: meta }),
        (entry.tags ?? []).length
          ? el("div", { class: "list-row-sub", text: (entry.tags ?? []).map((tag) => `#${tag}`).join(" ") })
          : null
      ),
      el(
        "div",
        { class: "list-row-actions" },
        button("编辑", () => editMemory(entry, ctx, () => renderMemory(root, ctx))),
        button("删除", async () => {
          const ok = await confirmSheet({ title: "删除这条记忆？", message: "删掉之后角色就不会再想起它。" });
          if (!ok) return;
          try {
            await api.deleteMemory(entry.id);
            toast("已删除");
            await renderMemory(root, ctx);
          } catch (error) {
            toast(error.message, "error");
          }
        }, "danger")
      )
    );
    list.append(row);
  }
  root.append(list);
}

async function editMemory(entry, ctx, done) {
  const values = await openForm({
    title: "编辑记忆",
    fields: [
      { name: "content", label: "内容", type: "textarea", value: entry.content ?? "", rows: 5 },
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
  try {
    await request(`/v1/xijian/memory/entries/${encodeURIComponent(entry.id)}`, {
      method: "PATCH",
      body: JSON.stringify({
        content: values.content,
        importance: Number(values.importance) / 100,
      }),
    });
    toast("已保存");
    done();
  } catch (error) {
    toast(error.message, "error");
  }
}

export async function createMemoryDialog(ctx) {
  const values = await openForm({
    title: "新建记忆",
    fields: [
      { name: "content", label: "内容", type: "textarea", rows: 5 },
      {
        name: "character_id",
        label: "属于哪个角色",
        type: "select",
        value: ctx.state.currentCharacterID ?? "",
        options: [
          { value: "", label: "不绑定角色" },
          ...ctx.state.characters.map((character) => ({
            value: character.id,
            label: ctx.characterName(character),
          })),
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
  if (!values?.content) return false;
  try {
    await request("/v1/xijian/memory/entries", {
      method: "POST",
      body: JSON.stringify({
        content: values.content,
        character_id: values.character_id || null,
        importance: Number(values.importance) / 100,
        source: "manual",
      }),
    });
    toast("记忆已创建");
    return true;
  } catch (error) {
    toast(error.message, "error");
    return false;
  }
}

export function setMemoryFilter(filter, value, ctx, root) {
  memoryFilters[filter] = value;
  renderMemory(root, ctx);
}

// ---------------------------------------------------------------------------
// 收件箱
// ---------------------------------------------------------------------------

export async function renderInbox(root, ctx) {
  clear(root);
  let actions;
  try {
    actions = asList(await api.initiatedActions());
  } catch (error) {
    root.append(emptyNote(`收件箱读不出来：${error.message}`));
    return;
  }

  const pending = actions.filter((action) => action.status === "pending").length;
  const sub = document.querySelector("#inboxSub");
  if (sub) sub.textContent = pending > 0 ? `${pending} 条待处理` : "没有待处理";
  updateInboxBadge(pending);

  if (actions.length === 0) {
    root.append(emptyNote("还没有角色主动发来的消息。角色想起你的时候，会到这里来。"));
    return;
  }

  const ordered = [...actions].sort((a, b) => (b.triggered_at ?? 0) - (a.triggered_at ?? 0));
  const list = el("div", { class: "list" });
  for (const action of ordered) {
    const character = ctx.characterByID(action.character_id);
    const name = character ? ctx.characterName(character) : action.character_id;
    const isPending = action.status === "pending";
    const text =
      action.payload?.text ||
      action.payload?.message ||
      (action.kind === "voice_call" ? "想要和你通话" : "发来一条消息");

    const statusLabels = {
      pending: "待处理",
      sent: "已送达",
      accepted: "已接受",
      declined: "已拒绝",
      ignored: "已忽略",
    };
    const statusBadge = isPending
      ? badge(statusLabels.pending, "pending")
      : badge(statusLabels[action.status] ?? action.status ?? "", "muted");

    const row = el(
      "div",
      { class: "list-row" },
      el(
        "div",
        { class: "list-row-main" },
        el("div", { class: "list-row-title" }, name, statusBadge, badge(action.kind === "voice_call" ? "通话" : "消息")),
        el("div", { class: "list-row-sub", text }),
        el("div", { class: "list-row-sub", text: formatTime(action.triggered_at) })
      ),
      el(
        "div",
        { class: "list-row-actions" },
        isPending
          ? button("接受", () => respond(action, "accepted", root, ctx), "primary")
          : null,
        isPending ? button("拒绝", () => respond(action, "declined", root, ctx)) : null,
        isPending ? button("忽略", () => respond(action, "ignored", root, ctx)) : null,
        action.status === "accepted" && action.character_id
          ? button("去对话", () => ctx.openChat(action.character_id))
          : null
      )
    );
    list.append(row);
  }
  root.append(list);
}

async function respond(action, response, root, ctx) {
  try {
    await api.respondInitiated(action.id, response);
    toast(response === "accepted" ? "已接受" : response === "declined" ? "已拒绝" : "已忽略");
    await renderInbox(root, ctx);
  } catch (error) {
    toast(error.message, "error");
  }
}

export function updateInboxBadge(count) {
  const node = document.querySelector("#inboxBadge");
  if (!node) return;
  node.hidden = !count;
  node.textContent = String(count);
}

export async function refreshInboxBadge() {
  try {
    const actions = asList(await api.initiatedActions({ status: "pending" }));
    updateInboxBadge(actions.length);
    return actions.length;
  } catch {
    return 0;
  }
}

// ---------------------------------------------------------------------------
// 资源包
// ---------------------------------------------------------------------------

export async function renderPacks(root) {
  clear(root);
  let packs;
  try {
    packs = asList(await api.packs());
  } catch (error) {
    root.append(emptyNote(`资源包读不出来：${error.message}`));
    return;
  }
  if (packs.length === 0) {
    root.append(emptyNote("还没有安装资源包。点右上角「安装」，选一个 .zip 或 .7z 归档。"));
    return;
  }

  const list = el("div", { class: "list" });
  for (const pack of packs) {
    const id = pack.package_id ?? pack.id ?? "";
    const row = el(
      "div",
      { class: "list-row" },
      el(
        "div",
        { class: "list-row-main" },
        el("div", { class: "list-row-title" }, pack.name ?? id, pack.version ? badge(pack.version) : null),
        el("div", { class: "list-row-sub", text: [id, pack.kind ?? pack.type ?? ""].filter(Boolean).join(" · ") })
      ),
      el(
        "div",
        { class: "list-row-actions" },
        button("卸载", async () => {
          const ok = await confirmSheet({
            title: `卸载「${pack.name ?? id}」？`,
            message: "包里的角色和世界不会自动删除，但相关资源会不可用。",
          });
          if (!ok) return;
          try {
            await api.uninstallPack(id);
            toast("已卸载");
            await renderPacks(root);
          } catch (error) {
            toast(error.message, "error");
          }
        }, "danger")
      )
    );
    list.append(row);
  }
  root.append(list);
}

export function installPackDialog(done) {
  const dialog = el("dialog", { class: "sheet" });
  const input = el("input", { type: "file", accept: ".zip,.7z", class: "visually-hidden", id: "packFileInput" });
  const fileLabel = el("span", { class: "list-row-sub", text: "未选择文件" });
  const pick = el("button", {
    class: "button",
    type: "button",
    text: "选择归档…",
    onClick: () => input.click(),
  });
  input.addEventListener("change", () => {
    fileLabel.textContent = input.files?.[0]?.name ?? "未选择文件";
  });
  const picker = el("div", { class: "detail-actions", style: "margin-left:0;justify-content:flex-start" }, pick, fileLabel);
  const pathInput = el("input", {
    type: "text",
    class: "path-input",
    placeholder: "或者填服务器上的归档路径",
  });
  const status = el("p", { class: "prose", text: "选一个包含 manifest 的 .zip 或 .7z 归档。" });

  const close = () => {
    dialog.close();
    dialog.remove();
  };

  const submit = el("button", {
    class: "button primary",
    type: "button",
    text: "安装",
    onClick: async () => {
      const file = input.files?.[0];
      const path = pathInput.value.trim();
      if (!file && !path) {
        status.textContent = "先选一个文件，或者填一个路径。";
        return;
      }
      submit.disabled = true;
      status.textContent = "正在安装…";
      try {
        if (file) {
          const form = new FormData();
          form.append("file", file);
          const response = await fetch("/v1/xijian/packs/install", {
            method: "POST",
            credentials: "same-origin",
            body: form,
          });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
        } else {
          await api.installPackPath(path);
        }
        toast("资源包已安装");
        close();
        done();
      } catch (error) {
        status.textContent = `安装失败：${error.message}`;
        submit.disabled = false;
      }
    },
  });

  dialog.append(
    el("div", { class: "sheet-head" }, el("h2", { text: "安装资源包" }),
      el("button", {
        class: "icon-button",
        type: "button",
        "aria-label": "关闭",
        html: '<svg viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></svg>',
        onClick: close,
      })
    ),
    el(
      "div",
      { class: "sheet-body" },
      el("div", { class: "field" }, el("label", { text: "归档文件" }), picker, input),
      el("div", { class: "field" }, el("label", { text: "服务器路径" }), pathInput),
      status
    ),
    el(
      "div",
      { class: "sheet-foot" },
      el("button", { class: "button", type: "button", text: "取消", onClick: close }),
      submit
    )
  );
  document.body.append(dialog);
  dialog.showModal();
}

// ---------------------------------------------------------------------------
// 角色详情
// ---------------------------------------------------------------------------

export async function renderCharacterDetail(container, character, ctx) {
  clear(container);
  container.hidden = false;

  let full = character;
  try {
    full = await api.character(character.id);
  } catch {
    /* 列表里的字段也够画 */
  }

  const nameInput = el("input", { class: "text-input", type: "text" });
  nameInput.value = full.display_name ?? "";
  const persona = el("textarea", { class: "text-area", rows: 6 });
  persona.value = full.persona_doc ?? "";

  const emotions = [
    ["neutral", "平静"],
    ["happy", "开心"],
    ["sad", "难过"],
    ["angry", "生气"],
    ["shy", "害羞"],
    ["excited", "兴奋"],
    ["tired", "疲惫"],
  ];
  const emotionSelect = el("select", { class: "text-input" });
  for (const [value, label] of emotions) {
    emotionSelect.append(el("option", { value, text: label }));
  }
  const currentEmotion = full.default_emotion ?? "neutral";
  emotionSelect.value = emotions.some(([value]) => value === currentEmotion) ? currentEmotion : "neutral";

  const save = async () => {
    try {
      await api.updateCharacter(full.id, {
        display_name: nameInput.value.trim(),
        persona_doc: persona.value,
        default_emotion: emotionSelect.value,
      });
      toast("已保存");
      ctx.reloadCharacters();
    } catch (error) {
      toast(error.message, "error");
    }
  };

  container.append(
    el(
      "div",
      { class: "detail-head" },
      el("h2", { text: full.display_name || full.name || full.id }),
      el("span", { class: "list-row-sub", text: full.id }),
      el(
        "div",
        { class: "detail-actions" },
        button("返回列表", () => {
          container.hidden = true;
        }),
        button("开始对话", () => ctx.openChat(full.id), "primary")
      )
    ),
    el("div", { class: "field" }, el("label", { text: "显示名" }), nameInput),
    el("div", { class: "field" }, el("label", { text: "人设" }), persona),
    el("div", { class: "field" }, el("label", { text: "默认情绪" }), emotionSelect),
    el(
      "div",
      { class: "detail-actions" },
      button("保存", save, "primary"),
      button("删除", async () => {
        const ok = await confirmSheet({
          title: `删除「${full.display_name || full.id}」？`,
          message: "角色和它的记忆绑定会一起删掉，不能恢复。",
        });
        if (!ok) return;
        try {
          await api.deleteCharacter(full.id);
          toast("已删除");
          container.hidden = true;
          ctx.reloadCharacters();
        } catch (error) {
          toast(error.message, "error");
        }
      }, "danger")
    )
  );
  container.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
