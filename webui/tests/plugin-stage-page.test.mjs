// 桌面插件舞台页的外部契约：opaque origin 下不能有 cookie / localStorage，
// 必须走一次性票据换只读 token，并且只通过 postMessage 接收字幕。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const stage = readFileSync(new URL("../assets/plugin-stage.js", import.meta.url), "utf8");
const html = readFileSync(new URL("../stage.html", import.meta.url), "utf8");

test("舞台页用票据换 token，并把 token 放在 Authorization 里", () => {
  assert.match(stage, /stage-ticket\/exchange/);
  assert.match(stage, /Authorization = `Bearer \$\{token\}`/);
  assert.match(stage, /Content-Type.*application\/json/s);
});

test("舞台页连 WS 用 xijian.v1 与 bearer 子协议", () => {
  assert.match(stage, /new WebSocket\(/);
  assert.match(stage, /xijian\.v1/);
  assert.match(stage, /bearer-\$\{token\}/);
});

test("舞台页不读 localStorage，也不内嵌主 token", () => {
  assert.doesNotMatch(stage, /localStorage/);
  assert.doesNotMatch(stage, /XIJIAN_CORE_TOKEN/);
});

test("字幕只接受来自 parent 的 postMessage", () => {
  assert.match(stage, /event\.source !== window\.parent/);
  assert.match(stage, /xijian:say/);
  assert.match(stage, /xijian:stage-ready/);
  assert.match(stage, /setCaption/);
});

test("世界环境变化事件会合并已有环境而不是整份覆盖", () => {
  assert.match(stage, /world\.environment\.changed/);
  assert.match(stage, /\.\.\.\(environment \|\| \{\}\), \.\.\.patch/);
});

test("舞台外壳只引本地资源，不依赖外部 CDN", () => {
  assert.match(html, /\/assets\/plugin-stage\.css/);
  assert.match(html, /\/assets\/plugin-stage\.js/);
  assert.doesNotMatch(html, /https?:\/\//);
});
