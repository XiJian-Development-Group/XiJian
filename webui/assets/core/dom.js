// 隙间 WebUI — DOM 原语
//
// 只做「怎么造节点」，不含任何业务判断。视图层与浮层都从这里取。
// 约定：结构用 el() 拼，不写 innerHTML（Markdown 渲染在 markdown.js 里自己转义）。

const SVG_NS = "http://www.w3.org/2000/svg";

/**
 * 造一个元素。
 * props 支持 class / text / dataset / style（对象）/ on* 事件 / 其余走 setAttribute。
 */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "style" && typeof value === "object") Object.assign(node.style, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else {
      node.setAttribute(key, value === true ? "" : value);
    }
  }
  appendChildren(node, children);
  return node;
}

/** 删掉一个节点的全部子节点。 */
export function clear(node) {
  if (!node) return node;
  node.textContent = "";
  return node;
}

function appendChildren(node, children) {
  for (const child of children.flat(4)) {
    if (child === null || child === undefined || child === false || child === "") continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/**
 * 造一个 SVG 图标。paths 是若干 d 属性（描边路径），用当前颜色画。
 * 用 createElementNS 而不是 innerHTML，避免把标记当字符串塞进 DOM。
 */
export function svg(paths, { viewBox = "0 0 20 20", className = "" } = {}) {
  const node = document.createElementNS(SVG_NS, "svg");
  node.setAttribute("viewBox", viewBox);
  node.setAttribute("aria-hidden", "true");
  if (className) node.setAttribute("class", className);
  for (const d of Array.isArray(paths) ? paths : [paths]) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    node.append(path);
  }
  return node;
}

/** 关闭按钮统一长相。 */
export function closeButton(onClick, label = "关闭") {
  return el("button", {
    class: "icon-button",
    type: "button",
    "aria-label": label,
    onClick,
  }, svg("M5 5l10 10M15 5L5 15"));
}

/** 接口返回既可能是 {data:[...]}，也可能是裸数组。 */
export function asList(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.data)) return payload.data;
  if (Array.isArray(payload?.items)) return payload.items;
  if (Array.isArray(payload?.entries)) return payload.entries;
  return [];
}

export function badge(text, kind = "") {
  return el("span", { class: `badge ${kind}`.trim(), text });
}

export function button(label, onClick, kind = "") {
  return el("button", { class: `button ${kind}`.trim(), type: "button", text: label, onClick });
}

export function smallButton(label, onClick, kind = "text-button") {
  return el("button", { class: kind, type: "button", text: label, onClick });
}

export function emptyNote(text) {
  return el("p", { class: "empty-note", text });
}

export function paragraph(text, className = "prose") {
  return el("p", { class: className, text });
}

export function groupTitle(text) {
  return el("div", { class: "group-title", text });
}

export function field(label, control, hint, name = null) {
  return el(
    "div",
    { class: "field", ...(name ? { "data-field": name } : {}) },
    el("label", { text: label }),
    control,
    hint ? el("p", { class: "field-note", text: hint }) : null,
  );
}

/** 一行「标题 + 副标题 + 右侧动作」，列表页通用。 */
export function listRow({ title, subtitle, badges = [], extra = [], actions = [] } = {}) {
  return el(
    "div",
    { class: "list-row" },
    el(
      "div",
      { class: "list-row-main" },
      el("div", { class: "list-row-title" }, title, ...badges),
      subtitle ? el("div", { class: "list-row-sub", text: subtitle }) : null,
      ...extra,
    ),
    el("div", { class: "list-row-actions" }, ...actions),
  );
}

/** 一格「键 / 值」，状态面板用。 */
export function keyedRow(key, value) {
  return el(
    "div",
    { class: "state-cell" },
    el("div", { class: "k", text: key }),
    el("div", { class: "v", text: value === undefined || value === null ? "—" : String(value) }),
  );
}

/** 设置页与桌面页用的一行。 */
export function settingsRow(title, subtitle, actions = []) {
  return el(
    "div",
    { class: "list-row" },
    el(
      "div",
      { class: "list-row-main" },
      el("div", { class: "list-row-title", text: title }),
      subtitle ? el("div", { class: "list-row-sub", text: subtitle }) : null,
    ),
    el("div", { class: "list-row-actions" }, ...actions),
  );
}

/** 顶部提示条。连续同文案的提示合并成一条，避免刷屏。 */
export function toast(text, kind = "info") {
  const stack = document.querySelector("#toastStack");
  if (!stack) return null;
  const last = stack.lastElementChild;
  if (last && last.dataset.toast === String(text)) {
    last.dataset.count = String(Number(last.dataset.count ?? "1") + 1);
    return last;
  }
  const node = el("div", { class: `toast ${kind === "error" ? "error" : ""}`.trim(), text });
  node.dataset.toast = String(text);
  stack.append(node);
  setTimeout(() => {
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 200);
  }, kind === "error" ? 5200 : 2400);
  return node;
}
