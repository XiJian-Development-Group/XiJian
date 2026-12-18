# 隙间 v2 迁移为 Hermes Agent 插件：架构与分期

## 结论

插件化可行，但不建议把现有程序「整包塞进插件」。推荐 **瘦世界服务 + Hermes 桌面插件** 的混合形态：

- Hermes 桌面插件负责入口、页面、3D 视口、人设 profile 创建、记忆 Provider 状态与 DevKit 页面。
- 一个常驻的本地「隙间世界服务」继续负责世界时钟、NPC tick、事件链、经济、场景资产与 3D 静态资源。它沿用当前 Core 已验证的实现，不重写。
- 对话、上下文、模型调用、会话存储、记忆注入全部交给 Hermes Agent；隙间不再维护自己的聊天管线。

这样能砍掉的是对话和上下文这两块最重、也最容易和 Hermes 重复的实现；世界模拟与 3D 资源本来就需要常驻进程和本地数据，留在服务里更稳。

## 2026-12-18 实装进展

第一批已经落地并在 Docker Hermes v0.21.6 上跑通：

- **世界模拟**：保留 Core 世界引擎；`world_clock.advance_world` 支持显式分钟推进；MCP 新增 `world_patch_environment` / `world_advance_time` / `world_adjust_economy` / `world_emit_event` / `world_move_character` 五个影响世界的工具，审计日志按 `character` / `agent` 归因。
- **记忆 Provider**：`integrations/hermes/memory/xijian/`，`XijianMemoryProvider` 直接读写 Core 的 `/v1/xijian/memory/*`（和 WebUI 共用同一份角色记忆，不另建存储）；实现 `prefetch`、`queue_prefetch`、`sync_turn`、`on_memory_write`、两个工具、`get_config_schema`、`save_config`。
- **MCP 注册**：DevKit 生成 profile 时写 `mcp_servers.xijian`（`url: <core>/v1/mcp`、`Authorization: Bearer ${XIJIAN_CORE_TOKEN}`、`connect_timeout: 20`）。实测 `hermes mcp test xijian` 发现 96 个工具；Hermes 默认把 MCP 工具放进延迟工具集，模型需要走 `tool_search` / `tool_describe` → `tool_call`，名字带 `mcp__xijian__` 前缀。
- **人设 profile**：`devkit/hermes_integration.py` 把角色 `persona_doc` 生成 `SOUL.md`，写 `memory.provider: xijian`、`plugins.enabled: [xijian]`，把 token 写进 profile `.env`（0600）而不是 `config.yaml`；profile 名带 `xijian_profile.json` 标记，不覆盖非隙间创建的 profile。DevKit 角色页新增「Hermes Agent 交付」卡片。
- **仍未做**：其他记忆 Provider 迁移适配器、profile 运行时切换、DevKit 内置编辑器嵌入插件页。

## 现状与约束

