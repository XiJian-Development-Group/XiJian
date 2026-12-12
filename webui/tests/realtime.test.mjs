// 实时事件表：分派规则 + 契约守卫（设计 §2.8 的事件必须都注册）。
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

import { EVENT_TYPES, createDispatcher } from "../assets/realtime.js";

const APP_SOURCE = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");

test("注册过的类型交给对应处理函数，并带上 data", () => {
  const seen = [];
  const dispatch = createDispatcher({
    "auth.ok": (data, envelope) => seen.push({ data, type: envelope.type }),
  });
  assert.equal(dispatch({ type: "auth.ok", data: { ok: true } }), true);
  assert.deepEqual(seen, [{ data: { ok: true }, type: "auth.ok" }]);
});

test("通配键匹配前缀，精确键优先", () => {
  const seen = [];
  const dispatch = createDispatcher({
    "desktop_pet.*": (data, envelope) => seen.push(`wild:${envelope.type}`),
    "overload.triggered": () => seen.push("exact"),
  });
  dispatch({ type: "desktop_pet.event", data: {} });
  dispatch({ type: "desktop_pet.pending", data: {} });
  dispatch({ type: "overload.triggered", data: {} });
  assert.deepEqual(seen, ["wild:desktop_pet.event", "wild:desktop_pet.pending", "exact"]);
});

test("没注册的类型记一条 debug 后丢弃，不抛错", () => {
  const logs = [];
  const dispatch = createDispatcher({ "auth.ok": () => {} }, { debug: (message) => logs.push(message) });
  assert.equal(dispatch({ type: "world.unknown_thing", data: {} }), false);
  assert.equal(logs.length, 1);
  assert.match(logs[0], /world\.unknown_thing/);
  assert.equal(dispatch({}), false, "没有 type 的事件直接丢");
});

test("处理函数抛异常不会冒到连接层", () => {
  const dispatch = createDispatcher({
    "auth.ok": () => {
      throw new Error("boom");
    },
  });
  assert.equal(dispatch({ type: "auth.ok", data: {} }), true);
});

test("设计 §2.8 列出的类型都在 app.js 的事件表里", () => {
  // connectRealtime 自己消费 auth.failed，不进分派表。
  const required = EVENT_TYPES.filter(
    (type) => type !== "auth.failed" && type !== "wallpaper.event",
  );
  for (const type of required) {
    assert.match(
      APP_SOURCE,
      new RegExp(`"${type.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"\\s*:`),
      `app.js 的事件表缺少 ${type}`,
    );
  }
  assert.match(APP_SOURCE, /const handlers = \{/);
  assert.match(APP_SOURCE, /createDispatcher\(handlers/);
});

test("app.js 用 router 收地址，视图切换不再靠 section.hidden 手写", () => {
  assert.match(APP_SOURCE, /parseRoute\(location\.hash\)/);
  assert.match(APP_SOURCE, /createRouter\(\{ onChange: applyRoute \}\)/);
});

// ---------------------------------------------------------------- 契约守卫

const ASSET_DIR = new URL("../assets/", import.meta.url);

function readAsset(relative) {
  return readFileSync(new URL(relative, ASSET_DIR), "utf8");
}

test("视图之间不互相 import", () => {
  const dir = new URL("views/", ASSET_DIR);
  for (const name of readdirSync(dir)) {
    if (!name.endsWith(".js")) continue;
    const source = readFileSync(new URL(name, dir), "utf8");
    assert.doesNotMatch(source, /from\s+"\.\.\/views\//, `${name} 引用了别的视图`);
  }
});

test("除 Markdown 渲染外不写 innerHTML", () => {
  const dir = new URL("views/", ASSET_DIR);
  for (const name of readdirSync(dir)) {
    if (!name.endsWith(".js")) continue;
    const source = readFileSync(new URL(name, dir), "utf8");
    const assignments = source
      .split("\n")
      .filter((line) => line.includes("innerHTML") && !line.trim().startsWith("//"));
    if (assignments.length === 0) continue;
    assert.equal(name, "chat.js", `${name} 不许写 innerHTML`);
    for (const line of assignments) {
      // chat.js 只允许把 renderMarkdown 的结果写进 DOM。
      assert.match(line, /renderMarkdown/, `chat.js 里这行不是渲染 Markdown：${line.trim()}`);
    }
  }
  // 外壳自己也不拼 HTML。
  assert.doesNotMatch(APP_SOURCE, /innerHTML/);
});

test("前端保持无构建步骤：只 import 相对路径、node: 内置模块与 assets 里的 .js", () => {
  const dirs = ["", "views/", "core/", "components/"];
  const skip = new Set(["locale.en.js"]); // 英文译文表是数据文件，只有 default export
  for (const dir of dirs) {
    for (const name of readdirSync(new URL(dir, ASSET_DIR))) {
      if (!name.endsWith(".js") || skip.has(name)) continue;
      const source = readFileSync(new URL(`${dir}${name}`, ASSET_DIR), "utf8");
      const specifiers = [...source.matchAll(/from\s+"([^"]+)"/g)].map((match) => match[1]);
      for (const specifier of specifiers) {
        assert.match(
          specifier,
          /^(\.\/|\.\.\/|node:)/,
          `${dir}${name} 用了裸模块名 ${specifier}，浏览器解析不了`,
        );
        assert.doesNotMatch(specifier, /\.mjs$/, `${dir}${name} 引用了 .mjs，静态服务器 MIME 会拒`);
      }
    }
  }
});

test("locale.en.js 仍是默认导出，i18n 入口没被拆掉", () => {
  assert.match(readAsset("locale.en.js"), /export default \{/);
  assert.match(readAsset("i18n.js"), /export function initLanguage/);
});
