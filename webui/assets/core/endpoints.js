// 隙间 WebUI — api.js 未覆盖的端点
//
// api.js 是 Core 客户端的公开面，改动它会影响所有调用方；这里把 v2 新增视图
// 需要、但 api.js 还没有包装的端点集中起来，用同一个 request 走认证与错误处理。
// 路径全部来自 Core 的路由表，写死在这里是刻意的：改路由时只有这一处要跟着改。

import { request } from "../api.js";

const enc = (value) => encodeURIComponent(String(value));
const json = (body) => JSON.stringify(body ?? {});

export const endpoints = {
  // 角色：形象 / 动作 / 声音
  characterModels: (id) => request(`/v1/xijian/characters/${enc(id)}/models`),
  characterMotions: (id) => request(`/v1/xijian/characters/${enc(id)}/motions`),
  characterVoices: (id) => request(`/v1/xijian/characters/${enc(id)}/voices`),
  activateCharacterModel: (id, modelID) =>
    request(`/v1/xijian/characters/${enc(id)}/models/${enc(modelID)}/activate`, {
      method: "POST",
      body: "{}",
    }),

  // 角色状态：数值 / 配置 / 变更日志
  characterState: (id) => request(`/v1/xijian/characters/${enc(id)}/state`),
  characterStateConfig: (id) => request(`/v1/xijian/characters/${enc(id)}/state/config`),
  characterStateLog: (id) => request(`/v1/xijian/characters/${enc(id)}/state/log`),

  // 世界详情：记录 / 算力 / NPC / 事件汇总 / 导演
  world: (id) => request(`/v1/xijian/worlds/${enc(id)}`),
  worldCompute: (id) => request(`/v1/xijian/worlds/${enc(id)}/compute`),
  worldNpcs: (id) => request(`/v1/xijian/worlds/${enc(id)}/npcs`),
  worldEventsSummary: (id) => request(`/v1/xijian/worlds/${enc(id)}/events/summary`),
  worldEventCategories: (id) => request(`/v1/xijian/worlds/${enc(id)}/event-categories`),
  worldDirector: (id) => request(`/v1/xijian/worlds/${enc(id)}/director`),
  runWorldDirector: (id) =>
    request(`/v1/xijian/worlds/${enc(id)}/director/run`, { method: "POST" }),

  // 记忆：搜索 / 新建 / 修改 / 配置 / 整合 / 遗忘
  memorySearch: (body) => request("/v1/xijian/memory/search", { method: "POST", body: json(body) }),
  memoryCreate: (body) => request("/v1/xijian/memory/entries", { method: "POST", body: json(body) }),
  memoryUpdate: (id, body) =>
    request(`/v1/xijian/memory/entries/${enc(id)}`, { method: "PATCH", body: json(body) }),
  memoryConfig: (characterID) => request(`/v1/xijian/memory/config/${enc(characterID)}`),
  memoryConsolidate: (body) => request("/v1/xijian/memory/consolidate", { method: "POST", body: json(body) }),
  memoryForget: (body) => request("/v1/xijian/memory/forget", { method: "POST", body: json(body) }),
};

export default endpoints;
