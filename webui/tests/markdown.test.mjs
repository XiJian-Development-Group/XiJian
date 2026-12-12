// 消息 Markdown 渲染的回归测试。跑法：node --test webui/tests
import assert from "node:assert/strict";
import test from "node:test";

import { renderMarkdown } from "../assets/markdown.js";

test("headings and lists become real elements", () => {
  const html = renderMarkdown("## 标题\n- 一\n- 二\n\n1. 甲\n2. 乙");
  assert.match(html, /<h2>标题<\/h2>/);
  assert.match(html, /<ul><li>一<\/li><li>二<\/li><\/ul>/);
  assert.match(html, /<ol><li>甲<\/li><li>乙<\/li><\/ol>/);
});

test("table renders header and rows", () => {
  const html = renderMarkdown("| 能力 | 说明 |\n| --- | --- |\n| 看图 | 可以 |");
  assert.match(html, /<table><thead><tr><th>能力<\/th><th>说明<\/th><\/tr><\/thead>/);
  assert.match(html, /<tbody><tr><td>看图<\/td><td>可以<\/td><\/tr><\/tbody>/);
});

test("inline styles and links", () => {
  const html = renderMarkdown("**粗** *斜* `code` ~~删~~ [站](https://example.com)");
  assert.match(html, /<strong>粗<\/strong>/);
  assert.match(html, /<em>斜<\/em>/);
  assert.match(html, /<code>code<\/code>/);
  assert.match(html, /<del>删<\/del>/);
  assert.match(html, /<a href="https:\/\/example.com" target="_blank" rel="noopener noreferrer">站<\/a>/);
});

test("javascript links are not turned into anchors", () => {
  const html = renderMarkdown("[点我](javascript:alert(1))");
  assert.doesNotMatch(html, /<a /);
  assert.match(html, /点我/);
});

test("raw html is escaped", () => {
  const html = renderMarkdown("<img src=x onerror=alert(1)>");
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&lt;img/);
});

test("fenced code keeps content literal", () => {
  const html = renderMarkdown("```js\nconst a = 1;\n```");
  assert.match(html, /<pre><code class="language-js">const a = 1;<\/code><\/pre>/);
});

test("blockquote and hr", () => {
  const html = renderMarkdown("> 引用\n\n---\n");
  assert.match(html, /<blockquote><p>引用<\/p><\/blockquote>/);
  assert.match(html, /<hr>/);
});
