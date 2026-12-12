// 英文译文表与 i18n 引擎的检查。
import test from "node:test";
import assert from "node:assert/strict";

import EN from "../assets/locale.en.js";
import { t, loadDictionary, getLanguage, setLanguage } from "../assets/i18n.js";

test("英文译文表不为空且没有替换字符", () => {
  const entries = Object.entries(EN);
  assert.ok(entries.length >= 300, `条目太少：${entries.length}`);
  for (const [key, value] of entries) {
    assert.ok(key.trim().length > 0, "键不能为空");
    assert.ok(typeof value === "string" && value.trim().length > 0, `译文缺失：${key}`);
    assert.ok(!value.includes("\uFFFD"), `译文里有替换字符：${key}`);
  }
});

test("译文和原文不一样，不能把中文原样抄回去", () => {
  // 少数词在英文里也是同一个词，语言名本身属于这种情况。
  const allowed = new Set(["简体中文", "English"]);
  for (const [key, value] of Object.entries(EN)) {
    if (allowed.has(key)) continue;
    assert.notEqual(value, key, `这条没有翻译：${key}`);
  }
});

test("t() 在英文模式下返回译文，中文模式下原样返回", () => {
  loadDictionary(EN);
  setLanguage("en");
  assert.equal(getLanguage(), "en");
  const [key, value] = Object.entries(EN)[0];
  assert.equal(t(key), value);
  setLanguage("zh-Hans");
  assert.equal(getLanguage(), "zh-Hans");
  assert.equal(t(key), key);
});

test("找不到的词条原样返回", () => {
  loadDictionary(EN);
  setLanguage("en");
  assert.equal(t("这句根本没有译文"), "这句根本没有译文");
});
