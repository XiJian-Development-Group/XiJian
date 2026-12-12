// 浮层：表单字段、提交值、readValue、取消与确认。
import assert from "node:assert/strict";
import test from "node:test";

import { confirmSheet, createSheet, openForm } from "../assets/components/sheet.js";
import { el } from "../assets/core/dom.js";
import { resetBody, setupDOM } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

function dialogOf() {
  return document.body.querySelector("dialog.sheet");
}

test("openForm 渲染各类字段，提交时返回值带 trim 与 readValue", async () => {
  resetBody();
  const pending = openForm({
    title: "编辑记忆",
    submitLabel: "保存",
    fields: [
      { name: "title", label: "标题", value: " 旧标题 " },
      { name: "body", label: "正文", type: "textarea", rows: 3, value: "内容" },
      {
        name: "importance",
        label: "重要度",
        type: "select",
        value: "60",
        options: [
          { value: "30", label: "低" },
          { value: "60", label: "中" },
        ],
      },
      { name: "token", label: "密钥", type: "password" },
      { name: "note", label: "", type: "note", value: "这一行只是说明" },
      {
        name: "amount",
        label: "数量",
        value: "3",
        readValue: (values) => Number(values.amount) * 100,
      },
    ],
  });

  const dialog = dialogOf();
  assert.ok(dialog, "浮层要挂在 body 上");
  assert.equal(dialog.open, true);
  assert.equal(dialog.querySelector("h2").textContent, "编辑记忆");
  assert.equal(dialog.querySelectorAll("[data-field]").length, 6);
  assert.equal(dialog.querySelector('[data-field="note"] .field-note').textContent, "这一行只是说明");

  const title = dialog.querySelector('[data-field="title"] input');
  title.value = "  新标题  ";
  const importance = dialog.querySelector('[data-field="importance"] select');
  assert.equal(importance.value, "60");
  assert.equal(importance.querySelectorAll("option").length, 2);

  const buttons = dialog.querySelectorAll(".sheet-foot .button");
  assert.equal(buttons.length, 2);
  buttons[1].click();

  const values = await pending;
  assert.equal(values.title, "新标题");
  assert.equal(values.body, "内容");
  assert.equal(values.importance, "60");
  assert.equal(values.amount, 300);
  assert.equal("note" in values, false, "说明行不是输入框");
  assert.equal(document.body.querySelector("dialog.sheet"), null, "关闭后要移除");
});

test("openForm 取消给 null，密钥字段是 password 类型", async () => {
  resetBody();
  const pending = openForm({
    title: "添加后端",
    fields: [{ name: "api_key", label: "API Key", type: "password", placeholder: "可选" }],
  });
  const dialog = dialogOf();
  assert.equal(dialog.querySelector("input").getAttribute("type"), "password");
  dialog.querySelectorAll(".sheet-foot .button")[0].click();
  assert.equal(await pending, null);
  assert.equal(dialogOf(), null);
});

test("openForm 的右上角关闭按钮等同取消", async () => {
  resetBody();
  const pending = openForm({ title: "新建世界", fields: [{ name: "name", label: "名字" }] });
  dialogOf().querySelector(".icon-button").click();
  assert.equal(await pending, null);
});

test("openForm 的 onChange 拿到值、全部输入与 dialog", async () => {
  resetBody();
  const seen = [];
  const pending = openForm({
    title: "选提供商",
    fields: [
      {
        name: "provider",
        label: "提供商",
        type: "select",
        value: "a",
        options: [
          { value: "a", label: "甲" },
          { value: "b", label: "乙" },
        ],
        onChange: (value, inputs, dialog) => {
          seen.push({ value, hasInputs: inputs instanceof Map, hasDialog: Boolean(dialog) });
        },
      },
    ],
  });
  const select = dialogOf().querySelector("select");
  select.value = "b";
  select.dispatchEvent({ type: "change", target: select });
  assert.deepEqual(seen, [{ value: "b", hasInputs: true, hasDialog: true }]);
  dialogOf().querySelector(".sheet-foot .button").click();
  await pending;
});

test("confirmSheet 确认 true、取消 false，危险按钮带 danger 类", async () => {
  resetBody();
  const ok = confirmSheet({ title: "删除？", message: "不能恢复", confirmLabel: "删除" });
  let dialog = dialogOf();
  assert.equal(dialog.querySelector(".prose").textContent, "不能恢复");
  const buttons = dialog.querySelectorAll(".sheet-foot .button");
  assert.equal(buttons[1].className, "button danger");
  buttons[1].click();
  assert.equal(await ok, true);
  assert.equal(dialogOf(), null);

  const no = confirmSheet({ title: "重启？", message: "会断开", confirmLabel: "重启", danger: false });
  dialog = dialogOf();
  assert.equal(dialog.querySelectorAll(".sheet-foot .button")[1].className, "button primary");
  dialog.querySelectorAll(".sheet-foot .button")[0].click();
  assert.equal(await no, false);
});

test("createSheet 接收自定义 body 与 footer，close 后移除", () => {
  resetBody();
  const body = el("div", { class: "sheet-body" }, el("p", { text: "内容" }));
  const footer = el("div", { class: "sheet-foot" });
  const sheet = createSheet({ title: "安装资源包", body, footer });
  const dialog = dialogOf();
  assert.equal(dialog.querySelector("h2").textContent, "安装资源包");
  assert.equal(dialog.querySelector(".sheet-body").textContent, "内容");
  assert.ok(dialog.querySelector(".sheet-foot"));
  sheet.close();
  assert.equal(dialogOf(), null);
});
