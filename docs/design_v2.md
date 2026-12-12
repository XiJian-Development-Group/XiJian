# 隙间（XiJian）v2 详细架构设计

本文是 v2 的详细架构设计，承接 `docs/architecture-v2.md`（外壳层：Core / Agent / WebUI / 打包 / 鉴权 / 签名 / 安装器）。本文只讲外壳里面的四个重点子系统：**WebUI、世界模拟、记忆系统、角色系统**。

所有关于现状的断言都来自本仓库的实际代码，路径与行号在「现状」小节给出。凡是本文提出但仓库里还不存在的，一律标 **[新增]**，并写清落在哪个文件、什么形状。规格来源是 `docs/Dev. Function List功能清单v2.md`（下称「功能清单」），本文引用其章节号。

阅读顺序建议：先读 §0 全局约定，再按 §2 WebUI → §5 角色 → §3 记忆 → §4 世界 的顺序读，因为角色是记忆与世界共同的锚点。

---

## 0. 全局约定

### 0.1 分层

仓库现有的分层是清楚的，四层，不要再发明第五层：

| 层 | 位置 | 职责 | 不许做 |
|---|---|---|---|
| 路由 | `core/xijian_api/routes/*.py` | 解析请求、鉴权后调存根、组装响应；薄 | 不写业务规则，不直接碰 `state` |
| 存根（业务） | `core/xijian_api/stubs/*.py` | 全部业务规则与状态读写；进程内单例 | 不依赖 Flask 请求上下文（除显式 `current_app` 取配置） |
| 状态容器 | `core/xijian_api/stubs/state.py` + `core/xijian_api/store.py` | `DictDB` 桶，SQLite 写透缓存 | 不加业务判断 |
| AI 后端 | `core/xijian_api/ai/backends/{mock,mlx,gguf,openai}/*` | 模型加载与推理 | 不知道角色 / 记忆 / 世界的存在 |

### 0.2 存储事实

- 统一存储根 `CORE_ROOT` = `~/Library/Application Support/XiJian/Core`，由 `core/config.toml` 的 `[storage].base_dir` 决定，`store.py:60` 定义默认值。
- 全部业务状态都在一个 SQLite 文件 `CORE_ROOT/xijian.db`，`WAL` 模式，文件权限 600（`store.py:183-196`）。
- 每个桶一张表 `store_<bucket>(key TEXT PRIMARY KEY, value TEXT, created_at, updated_at)`，值是 JSON（`store.py:249-255`）。
- **关键语义**：读返回的是缓存里的同一个 dict 对象，原地修改后再显式 `__setitem__` 才落盘。存根里大量 `record["field"] = x` 的写法依赖这一点（`store.py:19-36`）。
- 进程重启后 `DictDB.__init__` 全量预热到内存（`store.py:238`），所以「全量读」很便宜，「复杂查询」不存在——没有二级索引、没有 JOIN、没有向量索引。**这是 v2 最大的技术债，也是 §3.5 的主要工作量。**

### 0.3 ID 与时间

- ID 生成器集中在 `core/xijian_api/utils/ids.py`，每个资源一个 `gen_*_id()`，格式 `前缀_<12 hex>`。
- 时间戳统一走 `core/xijian_api/utils/time.py` 的 `now_ts()`（epoch 秒）。

### 0.4 后台线程

现有 7 个后台调度线程，全部是同一个模式：`threading.Thread(daemon=True)` + `threading.Event` 停止标志 + 环境变量开关 + 模块级 `_LOCK` + `start_*()` / `stop_*()` / `*_status()` 三件套。

| 模块 | 开关 | 间隔覆盖 | 默认 |
|---|---|---|---|
| `character_state` | `XIJIAN_STATE_TICK` | `XIJIAN_STATE_TICK_SECONDS` | 60s |
| `events` | `XIJIAN_EVENT_SCHEDULER` | `XIJIAN_EVENT_SCHEDULER_SECONDS` | 60s |
| `npcs` | `XIJIAN_NPC_TICK` | `XIJIAN_NPC_TICK_SECONDS` | 60s |
| `world_director` | `XIJIAN_WORLD_DIRECTOR` | `XIJIAN_WORLD_DIRECTOR_SECONDS` | 300s |
| `character_initiated_actions` | `XIJIAN_INITIATED_TICK` | `XIJIAN_INITIATED_TICK_SECONDS` | 60s |
| `manual_backups` | `XIJIAN_BACKUP_SCHEDULER` | — | 每日 |
| `snapshots` | — | — | 每小时 |

`core/tests/conftest.py:44-71` 在收集期把除备份外的调度器全部置 `0`。新调度器必须遵守同一套开关约定，否则测试会挂。

### 0.5 实时推送

`core/xijian_api/routes/ws_routes.py` 的 `publish_event(event_type, data)` 广播 `{type, data, ts}` 信封。浏览器不能带 `Authorization` 头，所以 `POST /v1/xijian/ws-ticket` 用会话 cookie 换 60 秒票据，票据放进 WebSocket 子协议 `bearer-<ticket>`（`webui/assets/realtime.js`）。

现有事件类型（全部来自实际调用点）：
- `character.state.changed`（`character_state.py:824`）
- `character.initiated_action` / `character.initiated_response`（`character_initiated_actions.py:119`）
- `call.state_changed` / `call.event`（`voice_calls.py:163`）
- `world.event.fired`（`events.py:499`）
- `desktop_pet.*` / `wallpaper.event`（`desktop_pets.py:121`、`mcp/tools/desktop.py:121`）
- `overload.*`（`overload.py:968`）

---

## 1. 总体架构

```
┌─────────────────────────────────────────────────────────────────┐
│ 浏览器                                                          │
│  webui/  index.html + assets/{app,views,api,realtime,i18n}.js    │
│  · 视图层：chat / characters / worlds / memory / inbox /        │
│            packs / desktop / settings                           │
│  · [新增] stage/ — three.js + @pixiv/three-vrm 角色舞台          │
└───────────────┬─────────────────────────────────┬───────────────┘
                │ HTTP + SSE (cookie 会话)         │ WS /v1/ws (ticket)
┌───────────────▼─────────────────────────────────▼───────────────┐
│ Core  (Flask, 127.0.0.1:18500)                                  │
│  routes/  ──  auth.py  middleware.py  errors.py  pagination.py   │
│  stubs/   ──  业务全部在这里                                     │
│    characters · character_state · speech_style                  │
│    memory · memory_config · embedding · citations               │
│    worlds · world_environment · world_director · events · npcs  │
│    pois · travel_modes · scene_interactions · economy · wallets │
│    plot_runtime · voice_calls · character_initiated_actions     │
│    desktop_pets · safety · overload · packs · snapshots         │
│  state.py + store.py  ──  DictDB 桶 → SQLite                    │
│  ai/backends/{mock,mlx,gguf,openai}                             │
└───────────────┬─────────────────────────────────────────────────┘
                │ HTTP 127.0.0.1 (Bearer)
┌───────────────▼─────────────────────────────────────────────────┐
│ Agent (Swift, LSUIElement)  通知 / 菜单栏 / 屏幕读取 / 输入注入   │
└─────────────────────────────────────────────────────────────────┘
```

数据流一句话：用户在 WebUI 说一句话 → `POST /v1/chat/completions` → `stubs/chat.complete()` 注入角色上下文 + 记忆块 → 后端生成 → 引用审查 → 输出安全扫描 → 语感后处理 → 回写对话记忆 → SSE 流回浏览器。

---

## 2. WebUI

### 2.1 现状

- 无构建步骤，原生 ES Module。入口 `webui/index.html:325` 加载 `/assets/app.js`。
- 八个视图：`chat` / `worlds` / `memory` / `inbox` / `packs` / `characters` / `desktop` / `settings`，切换逻辑在 `webui/assets/app.js:148-185` 的 `setView()`，靠 `section.hidden` 显隐。
- `app.js` 2000 行单文件，顶部一个模块级 `state` 对象（`app.js:31-53`）；`views.js` 880 行导出 `el()` / `clear()` / `toast()` / `openForm()` / `confirmSheet()` 等原语与四个视图渲染函数。
- 样式 `webui/assets/app.css` 1040 行，CSS 变量做深浅色（`app.css:5-53`），系统字体，Apple 风格。
- 国际化：中文是源文案，英文在 `webui/assets/locale.en.js`（483 行），`i18n.js` 渲染后扫 DOM 替换，`SKIP_SELECTORS` 排除用户内容（`i18n.js:11-22`）。
- 测试用 `node:test`，两个文件：`webui/tests/i18n.test.mjs`、`webui/tests/markdown.test.mjs`。

### 2.2 已确认的缺口

这些不是猜测，是从代码里读出来的：

1. **对话只存 localStorage。** `app.js:28-29` 定义 `xijian.web.conversations` / `xijian.web.activeConversation`，`saveConversations()` 只写 localStorage，保留最近 60 条（`app.js:70`）。`api.js:98-107` 明明有 `createSession` / `appendMessage`，**但 app.js 里一次都没调用**。后果：换浏览器、清站点数据、Core 重装，对话全没了；多设备更不可能。

2. **没有角色 3D 舞台。** `index.html` 的八个视图里没有任何 canvas。`webui/assets/` 下没有 three.js，没有 VRM 加载器。macOS 端 `macapp/Sources/Views/CharacterAssetsSection.swift:354` 明确写着「VRM / GLB 需要用外部工具转成 USDZ 后再导入，应用内只渲染 USDZ / SCN 与图片」，`:367` 的 `previewURL` 只认 `usdz/scn/dae`。功能清单 §C2.8 已经定了 three.js + `@pixiv/three-vrm`（MIT），WebUI 侧完全没落地。

3. **角色详情只编辑三个字段。** `views.js:794-880` 的 `renderCharacterDetail` 只写 `display_name` / `persona_doc` / `default_emotion`。人设以外的东西——语言风格、对话风格参考、语感规则、3D 模型、动作、声音、记忆配置、状态配置——在 WebUI 里一个都碰不到。

4. **世界视图只读环境。** `views.js:224-296` 列出世界，`openWorldState` 弹一个六格只读面板（天气 / 时刻 / 光照 / NPC 数 / 当前 / 更新）。POI 树、交通方式、场景互动、事件库、剧情运行时、经济、NPC 列表、导演历史，在 WebUI 里全部没有入口。

