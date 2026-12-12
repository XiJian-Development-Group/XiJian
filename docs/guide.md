# 隙间 v2 架构落地指南

配套 `docs/design_v2.md`（下称「设计」）。本文只讲怎么动手：开工前读什么、遵守什么约定、有哪些坑、每阶段怎么验证、什么绝对不能做。

设计里的 15 个落地步骤在本文合并成 6 个阶段，每个阶段不超过 5 个文件、能独立验证。

---

## 0. 开工前必读

按顺序读，读不完不要动手。

| 文件 | 行区间 | 为什么读 |
|---|---|---|
| `docs/design_v2.md` | 全文 | 本次要实现的东西 |
| `docs/architecture-v2.md` | 全文（93 行） | 外壳层约束：无构建步骤、只绑 127.0.0.1、cookie 会话 |
| `docs/Dev. Function List功能清单v2.md` | 87-275（A1 记忆） | 记忆的验收标准与数据模型 |
| 同上 | 344-543（A3 角色与状态） | 角色九张表的规格 |
| 同上 | 543-906（A4 世界） | 事件 / NPC / 场景 / 经济的规格 |
| 同上 | 1434-1593（C2 角色创建） | 对话风格参考（§C2.7）、3D（§C2.8）、动作（§C2.9）的规格 |
| `docs/维护教程.md` | 47-61 | 维护红线，违反会被打回 |
| 同上 | §8 文档同步规则 | 改行为必须同步哪些文档 |
| `core/xijian_api/store.py` | 1-60、217-300 | `DictDB` 的写透缓存语义。**不读这个会写出丢数据的代码** |
| `core/xijian_api/stubs/state.py` | 135-230、289-370 | 全部桶的清单与 `reset_for_testing` 的重置顺序。新增桶必须同时改这两处 |
| `core/xijian_api/stubs/characters.py` | 83-127、280-330 | 角色记录与模型记录的现有形状（设计 §5.3 要改这里） |
| `core/xijian_api/stubs/memory.py` | 345-365、588-672 | 软删除现状与召回打分公式 |
| `core/xijian_api/stubs/chat.py` | 479-575、772-891 | 上下文注入与召回管线。**这是最脆的文件，改之前完整读一遍** |
| `core/xijian_api/stubs/events.py` | 246-290、670-770、1139-1250 | 触发器、触发流程、tick 流程 |
| `core/xijian_api/stubs/npcs.py` | 774-878 | NPC tick 现状（确认「不思考」这个断言） |
| `core/xijian_api/routes/__init__.py` | 全文 | 新增路由模块要加进 `_OPTIONAL_ROUTE_MODULES` |
| `core/tests/conftest.py` | 1-80、149-200 | 环境变量隔离与 `_reset_state` 自动夹具。新增后台线程开关必须在这里置 0 |
| `webui/assets/api.js` | 全文（242 行） | 前端 API 客户端形状 |
| `webui/assets/app.js` | 25-100、148-185、1260-1340、1836-1880 | 全局 state、视图切换、发送流程、WS 事件处理 |

---

## 1. 代码约定

以下全部是从仓库实际代码读出来的，不是通用建议。

### 1.1 Python 注释与文档

**双语 docstring 是硬约定。** 每个模块、每个公开函数都有英文 + 中文双语文档字符串，多数还有逐段对照的双语行内注释。示例见 `core/xijian_api/app.py:1-22`、`core/xijian_api/store.py:1-40`。新增代码照此写，不要只写中文或只写英文。

模块 docstring 要写「为什么这样设计」和「刻意不做的事」，不只写「做了什么」。范本：`core/xijian_api/stubs/world_director.py:1-21`、`core/xijian_api/stubs/speech_style.py:1-21`。

### 1.2 分层

| 层 | 位置 | 规则 |
|---|---|---|
| 路由 | `core/xijian_api/routes/*.py` | 只做「解析请求 → 调存根 → `jsonify`」。业务规则一行都不许写在路由里 |
| 存根 | `core/xijian_api/stubs/*.py` | 全部业务规则与状态读写 |
| 状态 | `core/xijian_api/stubs/state.py` | 只声明桶，不写业务 |

路由里 `from xijian_api.stubs import xxx as xxx_stub` 是固定写法（见 `routes/xijian_characters.py:29-32`）。

### 1.3 状态读写

```python
# 读：返回缓存里同一个 dict 对象，可原地改
record = state.characters.get(character_id)
record["field"] = "x"          # 只改内存
state.characters[character_id] = record   # 显式赋值才落盘
```

存根里大量 `record["x"] = y` 之后**没有**再赋值，靠的是「同一个 dict 对象 + 后续某处显式写」。改动这类代码时，先确认写入路径是否真的落盘。不确定就显式 `state.xxx[key] = record`。

**新增 DictDB 桶必须改三处**，漏一处测试会挂：
1. `state.py` 里 `bucket("name")` 声明
2. `state.py` 的 `_all_dictdb` 列表（`state.py:307-335`）
3. `state.py` 末尾的 `__all__`（`state.py:367-370` 是 `locals()` 推导，声明了就自动进去）

