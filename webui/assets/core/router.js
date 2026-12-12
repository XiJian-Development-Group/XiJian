// 隙间 WebUI — hash 路由
//
// 地址即状态：刷新不丢位置，也不需要服务端配合（全部落在 # 之后）。
//
//   #/chat
//   #/characters
//   #/characters/<id>/<tab>      tab ∈ persona / speech / assets / voice / memory / state
//   #/worlds
//   #/worlds/<id>/<tab>          tab ∈ overview / pois / npcs / events / plot
//   #/memory?character=<id>
//   #/inbox  #/packs  #/desktop
//   #/settings/<category>
//
// parseRoute 永远返回一个可用路由：认不出来的视图退回 chat，认不出来的
// tab 退回该视图的第一个 tab，id 做 decodeURIComponent。

export const DEFAULT_VIEW = "chat";

export const VIEWS = [
  "chat",
  "characters",
  "worlds",
  "memory",
  "inbox",
  "packs",
  "desktop",
  "settings",
];

/**
 * 带子页的视图与它们的 tab 顺序（第一个是默认 tab）。
 * characters 由 views/character-detail.js 消费，worlds 由 views/world-detail.js 消费，
 * memory 的路由查询（#/memory?character=）由 views/memory.js 读取。
 */
export const TABS = {
  characters: ["persona", "speech", "assets", "voice", "memory", "state"],
  worlds: ["overview", "pois", "npcs", "events", "plot"],
  settings: ["connection", "backends", "models", "core", "appearance", "data", "help"],
};

/** tab 必须跟着 id 走的视图：没有 id 时不显示子页。 */
export const DETAIL_VIEWS = ["characters", "worlds"];

function defaultTab(view) {
  return TABS[view]?.[0] ?? null;
}

function decode(value) {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/**
 * 解析 hash → { view, id, tab, query, raw }。
 * raw 是原始片段（不含 #），用于判断地址是否真的变了。
 */
export function parseRoute(hash) {
  const raw = String(hash ?? "").replace(/^#/, "");
  const [pathPart, queryPart = ""] = raw.split("?");
  const segments = pathPart.split("/").filter(Boolean).map(decode);

  const query = {};
  const params = new URLSearchParams(queryPart);
  for (const [key, value] of params.entries()) query[key] = value;

  let view = segments[0] ?? DEFAULT_VIEW;
  if (!VIEWS.includes(view)) {
    return { view: DEFAULT_VIEW, id: null, tab: defaultTab(DEFAULT_VIEW), query, raw, unknown: segments[0] ?? "" };
  }

  const id = DETAIL_VIEWS.includes(view) ? segments[1] ?? null : null;
  const allowed = TABS[view];
  let tab = null;
  if (allowed) {
    // 详情视图的 tab 是第三段（第二段是 id）；其余视图（设置）第二段就是 tab。
    const tabSegment = DETAIL_VIEWS.includes(view) ? segments[2] : segments[1];
    tab = tabSegment ?? defaultTab(view);
    if (!allowed.includes(tab)) tab = defaultTab(view);
    if (DETAIL_VIEWS.includes(view) && !id) tab = null;
  }

  return { view, id, tab, query, raw };
}

/** 路由 → hash 字符串（带 #）。 */
export function routeHash({ view = DEFAULT_VIEW, id = null, tab = null, query = {} } = {}) {
  const safeView = VIEWS.includes(view) ? view : DEFAULT_VIEW;
  let path = `#/${safeView}`;
  if (id) {
    path += `/${encodeURIComponent(id)}`;
    const allowed = TABS[safeView];
    const safeTab = allowed?.includes(tab) ? tab : defaultTab(safeView);
    if (allowed && safeTab) path += `/${safeTab}`;
  } else if (TABS[safeView] && tab && TABS[safeView].includes(tab)) {
    path += `/${tab}`;
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const suffix = params.toString();
  return suffix ? `${path}?${suffix}` : path;
}

function normalizeHash(target) {
  if (typeof target === "string") {
    const trimmed = target.trim();
    if (!trimmed) return routeHash({ view: DEFAULT_VIEW });
    if (trimmed.startsWith("#")) return trimmed;
    if (trimmed.startsWith("/")) return `#${trimmed}`;
    return `#/${trimmed}`;
  }
  return routeHash(target ?? {});
}

/**
 * 造一个路由。
 * win 默认取全局 window；测试里可以注入一个带 location / addEventListener 的假窗口。
 * onChange 收到 parseRoute 的结果，每次地址变化调用一次（包括 start 的那一次）。
 */
export function createRouter({ onChange, win = null, fallback = DEFAULT_VIEW } = {}) {
  const target = win ?? (typeof window !== "undefined" ? window : null);
  const listeners = [];
  let started = false;
  // 同一个地址连续出现（navigate 之后浏览器又派发 hashchange）只通知一次。
  let lastEmitted = null;

  const readHash = () => String(target?.location?.hash ?? "");

  function emit(hash, { force = false } = {}) {
    const route = parseRoute(hash);
    if (!force && hash === lastEmitted) return route;
    lastEmitted = hash;
    if (typeof onChange === "function") onChange(route);
    for (const listener of listeners.slice()) {
      try {
        listener(route);
      } catch (error) {
        console.error("router listener failed", error);
      }
    }
    return route;
  }

  function handleHashChange() {
    emit(readHash());
  }

  /** 当前路由（不触发回调）。 */
  function current() {
    return parseRoute(readHash());
  }

  /** 跳转。字符串接受 "chat" / "/chat" / "#/chat"。 */
  function navigate(targetRoute) {
    const hash = normalizeHash(targetRoute);
    if (!target) return parseRoute(hash);
    if (readHash() === hash) return emit(hash);
    target.location.hash = hash;
    // 浏览器会异步发 hashchange，这里同步给一次，视图不必等一帧。
    return emit(hash);
  }

  /** 监听额外的路由变化（视图可以自己订阅）。 */
  function subscribe(listener) {
    listeners.push(listener);
    return () => {
      const index = listeners.indexOf(listener);
      if (index >= 0) listeners.splice(index, 1);
    };
  }

  /** 开始监听；地址栏没有 hash 时补一个默认路由，刷新后仍落在同一个视图。 */
  function start() {
    if (started) return current();
    started = true;
    if (target?.addEventListener) target.addEventListener("hashchange", handleHashChange);
    const hash = readHash();
    if (!hash) {
      const initial = routeHash({ view: fallback });
      if (target?.history?.replaceState) {
        target.history.replaceState(null, "", initial);
      } else if (target?.location) {
        target.location.hash = initial;
      }
      return emit(initial);
    }
    return emit(hash);
  }

  function stop() {
    started = false;
    if (target?.removeEventListener) target.removeEventListener("hashchange", handleHashChange);
  }

  return { start, stop, navigate, current, subscribe };
}
