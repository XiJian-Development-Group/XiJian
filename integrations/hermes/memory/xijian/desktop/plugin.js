// 隙间（XiJian）Hermes 桌面插件 — 侧栏入口与专属页面
//
// 页面把三套东西放在一块：
//   1. 3D 舞台：SandboxedFrame 嵌 Core 的 /stage，opaque origin 用一次性票据换只读 token；
//   2. 世界模拟：直接读 Core 环境状态，并通过插件后端走 MCP 工具改天气、时间、事件、位置；
//   3. 角色记忆与对话：显示角色最近记忆与检索结果，输入框把消息送进当前 Hermes 会话，
//      助手流式回复同步成舞台字幕与说话状态。
//
// 这个文件不经过构建，使用 jsx() 调用而不是 JSX 语法；只 import @hermes/plugin-sdk、
// react 与 react/jsx-runtime。

import {
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  SandboxedFrame,
  haptic,
  host,
  useQuery,
  useQueryClient,
  useValue,
} from "@hermes/plugin-sdk";
import { jsx, jsxs } from "react/jsx-runtime";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const PLUGIN_ID = "xijian";
const ROUTE_PATH = "/xijian";

const WEATHER_OPTIONS = [
  { value: "clear", label: "晴" },
  { value: "cloudy", label: "多云" },
  { value: "overcast", label: "阴" },
  { value: "rain", label: "雨" },
  { value: "storm", label: "暴雨" },
  { value: "snow", label: "雪" },
  { value: "fog", label: "雾" },
  { value: "windy", label: "大风" },
];
const SEASON_LABELS = { spring: "春", summer: "夏", autumn: "秋", winter: "冬" };

let pluginCtx = null;

function h(tag, props, ...children) {
  const nextProps = props ? { ...props } : {};
  const key = nextProps.key;
  delete nextProps.key;
  const flat = children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false);
  if (flat.length === 0) return jsx(tag, nextProps, key);
  if (flat.length === 1) return jsx(tag, { ...nextProps, children: flat[0] }, key);
  return jsxs(tag, { ...nextProps, children: flat }, key);
}

const COLORS = {
  primary: "var(--ui-text-primary, #e9e4da)",
  secondary: "var(--ui-text-secondary, rgba(224, 217, 205, 0.78))",
  tertiary: "var(--ui-text-tertiary, rgba(224, 217, 205, 0.55))",
  stroke: "var(--ui-stroke-secondary, rgba(150, 150, 150, 0.26))",
  accent: "var(--ui-accent, #7fa6ff)",
};