5. **记忆视图缺关键能力。** `views.js:364-452` 能列、能搜、能编辑、能删。没有：按长期/短期筛选、归档条目查看、衰减曲线、记忆配置（`/v1/xijian/memory/config/<id>` 路由存在但没被调用）、整合（consolidate）、遗忘、引用审查结果。

6. **会话与角色的绑定只在浏览器。** `conversation.characterID` 存在 localStorage 里，Core 的 `sessions` 记录没有 `character_id` 字段（`stubs/sessions.py:19-27`）。所以服务端不知道「这个会话属于哪个角色」，也无法据此做记忆回写归属。

7. **WS 事件只处理两种。** `app.js:1846-1877` 只认 `auth.ok`、`character.initiated_action`、`character.state.changed`。`world.event.fired`、`call.*`、`desktop_pet.*`、`overload.*` 收到就丢弃。

### 2.3 目标架构

WebUI 保持「无构建步骤」这条硬约束（`docs/architecture-v2.md:38`），所以第三方库走 vendored ES Module，不引打包器。

```
webui/
├── index.html                 外壳（保留）
├── help.html
├── assets/
│   ├── app.js                 引导 + 全局 state + 事件绑定（拆分后只留这些）
│   ├── api.js                 HTTP 客户端（扩充）
│   ├── realtime.js            WS 客户端（保留，扩事件分派）
│   ├── i18n.js / locale.en.js
│   ├── markdown.js
│   ├── app.css
│   ├── core/                  [新增] 与业务无关的基础设施
│   │   ├── store.js           响应式 state 容器（订阅 / 派生 / 批量）
│   │   ├── dom.js             el / clear 等原语（从 views.js 提上来）
│   │   ├── router.js          hash 路由（视图 + 子页 + 参数）
│   │   ├── format.js          时间 / 数值 / 货币格式化
│   │   └── errors.js          统一错误呈现
│   ├── views/                 [新增] 每视图一个文件，导出 render(root, ctx)
│   │   ├── chat.js  characters.js  character-detail.js  worlds.js
│   │   ├── world-detail.js  memory.js  inbox.js  packs.js  desktop.js
│   │   └── settings.js
│   ├── components/            [新增] 跨视图复用
│   │   ├── stat-ring.js       角色状态环
│   │   ├── poi-tree.js        POI 三级树
│   │   ├── memory-card.js     记忆卡片（含衰减条）
│   │   ├── motion-picker.js   动作选择
│   │   └── sheet.js           浮层（dialog 封装）
│   ├── stage/                 [新增] 3D 舞台
│   │   ├── stage.js           场景 / 相机 / 灯光 / 渲染循环
│   │   ├── vrm-loader.js      VRM 加载 + 校验 + 归一化
│   │   ├── motion.js          动作播放 / 混合 / 淡入淡出
│   │   ├── expression.js      表情（BlendShape / expression 预设）
│   │   ├── lip-sync.js        口型同步（音频 RMS → viseme）
│   │   └── env.js             世界环境 → 灯光 / 天空 / 雾
│   └── vendor/                [新增] 固定版本，附 LICENSE
│       ├── three.module.js
│       └── three-vrm.module.js
└── tests/                     node:test，逐文件
```

### 2.4 3D 舞台设计（重点）

这是 WebUI 最大的新增块。功能清单 §C2.8 已定技术栈：three.js + `@pixiv/three-vrm`，模型格式 VRM 1.0，彻底移除 Live2D。照此执行。

**舞台与视图的关系。** 舞台是一个常驻的 `<canvas>`，挂在 `main` 区域底层，只有 `chat` 与 `characters` 视图可见，其余视图隐藏（`display:none` 暂停渲染循环）。它不是某视图的子元素，避免切视图时重建 WebGL 上下文。

**生命周期与资源。**
- `Stage` 单例持有 `THREE.WebGLRenderer`、`Scene`、`PerspectiveCamera`、`Clock`。
- `loadCharacter(characterId)`：`GET /v1/xijian/characters/<id>/models` 取列表 → 选 `is_active=1` 的 → 加载 VRM → 归一化（朝向、身高缩放到统一画布高度、脚底对齐原点）。
- 卸载：`dispose()` 释放 geometry / material / texture，VRM 的 `VRMHumanoid` 与 `VRMExpressionManager` 一并解绑。切换角色必须先卸载再加载，避免显存泄漏。
- 渲染循环：`requestAnimationFrame` 驱动；页面 `document.hidden` 时暂停；`prefers-reduced-motion: reduce` 时关闭待机动作与镜头呼吸，只在状态变化时渲染一帧。

**动作驱动。** 动作来源三处，优先级从高到低：
1. 聊天回复里的动作标签（见 §5.4）：`[新增]` 约定 `xijian.stage` 块携带 `motion` / `expression` 指令。
2. 角色状态行为绑定：`character_state.get_active_behavior()` 已经返回 `[{name, motion, trigger}]`（`character_state.py:1037`），舞台据此在状态切换时播放对应动作。
3. 待机动作：模型自带 idle 或动作库里的 `idle`。

动作播放用 three.js `AnimationMixer`，切换走 `crossFadeTo`，默认淡入 0.25s。动作文件来自 `character_motions.animation_ref`，需要是 three.js 可加载的格式（`.vrma` / `.glb` / `.fbx`）。**当前 `create_motion` 只存 `animation_ref` 字符串，没有任何格式校验**（`characters.py:478-493`），这是要补的。

**表情驱动。** `character_models.rig_meta` 存 BlendShape 名表与参数映射（功能清单 §A3.1）。`expression.js` 负责把业务情绪名（`neutral` / `happy` / `sad` / `angry` / `shy` / `excited` / `tired`，见 `views.js:811-819`）映射到 VRM 1.0 的标准 expression 名（`happy` / `angry` / `sad` / `relaxed` / `surprised` / `aa` / `ih` / `ou` / `ee` / `oh` / `blink` / `blinkLeft` / `blinkRight` / `lookUp` / `lookDown` / `lookLeft` / `lookRight` / `neutral`）。映射表存 `rig_meta.expression_map`，缺项时按同名直连，同名也没有则静默跳过。

**口型同步。** `lip-sync.js` 读 TTS 音频流，按帧算 RMS 映射到 `aa` / `ih` / `ou` / `ee` / `oh` 的权重。需要 `AudioContext` + `AnalyserNode`。仅在 A6 通话与语音播放时启用。

**世界环境联动。** `stage/env.js` 读 `GET /v1/xijian/worlds/<id>/state` 的 `environment`：`light_level` → 环境光强度与色温，`time_of_day` → 天空色（晨 / 昼 / 暮 / 夜四段插值），`weather` → 雾密度与粒子（`rain` / `snow`）。WS 收到 `world.environment.changed` 时平滑过渡 1s。

**降级。** 没有 WebGL、没有可用模型、加载失败，一律退化为立绘（`sprite` kind）或文字头像，不报错阻断对话。`character_avatar()`（`app.js:125-133`）已经会读 `avatar_url` / `portrait_url`，沿用。

**性能预算。** 目标：桌面 60fps，角色对话时常驻。模型文件 < 50MB（功能清单 §C2.8 AC-3），推荐 < 20MB。贴图 4K 支持，换装切换 < 200ms（AC-2）。渲染循环在 `document.hidden` 与舞台不可见时不跑。

### 2.5 会话上云（服务端持久化）

把对话从 localStorage 搬到 Core，是 v2 必须做的一件事，否则「记忆系统」里的对话记忆与用户看到的会话对不上。

**数据模型 [新增]**（扩 `stubs/sessions.py`，不改表结构，只加字段；DictDB 是 JSON 值，加字段零成本）：

```
session = {
  "id": "sess_<12hex>",
  "object": "session",
  "title": str,
  "character_id": str | None,     # [新增] 会话归属的角色
  "world_id": str | None,         # [新增] 会话所在世界
  "messages": [                   # 现有形状保留
    {"id": "msg_<12hex>", "object": "session.message",
     "session_id": str, "role": str, "content": str,
     "created_at": int,
     # [新增] 助手消息的附加信息
     "xijian": {"recall": {...}, "audit": {...}, "stage": {...}}}
  ],
  "created_at": int,
  "updated_at": int,
}
```

**路由 [新增]**（`routes/xijian_sessions.py`）：
- `GET /v1/xijian/sessions?character_id=&limit=&order=` — 列表（现有路由只支持创建 / 追加 / 读消息 / 删除，没有列表）
- `GET /v1/xijian/sessions/<id>` — 单个会话（含消息）
- `PATCH /v1/xijian/sessions/<id>` — 改标题 / 换角色
- `POST /v1/xijian/sessions/<id>/messages` — 现有，扩 `xijian` 字段透传
- `DELETE /v1/xijian/sessions/<id>/messages/<mid>` — 删单条
- `GET /v1/xijian/sessions/<id>/export` — 导出 Markdown（备份 / 分享）

**迁移策略。** 首次加载时，`app.js` 读 localStorage 里的旧会话，若服务端会话列表为空且本地有数据，调 `POST /v1/xijian/sessions/import` 一次性导入，导入成功后把 localStorage 的 key 改名为 `xijian.web.conversations.migrated`，保留一个版本再删。导入失败不删本地数据，下次再试。

**消息写入时机。** 助手消息在流式结束后写一次，不要每个 delta 写一次。写失败时在 UI 上标一个「未同步」小圆点，下次进入会话时重试。

### 2.6 视图与交互

**对话视图。** 三栏变两栏：左侧导航保留，主区左是消息流、右是舞台（宽屏）或舞台在上方（窄屏）。舞台可折叠，折叠后消息流占满。顶栏显示角色名 + 状态环（饥饿 / 饮水 / 健康 / 心情四个小弧）+ 当前世界名 + 模型选择。

**角色视图。** 列表卡片显示头像、名字、当前世界、状态环摘要。详情页改成六个标签页：

