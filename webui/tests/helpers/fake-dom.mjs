// 测试用的最小 DOM。
//
// 只实现 webui 视图用得到的那部分语义，但该像真的地方必须像真的：
//   · textContent = "" 会清空子节点；innerHTML 赋值同样清空子节点
//   · appendChild 是「移动」而不是复制（同一个节点不会挂两个父亲）
//   · select.value = x 会同步 option.selected，selectedOptions 跟着变
//   · dataset 读写与 data-* 属性是同一份数据
//   · dialog.close() 会派发 close 事件（浮层的清理就挂在那上面）
//
// 选择器只支持视图里真正用到的形状：tag / #id / .class / [attr="value"]，
// 以及用空格表示的祖先关系。

const ELEMENT_NODE = 1;
const TEXT_NODE = 3;
const COMMENT_NODE = 8;
const SVG_NS = "http://www.w3.org/2000/svg";

function toAttrName(prop) {
  return `data-${String(prop).replace(/[A-Z]/g, (char) => `-${char.toLowerCase()}`)}`;
}

function toPropName(attr) {
  return attr
    .slice("data-".length)
    .replace(/-([a-z])/g, (_, char) => char.toUpperCase());
}

export class FakeNode {
  constructor(nodeType) {
    this.nodeType = nodeType;
    this.childNodes = [];
    this.parentNode = null;
  }

  get parentElement() {
    return this.parentNode && this.parentNode.nodeType === ELEMENT_NODE ? this.parentNode : null;
  }

  get children() {
    return this.childNodes.filter((node) => node.nodeType === ELEMENT_NODE);
  }

  get firstElementChild() {
    return this.children[0] ?? null;
  }

  get lastElementChild() {
    const list = this.children;
    return list[list.length - 1] ?? null;
  }

  appendChild(node) {
    if (!(node instanceof FakeNode)) throw new TypeError("appendChild 只接受节点");
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  append(...nodes) {
    for (const node of nodes) {
      if (node === null || node === undefined) continue;
      this.appendChild(node);
    }
    return this;
  }

  removeChild(node) {
    const index = this.childNodes.indexOf(node);
    if (index < 0) return node;
    this.childNodes.splice(index, 1);
    node.parentNode = null;
    return node;
  }

  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }

  get textContent() {
    if (this.nodeType === TEXT_NODE) return this.nodeValue ?? "";
    return this.childNodes.map((node) => node.textContent).join("");
  }

  set textContent(value) {
    if (this.nodeType === TEXT_NODE) {
      this.nodeValue = String(value ?? "");
      return;
    }
    this.childNodes = [];
    const text = String(value ?? "");
    if (text) {
      const node = new FakeText(text);
      node.parentNode = this;
      this.childNodes.push(node);
    }
  }

  contains(node) {
    let cursor = node;
    while (cursor) {
      if (cursor === this) return true;
      cursor = cursor.parentNode;
    }
    return false;
  }

  cloneNode() {
    if (this.nodeType === TEXT_NODE) return new FakeText(this.nodeValue);
    if (this.nodeType === COMMENT_NODE) return new FakeComment(this.nodeValue);
    const copy = new FakeElement(this.tagName.toLowerCase(), this.namespaceURI);
    for (const [key, value] of this._attributes) copy._attributes.set(key, value);
    for (const node of this.childNodes) copy.appendChild(node.cloneNode(true));
    return copy;
  }
}

export class FakeText extends FakeNode {
  constructor(value) {
    super(TEXT_NODE);
    this.nodeValue = String(value ?? "");
  }

  get textContent() {
    return this.nodeValue;
  }

  set textContent(value) {
    this.nodeValue = String(value ?? "");
  }
}

export class FakeComment extends FakeNode {
  constructor(value) {
    super(COMMENT_NODE);
    this.nodeValue = String(value ?? "");
  }
}

class ClassList {
  constructor(element) {
    this.element = element;
  }

  _set() {
    return this.element._classes;
  }

  add(...names) {
    for (const name of names) if (name) this._set().add(String(name).trim());
  }

  remove(...names) {
    for (const name of names) this._set().delete(String(name).trim());
  }

  contains(name) {
    return this._set().has(String(name).trim());
  }

  toggle(name, force) {
    const value = force === undefined ? !this.contains(name) : Boolean(force);
    if (value) this.add(name);
    else this.remove(name);
    return value;
  }
}

