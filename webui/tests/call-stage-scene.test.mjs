// 3D 通话房间的静态守护：WebGL 场景在 node 里跑不了，但那些会直接毁掉画面
// 的结构性错误（悬空物件、半透明面片叠层、把父级坐标改掉）可以用源码断言拦住。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(new URL("../assets/stage/call-stage.js", import.meta.url), "utf8");

test("通话房间使用环境贴图与颗粒 bump，而不是纯色塑料表面", () => {
  assert.match(source, /PMREMGenerator/);
  assert.match(source, /environmentTexture\(THREE\)/);
  assert.match(source, /scene\.environment = envRT\.texture/);
  assert.match(source, /grainBumpTexture\(THREE/);
  assert.match(source, /contactShadow\(THREE/);
});

test("没有模型时不显示空站台，房间就是默认画面", () => {
  assert.match(source, /pedestal\.visible = false;/);
});

test("绿植的坐标写在父级 group 上，花盆只设置自己的局部位置", () => {
  assert.match(source, /plant\.position\.set\(3\.86, 0, -2\.82\)/);
  assert.match(source, /const plantPot = new THREE\.Mesh/);
  assert.match(source, /plantPot\.position\.set\(0, 0\.21, 0\)/);
  assert.doesNotMatch(source, /plant\.add\([\s\S]*?\)\.position\.set/);
});

test("删掉了会露出硬边的半透明窗口光柱与玻璃叠层", () => {
  assert.doesNotMatch(source, /windowLightShaft/);
  assert.doesNotMatch(source, /glassSheen/);
});

test("新增的桌面细节与软阴影都在场景里", () => {
  for (const marker of [
    "deskLamp",
    "notebook",
    "mugHandle",
    "chairBaseMat",
    "throwBlanket",
    "duvetGeometry",
    "pendantLight",
    "laptopScreenTexture",
    "setEnvironment",
  ]) {
    assert.match(source, new RegExp(marker), `缺少 ${marker}`);
  }
});

test("世界环境联动是柔和明暗与雾距，不是硬切曝光", () => {
  assert.match(source, /environmentProfile/);
  assert.match(source, /envLightTarget/);
  assert.match(source, /envFogFarTarget/);
  assert.match(source, /scene\.fog\.far = envFogFar/);
});