| 标签 | 内容 | 依赖接口 |
|---|---|---|
| 人设 | 显示名、简介 `description`、人设文档 `persona_doc`（Markdown 编辑器）、语言风格 `language_style`、默认情绪 | `GET/PATCH /v1/xijian/characters/<id>` |
| 说话方式 | `speech_style` 五个字段 + 对话风格参考样例（§5.3） | 同上 + `[新增] /dialogue-samples` |
| 形象 | 3D 模型列表（kind / 版本 / 激活 / 贴图 / rig_meta 摘要）、舞台实时预览、动作库、表情映射检查 | `.../models`、`.../motions` |
| 声音 | 声音列表（引擎 / 样本 / 默认）、试听 | `.../voices` + `/v1/audio/speech` |
| 记忆 | 该角色的记忆条目 + 记忆配置 | `/v1/xijian/memory/*` |
| 状态 | 四项数值 + 衰减率 / 阈值 / 行为绑定 + 变更日志 | `.../state`、`.../state/config`、`.../state/log` |

**世界视图。** 列表 + 详情页五个标签页：概览（环境 + 算力 + NPC 计数）、地点（POI 三级树 + 交通方式 + 场景互动）、角色（NPC 列表 + 档位 + 算力）、事件（事件库 + 已触发实例 + 分类开关）、剧情（剧情运行时列表 + 节点进度）。导演历史放在概览页底部。

**记忆视图。** 加筛选（角色 / 长期 / 短期 / 归档 / 来源）、批量操作（归档 / 删除 / 提升为长期）、单条详情（衰减分、访问次数、来源引用、嵌入模型）、配置面板（每角色八项参数）、整合与遗忘按钮、引用审查记录。

**设置视图。** 现有六类保留，加「外观 → 舞台」：舞台开关、画质档、动作淡入时长、口型同步开关、减少动态效果。

**无障碍与键盘。** 现有约定保留：Tab 焦点环、Esc 关浮层、`⌘K` 全局搜索、`aria-live` 播报。舞台必须 `aria-hidden="true"` 并提供文字替代（当前动作名 / 表情名显示在状态栏）。

### 2.7 前端状态管理

`app.js` 顶部的模块级 `state` 对象在视图拆分后会成为障碍。约定：

- `core/store.js` 提供 `createStore(initial)`：`get()` / `set(patch)` / `subscribe(selector, fn)`。订阅按 selector 浅比较，值没变不触发。
- 每个视图 `render(root, ctx)` 保持「整段重绘」的现有风格，不做虚拟 DOM。列表超过 200 条时改用 `content-visibility: auto` + 固定行高。
- `ctx` 统一由 `app.js` 构造，注入 `api` / `store` / `toast` / `openForm` / `confirmSheet` / 格式化函数 / `navigate`。视图不直接 `import` 其他视图。
- 路由走 hash：`#/chat`、`#/characters/<id>/persona`、`#/worlds/<id>/pois`、`#/memory?character=<id>`。好处是刷新不丢位置，且不需要服务端改 `webui.py`。

### 2.8 实时事件分派

`realtime.js` 保持不变，只把 `onEvent` 改成事件表驱动：

```
const handlers = {
  "auth.ok": ...,
  "character.initiated_action": ...,
  "character.initiated_response": ...,
  "character.state.changed": ...,
  "world.event.fired": ...,
  "world.environment.changed": ...,   // [新增] 见 §4.4
  "call.state_changed": ...,
  "call.event": ...,
  "desktop_pet.*": ...,
  "overload.*": ...,
};
```

未注册的类型记一条 debug 日志后丢弃，不抛错（现有行为）。

### 2.9 WebUI 验收

- `node --test webui/tests/` 全绿。
- 新增视图单测：每个 `views/*.js` 至少一个「渲染空态 / 渲染一条 / 渲染多条」用例。
- 手工冒烟：`python -m xijian_api --dev` 后打开 `http://127.0.0.1:18500/`，八个视图逐个点开，无 console error。
- 3D：装一个 VRM 1.0 样例模型，激活后舞台出图；状态变化时动作切换；没有模型时退化为立绘。

---

## 3. 记忆系统

### 3.1 现状

记忆是四个子系统里实现最完整的一个，核心算法已经落地。

**数据模型**（`stubs/memory.py:213-255`）：`id` / `character_id` / `type`(long|short) / `content` / `importance`(0-1) / `source`(dialogue|manual|world_event|derived) / `source_ref_id` / `tags` / `access_count` / `last_access_at` / `decay_score` / `embedding` / `embedding_model` / `created_at` / `updated_at` / `deleted_at` / `archived` / `archived_reason` / `attributes`(legacy)。

**遗忘算法**（`memory.py:432-455`）：
```
decay_score(t) = decay_score(t0) × exp(-rate × Δh / (1 + 0.5 × access_count))
t0 = max(last_access_at, created_at)
长期记忆恒为 1.0
```
间隔效应：`access_count` 抬高稳定度（`DEFAULT_SPACING_FACTOR = 0.5`），回忆一次回补 `DEFAULT_RECALL_BOOST = 0.15`（`memory.py:406-429`）。回补顺序是「先结算强度、再回补、最后拨时钟」，顺序反了回补就成了重置。

**召回**（`memory.py:588-672`）：
```
score = max(keyword_score, semantic_score) × importance × live_decay + recency_bonus
semantic_score = cosine(query_emb, entry_emb)，低于 _SEMANTIC_MATCH_FLOOR=0.2 记 0
recency_bonus ≤ 0.1，30 天线性衰减，长期记忆不加
```
命中后 `reinforce()` 触发回补与晋升。

**上下文装载**（`memory.py:1079-1278`）：长期按 `importance` 排序取 `max_long_term`；短期按 `decay × importance` 排序取 `max_short_term`；估算 token（`_CHARS_PER_TOKEN = 4` + 每条 8 token 开销）；超预算时按重要性贪心裁剪；返回 `system_message` + 计数 + id 列表 + `trimmed` 标志。

**整合**（`memory.py:688-738`）：合并重复（同角色同规范化内容，保留信息量最大的）、够格转长期、强度 < `DEFAULT_ARCHIVE_FLOOR`(0.05) 且不重要则归档（`archived=True`，不删）。

**强制召回管线**（`stubs/chat.py:772-891`）：`load_context` → 注入记忆块 → 注入召回规则 → 带 `recall_memory` 工具调后端 → 有 tool_call 就执行并回灌再调一次 → 引用审查 → `block` 则最多重生成 `_MAX_REGENERATE_ATTEMPTS` 次。

**嵌入**（`memory.py:159-180`）：写入时 best-effort 调 `stubs/embedding.embed()`，失败降级为纯关键词，**绝不阻塞写入**。

### 3.2 已确认的缺口

1. **向量检索是 O(N) 全量余弦。** `recall_search` 遍历 `state.memory.values()` 逐条算余弦（`memory.py:646-663`）。`_cosine_similarity` 是纯 Python 循环（`memory.py:499-514`）。1000 条 1024 维就是 100 万次乘加在 Python 里跑，单次召回几百毫秒起。记忆到万级直接不可用。

2. **嵌入模型变更后旧向量全废。** `embedding_model` 存了标签，但没有任何重算机制。换嵌入模型后，老条目的 `embedding` 与新查询向量不同维或不同语义空间，`_cosine_similarity` 长度不等直接返 0（`memory.py:503-504`），**静默退化成关键词检索**，没有任何告警。

3. **没有 `memory_citations` 表。** 功能清单 §A1.2 定义了引用记录表（`response_id` / `entry_id` / `citation_kind`），仓库里不存在。`citations.py` 只做单次审查，不落库。所以「这个角色过去引用过哪些记忆」无法回溯。

4. **软删除的 7 天清理没实现。** `delete()` 写 `deleted_at` 并在 docstring 里承诺保留 7 天（`memory.py:345-357`），`SOFT_DELETE_RETENTION_SECONDS` 常量在 docstring 里被提到但代码里没有定义，也没有清理作业。更糟的是 `list_all` / `recall_search` / `load_context` 都不检查 `deleted_at`——**软删除的条目仍然会参与召回和上下文装载**，等于删除无效。

5. **`archived` 与 `deleted_at` 语义重叠且不一致。** `search()` 检查 `archived`（`memory.py:387`），`recall_search` 检查 `archived`（`:633`），`load_context` 检查 `archived`（`:1164`、`:1185`），三者都不看 `deleted_at`。

6. **写入是同步阻塞的。** `record_dialogue` 在 `complete()` 返回前同步写一条记忆并算嵌入（`chat.py:1595-1637`）。嵌入后端不可用时会走异常分支降级，但可用时会把嵌入耗时加进每次对话的尾延迟。

7. **记忆与 NPC 事件混在一个桶。** `events.fire_event` 给每个 `affected_npcs` 写一条 `character_id=npc_id` 的记忆（`events.py:700-712`），给 `affects_user` 写一条 `character_id=None` 的记忆（`:713-725`）。NPC 的记忆与主角色的记忆共用 `state.memory`，`list_all(character_id=None)` 会把「影响用户」的事件记忆和「没有角色」的条目混在一起返回。

8. **整合是全量扫描且同步。** `consolidate()` 遍历全部条目，`schedule_consolidate` 起一个 daemon 线程，作业状态存在模块级 `_consolidate_jobs` dict（`memory.py:680`），进程重启即丢。

9. **token 估算是字符数除 4。** 对英文严重高估、对中文低估，与真实 tokenizer 偏差大，裁剪结果不稳。

### 3.3 目标架构

```
写入路径                         召回路径
────────                        ────────
对话结束                         新对话 / recall_memory 工具
  │                               │
  ▼                               ▼
MemoryWriter（异步队列）          QueryEmbedder
  │ 1. 规则抽取候选                │ 1. 查询嵌入（best-effort）
  │ 2. 重要性打分                  │ 2. 关键词分
  │ 3. 去重（规范化 + 向量）        │ 3. 向量分（ANN 索引）
  │ 4. 嵌入（best-effort）          │ 4. 融合打分
  │ 5. 落盘                       │ 5. reinforce
  ▼                               ▼
state.memory (DictDB)           Top-K
  │                               │
  ├─ VectorIndex [新增] ◄─────────┘
  └─ CitationLog [新增]
```

### 3.4 分层记忆模型

功能清单只有 long / short 两层。v2 保持两层，不引入第三层（记忆层级越多，配置越难懂，角色扮演场景里用户不会去调）。但把「来源」与「可见性」两个维度补齐：

