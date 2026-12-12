// 隙间 WebUI — 桌面
//
// 桌宠与壁纸：列表、显示 / 收起、应用 / 还原、删除。
// Agent 没跑或无界面时，Core 会回 shown/set=false，这里明确告诉用户原因。

import { api } from "../api.js";
import { clear, el, emptyNote, groupTitle, settingsRow, smallButton } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";

// 这两个列表只被本视图使用，放在模块里即可。
const local = { pets: [], wallpapers: [], loading: false };

async function load(ctx) {
  const [pets, wallpapers] = await Promise.all([
    api.desktop.pets.list().catch(() => ({ data: [] })),
    api.desktop.wallpapers.list().catch(() => ({ data: [] })),
  ]);
  local.pets = Array.isArray(pets?.data) ? pets.data : [];
  local.wallpapers = Array.isArray(wallpapers?.data) ? wallpapers.data : [];
  return local;
}

export async function render(root, ctx) {
  clear(root);
  root.append(emptyNote("正在读取桌面配置…"));
  try {
    await load(ctx);
  } catch (error) {
    clear(root);
    root.append(emptyNote(`桌面配置读不出来：${errorMessage(error)}`));
    return;
  }
  clear(root);

  root.append(groupTitle("桌宠"));
  if (local.pets.length === 0) {
    root.append(
      el("p", {
        class: "prose",
        text: "还没有桌宠。选一个角色放到桌面，它会在屏幕角落待着，点一下打开隙间。",
      }),
    );
  }
  for (const pet of local.pets) {
    const character = ctx.characterByID?.(pet.character_id);
    const name = character ? ctx.characterName(character) : pet.character_id;
    const actions = pet.is_active
      ? [smallButton("收起", () => setPetActive(pet, false, root, ctx))]
      : [smallButton("显示", () => setPetActive(pet, true, root, ctx))];
    actions.push(smallButton("删除", () => removePet(pet, root, ctx), "text-button danger-text"));
    root.append(settingsRow(name, pet.is_active ? "在桌面上" : "未显示", actions));
  }

  root.append(groupTitle("壁纸"));
  if (local.wallpapers.length === 0) {
    root.append(
      el("p", {
        class: "prose",
        text: "还没有壁纸。给壁纸填一张本机图片的完整路径，应用后桌面会换成它。",
      }),
    );
  }
  for (const wallpaper of local.wallpapers) {
    const character = ctx.characterByID?.(wallpaper.character_id);
    const name = character ? ctx.characterName(character) : wallpaper.character_id;
    const path = wallpaper.env_settings?.image_path ?? "未设置图片";
    const actions = wallpaper.is_active
      ? [smallButton("还原", () => setWallpaperActive(wallpaper, false, root, ctx))]
      : [smallButton("应用", () => setWallpaperActive(wallpaper, true, root, ctx))];
    actions.push(smallButton("删除", () => removeWallpaper(wallpaper, root, ctx), "text-button danger-text"));
    root.append(settingsRow(name, path, actions));
  }
}

async function setPetActive(pet, active, root, ctx) {
  try {
    const result = active
      ? await api.desktop.pets.activate(pet.id)
      : await api.desktop.pets.deactivate(pet.id);
    const desktop = result?.desktop ?? {};
    if (active && desktop.shown === false) {
      ctx.toast(
        desktop.reason === "headless"
          ? "Agent 在无界面模式下运行，桌宠不会显示"
          : "已激活，但 Agent 没有运行，桌面上暂时看不到",
        "error",
      );
    } else {
      ctx.toast(active ? "已放到桌面" : "已收起");
    }
    await render(root, ctx);
  } catch (error) {
    ctx.toast(`操作失败：${errorMessage(error)}`, "error");
  }
}

async function setWallpaperActive(wallpaper, active, root, ctx) {
  try {
    const result = active
      ? await api.desktop.wallpapers.activate(wallpaper.id)
      : await api.desktop.wallpapers.deactivate(wallpaper.id);
    const desktop = result?.desktop ?? {};
    if (active && desktop.set === false) {
      ctx.toast(
        desktop.reason === "headless"
          ? "Agent 在无界面模式下运行，壁纸没有真的换"
          : "已激活，但 Agent 没有运行，壁纸没有真的换",
        "error",
      );
    } else {
      ctx.toast(active ? "壁纸已应用" : "壁纸已还原");
    }
    await render(root, ctx);
  } catch (error) {
    ctx.toast(`操作失败：${errorMessage(error)}`, "error");
  }
}

async function removePet(pet, root, ctx) {
  const ok = await ctx.confirmSheet({ title: "删除桌宠", message: "把它从桌面移除？", confirmLabel: "删除" });
  if (!ok) return;
  try {
    await api.desktop.pets.remove(pet.id);
    await render(root, ctx);
    ctx.toast("已删除");
  } catch (error) {
    ctx.toast(`删除失败：${errorMessage(error)}`, "error");
  }
}

async function removeWallpaper(wallpaper, root, ctx) {
  const ok = await ctx.confirmSheet({ title: "删除壁纸", message: "删除这条壁纸记录？", confirmLabel: "删除" });
  if (!ok) return;
  try {
    await api.desktop.wallpapers.remove(wallpaper.id);
    await render(root, ctx);
    ctx.toast("已删除");
  } catch (error) {
    ctx.toast(`删除失败：${errorMessage(error)}`, "error");
  }
}

async function addPet(root, ctx) {
  const characters = ctx.state?.characters ?? [];
  if (characters.length === 0) {
    ctx.toast("先创建一个角色");
    return;
  }
  const values = await ctx.openForm({
    title: "添加桌宠",
    submitLabel: "添加",
    fields: [
      {
        name: "character_id",
        label: "角色",
        type: "select",
        value: ctx.state.currentCharacterID ?? characters[0].id,
        options: characters.map((item) => ({ value: item.id, label: ctx.characterName(item) })),
      },
    ],
  });
  if (!values) return;
  try {
    await api.desktop.pets.create({ character_id: values.character_id, is_active: false });
    await render(root, ctx);
    ctx.toast("已添加，点「显示」放到桌面");
  } catch (error) {
    ctx.toast(`添加失败：${errorMessage(error)}`, "error");
  }
}

async function addWallpaper(root, ctx) {
  const characters = ctx.state?.characters ?? [];
  if (characters.length === 0) {
    ctx.toast("先创建一个角色");
    return;
  }
  const values = await ctx.openForm({
    title: "添加壁纸",
    submitLabel: "添加",
    fields: [
      {
        name: "character_id",
        label: "角色",
        type: "select",
        value: ctx.state.currentCharacterID ?? characters[0].id,
        options: characters.map((item) => ({ value: item.id, label: ctx.characterName(item) })),
      },
      { name: "image_path", label: "图片路径", placeholder: "/Users/你/Pictures/wallpaper.jpg" },
    ],
  });
  if (!values) return;
  try {
    await api.desktop.wallpapers.create({
      character_id: values.character_id,
      env_settings: { image_path: values.image_path },
      is_active: false,
    });
    await render(root, ctx);
    ctx.toast("已添加，点「应用」换壁纸");
  } catch (error) {
    ctx.toast(`添加失败：${errorMessage(error)}`, "error");
  }
}

export function mount(root, ctx) {
  const body = document.querySelector("#desktopBody");
  root.querySelector("#addPetButton")?.addEventListener("click", () => addPet(body, ctx));
  root.querySelector("#addWallpaperButton")?.addEventListener("click", () => addWallpaper(body, ctx));
}