### 1.4 错误处理

路由层抛 `ApiError`，签名见 `core/xijian_api/errors.py:92`：

```python
raise ApiError(404, "character not found", "not_found_error", code="character_not_found")
raise ApiError(400, "`content` is required", "invalid_request_error",
               code="missing_content", param="content")
```

第二参数是给人看的英文消息，第三参数是 `type_`，`code` 是机器可读码，`param` 指向出错的字段。**`code` 必须稳定**，前端与测试都依赖它。

### 1.5 分页

列表端点一律 `jsonify(paginate(items).to_dict())`，`limit` 默认 20、上限 100，`order` 默认 `asc`（`core/xijian_api/pagination.py:9-11`）。

### 1.6 ID 与时间

- ID：`core/xijian_api/utils/ids.py` 里加 `gen_xxx_id()`，统一 `gen_id(prefix)`（`:59`），格式 `前缀_<12 hex>`。新资源要新前缀。
- 时间：`from xijian_api.utils.time import now_ts`，epoch 秒。不要用 `time.time()`。

### 1.7 后台线程

新调度器必须提供（照 `character_state.py:1051-1143` 抄）：

```python
_TICK_ENV_FLAG = "XIJIAN_XXX"          # 置 "0" 关闭
_TICK_INTERVAL_ENV_FLAG = "XIJIAN_XXX_SECONDS"
_TICK_LOCK = threading.Lock()
_TICK_STOP = threading.Event()

def start_xxx() -> dict: ...           # 返回 {"started": bool, ...}
def stop_xxx() -> dict: ...
def xxx_status() -> dict: ...
def seed_default() -> None: ...        # 挂到 stubs/__init__.py 的 seed_all
def reset_for_testing() -> None: ...
```

并且必须在 `core/tests/conftest.py:44-71` 那一段加一行 `os.environ.setdefault("XIJIAN_XXX", "0")`。**漏了这行，测试会随机挂**。

### 1.8 WS 广播

```python
from xijian_api.routes.ws_routes import publish_event
publish_event("world.environment.changed", {"world_id": wid, "weather": "rain"})
```

尽力而为，失败静默（`events.py:485-521` 是范本）。**不要为了广播失败而抛异常或回滚业务**。

### 1.9 存根模块的标准函数集

每个存根模块都提供（照 `characters.py` / `worlds.py` / `npcs.py`）：

```
seed_default() / reset_for_testing()
create / get / list_all / list_for_world / update / delete
_validate_xxx()  私有校验，返回归一化值或抛 XxxError(ValueError)
```

校验失败抛模块自己的 `XxxError(ValueError)`（如 `WorldError`、`POIError`、`NPCError`、`TravelModeError`），路由层转 `ApiError(400, ...)`。

### 1.10 输入归一化

**永远不要把请求体原样存进记录。** 白名单键 + 逐字段归一化。范本：
- `characters._normalise_speech_style`（`characters.py:61-80`）：只收认识的键，非 dict 当没配置
- `memory_config._normalise` + `_FIELD_BOUNDS`（`memory_config.py:56-96`）：每字段 `(_cast, lower, upper)`，非法值回默认
- `world_director.parse_directive`（`world_director.py:72-108`）：认不出的键丢掉，越界夹回，非 JSON 放弃整轮

### 1.11 测试写法

- 文件放 `core/tests/test_<主题>.py`，用 `client` / `auth_headers` / `app` 夹具（`conftest.py:297-330`）。
- `_reset_state` 是 autouse，每个测试前清全部桶并重新播种（`conftest.py:149`），所以测试里可以随意造数据。
- 纯函数直接测：`speech_style` / `memory.compute_decay_score` / `character_state.compute_target_status` / `pois._validate_kind` 都有先例。
- 时间相关测试传 `now=` 参数，不要 sleep。范本：`memory.compute_decay_score(entry, now=...)`、`events.tick_world(world_id, now=...)`。
- 需要确定性随机时用哈希而非 `random`：`events._stable_hash_unit`（`events.py:339`）、`economy.attempt_theft` 用 `(npc_id, world_id, time-bucket)` 哈希。

### 1.12 前端约定

- 原生 ES Module，`import` 相对路径带 `.js` 后缀（`app.js:5` `import { connectRealtime } from "./realtime.js"`）。
- DOM 构造统一走 `views.js` 的 `el(tag, props, ...children)`（`views.js:10`），不要拼 `innerHTML` 字符串（唯一例外是 Markdown 渲染 `renderMarkdown`，它自己转义）。
- 浮层用 `<dialog>` + `showModal()`（`views.js:74-215` 的 `openForm` / `confirmSheet`）。
- 用户可见文案是中文原文，英文译文另放 `webui/assets/locale.en.js`。改文案要同时改 `locale.en.js`，否则 `i18n.test.mjs` 挂。
- CSS 变量在 `app.css:5-53`，深浅色两套。新增颜色走变量，不要写死色值。
- 前端测试：`node --test webui/tests/`，用 `node:test` + `node:assert/strict`。

