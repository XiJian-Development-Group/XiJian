// 隙间 WebUI — 世界列表
//
// 每行显示名字、ID、更新时间；「详情」走路由 #/worlds/<id>/overview，
// 环境、算力、NPC、事件都在详情页里。

import { api } from "../api.js";
import { asList, badge, button, clear, el, emptyNote } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

export async function render(root, ctx) {
  clear(root);
  root.append(emptyNote("正在读取世界…"));
  let worlds;
  try {
    worlds = asList(await api.worlds());
  } catch (error) {
    clear(root);
    root.append(emptyNote(`世界列表读不出来：${errorMessage(error)}`));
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
      world.is_active ? badge("当前", "active") : null,
    );
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          title,
          el("div", {
            class: "list-row-sub",
            text: `ID ${world.id} · 更新于 ${ctx.format.time(world.updated_at)}`,
          }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          button("详情", () => ctx.navigate({ view: "worlds", id: world.id, tab: "overview" })),
          world.is_active
            ? null
            : button("设为当前", async () => {
                try {
                  await api.switchWorld(world.id);
                  ctx.toast("已切换当前世界");
                  await render(root, ctx);
                } catch (error) {
                  ctx.toast(errorMessage(error), "error");
                }
              }),
          button(
            "删除",
            async () => {
              const ok = await ctx.confirmSheet({
                title: `删除「${world.name || world.id}」？`,
                message: "世界和它的状态会一起删掉，不能恢复。",
              });
              if (!ok) return;
              try {
                await api.deleteWorld(world.id);
                ctx.toast("已删除");
                if (ctx.route?.()?.id === world.id) ctx.navigate({ view: "worlds" });
                else await render(root, ctx);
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

async function createWorld(ctx, root) {
  const values = await ctx.openForm({
    title: "新建世界",
    fields: [{ name: "name", label: "名字", placeholder: "例如：雾港" }],
    submitLabel: "创建",
  });
  if (!values?.name) return;
  try {
    await api.createWorld(values.name);
    ctx.toast("世界已创建");
    await render(root, ctx);
  } catch (error) {
    ctx.toast(errorMessage(error), "error");
  }
}

export function mount(root, ctx) {
  root.querySelector("#newWorldButton")?.addEventListener("click", () => createWorld(ctx, document.querySelector("#worldsBody")));
  // 刷新按当前路由重画：在详情页刷新不会把列表盖上去。
  root.querySelector("#refreshWorlds")?.addEventListener("click", () => ctx.refreshRoute());
}