- 当前 Core 是独立的本地 HTTP/WS 服务：`core/xijian_api/`，带 token 鉴权，端口与 token 写在数据目录的 discovery 文件里。世界模拟、记忆、会话、角色、通话都在这里。
- Hermes 桌面插件是 `~/.hermes/desktop-plugins/<id>/plugin.js`，只允许从 `@hermes/plugin-sdk`、`react`、`react/jsx-runtime` 导入，无构建步骤。可注册 `ROUTES_AREA` 全页、`SIDEBAR_NAV_AREA` 侧栏入口；Python 后端放在 `~/.hermes/plugins/<id>/dashboard/plugin_api.py`，前端用 `ctx.rest` / `ctx.socket` 访问 `/api/plugins/<id>`。
- 外部网页嵌入必须用 SDK 的 `SandboxedFrame`：默认 `sandbox="allow-scripts"`，**opaque origin**，没有 `allow-same-origin`，不能读写宿主 storage、cookie，也不能读 iframe 自己的 localStorage。`siteOrigin` 只对 `https:` 且跨源的地址生效，`http://127.0.0.1` 不适用。
- Hermes 记忆 Provider 目录插件放在 `$HERMES_HOME/plugins/<name>/`，实现 `MemoryProvider`，用 `memory.provider: <name>` 单选启用；同一时间只能有一个外部 Provider，内置 `MEMORY.md` / `USER.md` 始终生效。
- `hermes_cli/memory_provider_migration.py` 只负责「内置 Provider 迁到同名目录插件」，**不提供通用导出/导入 API**。从其它 Provider 迁移必须逐个做适配器。
- `hermes profile` 支持 `create` / `show` / `install` / `export` / `import`。`profiles.create` 的 gateway 契约接受 `soul` 字段，可以直接把人设写进新 profile。当前没有查到「激活某个 profile」的 gateway RPC；桌面端切换 profile 很可能需要重连或用户手动切换，这是人设系统的硬边界。
- 现有 DevKit 是 pywebview 桌面程序：`devkit/main.py` 起本地静态 HTTP，`devkit/api.py` 的 `DevKitApi` 作为 `js_api` 桥，前端调用 `window.pywebview.api.<method>()`。它不依赖 `xijian_api`，也没有 Flask。

## 五个系统的落位

### 1. 世界模拟（保留现有引擎）

世界模拟是「重要！不能有问题」的部分，不做重写，也不塞进插件进程：

- `core/xijian_api/stubs/world_clock.py`、`world_environment`、`npc_thinker`、`world_director`、`economy`、`events` 原样保留。
- 现有 `/v1/xijian/worlds`、`/events`、`/npcs` 等路由作为内部服务 API；插件不复制业务逻辑，只调用。
- 插件侧只做展示与操作：世界列表、时间倍率、暂停、事件流、角色状态。3D 页面通过 WS 收 `world.environment.changed` 等广播。
- 世界服务用 launchd 常驻，随安装器安装；插件或桌面退出不影响世界继续走时。
- 必须补的契约测试：世界时间推进、环境变化广播、tick 在服务重启后的续算、多客户端同时订阅。

### 2. 记忆系统（Hermes Memory Provider）

插件目录：`$HERMES_HOME/plugins/xijian/`

- `__init__.py` 实现 `MemoryProvider`：`name = "xijian"`，`initialize(session_id, **kwargs)` 读当前 profile 的 `config.yaml` / `.env`（`plugins.xijian` 与 `XIJIAN_CORE_TOKEN`）；记忆本身仍由 Core 的 SQLite 记忆库持有，Provider 不另存一份。
- 召回走现有记忆语义：按角色/世界分桶、`visibility` 三档、软删除、时间衰减；`prefetch` 在每轮前返回相关条目，`sync_turn` 在轮后写入。
- 工具面：当前 Provider 暴露 `xijian_memory_search` 与 `xijian_memory_add`；世界读写由同一 profile 注册的 `xijian` MCP 服务器负责（96 个工具，含 5 个世界影响工具）。
- 安装后引导：插件页面检测 `memory.provider`，不是 `xijian` 时显示「切换为隙间记忆」按钮并给出当前 Provider；切换动作写配置并提示重启/重连。内置 `MEMORY.md`/`USER.md` 保持原样，不覆盖。
- 迁移：因为 Hermes 没有通用导出 API，做一个 `importers/` 适配层。
  - 内置记忆：读 `MEMORY.md`、`USER.md` 原文，按段落写入，保留来源标记。
  - 目录 Provider：优先读 `$HERMES_HOME` 下该 Provider 的数据目录；已知结构（honcho、hindsight、supermemory、mem0、openviking、holographic）各写一个适配器，只读不删。
  - 未知 Provider：提供 Markdown/JSON 导入，不声称能自动解析。
  - 迁移前备份到 `$HERMES_HOME/memory/xijian/imports/<时间戳>/`，支持 dry-run 计数与回滚标记。
- 局限要写进 UI：一次只能启用一个外部 Provider；切走之后隙间召回不生效，但数据仍留在自己的存储里。

