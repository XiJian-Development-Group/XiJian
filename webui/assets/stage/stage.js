// 隙间 WebUI — 3D 舞台
//
// 一个常驻 canvas。chat 视图与角色「形象」标签页共用同一个实例：mount() 把
// 根节点挪到当前容器，避免切视图时重建 WebGL 上下文。其余视图 setVisible(false)
// 时停掉 rAF。
//
// 没有 WebGL、没有启用中的模型、加载失败都退化为立绘或文字头像，不阻断对话。
// three / three-vrm / three-vrm-animation 在第一次需要渲染时才动态加载，
// 因此本文件在 node 测试里可以安全 import。

import { createLipSync } from "./lip-sync.js";
import { environmentProfile, lerpProfile } from "./env.js";
import { emotionLabel, resolveExpression } from "./expression.js";
import { createMotionPlayer, motionURL, selectMotion } from "./motion.js";
import {
  disposeVRM,
  expressionNames,
  loadVRM,
  normalizeVRM,
  relaxDefaultPose,
  resolveAssetURL,
  resolveModelURL,
} from "./vrm-loader.js";

const RUNTIME = {
  three: "../vendor/three.module.js",
  gltf: "../vendor/addons/loaders/GLTFLoader.js",
  vrm: "../vendor/three-vrm.module.js",
  animation: "../vendor/three-vrm-animation.module.js",
};

const TARGET_HEIGHT = 1.62;
const CAMERA_Z_WIDE = 3.35;
const CAMERA_Z_NARROW = 4.15;
const EXPRESSION_FADE_MS = 250;
const ENVIRONMENT_FADE_MS = 1000;

function clamp01(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return 0;
  return Math.min(1, Math.max(0, number));
}

function now() {
  if (typeof performance !== "undefined" && typeof performance.now === "function") {
    return performance.now();
  }
  return Date.now();
}