**来源** `source`：`dialogue` / `manual` / `world_event` / `derived` / `interaction`（场景互动结果） / `plot`（剧情节点奖励）。

**可见性** `visibility` `[新增]`：`private`（仅角色自己）/ `shared`（同世界角色可见）/ `user`（面向用户的事件记忆）。这一维解决缺口 7——NPC 事件记忆标 `private` + `character_id=npc_id`，用户事件记忆标 `user` + `character_id=<主角色>`（而不是 `None`），`list_all` 默认只返回 `visibility != private` 或 `character_id` 匹配的条目。

### 3.5 向量索引 [新增]

**目标**：把召回从 O(N) 降到 O(log N) 量级，同时不引入外部服务。

**方案**：SQLite 内建向量能力不可依赖（版本差异），所以用「进程内索引 + 落盘快照」：

- `core/xijian_api/memory/vector_index.py`（新包，不放 stubs/，因为它是纯基础设施）
- 结构：hnswlib（MIT，pip 可装，Apple Silicon 有轮子）。索引维度从嵌入后端 `dimensions()` 读。
- 持久化：索引文件 `CORE_ROOT/memory_<character_id>.hnsw`，随记忆写入增量更新；进程启动时校验条目数与 `state.memory` 一致，不一致则重建（重建是后台线程，期间召回走关键词 + 线性余弦的旧路径）。
- 键：记忆 `id` 字符串 → 内部整数 label 映射表存在同一个 JSON 文件里。
- 检索：`index.knn_query(query_vec, k=top_k*3)` 取候选，再回 `state.memory` 取完整记录做业务打分（importance × decay + recency）。**向量只负责粗召回，排序仍用现有公式**，这样行为可预测。
- 依赖不可用时（hnswlib 没装 / 加载失败）：完全回退到现有的全量余弦，不报错。降级路径必须保持与今天一致的行为。

**嵌入模型版本管理 [新增]**：
- 每个条目的 `embedding_model` 已有。索引文件头部记 `embedding_model` + `dimensions`。
- 启动时比对当前嵌入后端与索引头。不一致 → 后台线程全量重算嵌入并重建索引，期间召回走关键词路径，UI 显示「记忆索引重建中」。
- 写入时若 `embedding_model` 与当前后端不同，该条目不写入索引（避免污染），直到重算。

**维度归一化**：写入前 L2 归一化，检索用内积（等价余弦），省一次开方。

### 3.6 引用记录 [新增]

补上功能清单 §A1.2 定义的 `memory_citations`：

```
citation = {
  "id": "cit_<12hex>",
  "response_id": str,          # chat completion id
  "session_id": str | None,
  "character_id": str | None,
  "entry_id": str,
  "citation_kind": "direct" | "paraphrase" | "inferred",
  "created_at": int,
}
```

- 落点：`stubs/citations.py` 增加 `record_citations()`，在 `_run_recall_pipeline` 收尾处调用。
- 桶：`state.memory_citations`（新 DictDB 桶，加进 `state.py` 的 `_all_dictdb` 与 `__all__`）。
- 保留策略：每角色保留最近 2000 条，FIFO 裁剪（与 `character_state_log` 的 `LOG_MAX_ENTRIES = 2000` 同量级）。
- 用途：WebUI 记忆视图的「引用记录」页；引用审查的离线评估（`docs/eval/` 已有 `safety_eval.jsonl`，可加一份引用评测）。

### 3.7 写入管线

**异步化 [新增]**：
- `stubs/memory_writer.py` 提供 `enqueue(entry_payload)`，内部 `queue.Queue` + 单个 daemon worker 线程。
- worker 串行处理：规范化 → 去重 → 嵌入 → 落盘 → 索引更新。
- 队列上限 1000，满时丢最旧的低重要性条目并记 WARNING（绝不阻塞对话）。
- 关闭开关 `XIJIAN_MEMORY_WRITER=0`（测试里同步落盘，保持现有行为，`conftest.py` 置 0）。
- **幂等**：队列元素带 `dedup_key`（`character_id` + 规范化内容），同一 key 在队列里只留一条。

**重要性打分**：现状 `record_dialogue` 固定传 `importance=0.5`（`memory.py:790`）。改成规则打分：

| 信号 | 调整 |
|---|---|
| 用户消息长度 > 80 字 | +0.1 |
| 含承诺类词（答应 / 保证 / 约定 / 记住 / 生日 / 纪念日） | +0.2 |
| 含情绪词（喜欢 / 讨厌 / 难过 / 开心） | +0.1 |
| 纯寒暄（你好 / 在吗 / 嗯 / 哦） | -0.2 |
| 助手回复被引用审查 block 过 | +0.15（这类内容值得记住） |
| 来自世界事件 / 剧情节点 | 固定 0.6 |

打分后 clamp 到 [0.1, 0.95]，并在条目上记 `importance_reason` 供 UI 展示与调试。

**去重**：写入前用规范化内容（`memory.py:683-685` 已有 `_normalise_content`）在本角色已有条目里查重；命中则改为 `reinforce` 已有条目而非新建。语义重复（向量余弦 > 0.92 且内容长度相近）也合并，合并时保留重要性高的一条，另一条标 `archived` + `archived_reason="duplicate"`，并把被合并条目的 `source_ref_id` 记进保留条目的 `merged_from` 列表。

### 3.8 衰减、晋升与整合

算法本身不改，只修语义与调度：

**修 `deleted_at` 可见性**（缺口 4、5）：`list_all` / `search` / `recall_search` / `load_context` / `consolidate` 全部加 `not entry.get("deleted_at")` 过滤。软删除条目只通过 `GET /v1/xijian/memory/entries?include_deleted=1` 可见。

**补清理作业 [新增]**：`SOFT_DELETE_RETENTION_SECONDS = 7 * 24 * 3600`，在现有 60s tick 里顺带扫一次（不新起线程），把过期软删条目 `pop` 掉。回收站 UI 可在 7 天内恢复。

**整合调度**：现状只有手动 `POST /v1/xijian/memory/consolidate`。改成每角色每 24 小时自动整合一次（挂在 `memory` 自己的 tick 上，间隔 `XIJIAN_MEMORY_CONSOLIDATE_SECONDS`，默认 86400，`conftest.py` 置 0）。作业状态从模块级 dict 改为落 `state.app_settings`（跨重启保留），至少保留最近 20 次作业记录。

**晋升条件**（现状 `should_promote_to_long`，`memory.py:458-475`）保持不变。功能清单写的是「`decay_score < short_term_importance_min` 且 `access_count < 2` → 升级候选（需 importance ≥ 0.5）」，代码实现以实际为准，不改行为。

**长期记忆的「过期」**：功能清单 §A1.2 提到「长期记忆永不衰减，但可被用户手动删除或被管理员标记为过期」。`[新增]` 加 `expired_at` 字段，标记后不参与 `load_context` 但保留在列表里可恢复。

### 3.9 召回与上下文

**召回管线保持现有形状**，改动三处：

1. 向量粗召回走 §3.5 的索引，取 `top_k * 3` 候选，再走现有打分公式。
2. 查询嵌入失败时记一条 debug 日志并走纯关键词（现状静默）。
3. `recall_search` 增加 `source` / `visibility` / `type` 过滤参数，路由层透传。

**上下文装载**：
- token 估算换成后端 tokenizer（若后端提供 `count_tokens`），否则保留字符数除 4 的启发式并把 `_CHARS_PER_TOKEN` 提到配置里（中文场景默认 2.5 更接近实际）。
- `load_context` 的预算改为「记忆块 + 角色块 + 世界块 + 历史消息」的联合预算。现状只有记忆块有预算（`memory_config.max_context_tokens`），角色上下文块与世界上下文块是硬拼上去的（`chat.py:560-574`），模型窗口小的时候会挤掉回复空间。`[新增]` 在 `stubs/chat.py` 里加一个 `_assemble_context()` 统一分配预算：系统块（角色 + 世界 + 记忆）不超过窗口的 60%，历史消息不超过 30%，留 10% 给回复。
- 预算来源：`config.toml` 的 `[ai].default_context_length`（现 8192）与所选模型的 `context_length` 取小。

### 3.10 记忆配置

`memory_config.py` 的八项参数与默认值保持不变（`DEFAULT_FIELDS`，`memory_config.py:40-49`）。补充三项 `[新增]`：

| 字段 | 默认 | 说明 |
|---|---|---|
| `auto_consolidate` | 1 | 是否参与自动整合 |
| `dedup_semantic_threshold` | 0.92 | 语义去重余弦阈值 |
| `importance_boost_on_citation` | 0.1 | 条目被引用时的重要性加成 |

WebUI 记忆视图的配置面板直接对接 `GET/PUT /v1/xijian/memory/config/<character_id>`。

### 3.11 记忆系统验收

- `pytest tests/test_xijian_memory*.py tests/test_memory_*.py tests/test_xijian_load_context.py tests/test_xijian_recall_pipeline.py tests/test_xijian_citations.py -q` 全绿。
- 新增：软删除条目不进召回（回归缺口 4）、索引降级路径与旧行为一致、嵌入模型切换后重建索引、引用落库。
- 性能：10000 条记忆下 `recall_search` P95 < 50ms（当前实现会到秒级）。
- 行为：删除一条记忆后，下一轮对话的 `xijian.context` 不再包含它（可用 `GET /v1/xijian/memory/entries/<id>` + 对话响应里的 `xijian.context.long_term_ids` 断言）。

---

## 4. 世界模拟

### 4.1 现状

世界系统已经相当完整，六个子模块全部落地：

| 模块 | 文件 | 状态 |
|---|---|---|
| 世界记录 / 切换 / 双重确认重置 | `stubs/worlds.py`（716 行） | 完整。`MAX_WORLDS = 3`、reset token TTL 60s |
| 环境 | `stubs/world_environment.py`（190 行） | 完整但简单：天气 / `time_of_day`（分钟）/ `light_level` / `ambient_audio` / `env_meta` |
| 事件 | `stubs/events.py`（1561 行） | 完整：四种触发器、冷却、风暴节流、分类开关、场景生成降级、效果应用 |
| NPC | `stubs/npcs.py`（1301 行） | 调度完整，**但不会思考** |
| 导演 | `stubs/world_director.py`（285 行） | 完整：独立 AI 调用，只允许改天气与时间 |
| POI / 交通 / 场景互动 | `pois.py` / `travel_modes.py` / `scene_interactions.py` | 完整 |
| 经济 | `economy.py` / `wallets.py` / `transactions.py` / `world_currencies.py` / `world_economy_state.py` | 完整 |
| 剧情运行时 | `plot_runtime.py`（1100 行） | 完整，从 devkit 工作目录读设计 |