export class FakeElement extends FakeNode {
  constructor(tagName, namespaceURI = null) {
    super(ELEMENT_NODE);
    this.tagName = String(tagName).toUpperCase();
    this.namespaceURI = namespaceURI;
    this._attributes = new Map();
    this._classes = new Set();
    this._listeners = new Map();
    this._dataset = null;
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.selected = false;
    this.checked = false;
    this.open = false;
    this.files = [];
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.innerHTMLValue = "";
    this.value = "";
    this.className = "";
    if (this.tagName === "SELECT") this._value = "";
  }

  get dataset() {
    if (!this._dataset) {
      const element = this;
      this._dataset = new Proxy(
        {},
        {
          get(_target, prop) {
            if (typeof prop !== "string") return undefined;
            const value = element._attributes.get(toAttrName(prop));
            return value === undefined ? undefined : value;
          },
          set(_target, prop, value) {
            element.setAttribute(toAttrName(prop), String(value));
            return true;
          },
          has(_target, prop) {
            return element._attributes.has(toAttrName(prop));
          },
          deleteProperty(_target, prop) {
            element.removeAttribute(toAttrName(prop));
            return true;
          },
          ownKeys() {
            return [...element._attributes.keys()]
              .filter((key) => key.startsWith("data-"))
              .map((key) => toPropName(key));
          },
          getOwnPropertyDescriptor() {
            return { configurable: true, enumerable: true, writable: true, value: undefined };
          },
        },
      );
    }
    return this._dataset;
  }

  get classList() {
    return new ClassList(this);
  }

  get className() {
    return [...this._classes].join(" ");
  }

  set className(value) {
    this._classes = new Set(String(value ?? "").split(/\s+/).filter(Boolean));
    if (this._classes.size) this._attributes.set("class", this.className);
    else this._attributes.delete("class");
  }

  get innerHTML() {
    return this.innerHTMLValue;
  }

  set innerHTML(value) {
    // 真 DOM 里给 innerHTML 赋值会替换全部子节点。
    this.childNodes = [];
    this.innerHTMLValue = String(value ?? "");
  }

  setAttribute(name, value) {
    const key = String(name);
    this._attributes.set(key, String(value));
    if (key === "class") this.className = value;
  }

  get id() {
    return this.getAttribute("id") ?? "";
  }

  set id(value) {
    this._attributes.set("id", String(value ?? ""));
  }

  // 这几个属性在真 DOM 里是「反射属性」：读写 .x 等同读写 attribute。
  get type() {
    return this.getAttribute("type") ?? "";
  }

  set type(value) {
    this.setAttribute("type", value);
  }

  get placeholder() {
    return this.getAttribute("placeholder") ?? "";
  }

  set placeholder(value) {
    this.setAttribute("placeholder", value);
  }

  get min() {
    return this.getAttribute("min") ?? "";
  }

  set min(value) {
    this.setAttribute("min", value);
  }

  get max() {
    return this.getAttribute("max") ?? "";
  }

  set max(value) {
    this.setAttribute("max", value);
  }

  get rows() {
    return Number(this.getAttribute("rows") ?? 0);
  }

  set rows(value) {
    this.setAttribute("rows", value);
  }

  getAttribute(name) {
    const value = this._attributes.get(String(name));
    return value === undefined ? null : value;
  }

  hasAttribute(name) {
    return this._attributes.has(String(name));
  }

  removeAttribute(name) {
    this._attributes.delete(String(name));
  }

  addEventListener(type, listener) {
    if (!this._listeners.has(type)) this._listeners.set(type, new Set());
    this._listeners.get(type).add(listener);
  }

  removeEventListener(type, listener) {
    this._listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event) {
    const type = event?.type;
    event.target = event.target ?? this;
    event.currentTarget = this;
    for (const listener of this._listeners.get(type) ?? []) listener.call(this, event);
    return true;
  }