---

## 2. 已知坑

### 2.1 存储与状态

**坑 1：`DictDB` 读返回同一对象，原地改不落盘。**
`store.py:19-36` 明确说明这是为了兼容现有存根的 `record["field"] = x` 写法。新代码要么改完显式 `state.bucket[key] = record`，要么走存根的 `update()`。读 `store.py:1-60` 再动手。

**坑 2：线程本地连接 + 新线程可能连到没有表的新库。**
`store.py:257-281` 的 `_execute` 遇到 `no such table` 会重试一次建表。跨线程写新桶时不要绕过 `DictDB` 直接拿 `sqlite3.connect`。

**坑 3：单行 JSON 损坏不该删整个库。**
`store.py:282-322` 的 `_load_all` 遇到坏 JSON 只记 WARNING 跳过，绝不重命名 / 删库。新增桶时保持同样姿态。

**坑 4：`state.reset_for_testing` 里模型桶单独重播种。**
`state.py:348-359`：`models` 不在 `seed_all` 里，靠 `routes.models.seed_default_models()`。新增这类「导入时有副作用」的模块时要意识到这点。

**坑 5：测试数据目录是临时目录。**
`conftest.py:29` 把 `XIJIAN_DATA_DIR` 指到 `tempfile.mkdtemp()`。**任何写 `~/Library/Application Support/XiJian` 的代码都会污染真实用户数据**。涉及 packs / migration 的测试必须用 `_set_paths_for_test`（`docs/维护教程.md` FAQ 末条）。

### 2.2 记忆

**坑 6：软删除的条目仍然参与召回。**（设计 §3.2 缺口 4）
`memory.delete()` 只写 `deleted_at`（`memory.py:359-365`），而 `list_all` / `search` / `recall_search` / `load_context` / `consolidate` 全部不检查 `deleted_at`。**现在删一条记忆，角色下一轮还会想起它。** 修的时候五个函数都要加过滤，别只改一个。

**坑 7：`SOFT_DELETE_RETENTION_SECONDS` 在 docstring 里被提到，代码里不存在。**
`memory.py:351` 的 docstring 引用了这个常量，但模块里没有定义，也没有清理作业。别以为它存在。

**坑 8：`archived` 与 `deleted_at` 是两套语义。**
`archived` 有 `archived_reason`（`duplicate` / `faded`），`consolidate` 产生（`memory.py:716-737`）。`deleted_at` 是用户删除。两套都要过滤，且归档不等于删除（设计 §3.8 明确不删）。

**坑 9：衰减计算顺序不能反。**
`reinforce`（`memory.py:406-429`）的顺序是「先按当前时钟结算强度 → 再回补 → 最后把 `last_access_at` 拨到现在」。顺序反了 Δt 归零，回补变成重置。

**坑 10：`consolidate` 结算时必须同时拨时钟。**
`memory.py:693-695` 解释了为什么：只降 `decay_score` 不动 `last_access_at`，下次会拿新基准再衰减一遍，同一段时间算两次。

**坑 11：嵌入是 best-effort，绝不能阻塞写入。**
`memory._try_embed`（`memory.py:159-180`）整个包在 `try/except Exception` 里，失败返 `(None, None)`。新增任何调嵌入的路径都保持这个姿态。

**坑 12：余弦相似度长度不等直接返 0，静默退化。**
`memory.py:503-504`。换嵌入模型后老条目全部命中不了，没有任何告警。这是设计 §3.5 要解决的。

**坑 13：`_estimate_tokens` 是字符数除 4。**
`memory.py:1033` 的 `_CHARS_PER_TOKEN = 4`。对中文低估。不要把它当真实 tokenizer 用。

**坑 14：`consolidate` 作业状态在模块级 dict，重启即丢。**
`memory.py:680` 的 `_consolidate_jobs`。

### 2.3 角色

**坑 15：`chat.py` 读的角色字段，`characters.create/update` 不存。**（设计 §5.1，最重要的一条）
`chat.py:520-558` 读 `description` / `language_style` / `assigned_world`，`characters.py:83-127` 的 `create` 与 `update` 都不保存这三个字段。只有 `devkit.py:218-224` 与 `packs.py:461-467` 导入的角色带。**所以通过 API 建的角色，聊天时语言风格永远空、永远「未绑定世界」。**

**坑 16：`characters.get_state()` 的 `affection` / `mood` / `recent_memory_summary` 是硬编码。**
`characters.py:180-184` 写死 `affection: 50`、`mood: "neutral"`，`recent_memory_summary` 是模板字符串。这是 v1 兼容层，不要以为它是真状态。真状态在 `character_state.summary()`。

**坑 17：`update_state` 在 `protection_enabled=False` 时整体拒绝。**
`characters.py:225-226` 返 `("protection_disabled")`，路由转 403（`routes/xijian_characters.py:268-270`）。测状态写入时先确认保护开关。