### 3. 3D 实时聊天、动作、场景

- 桌面插件注册全页 `/xijian`，侧栏入口「隙间」。页面用 `SandboxedFrame` 嵌入 3D 舞台，不把 three.js/VRM 塞进插件主文档，避免和 Hermes UI 的 React/样式互相污染。
- 舞台页由世界服务提供（`http://127.0.0.1:<port>/stage?...`）。opaque origin 下：
  - 不能读 localStorage，所以 token 不能走 localStorage；用插件后端签一次性 ticket，舞台用 ticket 换短时效 token，或者由插件父页面 `postMessage` 传入。
  - `fetch` 的 `Origin` 是 `null`，世界服务的 CORS 必须明确允许 `null` 且只允许本地回环，不能用 `*` + cookie。
  - 页面隐藏时暂停渲染循环（`document.visibilityState`），避免 8GB 机器上 WebGL 常驻吃 GPU。
  - 断线、无模型、WebGL 不可用时保留卧室场景与姓名条，不显示空画布。
- 聊天输入仍走 Hermes 原生 composer；插件把 `host.onEvent` 的 turn/assistant 文本事件转发给舞台，舞台只负责表情、口型、动作和字幕。
- 3D 场景资源（VRM、动作、贴图）继续由世界服务静态托管；模型上传入口放角色页，不经过插件主进程。

### 4. 人设系统（每个角色一个 profile）

- 角色表保留在隙间服务里；每个角色绑定一个 Hermes profile 名（`xijian-<slug>`），创建时调 `profiles.create`，`soul` 由角色人设、说话风格、世界设定拼出。
- profile 里只放 Hermes 需要的东西：`SOUL.md`、模型/工具配置、可能的技能；3D 资产与角色 id 映射放世界服务，不放 profile 里。
- 会话使用该 profile 下的 Hermes 会话；插件不自行维护聊天记录，只存「角色 → profile → 当前 session」映射。
- 已知边界：没有查到运行时激活 profile 的 gateway RPC。第一版让用户在 Hermes 顶栏切换 profile，插件页面显示「当前正在对话的 profile」并给出跳转；如果后续 Hermes 提供 profile 激活接口，再改成点角色自动切换。
- 删除角色时默认只解绑 profile，不自动删 profile；删除 profile 必须用户明确确认。

### 5. DevKit

- 保留现有 HTML UI，不重写编辑器。把 `DevKitApi` 的公开方法映射成插件后端的 HTTP 路由（`/api/plugins/xijian/devkit/<method>`），前端加一层 30 行的 `window.pywebview.api` shim，改为 `fetch` 调用；或者由世界服务提供 DevKit 静态页并用同样的桥。
- DevKit 页面用 `SandboxedFrame` 或独立路由；文件选择、保存走插件后端，不依赖 pywebview 的本地文件对话框。
- 冻结包去掉 pywebview / py7zr 依赖，只在插件后端按需保留解包库。
- 分期迁移：先接世界/角色/记忆编辑器（数据都在服务里），动作和模型编辑器后接；旧 DevKit 桌面版并行保留一个版本，确认不丢功能后再删。

## 目标结构

```
~/.hermes/desktop-plugins/xijian/plugin.js        # 页面、侧栏、3D iframe、状态卡
~/.hermes/plugins/xijian/__init__.py              # MemoryProvider
~/.hermes/plugins/xijian/dashboard/plugin_api.py  # 插件后端：状态、迁移、profile、DevKit 桥
~/.hermes/plugins/xijian/plugin.yaml
~/Library/Application Support/XiJian/             # 世界服务数据与模型资产
```

世界服务保持现安装器的 `~/Library/Application Support/XiJian/Core` 与 launchd 配置，插件只通过 discovery 文件找端口和 token。

## 分期与验收

### 阶段 0：冻结与契约（1 天）