  /** 测试里点一下。 */
  click() {
    this.dispatchEvent({ type: "click", target: this, preventDefault() {}, stopPropagation() {} });
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  blur() {}

  scrollIntoView() {}

  matches(selector) {
    return matchesSelector(this, String(selector).trim());
  }

  closest(selector) {
    let cursor = this;
    while (cursor) {
      if (cursor.nodeType === ELEMENT_NODE && matchesSelector(cursor, selector)) return cursor;
      cursor = cursor.parentNode;
    }
    return null;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector) {
    return queryAll(this, selector);
  }

  get selectedOptions() {
    if (this.tagName !== "SELECT") return [];
    const list = this.children.filter((child) => child.tagName === "OPTION");
    const selected = list.find((option) => option.selected);
    return selected ? [selected] : [];
  }

  get value() {
    if (this.tagName === "SELECT") return this._value ?? "";
    return this._value ?? "";
  }

  set value(next) {
    this._value = String(next ?? "");
    if (this.tagName === "SELECT") {
      // 真 DOM 里设 select.value 会挪动选中项。
      for (const option of this.children.filter((child) => child.tagName === "OPTION")) {
        option.selected = option.getAttribute("value") === this._value;
      }
    }
  }

  get options() {
    return this.children.filter((child) => child.tagName === "OPTION");
  }

  showModal() {
    this.open = true;
  }

  show() {
    this.open = true;
  }

  close() {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: "close", target: this });
  }
}

// ---------------------------------------------------------------- 选择器

function parseCompound(text) {
  const compound = { tag: null, id: null, classes: [], attrs: [] };
  const pattern = /([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=\\?"?([^\]"]*)\\?"?)?\]/g;
  let match;
  let consumed = 0;
  while ((match = pattern.exec(text)) !== null) {
    consumed = pattern.lastIndex;
    if (match[1]) compound.tag = match[1].toUpperCase();
    else if (match[2]) compound.id = match[2];
    else if (match[3]) compound.classes.push(match[3]);
    else if (match[4]) compound.attrs.push({ name: match[4], value: match[5] ?? null });
  }
  if (consumed !== text.length) throw new Error(`测试 DOM 不认识的选择器：${text}`);
  return compound;
}

function matchesCompound(element, text) {
  if (!text) return false;
  if (text === "*") return true;
  const compound = parseCompound(text);
  if (compound.tag && element.tagName !== compound.tag) return false;
  if (compound.id && element.getAttribute("id") !== compound.id) return false;
  for (const name of compound.classes) if (!element.classList.contains(name)) return false;
  for (const attr of compound.attrs) {
    const value = element.getAttribute(attr.name);
    if (value === null) return false;
    if (attr.value !== null && attr.value !== "" && value !== attr.value) return false;
  }
  return true;
}

function matchesSelector(element, selector) {
  const alternatives = String(selector)
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return alternatives.some((alternative) => matchesSingleChain(element, alternative));
}

function matchesSingleChain(element, selector) {
  const parts = selector.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return false;
  if (!matchesCompound(element, parts[parts.length - 1])) return false;
  let index = parts.length - 2;
  let cursor = element.parentNode;
  while (index >= 0 && cursor) {
    if (cursor.nodeType === ELEMENT_NODE && matchesCompound(cursor, parts[index])) index -= 1;
    cursor = cursor.parentNode;
  }
  return index < 0;
}

function queryAll(root, selector) {
  const parts = String(selector).split(",").map((item) => item.trim()).filter(Boolean);
  const found = [];
  const walk = (node) => {
    for (const child of node.childNodes) {
      if (child.nodeType !== ELEMENT_NODE) continue;
      if (parts.some((part) => matchesSelector(child, part)) && !found.includes(child)) found.push(child);
      walk(child);
    }
  };
  walk(root);
  return found;
}

// ---------------------------------------------------------------- document

export class FakeDocument {
  constructor() {
    this.nodeType = 9;
    this.childNodes = [];
    this._listeners = new Map();
    this.activeElement = null;
    this.documentElement = this.createElement("html");
    this.body = this.createElement("body");
    this.head = this.createElement("head");
    this.documentElement.append(this.head, this.body);
    this.appendChild(this.documentElement);
    this.documentElement.ownerDocument = this;
  }

  get parentNode() {
    return null;
  }