**坑 18：资源表的 `update_voice` 白名单漏字段。**
`characters.py:573-583` 只收 `name` / `profile_ref` / `tags`，`engine` / `voice_ref_path` / `params_json` / `is_default` 传了不生效，且 `is_default` 不会清其他（`create_voice` 会，`:539-542`）。

**坑 19：动作表缺规格字段。**
`characters.py:478-493` 的 `create_motion` 只有 `name` / `animation_ref` / `tags`，规格里的 `duration_ms` / `trigger_tags` / `priority` 全缺。

**坑 20：`rig_meta` 什么都收。**
`characters.py:316` 的 `payload.get("rig_meta")` 不校验结构。

**坑 21：`auto_load_active_models` 只在 `seed_demo_data=True` 时跑。**
`stubs/__init__.py:88-92` 把它放在 `if seed_demo_data:` 块里，而 `config.toml` 的 `features.seed_default_data = false`。生产环境不会自动加载。

**坑 22：语感后处理在路由层，不在存根层。**
`routes/chat.py:40-57` 的 `_apply_speech_style`。所以直接调 `chat_stub.complete()` 的代码（导演 `world_director._ask_model`、NPC 思考器）**不会**经过语感后处理。这是刻意设计，不是 bug。

**坑 23：`get_generation_references` 的 `asset_kind` 两个键都读。**
`characters.py:396` 同时接受 `asset_kind` 与 `kind`，但 `set_asset_cache`（`:696-709`）只写 `character_id` / `asset_key` / `data` / `mime_type` / `cached_at`，**`asset_kind` 根本不写**。所以 `pose_image` / `texture` 分支永远拿不到，兜底到 active model 的贴图。

### 2.4 世界

**坑 24：天气词表有两套，不互通。**
`world_environment.DEFAULT_WEATHER = "sunny"`（`:41`）不在导演的 `WEATHER_VALUES = ("clear","cloudy","overcast","rain","storm","snow","fog","windy")`（`world_director.py:40`）里。导演写 `clear`，前端按 `sunny` 渲染就落空。统一到八个值，`sunny` 归一为 `clear`。

**坑 25：世界没有 `description` 字段，但导演在读它。**
`world_director.py:119` 的 `world.get('description')` 永远 `None`（`worlds._default_record` 没有这个键）。

**坑 26：`time_of_day` 不会自己走。**
`world_environment.py` 没有任何 tick。只有导演每 300s 可能改一次。没人跑导演，时间永远停在 12:00。

**坑 27：NPC tick 不思考。**
`npcs.tick_world`（`:774-878`）只调档位、压预算、写 `last_think_at` 与日志。docstring 自己写着「it does not spawn threads or talk to the LLM」。`apply_npc_state_effect`（`:621`）存在但没人调用它推进行为。

**坑 28：世界事件不影响主角色。**
`events.fire_event`（`:700-725`）只给 `affected_npcs` 写记忆、`affects_user` 写一条 `character_id=None` 的记忆。**绑定该世界的主角色不在 `affected_npcs` 里时，什么都收不到。**

**坑 29：导演历史不落盘。**
`world_director.py:47` 的 `_STATE` 是模块级 dict，进程重启即丢。`GET /v1/xijian/worlds/<id>/director` 拿不到历史。

**坑 30：导演决策记录有 `raw` 截断。**
`world_director.py:161` 的 `raw[:400]`。调试时别指望看到完整模型输出。

**坑 31：风暴节流是「高优先级胜出」，不是先到先得。**
`events.py:1232-1245`：同 tick 多个命中时按 `priority` 降序，只发第一个，其余标 `lost_priority_race`。改优先级会影响已有测试。

**坑 32：过载恢复窗口内候选直接丢弃，不进冷却。**
`events.py:1205-1216`。这是刻意设计（注释引用了 `docs/notes.md`），不要改成入冷却队列。

**坑 33：世界重置是两步。**
`worlds.preview_reset` 发 token（TTL 60s），`confirm_reset` 才真清（`worlds.py:126`、`:476-582`）。不要做成一步。

**坑 34：`MAX_WORLDS = 3`。**
`worlds.py:134`。创建第 4 个会抛 `WorldError`。

### 2.5 聊天管线（最脆的文件）

**坑 35：`chat.py` 2000 行，三个管线互相抢占。**
`complete()`（`:1686`）里的顺序是：`_guard_character_dialogue` → `_check_input_safety` → **MCP tools 管线优先** → recall 管线 → 普通路径（`:1745-1830`）。功能清单 §A2 的 MCP 管线包含 `memory_recall` 工具，所以两个都开时 tools 管线吃掉 recall。改顺序前先读 `chat.py:1741-1756` 的注释。

**坑 36：`stream_chunks` 在有 recall / tools 时退化成非流式。**
`chat.py:1941-1956`：先调 `complete()` 跑完整个管线，再 `_response_to_stream` 重放成 chunk。所以**首字节延迟 = 完整管线耗时**。设计 §5.4 注入对话风格样例会加重这个延迟，注意预算。

