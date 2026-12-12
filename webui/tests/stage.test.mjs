// 3D 舞台的纯逻辑：表情映射、环境插值、动作选择、口型权重、模型地址解析。
// 真 WebGL / VRM 加载需要浏览器与模型文件，node 里跑不了，单独留一条 skip。
import assert from "node:assert/strict";
import test from "node:test";

import {
  expressionMapOf,
  resolveExpression,
} from "../assets/stage/expression.js";
import {
  environmentProfile,
  lerpProfile,
  minutesOfDay,
  timeSegment,
} from "../assets/stage/env.js";
import { createMotionPlayer, DEFAULT_FADE_SECONDS, selectMotion } from "../assets/stage/motion.js";
import { rmsLevel, spectralCentroid, visemeWeights } from "../assets/stage/lip-sync.js";
import { isVRM1, resolveAssetURL, resolveModelURL } from "../assets/stage/vrm-loader.js";

// ---------------------------------------------------------------- expression

test("表情映射：rig_meta.expression_map 优先于同名直连", () => {
  const rigMeta = { expression_map: { happy: "joy", angry: "anger" } };
  const available = ["joy", "happy", "anger", "neutral"];
  assert.equal(resolveExpression("happy", { rigMeta, available }), "joy");
  assert.equal(resolveExpression("angry", { rigMeta, available }), "anger");
});

test("表情映射：缺项时按同名直连，大小写不敏感", () => {
  const available = ["Happy", "neutral"];
  assert.equal(resolveExpression("happy", { rigMeta: {}, available }), "Happy");
});

test("表情映射：映射目标不在模型表情里时静默跳过", () => {
  const rigMeta = { expression_map: { sad: "sorrow" } };
  const available = ["happy", "sad"];
  assert.equal(resolveExpression("sad", { rigMeta, available }), null);
});

test("表情映射：映射与同名都没有就返回 null", () => {
  assert.equal(resolveExpression("excited", { rigMeta: {}, available: ["happy"] }), null);
  assert.equal(resolveExpression("", { rigMeta: {}, available: ["happy"] }), null);
});

test("表情映射：rig_meta 是 JSON 字符串时照常解析", () => {
  const rigMeta = JSON.stringify({ expression_map: { shy: "blush" } });
  assert.equal(resolveExpression("shy", { rigMeta, available: ["blush"] }), "blush");
  assert.deepEqual(expressionMapOf(rigMeta), { shy: "blush" });
});

test("表情映射：没有模型信息时只接受 VRM 标准名", () => {
  for (const emotion of ["neutral", "happy", "sad", "angry"]) {
    assert.equal(resolveExpression(emotion, {}), emotion);
  }
  // shy / excited / tired 不是 VRM 标准表情，没有模型映射时跳过。
  assert.equal(resolveExpression("shy", {}), null);
  assert.equal(resolveExpression("excited", {}), null);
});

// ----------------------------------------------------------------------- env

test("时间分段：四段边界与跨零点的夜段", () => {
  assert.equal(timeSegment(5 * 60 + 30).name, "dawn");
  assert.equal(timeSegment(12 * 60).name, "day");
  assert.equal(timeSegment(18 * 60).name, "dusk");
  assert.equal(timeSegment(23 * 60).name, "night");
  assert.equal(timeSegment(2 * 60).name, "night");
  const dusk = timeSegment(18 * 60 + 30);
  assert.ok(dusk.progress > 0.4 && dusk.progress < 0.6);
});

test("时间解析：分钟数与 HH:MM 都认", () => {
  assert.equal(minutesOfDay(18 * 60 + 30), 1110);
  assert.equal(minutesOfDay("18:30"), 1110);
  assert.equal(minutesOfDay("06:05:00"), 365);
  assert.equal(minutesOfDay(-60), 23 * 60);
});

test("环境 profile：颜色落在 0..1，雨天的雾比晴天浓", () => {
  const day = environmentProfile({ time_of_day: 12 * 60, weather: "sunny", light_level: 0.6 });
  const rain = environmentProfile({ time_of_day: 12 * 60, weather: "rain", light_level: 0.6 });
  for (const color of [day.skyColor, day.keyColor, day.ambientColor, day.fogColor]) {
    assert.equal(color.length, 3);
    for (const channel of color) assert.ok(channel >= 0 && channel <= 1);
  }
  assert.ok(rain.fogDensity > day.fogDensity);
});

test("环境 profile：light_level 缩放灯光强度", () => {
  const bright = environmentProfile({ time_of_day: 12 * 60, light_level: 1 });
  const dark = environmentProfile({ time_of_day: 12 * 60, light_level: 0 });
  assert.ok(bright.keyIntensity > dark.keyIntensity);
  assert.ok(bright.ambientIntensity > dark.ambientIntensity);
});