  appendChild(node) {
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  createElement(tagName) {
    const element = new FakeElement(tagName);
    element.ownerDocument = this;
    return element;
  }

  createElementNS(namespace, tagName) {
    const element = new FakeElement(tagName, namespace ?? SVG_NS);
    element.ownerDocument = this;
    return element;
  }

  createTextNode(value) {
    const node = new FakeText(value);
    node.ownerDocument = this;
    return node;
  }

  createComment(value) {
    return new FakeComment(value);
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector) {
    const found = queryAll(this.body, selector).concat(queryAll(this.head, selector));
    if (matchesSelector(this.documentElement, selector)) found.unshift(this.documentElement);
    return found;
  }

  getElementById(id) {
    return this.querySelector(`#${id}`);
  }

  createTreeWalker(root) {
    const nodes = [];
    const walk = (node) => {
      for (const child of node.childNodes) {
        if (child.nodeType === TEXT_NODE) nodes.push(child);
        walk(child);
      }
    };
    walk(root);
    let index = -1;
    const walker = {
      currentNode: null,
      nextNode() {
        index += 1;
        walker.currentNode = nodes[index] ?? null;
        return walker.currentNode;
      },
    };
    return walker;
  }

  addEventListener(type, listener) {
    if (!this._listeners.has(type)) this._listeners.set(type, new Set());
    this._listeners.get(type).add(listener);
  }

  removeEventListener(type, listener) {
    this._listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event) {
    for (const listener of this._listeners.get(event?.type) ?? []) listener(event);
    return true;
  }
}

/**
 * 装一套 DOM 到全局，返回 document 与卸载函数。
 * 视图模块在调用时才读 document，所以装完再 import 也来得及。
 */
export function installDOM({ origin = "http://127.0.0.1:18500" } = {}) {
  const document = new FakeDocument();
  const previous = {
    document: globalThis.document,
    Node: globalThis.Node,
    Element: globalThis.Element,
    location: globalThis.location,
    window: globalThis.window,
    localStorage: globalThis.localStorage,
  };

  globalThis.document = document;
  globalThis.Node = FakeNode;
  globalThis.Element = FakeElement;
  FakeNode.ELEMENT_NODE = ELEMENT_NODE;
  FakeNode.TEXT_NODE = TEXT_NODE;
  FakeNode.COMMENT_NODE = COMMENT_NODE;
  globalThis.NodeFilter = { SHOW_TEXT: 4, SHOW_ELEMENT: 1 };
  // i18n 渲染后用 MutationObserver + rAF 扫 DOM；测试里只要「存在且不报错」。
  globalThis.MutationObserver = class MutationObserver {
    constructor(callback) {
      this.callback = callback;
    }
    observe() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  };
  globalThis.requestAnimationFrame = (callback) => setTimeout(() => callback(Date.now()), 0);
  globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
  const location = {
    origin,
    protocol: "http:",
    host: "127.0.0.1:18500",
    port: "18500",
    hash: "",
    search: "",
    reload() {},
  };
  globalThis.location = location;
  const windowListeners = new Map();
  const fakeWindow = {
    location,
    addEventListener(type, listener) {
      if (!windowListeners.has(type)) windowListeners.set(type, new Set());
      windowListeners.get(type).add(listener);
    },
    removeEventListener(type, listener) {
      windowListeners.get(type)?.delete(listener);
    },
    dispatch(type, event = {}) {
      const payload = { type, preventDefault() {}, stopPropagation() {}, target: fakeWindow, ...event };
      for (const listener of [...(windowListeners.get(type) ?? [])]) listener(payload);
      return payload;
    },
    open() {},
  };
  globalThis.window = fakeWindow;

  // 浏览器永远有 localStorage；node 里要么没有要么要开关，这里给一份内存版。
  const storage = new Map();
  globalThis.localStorage = {
    getItem(key) {
      return storage.has(String(key)) ? storage.get(String(key)) : null;
    },
    setItem(key, value) {
      storage.set(String(key), String(value));
    },
    removeItem(key) {
      storage.delete(String(key));
    },
    clear() {
      storage.clear();
    },
    get length() {
      return storage.size;
    },
    key(index) {
      return [...storage.keys()][index] ?? null;
    },
  };

  return {
    document,
    location,
    window: globalThis.window,
    storage,
    uninstall() {
      globalThis.localStorage = previous.localStorage;
      globalThis.document = previous.document;
      globalThis.Node = previous.Node;
      globalThis.Element = previous.Element;
      globalThis.location = previous.location;
      globalThis.window = previous.window;
    },
  };
}

/** 造一个带 id 的容器并挂到 body 上。 */
export function mountContainer(document, { tag = "div", id = null, classes = [] } = {}) {
  const node = document.createElement(tag);
  if (id) node.id = id;
  if (classes.length) node.className = classes.join(" ");
  document.body.append(node);
  return node;
}

/** 往容器里补一个子元素（顶栏按钮、面板之类）。 */
export function addChild(parent, { tag = "div", id = null, classes = [], text = null } = {}) {
  const node = parent.ownerDocument.createElement(tag);
  if (id) node.id = id;
  if (classes.length) node.className = classes.join(" ");
  if (text !== null) node.textContent = text;
  parent.append(node);
  return node;
}