**世界记录**（`worlds.py:164-182`）：`id` / `name` / `world_doc_path` / `config_path` / `state_doc_path` / `is_active` / `last_active_at` / 时间戳。没有 `description` 字段——但 `world_director.build_prompt` 在读 `world.get('description')`（`world_director.py:119`），永远拿到 `None`。

**环境默认值不统一**：`world_environment.DEFAULT_WEATHER = "sunny"`（`:41`），而导演的 `WEATHER_VALUES` 是 `clear / cloudy / overcast / rain / storm / snow / fog / windy`（`world_director.py:40`），**不含 `sunny`**。导演改天气时会写出 `clear`，前端按 `sunny` 渲染就落空。

**事件触发器**（`events.py:246-286`）：`time`（UTC 墙钟 hour:minute）/ `interval` / `probability`（每 tick 概率）/ `condition`（`world_state[field] op value`）。

**风暴节流**：`DEFAULT_GLOBAL_COOLDOWN_SECONDS = 60`，每世界 60 秒最多一个事件，同 tick 多命中时高 `priority` 胜出，其余标 `lost_priority_race`（`events.py:1232-1245`）。过载恢复窗口内直接丢弃候选（`:1205-1216`）。

**NPC 档位**：`high_active`(3 个 / 5s) / `low_active`(10 个 / 15s) / `idle`(心跳 60s)，世界总预算 50k tokens/min，单世界上限 50 NPC（`npcs.py:139-185`）。

**NPC 的「思考」是空的**（关键缺口）：`tick_world` 只做档位调整、预算降级、写 `last_think_at` 与调度日志（`npcs.py:774-878`），docstring 自己写着「it does not spawn threads or talk to the LLM」。`apply_npc_state_effect`（`:621`）能改 `state_json`，但**没有任何代码调用它去推进 NPC 的行为**。功能清单 §A4.2 的「思考产物 = 一句话意图 → 推进 NPC state_json」没有实现。

**导演**（`world_director.py`）：每 300s 读世界快照 → 让模型只输出 JSON 补丁 → `parse_directive` 严格校验（认不出的键丢掉、越界夹回范围、非 JSON 放弃这轮）→ 调 `world_environment.patch_environment` 应用 → 记决策日志（`MAX_LOG_ENTRIES = 200`，进程内存，重启丢）。

**场景生成**（`events.py:829-921`）：先试真实图像后端，失败降级为模板占位场景（`status="placeholder"`），永不抛错、永不阻塞触发。

### 4.2 已确认的缺口

1. **NPC 不会思考**（上面已述）。档位调度、预算降级、日志都有，行为推进没有。
2. **天气词表不一致**（上面已述）。
3. **世界没有 `description`，导演 prompt 永远拿不到世界观。** `world_doc_path` 指向的 Markdown 也没有任何代码去读（除 `npcs._read_world_doc`，只在 `auto_generate_npcs` 时用）。
4. **`time_of_day` 不会自己走。** 功能清单 §A4.2 说环境模拟器「time_of_day advances, weather drifts」，但 `world_environment.py` 没有任何 tick，只有导演每 300s 可能改一次。也就是说：没人跑导演，世界时间就永远停在 12:00。
5. **世界事件与角色状态的耦合只在 NPC 侧。** `fire_event` 给 NPC 写记忆（`events.py:700-712`），`_apply_event_effects` 能改 NPC `state_json` / 世界环境 / 角色状态（`:973`），但**主角色**（用户对话的那个角色）不在 `affected_npcs` 里时，世界事件不会影响它。功能清单 §A4.2 US-A4.2-04「世界内发生的事会自动影响我与角色的记忆」对主角色没有落地。
6. **导演不接事件。** `build_prompt` 只给天气 / 时间 / 光照 / NPC 名单（`world_director.py:109-130`），不给最近事件、不给 POI、不给经济状态。导演无法「因为刚发生了一场暴雨所以把时间推到傍晚」。
7. **导演决策历史不落盘**（`_STATE` 模块级 dict，`world_director.py:47`），重启即丢，`GET /v1/xijian/worlds/<id>/director` 拿不到历史。
8. **多世界并发是「单进程多线程」，不是隔离。** 功能清单 §A4.2 写「每个世界独立进程/独立线程，资源隔离」。现状全部调度器在一个进程里，共享 GIL、共享 AI 后端、共享过载状态。3 个世界 × 10 个 low_active NPC 意味着 30 路 NPC 思考要抢同一个模型实例。
9. **经济 tick 没有调度器。** `world_economy_state` 有 `inflation_rate` / `liquidity_index` / `last_tick_at`，功能清单 §A4.4 写「每 N 分钟更新」，代码里没有定时器。
10. **WebUI 世界视图只读六格**（见 §2.2 缺口 4）。

### 4.3 目标架构

```
                    ┌──────────────────────────────┐
                    │  WorldClock  [新增]           │
                    │  每世界一个逻辑时钟           │
                    │  time_of_day 推进 / 日历 / 季节 │
                    └───────┬──────────────────────┘
                            │ tick (60s)
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
┌───────────────┐   ┌───────────────┐   ┌───────────────┐
│ EventEngine   │   │ NPCScheduler  │   │ EnvSimulator  │
│ (已存在)       │   │ (已存在)       │   │ [新增]         │
│ 触发器/冷却/节流 │   │ 档位/预算      │   │ 天气漂移/光照   │
└───────┬───────┘   └───────┬───────┘   └───────┬───────┘
        │                   │                   │
        │           ┌───────▼───────┐           │
        │           │ NPCThinker     │           │
        │           │ [新增]          │           │
        │           │ LLM → 意图 →    │           │
        │           │ state_json     │           │
        │           └───────┬───────┘           │
        └───────────────────┼───────────────────┘
                            ▼
                    ┌───────────────┐
                    │ WorldDirector │  每 300s 一次 AI 调用
                    │ (已存在，扩输入) │  只输出 JSON 补丁
                    └───────┬───────┘
                            ▼
        ┌───────────────────────────────────────────┐
        │ 状态层：worlds / world_environment /         │
        │  world_events / npcs / pois / wallets /     │
        │  plot_runtime_states / world_audit_log      │
        └───────────────────────────────────────────┘
                            │
                            ▼ WS 广播（world.event.fired 等）
                        WebUI
```

### 4.4 世界时钟与环境模拟器 [新增]

**WorldClock**：每世界一个逻辑时钟记录，落在 `state.world_environment` 的扩展字段里。

```
world_environment 扩展字段：
  "day": int,              # 世界内第几天，从 1 开始
  "season": "spring" | "summer" | "autumn" | "winter",
  "time_scale": float,     # 世界内 1 分钟 = 现实多少秒，默认 60（1 分钟/秒太慢，60s 走 1 分钟）
  "last_clock_tick_at": int,
  "paused": bool,
```

推进规则：每个 60s tick，`elapsed_minutes = (now - last_clock_tick_at) / 60 / time_scale`，加到 `time_of_day`；满 1440 则 `day += 1`、`time_of_day -= 1440`；季节按 `day` 每 30 天换一次。`paused=True` 或世界非 `is_active` 时不推进。

`time_scale` 默认 60：现实 1 小时 = 世界 1 分钟。这样一天 = 24 小时现实时间，符合「陪角色过一天」的节奏。运维可通过 `PATCH /v1/xijian/worlds/<id>/environment` 调。

**EnvSimulator**：天气漂移用马尔可夫转移，每 30 分钟世界时间掷一次骰，转移概率表：

```
clear   → cloudy 0.30, clear 0.60, windy 0.10
cloudy  → clear 0.30, overcast 0.35, cloudy 0.35
overcast→ rain 0.40, cloudy 0.40, overcast 0.20
rain    → storm 0.15, overcast 0.50, rain 0.35
storm   → rain 0.60, overcast 0.40
snow    → overcast 0.40, snow 0.60   (仅 winter)
fog     → clear 0.40, cloudy 0.60
windy   → clear 0.50, cloudy 0.50
```
季节修正：winter 的 `rain` 转 `snow` 概率 +0.5；summer 的 `overcast → rain` 概率 -0.2。`light_level` 由 `time_of_day` 确定性计算（`world_environment._light_from_time` 已有，`:150`），不需要模型。

**天气词表统一**（修缺口 2）：以导演的 `WEATHER_VALUES` 为准，`world_environment.DEFAULT_WEATHER` 改成 `"clear"`。为兼容已有数据，`patch_environment` 接受 `sunny` 并归一为 `clear`。前端与舞台只认八个值。

**WS 事件 [新增]**：环境变化广播 `world.environment.changed`（payload 带 `weather` / `time_of_day` / `light_level` / `day` / `season`），由 `patch_environment` 在值真的变了时发。

### 4.5 NPC 思考器 [新增]

这是世界模拟最大的缺口。设计目标：让 `high_active` / `low_active` 档的 NPC 真的产生行为，同时不把模型打爆。

**新增模块** `stubs/npc_thinker.py`：

```
think_once(npc_id, *, complete=None) -> dict
  1. 读 NPC 记录（persona_doc / state_json / importance / 所在 POI）
  2. 读世界快照（环境 / 最近 5 条事件 / 同 POI 的其他 NPC）
  3. 拼 prompt（严格 JSON 输出约束）
  4. 调 chat_stub.complete(max_tokens=160, temperature=0.6)，不注入角色上下文、不走召回管线
  5. parse_intent：只接受白名单键，越界夹回，非 JSON 放弃本轮
  6. 应用：apply_npc_state_effect + 可选 world_event（意图里带 trigger_event）
  7. 写 npc_scheduling_log(action="think") + 更新 last_think_at
  8. 返回决策记录
```

**意图白名单**（模型只能选这些）：
```
{
  "intent": "idle" | "move" | "speak" | "act" | "trade" | "react",
  "target_poi_id": str | null,
  "target_npc_id": str | null,
  "say": str,                 # ≤ 80 字，仅 speak / react
  "state_delta": {"mood": -20..20, "energy": -20..20, "alert": -20..20},
  "trigger_event": str | null,  # 必须是本世界已存在的事件 id
  "note": str                 # 给维护者看，不展示
}
```

