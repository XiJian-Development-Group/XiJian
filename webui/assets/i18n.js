// 隙间 WebUI — 国际化
//
// 中文是源文案，英文译文放在 locale.en.js。界面上的中文按原样匹配译文表，
// 渲染完成后再扫一遍 DOM，因此动态生成的文字也能切换语言。
// 聊天内容、角色名、用户输入不翻译。

const STORAGE_KEY = "xijian.web.language";
const SUPPORTED = ["zh-Hans", "en"];

//: 这些容器里是用户内容，不做翻译。
const SKIP_SELECTORS = [
  "#thread",
  ".bubble-text",
  ".recent-item",
  ".character-card",
  ".world-card",
  ".memory-card",
  ".pack-card",
  ".starter-grid",
  "textarea",
  "input",
].join(",");

const hasDOM = typeof document !== "undefined";

let dictionary = {};
let language = "zh-Hans";
let observer = null;
let pending = null;

const textCache = new WeakMap();
const attrCache = new WeakMap();
const patternCache = [];

// ------------------------------------------------------------------ 词条

export function loadDictionary(map) {
  dictionary = map || {};
  patternCache.length = 0;
}

export function getLanguage() {
  return language;
}

export function supportedLanguages() {
  return SUPPORTED.slice();
}

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function compiledPatterns() {
  if (patternCache.length) return patternCache;
  for (const [key, value] of Object.entries(dictionary)) {
    if (!key.includes("{")) continue;
    const body = escapeRegExp(key).replace(/\\\{[^}]*\\\}/g, "(.+?)");
    patternCache.push({ re: new RegExp(`^${body}$`), value });
  }
  return patternCache;
}

/**
 * 把一段中文翻成英文。找不到就原样返回。
 */
export function t(text) {
  if (language !== "en" || !text) return text;
  const direct = dictionary[text];
  if (direct) return direct;
  for (const { re, value } of compiledPatterns()) {
    const match = re.exec(text);
    if (match) {
      let index = 0;
      return value.replace(/\{[^}]*\}/g, () => match[++index] ?? "");
    }
  }
  return text;
}

// ------------------------------------------------------------------ DOM

function shouldSkip(node) {
  const element = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
  if (!element) return false;
  if (element.matches && element.matches(SKIP_SELECTORS)) return true;
  return Boolean(element.closest && element.closest(SKIP_SELECTORS));
}

function translateElement(element) {
  for (const attribute of ["title", "placeholder", "aria-label"]) {
    if (!element.hasAttribute(attribute)) continue;
    const original = attrCache.get(element)?.get(attribute) ?? element.getAttribute(attribute);
    if (!attrCache.has(element)) attrCache.set(element, new Map());
    attrCache.get(element).set(attribute, original);
    const translated = t(original);
    if (translated !== original) element.setAttribute(attribute, translated);
    else if (language === "zh-Hans") element.setAttribute(attribute, original);
  }
}

function translateTextNode(node) {
  const original = textCache.get(node) ?? node.nodeValue;
  if (!textCache.has(node)) textCache.set(node, original);
  const translated = t(original);
  const next = language === "en" ? translated : original;
  if (next !== node.nodeValue) node.nodeValue = next;
}

/**
 * 扫描并翻译一棵 DOM。中文时恢复原文。
 */
export function translateTree(root = document.body) {
  if (!hasDOM || !root) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    if (!node.nodeValue || !node.nodeValue.trim()) continue;
    if (shouldSkip(node)) continue;
    translateTextNode(node);
  }
  const elements = [root, ...root.querySelectorAll("*")];
  for (const element of elements) {
    if (element.matches && element.matches(SKIP_SELECTORS)) continue;
    translateElement(element);
  }
}

function scheduleTranslate() {
  if (pending) return;
  pending = requestAnimationFrame(() => {
    pending = null;
    translateTree(document.body);
  });
}

function observe() {
  if (observer) return;
  observer = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      if (mutation.type === "characterData") {
        if (shouldSkip(mutation.target)) continue;
        const node = mutation.target;
        const cached = textCache.get(node);
        if (cached === undefined) continue;
        // 自己翻译造成的改动要保留原文；应用改了文案才更新原文。
        const expected = language === "en" ? t(cached) : cached;
        if (node.nodeValue !== expected) textCache.set(node, node.nodeValue);
        continue;
      }
      for (const node of mutation.addedNodes) {
        if (node.nodeType === Node.TEXT_NODE) {
          if (shouldSkip(node)) continue;
          textCache.delete(node);
        }
      }
    }
    scheduleTranslate();
  });
  observer.observe(document.body, { childList: true, subtree: true, characterData: true });
}

/**
 * 初始化语言：优先读上次的选择，没有就用中文。
 */
export function initLanguage(map) {
  loadDictionary(map);
  let saved = null;
  try {
    saved = localStorage.getItem(STORAGE_KEY);
  } catch {
    saved = null;
  }
  language = SUPPORTED.includes(saved) ? saved : "zh-Hans";
  if (hasDOM) {
    document.documentElement.lang = language === "en" ? "en" : "zh-Hans";
    observe();
    translateTree(document.body);
  }
  return language;
}

/**
 * 切换语言并持久化。
 */
export function setLanguage(next) {
  language = SUPPORTED.includes(next) ? next : "zh-Hans";
  if (!hasDOM) return language;
  document.documentElement.lang = language === "en" ? "en" : "zh-Hans";
  try {
    localStorage.setItem(STORAGE_KEY, language);
  } catch {
    /* 隐私模式下写不进去也不影响使用 */
  }
  translateTree(document.body);
  document.dispatchEvent(new CustomEvent("xijian:language", { detail: { language } }));
  return language;
}
