// 对话视图：空态 / 一条 / 多条（含未同步标记）、流式气泡、错误行。
import assert from "node:assert/strict";
import test from "node:test";

import { createStore } from "../assets/core/store.js";
import * as chat from "../assets/views/chat.js";
import { makeCtx, makeView, child, resetBody, setupDOM } from "./helpers/harness.mjs";

const env = setupDOM();
const document = env.document;

function shell() {
  const section = makeView(document, { tag: "section", id: "view-chat" });
  child(section, { id: "thread" });
  const empty = child(section, { id: "emptyChat" });
  empty.hidden = true;
  child(section, { id: "starterGrid" });
  child(section, { tag: "textarea", id: "input" });
  return section;
}

function conversationStore(messages, characterID = "char_1") {
  const store = createStore({
    characters: [{ id: "char_1", display_name: "林晚" }],
    conversations: [{ id: "c1", characterID, title: "新对话", messages, updatedAt: 1 }],
    activeConversationID: "c1",
    currentCharacterID: characterID,
  });
  return store;
}

test("空态：没有会话时显示空态与三条开场提示", () => {
  resetBody();
  const section = shell();
  const store = createStore({ characters: [], conversations: [], activeConversationID: null });
  const { ctx } = makeCtx(store);
  chat.render(section, ctx);

  assert.equal(section.querySelector("#emptyChat").hidden, false);
  assert.equal(section.querySelector("#thread").hidden, true);
  const starters = section.querySelectorAll("#starterGrid .starter");
  assert.equal(starters.length, 3);
  assert.match(starters[0].textContent, /介绍一下自己/);
});

test("一条：用户消息渲染在消息流里，空态收起", () => {
  resetBody();
  const section = shell();
  const store = conversationStore([{ role: "user", content: "你好" }]);
  const { ctx } = makeCtx(store);
  chat.render(section, ctx);

  const thread = section.querySelector("#thread");
  assert.equal(section.querySelector("#emptyChat").hidden, true);
  assert.equal(thread.hidden, false);
  assert.equal(thread.children.length, 1);
  assert.equal(thread.children[0].className, "message user");
  assert.equal(thread.children[0].querySelector(".avatar").textContent, "我");
  assert.match(thread.children[0].querySelector(".bubble-text").innerHTML, /你好/);
});

test("多条：助手消息带头像首字，未同步的挂标记", () => {
  resetBody();
  const section = shell();
  const store = conversationStore([
    { role: "user", content: "第一条" },
    { role: "assistant", content: "第二条" },
    { role: "assistant", content: "第三条", unsynced: true },
  ]);
  const { ctx } = makeCtx(store);
  chat.render(section, ctx);

  const thread = section.querySelector("#thread");
  assert.equal(thread.children.length, 3);
  assert.equal(thread.children[1].className, "message assistant");
  assert.equal(thread.children[1].querySelector(".avatar").textContent, "林");
  assert.equal(thread.children[2].querySelector(".bubble").textContent.includes("未同步"), true);
  assert.equal(thread.children[1].querySelector(".bubble").textContent.includes("未同步"), false);
});

test("流式气泡：追加、更新内容、结束后去掉光标", () => {
  resetBody();
  const section = shell();
  const store = conversationStore([{ role: "user", content: "在吗" }]);
  const { ctx } = makeCtx(store);
  chat.render(section, ctx);

  const bubble = chat.appendStreamingBubble(section, { id: "char_1", display_name: "林晚" }, ctx);
  assert.equal(bubble.body.classList.contains("typing"), true);
  bubble.setText("正在想");
  assert.match(bubble.body.innerHTML, /正在想/);
  bubble.finish();
  assert.equal(bubble.body.classList.contains("typing"), false);
  bubble.remove();
  assert.equal(section.querySelector("#thread").children.length, 1);
});

test("错误行写进消息流并撑开被隐藏的 thread", () => {
  resetBody();
  const section = shell();
  section.querySelector("#thread").hidden = true;
  const store = createStore({ characters: [], conversations: [], activeConversationID: null });
  const { ctx } = makeCtx(store);
  chat.showThreadError(section, "连不上 Core");
  const thread = section.querySelector("#thread");
  assert.equal(thread.hidden, false);
  assert.equal(thread.querySelector(".message-error").textContent, "连不上 Core");
});

test("输入框自动增高与发送按钮状态跟着流式开关走", () => {
  resetBody();
  const section = shell();
  child(section, { tag: "button", id: "sendButton" });
  child(section, { tag: "button", id: "stopButton" });
  const input = section.querySelector("#input");
  input.value = "写点什么";

  chat.autoGrowInput(section);
  chat.setComposerState(section, { streaming: false, hasText: true });
  assert.equal(section.querySelector("#sendButton").disabled, false);
  assert.equal(section.querySelector("#stopButton").hidden, true);

  chat.setComposerState(section, { streaming: true, hasText: true });
  assert.equal(section.querySelector("#sendButton").disabled, true);
  assert.equal(section.querySelector("#stopButton").hidden, false);
});

test("开场提示按当前角色换成带名字的句子，点一下填进输入框", () => {
  resetBody();
  const section = shell();
  const store = conversationStore([]);
  const { ctx } = makeCtx(store);
  chat.render(section, ctx);

  const starters = section.querySelectorAll("#starterGrid .starter");
  assert.match(starters[0].textContent, /林晚，在吗/);
  starters[0].click();
  assert.match(section.querySelector("#input").value, /林晚/);
});