**调度**：挂在现有 `npcs` tick 里。`tick_world` 选出本轮该思考的 NPC（`high_active` 每次 tick、`low_active` 每 tick 轮转一半），交给 `npc_thinker` 在**同一个后台线程里串行**执行，不为每个 NPC 起线程。串行是为了不并发打模型——功能清单 §A4.2 AC-3 要求「配角决策必须有节流与超时」。

**节流与超时**：
- 每世界每 tick 最多思考 `MAX_THINKS_PER_TICK = 3` 个 NPC。
- 单次思考硬超时 `THINK_TIMEOUT_S = 8`（用 `concurrent.futures` 包一层，超时放弃本轮并记 `timeout` 日志）。
- 世界总预算 50k tokens/min 已在 `npcs.tick_world` 里做档位降级，思考器只需在调用前检查 `compute_world_budget(world_id)["over_budget"]`，超了直接跳过。
- 过载挂起：`_SUSPENDED` 已由 `npcs` 维护，思考器复用。

**降级**：模型不可用 / 超时 / 非 JSON → NPC 走「静态选择」：按 `importance` 与上次 `state_json` 做一个确定性小动作（energy 衰减、随机移动到相邻 POI），并在日志里标 `reason="degraded_static"`。这满足功能清单 §A4.2 的边界场景「算力不足：配角决策降级为基于最近一次状态静态选择」。

**开关**：`XIJIAN_NPC_THINK`（默认 `1`），`XIJIAN_NPC_THINK_SECONDS` 覆盖间隔（默认 60），`conftest.py` 置 0。

**NPC 记忆**：`think_once` 产生的 `speak` / `act` 意图写一条 `visibility="private"` 的短期记忆（见 §3.4），让 NPC 有自己的经历可被 `auto_generate_npcs` 之外的方式累积。

### 4.6 事件引擎增强

引擎本身成熟，只补四处：

1. **主角色受影响**（修缺口 5）。`fire_event` 增加 `affected_characters` 参数（与 `affected_npcs` 并列）。世界切换时把当前世界绑定的主角色自动加入（`characters.assigned_world == world_id` 的角色）。对主角色：写 `visibility="user"` 的记忆，`importance=0.6`，并按事件 `effects` 里的 `character_*_delta` 调 `character_state.apply_patch`（`reason="world_event"`，`ref_id=event_id`）。
2. **场景生成排队**。功能清单 §A4.1 边界场景要求「多个事件同时要求场景生成：排队，超过阈值时丢弃低优先级」。现状 `_ensure_scene_generated` 是同步调一次（`events.py:907`）。`[新增]` 加一个容量 4 的生成队列，第 5 个起低 `priority` 的直接用占位场景。
3. **事件链**。`world_event_instances` 已有 `resolved_at` 但没人写。`[新增]` 事件定义支持 `chain: [{event_id, delay_seconds}]`，触发后把后续事件排进 `state.world_events` 的待触发队列（用 `cooldown_until` 字段承载延迟）。功能清单 §A4.2 边界场景提到「修改导致事件链断裂：提示用户并要求选择（保留 / 丢弃后续事件）」——世界重置时 `confirm_reset` 要给这个选择。
4. **WS 补事件**。`world.event.fired` 已有（`events.py:499`），加 `world.event.resolved` 与 `world.environment.changed`。

### 4.7 导演增强

保持「只输出 JSON 补丁、严格校验、不自由发挥」的现有克制（`world_director.py:1-21`），只扩输入与落盘：

**扩输入**（修缺口 6）：`build_prompt` 增加最近 5 条已触发事件（名称 + 时间 + 受影响 NPC）、POI 列表（名称 + kind，最多 12 个）、经济状态（通胀率 / 流动性）、当前季节与第几天。

**扩可改字段**：除 `weather` / `time_of_day` 外，增加：
- `note`（已有）
- `season`（仅在 `day` 跨季时允许）
- `npc_state_hint`: `{npc_id: {"mood": delta}}`，上限 3 个 NPC、每个 delta ∈ [-20, 20]
- `event_hint`: 建议触发的事件 id（必须是本世界已存在且 `is_enabled` 的），导演不能造事件

**落盘**（修缺口 7）：决策历史写 `state.world_audit_log`（action=`director`），模块级 `_STATE` 只做热缓存。`GET /v1/xijian/worlds/<id>/director` 改为读审计日志。

**prompt 瘦身**：NPC 名单从 10 个降到 5 个，每个 persona 截断 80 字（现状），保证 prompt 稳定在 1500 token 内。

### 4.8 多世界并发

不改成多进程（成本过高，且 SQLite 单文件已经绑死单进程）。改为**明确的资源配额 + 时间片**：

- 每个世界的 tick 错峰：世界 A 在 t=0s、世界 B 在 t=20s、世界 C 在 t=40s 跑自己的 tick。实现上给每个世界的 tick 记录 `last_tick_at`，到期才跑，天然错峰。
- NPC 思考串行且每世界每 tick 最多 3 个（§4.5），3 个世界最多 9 次模型调用 / 60s，可接受。
- 非 `is_active` 的世界降级运行：事件 tick 照跑（世界会自己演化），NPC 思考跳过，环境时钟照走。切回某世界时不需要「追帧」。
- 共享的过载状态（`overload`）继续作为全局闸门，任何世界触发过载，所有世界的 NPC 思考都停。

### 4.9 经济 tick [新增]

补上功能清单 §A4.4 的「经济总系统 tick」：挂在 `world_economy_state` 上，每 10 分钟（`XIJIAN_ECONOMY_TICK_SECONDS`，默认 600，`conftest.py` 置 0）按最近 10 分钟的交易量与世界事件更新：

```
inflation_rate  += 0.02 × (交易总额 / 基准额 - 1) × 季节因子
liquidity_index  = clamp(1 + 0.1 × log(1 + 交易笔数), 0.1, 3.0)
```
极端通胀（`inflation_rate > 5.0`）时写一条 `world_audit_log`（action=`economy_warning`）并在 WebUI 世界概览页显示「经济异常」提示与重置入口（功能清单 §A4.4 边界场景）。

### 4.10 世界系统验收

- `pytest tests/test_xijian_events.py tests/test_xijian_npcs.py tests/test_world_director.py tests/test_xijian_pois.py tests/test_xijian_economy.py tests/test_xijian_plot*.py -q` 全绿。
- 新增测试：世界时钟推进与跨日、天气词表归一、NPC 思考白名单校验与降级、主角色受事件影响、事件链、导演决策落盘、经济 tick。
- 行为断言：新建世界 24 小时现实时间后 `day` 与 `time_of_day` 符合 `time_scale`；连续 10 次 NPC 思考无一次抛异常；过载时 NPC 思考数为 0。

---

## 5. 角色系统

角色系统是四个子系统里**规格最完整、实现最零散**的一个。功能清单 §A3.1 + §C2 定义了九张表，代码里散落在 `characters.py` / `character_state.py` / `speech_style.py` / `devkit.py` / `packs.py` 五处，且彼此的字段约定不一致。

### 5.1 现状与缺口

**角色记录**（`characters.py:83-102` 的 `create` / `:115-127` 的 `update`）只有：`id` / `object` / `name` / `display_name` / `persona_doc` / `voice_profile` / `speech_style` / `default_emotion` / `tags` / `loaded` / 时间戳。

**聊天管线读的角色字段**（`chat.py:520-558`）：`display_name` / `description` / `language_style` / `persona_doc` / `assigned_world`。

**这三处对不上**（关键缺口）：
- `description`、`language_style`、`assigned_world` 被 `chat.py` 读取，但 `characters.create()` 与 `characters.update()` **不保存这三个字段**。通过 API 创建或修改角色时，它们永远是空。
- 只有 `devkit.py:218-224` 和 `packs.py:461-467` 导入的角色带这三个字段。
- 后果：API 建的角色，聊天时「描述」「语言风格」永远是空、「当前世界上下文」永远显示「（未绑定世界）」。而「绑定世界」是角色系统与世界模拟的唯一连接点——**它断了，世界事件影响主角色就无从谈起**（与 §4.2 缺口 5 同源）。

**资源表 CRUD 完整但路由不全**：`characters.py:287-734` 有六张表的完整 CRUD；`routes/xijian_characters.py:134-252` 只接出 models / motions / voices / handwritings 四类，且 **voices / handwritings 只有 list / create / delete，没有 get 与 patch**（对比 models 有完整五个）。`styles`（语言风格表）与 `asset_cache` **完全没有路由**。

**模型记录字段与规格的差异**：`create_model`（`characters.py:306-322`）比功能清单的 `character_models` 多了 `model_url` / `format`（legacy 别名）、`tags`、`object`；规格里的 `rig_meta` 是 JSON 字符串，代码里存任意值（`:316`）。动作表 `create_motion`（`:478-493`）只有 `name` / `animation_ref` / `tags`，**规格要求的 `duration_ms` / `trigger_tags` / `priority` 全部缺失**。声音表有 `engine` / `voice_ref_path` / `params_json` / `is_default`（`:529-558`），完整。

**语感层**（`speech_style.py`，201 行）设计克制且完整：五个字段（`enabled` / `allow_praise_opener` / `banned_phrases` / `quirks` / `sentence_style`），提示层 `build_style_block` 负责「别这么写」，后处理 `finalize_reply` 只兜开头场面话与结尾客套两处。后处理在 `routes/chat.py:57` 的 `_apply_speech_style` 调用。

**对话风格参考完全没有实现**（重点缺口）。功能清单 §C2.7 定义了 `character_tuning_dialogs` 表：「至少 8 轮标准对话，用于调整模型在该角色上的回答风格」，`citation_kind` 之外仓库里搜不到任何 `tuning_dialog` / `style_doc` / `catchphrase` / `example_dialog` 的实现。`character_styles` 表（规格里存 `style_doc` / `forbidden_words` / `catchphrases`）在代码里被降级成一个空的 `art_style_ref` 字符串（`characters.py:645-659`），且没有路由。**「对话风格参考」这件事目前只有 `speech_style` 的五个字段，能力约为规格的十分之一。**

