// 隙间 WebUI — 角色列表
//
// 卡片点开走路由 #/characters/<id>/<tab>，详情由 character-detail.js 画。
// 这里只管列表与顶部两个按钮。

import { api } from "../api.js";
import { clear, el } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

function backgroundURL(url) {
  return `url("${String(url).replace(/["\\\n]/g, "")}")`;
}

export function render(root, ctx) {
  const grid = root.querySelector("#characterGrid");
  const empty = root.querySelector("#charactersEmpty");
  const detail = root.querySelector("#characterDetail");
  if (!grid) return;
  clear(grid);
  const characters = ctx.state?.characters ?? [];
  if (empty) empty.hidden = characters.length > 0;
  if (detail && !ctx.route?.()?.id) {
    detail.hidden = true;
    clear(detail);
  }

  for (const character of characters) {
    const portrait = el("div", { class: "portrait" });
    const source = ctx.characterAvatar?.(character) ?? "";
    if (source) portrait.style.backgroundImage = backgroundURL(source);
    else portrait.textContent = String(ctx.characterName(character)).slice(0, 1);

    const card = el(
      "button",
      {
        class: "character-card",
        type: "button",
        onClick: () => ctx.navigate({ view: "characters", id: character.id, tab: "persona" }),
      },
      portrait,
      el("div", { class: "name", text: ctx.characterName(character) }),
      el("div", { class: "desc", text: ctx.characterDescription(character) || "没有简介" }),
    );
    grid.append(card);
  }
}

async function createCharacter(ctx) {
  const values = await ctx.openForm({
    title: "新建角色",
    fields: [
      { name: "display_name", label: "显示名", placeholder: "例如：林晚" },
      { name: "persona_doc", label: "人设", type: "textarea", rows: 5 },
    ],
    submitLabel: "创建",
  });
  if (!values?.display_name) return;
  try {
    await api.createCharacter({
      display_name: values.display_name,
      persona_doc: values.persona_doc ?? "",
    });
    ctx.toast("角色已创建");
    await ctx.reloadCharacters();
    // 在详情页里新建时回到列表；已经在列表上就不用再跳。
    if (ctx.route?.()?.id) ctx.navigate({ view: "characters" });
  } catch (error) {
    ctx.toast(errorMessage(error), "error");
  }
}

/** 绑定顶部按钮。同一个 root 只绑一次（app.js 负责记）。 */
export function mount(root, ctx) {
  root.querySelector("#newCharacterButton")?.addEventListener("click", () => createCharacter(ctx));
  root.querySelector("#refreshCharacters")?.addEventListener("click", async () => {
    await ctx.reloadCharacters();
    render(root, ctx);
  });
}