**坑 37：`_inject_character_context` 只在 recall 管线路径被调用。**
`chat.py:1762` 是唯一调用点，在 `if _should_enable_recall(xijian):` 块内。走 tools 管线或普通路径时**角色上下文不注入**。新增注入块时要考虑三条路径。

**坑 38：`_guard_character_dialogue` 在最前面，健康 ≤ 0 直接 400。**
`chat.py:1719`。任何新入口都要调它。

**坑 39：引用审查 `block` 会重生成最多 2 次。**
`_MAX_REGENERATE_ATTEMPTS = 2`（`chat.py:769`），每次追加一段系统提示（`:847-853`）。最多 3 次后端调用。设计 §3.7 的重要性打分要利用这个信号。

**坑 40：`_record_dialogue_memory` 同步写记忆。**
`chat.py:1595-1637`，在 `complete()` 返回前同步调 `memory_stub.record_dialogue`，会触发同步嵌入。设计 §3.7 要把它改成异步入队。

**坑 41：`recall_search` 的 `bump_access=True` 是默认值。**
`memory.py:595`。只读查询要显式传 `False`，否则会改 `access_count` 与 `last_access_at`，污染衰减。

### 2.6 WebUI

**坑 42：`api.js` 有 `createSession` / `appendMessage`，但没人调用。**
`api.js:98-107` 定义了它们，`app.js` 里零引用。会话只在 localStorage（`app.js:28-29`、`:69-76`），保留最近 60 条。

**坑 43：`streamChat` 硬编码 `world_id: null`。**
`api.js:176`。世界上下文永远不从前端传。

**坑 44：会话没有 `character_id`，服务端不知道会话属于谁。**
`stubs/sessions.py:19-27` 的记录只有 `id` / `title` / `messages` / 时间戳。`app.js` 把 `characterID` 存在浏览器侧。

**坑 45：WS 只处理三种事件。**
`app.js:1846-1877` 认 `auth.ok` / `character.initiated_action` / `character.state.changed`，其余丢弃。

**坑 46：`messageNode` 用 `innerHTML` 渲染 Markdown。**
`app.js:258` 的 `body.innerHTML = renderMarkdown(text)`。`markdown.js` 自己转义（测试里有 `raw html is escaped` 用例），所以安全，但**不要绕过 `renderMarkdown` 直接塞 HTML**。

**坑 47：`i18n.js` 靠 DOM 文本节点匹配替换。**
`i18n.js:1-6` 的注释说明：中文是源文案，按原样匹配译文表，渲染后扫 DOM。动态生成的文字要落在 `SKIP_SELECTORS`（`:11-22`）之外才会被翻译。用户内容必须落在 `SKIP_SELECTORS` 之内。

**坑 48：角色详情只写三个字段。**
`views.js:825-831` 的 `save` 只 PATCH `display_name` / `persona_doc` / `default_emotion`。

**坑 49：视图切换靠 `section.hidden`，不是路由。**
`app.js:148-185`。没有 URL 状态，刷新回到 chat。设计 §2.7 要加 hash 路由。

**坑 50：`webui/` 没有 `package.json` 声明 module 类型。**
跑 `node --test webui/tests/` 会出 `MODULE_TYPELESS_PACKAGE_JSON` 警告（实测确认）。不影响结果，但噪音。可以在 `webui/package.json` 加 `{"type": "module"}` 消掉——注意这会改变该目录下 `.js` 的解析方式，加之前确认没有 CommonJS 文件。

### 2.7 环境（实测）

**坑 51：这台机器上 `xijianBase` conda 环境不存在。**
`docs/维护教程.md` 与 `AGENTS.md` 都要求用 `/opt/anaconda3/envs/xijianBase/bin/python`。实测 `/opt/anaconda3/` 不存在，`conda` 命令也不在 PATH。可用的 Python：
- `/Applications/ServBay/bin/python3` = 3.13.18，有 `pytest 9.2.0`，**没有 flask**
- `/opt/homebrew/bin/python3` = 3.14.9，**没有 flask**

**所以现在 `pytest` 跑不起来**（`conftest.py` 导入 `xijian_api` → `app.py` → `flask` 失败）。动手实现之前必须先解决环境：`core/scripts/dev.sh` 里有完整的 conda 检测与创建逻辑（`dev.sh:304-344`），或手动 `python3 -m venv core/.venv && core/.venv/bin/pip install -e "core[test]"`。`AGENTS.md` 说 `build.sh` 硬编码 `/opt/anaconda3/envs/xijianBase/bin/python`，不换环境就跑不了 `build.sh`。

**坑 52：`node --test webui/tests/` 实测可用。**
node v26.13.0，11 个用例全绿，79ms。

---

## 3. 阶段与验证命令

环境就绪后（坑 51）再开始。每个阶段结束时命令必须全绿。

设 `PY` 为可用的 Python 解释器（`/opt/anaconda3/envs/xijianBase/bin/python` 或 `core/.venv/bin/python`）。

### 阶段 0：环境（前置，不改代码）