- 冻结 v2.1.1；把世界服务需要的路由、WS 事件、discovery 格式写成契约表。
- 验收：契约表覆盖插件要用的每个端点；当前 2798 条 Core 测试仍绿。

### 阶段 1：记忆 Provider 单独可用（2 到 3 天）

- 在 `plugins/xijian/` 实现 `MemoryProvider`、本地存储、prefetch/sync、工具；先用临时 `HERMES_HOME` 跑通 `MemoryManager`。
- 验收：假 Provider 之外的真实 `MemoryManager` 能召回；`memory.provider: xijian` 生效；重启后数据还在；不污染内置 `MEMORY.md`。

### 阶段 2：世界服务插件页面（2 天） — 已落地（2026-12-18）

- 桌面插件 `plugin.js` 注册 `/xijian` 与侧栏入口；`SandboxedFrame` 加载舞台；一次性 ticket + CORS `null` 验证通过。
- 验收：桌面端打开页面能看到 3D 卧室；聊天一轮后舞台收到文本/口型事件；页面隐藏后帧率停止；无模型时仍有房间。
- 落地位置：`integrations/hermes/memory/xijian/desktop/plugin.js`、`dashboard/{manifest.json,plugin_api.py}`；Core `/stage` 页与 `/v1/xijian/plugin/stage-ticket`；DevKit 创建 profile 时把 `plugin.js` 复制到 `$HERMES_HOME/desktop-plugins/xijian/`。真实 Hermes 桌面 app 内的加载仍需在桌面端实机确认（本机仓库缺 Node 依赖，未起 Electron）。

### 阶段 3：人设 profile（1 到 2 天）

- 角色创建/同步 profile；`SOUL.md` 生成；profile 列表与绑定展示。
- 验收：新角色生成 profile，`hermes profile show` 能看到 soul；用户切到该 profile 对话，记忆 Provider 能按角色召回。

### 阶段 4：记忆迁移（2 到 4 天，取决于适配 Provider 数量）

- 内置文件导入 + 已知 Provider 适配器 + 未知格式手动导入；dry-run、备份、计数。
- 验收：至少内置记忆完整导入；每个适配器有固定样例数据的单测；不修改源 Provider 数据。

### 阶段 5：DevKit 迁入（3 到 5 天）

- `DevKitApi` HTTP 化、前端 shim、页面接入；按编辑器逐个核对功能。
- 验收：世界、角色、记忆编辑器在插件里完成创建/修改/保存；旧桌面版仍可打开同一份数据。

## 风险与未验证

| 风险 | 现状 | 处理 |
|---|---|---|
| SandboxedFrame opaque origin | 文档明确无 allow-same-origin | 一次性 ticket、CORS 只允 null + 本地、不用 localStorage；阶段 2 先做最小探针 |
| profile 运行时切换 | 未查到激活 RPC | 第一版让用户在 Hermes 顶栏切，插件只显示绑定；后续查 gateway 方法再自动化 |
| 记忆 Provider 单选 | Hermes 同时只启用一个外部 Provider | 迁移后 UI 明确显示当前 Provider；切走不删数据 |
| 记忆导入没有通用 API | `memory_provider_migration` 只处理同名目录插件重装 | 按 Provider 写适配器，未知格式只做手动导入 |
| 世界服务生命周期 | 插件后端随 Hermes 启停，不适合长跑 tick | 继续用 launchd 常驻 Core，插件只调 API |
| 双 WebGL 上下文 | Hermes 页面 + iframe 各占一个 | iframe 隐藏即暂停；只保留一个舞台实例 |
| DevKit 功能面广 | 9 个编辑器、API 方法多 | 分期接入，世界/角色/记忆先做，动作/模型后做 |

## 不做什么

- 不把世界模拟改写成 JS 或塞进 Hermes 插件后端。
- 不重写 Hermes 的聊天、上下文、会话系统。
- 不删除现有 v2 WebUI；插件形态跑通前，它是可回退的正式入口。
- 不宣称能自动导入任意记忆 Provider；只做有适配器的和手动导入。