**角色状态**（`character_state.py`，1260 行）实现完整：四项数值 + 六态状态机 + 三档修饰因子 + 只追加日志 + 行为绑定 + 状态变更 WS 广播。默认 hunger 80 / thirst 80 / health 100 / mood 70 / stamina 100。

### 5.2 目标架构

把角色系统收拢成「一张主记录 + 五个能力域」，每个能力域一个存根模块，路由一比一接出：

```
角色
├── 主记录        characters.py         name / display_name / description /
│                                        persona_doc / language_style /
│                                        assigned_world / default_emotion / tags
├── 人设与说话方式
│   ├── speech_style.py   语感规则（现有五字段）
│   └── dialogue_style.py [新增] 对话风格参考（样例对话 + 风格文档 + 禁用词 + 口癖）
├── 形象（3D）
│   ├── character_models   模型多版本 + rig_meta + 激活
│   ├── character_motions  动作库 + trigger_tags + priority   [扩字段]
│   ├── character_styles   画风参考（art_style_ref）           [补路由]
│   └── character_asset_cache  贴图 / 姿态图 / 音频片段缓存     [补路由]
├── 声音            character_voices    引擎 + 样本 + 参数 + 默认
├── 笔迹            character_handwritings  存档不启用           [补 get/patch]
├── 状态            character_state.py  四项数值 + 状态机 + 日志 + 行为绑定
└── 记忆            memory_config.py    八项参数 + 三项新增
```

### 5.3 角色主记录：字段补齐

**`characters.create()` / `update()` 必须接受并保存** `description` / `language_style` / `assigned_world`（修 5.1 的字段断层）。这三个字段已经存在于 devkit / packs 导入路径，加上它们零迁移成本。

**主记录目标形状**：

```
character = {
  "id": "char_<12hex>",
  "object": "character",
  "name": str,
  "display_name": str,
  "description": str,              # [补] 展示给用户的简介
  "persona_doc": str,              # 人设文档（Markdown）
  "language_style": str,           # [补] 语言风格描述
  "assigned_world": str,           # [补] 绑定的世界 id
  "voice_profile": str | None,
  "speech_style": {...},           # 语感规则
  "default_emotion": str,
  "tags": [str],
  "loaded": bool,
  "avatar_url": str | None,        # [新增] 列表卡片头像（立绘）
  "created_at": int,
  "updated_at": int,
}
```

`avatar_url` 是 WebUI 列表卡片与舞台降级要用的（`app.js:125-133` 的 `characterAvatar` 已经在读这个键，只是没人写）。

**`assigned_world` 的联动**：设置时校验世界存在（不存在返 400 `world_not_found`）。世界被删除时（`worlds.confirm_reset` / `delete`），把所有指向它的角色的 `assigned_world` 清空并写审计日志。

### 5.4 对话风格参考 [新增]

这是本次设计里角色系统最实质的新增。功能清单 §C2.7 定了「≥ 8 轮标准对话 + 人工 review」的产品要求，§A3.1 的 `character_styles` 定了 `style_doc` / `forbidden_words` / `catchphrases` 的字段。两者合成一个模块。

**新增模块** `stubs/dialogue_style.py`：

```
# 每角色一份风格档案
style_profile = {
  "character_id": str,
  "style_doc": str,                 # Markdown：整体说话风格描述
  "forbidden_words": [str],         # 角色绝不会说的词（合并进 speech_style.banned_phrases）
  "catchphrases": [str],            # 口癖（合并进 speech_style.quirks）
  "samples": [                      # 标准对话样例
    {"id": "dgs_<12hex>", "user": str, "assistant": str,
     "scene": str,                  # 场景标签：日常 / 冲突 / 安慰 / 调情 ...
     "reviewed": bool,              # AC-2：必须人工 review 才能启用
     "created_at": int}
  ],
  "min_samples": 8,                 # AC-1
  "enabled": bool,
  "updated_at": int,
}
```

**桶**：`state.character_style_profiles`（新 DictDB 桶）。`character_styles` 表保留给画风（`art_style_ref`），两者不再混淆。

**注入方式**（三档，按 token 预算自动降档）：

| 档 | 注入内容 | 预算 |
|---|---|---|
| full | `style_doc` 全文 + 全部已 review 样例（最多 12 轮） | ≤ 1200 token |
| compact | `style_doc` 前 400 字 + 3 轮代表性样例（每场景各一） | ≤ 400 token |
| minimal | 只注入 `forbidden_words` + `catchphrases` | ≤ 120 token |

档位由 `_assemble_context()`（§3.9）按剩余预算选。**样例以 few-shot 消息对形式注入**（`user` / `assistant` 交替），不是塞进 system 文本——模型对 few-shot 的风格模仿远好于文字描述。

**与语感层的关系**：`speech_style` 是「硬约束」（不许说场面话、句子长短、口癖提醒），`dialogue_style` 是「软示范」（这就是这个角色说话的样子）。两者叠加注入，`forbidden_words` 与 `banned_phrases` 取并集，`catchphrases` 与 `quirks` 取并集。

**生成辅助** `[新增]`：功能清单 §C2.7 US-A2.7-02「可由人设文档自动填写」。`POST /v1/xijian/characters/<id>/dialogue-style/generate` 读 `persona_doc`，让模型产出 8 轮样例，全部标 `reviewed=False`，必须人工逐条或整批 review 后才进注入池。

**验收断言**：`reviewed=False` 的样例不进 prompt；`enabled=False` 时整块不注入；注入的 token 数不超过所选档位预算。

### 5.5 形象域：3D 模型与动作

**模型记录**：字段已经够用（`characters.py:306-322`）。补两点：
- `rig_meta` 校验：必须是 dict 或 None，dict 里的 `expression_map` / `bone_map` / `blendshape_names` 各自是 dict / dict / list。非法结构返 400 而不是原样存（现在 `payload.get("rig_meta")` 什么都收）。
- `file_path` 存在性：创建时不校验（文件可能还没落盘），但加一个 `GET /v1/xijian/characters/<id>/models/<mid>/probe` 返回文件是否存在、大小、扩展名，供 WebUI 提示「文件缺失」。

**动作记录扩字段**（对齐功能清单 §A3.1 的 `character_motions`）：

```
motion = {
  "id": "char_<12hex>", "character_id": str, "object": "character.motion",
  "name": str,                      # 业务名：idle / happy / greeting ...
  "animation_ref": str,             # 文件路径或 URL
  "format": "vrma" | "glb" | "fbx" | "bvh",   # [新增] 显式格式
  "duration_ms": int,               # [新增]
  "trigger_tags": [str],            # [新增] 例：["emotion:happy", "gesture:greeting"]
  "priority": int,                  # [新增] 默认 0
  "loop": bool,                     # [新增] 待机动作循环
  "tags": [str],
  "created_at": int, "updated_at": int,
}
```

`update_motion`（`characters.py:508-518`）同步扩白名单。动作选择逻辑 `[新增]` 放 `stubs/character_motion_select.py`：`select_motion(character_id, *, emotion=None, tags=None, behavior=None)` 按 `trigger_tags` 匹配 → 按 `priority` 降序 → 同优先级取 `loop` 优先 → 兜底 `idle`。这个函数同时服务 WebUI 舞台（§2.4）与状态行为绑定。

**表情映射检查** `[新增]`：`GET /v1/xijian/characters/<id>/models/<mid>/expressions` 返回「业务情绪名 → VRM expression 名」的解析结果与未映射项，WebUI 形象页用它提示「这个模型缺少 shy 表情」。

**跨模态一致性**：`get_generation_references`（`characters.py:375-430`）已经把 `pose_image` / `motion_clip` / `voice_ref` / `texture` 收齐，逻辑正确，只补 `asset_cache` 的 `asset_kind` 归一（现在 `kind` 与 `asset_kind` 两个键都读，`:396`）与命中计数（`hit_count` / `last_hit_at` 规格里有，代码没写）。

**加载策略**（功能清单 §A3.1）：启动只加载 `is_active=1` 的模型 + 默认声音 + 默认风格，`auto_load_active_models()`（`characters.py:353-372`）已实现。补：切换模型时预加载下一套到缓存（WebUI 舞台侧做，见 §2.4），服务端只管 `is_active` 互斥（`_clear_active_models` 已有）。

### 5.6 声音域

字段完整（`characters.py:529-558`）。补：
- **路由补全**：`GET .../voices/<vid>`、`PATCH .../voices/<vid>`（现在只有 list / create / delete）。
- **`update_voice` 白名单**（`characters.py:573-583`）只收 `name` / `profile_ref` / `tags`，漏了 `engine` / `voice_ref_path` / `params_json` / `is_default`。补齐；`is_default=True` 时清其他（`create_voice` 已有这个逻辑，patch 也要有）。
- **试听** `[新增]`：`POST /v1/audio/speech` 已存在（`ai/backends/*/tts.py`），WebUI 声音页调它试播，body 带 `voice_kind`（功能清单 §C2.1 的 `tts` / `singing` 路由）。
- **引擎路由**：功能清单 §C2.1 定了对话 TTS 用 MeloTTS、歌声用 DiffSinger，按 `voice_kind` 分流。现状 `voice_calls.sing` 是接口桩（`voice_calls.py:24-27`），真实引擎挂 `set_sing_engine` 钩子。**这一项本文不做设计**（属于 AI 后端接入，不是架构设计），列入待确认。

### 5.7 笔迹域

功能清单 §C2.2 明确「暂不开放，UI 入口隐藏，`status='disabled'`」。代码里 `create_handwriting`（`characters.py:594-609`）只有 `style_ref` / `tags`，没有 `sample_path` / `generated_path` / `status`。**保持不开放**，只把字段补齐到规格形状（`status` 默认 `disabled`），路由补 `get` / `patch`，WebUI 不给入口。

### 5.8 角色状态域

实现完整，只补三点：