```bash
# 确认解释器能导入 flask
$PY -c "import flask, flask_sock, pytest; print('ok')"
# 期望：ok

# 确认测试套件基线全绿（不绿先查原因，不要开始改）
cd core && $PY -m pytest tests/ -q
# 期望：末尾 "passed"，0 failed

# 前端基线
cd .. && node --test webui/tests/
# 期望：ℹ pass 11 / ℹ fail 0
```

### 阶段 1：角色主记录字段断层（设计步 1）

改 2 个文件：`core/xijian_api/stubs/characters.py`、`core/xijian_api/routes/xijian_characters.py`。

```bash
# 字段可写
cd core && $PY -m pytest tests/test_xijian_characters.py -q
# 期望：passed，且新增用例断言 PATCH 带 description/language_style/assigned_world 后 GET 能读回

# 绑定世界校验
$PY -m pytest tests/test_xijian_characters.py -q -k "world"
# 期望：assigned_world 指向不存在的世界时 400，code=world_not_found

# 回归：devkit / packs 导入的角色不受影响
$PY -m pytest tests/test_xijian_devkit.py tests/test_xijian_packs.py -q
# 期望：passed

# 静态确认三个字段进了 create 与 update 的白名单
grep -n "description\|language_style\|assigned_world\|avatar_url\|current_poi_id" xijian_api/stubs/characters.py
# 期望：在 create() 的 record 与 update() 的 key 元组里都能看到
```

### 阶段 2：记忆软删除与可见性（设计步 2）

改 1 个文件：`core/xijian_api/stubs/memory.py`。

```bash
cd core && $PY -m pytest tests/test_xijian_memory.py tests/test_xijian_memory_decay.py tests/test_memory_human_like.py -q
# 期望：passed

# 关键回归：软删后不进召回（这条现在会失败，改完必须过）
$PY -m pytest tests/test_xijian_memory.py -q -k "deleted or soft"
# 期望：passed

# 上下文装载回归
$PY -m pytest tests/test_xijian_load_context.py -q
# 期望：passed

# 静态确认五个函数都加了 deleted_at 过滤
grep -n "deleted_at" xijian_api/stubs/memory.py
# 期望：list_all / search / recall_search / load_context / consolidate 各自的过滤条件里都有

# 静态确认常量已定义
grep -n "^SOFT_DELETE_RETENTION_SECONDS" xijian_api/stubs/memory.py
# 期望：有一行定义（现在没有）
```

### 阶段 3：会话服务端持久化（设计步 3）

改 3 个文件：`core/xijian_api/stubs/sessions.py`、`core/xijian_api/routes/xijian_sessions.py`、`webui/assets/{api.js,app.js}`。

```bash
# 会话路由目前没有专属测试文件，先用 -k 过滤跑相关用例
cd core && $PY -m pytest tests/ -q -k "session"
# 期望：passed（当前命中 test_xijian_chat_sync.py 等含 session 的用例）

# 本阶段需新建 tests/test_xijian_sessions.py，覆盖列表 / 单读 / 改标题 / 删单条 / 导出
$PY -m pytest tests/test_xijian_sessions.py -q
# 期望：passed

# 静态确认路由模块在注册表里
grep -n "xijian_sessions" xijian_api/routes/__init__.py
# 期望：在 _OPTIONAL_ROUTE_MODULES 元组里

# 前端
cd .. && node --test webui/tests/
# 期望：ℹ fail 0

# 静态确认 app.js 不再把会话只写 localStorage
grep -n "createSession\|appendMessage\|listSessions" webui/assets/app.js
# 期望：有调用（现在零引用）
```

### 阶段 4：对话风格参考（设计步 4、5）

改 3 个文件：`core/xijian_api/stubs/dialogue_style.py`（新）、`core/xijian_api/stubs/state.py`、`core/xijian_api/stubs/chat.py`。动作库扩字段与声音路由补全放同一阶段（`characters.py`、`routes/xijian_characters.py`），共 5 个文件。

```bash
cd core && $PY -m pytest tests/test_speech_style.py tests/test_xijian_characters.py tests/test_xijian_character_resources.py tests/test_xijian_a31_a32.py -q
# 期望：passed

# 新增
$PY -m pytest tests/test_dialogue_style.py -q
# 期望：passed，含三档预算、reviewed=False 不注入、enabled=False 不注入

# 回归聊天管线（chat.py 是最脆的文件）
$PY -m pytest tests/test_xijian_recall_pipeline.py tests/test_xijian_chat_a12_a32.py tests/test_xijian_chat_mcp_gate.py tests/test_chat_sync.py tests/test_chat_stream_sse.py tests/test_chat_stream_ndjson.py -q
# 期望：passed

# 静态确认新桶进了三处
grep -n "character_style_profiles" xijian_api/stubs/state.py
# 期望：bucket 声明 + _all_dictdb 列表里各一处

# 静态确认动作字段补齐
grep -n "duration_ms\|trigger_tags\|priority" xijian_api/stubs/characters.py
# 期望：create_motion 的 record 与 update_motion 的白名单里都有
```