test("环境插值：t=0 取起点，t=1 取终点，t=0.5 落在中间", () => {
  const night = environmentProfile({ time_of_day: 23 * 60, weather: "clear", light_level: 0.2 });
  const day = environmentProfile({ time_of_day: 12 * 60, weather: "sunny", light_level: 0.9 });
  assert.deepEqual(lerpProfile(night, day, 0).skyColor, night.skyColor);
  assert.deepEqual(lerpProfile(night, day, 1).skyColor, day.skyColor);
  const middle = lerpProfile(night, day, 0.5);
  for (let index = 0; index < 3; index += 1) {
    const low = Math.min(night.skyColor[index], day.skyColor[index]);
    const high = Math.max(night.skyColor[index], day.skyColor[index]);
    assert.ok(middle.skyColor[index] >= low && middle.skyColor[index] <= high);
  }
  // 越界的 t 被夹住，不会插出界外颜色。
  assert.deepEqual(lerpProfile(night, day, 2).skyColor, day.skyColor);
});

// -------------------------------------------------------------------- motion

const MOTIONS = [
  { id: "m_idle", name: "idle", tags: ["idle"], priority: 0, loop: true },
  { id: "m_wave", name: "wave", trigger_tags: ["greeting"], priority: 2, loop: false },
  { id: "m_bow", name: "bow", trigger_tags: ["greeting"], priority: 2, loop: true },
  { id: "m_sad", name: "sorrow", trigger_tags: ["sad"], priority: 5, loop: true },
];

test("动作选择：trigger_tags 命中，按 priority 降序", () => {
  const picked = selectMotion(MOTIONS, { tags: ["greeting"] });
  assert.equal(picked.id, "m_bow");
});

test("动作选择：同优先级 loop 优先", () => {
  const picked = selectMotion(MOTIONS, { tags: ["greeting", "sad"] });
  assert.equal(picked.id, "m_sad");
  const without = selectMotion(MOTIONS.filter((item) => item.id !== "m_sad"), { tags: ["greeting"] });
  assert.equal(without.id, "m_bow");
  assert.equal(without.loop, true);
});

test("动作选择：情绪也当匹配标签", () => {
  assert.equal(selectMotion(MOTIONS, { emotion: "sad" }).id, "m_sad");
});

test("动作选择：没有匹配时兜底 idle", () => {
  assert.equal(selectMotion(MOTIONS, { tags: ["unknown"] }).id, "m_idle");
  assert.equal(selectMotion([], { tags: ["unknown"] }), null);
});

test("动作选择：behavior 名参与匹配", () => {
  const motions = [
    { id: "idle", name: "idle", tags: ["idle"] },
    { id: "walk", name: "walk", trigger_tags: ["wander"] },
  ];
  assert.equal(selectMotion(motions, { behavior: "wander" }).id, "walk");
});

// 假 mixer：只记录 play / setLoop / crossFadeTo / fadeIn / fadeOut 的调用。
function fakeMixer() {
  const actions = [];
  const mixer = {
    clipAction(clip) {
      let action = actions.find((item) => item.clip === clip);
      if (!action) {
        action = {
          clip,
          loop: null,
          repetitions: null,
          clampWhenFinished: false,
          resets: 0,
          played: 0,
          crossFaded: [],
          fadedIn: [],
          fadedOut: [],
          running: true,
          reset() {
            this.resets += 1;
            this.running = true;
          },
          setLoop(mode, repetitions) {
            this.loop = mode;
            this.repetitions = repetitions;
          },
          setEffectiveTimeScale(value) {
            this.timeScale = value;
          },
          setEffectiveWeight(value) {
            this.weight = value;
          },
          play() {
            this.played += 1;
          },
          crossFadeTo(next, duration, warp) {
            this.crossFaded.push({ next, duration, warp });
          },
          fadeIn(duration) {
            this.fadedIn.push(duration);
          },
          fadeOut(duration) {
            this.fadedOut.push(duration);
          },
          isRunning() {
            return this.running;
          },
        };
        actions.push(action);
      }
      return action;
    },
  };
  return { mixer, actions };
}

