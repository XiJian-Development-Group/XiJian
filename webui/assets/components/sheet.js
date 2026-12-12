// 隙间 WebUI — 浮层
//
// 全部浮层走 <dialog> + showModal()，不用 div 模拟。
// openForm / confirmSheet 返回 Promise，取消时给出 null / false；
// 需要自定义内容时用 createSheet 拿到底层骨架自己拼。

import { clear, closeButton, el } from "../core/dom.js";

/**
 * 造一个浮层。
 * body / footer 由调用方给节点；close() 负责关闭并在动画后移除。
 * onClose 只调一次。
 */
export function createSheet({ title, body, footer = null, className = "sheet", onClose = null } = {}) {
  const dialog = el("dialog", { class: className });
  let closed = false;

  const finish = () => {
    if (closed) return;
    closed = true;
    dialog.remove();
    if (typeof onClose === "function") onClose();
  };

  const close = () => {
    if (dialog.open) dialog.close();
    else finish();
  };

  dialog.append(
    el(
      "div",
      { class: "sheet-head" },
      el("h2", { text: title }),
      closeButton(close),
    ),
    body,
  );
  if (footer) dialog.append(footer);
  dialog.addEventListener("close", finish);
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, body, close, finish };
}

/**
 * 通用表单浮层。
 * fields: [{name,label,type,value,placeholder,options,rows,hint,onChange,readValue}]
 * type 支持 textarea / select / password / text / note（只显示一行说明，不是输入框）。
 */
export function openForm({ title, fields = [], submitLabel = "保存", onSubmit = null }) {
  return new Promise((resolve) => {
    let settled = false;
    const inputs = new Map();
    const body = el("div", { class: "sheet-body" });

    const settle = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
      if (typeof onSubmit === "function" && value) onSubmit(value);
    };

    for (const spec of fields) {
      if (spec.type === "note") {
        body.append(
          el(
            "div",
            { class: "field", "data-field": spec.name },
            el("p", { class: "field-note", text: spec.value ?? "" }),
          ),
        );
        continue;
      }
      let input;
      if (spec.type === "textarea") {
        input = el("textarea", { class: "text-area", rows: spec.rows ?? 4 });
        input.value = spec.value ?? "";
      } else if (spec.type === "select") {
        input = el("select", { class: "text-input" });
        for (const option of spec.options ?? []) {
          const item = el("option", { value: option.value, text: option.label });
          if (option.value === spec.value) item.selected = true;
          input.append(item);
        }
        input.value = spec.value ?? "";
      } else {
        input = el("input", {
          class: "text-input",
          type: spec.type === "password" ? "password" : "text",
          placeholder: spec.placeholder ?? "",
        });
        input.value = spec.value ?? "";
      }
      inputs.set(spec.name, input);
      const wrapper = el("div", { class: "field", "data-field": spec.name });
      wrapper.append(el("label", { text: spec.label }), input);
      if (spec.hint) wrapper.append(el("p", { class: "field-note", text: spec.hint }));
      body.append(wrapper);
      if (typeof spec.onChange === "function") {
        const notify = () => spec.onChange(input.value, inputs, sheet.dialog);
        input.addEventListener("change", notify);
        if (spec.type !== "select") input.addEventListener("input", notify);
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
          settle(null);
          sheet.close();
        },
      }),
      el("button", {
        class: "button primary",
        type: "button",
        text: submitLabel,
        onClick: () => {
          const values = {};
          for (const [name, input] of inputs) values[name] = String(input.value ?? "").trim();
          for (const spec of fields) {
            if (spec.type === "note") continue;
            if (typeof spec.readValue === "function") values[spec.name] = spec.readValue(values);
          }
          settle(values);
          sheet.close();
        },
      }),
    );

    const sheet = createSheet({ title, body, footer: foot, onClose: () => settle(null) });
    const first = inputs.values().next().value;
    if (first) first.focus();
  });
}

/** 确认浮层：确认给 true，取消给 false。 */
export function confirmSheet({ title, message, confirmLabel = "删除", danger = true }) {
  return new Promise((resolve) => {
    let settled = false;
    const settle = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const body = el("div", { class: "sheet-body" }, el("p", { class: "prose", text: message }));
    const foot = el(
      "div",
      { class: "sheet-foot" },
      el("button", {
        class: "button",
        type: "button",
        text: "取消",
        onClick: () => {
          settle(false);
          sheet.close();
        },
      }),
      el("button", {
        class: `button ${danger ? "danger" : "primary"}`,
        type: "button",
        text: confirmLabel,
        onClick: () => {
          settle(true);
          sheet.close();
        },
      }),
    );
    const sheet = createSheet({ title, body, footer: foot, onClose: () => settle(false) });
  });
}

/** 把一段任意节点装进浮层，返回 close。 */
export function openNodeSheet({ title, node, footer = null }) {
  const body = el("div", { class: "sheet-body" });
  clear(body);
  body.append(node);
  return createSheet({ title, body, footer });
}