### 阶段 5：世界时钟、环境、NPC 思考（设计步 6、7、8）

分两批，每批不超过 5 个文件。

**批 A**：`world_environment.py`、`world_director.py`、`stubs/__init__.py`、`conftest.py`，加新文件 `stubs/world_clock.py`。

```bash
cd core && $PY -m pytest tests/test_world_director.py tests/test_xijian_worlds.py tests/test_xijian_npcs.py -q
# 期望：passed

# 天气词表统一
grep -n 'DEFAULT_WEATHER' xijian_api/stubs/world_environment.py
# 期望：值是 "clear"，不是 "sunny"

# 时钟推进
$PY -m pytest tests/test_world_clock.py -q
# 期望：passed，含跨日、季节、paused 不推进

# 静态确认新开关进了 conftest
grep -n "XIJIAN_WORLD_CLOCK\|XIJIAN_ENV_SIM" tests/conftest.py
# 期望：各有一行 setdefault(..., "0")
```

**批 B**：`stubs/npc_thinker.py`（新）、`stubs/npcs.py`、`stubs/events.py`、`stubs/world_director.py`。

```bash
cd core && $PY -m pytest tests/test_xijian_npcs.py tests/test_xijian_events.py tests/test_xijian_pois.py tests/test_xijian_economy.py tests/test_xijian_plot.py tests/test_xijian_plot_scheduler.py -q
# 期望：passed

# NPC 思考白名单与降级
$PY -m pytest tests/test_npc_thinker.py -q
# 期望：passed，含非 JSON 放弃、超时放弃、降级静态动作

# 主角色受事件影响
$PY -m pytest tests/test_xijian_events.py -q -k "character"
# 期望：passed

# 静态确认开关
grep -n "XIJIAN_NPC_THINK" xijian_api/stubs/npc_thinker.py tests/conftest.py
# 期望：两处都有
```

### 阶段 6：向量索引与引用落库（设计步 10、11、12）

改 `core/xijian_api/memory/vector_index.py`（新包）、`stubs/memory.py`、`stubs/citations.py`、`stubs/state.py`、`stubs/chat.py`。

```bash
cd core && $PY -m pytest tests/test_xijian_memory_semantic.py tests/test_xijian_memory.py tests/test_xijian_citations.py tests/test_xijian_load_context.py -q
# 期望：passed

# 降级路径必须与旧行为一致（hnswlib 不可用时）
$PY -m pytest tests/test_xijian_memory_semantic.py -q -k "fallback or degrade"
# 期望：passed

# 性能：10000 条召回 P95 < 50ms
$PY -m pytest tests/test_memory_vector_perf.py -q
# 期望：passed（用 now= 参数与种子数据，不要依赖机器速度做硬断言，断言相对加速比）

# 静态确认新桶
grep -n "memory_citations" xijian_api/stubs/state.py
# 期望：bucket 声明 + _all_dictdb 各一处

# 静态确认依赖声明
grep -n "hnswlib" pyproject.toml
# 期望：在 optional-dependencies 里，不在主 dependencies（缺它要能跑）
```

### 阶段 7：WebUI 重构与舞台（设计步 13、14、15）

```bash
node --test webui/tests/
# 期望：ℹ fail 0

# 每个新视图至少三态
ls webui/assets/views/ webui/assets/core/ webui/assets/stage/
# 期望：文件齐全（见设计 §2.3 的目录树）

# vendor 依赖带 LICENSE
ls webui/assets/vendor/
# 期望：three.module.js / three-vrm.module.js + LICENSE 文件

# 手工冒烟（必须真的点一遍）
cd core && $PY -m xijian_api --dev --port 18600
# 浏览器打开 http://127.0.0.1:18600/
# 期望：八个视图逐个点开无 console error；3D 舞台出图或降级为立绘
```

### 每阶段收尾（不可省）

```bash
# 全量回归
cd core && $PY -m pytest tests/ -q
# 期望：0 failed

cd .. && node --test webui/tests/
# 期望：0 failed

# 文档同步（docs/维护教程.md §8）
git status --short
# 期望：docs/api.md、docs/openapi.yaml、docs/notes.md、docs/Dev. Function List功能清单v2.md、docs/README.md 中该改的都改了
```

---

## 4. 绝对不要做的事

### 4.1 破坏现有功能

- **不要改 `store.py` 的写透缓存语义。** 现有存根大量依赖「读返回同一 dict 对象」。改它等于重写全部存根。
- **不要给 `DictDB` 加二级索引、JOIN 或 schema 迁移。** 表结构是 `(key, value, created_at, updated_at)`，值是 JSON。业务字段变化只加 JSON 键。
- **不要重写 `chat.py` 的三个管线。** MCP tools > recall > 普通路径的优先级是功能清单定的，注释在 `chat.py:1741-1756`。要加注入块就沿三条路径都加。
- **不要把 `speech_style.finalize_response` 从路由层挪进存根层。** `routes/chat.py:40-57` 是刻意放在路由的：导演与未来的 NPC 思考器直接调 `chat_stub.complete()`，它们不该被语感后处理影响。
- **不要改记忆衰减的结算顺序**（坑 9、10）。
- **不要让嵌入失败阻塞记忆写入**（坑 11）。
- **不要把过载丢弃改成入冷却队列**（坑 32）。`docs/notes.md` 有明确决策记录。
- **不要把世界重置改成一步**（坑 33）。双重确认是功能清单 AC-4。
- **不要删掉 `characters.get_state()` 的 v1 兼容字段。** `test_character_state_round_trip` 依赖它。
- **不要让 `DictDB._load_all` 在单行 JSON 损坏时删库或重命名**（坑 3）。