test("动作播放：首次淡入、切换 crossFade 0.25s、循环标记跟着动作走", () => {
  const { mixer, actions } = fakeMixer();
  const player = createMotionPlayer(mixer, { fade: 0.25, LoopRepeat: 2201, LoopOnce: 2200 });
  const idleClip = { name: "idle" };
  const waveClip = { name: "wave" };

  player.play("idle", idleClip, { loop: true });
  assert.equal(actions[0].loop, 2201);
  assert.deepEqual(actions[0].fadedIn, [DEFAULT_FADE_SECONDS]);
  assert.equal(player.getCurrentLoop(), true);

  player.play("wave", waveClip, { loop: false });
  assert.equal(actions[1].loop, 2200);
  assert.equal(actions[1].repetitions, 1);
  assert.equal(actions[1].clampWhenFinished, true);
  assert.deepEqual(actions[0].crossFaded.map((item) => item.duration), [0.25]);
  assert.equal(actions[0].crossFaded[0].next, actions[1]);
  // 非循环动作播完由舞台回待机，判断依据是这里。
  assert.equal(player.getCurrentLoop(), false);

  // 同一个动作还在跑：不重建 action。
  player.play("wave", waveClip, { loop: false });
  assert.equal(actions[1].resets, 1);

  player.stop(0.2);
  assert.deepEqual(actions[1].fadedOut, [0.2]);
  assert.equal(player.getCurrentKey(), null);
});

// ------------------------------------------------------------------ lip-sync

test("口型：静音 RMS 为 0，满幅方波接近 1", () => {
  assert.equal(rmsLevel(new Uint8Array([128, 128, 128, 128])), 0);
  const loud = rmsLevel(new Uint8Array([0, 255, 0, 255]));
  assert.ok(loud > 0.9 && loud <= 1);
});

test("口型：静音时五个权重全是 0", () => {
  const weights = visemeWeights({ level: 0, centroid: 0.4 });
  assert.deepEqual(Object.values(weights), [0, 0, 0, 0, 0]);
});

test("口型：频谱重心低偏 ou，高偏 ih", () => {
  const low = visemeWeights({ level: 0.8, centroid: 0.12 });
  const high = visemeWeights({ level: 0.8, centroid: 0.78 });
  assert.ok(low.ou > low.ih);
  assert.ok(high.ih > high.ou);
  for (const value of Object.values(low)) assert.ok(value >= 0 && value <= 1);
});

test("口型：频谱重心给出 0..1 的相对值", () => {
  assert.equal(spectralCentroid(new Uint8Array([0, 0, 0, 0])), 0.35);
  const low = spectralCentroid(new Uint8Array([255, 0, 0, 0]));
  const high = spectralCentroid(new Uint8Array([0, 0, 0, 255]));
  assert.ok(low < high);
});

// ----------------------------------------------------------------- 模型地址

test("模型地址：优先 model_url，file_id 兜底，全空返回空串", () => {
  assert.equal(resolveModelURL({ model_url: "https://example.com/a.vrm" }), "https://example.com/a.vrm");
  assert.equal(resolveModelURL({ file_path: "/files/a.vrm" }), "/files/a.vrm");
  assert.equal(resolveModelURL({ file_id: "f 1" }), "/v1/files/f%201/content");
  // 有 file_id 时优先走文件接口，服务器本地路径浏览器访问不到。
  assert.equal(
    resolveModelURL({ file_id: "fil_1", file_path: "/models/a.vrm" }),
    "/v1/files/fil_1/content",
  );
  assert.equal(resolveModelURL({ file_path: "C:\\models\\a.vrm" }), "");
  assert.equal(resolveModelURL(null), "");
});

test("动作地址：完整 URL 原样，裸文件名与文件 id 走文件内容接口", () => {
  assert.equal(resolveAssetURL("/assets/motions/wave.vrma"), "/assets/motions/wave.vrma");
  assert.equal(resolveAssetURL("wave.vrma"), "/v1/files/wave.vrma/content");
  assert.equal(resolveAssetURL("fil_abc123"), "/v1/files/fil_abc123/content");
  assert.equal(resolveAssetURL("C:\\motions\\wave.vrma"), "");
});

test("VRM 版本：metaVersion 1 才算 1.0", () => {
  assert.equal(isVRM1({ meta: { metaVersion: "1" } }), true);
  assert.equal(isVRM1({ meta: { specVersion: "1.0" } }), true);
  assert.equal(isVRM1({ meta: { metaVersion: "0" } }), false);
  assert.equal(isVRM1(null), false);
});

// ------------------------------------------------------- 浏览器专属路径说明

test("WebGL / VRM 加载：node 里没有真实渲染环境", { skip: "需要浏览器 WebGL 上下文与真实 .vrm 文件，由手工冒烟覆盖" }, () => {
  assert.fail("node 环境无法执行 WebGL 渲染，这条用例只用于标记覆盖缺口");
});
