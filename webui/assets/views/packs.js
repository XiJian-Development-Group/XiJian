// 隙间 WebUI — 资源包
//
// 列表 + 安装（选文件或填服务器路径）+ 卸载。安装走 multipart 上传，
// 其他动作走 api.js 里已有的端点。

import { api } from "../api.js";
import { asList, badge, button, clear, el, emptyNote } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";
import { createSheet } from "../components/sheet.js";

export async function render(root, ctx) {
  clear(root);
  let packs;
  try {
    packs = asList(await api.packs());
  } catch (error) {
    root.append(emptyNote(`资源包读不出来：${errorMessage(error)}`));
    return;
  }
  if (packs.length === 0) {
    root.append(emptyNote("还没有安装资源包。点右上角「安装」，选一个 .zip 或 .7z 归档。"));
    return;
  }

  const list = el("div", { class: "list" });
  for (const pack of packs) {
    const id = pack.package_id ?? pack.id ?? "";
    list.append(
      el(
        "div",
        { class: "list-row" },
        el(
          "div",
          { class: "list-row-main" },
          el("div", { class: "list-row-title" }, pack.name ?? id, pack.version ? badge(pack.version) : null),
          el("div", {
            class: "list-row-sub",
            text: [id, pack.kind ?? pack.type ?? ""].filter(Boolean).join(" · "),
          }),
        ),
        el(
          "div",
          { class: "list-row-actions" },
          button(
            "卸载",
            async () => {
              const ok = await ctx.confirmSheet({
                title: `卸载「${pack.name ?? id}」？`,
                message: "包里的角色和世界不会自动删除，但相关资源会不可用。",
              });
              if (!ok) return;
              try {
                await api.uninstallPack(id);
                ctx.toast("已卸载");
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

/** 安装浮层：本地文件或服务器路径二选一。 */
export function installPackDialog(done) {
  const body = el("div", { class: "sheet-body" });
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
  const picker = el(
    "div",
    { class: "detail-actions", style: { marginLeft: "0", justifyContent: "flex-start" } },
    pick,
    fileLabel,
  );
  const pathInput = el("input", {
    type: "text",
    class: "path-input",
    placeholder: "或者填服务器上的归档路径",
  });
  const status = el("p", { class: "prose", text: "选一个包含 manifest 的 .zip 或 .7z 归档。" });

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
        sheet.close();
        done();
      } catch (error) {
        status.textContent = `安装失败：${errorMessage(error)}`;
        submit.disabled = false;
      }
    },
  });

  const foot = el(
    "div",
    { class: "sheet-foot" },
    el("button", { class: "button", type: "button", text: "取消", onClick: () => sheet.close() }),
    submit,
  );

  body.append(
    el("div", { class: "field" }, el("label", { text: "归档文件" }), picker, input),
    el("div", { class: "field" }, el("label", { text: "服务器路径" }), pathInput),
    status,
  );

  const sheet = createSheet({ title: "安装资源包", body, footer: foot });
  return sheet;
}

export function mount(root, ctx) {
  const body = document.querySelector("#packsBody");
  root.querySelector("#installPackButton")?.addEventListener("click", () =>
    installPackDialog(() => render(body, ctx)),
  );
  root.querySelector("#rescanPacksButton")?.addEventListener("click", async () => {
    try {
      await api.rescanPacks();
      ctx.toast("已重新扫描");
      await render(body, ctx);
    } catch (error) {
      ctx.toast(errorMessage(error), "error");
    }
  });
}