/** 浏览器是否具备跑舞台的条件（WebGL + 画布）。node 与假 DOM 里为 false。 */
export function stageSupported(win = globalThis) {
  if (!win?.document?.createElement) return false;
  if (typeof win.WebGLRenderingContext === "undefined"
    && typeof win.WebGL2RenderingContext === "undefined") {
    return false;
  }
  try {
    const canvas = win.document.createElement("canvas");
    if (typeof canvas.getContext !== "function") return false;
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

function avatarURLOf(character) {
  const raw =
    character?.avatar_url ||
    character?.avatarUrl ||
    character?.portrait_url ||
    character?.portrait ||
    "";
  return typeof raw === "string" ? raw.trim() : "";
}

function backgroundURL(url) {
  return `url("${String(url).replace(/["\\\n]/g, "")}")`;
}

function characterLabel(character) {
  return (
    character?.display_name ||
    character?.displayName ||
    character?.name ||
    "角色"
  );
}

/**
 * 创建舞台控制器。app 启动时创建一次，之后只调用方法。
 *
 * @param {object} options
 * @param {object} options.api Core API 客户端（characterModels / characterMotions /
 *   selectCharacterMotion / characterBehavior / worlds / worldEnvironment）
 * @param {Window} options.win 用于测试注入
 */
export function createStage({ api = null, win = globalThis, supported = null } = {}) {
  const document = win?.document ?? null;
  const isSupported = supported === null ? stageSupported(win) : Boolean(supported);

  let container = null;
  let statusElement = null;
  let root = null;
  let canvas = null;
  let fallbackEl = null;
  let renderer = null;
  let scene = null;
  let camera = null;
  let clock = null;
  let timer = null;
  let hemiLight = null;
  let keyLight = null;
  let ground = null;

  let THREE = null;
  let GLTFLoader = null;
  let VRMLoaderPlugin = null;
  let VRMUtils = null;
  let animationKit = null;
  let runtimeError = null;
  let runtimePromise = null;

  let raf = 0;
  let visible = false;
  let destroyed = false;
  let dirty = true;
  let resizeObserver = null;

  let character = null;
  let characterId = null;
  let lastShowAt = 0;
  let activeModel = null;
  let motionList = [];
  let behaviorName = null;
  let loaded = null;
  let loadToken = 0;
  let mixer = null;
  let player = null;
  let clips = new Map();
  let baseY = 0;
  let currentMotionName = "";
  let currentEmotion = "neutral";
  let expressionState = null;
  let appliedExpression = null;
  let lastStatus = "";
  let fallbackReason = "";
  let stageLoading = false;
  let serverSelectUnavailable = false;
  let idleTime = 0;

  let envProfile = null;
  let envTransition = null;
  let worldID = null;
  let envLoading = false;

  const lipSync = createLipSync({});
  let lipSyncWasActive = false;

  const reducedMotionQuery = typeof win?.matchMedia === "function"
    ? win.matchMedia("(prefers-reduced-motion: reduce)")
    : null;
  let reducedMotion = Boolean(reducedMotionQuery?.matches);

  function respectsReducedMotion() {
    return reducedMotion;
  }

  // ------------------------------------------------------------------ 状态

  function setStatus(text) {
    lastStatus = String(text ?? "");
    if (statusElement) statusElement.textContent = lastStatus;
  }

  function updateStatus() {
    if (!character) {
      setStatus("选择一个角色后显示舞台");
      return;
    }
    const name = characterLabel(character);
    if (fallbackReason) {
      setStatus(`${name} · ${fallbackReason}`);
      return;
    }
    if (stageLoading) {
      setStatus(`${name} · 正在准备舞台`);
      return;
    }
    const motion = currentMotionName || "待机";
    setStatus(`${name} · ${motion} · ${emotionLabel(currentEmotion)}`);
  }

  function markDirty() {
    dirty = true;
  }

  // ------------------------------------------------------------------ 降级

  function clearContainer(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function ensureFallbackElement() {
    if (fallbackEl) return fallbackEl;
    fallbackEl = document.createElement("div");
    fallbackEl.className = "stage-fallback";
    return fallbackEl;
  }

  function renderFallback(reason) {
    stageLoading = false;
    fallbackReason = String(reason ?? "");
    if (!document) return;
    const host = isSupported && root ? root : container;
    if (!host) return;
    const box = ensureFallbackElement();
    box.hidden = false;
    clearContainer(box);

    const url = avatarURLOf(character);
    if (url) {
      const portrait = document.createElement("div");
      portrait.className = "stage-portrait";
      portrait.style.backgroundImage = backgroundURL(url);
      box.appendChild(portrait);
    } else {
      const initial = document.createElement("div");
      initial.className = "stage-initial";
      initial.textContent = character ? String(characterLabel(character)).slice(0, 1) : "隙";
      box.appendChild(initial);
    }
    if (root && box.parentNode !== root) root.appendChild(box);
    else if (!root) {
      clearContainer(container);
      container?.appendChild(box);
    }
    updateStatus();
  }

  function hideFallback() {
    fallbackReason = "";
    if (fallbackEl) fallbackEl.hidden = true;
  }

  // ------------------------------------------------------------- 运行时

  async function loadRuntime() {
    if (renderer) return true;
    if (runtimeError) return false;
    if (runtimePromise) return runtimePromise;
    runtimePromise = (async () => {
      try {
        const [three, gltfModule, vrmModule, animationModule] = await Promise.all([
          import(RUNTIME.three),
          import(RUNTIME.gltf),
          import(RUNTIME.vrm),
          import(RUNTIME.animation),
        ]);
        THREE = three;
        GLTFLoader = gltfModule.GLTFLoader;
        VRMLoaderPlugin = vrmModule.VRMLoaderPlugin;
        VRMUtils = vrmModule.VRMUtils;
        animationKit = {
          VRMAnimationLoaderPlugin: animationModule.VRMAnimationLoaderPlugin,
          createVRMAnimationClip: animationModule.createVRMAnimationClip,
        };
        buildRuntime();
        return true;
      } catch (error) {
        runtimeError = error;
        console.warn("3D 运行时加载失败，舞台退化为立绘：", error);
        return false;
      }
    })();
    return runtimePromise;
  }

  function buildRuntime() {
    canvas = document.createElement("canvas");
    canvas.className = "stage-canvas";
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: "low-power",
    });
    renderer.setPixelRatio(Math.min(win?.devicePixelRatio || 1, 2));
    if (THREE.SRGBColorSpace) renderer.outputColorSpace = THREE.SRGBColorSpace;

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0x0f141a);
    scene.fog = new THREE.FogExp2(0x0f141a, 0.008);

    camera = new THREE.PerspectiveCamera(30, 1, 0.1, 60);
    camera.position.set(0, 1.35, CAMERA_Z_WIDE);
    camera.lookAt(0, 1.05, 0);

    hemiLight = new THREE.HemisphereLight(0xdfe8ff, 0x22242c, 0.8);
    keyLight = new THREE.DirectionalLight(0xffffff, 1.4);
    keyLight.position.set(2.2, 4.2, 3.4);
    scene.add(hemiLight, keyLight);

    ground = new THREE.Mesh(
      new THREE.CircleGeometry(1.5, 48),
      new THREE.MeshBasicMaterial({
        color: 0x000000,
        transparent: true,
        opacity: 0.12,
        depthWrite: false,
      }),
    );
    ground.rotation.x = -Math.PI / 2;
    ground.position.y = 0.002;
    scene.add(ground);

    // three r187 起 Clock 已废弃；有 Timer 就用 Timer，旧版本退回 Clock。
    if (THREE.Timer) timer = new THREE.Timer();
    else clock = new THREE.Clock();
    root = document.createElement("div");
    root.className = "stage-root";
    root.appendChild(canvas);
    root.appendChild(ensureFallbackElement());
    fallbackEl.hidden = true;
    if (envProfile) applyProfile(envProfile);
    observeResize();
    resize();
    syncLoop();
  }

  function observeResize() {
    if (!container || !renderer) return;
    if (typeof win.ResizeObserver === "function") {
      resizeObserver?.disconnect?.();
      resizeObserver = new win.ResizeObserver(() => resize());
      resizeObserver.observe(container);
    }
  }

  function resize() {
    if (!renderer || !container || !camera) return;
    const width = Math.max(1, Math.round(container.clientWidth || 320));
    const height = Math.max(1, Math.round(container.clientHeight || 320));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.position.z = camera.aspect < 0.95 ? CAMERA_Z_NARROW : CAMERA_Z_WIDE;
    camera.updateProjectionMatrix();
    markDirty();
  }

  // ------------------------------------------------------------------ 循环

  function frameDelta() {
    if (timer) {
      timer.update();
      return Math.min(timer.getDelta(), 0.1);
    }
    return clock ? Math.min(clock.getDelta(), 0.1) : 0.016;
  }

  function startLoop() {
    if (raf || destroyed || !renderer || !scene || !camera) return;
    raf = win.requestAnimationFrame(tick);
  }

  function stopLoop() {
    if (!raf) return;
    win.cancelAnimationFrame(raf);
    raf = 0;
  }

  function syncLoop() {
    if (visible && !destroyed && !document?.hidden) startLoop();
    else stopLoop();
  }

  function tick() {
    raf = 0;
    if (!visible || destroyed) return;
    if (document?.hidden) {
      stopLoop();
      return;
    }
    raf = win.requestAnimationFrame(tick);
    const delta = frameDelta();
    const stamp = now();
    step(delta, stamp);
    if (!respectsReducedMotion() || dirty) {
      renderer.render(scene, camera);
      dirty = false;
    }
  }

  function step(delta, stamp) {
    if (envTransition) {
      const progress = clamp01((stamp - envTransition.started) / ENVIRONMENT_FADE_MS);
      applyProfile(lerpProfile(envTransition.from, envTransition.to, progress));
      if (progress >= 1) envTransition = null;
      markDirty();
    }

    if (loaded?.vrm) {
      const expressionManager = loaded.vrm.expressionManager;
      if (expressionManager) {
        if (expressionState) {
          const progress = clamp01((stamp - expressionState.started) / EXPRESSION_FADE_MS);
          const eased = progress * progress * (3 - 2 * progress);
          try {
            if (expressionState.target) expressionManager.setValue(expressionState.target, eased);
            if (expressionState.previous && expressionState.previous !== expressionState.target) {
              expressionManager.setValue(expressionState.previous, 1 - eased);
            }
          } catch {
            /* 模型没有这个表情 */
          }
          if (progress >= 1) {
            if (expressionState.target) appliedExpression = expressionState.target;
            expressionState = null;
          }
          markDirty();
        }

        const weights = lipSync.update({ now: stamp });
        if (weights) {
          for (const [name, value] of Object.entries(weights)) {
            try {
              expressionManager.setValue(name, value);
            } catch {
              /* 没有这个元音表情 */
            }
          }
          lipSyncWasActive = true;
          markDirty();
        } else if (lipSyncWasActive) {
          lipSync.reset(expressionManager);
          lipSyncWasActive = false;
          markDirty();
        }
      }

      mixer?.update(delta);

      if (!respectsReducedMotion() && !player?.getCurrentKey()) {
        idleTime += delta;
        const breath = Math.sin(idleTime * 1.6);
        loaded.vrm.scene.position.y = baseY + breath * 0.004;
        camera.position.y = 1.35 + breath * 0.008;
        markDirty();
      }
    }

    loaded?.vrm?.update?.(delta);
  }

  // ------------------------------------------------------------------ 表情

  function setEmotion(emotion, { immediate = false } = {}) {
    const next = String(emotion ?? "").trim() || "neutral";
    currentEmotion = next;
    if (!loaded?.vrm?.expressionManager) {
      updateStatus();
      return;
    }
    const manager = loaded.vrm.expressionManager;
    const target = resolveExpression(next, {
      rigMeta: activeModel?.rig_meta,
      available: expressionNames(loaded.vrm),
    });

    if (immediate) {
      if (appliedExpression && appliedExpression !== target) {
        try {
          manager.setValue(appliedExpression, 0);
        } catch {
          /* 忽略 */
        }
      }
      if (target) {
        try {
          manager.setValue(target, 1);
        } catch {
          /* 忽略 */
        }
      }
      appliedExpression = target;
      expressionState = null;
    } else {
      expressionState = {
        target,
        previous: appliedExpression,
        started: now(),
      };
      if (!target) appliedExpression = null;
    }
    markDirty();
    updateStatus();
  }

  // ------------------------------------------------------------------ 动作

  async function fetchMotions() {
    if (!api?.characterMotions || !characterId) return [];
    try {
      const response = await api.characterMotions(characterId);
      const list = response?.data ?? response;
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  }

  async function fetchBehavior() {
    if (!api?.characterBehavior || !characterId) return null;
    try {
      const response = await api.characterBehavior(characterId);
      const list = response?.behavior ?? response?.data ?? response;
      if (!Array.isArray(list) || list.length === 0) return null;
      return list[0] ?? null;
    } catch {
      return null;
    }
  }

  /** 行为绑定里真正给动作库用的是 motion 名；name 是状态机名字（healthy 等）。 */
  function behaviorTag(behavior) {
    return behavior?.motion || behavior?.name || null;
  }

  async function chooseMotion({ emotion = null, tags = [], behavior = null } = {}) {
    const wanted = {
      emotion: emotion ?? currentEmotion,
      tags: Array.isArray(tags) ? tags : [],
      behavior,
    };
    if (api?.selectCharacterMotion && characterId && !serverSelectUnavailable) {
      try {
        const response = await api.selectCharacterMotion(characterId, {
          emotion: wanted.emotion,
          tags: wanted.tags,
          ...(wanted.behavior ? { behavior: wanted.behavior } : {}),
        });
        const record = response?.data ?? response?.motion ?? response;
        if (record && (record.animation_ref || record.id)) return record;
      } catch (error) {
        // 后端还没合并 select_motion 时退回本地规则，不重复打 404。
        if (String(error?.message ?? "").includes("404")) serverSelectUnavailable = true;
      }
    }
    return selectMotion(motionList, {
      emotion: wanted.emotion,
      tags: wanted.tags,
      behavior: wanted.behavior,
      fallback: "idle",
    });
  }

  async function loadClip(ref) {
    const url = resolveAssetURL(ref);
    if (!url) throw new Error("动作缺少可访问的文件地址");
    if (clips.has(url)) return clips.get(url);
    if (!GLTFLoader || !loaded?.vrm) throw new Error("3D 运行时没有就绪");

    let clip = null;
    if (/\.vrma(\?|$)/i.test(url)) {
      if (!animationKit?.VRMAnimationLoaderPlugin) throw new Error("缺少 VRMA 动画插件");
      const loader = new GLTFLoader();
      loader.register((parser) => new animationKit.VRMAnimationLoaderPlugin(parser));
      const gltf = await loader.loadAsync(url);
      const animation = gltf?.userData?.vrmAnimations?.[0];
      if (!animation) throw new Error("动作文件里没有 VRM 动画");
      clip = animationKit.createVRMAnimationClip(animation, loaded.vrm);
    } else {
      const loader = new GLTFLoader();
      const gltf = await loader.loadAsync(url);
      clip = gltf?.animations?.[0] ?? null;
      if (!clip) throw new Error("动作文件里没有动画");
    }
    clips.set(url, clip);
    return clip;
  }

  async function playRecord(record, { loop = null, token = loadToken, silent = false } = {}) {
    if (!record || !player) return false;
    const ref = motionURL(record);
    if (!ref) {
      if (!silent) setStatus(`${characterLabel(character)} · 动作「${record.name || record.id}」缺少动画文件`);
      return false;
    }
    try {
      const clip = await loadClip(ref);
      if (token !== loadToken || destroyed) return false;
      const looped = loop === null ? record.loop !== false && record.loop !== 0 : loop;
      player.play(ref, clip, { loop: looped });
      currentMotionName = record.name || record.id || "动作";
      markDirty();
      updateStatus();
      return true;
    } catch (error) {
      if (token === loadToken && !silent) {
        setStatus(`${characterLabel(character)} · 动作载入失败：${error?.message ?? "未知原因"}`);
      }
      return false;
    }
  }

  async function startIdle({ token = loadToken } = {}) {
    // prefers-reduced-motion：不播待机动作，status 只写「待机」。
    if (respectsReducedMotion()) {
      player?.stop(0.2);
      currentMotionName = "待机";
      markDirty();
      updateStatus();
      return;
    }
    const idle = selectMotion(motionList, {
      behavior: behaviorName,
      emotion: currentEmotion,
      fallback: "idle",
    });
    if (idle) {
      const played = await playRecord(idle, { token, loop: true, silent: true });
      if (played) return;
    }
    player?.stop(0.2);
    currentMotionName = "待机";
    markDirty();
    updateStatus();
  }

  /** 播放一个动作。动作选择优先走后端 select_motion，失败退回本地规则。 */
  async function playMotion({ emotion = null, tags = [], behavior = null } = {}) {
    if (!loaded) return false;
    const token = loadToken;
    const record = await chooseMotion({ emotion, tags, behavior: behavior ?? behaviorName });
    if (token !== loadToken) return false;
    if (!record) {
      setStatus(`${characterLabel(character)} · 没有匹配的动作`);
      return false;
    }
    return playRecord(record, { token });
  }

  /** 播放一个动作记录（动作库预览用）。loop 为 null 时按记录的 loop 字段。 */
  async function playMotionRecord(record, { loop = null } = {}) {
    if (!loaded) {
      setStatus("舞台上的模型还没准备好");
      return false;
    }
    return playRecord(record, { loop, token: loadToken });
  }

  /**
   * 状态机切换后重新读 active behavior，并按它的 motion 名切动作。
   * 事件里带的角色不是舞台上这个就直接跳过。
   */
  async function refreshBehavior({ characterId: nextId = null } = {}) {
    if (!characterId) return null;
    if (nextId && String(nextId) !== String(characterId)) return null;
    const behavior = await fetchBehavior();
    behaviorName = behaviorTag(behavior);
    if (!loaded || !behaviorName) return behavior;
    const token = loadToken;
    const record = await chooseMotion({ behavior: behaviorName });
    if (token !== loadToken || !record) return behavior;
    // 状态切换的动作不打断对话，失败也只留在 status 里。
    await playRecord(record, { token, silent: true });
    return behavior;
  }

  async function onActionFinished() {
    if (!player || !loaded) return;
    if (!player.getCurrentKey()) return;
    // 非循环动作放完回待机；循环动作不会触发 finished。
    if (!player.getCurrentLoop()) startIdle();
  }

  // ------------------------------------------------------------------ 环境

  function applyProfile(profile, { immediate = false } = {}) {
    if (!profile) return;
    envProfile = profile;
    if (!scene || !THREE) return;
    if (scene.background?.setRGB) {
      scene.background.setRGB(...profile.skyColor);
    } else {
      scene.background = new THREE.Color().setRGB(...profile.skyColor);
    }
    if (!scene.fog) {
      scene.fog = new THREE.FogExp2(0x000000, profile.fogDensity);
    }
    scene.fog.color.setRGB(...profile.fogColor);
    scene.fog.density = profile.fogDensity;
    if (hemiLight) {
      hemiLight.color?.setRGB?.(...profile.ambientColor);
      hemiLight.intensity = profile.ambientIntensity;
    }
    if (keyLight) {
      keyLight.color?.setRGB?.(...profile.keyColor);
      keyLight.intensity = profile.keyIntensity;
    }
    if (immediate) envTransition = null;
    markDirty();
  }

  /** 直接套一份环境记录，默认 1s 平滑过渡。 */
  function applyEnvironment(environment, { smooth = true } = {}) {
    const profile = environmentProfile(environment ?? {});
    if (!renderer || !envProfile || !smooth) {
      applyProfile(profile, { immediate: true });
      return profile;
    }
    envTransition = { from: { ...envProfile }, to: profile, started: now() };
    return profile;
  }

  /** WS world.environment.changed：能直接读出环境就套，否则按 world_id 重取。 */
  function applyEnvironmentEvent(data) {
    const candidate = data?.environment ?? data?.env ?? data?.state ?? data;
    const looksLikeEnvironment = candidate && typeof candidate === "object"
      && (candidate.time_of_day !== undefined
        || candidate.weather !== undefined
        || candidate.light_level !== undefined);
    if (looksLikeEnvironment) {
      applyEnvironment(candidate, { smooth: true });
      return;
    }
    const id = data?.world_id ?? data?.worldId ?? worldID;
    if (id) loadEnvironment(id);
  }

  async function loadEnvironment(worldId = null) {
    if (!api || envLoading) return;
    // 已经有环境时不再重复取；WS 事件带世界 id 会显式刷新。
    if (!worldId && envProfile) return;
    envLoading = true;
    try {
      let id = worldId ?? worldID;
      if (!id && api.worlds) {
        const response = await api.worlds();
        const list = response?.data ?? response;
        const worlds = Array.isArray(list) ? list : [];
        const active = worlds.find((item) => item?.is_active) ?? worlds[0] ?? null;
        id = active?.id ?? null;
      }
      if (!id || !api.worldEnvironment) return;
      worldID = id;
      const record = await api.worldEnvironment(id);
      const environment = record?.data ?? record;
      if (environment && typeof environment === "object") applyEnvironment(environment, { smooth: true });
    } catch {
      // 环境读不到就保持默认光照，舞台本身不受影响。
    } finally {
      envLoading = false;
    }
  }

  // ------------------------------------------------------------------ 角色

  function unloadCharacter() {
    loadToken += 1;
    clips = new Map();
    if (player) player.stop(0.1);
    player = null;
    if (mixer) {
      mixer.stopAllAction();
      mixer.uncacheRoot?.(loaded?.vrm?.scene ?? {});
      mixer = null;
    }
    if (loaded?.vrm && scene) disposeVRM(loaded.vrm, VRMUtils);
    loaded = null;
    expressionState = null;
    appliedExpression = null;
    currentMotionName = "";
  }

  function pickActiveModel(models) {
    const list = Array.isArray(models) ? models : [];
    return list.find((model) => model?.is_active === 1 || model?.is_active === true || model?.activated === true)
      ?? null;
  }

  /**
   * 显示一个角色：取 is_active 模型 → 加载 VRM → 归一化 → 默认表情与待机动作。
   * 任何一步失败都退化为立绘，并给出原因。
   */
  async function show(nextCharacter, { models = null, motions = null, force = false } = {}) {
    if (!nextCharacter?.id) {
      character = null;
      characterId = null;
      unloadCharacter();
      renderFallback("选择一个角色后显示舞台");
      return;
    }
    const sameCharacter = characterId === nextCharacter.id && loaded;
    character = nextCharacter;
    if (sameCharacter) {
      updateStatus();
      return;
    }
    // 同一个角色刚试过且没加载出来：短时间内不反复打接口；形象页传 force 可重试。
    if (!force && characterId === nextCharacter.id && Date.now() - lastShowAt < 15000) {
      updateStatus();
      return;
    }
    characterId = nextCharacter.id;
    lastShowAt = Date.now();
    unloadCharacter();
    fallbackReason = "";
    stageLoading = true;
    updateStatus();
    const token = loadToken;

    if (!isSupported) {
      renderFallback("这个浏览器不支持 WebGL，舞台显示为立绘");
      return;
    }
    if (!document) {
      stageLoading = false;
      return;
    }

    activeModel = pickActiveModel(models);
    motionList = Array.isArray(motions) ? motions : [];
    behaviorName = null;

    const ok = await loadRuntime();
    if (!ok || token !== loadToken) {
      renderFallback("3D 运行时没有加载成功，舞台显示为立绘");
      return;
    }
    if (root && root.parentNode !== container) container?.appendChild(root);
    hideFallback();
    resize();

    if (!activeModel && api?.characterModels) {
      try {
        const response = await api.characterModels(nextCharacter.id);
        if (token !== loadToken) return;
        activeModel = pickActiveModel(response?.data ?? response);
      } catch {
        activeModel = null;
      }
    }
    if (motionList.length === 0) {
      const fetched = await fetchMotions();
      if (token !== loadToken) return;
      motionList = fetched;
    }
    behaviorName = null;

    const url = resolveModelURL(activeModel);
    if (!url) {
      renderFallback(activeModel ? "模型还没有可访问的文件地址" : "还没有启用的 3D 模型");
      fetchBehavior().then((behavior) => {
        if (token === loadToken) behaviorName = behaviorTag(behavior);
      });
      return;
    }

    setStatus(`${characterLabel(character)} · 正在加载模型`);
    try {
      const { vrm } = await loadVRM({
        url,
        THREE,
        GLTFLoader,
        VRMLoaderPlugin,
        onProgress: (ratio) => {
          if (token !== loadToken || ratio === null) return;
          setStatus(`${characterLabel(character)} · 正在加载模型 ${Math.round(ratio * 100)}%`);
        },
      });
      if (token !== loadToken) {
        disposeVRM(vrm, VRMUtils);
        return;
      }
      const fitted = normalizeVRM(vrm, THREE, { targetHeight: TARGET_HEIGHT });
      // 没有待机动作时把 T-pose 的上臂放下，避免舞台上一动不动的展架姿势。
      if (!selectMotion(motionList, { fallback: "idle" })) relaxDefaultPose(vrm, THREE);
      baseY = vrm.scene.position.y;
      scene.add(vrm.scene);
      loaded = { vrm, fitted };
      mixer = new THREE.AnimationMixer(vrm.scene);
      mixer.addEventListener("finished", onActionFinished);
      player = createMotionPlayer(mixer, {
        fade: 0.25,
        LoopRepeat: THREE.LoopRepeat,
        LoopOnce: THREE.LoopOnce,
      });
      hideFallback();
      currentEmotion = nextCharacter.default_emotion ?? "neutral";
      setEmotion(currentEmotion, { immediate: true });
      const behavior = await fetchBehavior();
      if (token === loadToken) behaviorName = behaviorTag(behavior);
      await startIdle({ token });
      if (token !== loadToken) return;
      stageLoading = false;
      updateStatus();
    } catch (error) {
      if (token !== loadToken) return;
      loaded = null;
      player = null;
      mixer = null;
      renderFallback(`模型没有加载成功：${error?.message ?? "未知原因"}`);
    }
  }

  // ------------------------------------------------------------------ 挂载

  function mount(nextContainer, { statusElement: nextStatus = null } = {}) {
    if (!nextContainer) return false;
    container = nextContainer;
    if (nextStatus) statusElement = nextStatus;
    if (!isSupported) {
      renderFallback(runtimeError ? "3D 运行时没有加载成功，舞台显示为立绘" : "这个浏览器不支持 WebGL，舞台显示为立绘");
      return false;
    }
    if (!root) {
      // 运行时还没建：先占位，show() 里加载完会把根节点接上。
      if (!fallbackEl) ensureFallbackElement();
      if (fallbackEl.parentNode !== container) {
        clearContainer(container);
        container.appendChild(fallbackEl);
      }
    } else if (root.parentNode !== container) {
      container.appendChild(root);
    }
    observeResize();
    resize();
    syncLoop();
    updateStatus();
    return true;
  }

  function setVisible(value) {
    visible = Boolean(value);
    syncLoop();
  }

  function attachAudio(audio) {
    return lipSync.attach(audio);
  }

  function setLipSyncEnabled(value) {
    lipSync.setEnabled(value);
  }

  function dispose() {
    destroyed = true;
    stopLoop();
    resizeObserver?.disconnect?.();
    lipSync.dispose(loaded?.vrm?.expressionManager ?? null);
    unloadCharacter();
    scene?.traverse?.((node) => {
      node.geometry?.dispose?.();
      node.material?.dispose?.();
    });
    renderer?.dispose?.();
    root?.remove?.();
    fallbackEl?.remove?.();
    container = null;
    renderer = null;
    scene = null;
    camera = null;
    root = null;
    canvas = null;
    fallbackEl = null;
  }

  if (document && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopLoop();
      else syncLoop();
    });
  }
  if (reducedMotionQuery && typeof reducedMotionQuery.addEventListener === "function") {
    reducedMotionQuery.addEventListener("change", (event) => {
      reducedMotion = Boolean(event.matches);
      markDirty();
    });
  }
  if (typeof win?.addEventListener === "function") {
    win.addEventListener("resize", () => resize());
  }

  return {
    supported: isSupported,
    mount,
    setVisible,
    show,
    setEmotion,
    playMotion,
    playMotionRecord,
    refreshBehavior,
    startIdle: () => startIdle(),
    applyEnvironment,
    applyEnvironmentEvent,
    loadEnvironment,
    attachAudio,
    setLipSyncEnabled,
    resize,
    dispose,
    status: () => lastStatus,
    characterId: () => characterId,
    getRuntimeError: () => runtimeError,
  };
}