1. **`stamina` 的路由暴露**。`DEFAULT_STAMINA = 100.0`（`character_state.py:131`）已定义，`travel_modes.execute_trip` 真实扣减体力（`travel_modes.py:165`），但 `characters.get_state()`（`characters.py:176-201`）的返回里没有 `stamina`。WebUI 状态环要显示它，路由要补。
2. **行为绑定与动作库打通**。`get_active_behavior()` 返回 `[{name, motion, trigger}]`（`character_state.py:1037-1050`），其中 `motion` 是字符串。舞台按 §5.5 的 `select_motion` 解析成真实动作记录，解析不到就只改表情不改动作。
3. **状态变更 WS 事件带 delta**。`character.state.changed`（`character_state.py:824`）现在带完整 payload。补 `changed_fields`（本次变了哪些字段）与 `status_from` / `status_to`，WebUI 据此只更新变化的部分。

### 5.9 角色与世界的绑定

这是把四个子系统串起来的关键连接点，当前是断的（§5.1）。

**绑定关系**：`character.assigned_world` → `world_id`。一个角色同一时刻只在一个世界；一个世界可以有多个角色（主角色 + 其它）。

**绑定的影响**：

| 触发 | 影响 |
|---|---|
| 聊天 | `chat._build_character_context` 注入世界名 + 天气 + 时间（已实现，但因字段断层实际不生效） |
| 世界事件触发 | `affected_characters` 包含所有 `assigned_world == world_id` 的角色（§4.6 新增），写用户可见记忆 + 应用状态效果 |
| 环境变化 | WS `world.environment.changed` 推给绑定角色，舞台调灯光（§2.4） |
| NPC 思考 | NPC 的 `speak` 意图若 `target_character_id` 指向主角色，写一条用户可见记忆 |
| 世界重置 | `confirm_reset` 把绑定角色的 `assigned_world` 清空（保留角色与记忆） |

**角色在世界中「在场」** `[新增]`：`character.current_poi_id`（主记录新字段，可空）。场景互动与旅行会改它。聊天时注入「当前地点：<POI 名>」，让角色知道自己站在哪。这是「世界模拟影响对话」最直接的一条路径。

### 5.10 角色系统验收

- `pytest tests/test_xijian_characters.py tests/test_xijian_character_resources.py tests/test_xijian_a31_a32.py tests/test_xijian_character_state.py tests/test_speech_style.py -q` 全绿。
- 新增：主记录三字段可写可读、对话风格三档注入与 review 门禁、动作选择函数、表情映射检查、声音 patch、绑定世界校验与联动。
- 行为断言：`POST /v1/xijian/characters` 带 `assigned_world` 后，一次对话的 system prompt 含该世界名与天气（可用 mock 后端 + 断言 prompt 文本，或断言 `xijian.context` 块）。

---

## 6. 跨子系统：一次对话的完整时序

```
浏览器                     Core 路由           存根                        AI 后端
  │                          │                  │                            │
  │ POST /v1/chat/completions│                  │                            │
  │ {messages, xijian:       │                  │                            │
  │  {character_id,          │                  │                            │
  │   recall:{enabled}}}     │                  │                            │
  ├─────────────────────────►│                  │                            │
  │                          │ _guard_character │                            │
  │                          │  _dialogue       │                            │
  │                          │  (health≤0 →400) │                            │
  │                          │                  │                            │
  │                          │ _check_input_safety (规则 + AI 语义)           │
  │                          │                  │                            │
  │                          │ _inject_character_context                      │
  │                          │  ├─ characters.get       (人设/语言风格)        │
  │                          │  ├─ character_state      (四项数值+行为)        │
  │                          │  ├─ worlds + world_environment (世界+天气)      │
  │                          │  ├─ dialogue_style       [新增] 风格参考        │
  │                          │  └─ speech_style.build_style_block             │
  │                          │                  │                            │
  │                          │ _run_recall_pipeline                           │
  │                          │  ├─ memory.load_context (长期+短期+裁剪)        │
  │                          │  ├─ memory.recall_search (工具触发时)           │
  │                          │  ├─ citations.audit    (引用审查)               │
  │                          │  └─ block → 重生成 ≤ N 次                       │
  │                          │                  │                            │
  │                          │ safety.scan_output                            │
  │                          │ _apply_speech_style (routes/chat.py:57)        │
  │                          │ citations.record_citations [新增]              │
  │                          │ memory_writer.enqueue [新增] 异步写对话记忆      │
  │                          │                  │                            │
  │ SSE chunks ◄─────────────┤                  │                            │
  │ (含 xijian.recall /      │                  │                            │
  │  xijian.context /        │                  │                            │
  │  xijian.audit /          │                  │                            │
  │  xijian.stage [新增])    │                  │                            │
  │                          │                  │                            │
  │ WS: character.state.changed / world.environment.changed / world.event.fired
  │◄─────────────────────────┤                  │                            │
```

**舞台指令 `[新增]`**：回复信封的 `xijian.stage` 块携带 `{motion, expression, duration_ms}`，由模型在生成时用约定标签产出（或由 §5.5 的 `select_motion` 按情绪推导）。解析在 `stubs/chat.py` 的收尾处做，WebUI 舞台消费。约定标签格式待定（见 §8 待确认）。

---

## 7. 落地顺序

按依赖与价值排序。每一步都能独立验证，不跨子系统。

| 步 | 内容 | 依赖 | 为什么这个顺序 |
|---|---|---|---|
| 1 | 角色主记录补 `description` / `language_style` / `assigned_world` / `avatar_url` + `current_poi_id`；路由校验世界存在 | 无 | 断层最严重、修复成本最低；后面所有跨子系统联动都依赖它 |
| 2 | 记忆软删除过滤 + 清理作业 | 无 | 现有 bug（删除无效），独立可验证 |
| 3 | 会话服务端持久化 + 路由 + localStorage 迁移 | 步 1（会话要带 `character_id`） | WebUI 所有后续功能都要读写会话 |
| 4 | 对话风格参考模块 + 注入 + review 门禁 | 步 1 | 角色系统最大缺口，纯新增不破坏现有 |
| 5 | 动作库扩字段 + `select_motion` + 表情映射检查 + 声音路由补全 | 步 1 | 3D 舞台的前置 |
| 6 | 世界时钟 + 环境模拟器 + 天气词表统一 + `world.environment.changed` | 无 | 世界模拟的地基，NPC 思考与导演都依赖它 |
| 7 | 事件引擎补 `affected_characters` + 场景生成排队 + 事件链 | 步 1、6 | 让世界真正影响主角色 |
| 8 | NPC 思考器 + 降级 + 开关 | 步 6 | 世界模拟最大缺口 |
| 9 | 导演扩输入 + 落盘 + 经济 tick | 步 6、7 | 依赖前面的世界状态完整 |
| 10 | 向量索引 + 嵌入版本管理 + 引用落库 | 步 2 | 性能与可回溯性 |
| 11 | 记忆写入异步化 + 重要性打分 + 去重 | 步 10 | 依赖索引 |
| 12 | 统一上下文预算分配 `_assemble_context()` | 步 4、10 | 依赖所有注入块定型 |
| 13 | WebUI 视图拆分 + 路由 + store | 步 3 | 前端重构，放在后端接口稳定后 |
| 14 | WebUI 3D 舞台 | 步 5、13 | 依赖动作库与前端框架 |
| 15 | WebUI 角色 / 世界 / 记忆详情页 | 步 4、7、13 | 最后接 UI |

步 1 到 12 全在 Core 内，`pytest` 可逐条验证；步 13 到 15 在 WebUI，`node --test` + 手工冒烟。

---

## 8. 待确认

每条给一个默认答案。默认值是我按现有代码与规格推断的最保守选项。

| # | 问题 | 默认答案 |
|---|---|---|
| 1 | 对话风格参考的样例，是用 few-shot 消息对注入，还是拼成 system 文本？ | few-shot 消息对。模型模仿效果更好，代价是占用对话轮次位置。 |
| 2 | 模型产出舞台指令的格式：约定标签（如 `[motion:happy]`）还是工具调用？ | 约定标签 + 正则解析，解析失败就不动舞台。工具调用更重，且会污染 MCP 工具清单。 |
| 3 | 向量索引用 hnswlib 还是纯 numpy 暴力？ | hnswlib。10000 条以内 numpy 也够（10ms 级），但记忆增长后必须换。允许先上 numpy，接口留好。 |
| 4 | 世界时钟 `time_scale` 默认值？ | 60（现实 1 小时 = 世界 1 分钟，一天 = 24 小时）。 |
| 5 | NPC 思考是否默认开启？ | 默认关闭（`XIJIAN_NPC_THINK=0`），需要用户显式打开。理由：会持续消耗模型算力，且质量未验证。 |
| 6 | 主角色是否参与 `affected_characters` 的全部事件？ | 只参与 `affects_user=True` 的事件。避免无关事件（另一个城市的市集）污染主角色记忆。 |
| 7 | 记忆 `visibility` 三档是否够用？ | 够用。`private` / `shared` / `user`。不加「世界可见」第四档。 |
| 8 | 会话迁移时，旧 localStorage 数据的保留期？ | 导入成功后改 key 名保留一个版本，确认无误后手动清。 |
| 9 | 语音引擎（MeloTTS / DiffSinger）是否在本文范围？ | 不在。属于 AI 后端接入，本文只留路由与钩子。 |
| 10 | WebUI 引入 three.js 的方式：vendor 到 `webui/assets/vendor/` 还是 CDN？ | vendor。Core 只绑 127.0.0.1，CDN 会引入外部依赖与离线不可用。需附 LICENSE。 |
| 11 | 剧情运行时（`plot_runtime`）是否在 WebUI 做编辑器？ | 只做只读查看与手动推进。编辑器留在 DevKit（`docs/architecture-v2.md:54` 已定 DevKit 暂不并入）。 |
| 12 | 是否要为 NPC 单独建记忆桶（而非共用 `state.memory`）？ | 不建。用 `visibility` 字段区分。共用桶让跨角色检索（同一世界的事件）更简单。 |

---

## 9. 文档同步

按 `docs/维护教程.md` §8 的规则，本文落地时必须同步：

- `docs/README.md` — 把本文加入文档地图
- `docs/api.md` + `docs/openapi.yaml` — 每新增一个端点都要改
- `docs/Dev. Function List功能清单v2.md` — 落地功能时更新版本表
- `docs/notes.md` — 每次改完功能当日追加一条
- `docs/CoreStartupGuide.md` — 新增环境变量开关要写进去
- `docs/architecture-v2.md` — 本文与其是「外壳 / 内核」关系，不改它