const STYLE = {
  page: {
    display: "flex",
    flexDirection: "column",
    gap: "12px",
    padding: "18px 20px 16px",
    boxSizing: "border-box",
    width: "100%",
    height: "100%",
    minHeight: 0,
    overflow: "hidden",
    color: COLORS.primary,
  },
  header: {
    display: "flex",
    alignItems: "center",
    gap: "12px",
    flexWrap: "wrap",
    flex: "none",
  },
  title: { fontSize: "17px", fontWeight: 650, letterSpacing: "0.01em", lineHeight: 1.2 },
  subtitle: { fontSize: "12px", color: COLORS.tertiary, marginTop: "3px" },
  badge: {
    display: "inline-flex",
    alignItems: "center",
    gap: "6px",
    padding: "4px 10px",
    borderRadius: "999px",
    border: `1px solid ${COLORS.stroke}`,
    background: "color-mix(in srgb, var(--ui-text-primary, #888) 4%, transparent)",
    fontSize: "11px",
    color: COLORS.secondary,
    whiteSpace: "nowrap",
  },
  dot: (ok) => ({
    width: "7px",
    height: "7px",
    borderRadius: "999px",
    background: ok ? "#66c78d" : "#d98b62",
    boxShadow: ok ? "0 0 7px rgba(102, 199, 141, 0.6)" : "none",
    flex: "none",
  }),
  layout: {
    flex: "1 1 auto",
    minHeight: 0,
    display: "grid",
    gridTemplateColumns: "minmax(0, 1fr) 312px",
    gap: "12px",
  },
  layoutNarrow: {
    flex: "1 1 auto",
    minHeight: 0,
    display: "flex",
    flexDirection: "column",
    gap: "12px",
    overflowY: "auto",
    paddingRight: "2px",
  },
  stageCard: {
    position: "relative",
    minHeight: 0,
    borderRadius: "16px",
    overflow: "hidden",
    border: `1px solid ${COLORS.stroke}`,
    background: "#0d1018",
    boxShadow: "0 12px 30px rgba(0, 0, 0, 0.18)",
  },
  stageCardNarrow: { height: "clamp(320px, 58vh, 560px)", flex: "0 0 auto" },
  frame: { width: "100%", height: "100%", border: "none", display: "block" },
  stageOverlay: {
    position: "absolute",
    inset: 0,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: "24px",
    background: "linear-gradient(160deg, rgba(19, 23, 36, 0.92), rgba(13, 16, 24, 0.96))",
    textAlign: "center",
  },
  stageOverlayInner: { maxWidth: "420px", display: "flex", flexDirection: "column", gap: "10px", alignItems: "center" },
  sidebar: {
    minHeight: 0,
    overflowY: "auto",
    display: "flex",
    flexDirection: "column",
    gap: "10px",
    paddingRight: "2px",
  },
  sidebarNarrow: { overflowY: "visible", flex: "0 0 auto" },
  card: {
    border: `1px solid ${COLORS.stroke}`,
    borderRadius: "14px",
    padding: "12px 13px",
    background: "color-mix(in srgb, var(--ui-text-primary, #888) 3%, transparent)",
    display: "flex",
    flexDirection: "column",
    gap: "9px",
    flex: "none",
  },
  sectionTitle: { fontSize: "12px", fontWeight: 650, color: COLORS.primary, letterSpacing: "0.02em" },
  muted: { fontSize: "11.5px", color: COLORS.tertiary, lineHeight: 1.5 },
  text: { fontSize: "12px", color: COLORS.secondary, lineHeight: 1.55 },
  row: { display: "flex", alignItems: "center", gap: "7px", flexWrap: "wrap" },
  input: {
    flex: "1 1 120px",
    minWidth: 0,
    height: "30px",
    padding: "0 9px",
    borderRadius: "9px",
    border: `1px solid ${COLORS.stroke}`,
    background: "transparent",
    color: COLORS.primary,
    fontSize: "12px",
    outline: "none",
    boxSizing: "border-box",
  },
  select: {
    height: "30px",
    padding: "0 8px",
    borderRadius: "9px",
    border: `1px solid ${COLORS.stroke}`,
    background: "transparent",
    color: COLORS.primary,
    fontSize: "12px",
    outline: "none",
    minWidth: 0,
    flex: "1 1 100px",
  },
  button: (primary) => ({
    height: "30px",
    padding: "0 12px",
    borderRadius: "9px",
    border: `1px solid ${primary ? "transparent" : COLORS.stroke}`,
    background: primary ? COLORS.accent : "transparent",
    color: primary ? "var(--ui-bg-primary, #0c1018)" : COLORS.secondary,
    fontSize: "12px",
    fontWeight: 550,
    cursor: "pointer",
    whiteSpace: "nowrap",
    flex: "none",
  }),
  buttonSmall: {
    height: "26px",
    padding: "0 9px",
    borderRadius: "8px",
    border: `1px solid ${COLORS.stroke}`,
    background: "transparent",
    color: COLORS.secondary,
    fontSize: "11.5px",
    cursor: "pointer",
    whiteSpace: "nowrap",
    flex: "none",
  },
  errorText: { fontSize: "11.5px", color: "#e48a82", lineHeight: 1.5, whiteSpace: "pre-wrap" },
  memoryItem: {
    padding: "7px 9px",
    borderRadius: "9px",
    background: "color-mix(in srgb, var(--ui-text-primary, #888) 4%, transparent)",
    fontSize: "11.5px",
    lineHeight: 1.5,
    color: COLORS.secondary,
    wordBreak: "break-word",
  },
  divider: { height: "1px", background: COLORS.stroke, margin: "1px 0", opacity: 0.55 },
  stageBadge: {
    position: "absolute",
    left: "14px",
    bottom: "14px",
    padding: "5px 10px",
    borderRadius: "999px",
    background: "rgba(10, 12, 20, 0.6)",
    border: "1px solid rgba(255, 255, 255, 0.1)",
    color: "rgba(244, 240, 232, 0.82)",
    fontSize: "11px",
    backdropFilter: "blur(12px)",
    pointerEvents: "none",
    display: "flex",
    alignItems: "center",
    gap: "6px",
  },
};

function formatClock(value) {
  let minutes = 12 * 60;
  if (typeof value === "number" && Number.isFinite(value)) {
    minutes = Math.round(value);
  } else if (typeof value === "string" && value.trim()) {
    const match = value.trim().match(/^(\d{1,2}):(\d{2})/);
    if (match) {
      minutes = Math.max(0, Math.min(23, Number(match[1]))) * 60 + Math.min(59, Number(match[2]));
    } else {
      const numeric = Number(value);
      if (Number.isFinite(numeric)) minutes = Math.round(numeric);
    }
  }
  const normalized = ((minutes % 1440) + 1440) % 1440;
  return `${String(Math.floor(normalized / 60)).padStart(2, "0")}:${String(normalized % 60).padStart(2, "0")}`;
}

function weatherLabel(weather) {
  return WEATHER_OPTIONS.find((item) => item.value === weather)?.label || weather || "—";
}

