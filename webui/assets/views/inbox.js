// 隙间 WebUI — 收件箱
//
// 角色主动发来的消息与通话邀请：接受 / 拒绝 / 忽略。
// 侧栏角标由 app.js 在启动与 WS 事件后刷新，这里只管列表本身。

import { api } from "../api.js";
import { asList, badge, button, clear, el, emptyNote } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

const STATUS_LABELS = {
  pending: "待处理",
  sent: "已送达",
  accepted: "已接受",
  declined: "已拒绝",
  ignored: "已忽略",
};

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

export async function render(root, ctx) {
  clear(root);
  let actions;
  try {
    actions = asList(await api.initiatedActions());
  } catch (error) {
    root.append(emptyNote(`收件箱读不出来：${errorMessage(error)}`));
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
    const character = ctx.characterByID?.(action.character_id);
    const name = character ? ctx.characterName(character) : action.character_id;
    const isPending = action.status === "pending";
    const text =
      action.payload?.text ||
      action.payload?.message ||
      (action.kind === "voice_call" ? "想要和你通话" : "发来一条消息");
    const statusBadge = isPending
      ? badge(STATUS_LABELS.pending, "pending")
      : badge(STATUS_LABELS[action.status] ?? action.status ?? "", "muted");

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
            name,
            statusBadge,
            badge(action.kind === "voice_call" ? "通话" : "消息"),
          ),
          el("div", { class: "list-row-sub", text }),
          el("div", { class: "list-row-sub", text: ctx.format.time(action.triggered_at) }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          isPending ? button("接受", () => respond(action, "accepted", root, ctx), "primary") : null,
          isPending ? button("拒绝", () => respond(action, "declined", root, ctx)) : null,
          isPending ? button("忽略", () => respond(action, "ignored", root, ctx)) : null,
          action.status === "accepted" && action.character_id
            ? button("去对话", () => ctx.openChat(action.character_id))
            : null,
        ),
      ),
    );
  }
  root.append(list);
}

async function respond(action, response, root, ctx) {
  try {
    await api.respondInitiated(action.id, response);
    ctx.toast(response === "accepted" ? "已接受" : response === "declined" ? "已拒绝" : "已忽略");
    if (response === "accepted" && action.kind === "voice_call") {
      await ctx.startCall?.(action.character_id);
    }
    await render(root, ctx);
  } catch (error) {
    ctx.toast(errorMessage(error), "error");
  }
}

export function mount(root, ctx) {
  const body = document.querySelector("#inboxBody");
  root.querySelector("#refreshInbox")?.addEventListener("click", () => render(body, ctx));
  root.querySelector("#scanInboxButton")?.addEventListener("click", async () => {
    try {
      await api.scanInitiated();
      ctx.toast("扫描完成");
      await render(body, ctx);
    } catch (error) {
      ctx.toast(errorMessage(error), "error");
    }
  });
}
