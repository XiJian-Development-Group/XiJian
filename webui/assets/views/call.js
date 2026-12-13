// 隙间 WebUI — 视频通话
//
// 全屏通话层：3D 卧室 / 角色模型、本地摄像头小窗、字幕、麦克风与文字
// 兜底输入。通话本身走 Core 的 /v1/xijian/voice-calls 状态机；没有 STT
// 或 TTS 后端时，文字输入仍然可用，不会因为缺后端把整个通话卡死。

import { api } from "../api.js";
import { el } from "../core/dom.js";
import { errorMessage } from "../core/errors.js";
import {
  mountCallScene,
  pickCallModel,
  resolveModelURL,
} from "../stage/call-stage.js";

let active = null;

function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function icon(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  const node = document.createElementNS("http://www.w3.org/2000/svg", "path");
  node.setAttribute("d", path);
  svg.append(node);
  return svg;
}

function readAsBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      resolve(result.includes(",") ? result.split(",")[1] : result);
    };
    reader.onerror = () => reject(reader.error || new Error("读取录音失败"));
    reader.readAsDataURL(blob);
  });
}

/**
 * 打开一通视频通话。character 必须是角色记录；callId 为空时新建。
 */
export async function openCall(character, ctx, { callId = null } = {}) {
  if (!character?.id) throw new Error("没有选择角色");
  if (active) return active;

  const overlay = el("div", { class: "call-screen", role: "dialog", "aria-modal": "true" });
  const stageBox = el("div", { class: "call-stage" });
  const statusNode = el("div", { class: "call-status", text: "连接中" });
  const timerNode = el("div", { class: "call-timer", text: "00:00" });
  const dialog = el("div", { class: "call-dialog", "aria-live": "polite" });
  const localBox = el("div", { class: "call-local" });
  const micButton = el("button", { type: "button", class: "call-control", title: "麦克风" }, icon("M10 3a2.5 2.5 0 0 1 2.5 2.5v4a2.5 2.5 0 0 1-5 0v-4A2.5 2.5 0 0 1 10 3zM5 9.2v.8a5 5 0 0 0 10 0v-.8M10 15v2.4"), el("span", { text: "说话" }));
  const hangupButton = el("button", { type: "button", class: "call-control call-hangup", title: "挂断" }, icon("M4 7.5c3.6-3 8.4-3 12 0l-1.6 2.2-2.4-.6-.3 2.2c-1.2.2-2.2.2-3.4 0l-.3-2.2-2.4.6z"), el("span", { text: "挂断" }));
  const textForm = el(
    "form",
    { class: "call-text" },
    el("input", {
      class: "call-text-input",
      type: "text",
      placeholder: "听不清时，打字也能说",
      "aria-label": "通话文字输入",
      autocomplete: "off",
    }),
    el("button", { type: "submit", class: "call-text-send", text: "发送" }),
  );

  overlay.append(
    stageBox,
    el(
      "div",
      { class: "call-top" },
      el(
        "div",
        { class: "call-top-name" },
        el("span", { class: "call-kicker", text: "视频通话" }),
        el("strong", { text: ctx.characterName(character) }),
        statusNode,
      ),
      timerNode,
    ),
    localBox,
    dialog,
    el("div", { class: "call-controls" }, micButton, hangupButton),
    textForm,
  );
  document.body.append(overlay);

  let scene = null;
  let stream = null;
  let recorder = null;
  let timer = null;
  let poll = null;
  let stopped = false;
  let speaking = false;
  let startedAt = Date.now();
  let currentCallId = callId;
  const seenEvents = new Set();

  const setStatus = (text) => {
    statusNode.textContent = text;
  };

  const addLine = (role, text) => {
    if (!text) return;
    const line = el("div", { class: `call-line ${role}` }, el("span", { class: "call-line-name", text: role === "user" ? "我" : ctx.characterName(character) }), el("span", { text }));
    dialog.append(line);
    dialog.scrollTop = dialog.scrollHeight;
    speaking = role === "assistant";
    scene?.setSpeaking(speaking);
    window.setTimeout(() => {
      if (role === "assistant") {
        speaking = false;
        scene?.setSpeaking(false);
      }
    }, Math.min(12000, 1600 + String(text).length * 110));
  };

  const playAudio = (base64) => {
    if (!base64) return;
    try {
      const audio = new Audio(`data:audio/wav;base64,${base64}`);
      audio.play().catch(() => {});
    } catch {
      /* 播放失败不打断通话 */
    }
  };

  const processEvents = async () => {
    if (!currentCallId || stopped) return;
    try {
      const payload = await api.voiceCalls.events(currentCallId, 100);
      for (const event of payload?.events ?? []) {
        if (!event?.id || seenEvents.has(event.id)) continue;
        seenEvents.add(event.id);
        if (event.kind !== "speech") continue;
        const data = event.payload && typeof event.payload === "object" ? event.payload : event;
        if (data.role === "assistant") {
          if (data.error) {
            setStatus(`语音回复不可用：${data.error}`);
            continue;
          }
          if (data.text) addLine("assistant", data.text);
          if (data.audio_base64) playAudio(data.audio_base64);
        } else if (data.role === "user") {
          if (data.text) addLine("user", data.text);
          if (data.error) setStatus(`语音识别不可用：${data.error}`);
        }
      }
    } catch (error) {
      if (!stopped) setStatus(`通话事件读取失败：${errorMessage(error)}`);
    }
  };

  const submitText = async (text) => {
    if (!currentCallId || stopped || !text.trim()) return;
    setStatus("正在回复");
    try {
      const result = await api.voiceCalls.speech(currentCallId, {
        text: text.trim(),
        synchronous: true,
      });
      if (result?.ok === false) {
        setStatus(`语音识别不可用：${result.error || "后端没有 STT"}`);
      }
      await processEvents();
      setStatus("已接通");
    } catch (error) {
      setStatus(`发送失败：${errorMessage(error)}`);
      throw error;
    }
  };

  const stopMic = () => {
    if (!recorder) return;
    const activeRecorder = recorder;
    recorder = null;
    try {
      if (activeRecorder.state !== "inactive") activeRecorder.stop();
    } catch {
      /* 已停止 */
    }
    micButton.classList.remove("is-live");
    scene?.setListening(false);
    if (!stopped) setStatus("已接通");
  };

  const startMic = async () => {
    if (!currentCallId || stopped) return;
    try {
      const audioStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/mp4")
          ? "audio/mp4"
          : "";
      recorder = mimeType ? new MediaRecorder(audioStream, { mimeType }) : new MediaRecorder(audioStream);
      const chunks = [];
      recorder.addEventListener("dataavailable", (event) => {
        if (event.data?.size) chunks.push(event.data);
      });
      recorder.addEventListener("stop", async () => {
        audioStream.getTracks().forEach((track) => track.stop());
        if (chunks.length === 0 || !currentCallId || stopped) return;
        try {
          const audio = await readAsBase64(new Blob(chunks, { type: recorder?.mimeType || mimeType || "audio/webm" }));
          setStatus("正在识别");
          const result = await api.voiceCalls.speech(currentCallId, { audio_base64: audio });
          if (result?.ok === false) {
            setStatus(`语音识别不可用：${result.error || "后端没有 STT"}，可以打字`);
          }
          await processEvents();
          if (!stopped) setStatus("已接通");
        } catch (error) {
          setStatus(`发送语音失败：${errorMessage(error)}，可以打字`);
        }
      });
      recorder.start();
      micButton.classList.add("is-live");
      scene?.setListening(true);
      setStatus("正在听");
    } catch (error) {
      setStatus(`麦克风不可用：${errorMessage(error)}，可以打字`);
    }
  };

  micButton.addEventListener("click", () => {
    if (recorder) stopMic();
    else startMic();
  });
  hangupButton.addEventListener("click", async () => {
    if (currentCallId && !stopped) {
      try {
        await api.voiceCalls.end(currentCallId);
      } catch {
        /* 已结束就忽略 */
      }
    }
    close();
  });
  textForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = textForm.querySelector("input");
    const text = input?.value ?? "";
    if (!text.trim()) return;
    input.value = "";
    addLine("user", text.trim());
    try {
      await submitText(text);
    } catch {
      addLine("assistant", "这条没有发出去，再试一次。");
    }
  });

  const close = () => {
    if (stopped) return;
    stopped = true;
    if (timer) window.clearInterval(timer);
    if (poll) window.clearInterval(poll);
    stopMic();
    stream?.getTracks().forEach((track) => track.stop());
    try {
      recorder?.stop();
    } catch {
      /* 已停止 */
    }
    scene?.dispose();
    overlay.remove();
    active = null;
  };

  // 接通
  try {
    if (!currentCallId) {
      const record = await api.voiceCalls.create(character.id);
      currentCallId = record.id;
    }
    await api.voiceCalls.accept(currentCallId);
    startedAt = Date.now();
    setStatus("已接通");
  } catch (error) {
    setStatus(`接通失败：${errorMessage(error)}`);
    addLine("assistant", "这次没有接通。检查 Core 是否在运行，再试一次。");
    window.setTimeout(close, 4000);
    return null;
  }

  // 本地摄像头：没有摄像头也不影响通话，只是小窗显示头像。
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    const video = el("video", { class: "call-local-video", autoplay: true, playsinline: true, muted: true });
    video.srcObject = stream;
    localBox.append(video);
  } catch {
    localBox.append(el("div", { class: "call-local-placeholder", text: "摄像头未开启" }));
  }

  try {
    let modelUrl = "";
    try {
      const models = await api.characterModels(character.id);
      const activeModel = pickCallModel(models?.data ?? models);
      modelUrl = resolveModelURL(activeModel);
    } catch {
      modelUrl = "";
    }
    scene = await mountCallScene(stageBox, { character, modelUrl });
  } catch (error) {
    stageBox.append(el("div", { class: "call-stage-fallback", text: `3D 房间没有加载成功：${errorMessage(error)}` }));
  }

  timer = window.setInterval(() => {
    timerNode.textContent = formatDuration((Date.now() - startedAt) / 1000);
  }, 500);
  poll = window.setInterval(processEvents, 1500);
  processEvents();

  active = { close, id: currentCallId, characterId: character.id };
  return active;
}

export function closeCall() {
  active?.close();
}

export function isCallOpen() {
  return Boolean(active);
}