function environmentLine(env) {
  if (!env) return "还没有环境数据";
  const parts = [];
  if (env.day) parts.push(`第 ${env.day} 天`);
  if (env.season) parts.push(SEASON_LABELS[env.season] || env.season);
  parts.push(formatClock(env.time_of_day));
  parts.push(weatherLabel(env.weather));
  if (env.paused) parts.push("已暂停");
  return parts.join(" · ");
}

function worldStatusText(environment) {
  if (!environment) return "";
  const parts = [];
  if (environment.day) parts.push(`第 ${environment.day} 天`);
  if (environment.season) parts.push(SEASON_LABELS[environment.season] || environment.season);
  parts.push(formatClock(environment.time_of_day));
  parts.push(weatherLabel(environment.weather));
  if (environment.paused) parts.push("已暂停");
  return parts.join(" · ");
}

function truncate(text, length = 140) {
  const value = String(text || "").trim();
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

function errorText(error) {
  if (!error) return "";
  const message = String(error.message || error);
  return message.length > 320 ? `${message.slice(0, 319)}…` : message;
}

function Button({ primary = false, small = false, disabled = false, onClick, children, title }) {
  const style = small ? STYLE.buttonSmall : STYLE.button(primary);
  return h(
    "button",
    {
      type: "button",
      title,
      disabled,
      onClick,
      style: { ...style, opacity: disabled ? 0.45 : 1, cursor: disabled ? "default" : "pointer" },
    },
    children
  );
}

function XijianPage() {
  const queryClient = useQueryClient();
  const source = pluginCtx?.source || "local";
  const focusedProfile = useValue(host.state.focusedSessionProfile);
  const windowProfile = useValue(host.state.profile);
  const activeSessionId = useValue(host.state.activeSessionId);
  const focusedSessionId = useValue(host.state.focusedSessionId);
  const viewport = useValue(host.state.viewport);
  const narrow = Boolean(viewport?.narrow);
  const profile = focusedProfile || windowProfile || "";
  const sessionId = focusedSessionId || activeSessionId || "";

  const statusQuery = useQuery({
    queryKey: [PLUGIN_ID, source, "status"],
    queryFn: () => pluginCtx.rest("/status"),
    refetchInterval: 10000,
    retry: 1,
  });
  const catalogQuery = useQuery({
    queryKey: [PLUGIN_ID, source, "catalog", profile],
    queryFn: () => pluginCtx.rest(`/catalog${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`),
    refetchInterval: 15000,
    retry: 1,
  });
  const catalog = catalogQuery.data || null;
  const characters = useMemo(() => catalog?.characters || [], [catalog]);
  const worlds = useMemo(() => catalog?.worlds || [], [catalog]);

  const [selection, setSelection] = useState({ characterId: "", worldId: "" });
  const lastProfileRef = useRef(profile);
  useEffect(() => {
    if (lastProfileRef.current === profile) return;
    lastProfileRef.current = profile;
    setSelection({ characterId: "", worldId: "" });
  }, [profile]);

  useEffect(() => {
    if (!catalog) return;
    const binding = catalog.binding || {};
    setSelection((previous) => {
      const nextCharacter = characters.some((item) => item.id === previous.characterId)
        ? previous.characterId
        : characters.some((item) => item.id === binding.character_id)
          ? binding.character_id
          : characters[0]?.id || "";
      const boundWorld = binding.world_id;
      const fallbackWorld = worlds.find((item) => item.is_active)?.id || worlds[0]?.id || "";
      const nextWorld = worlds.some((item) => item.id === previous.worldId)
        ? previous.worldId
        : worlds.some((item) => item.id === boundWorld)
          ? boundWorld
          : fallbackWorld;
      if (nextCharacter === previous.characterId && nextWorld === previous.worldId) return previous;
      return { characterId: nextCharacter, worldId: nextWorld };
    });
  }, [catalog, characters, worlds]);

  const { characterId, worldId } = selection;
  const selectedCharacter = characters.find((item) => item.id === characterId) || null;
  const selectedWorld = worlds.find((item) => item.id === worldId) || null;

  const worldQuery = useQuery({
    queryKey: [PLUGIN_ID, source, "world", worldId],
    queryFn: () => pluginCtx.rest(`/world?world_id=${encodeURIComponent(worldId)}`),
    enabled: Boolean(worldId),
    refetchInterval: 8000,
    retry: 1,
  });
  const environment = worldQuery.data?.environment || null;
  const worldName = worldQuery.data?.world?.name || selectedWorld?.name || "";

  const memoriesQuery = useQuery({
    queryKey: [PLUGIN_ID, source, "memories", characterId],
    queryFn: () => pluginCtx.rest(`/memories?character_id=${encodeURIComponent(characterId)}&limit=6`),
    enabled: Boolean(characterId),
    refetchInterval: 12000,
    retry: 1,
  });

  // 舞台票据：一次性，选择变化或手动刷新时重新申请。
  const frameRef = useRef(null);
  const stageSeq = useRef(0);
  const [stage, setStage] = useState({ url: "", loading: false, error: "" });
  const [stageReady, setStageReady] = useState(false);
  const [stageError, setStageError] = useState("");
  const [stageInfo, setStageInfo] = useState(null);

  const loadStage = useCallback(() => {
    const seq = ++stageSeq.current;
    if (!characterId || !worldId) {
      setStage({ url: "", loading: false, error: "" });
      return;
    }
    setStage({ url: "", loading: true, error: "" });
    pluginCtx
      .rest("/stage-ticket", {
        method: "POST",
        body: { character_id: characterId, world_id: worldId },
      })
      .then((result) => {
        if (seq !== stageSeq.current) return;
        if (!result?.stage_url) {
          setStage({ url: "", loading: false, error: "Core 没有返回舞台地址" });
          return;
        }
        setStage({ url: result.stage_url, loading: false, error: "" });
      })
      .catch((error) => {
        if (seq !== stageSeq.current) return;
        setStage({ url: "", loading: false, error: errorText(error) });
      });
  }, [characterId, worldId]);

  useEffect(() => {
    setStageReady(false);
    setStageError("");
    setStageInfo(null);
    loadStage();
  }, [loadStage]);

  const postStage = useCallback((payload) => {
    const target = frameRef.current?.contentWindow;
    if (!target) return;
    try {
      target.postMessage(payload, "*");
    } catch {
      /* frame 已卸载 */
    }
  }, []);

  useEffect(() => {
    const onMessage = (event) => {
      const frame = frameRef.current;
      if (!frame || event.source !== frame.contentWindow) return;
      const message = event.data;
      if (!message || typeof message !== "object") return;
      if (message.type === "xijian:stage-ready") {
        setStageReady(true);
        setStageError("");
        setStageInfo({
          character: message.character || null,
          world: message.world || null,
          modelError: message.model_error || "",
        });
        return;
      }
      if (message.type === "xijian:stage-error") {
        setStageReady(false);
        setStageError(String(message.message || "舞台页加载失败"));
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  // 当前 Hermes 会话的助手回复：流式累积并推给舞台做字幕与说话状态。
  useEffect(() => {
    if (!pluginCtx?.onEvent) return undefined;
    let buffer = "";
    let active = false;
    let speakTimer = null;
    const clearSpeakTimer = () => {
      if (speakTimer) {
        window.clearTimeout(speakTimer);
        speakTimer = null;
      }
    };
    const speakAfter = (text) => {
      clearSpeakTimer();
      const duration = Math.min(7000, Math.max(1000, String(text || "").length * 55));
      speakTimer = window.setTimeout(() => postStage({ type: "xijian:speak-end" }), duration);
    };
    const subscribe = (event, handler) => {
      if (typeof pluginCtx.onEvent !== "function") return null;
      const off = pluginCtx.onEvent(event, handler);
      return typeof off === "function" ? off : null;
    };
    const offStart = subscribe("message.start", () => {
      clearSpeakTimer();
      active = true;
      buffer = "";
      postStage({ type: "xijian:listening", active: false });
    });
    const offDelta = subscribe("message.delta", (event) => {
      const text = event?.payload?.text;
      if (typeof text !== "string" || !text) return;
      if (!active) {
        active = true;
        buffer = "";
      }
      buffer += text;
      clearSpeakTimer();
      postStage({ type: "xijian:say", text: buffer, speaking: true });
    });
    const offComplete = subscribe("message.complete", (event) => {
      const payloadText = typeof event?.payload?.text === "string" ? event.payload.text : "";
      const finalText = payloadText.trim() ? payloadText : buffer;
      active = false;
      buffer = "";
      clearSpeakTimer();
      if (finalText) {
        postStage({ type: "xijian:say", text: finalText, speaking: true });
        speakAfter(finalText);
      } else {
        postStage({ type: "xijian:speak-end" });
      }
    });
    const offError = subscribe("error", () => {
      clearSpeakTimer();
      active = false;
      buffer = "";
      postStage({ type: "xijian:speak-end" });
    });
    return () => {
      clearSpeakTimer();
      offStart?.();
      offDelta?.();
      offComplete?.();
      offError?.();
    };
  }, [postStage]);

  // 世界操作：走后端 /world-action（等同 MCP 工具），成功后刷新并推环境给舞台。
  const [actionBusy, setActionBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [eventName, setEventName] = useState("");
  const [weatherChoice, setWeatherChoice] = useState("");

  useEffect(() => {
    if (environment?.weather) setWeatherChoice(environment.weather);
  }, [environment?.weather]);

  const refreshWorld = useCallback(async () => {
    if (!worldId) return;
    try {
      const fresh = await pluginCtx.rest(`/world?world_id=${encodeURIComponent(worldId)}`);
      if (fresh) {
        queryClient.setQueryData([PLUGIN_ID, source, "world", worldId], fresh);
        if (fresh.environment) postStage({ type: "xijian:environment", environment: fresh.environment });
      } else {
        queryClient.invalidateQueries({ queryKey: [PLUGIN_ID, source, "world", worldId] });
      }
    } catch {
      queryClient.invalidateQueries({ queryKey: [PLUGIN_ID, source, "world", worldId] });
    }
  }, [postStage, queryClient, source, worldId]);

  const runWorldAction = useCallback(
    async (action, extra = {}) => {
      if (!worldId) return false;
      setActionBusy(action);
      setActionError("");
      try {
        await pluginCtx.rest("/world-action", {
          method: "POST",
          body: { action, world_id: worldId, character_id: characterId, ...extra },
        });
        await refreshWorld();
        queryClient.invalidateQueries({ queryKey: [PLUGIN_ID, source, "memories", characterId] });
        haptic("tap");
        return true;
      } catch (error) {
        setActionError(errorText(error));
        host.notify({ kind: "error", message: errorText(error) });
        return false;
      } finally {
        setActionBusy("");
      }
    },
    [characterId, queryClient, refreshWorld, source, worldId]
  );

  const applyWeather = useCallback(
    async (value) => {
      setWeatherChoice(value);
      const ok = await runWorldAction("set_weather", { weather: value });
      if (!ok && environment?.weather) setWeatherChoice(environment.weather);
    },
    [environment?.weather, runWorldAction]
  );

  const emitEvent = useCallback(
    async (event) => {
      event?.preventDefault?.();
      const name = eventName.trim();
      if (!name) return;
      const ok = await runWorldAction("emit_event", { name });
      if (ok) setEventName("");
    },
    [eventName, runWorldAction]
  );

  // 记忆搜索
  const [memoryQuery, setMemoryQuery] = useState("");
  const [memoryHits, setMemoryHits] = useState(null);
  const [memoryBusy, setMemoryBusy] = useState(false);
  const [memoryError, setMemoryError] = useState("");

  useEffect(() => {
    setMemoryQuery("");
    setMemoryHits(null);
    setMemoryError("");
  }, [characterId]);

  const submitMemorySearch = useCallback(
    async (event) => {
      event?.preventDefault?.();
      const query = memoryQuery.trim();
      if (!query || !characterId) return;
      setMemoryBusy(true);
      setMemoryError("");
      try {
        const result = await pluginCtx.rest("/memory-search", {
          method: "POST",
          body: { query, character_id: characterId },
        });
        setMemoryHits(Array.isArray(result?.hits) ? result.hits : []);
      } catch (error) {
        setMemoryError(errorText(error));
      } finally {
        setMemoryBusy(false);
      }
    },
    [characterId, memoryQuery]
  );

  // 对话输入：送进当前 Hermes 会话
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [composerError, setComposerError] = useState("");

  const sendPrompt = useCallback(
    async (event) => {
      event?.preventDefault?.();
      const text = draft.trim();
      if (!text || sending) return;
      if (!sessionId) {
        setComposerError("先在 Hermes 里打开一个对话，或点「新建对话」。");
        return;
      }
      setSending(true);
      setComposerError("");
      try {
        await host.request("prompt.submit", { session_id: sessionId, text });
        setDraft("");
        postStage({ type: "xijian:listening", active: true });
        haptic("tap");
      } catch (error) {
        setComposerError(errorText(error));
      } finally {
        setSending(false);
      }
    },
    [draft, postStage, sending, sessionId]
  );

  const newChat = useCallback(() => {
    try {
      host.newChat(profile || undefined);
    } catch (error) {
      setComposerError(errorText(error));
    }
  }, [profile]);

  const openCoreWeb = useCallback(() => {
    const url = statusQuery.data?.core_url;
    if (!url) return;
    if (pluginCtx?.os?.openExternal) pluginCtx.os.openExternal(url);
    else host.navigate("/xijian");
  }, [statusQuery.data?.core_url]);

  const connected = Boolean(statusQuery.data?.connected);
  const statusError = statusQuery.error ? errorText(statusQuery.error) : statusQuery.data?.error || "";
  const headerStatus = connected ? "Core 已连接" : statusQuery.isLoading ? "连接中…" : "Core 未连接";
  const binding = catalog?.binding || {};
  const profileLabel = catalog?.profile_name || profile || "当前 profile";
  const bindingText = binding.character_name
    ? `角色 profile：${binding.character_name}（${binding.profile_name || profileLabel}）`
    : "这个 profile 还没有绑定隙间角色；在 DevKit 里点「交付给 Hermes」生成。";
  const memories = memoryHits ?? memoriesQuery.data?.entries ?? [];
  const memoriesLoading = memoryHits === null && memoriesQuery.isLoading;
  const memoriesError = memoriesQuery.error ? errorText(memoriesQuery.error) : "";

  if (!catalog && catalogQuery.isLoading) {
    return h(
      "div",
      { className: "flex h-full min-h-0 flex-col", style: { ...STYLE.page, alignItems: "center", justifyContent: "center" } },
      h("div", { style: STYLE.title }, "隙间"),
      h("div", { style: { ...STYLE.muted, marginTop: "6px" } }, "正在连接隙间 Core…")
    );
  }

  if (catalogQuery.error && !catalog) {
    return h(
      "div",
      { className: "flex h-full min-h-0 flex-col", style: { ...STYLE.page, alignItems: "center", justifyContent: "center" } },
      h("div", { style: STYLE.title }, "隙间"),
      h("div", { style: { ...STYLE.errorText, marginTop: "8px", textAlign: "center", maxWidth: "440px" } }, errorText(catalogQuery.error)),
      h("div", { style: { marginTop: "12px" } }, h(Button, { primary: true, onClick: () => catalogQuery.refetch() }, "重试"))
    );
  }

  const noAssets = characters.length === 0 || worlds.length === 0;
  const stageMessage = !characters.length
    ? "还没有角色。先在 DevKit 里创建一个角色，再用「交付给 Hermes」生成 profile。"
    : !worlds.length
      ? "还没有世界。先在 DevKit 里创建一个世界，再回到这里。"
      : "";

  const stageOverlay = (() => {
    if (noAssets) {
      return h(
        "div",
        { style: STYLE.stageOverlay },
        h(
          "div",
          { style: STYLE.stageOverlayInner },
          h("div", { style: STYLE.title }, "隙间舞台还没准备好"),
          h("div", { style: STYLE.text }, stageMessage)
        )
      );
    }
    if (stage.error) {
      return h(
        "div",
        { style: STYLE.stageOverlay },
        h(
          "div",
          { style: STYLE.stageOverlayInner },
          h("div", { style: STYLE.title }, "舞台启动失败"),
          h("div", { style: STYLE.errorText }, stage.error),
          h("div", { style: STYLE.row }, h(Button, { primary: true, onClick: loadStage }, "重试"))
        )
      );
    }
    if (stageError) {
      return h(
        "div",
        { style: STYLE.stageOverlay },
        h(
          "div",
          { style: STYLE.stageOverlayInner },
          h("div", { style: STYLE.title }, "舞台页出错了"),
          h("div", { style: STYLE.errorText }, stageError),
          h("div", { style: STYLE.row }, h(Button, { primary: true, onClick: loadStage }, "刷新舞台"))
        )
      );
    }
    if (stage.loading || !stage.url) {
      return h(
        "div",
        { style: STYLE.stageOverlay },
        h(
          "div",
          { style: STYLE.stageOverlayInner },
          h("div", { style: STYLE.title }, "正在准备 3D 舞台…"),
          h("div", { style: STYLE.muted }, "要一张一次性票据才能打开舞台页")
        )
      );
    }
    return null;
  })();

  const frameNode = stage.url
    ? h(SandboxedFrame, {
        ref: frameRef,
        src: stage.url,
        title: "隙间 3D 舞台",
        style: STYLE.frame,
        onLoad: () => {},
        onError: () => setStageError("3D 舞台页加载失败"),
      })
    : null;

  const stageCard = h(
    "section",
    {
      style: narrow ? { ...STYLE.stageCard, ...STYLE.stageCardNarrow } : STYLE.stageCard,
      "aria-label": "隙间 3D 舞台",
    },
    frameNode,
    stageReady && stage.url
      ? h(
          "div",
          { style: STYLE.stageBadge },
          h("span", { style: { width: "6px", height: "6px", borderRadius: "999px", background: "#e7b45a" } }),
          h("span", {}, `${selectedCharacter?.name || "角色"} · ${worldName || "世界"}`)
        )
      : null,
    stageOverlay
  );

  const weatherCard = h(
    "section",
    { style: STYLE.card, "aria-label": "世界模拟" },
    h(
      "div",
      { style: STYLE.row, title: "世界模拟状态" },
      h("div", { style: { ...STYLE.sectionTitle, flex: "1 1 auto" } }, "世界模拟"),
      h("span", { style: STYLE.muted }, worldQuery.isFetching ? "同步中…" : connected ? "实时" : "离线")
    ),
    h("div", { style: STYLE.text }, worldName ? `${worldName}${environment ? ` · ${environmentLine(environment)}` : ""}` : "未选择世界"),
    h(
      "div",
      { style: STYLE.row },
      h(
        "select",
        {
          "aria-label": "天气",
          style: STYLE.select,
          value: weatherChoice || environment?.weather || "clear",
          disabled: !worldId || Boolean(actionBusy),
          onChange: (event) => applyWeather(event.target.value),
        },
        WEATHER_OPTIONS.map((option) => h("option", { key: option.value, value: option.value }, option.label))
      ),
      h(
        Button,
        {
          small: true,
          disabled: !worldId || Boolean(actionBusy),
          onClick: () => runWorldAction("set_paused", { paused: !(environment?.paused === true) }),
          title: environment?.paused ? "继续世界时钟" : "暂停世界时钟",
        },
        environment?.paused ? "继续" : "暂停"
      )
    ),
    h(
      "div",
      { style: STYLE.row },
      h(
        Button,
        { small: true, disabled: !worldId || Boolean(actionBusy), onClick: () => runWorldAction("advance_time", { minutes: 10 }) },
        actionBusy === "advance_time" ? "推进中…" : "快进 10 分钟"
      ),
      h(
        Button,
        { small: true, disabled: !worldId || Boolean(actionBusy), onClick: () => runWorldAction("advance_time", { minutes: 60 }) },
        "快进 1 小时"
      )
    ),
    h(
      "form",
      { style: STYLE.row, onSubmit: emitEvent },
      h("input", {
        style: STYLE.input,
        type: "text",
        value: eventName,
        placeholder: "发布一个世界事件，如街区庆典",
        "aria-label": "世界事件名称",
        disabled: !worldId || Boolean(actionBusy),
        onChange: (event) => setEventName(event.target.value),
      }),
      h("button", { type: "submit", style: { ...STYLE.button(false), opacity: !eventName.trim() || actionBusy ? 0.45 : 1 }, disabled: !worldId || Boolean(actionBusy) || !eventName.trim() }, "发布")
    ),
    actionError ? h("div", { style: STYLE.errorText }, actionError) : null,
    !connected && statusError ? h("div", { style: STYLE.muted }, statusError) : null
  );

  const memoryCard = h(
    "section",
    { style: STYLE.card, "aria-label": "角色记忆" },
    h("div", { style: STYLE.row }, h("div", { style: { ...STYLE.sectionTitle, flex: "1 1 auto" } }, "角色记忆"), h("span", { style: STYLE.muted }, `${memories.length} 条`)),
    h(
      "form",
      { style: STYLE.row, onSubmit: submitMemorySearch },
      h("input", {
        style: STYLE.input,
        type: "text",
        value: memoryQuery,
        placeholder: "搜索记忆…",
        "aria-label": "搜索角色记忆",
        disabled: !characterId,
        onChange: (event) => setMemoryQuery(event.target.value),
      }),
      h("button", { type: "submit", style: { ...STYLE.button(false), opacity: memoryBusy || !memoryQuery.trim() ? 0.45 : 1 }, disabled: memoryBusy || !memoryQuery.trim() }, memoryBusy ? "搜索中" : "检索")
    ),
    memoryHits !== null
      ? h("button", { type: "button", onClick: () => { setMemoryHits(null); setMemoryQuery(""); }, style: { ...STYLE.buttonSmall, alignSelf: "flex-start" } }, "清除搜索")
      : null,
    memoryError ? h("div", { style: STYLE.errorText }, memoryError) : null,
    memoriesLoading
      ? h("div", { style: STYLE.muted }, "正在读取记忆…")
      : memories.length === 0
        ? h("div", { style: STYLE.muted }, memoryHits !== null ? "没有匹配的记忆" : "这个角色还没有记忆条目")
        : memories.map((entry) =>
            h(
              "div",
              { key: entry.id || entry.content, style: STYLE.memoryItem },
              h("div", {}, truncate(entry.content, 160)),
              entry.score !== undefined
                ? h("div", { style: { ...STYLE.muted, marginTop: "3px" } }, `相关度 ${Number(entry.score).toFixed(2)}`)
                : null
            )
          ),
    memoriesError ? h("div", { style: STYLE.errorText }, memoriesError) : null
  );

  const profileCard = h(
    "section",
    { style: STYLE.card, "aria-label": "人设与 profile" },
    h("div", { style: STYLE.row }, h("div", { style: { ...STYLE.sectionTitle, flex: "1 1 auto" } }, "人设"), h("span", { style: STYLE.badge }, profileLabel)),
    h("div", { style: STYLE.text }, bindingText),
    h("div", { style: STYLE.muted }, "对话与人设由 Hermes 的 SOUL、记忆 Provider 和隙间 MCP 共同提供；世界模拟留在 Core 常驻服务。")
  );

  const composerCard = h(
    "section",
    { style: STYLE.card, "aria-label": "对话输入" },
    h("div", { style: STYLE.row }, h("div", { style: { ...STYLE.sectionTitle, flex: "1 1 auto" } }, "和角色说")),
    sessionId
      ? h(
          "form",
          { style: STYLE.row, onSubmit: sendPrompt },
          h("input", {
            style: STYLE.input,
            type: "text",
            value: draft,
            placeholder: "发送到当前 Hermes 会话…",
            "aria-label": "消息内容",
            disabled: sending,
            onChange: (event) => setDraft(event.target.value),
          }),
          h(
            "button",
            {
              type: "submit",
              style: { ...STYLE.button(true), opacity: sending || !draft.trim() ? 0.45 : 1 },
              disabled: sending || !draft.trim(),
            },
            sending ? "发送中" : "发送"
          )
        )
      : h(
          "div",
          { style: { display: "flex", flexDirection: "column", gap: "8px" } },
          h("div", { style: STYLE.muted }, "当前没有打开的 Hermes 会话。新开一个对话后，回复会同步到舞台字幕。"),
          h("button", { type: "button", onClick: newChat, style: { ...STYLE.button(true), alignSelf: "flex-start" } }, "新建对话")
        ),
    composerError ? h("div", { style: STYLE.errorText }, composerError) : null,
    h("div", { style: STYLE.muted }, sessionId ? "回复会实时显示在舞台下方，并驱动角色说话状态。" : "对话仍可在 Hermes 主界面里进行。")
  );

  const sidebar = h(
    "aside",
    { style: narrow ? { ...STYLE.sidebar, ...STYLE.sidebarNarrow } : STYLE.sidebar, "aria-label": "隙间信息面板" },
    weatherCard,
    memoryCard,
    profileCard,
    composerCard,
    stageInfo?.modelError
      ? h("div", { style: STYLE.muted }, `模型提示：${stageInfo.modelError}`)
      : null
  );

  return h(
    "div",
    { className: "flex h-full min-h-0 flex-col", style: narrow ? { ...STYLE.page, overflowY: "auto" } : STYLE.page },
    h(
      "header",
      { style: STYLE.header },
      h(
        "div",
        { style: { flex: "1 1 220px", minWidth: 0 } },
        h("div", { style: STYLE.title }, "隙间"),
        h("div", { style: STYLE.subtitle }, "世界模拟 · 3D 舞台 · 记忆与人设")
      ),
      h("span", { style: STYLE.badge, title: statusError || "" }, h("span", { style: STYLE.dot(connected) }), headerStatus),
      h(
        "select",
        {
          "aria-label": "选择角色",
          style: { ...STYLE.select, flex: "0 1 150px" },
          value: characterId,
          disabled: characters.length === 0,
          onChange: (event) => setSelection((previous) => ({ ...previous, characterId: event.target.value })),
        },
        characters.length === 0
          ? h("option", { value: "" }, "没有角色")
          : characters.map((character) => h("option", { key: character.id, value: character.id }, character.name))
      ),
      h(
        "select",
        {
          "aria-label": "选择世界",
          style: { ...STYLE.select, flex: "0 1 150px" },
          value: worldId,
          disabled: worlds.length === 0,
          onChange: (event) => setSelection((previous) => ({ ...previous, worldId: event.target.value })),
        },
        worlds.length === 0
          ? h("option", { value: "" }, "没有世界")
          : worlds.map((world) => h("option", { key: world.id, value: world.id }, world.name))
      ),
      h(Button, { small: true, onClick: loadStage, disabled: !characterId || !worldId, title: "重新申请舞台票据" }, "刷新舞台"),
      h(Button, { small: true, onClick: openCoreWeb, disabled: !statusQuery.data?.core_url, title: "在浏览器中打开 Core WebUI" }, "打开 WebUI")
    ),
    h("div", { style: narrow ? STYLE.layoutNarrow : STYLE.layout }, stageCard, sidebar)
  );
}

export default {
  id: PLUGIN_ID,
  name: "隙间 XiJian",
  description: "隙间世界模拟、3D 舞台、角色记忆与人设页面",
  register(ctx) {
    pluginCtx = ctx;
    ctx.registerMany([
      {
        id: "xijian-page",
        area: ROUTES_AREA,
        data: { path: ROUTE_PATH },
        render: () => h(XijianPage, {}),
      },
      {
        id: "xijian-nav",
        area: SIDEBAR_NAV_AREA,
        order: 72,
        data: { path: ROUTE_PATH, label: "隙间", codicon: "heart" },
      },
      {
        id: "xijian-open",
        area: PALETTE_AREA,
        data: {
          id: "xijian.open",
          label: "打开隙间舞台",
          keywords: ["xijian", "隙间", "3d", "角色", "world"],
          run: () => host.navigate(ROUTE_PATH),
        },
      },
    ]);
  },
};