### 4.2 越过授权

- **不要 `git push`。** `docs/维护教程.md:47-61` 的红线：常规提交，不 push。
- **不要动 `.github/`、`Config/`、根级文件**（除用户明确授权）。只动 `docs/`、`core/`、`devkit/`、`macapp/`、`webui/`。
- **不要 `rm -rf` 删文件。** 用 `trash` 或 Finder 移废纸篓。应用代码内部对受管数据目录的正常清理（如卸载资源包）除外。
- **不要改 `/opt/anaconda3/envs/xijianBase/bin/python` 这个硬编码路径。** `build.sh` 与 `macapp/build-core.sh` 依赖它（`AGENTS.md`）。
- **不要写真实用户数据目录的测试。** `conftest.py:29` 用临时目录，涉及 packs / migration 的必须用 `_set_paths_for_test`。
- **不要在 UI 里写开发注记。** 面向用户的文案保持干净（`docs/维护教程.md` §8 陷阱 3）。

### 4.3 违反平台限制

- **不要让 WebUI 引入构建步骤或 Node 工具链。** `docs/architecture-v2.md:38` 是硬约束。第三方库 vendor 到 `webui/assets/vendor/`，附 LICENSE。
- **不要让 Core 绑 `0.0.0.0` 或暴露到局域网。** `docs/architecture-v2.md:64`：只绑 127.0.0.1。
- **不要让浏览器接触 Bearer token。** `webui/assets/api.js:1-3` 写明：浏览器走 HttpOnly 会话 cookie，票据只用于 WS 子协议（`realtime.js:8-10`）。
- **不要绕过签名流程。** `docs/architecture-v2.md:67-73`：所有交付二进制构建期签名，安装时不签。
- **不要绕过 TCC 权限引导。** `docs/architecture-v2.md:34`：通知 / 辅助功能 / 屏幕录制必须由用户手动在系统设置授权，不能被自动化绕过。
- **不要让 Agent 承载业务逻辑或存数据。** `docs/architecture-v2.md:32`：Agent 只做 Core 用 Python 做不到的系统集成。
- **不要引入 Live2D。** 功能清单 §C2.8 已定彻底移除，理由是 Cubism 核心闭源 + 商业授权天花板。
- **不要引入闭源或非商用友好的 3D 运行时。** 已定 three.js + `@pixiv/three-vrm`（MIT）。
- **不要把 `macapp/` 当 v2 交付物。** `docs/architecture-v2.md:3`：v1 macapp 只作历史归档，不再维护。

### 4.4 违反功能清单

- **不要写占位伪实现或返回固定内容。** `docs/维护教程.md` 红线：「所有功能必须真实可用」。
- **不要新增记忆层级。** 设计 §3.4 明确保持 long / short 两层。
- **不要让 NPC 思考器并发打模型。** 功能清单 §A4.2 AC-3 要求节流与超时。设计 §4.5 是串行 + 每世界每 tick 最多 3 个。
- **不要让导演自由发挥。** `world_director.py:1-21` 明确「只输出 JSON 补丁、不改角色状态、不推进剧情、不替角色说话」。扩字段时保持白名单 + 越界夹回 + 非 JSON 放弃本轮。
- **不要超过 50 NPC / 世界。** `npcs.MAX_NPCS_PER_WORLD = 50`，功能清单 AC-5。
- **不要超过 3 个并发世界。** `worlds.MAX_WORLDS = 3`，功能清单 AC-1。
- **不要让 `max_long_term = 0` 时崩。** 功能清单 §A1.2 边界场景：角色无长期记忆，仅短期生效。
- **不要把笔迹功能开放。** 功能清单 §C2.2：暂不开放，UI 入口隐藏，`status='disabled'`。

---

## 5. 开工检查清单

动手前逐条确认：

- [ ] 读完 §0 的必读文件（尤其 `store.py:1-60` 与 `chat.py` 全文）
- [ ] 环境就绪：能 `import flask`，`pytest tests/ -q` 基线全绿（坑 51）
- [ ] `node --test webui/tests/` 基线全绿
- [ ] 当前分支干净，`git status --short` 无未提交改动
- [ ] 确认设计 §8 待确认里的 12 条，有异议的先问，不要自己拍板
- [ ] 确认本次只做一个阶段，不跨阶段
- [ ] 知道本阶段结束后要改哪些文档（`docs/维护教程.md` §8 的文档地图）
