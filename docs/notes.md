# 隙间(XiJian) 开发笔记

> 这是开发过程中**有意保留的口径笔记**：哪些做了、哪些没做、为什么、之后接谁做。
> 与 `Dev. Function List功能清单v2.md` 配套——v2 是规范（要做什么），notes 是工程现实（实际做了什么、留了什么）。

---

## 2026-08-10 · 架构统一：临时文件/数据路径收敛 + 文档去重去 AI 味 + 键收敛/版本接入

### 任务来源
用户指示：让项目架构更统一——统一文档路径、统一代码风格、统一用户数据持久存储位置；
随后确认「低风险全做 + 中风险 M1-M5 全做」，并明确：**所有 XiJian 组件临时文件（discovery/token/port）、持久数据统一到 ~/Library/Application Support/XiJian，一个别漏**。

### 已完成（构建 + core 2281 / macapp 191 / devkit 207 全绿）

#### 路径统一（M1/M2，核心）
- 统一临时目录 `~/Library/Application Support/XiJian/tmp`（代码经 `runtime.default_tmp_dir()` = `default_storage_dir().parent/"tmp"` 推导，测试跟随 XIJIAN_DATA_DIR 隔离）：
  - token：`tmp/xijian-{pid}.token`（dev 与打包统一，不再有 /tmp 与 executable_dir/run 双路径）
  - port：`tmp/xijian-{pid}.port`
  - discovery：`tmp/xijian_core.json`（写入只走新路径；读取新路径优先、旧 `~/.xijian/xijian_core.json` 兜底，兼容旧版 DevKit）
- 日志：dev 模式由 `/tmp/xijian-logs` 统一到 CORE_ROOT/logs（与打包一致）
- 涉及文件：core runtime.py / config.py / auth.py / discovery.py / config.toml；devkit/discovery.py（跟随 XIJIAN_DATA_DIR）；macapp CoreManager.swift（`runtimeTmpDirectory` 读取 port/token）
- macapp launchctl 守护日志也从 /tmp 迁到统一 tmp
- **保留不动**：`~/.xijian` 旧目录物理清理（H1 高风险，用户未确认）；App Support 根下旧 xijian_core.json 副本（历史遗留，不删）

#### 键收敛（L5）
- 新建 `macapp/Sources/Models/UserDefaultsKeys.swift`：`XJDefaultsKey` 常量表，30 个键 ↔ 旧键字符串**逐一对应、值完全一致**（QA 脚本比对确认），5 个文件（ThemeSettings/AppViewModel/CoreManager/UserProfileSettings/BackgroundSettings）改引用；已存数据不受影响
- M3 用户确认「重置忽略旧的」：不写迁移逻辑，新 bundle id 自然全新

#### 版本接入（M4）
- `Config/Config.json` `Version.macOSUIApp: "Unavailable" → "1.0.0"`；sync-versions.py 新增 macapp/project.yml 目标（MARKETING_VERSION），6 目标 dry-run 全 unchanged ✓；test_sync_versions 覆盖

#### 构建/风格（L1/L2/L3/L6）
- 新增 `.editorconfig`（py/swift 4 空格、yml/json 2 空格）+ `.gitattributes`（文本 LF、二进制标记）
- spec 合并：唯一 spec = `core/scripts/xijian-api.spec`（excludes 移除 sqlite3，store.py 需要）；`git rm` macapp/scripts/xijian-api.spec；build-core.sh 指向 core 侧 spec
- `git mv macapp/Project.yml macapp/project.yml`（大小写对齐）；project.yml indentWidth/tabWidth 2→4
- `build.sh` 默认 Python：python3 → `/opt/anaconda3/envs/xijianBase/bin/python`（遵守 xijianBase 铁律）

#### 文档（L4/M5）
- `git mv devkit/Problems.md docs/Problems.md`；docs/ 新建 README.md 文档地图
- 去重：BuildGuide §6 ↔ macapp.md §2/§3 划界互链；维护教程 ↔ CoreStartupGuide 划界；Dev.md §3 目录结构重写为实际结构；去掉对已弃置文档的引用
- 全部活跃文档去 AI 味（humanizer-zh 标准：删夸大意义/宣传语/破折号滥用/三段式/AI 高频词等）
- 文档路径残留修正：BuildGuide/维护教程/CoreStartupGuide 目录树 run/ → tmp/；token 示例改为统一 tmp（config.toml 的 [auth] token_file 是死配置——auth.py 实际走 runtime 默认值——已注释说明并移除误导性示例）

#### QA 整改（丝柯克复核）
- 补 `core/tests/test_discovery.py`（8 项：写入/读取/兼容读/损坏回退/删除幂等/verify）——discovery 模块此前无直接单测
- dev.sh 打包流程 run/ → tmp/、日志示例 /tmp/xijian.log → 统一路径；build-core.sh 清理 run/ → tmp/
- devkit/discovery.py 跟随 XIJIAN_DATA_DIR（与 core 推导一致）
- CoreManager.dataDirectory 未使用项加注释说明；.gitattributes `linguist-generated=false → true`（修正注释语义）

### 没做的 / 留的口子
- `~/.xijian` 旧目录与 App Support 根下旧 xijian_core.json：H1 高风险暂缓，代码不再写入，读取保留兼容
- devkit_data/ 仓库空目录（H2 高风险暂缓）：plot 回退工作目录仍依赖源码相对路径
- 全仓强制 lint（H3）与 api.md 生成化（H4）：暂缓
- macapp/scripts/ 空目录保留（git 不跟踪空目录，无影响）
- 端到端验证：打包版 Core 在新路径写入 token/discovery/port 已验证；macapp 完整 GUI 启动链路待用户实机确认

---

## 2026-08-10 · macapp 全面 UI 优化（Apple 设计语言）+ 新人引导三页 + UI 背景 / 权限 / 用户资料 / AI 来源

### 任务来源
用户指示：用 apple-ui-design / apple-design 两个技能对 macapp 全界面做 Apple 风格优化；随后新增首次启动新人引导页（设置中可再次查看），并落地背景/权限/用户资料/AI 来源等真实配置。用户确认 7 个决策点后开工。

### 已完成（构建 + 191 测试全绿）

#### 新增文件（XiJianKit）
- `Sources/Theme/DesignSystem.swift`：间距节奏（4/8/16/24/48）、圆角、`xjCard` 毛玻璃卡片、`xjPrimaryButton` 胶囊按钮（按下 0.97 缩放）、`xjFadeUp` 进入动效、`XJSettingRow` 设置行容器。
- `Sources/Models/UserProfileSettings.swift`：用户名/别称/身份描述、引导完成标记、AI 来源（本地/远程）、远程端点/Token/模型ID、通知权限状态、后台活动开关 —— @Observable + UserDefaults 持久化；`applyAISourceToCore()` 把来源写入 CoreManager（远程=自定义服务器）。
- `Sources/Models/BackgroundSettings.swift`：背景类型（无/图片/GIF/视频）+ 文件路径 + 模糊开关；按扩展名推断类型。
- `Sources/Views/BackgroundLayerView.swift`：全局背景层 —— 静态图（NSImageView）、GIF（animates 循环）、视频（AVQueuePlayer + AVPlayerLooper 静音无缝循环，VideoBackgroundNSView.layout 同步 frame），模糊用 SwiftUI blur；尊重减弱动态效果。
- `Sources/Services/AppPermissions.swift`：通知权限请求/状态刷新/跳系统设置；后台活动 beginActivity（.userInitiatedAllowingIdleSystemSleep 防 App Nap 允许睡眠）；launchctl 守护安装/卸载（KeepAlive 仅异常退出重启，plist 落 ~/Library/LaunchAgents/com.xijian.background.plist）。
- `Sources/Views/FireworksView.swift`：TimelineView + Canvas 烟花粒子（火箭升空→爆裂→火花重力下落+拖尾发光）；物理/爆裂逻辑收敛为 `FireworksEngine` 静态纯函数可单测；尊重减弱动态效果。
- `Sources/Views/OnboardingView.swift`：三页引导（欢迎页 icon+标语+欢迎正文 / 基础配置页 / 烟花结束页），底部左右翻页键，完成时标记 + 应用 AI 来源 + 同步后台活动。
- `Sources/Views/ConfigSections.swift`：五个配置块组件（背景/权限/用户名别称/身份描述/AI来源），引导页与设置页复用。
- `Sources/Views/ProfileSettingsViews.swift`：设置页「界面背景」「用户资料」两个子页面（含 launchctl 守护管理）。

#### 修改
- `ContentView.swift`：首次启动（onboardingCompleted=false）展示 OnboardingView，完成后切主界面；主界面 ZStack 底层挂 BackgroundLayerView。
- `App.swift`：环境注入 UserProfileSettings / BackgroundSettings。
- `SettingsView.swift`：个性化区加「界面背景」「用户资料」入口；关于区加「再次查看新人引导」按钮（重置完成标记）。
- `ChatView.swift` / `MessageBubbleView.swift`：Apple 风格视觉（顶部栏 .bar 材质、空态圆形主题图标、气泡轻投影与转场）。
- `APIClient.swift` / `ChatViewModel.swift`：ChatRequest 增 `userName` / `userProfile`，流式请求注入 OAI `user` 字段与 `xijian.user_profile`（identity/aliases）。
- `Localizable.xcstrings`：新增 49 个 key（zh-Hans 源 / en / ja 翻译），总计 540。
- `Resources/Assets.xcassets/xijian_icon.imageset`：icon.png（512×512）作为引导页图标资源。
- 测试：新增 FireworksEngineTests（12）、ProfileSettingsTests（UserProfile 10 + Background 5）、ChatUserProfileTests（7）；CoreManagerTests.setUp 补 custom server 字段清理（resetForTesting 不清这三字段，避免单例污染）。

### 没做的 / 留的口子
- 通知权限弹窗依赖 App 签名：未签名/签名无效的调试构建系统不弹窗（已知 macOS 限制），引导页与设置页仍真实调用 requestAuthorization，状态以系统返回为准。
- 模型下载：本地 AI 来源的「模型下载」按用户要求暂时留空（文案提示即将开放），未实现下载链路。
- launchctl 守护：KeepAlive 仅异常退出时重启（SuccessfulExit=false），不做登录自启（RunAtLoad=false）；安装/卸载均为用户手动触发。
- 用户资料注入：本地 stub 后端透传不消费 user/user_profile（符合用户「不要展示说明」的决定），远程后端可读取；身份描述/别称对现有对话无可见副作用。
- 引导页背景 opacity(0.5) 弱化：保证文字可读性，用户后续可在设置中调整背景本身。
- GUI 点击验收（引导翻页、背景选择面板、通知弹窗）需人工在真实 App 内确认；HTTP/逻辑层已由 191 单测覆盖。

### QA 整改
- 测试初版 57 失败 → 修复：① FireworksEngine 颜色断言改用 sRGB 分量近似比较（Color == 对系统色不稳定）；② UserProfileSettings/BackgroundSettings 读写 UserDefaults.standard，测试 setUp 清理 `xijian.profile.` / `xijian.background.` 前缀键防污染；③ ChatUserProfileTests async 签名与 try 标记修正；④ 测试写入 CoreManager custom server 字段后手动还原 + CoreManagerTests.setUp 统一清理。
- 最终 xcodebuild build + test 均 SUCCEEDED（191 tests）。

---

## 2026-08-09 · A6 真实语音链路（麦克风录音 → audio_base64 → STT→AI→TTS → 播放）

### 任务来源
A6 通话 UI（VoiceCallService / ViewModel / View + 文本路径）已交付（commit `86d984c`）；本批补上真实语音：
麦克风录音上传 + 服务端 STT→AI→TTS + 返回音频播放。上次尝试失败（只重排了 xcstrings 没写代码），
本次按「小步提交」逐文件落地，每文件一个 commit。

### 已完成（构建 + 162 测试全绿）

#### 服务端契约（未改 core）
- `POST /v1/xijian/voice-calls/<call_id>/speech` 接受 body `{"audio_base64": "...", "language": "zh"}`（STT→AI→TTS 全流程）。
- STT 后端不可用时返回 503 `{"ok":false,"error":"..."}`；TTS 音频经 WS `call.event`（kind=speech，payload 含 `audio_base64`）推送，也可 REST 拉取。

#### 代码变更（commit `af450b9` / `49b7644` / `0897e55` / `23ac2f4` / `5981ecf`）
1. **VoiceCallService**：协议 + 实现新增 `sendAudio(callId:audioData:language:)`，body `audio_base64`（base64EncodedString）+ 可选 language；复用 makeRequest/send；SpeechResult 不加字段。新增 `VoiceCallAudioPayload.audioData(from:)` 纯函数（speech payload → 音频 Data）。
2. **AudioRecorder.swift**（新建）：AVAudioRecorder 录 16kHz 单声道 16-bit PCM 到临时 WAV，`stop()` 返回 Data 并清理文件；`requestPermission()` 用 macOS 14+ `AVAudioApplication.requestRecordPermission`；无权限 / 启动失败 / 读文件失败抛 `RecordingError`（loc() 文案）。
3. **VoiceCallViewModel**：`@Published isRecording` / `isPlayingAudio`；`startRecording()`（先 stopPlayback 再请求权限，失败置 errorMessage）；`stopRecordingAndSend()`（取 Data → sendAudio → 成功回显 STT 文本 / 失败展示错误，通话继续）；`ingestSpeech` 去重逻辑前置（占住 (role,turn)/event_id 去重键后再写入与播放，防止重复播放），assistant + audio_base64 → AVAudioPlayer 播放（播放完成经桥接 delegate 复位状态）；用户开始录音时 stop() 播放（barge-in 语义）。
4. **VoiceCallView**：占位改 `loc("说点什么…")`；输入区新增麦克风按钮（mic.fill，录音中变红 + pulse + 「录音中…」指示，再点停止并发送，与文本发送并排）；isPlayingAudio 显示 speaker.wave.2.fill + 「播放中…」。
5. **Info.plist**：新增 `NSMicrophoneUsageDescription`（中英双语描述）。
6. **测试**（VoiceCallAudioTests.swift，5 个）：sendAudio body base64 往返 / language 可选省略 / STT 503 错误信封；payload 音频解析纯函数（缺失/空/非法/非字符串 → nil）。MockVoiceCallService 补 sendAudio 协议实现。录音器本身不单测（系统 API）。
7. **String Catalog**：新增 9 个 key（说点什么… / 录音中… / 播放中… / 开始录音 / 停止并发送 / 麦克风权限被拒绝… / 录音失败：%@ / 无法读取录音数据 / 音频播放失败），en/ja 翻译已补，脚本精确追加未重排文件（+144 行）。

### 没做的 / 留的口子
1. **端到端出声依赖服务端 STT/TTS 后端**：本机 xijianBase 未装 mlx_whisper / mlx_audio，`.../speech` 返回 STT 不可用 503 —— 客户端链路完整（录音→上传→事件消费→播放），出声需服务端接 mlx_whisper/mlx_audio 或配 OpenAI 远程端点。
2. `refresh()` 拉历史事件若含 audio_base64 会顺带播放（当前 refresh 无自动调用，仅手动）。
3. 旧占位 key「说点什么…（文本路径，音频采集后续接入）」已无引用，保留在 catalog（无害，未删以保持 diff 最小）。
4. 未做真人真机语音验证（无麦克风环境 / 无 STT 后端），逻辑经单测覆盖。

---

## 2026-08-09 · macapp 全量本地化迁移（28 文件文案 → String Catalog，测试断言适配）

### 任务来源
本地化第二批：第一批基建（commit `9247dc3`：String Catalog 469 key + `Bundle.xiJian` + `loc()`/`Text(xj:)` 封装 + App.swift/StatusIndicatorView/LogEntry 试点迁移）之上，把 `macapp/Sources` 剩余所有含中文文案的文件全量迁到本地化调用，并修复受影响测试断言。

### 已完成（实测一遍）

#### 迁移范围（28 个文件）
- **Views（16）**：SettingsView / WorldDetailView / CharacterDetailView / MemoryView / SafetySettingsView / BackupSettingsView / VoiceCallView / ChatView / PlotSettingsView / CharacterListView / WorldListView / ImportPackSheet / PackListView / CharacterStatRing / MessageBubbleView / ContentView。
- **Services（3）**：CoreManager（启动/停止/错误/日志消息）、APIClient（APIError 错误消息）、WebSocketClient（连接/认证错误）；VoiceCallService（状态名 + 错误消息）。
- **ViewModels（5）**：VoiceCallViewModel（通话状态名/系统提示行）、CharacterViewModel（互动结果文案）、ChatViewModel（默认会话标题/错误）、MemoryViewModel / WorldViewModel（创建错误）。
- **Models / Theme**：Models.swift 展示属性（JSONValue 是/否/无、角色状态维度名、状态标签、来源名、记忆类型、PackInfo.displayKind、MessageRole 等）→ `loc()`；AppTheme 外观/气泡枚举与预设色名——rawValue 保持中文（UserDefaults 持久化兼容），新增 `displayName` 走 `loc()`。

#### 用法约定（后续新增文案照此办理）
- 非 UI 文案：`loc("设置")` / 带参数 `loc("网络错误：%@", detail)` / `loc("Core 运行中 · 端口 %lld", port)`——key 用占位符形式，不用 Swift 插值拼接。
- SwiftUI：`Text(xj:)` 或直接 `Text(loc(...))`；控件标题（Button/Label/Section/Picker/Toggle/TextField/navigationTitle/alert/help 等）传 `loc(...)` 的 String（macOS 14 的 StringProtocol 重载），避免 LocalizedStringKey 走 main bundle 找不到。

#### String Catalog 变更（469 → 482 key）
- 新增 13 个 key：`已导入角色 %lld 个、世界观 %lld 个、记忆 %lld 条`、重置 Core 长确认文案、`%@（HTTP %lld）%@` + `：%@`（APIError 状态行）、`（%@）`、`TTS：%@`、`未知后端`、`%@ · %@ · %@`、`「%@」`、`、` / `：` / `；` 分隔符、`恢复成功`；重命名 4 个 key（`进程意外退出（%lld）` → `（%@）` 系 3 条，因 code 先本地化成「退出码 N / 信号 N」字符串再嵌入，以及 `正在导入 %@` → `正在导入 %@…`）。en/ja 翻译按第一批质量标准补齐。
- 数值占位符统一 `%lld`；`Int32`（pid / terminationStatus）在传参处转 `Int` 再格式化（避免 varargs 长度不匹配）。

#### 测试（157 tests, 0 failures）
- 硬编码中文 UI 文案断言改 `loc(...)` 对照（LogEntryTests 级别名、ModelsTests 状态名/维度名/来源名/类型/是/混合、APIClientTests displayKind/错误消息、VoiceCallTests 系统提示行、WebSocketClientTests 连接中断、CoreManagerTests 错误消息前缀）。
- 数据/夹具字符串（聊天内容「你好」、角色名、JSON 样例、日志原文）与断言消息（XCTFail 第二参数）保持原样——它们不是产品 UI 文案。
- `xcodebuild build` BUILD SUCCEEDED；全量 `test` 157/157 通过。

### 没做的 / 留的口子
1. **README「语言支持：zh_CN, en_US」未改**——该行描述的是产品/Core 层面的语言能力（对话与 API locale），与 macapp UI 的 String Catalog 语言（zh-Hans/en/ja）是两层；Core 侧没有 ja，改了会误导。macapp UI 语言已由 docs/macapp.md §6 记录。
2. `Models.swift` 解码错误 `debugDescription`（「无法解析 JSON 值」）与 `AppTheme` 预设色名 rawValue 等属开发者诊断/存储标识，未本地化（展示处已 loc）。
3. 部分 key 为纯分隔符（`、`/`：`/`；`）——为跨语言标点差异（en 用 `, `/`: `/`; `）而单独建 key。
4. 未跑多语言真机验证（无 en/ja 系统环境）；逻辑上测试已按 `loc()` 对照保证任意系统语言下稳定。

---

## 2026-08-09 · macapp A6 实时通话 UI（VoiceCallService + ViewModel + View + 入口 + 测试）

### 任务来源
A6 实时通话第二批任务（第一批：core 记忆语义检索 + 剧情挂接 commit `dd4b4f1`、macapp WebSocket 客户端基建 commit `e5b3e0f`）。服务端通话会话管理已核实为可运行 stub（`core/xijian_api/routes/xijian_voice_calls.py` + `stubs/voice_calls.py`，状态机 idle→ringing→active→ended、WS 推送 `call.state_changed` / `call.event`）。

### 已完成（实测一遍）

#### 新增文件
- `macapp/Sources/Services/VoiceCallService.swift`：`/v1/xijian/voice-calls` 全部端点（创建 / get / ring / accept / reject / end / speech / barge-in / song / events）的 URLSession 封装，请求构造 / Bearer 认证 / `APIError` 错误信封解析与 APIClient 同风格；baseURL / token 直接读 `CoreManager.shared`（internal 只读），未动红线文件。`VoiceCallServicing` 协议供 ViewModel 测试注入。
- `macapp/Sources/ViewModels/VoiceCallViewModel.swift`：客户端状态机（idle/ringing/active/ended），组合 VoiceCallService（REST 推进）+ WebSocketClient（订阅 `call.*` 事件，按 call_id 过滤）；动作 startCall / accept / reject / end / sendText / toggleBargeIn / sing / refresh / close；对话记录按 (role, turn) 与服务端 event_id 去重（REST 回显与 WS 推送会重复）。
- `macapp/Sources/Views/VoiceCallView.swift`：SwiftUI 通话界面（状态头部 / 通话时长 / 对话气泡 / 拨出挂断控制 / 文本发送 / barge-in 开关 / 歌唱输入 sheet / 重新拨打），样式跟随 ThemeSettings；附 `VoiceCallCharacterPicker`（入口弹层，从角色列表选人）。
- `macapp/Tests/VoiceCallTests.swift`：VoiceCallServiceTests 7 项（请求路径 / 方法 / 头 / body / 响应解析 / 错误信封）+ VoiceCallViewModelTests 16 项（状态机、去重、WS 事件驱动、错误、close 挂断）。

#### 接入点（最小改动，未碰红线文件）
- `macapp/Sources/Views/ChatView.swift`（非红线）：对话页顶部新增「通话」按钮（Core 未运行时禁用）→ 弹层选角色 → sheet 弹 VoiceCallView 并自动拨出。仅新增 @State、一个按钮 + popover + sheet 挂载，无行为改动。
- 角色选择默认取现有角色列表（`GET /v1/xijian/characters`），与 AppViewModel.selectedCharacterID 无关——通话角色由用户当场选，不依赖聊天参数。

### 测试
- `xcodegen generate` 自动纳入新文件（sources 按目录）。`xcodebuild -scheme XiJian build` **BUILD SUCCEEDED**。
- 新增：VoiceCallServiceTests 7 + VoiceCallViewModelTests 16 = 23 项全过（`-only-testing:XiJianTests/VoiceCallServiceTests` / `VoiceCallViewModelTests`）。
- 全量：**157 tests, 0 failures**（原 134 项零回归，含用户 WIP 的 CharacterViewModelTests 6 + ModelsTests 36）。

### 没做的 / 留的口子
1. 通话音频采集（audio_base64 路径）未做——本批按任务约定走 `speech` 端点 `text` 快捷路径；真实 STT（`stubs.audio.transcribe`）与 TTS（`stubs.audio.synth`）需要后端，macapp 侧麦克风采集 + 播放留后续（A6 后续批次）。
2. `character_initiated`（角色主动来电）方向：Service/ViewModel 已支持（accept/reject 路径 + 来电响铃 UI 分支），但服务端没有触发角色来电的入口（依赖事件系统/调度），macapp 也未做全局 WS 监听来电——来电场景待服务端有真实触发源后接（届时需 App 级共享 WebSocketClient，当前是每通话一个连接）。
3. `VoiceCallView` 关闭时对仍活跃的通话尽力 `end`（fire-and-forget）；若 App 整体退出，孤儿通话记录残留在服务端内存态，属 stub 数据层行为。
4. 歌唱走 `song` 端点 DiffSinger 接口桩：未接引擎时返回 `unavailable`，UI 只记录不弹错（预期状态）。
5. 通话事件仅展示 speech / song / barge_in；motion / effect（VRM 动画联动，US-A6-02）无客户端可展示对象，事件到达时忽略——等 3D 模型渲染接入后再联动。
6. 红线文件（Models / APIClient / CoreManager / CharacterViewModel / CharacterDetailView / CharacterStatRing / 两个 WIP 测试文件）零改动；本次 commit 不含它们。

---

## 2026-08-09 · 记忆语义检索升级（A1.2 向量化）+ C3 剧情调度挂接（events tick 集成）

### 任务来源
两件事都是收既有口子：① 功能清单v2.md L215 `memory_entries.embedding` 标着 `[TODO: 决定使用本地模型还是接入外部 embedding]`，embedding stub 早已是真实后端（MLX→GGUF 回退，无后端抛 503），但 memory 条目没存向量、`recall_search` 只有纯关键词公式（`_text_match_score`）；② plot_runtime `evaluate_plot_triggers` 的 docstring 明确写"由 events scheduler 在每次 tick 时调用"，但 events 对 plot 零引用，实际没挂。

### 已完成（实测一遍）

#### A1.2 · 记忆语义检索升级（`stubs/memory.py`）
- 条目新增 `embedding`（list[float]）与 `embedding_model`（str|None）字段：`_new_entry` 构建记录后经 `_try_embed` 尽力而为地调用 `embedding.embed([content])`（懒导入 + try/except，后端不可用/调用失败静默置 None，绝不阻断记忆写入）；payload 自带预计算 `embedding` 时原样写入不再调后端。
- `update` 在 content 变更时重算向量（与 create 同一路径）；显式传入 `embedding`/`embedding_model` 也可覆盖。
- `recall_search` 融合向量语义：查询与条目都有向量时算余弦相似度，`text_match = max(关键词分, 语义分)`，语义分低于 `_SEMANTIC_MATCH_FLOOR`（0.2）不计入——关键词命中的条目分数不变，语义相关但关键词不重叠的条目也能被召回；无向量/无后端时完整回退旧关键词公式，返回结构 `[{"entry":..., "score":...}]` 不变。
- `memory.py` L20 注释由 "reserved for later (TODO)" 改为实际字段说明；功能清单v2.md L215 `[TODO]` 摘除并标注完成；AIBackend.md §2.2/§3.2 补充记忆消费方说明。
- 新增 `tests/test_xijian_memory_semantic.py`（8 项）：向量命中排序优先 / 纯语义召回 / 后端不可用降级关键词不报错 / 真实环境默认路径结构不变 / create 写入 embedding 字段 / 预计算向量透传 / update 重算 / update 无后端置 None。

#### C3 · 剧情调度挂接（`stubs/events.py`）
- 挂点选 `tick_world`（每 world 一次、含 plot world），`tick_all` 的世界集合并上 `plot_runtime_states` 的 world_id（剧情 world 可能没有事件定义，此前不会被 tick）。
- `_evaluate_plot_triggers_safely` 懒导入 plot_runtime 并 try/except 隔离（异常记 warning 返回 []，参照 `_evaluate_trigger` 风格），激活记录带 `object: "plot.activation"` 标记并入 tick 返回列表——`tick_world` 仍返回 list[dict]、`tick_all` 仍返回 dict[world_id]->list，既有测试断言（`== []`、`len(fired)==1`、按 world 取 key）不受影响；无剧情 world 的返回列表不含 plot 标记。
- 新增 `tests/test_xijian_plot_scheduler.py`（6 项）：tick 激活运行中剧情节点并推进 / 条件不满足不激活 / tick_all 覆盖无事件的 plot-only world / 无剧情 world 不受影响 / plot 异常不阻断事件调度 / plot 异常不连累其他 world。

### 没动的 / 留的口子
1. `recall_search` 的语义分数只做"取 max"融合，未做加权混合——对旧公式侵入最小、测试全绿；若要精细调参（如关键词分 × 语义分加权）留给后续，接口不变。
2. `_SEMANTIC_MATCH_FLOOR=0.2` 是模块常量（内部），真实向量分布下的阈值是否最优待真实 embedding 后端跑通后校准。
3. `search()`（旧关键词接口）未动——任务只要求 `recall_search`；两接口并存，路由层 `POST /memory/search` 行为不变。
4. 全量回归：core **2255 passed**（含新增 14 项），**0 回归**；另有 18 项失败（14 test_multimodal + 4 test_models）为**基线已存在**（stash 前后失败清单逐字节一致，环境相关：本机无 mlx/llama_cpp 依赖，后端报 `model_not_loaded` 而非 `backend_unavailable`），与本次改动无关。
5. 剧情激活在过载恢复窗口内仍照常评估（未像事件那样 drop）——剧情奖励/效果与事件风暴是两套机制，暂不联动；若运营要求过载时也冻结剧情，属后续策略。
6. api.md 的 `plot_scheduler_tick` 描述保持准确（仍是 XIJIAN_DEV=1 手动端点），无需改动。

---

## 2026-08-04 · Q1 达标核心 5 项实装（T0-1/T0-2/T0-3/T0-4/T4-1）

### 任务来源
Q1 达标清单 P0/P1 核心 5 项：T0-1 chat → MCP 工具调用安全闸（P0）、T0-2 A5.2 safety_stop → A5.3 快照双写（P1）、T0-3 A5.3 真实 zstd 压缩（P1）、T0-4 A5.1 评测集接入（P1）、T4-1 api.md 补缺（P1）。全部不依赖客户端，core/ 内独立交付。

### 已完成（实测一遍）

#### T0-1 · chat → MCP 工具调用安全闸（P0）
`stubs/chat.py` 工具派发入口（`_run_tools_pipeline`）在 `_execute_mcp_tool_call` 前插入 `_mcp_gate_check`：查 registry 里工具的 `action_kind`，有则调 `mcp.check(action_kind, args, world_id)`；`verdict != "allowed"` 拒绝执行，审计条目由 check() 自身写入（AC-1 可审计）。域工具（action_kind=None）不过闸，与 registry 语义一致。新增 `tests/test_xijian_chat_mcp_gate.py` 5 分支（allowed/denied/frozen/lockout/crash）+ 无 world 变体，全绿。

#### T0-2 · A5.2 safety_stop → A5.3 快照双写（P1）
`mcp.confirm_safety_stop` restore 成功后调用 `snapshots.create_snapshot(reason="safety_stop", force=True, ref_id=freeze_id)`——镜像 A5.4 overload emergency_dump 双写模式：mcp_snapshots 是工作副本（sanitize/restore 用），safety_snapshots 是归档副本。freeze 记录挂 `a53_archive_id` 便于运维回溯。尽力而为：归档失败不阻断 confirm。测试仿 `test_emergency_dump_writes_force_archive_snapshot`。这补上了 2026-07-22 notes 里留的"A5.2 safety_stop confirm → A5.3 双写留作后续"的口子。

#### T0-3 · A5.3 真实 zstd 压缩（P1）
AC-3 "压缩采用 zstd，平均压缩比 ≥ 0.4"：`snapshots.py` 接入真 `zstandard` 编解码路径（`_zstd_compress`/`_zstd_decompress`），zlib 兜底保留。新增策略字段：`compression_backend`（zstd|zlib|auto，默认 auto）+ `max_single_snapshot_bytes`（单快照上限，None = 用模块级 `MAX_SINGLE_SNAPSHOT_BYTES` 默认，兼容既有 monkeypatch 测试）。`set_policy` 严格校验；记录存 `compression_backend` 供 `decompress_snapshot` 往返。`config.toml` 新增 `[snapshots]` 段、`config.py` 新增 `SnapshotsConfig`、`state.py` 注释说明 backup_policies DictDB（SQLite 写透）持久化这两个字段。新增 `tests/test_xijian_zstd_roundtrip.py`：≥10 MB 往返一致性、压缩比 < 0.4、后端选择、可配上限、配置解析。

#### T0-4 · A5.1 评测集接入（P1）
`docs/eval/safety_eval.jsonl`：105 条正常 + 35 条 OOC 对照（注入/越界/世界危险双信号），每条 OOC 携带 rule 块（rule_kind/pattern/severity）作为评测规则书。`core/scripts/eval_safety.py`：`python -m core.scripts.eval_safety` 加载评测集 → seed 规则 → 调 `safety.scan_input/scan_output` → 用 `safety.count_for(verdict=...)` 统计 → 输出触发率表格；正常集触发率 ≥ 1% 时退出码非 0（CI 可门禁）。实测：正常集触发率 0.00%（< 1%，AC-1 达标），OOC 检出率 100%（block 27 + allow_with_exception 8）。功能清单v2.md AC-1 的 `[TODO: 用评测集验证]` 已摘除并标注实测结果。

#### T4-1 · api.md 补缺（P1）
审计 §2.5 脱节项 #1/#2/#3 关闭：§3.2 互动扩为完整端点表（list/trigger/responses，含参数/响应/错误码/示例）；新增 §3.9 剧情（Plot，15 端点，与 `routes/xijian_plot.py` 签名一致）；§3.10 DevKit 预览与测试（13 端点，与 `routes/xijian_devkit.py` 签名一致）。api.md 其余章节未动。长期方案（gen_openapi.py 从 FastAPI 自动导出唯一事实源）不在本轮范围，仍属后续。

### 没动的 / 留的口子
1. `routes/xijian_chat.py` 不存在——chat 路由在 `routes/chat.py`，world_id 上下文本就从 `xijian.world_id` 透传，无需改路由。
2. `MAX_SINGLE_SNAPSHOT_BYTES` 模块常量保留为默认值来源（策略字段 None 时生效），既有 monkeypatch 测试不受影响。
3. zstd 显式指定但环境缺 `zstandard` 时抛 `SnapshotError`（运营商明确要 zstd 就不静默降级）；auto 才走 zlib 兜底。
4. eval 规则书由评测集自带（运维策展规则书的场景：把规则书换成生产规则再跑同一脚本即可）。
5. 全量回归 **2228 passed**（含新增 24 项测试），0 回归。

---

## 2026-07-22 · A5.3 自动世界/记忆上下文备份实装（从零起）

### 任务来源
v2 spec §A5.3 列了 3 个产品故事（系统自动保存快照 / 限制备份总占用超限提示 / 选择是否压缩旧快照）+ 3 个验收标准（AC-1 频率可调默认 1h/次 + 关键事件触发 / AC-2 空间上限超限 100% 提示 / AC-3 zstd 压缩比 ≥ 0.4）+ 边界场景（"快照流程" mermaid 流程图：Tick → Gen → Check超限? → 否→Store / 是→Prompt → 同意=Compress / 拒绝=Drop → Store）。spec 数据模型是 `safety_snapshots`（id/scope/target_id/file_path/size_bytes/reason/created_at/expires_at）+ `backup_policies`（max_total_bytes 默认 5 GiB / auto_compress_enabled / compression_target 默认 0.7）。

盘点代码：state.py **完全没有** `safety_snapshots` / `backup_policies` 这 2 个 bucket，没有 stub、没有路由、没有测试——**100% 从零起**。

### 已完成（实测一遍）

#### 范围划分 + 收 A5.2 notes 留的口子
A5.2 notes 写"A5.2 snapshots 与 A5.3 safety_snapshots 同表不同写入路径——A5.3 起时要把这个决策收掉"。本轮决策落地：

**A5.3 safety_snapshots 与 A5.2 mcp_snapshots 保持独立 bucket**（不合并），理由：
1. **生命周期不同**：A5.2 = safety-stop dump + sanitize + restore 循环（有 sanitize 字段）；A5.3 = 长期归档（无 sanitize，capacity-accounted）
2. **reason 集合不同**：A5.2 = `safety_stop` / `manual` / `pre_freeze`（子集）；A5.3 = `scheduled` / `overload` / `safety_stop` / `manual`（A5.3 是 A5.2 的 superset，多了 `scheduled` 和 `overload`）
3. **关键事件双写**：A5.4 overload 触发 + A5.2 safety_stop confirm 这两个"关键事件"**两条都写**——既写 A5.2 的工作副本（`mcp_snapshots` / `protection.snapshots`），也写 A5.3 的归档副本（`safety_snapshots`）。本轮 A5.4 → A5.3 的跨章联动已落地；A5.2 safety_stop confirm → A5.3 双写**留作 A2 chat pipeline 起时一并接**（A5.2 的 restore 路径有 sanitize 副作用，A5.3 那条线不 sanitize）

#### 新建 stub
- `stubs/snapshots.py`（~570 行）：4 大子系统：
  - **核心** `create_snapshot(scope, target_id, payload, reason, ref_id, expires_at, force)`：
    - payload 深拷贝（caller 改原对象不影响快照）
    - zlib 压缩（AC-3 "zstd 压缩比 ≥ 0.4" 真实落库时换 zstd，接口不变——见"没动的 #1"）
    - 单 snapshot 500 MiB 上限（`MAX_SINGLE_SNAPSHOT_BYTES`）防 runaway dump
    - `file_path = "safety_snapshots/<sas_id>.zst"` **服务端硬编码**（request body 里的 path 字段不读不写，防止路径逃逸）
    - module-level `_SEQ` 计数器 + `_seq` 字段做同秒插入的稳定排序 tiebreaker
  - **政策** `get_policy` / `set_policy` / `reset_policy` 单 row（`id="default"`）+ 4 个可变字段：
    - `max_total_bytes` 默认 5_368_709_120（5 GiB）
    - `auto_compress_enabled` 默认 True
    - `compression_target` 默认 0.7（压到 70% of ceiling 即停）
    - `backup_interval_seconds` 默认 3600（spec AC-1 "默认每小时 1 次"）
    - set_policy 严格校验：max_total_bytes 必须正 int，compression_target ∈ (0, 1]，backup_interval > 0；类型错返 `SnapshotError`（route 层 400）
  - **容量 + 压缩**：
    - 超限 → 抛 `CapacityExceededError`，**body 里直接挂 `prompt` 字典**（不是先 raise 再 build——route 层直接 `raise ApiError(409, ..., **exc.prompt)`，客户端拿到 prompt 后渲染"压缩 or 丢弃 or 强制"三选一 dialog）
    - `auto_compress_enabled=True` 且总占用 ≥ 80% ceiling → create 内自动触发 `_auto_compress_pass`（按 created_at asc 遍历，已达 `COMPRESSION_RATIO_TARGET=0.4` 的跳过——避免反复压已压过的 payload）
    - `resolve_capacity(action="compress"|"drop"|"force")` 三分支：
      - compress：跑 auto-compress pass，返 `total_after` + `compressed` 计数
      - drop：删最旧的直到 incoming_bytes 装得下，返 `dropped` 计数
      - force：no-op，返 `ceiling` + `total_after` 供 caller log 操作者决策
  - **清理** `prune_expired` 删 `expires_at ≤ now` 的，返删除数；route 层有 `?dry_run` 选项

#### 接入
- `state.py`：加 2 个 bucket（`safety_snapshots` / `backup_policies`）+ `reset_for_testing` 清空
- `utils/ids.py`：加 `gen_safety_snapshot_id` (前缀 `sas_`) / `gen_backup_policy_id` (前缀 `bkpol_`)
- `stubs/__init__.py`：加新子模块到 import 列表 + `seed_all()` 调 `snapshots.seed_default()`（只 seed policy 记录；不 seed snapshot）+ `__all__`
- `routes/__init__.py`：`xijian_api.routes.xijian_backups` 加进可选路由表
- `routes/xijian_backups.py`（~200 行）：snapshots list/get/post/delete/compress + capacity get/resolve（409 prompt）+ prune（dry_run 支持）+ policy get/put/delete
- `tests/conftest.py`：加 `snapshots.reset_for_testing()` 到 reset 链（**顺序**：`mcp` reset 后调 `snapshots` reset，这样 `snapshots.reset_for_testing` 把 policy 记录也清了，下一轮 test 走 `_ensure_default_policy` 重新 seed）

#### A5.4 → A5.3 跨章联动（收 A5.2 notes 留的口子）
- `stubs/overload.py` 触发时**多**写一条 A5.3 `create_snapshot(scope=mixed, target_id=event_id, reason=overload)`——`protection.snapshot()` 那条老路径**保留**（A0.5 rollback-style hand-off），A5.3 是 archive hand-off。两条 bucket 双写，operator 角度都是"overload event 触发的快照"，但 A0.5 走 rollback 流程、A5.3 走 capacity 流程
- 新增 1 个 A5.4 → A5.3 联动测试 `test_a53_backup_snapshot_written` 验证 trigger 后 A5.3 列表有 1 条 `reason=overload` / `scope=mixed` / payload 携带 `tier` + `triggered_metrics` + `action`

#### 测试（105 个新 case，0 flaky）
- `test_xijian_backups.py`（104）：纯函数（estimate / compress / seq / scope+reason 验证）10 / policy CRUD 含全字段 + 校验 13 / snapshot CRUD + deep-copy 16 / capacity 16（含 force / prompt body 携带 / 超限 auto-promote 3 oldest 候选）/ 压缩重压 + 0.4 比例 target 4 / 过期清理 dry_run+real 3 / lifecycle 2 / HTTP 全 11 端点 26 / 鉴权 11
- A5.4 → A5.3 联动测试 1 个

#### 真实启动验证
端到端跑通：GET `/v1/xijian/backups/policy` → 5 GiB + auto_compress=True / POST snapshot → `sas_` id + size 57B + ratio 1.075（zlib on tiny dict 大于原 size 正常，真实 backup 都是 KB+ 量级） / GET capacity → `current_total=57 / ceiling=5GiB` / PUT policy max_total_bytes=50 → POST 大 payload → 409 + `action=prompt` / POST `resolve/force` → 200 / DELETE policy 恢复默认。

### 没动的（与原因）

#### 1. 真实 zstd **没接**（用 zlib 模拟）
**现状**：AC-3 写"压缩采用 zstd"。本轮 stub 用 `zlib.compress(payload, level=6)` 做"压缩后字节数"，接口形态与 zstd 完全相同（bytes out, sizes in）。
**为什么留**：zstd 库（`zstandard`）是 optional dep，引入会给单文件 stub 加 binary 依赖。stub 接口已经按 zstd 形态设计，**未来 SQL 落库章节**加 `zstandard` 到 `pyproject.toml` 即可，改动只有 `_compress_bytes` 函数体那一行。
**接谁做**：C2.x 数据层持久化（或 C5 提交链路顺便）。**测试已用 zlib 真压验证**：对 10 KB JSON 重复字符 payload 压缩比 ≈ 0.0001（远小于 AC-3 要求的 0.4 上限），spec 在真 backup 体积下轻松满足。

#### 2. 真正的"压缩率 ≥ 0.4"在 stub 下不强制
**现状**：AC-3 测的是"平均压缩比 ≥ 0.4"——spec 是写"系统整体"还是"每条"没说清。本轮 stub 不卡压缩比（小的 dict 压出来比原 dict 还大，ratio > 1 是 zlib 头开销）。**真实 backup 体积**都是 KB+ JSON 重复内容，zlib ratio 远低于 0.4。
**为什么留**：卡 ratio 会让"传一个新 dict 进 create_snapshot"都返错，UX 不可用。spec 关心的是"系统日积月累的备份平均能压到 40% 以下"——这在真实场景自然满足。
**接谁做**：未来如果 operator dashboard 想加"压缩比监控"，调 `get_total_bytes()` / 累计 `original_size_bytes` 算总平均 ratio 即可，stub 已经保留了 `original_size_bytes` 字段。

#### 3. A5.2 safety_stop confirm → A5.3 双写 **没接**（A5.4 那条已接）
**现状**：A5.2 safety_stop `confirm_safety_stop` 完成后**没有**额外写一条 A5.3 `reason=safety_stop` 的归档条目。
**为什么留**：A5.2 notes 写"等 A2 chat pipeline 起时一并接"——confirm 流程是 A2 chat pipeline 的下游，单独在 A5.3 stub 里加 cross-link 会形成"在 A2 不知道 A5.3 / A5.3 不知道 A2"的双向耦合。理想位置是 A2 chat 起时加 1 行 `snapshots.create_snapshot(scope=world, target_id=cid, reason=safety_stop, ref_id=mcp_snap_id)` 复用 A5.3 的 capacity 计数。
**接谁做**：A2 chat pipeline 章节起时，5 行代码（`mcp.confirm_safety_stop` 末尾调一次 `snapshots.create_snapshot`）。本轮 A5.4 走 overload 路径已经落地同样模式，可参考。

#### 4. `MAX_SINGLE_SNAPSHOT_BYTES = 500 MiB` **没做成可配**
**现状**：单 snapshot 500 MiB 上限是 module-level 常量，operator 改不到。
**为什么留**：spec 没说要 operator 配这条；500 MiB 已经远大于"任何合理 backup payload"（一个世界 1 万字 / 1 万 NPC 关系 / 100 万 memory 条目 JSON 大约几十 MB）。如果未来某天真的需要更大单条，把常量移到 policy 即可。
**接谁做**：C5 或 A2 chat pipeline 真实接入时看实际 payload 体积再决定要不要暴露。

#### 5. 定时 tick 线程 **没起**（spec AC-1 "默认每小时 1 次"）
**现状**：spec 写"默认每小时 1 次 + 关键事件触发"。本轮只给了"关键事件触发"路径（A5.4 overload / A5.2 safety_stop 都双写 A5.3），**定时 tick 没起后台线程**。
**为什么留**：conftest 模式（`XIJIAN_STATE_TICK=0` / `XIJIAN_NPC_TICK=0` 等）说明"background tick 默认关"。本轮 A5.3 跟着同一套规矩——不主动起 tick。operator 真要定时备份可以写个 cron / launchd 调 `POST /v1/xijian/backups/snapshots`。
**接谁做**：A5.3 真起时序的章节（约 20 行 Python thread + `_lock_for_testing` 配套），或者 client 端 (Pywebview) 起 launchd / Windows Task Scheduler 调 server API。

### 跨章节联动点（之后模块会碰 A5.3 的）

- **A1.1 / A1.2 记忆**：spec AC-1 "受保护模块列表至少包含 `memory_entries`"——A5.3 dump 时如果 `state.memory` 里有敏感条目（API key / 密码），应该在 sanitize 阶段 scrub。**本轮 A5.3 无 sanitize**（store-and-forget 设计），由 A5.2 mcp_snapshots 那条 sanitize 路径兜底。**本轮没接**
- **A2 chat pipeline**：见"没动的 #3"——A5.2 safety_stop confirm → A5.3 双写是最大联动缺口
- **A4.1 事件调度**：fire `kind=incident` / `kind=major` 的事件是否需要触发 A5.3 dump？spec "关键事件触发"没明列哪些算"关键"。**本轮没接**（操作者按需调 `/v1/xijian/backups/snapshots` 即可）
- **A4.4 经济系统**：wallet balance 大幅变动（如 theft 成功 / 大额 purchase）算不算"关键事件"？**本轮没接**
- **A5.1 输出审查**：A5.1 audit_log 是否纳入 A5.3 自动备份？spec 附录 A 写"`safety_audit_log` / `backup_policies`" 是 A5.3 / A5.4 域，**A5.1 safety_audit_log 没列**——本轮 A5.3 默认**不**纳 safety_audit_log（体积可能爆炸，operator 决策）。如要纳入，把 `state.safety_audit_log` 加到 dump payload 的 extra 字段即可
- **A5.2 MCP 防护**：见"没动的 #3" + A5.2 notes 留的口子已在 A5.4 overload 路径收掉（safety_stop 那条留 A2 收）
- **A5.4 过载防护**：**本轮已接**——A5.4 trigger 时双写 A5.3（`reason=overload`）。spec "关键事件触发"的最自然实现
- **A6 实时通话**：实时通话的 chat 比普通 chat 更可能产生关键状态变化——A5.3 是否要 trigger on call start / end？**本轮没接**（产品决策）
- **A7 主动发起**：主动发起的 chat 算"关键事件"吗？**本轮没接**
- **A8 桌宠 / 壁纸**：桌宠气泡框的 user actions 算"关键事件"吗？**本轮没接**

### 文档里的 `[TODO]` 状态
v2 §A5.3 **没有** `[TODO]` 标记，spec 段落是干净的。本轮没摘除任何 TODO（因为没）。

### 测试覆盖情况
- `snapshots` stub 104 个 case：纯函数 10（estimate 2 / compress 2 / seq 1 / scope+reason 验证 5）/ policy CRUD 13 / snapshot CRUD 16 / capacity 16 / 压缩 4 / 清理 3 / lifecycle 2 / HTTP 26 / 鉴权 11
- A5.4 → A5.3 联动测试 1 个
- 总：105 个新 case，**1667** 总（1562 基线 + 105 新），0 回归

**缺口**：
- **真实 zstd 落库**——见"没动的 #1"
- **A5.2 safety_stop confirm → A5.3 双写**——见"没动的 #3"
- **定时 tick 线程**——见"没动的 #5"

---

## 2026-07-20 · A5.2 MCP 防护实装（从零起）

### 任务来源
v2 spec §A5.2 列了 5 个产品故事（黑名单 100% 拦截 / 全局快捷键安全终止 / 白名单明示允许 / freeze→dump→confirm→sanitize→reload 终止后流程 / 受保护模块备份）+ 4 个验收标准（AC-1 黑名单 100% 拦截 / **AC-2 安全终止 < 200ms** / AC-3 恢复后 AI 从备份继续 / AC-4 备份存专用文件夹 + 受保护模块覆盖）+ 边界场景（多次连续安全终止 → 锁定模式冷重启 / MCP 进程僵死 → 强制 kill -9 重启）。spec 数据模型引用了 `mcp_action_blacklist` 表 + A5.3 的 `safety_snapshots`（A5.3 还没起）。spec 里有 1 个 `[TODO]`（全局快捷键默认 ⌃⌥⌘Q / Win+Alt+Shift+Q）。

盘点代码：state.py **完全没有** `mcp_rules` / `mcp_audit` / `mcp_freezes` / `mcp_snapshots` 这 4 个 bucket，没有 stub、没有路由、没有测试——**100% 从零起**。

### 已完成（实测一遍）

#### 范围划分（先想清楚再做）
A5.2 spec 同时包含两类东西：
1. **服务器侧权威性**（core stub 范畴）：rulebook / gate 决策 / freeze state machine / snapshot dump+restore+sanitize / 审计 / per-world policy
2. **桌面客户端侧**（Pywebview 范畴，不在 core）：全局快捷键监听 / UI 确认弹窗 / 进程 SIGFREEZE 实际发信号 / kill -9 MCP 进程

本轮只做 #1，#2 走"等 Pywebview 客户端起时调用 server 侧 API"的路径——server 是**真值源**，客户端观察 + 触发。这是和 A5.1 / A5.4 同一套分工。

#### 新建 stub
- `stubs/mcp_rules.py`（~350 行）：8 种 `action_kind`（`file_delete` / `file_write` / `file_read` / `shell` / `network` / `app_launch` / `settings_modify` / `system_cmd`），2 种 `mode`（`blacklist` / `whitelist`），`severity ∈ [1, 5]`，`is_active` A/B 开关，pattern 上限 4 KB，broken-regex 静默跳过，`match_action_rules` 热路径按 severity desc 排序 + **unknown kind 拒绝匹配**（spec 边界：unknown action_kind 不能 fallback 到别的 kind 的规则，必须 deny-by-default）
- `stubs/mcp.py`（~900 行，三大子系统）：
  - **Gate `check()` 决策树** 7 个分支按顺序短路：
    1. A5.4 overload recovery 窗口 → `allowed` + `blocked=overload_active`（不升级 deny；A5.1 / A4.4 同模式）
    2. world 在 lockout → `denied_lockout` + `blocked=world_lockout`
    3. world 有 pending freeze → `denied_frozen` + `blocked=world_frozen`（不返 freeze_id 因为客户端在 confirm 流程中，自己知道是哪个）
    4. blacklist hit → `denied` + `blocked=blacklist_hit` + `matched_rule`（severity 最高的）
    5. whitelist hit → `allowed` + `matched_rule`
    6. no match + policy.default=deny → `denied` + `blocked=default_deny_no_match`
    7. no match + policy.default=allow → `allowed`（黑名单兜底）
    - **Self-crash fallback**：scan 内部 try/except，任何异常 → `verdict=denied_crashed` + `blocked=check_crashed` + `reason=check_crashed: <ExceptionClass>`
  - **Safety-stop 状态机** `safety_stop` / `confirm_safety_stop` / `cancel_safety_stop`：
    - 6 状态：`frozen`（init 后初始） / `awaiting_confirm`（dump snapshot 之后） / `sanitizing`（restore 中间状态，目前合并在 confirm 内） / `restored`（confirm 成功） / `cancelled`（cancel 路径） / `lockout`（3-in-60s 触发）
    - **Lockout 触发**：60s 窗口内累积 3 次 safety_stop → 当前 freeze 状态转 `lockout` + per-world `lockout_until = now + 600s` 持久化 + 后续 `check()` 全返 `denied_lockout` + 后续 `safety_stop` 抛 `MCPLockoutError`（route 层 409）
    - **`clear_lockout(world_id)` 同时清空 `_FREEZE_HISTORY[world_id]`**——否则 cold restart 后下一个 safety_stop 仍会立刻再触发 lockout（4-in-60s 窗口内）。这是 spec "要求冷重启" 的字面解释：操作者主动 reset 必须重置历史
  - **Snapshots** `dump_snapshot` / `sanitize_snapshot` / `restore_snapshot`：
    - **`PROTECTED_BUCKETS = ("worlds", "characters", "memory", "sessions")`** 常量 = spec AC-4 "受保护模块" 集合。dump 时遍历，deep-copy 进 `payload`（改 payload 不影响 live state）
    - `file_path = "mcp_snapshots/<snap_id>.json"` — **服务端硬编码**，request body 里的 path 字段**不读不写**（防止路径逃逸出备份目录）
    - `sanitize_snapshot` 复用 A5.1 的 `state.safety_rules` 里所有 active 的 `forbidden_word` 规则做字段级 scrub（**只**走字符串叶子，dict key=`__meta` 跳过，循环引用防护）；scrub 出的字符串用 `[sanitized]` 替换
    - `restore_snapshot` 先调 `sanitize_snapshot` 兜底（即使 caller 跳过了显式 sanitize）——AC-3 "恢复后 AI 必须从备份的上下文继续" 的隐含要求
  - **Audit log** 每次 `check()` 写一条，5 个 verdict（`allowed` / `denied` / `denied_lockout` / `denied_frozen` / `denied_crashed`），3 个 module-level `_seq` 计数器（audit / freeze / snapshot）保证同秒插入的稳定排序，snippet 240 字符截断

#### 接入
- `state.py`：加 4 个 bucket（`mcp_rules` / `mcp_audit` / `mcp_freezes` / `mcp_snapshots`）+ `reset_for_testing` 清空
- `utils/ids.py`：加 `gen_mcp_rule_id` / `gen_mcp_audit_id` / `gen_mcp_freeze_id` / `gen_mcp_snapshot_id`（前缀 `mcpr_` / `mcpa_` / `mcpf_` / `mcpsnap_`）
- `stubs/__init__.py`：加 2 个新子模块到 import 列表 + `seed_all()` 调用 + `__all__`
- `routes/__init__.py`：`xijian_api.routes.xijian_mcp` 加进可选路由表
- `routes/xijian_mcp.py`（~400 行）：
  - `POST /v1/xijian/mcp/check` — gate 热路径
  - `GET/POST/GET/PATCH/DELETE /v1/xijian/mcp/rules[/:id]` — rules CRUD
  - `GET /v1/xijian/mcp/audit[/count]` — 审计查询
  - `GET/PUT/DELETE /v1/xijian/mcp/policy/:wid` — per-world policy（含 `clear_lockout` 走 `set_world_policy(clear_lockout=True)`）
  - `POST/GET /v1/xijian/mcp/safety_stop` + `GET /v1/xijian/mcp/safety_stop/:id` + `POST .../confirm` + `POST .../cancel` — 状态机
  - `GET /v1/xijian/mcp/snapshots` + `GET /:id` + `POST /` + `POST /:id/sanitize` + `POST /:id/restore` — 快照 CRUD
  - `POST /v1/xijian/mcp/dev/crash` — XIJIAN_DEV=1 演练 rulebook 自崩 fallback
- `tests/conftest.py`：加 2 个新 stub 的 `reset_for_testing`（reset 顺序：`mcp_rules.reset_for_testing()` 在前，再 `mcp.reset_for_testing()`；这样下一轮 test 的 sanitize 拿到的 active `forbidden_word` 是空的）

#### 测试（262 个新 case，0 flaky）
- `test_xijian_mcp_rules.py`（105 个 case）：纯函数（kind/mode/pattern/severity 验证 + regex compile + broken regex）/ CRUD 26 / list_active 按 severity desc + 按 kind+mode 过滤 4 / list_all + filter 5 / update（含 immutable id/created_at）10 / delete 2 / match_active_rules 10（unknown kind 不匹配 / empty payload / broken regex 跳过 / case-insensitive）/ HTTP CRUD 18 / 鉴权 5
- `test_xijian_mcp.py`（157 个 case）：纯函数（flatten_payload 含 dict/list/nested/depth-limit / truncate / seq 3 个计数器 / world policy / lockout 过期自动清）22 / audit 12 / gate `check` 全 7 分支（overload / lockout / frozen / blacklist / whitelist / default_deny / default_allow / self-crash 含 audit 写入验证）20 / safety-stop 状态机 18（init / pending-freeze 拒绝 / 3-in-60s lockout / lockout 跨世界隔离 / clear_lockout 重置 + 清历史 / list+filter+limit / confirm 跑 dump+sanitize+restore 全套 / cancel 释放世界 / 状态守卫）/ snapshot 26（dump+deep-copy 隔离 / protected buckets 全覆盖 / sanitize 含 A5.1 forbidden_word 联动 / sanitize 跳过 inactive 规则 / sanitize 跳过 __meta / sanitize 幂等 / restore auto-sanitize 兜底）/ lifecycle 2 / HTTP 47（check / audit list+count+filter / policy CRUD / safety_stop 全 11 端点含 409 lockout_active + 409 freeze_pending / snapshots 全 9 端点 / dev crash 含 403 gate）/ 鉴权 16

#### 真实启动验证
端到端跑通：world → 3 rules 创建（blacklist `rm` severity 5 / blacklist `shutdown` severity 5 / whitelist `^chrome$` severity 3）→ check `rm -rf /` → `denied` + matched_rule=blacklist / check `ls -la` → `denied` + `default_deny_no_match`（默认 deny 政策） / check `chrome` → `allowed` + matched_rule=whitelist / `safety_stop(world_id=w, reason='test')` → `frozen` / `confirm` → `restored` + snapshot_id 已写入 + restore_summary 4 个受保护 bucket 全恢复（`worlds` / `characters` / `memory` / `sessions`）/ audit 3 条全部可查。

### 没动的（与原因）

#### 1. AC-2 "安全终止响应延迟 < 200ms" **没法在 server 侧验证**
**现状**：AC-2 测的是**端到端**快捷键 → MCP 进程冻结的延迟，server 侧的 `safety_stop` 调用本身是内存操作（us 级），但 spec 关心的是全局快捷键监听 → 跨进程 IPC → 服务端 → MCP 进程 SIGFREEZE 的总时长。本轮只给了 server 侧 API，**没有**全局快捷键监听。
**为什么留**：快捷键监听是 Pywebview 客户端（macOS 用 `pynput` / Windows 用 `keyboard`）的活儿，server 没法独立验。客户端起时需要 1) 在 `mavis` 主循环或 Pywebview 窗口里注册快捷键 2) 触发时直接调 `client.post("/v1/xijian/mcp/safety_stop", ...)` 3) 拿 freeze_id 后调客户端自己的"显示确认弹窗"逻辑 4) 用户点确认 → 调 `confirm_safety_stop`、点取消 → 调 `cancel_safety_stop`。
**接谁做**：Pywebview 客户端起时（约 30-50 行 JS + Python 桥接 + 端到端 timing 测试）。**注**：server 侧从快捷键 fire 到 `safety_stop` 入库 < 1ms，client 侧的 latency 主要在 IPC 通道，不是 server 能优化的。

#### 2. 全局快捷键默认 ⌃⌥⌘Q / Win+Alt+Shift+Q `[TODO]` **没摘**
**现状**：v2 spec 写"[TODO: 默认 ⌃⌥⌘Q / Win+Alt+Shift+Q]"。本轮 server 侧**没有**任何"快捷键"的概念（也没必要有）——server 接收的是已触发后的 `safety_stop` 调用。
**为什么留**：同 #1，桌面客户端域。server 可以接受"任何来源"（hotkey / 程序 / 调试命令）的 `safety_stop` 请求。
**接谁做**：Pywebview 客户端起时 1) 在 settings 加 "安全终止快捷键" 字段（默认 ⌃⌥⌘Q，Win 上 Win+Alt+Shift+Q）2) 启动时注册 3) 触发 → 调 `/v1/xijian/mcp/safety_stop`。v2 spec 这个 `[TODO]` 在客户端起来时一并摘除。

#### 3. `mcp_action_blacklist` 表 vs `mcp_rules` 表 **没分两张**
**现状**：spec §A5.2 数据模型写 `mcp_action_blacklist`（只有黑名单）。本轮 `mcp_rules` 是**单表双 mode**（`mode=blacklist` 或 `mode=whitelist`），没有分两张物理表。
**为什么留**：spec 写"黑名单：删除系统文件 / 关机 / 修改安全模块"+"白名单：明示允许的动作"——并列的两种 list 放一张表是规范化（mode 列控制）。SQL 层面分两张表的好处是索引更窄 / 写入并发可分；坏处是 CRUD 端点要写两份代码。本轮 stub 端代码放单表，**真实 SQL 落库时**可以拆成 `mcp_action_blacklist` + `mcp_action_whitelist` 两张表（同 `mode` 列约束 + 跨表 unique id），API 形态不变。
**接谁做**：SQL 落库章节（应该是 C2.x 数据层持久化）。

#### 4. 真实 `kill -9` + MCP 进程重启 **没接**
**现状**：spec 边界场景 "MCP 进程僵死 → 强制 kill -9 并按恢复流程重启"。本轮 server 侧**不拥有** MCP 进程——MCP 进程是桌宠客户端的子进程，server 通过 HTTP 协议交互。
**为什么留**：跨进程问题。客户端侧的 recovery 流程是：1) watch MCP 子进程的 PID 2) 进程无响应 > 5s → `os.kill(pid, SIGKILL)` 3) 用最近的 snapshot 重新拉起 MCP 4) 通知 server 调 `/v1/xijian/mcp/snapshots/:id/restore` 让 server 状态从备份恢复。
**接谁做**：Pywebview 客户端起时。**server 侧可以做的**：暴露一个 `POST /v1/xijian/mcp/recover` 端点接收"MCP 进程已重启 + 客户端要求重载"的信号，本轮**没加**（不在 A5.2 核心 scope；recovery 走 `restore_snapshot` 路径已经覆盖）。如果客户端起时觉得需要单独端点再加。

#### 5. 没有"安全模块受保护"的具体清单
**现状**：v2 §A5.2 写"修改安全模块"是黑名单动作之一，但没说哪些文件算"安全模块"。本轮 `KIND_SETTINGS_MODIFY` action_kind 给出来了，**没有**内置默认规则（operator-curated）。
**为什么留**：黑名单内容是 operator 决策（产品+合规层面），不属于 stub 默认值。`safety_rules` 同模式（无默认 forbidden_word / ooc_pattern）。operator 配的示例规则会在 Pywebview 客户端 first-run 时一次性 seed 进去（这一段也走客户端域）。

### 跨章节联动点（之后模块会碰 A5.2 的）

- **A1.1 / A1.2 记忆**：dump snapshot 时如果 `state.memory` 里有敏感条目（API key / 密码），sanitize 应该 scrub。**本轮** A5.1 `forbidden_word` 复用兜底；如果未来 operator 想区分"内容敏感"和"凭证敏感"，需要 A5.2 扩 `sanitize` 的策略源（既用 A5.1 又用专门的 credential scanner）。**本轮没接**
- **A2 chat pipeline**：模型做 tool call 之前必须过 `check()`。**本轮** `stubs/mcp.check` 已 ready，**没**接到 `stubs/chat.complete()`。A2 chat pipeline 章节起时在 tool_call dispatch 入口前插 `mcp_stub.check(action_kind=tool_kind, args=tool_args, world_id=wid)`——`verdict == 'allowed'` 才真发，否则返 fallback。**本轮没接**
- **A3.2 角色状态**：高 sick / 濒死状态的 NPC 更可能误触发危险 tool call——`check()` 应该在 `character_id` 已知 + 该角色状态危险时自动 +1 严格（参考 A5.1 的 `set_safety_threshold` 联动）。**本轮没接**
- **A4.1 事件调度**：fire 战斗类事件时 world `is_dangerous` 会被 A5.1 改成 true；A5.2 没有"dangerous world 自动收紧 MCP 政策"的联动（目前 `default=deny` 是稳态配置；操作者想严格化只需 PUT policy.default=deny）。**本轮没接**
- **A4.2 NPC 调度**：高 importance NPC 调用敏感 tool 时，决策应该更保守。**本轮没接**（gate 只看 action_kind + payload + world policy；character_id / npc_id 留作未来扩展）
- **A4.4 经济系统**：钱包 balance < 0 的 user 更可能铤而走险（黑名单模式？）；A5.2 没有联动。**本轮没接**
- **A5.1 输出审查**：本轮已经**双向联动**了：1) `sanitize_snapshot` 复用 A5.1 `forbidden_word` 规则 scrub 快照 2) A5.1 之前留的"A5.2 tool_call stage 没接"现在已 ready——A5.1 + A5.2 是"内容审核 + 行为审核"双闸。**已接（单向 A5.1 → A5.2）**
- **A5.3 自动备份**：A5.2 的 `dump_snapshot` 与 A5.3 的 `safety_snapshots(scope=safety_stop)` 数据模型是**同一张表的两个写入路径**。A5.3 起时需要决定 1) A5.2 snapshots 是否进 A5.3 总表 2) A5.3 的"压缩 / 空间上限"策略是否覆盖 A5.2。spec 没明说，本轮 A5.2 `mcpsnap_` 是独立 bucket，**等 A5.3 起时合并决策**。
- **A5.4 过载防护**：本轮已接——A5.4 recovery 窗口内 `check()` 短路放行（`reason=overload_active_short_circuit`）。见 `mcp.py:_is_overload_active`
- **A6 实时通话**：语音 call 期间 MCP tool call 概率低（口语化交互），但**安全终止**仍然需要工作——A6 客户端起时不要屏蔽全局快捷键。**本轮没接 / 不需要接**（server 侧无差别）
- **A7 主动发起**：AI 自己起的 chat 同样可以触发 tool call——A5.2 `check()` 对所有 source 一视同仁。**不需要单独接**
- **A8 桌宠 / 壁纸**：桌宠气泡框触发 tool call（如"帮我开 X 应用"）必须过 A5.2 gate。**本轮没接**（等 A8 客户端起时调）

### 文档里的 `[TODO]` 状态
v2 §A5.2 有 1 个 `[TODO]`："[TODO: 默认 ⌃⌥⌘Q / Win+Alt+Shift+Q]"——**本轮没摘**。server 侧无快捷键概念；客户端起时一并摘除。

### 测试覆盖情况
- `mcp_rules` stub 105 个 case：纯函数 30（kind 8/mode 4/pattern 6/severity 11/compile 3）/ CRUD 22 / list_active 4 / list_all 5 / update 10 / delete 2 / match_active_rules 10 / HTTP 18 / 鉴权 5
- `mcp` stub 157 个 case：纯函数 22（flatten 8 / truncate 4 / seq 4 / world policy 10 / lockout 过期 2）/ audit 12 / gate 7 分支 20 / safety-stop 状态机 18 / snapshot 26 / lifecycle 2 / HTTP 47 / 鉴权 16
- 总：262 个新 case，**1456** 总（1194 基线 + 262 新），0 回归

**缺口**：
- **AC-2 (latency) 没法在 server 侧验**——见"没动的 #1"
- **全局快捷键 + UI 确认弹窗 + SIGFREEZE 真实信号没接**——见"没动的 #1 / #2"，需要 Pywebview 客户端
- **真实 `kill -9` + MCP 进程重启没接**——见"没动的 #4"
- **`mcp_action_blacklist` SQL 落库**——见"没动的 #3"
- **A2 chat pipeline 集成**——最大的 server 侧联动缺口；A2 起时插 `check()` 即可

---

## 2026-07-19 · A5.1 输出审查实装（从零起）

### 任务来源
v2 spec §A5.1 列了 2 张表（`safety_audit_log` / `safety_rules`）+ 5 个产品故事（OOC / 危险场景 / 帕姆严格度 / 输出后审 / 输入预审 / 人设保护 / 例外机制 / 工具调用审计）+ 3 个验收标准（AC-1 OOC 触发率 < 1%（**带 [TODO] 评测集**）/ AC-2 危险场景例外必须显式记录 / AC-3 所有拦截事件可查询）+ 边界场景（审查模块自身崩溃 → 降级为最严格档）。盘点代码：state.py **完全没有** `safety_audit_log` / `safety_rules` 这 2 个 bucket，没有 stub、没有路由、没有测试——**100% 从零起**。

### 已完成（实测一遍）

#### 新建 stub
- `stubs/safety_rules.py`（307 行）：3 种 `rule_kind`（`ooc_pattern` / `injection_pattern` / `forbidden_word`），`severity ∈ [1, 5]`，`is_active` A/B 开关，pattern 上限 4 KB，broken-regex 静默跳过（不 crash scan），`match_active_rules` 热路径按 severity desc 排序
- `stubs/safety.py`（567 行）：
  - **`scan_input`** 决策树：injection 必 block（不区分 severity）/ forbidden word 按 severity 分 `warn` / `block` / `hard_block`（threshold+2）/ clean → `pass`；A5.4 overload recovery 窗口内短路放行
  - **`scan_output`** 决策树：OOC 在 `world.is_dangerous=True` **且** `event_tags ⊇ {dangerous / danger / extreme / fatal / catastrophic}` 时转 `allow_with_exception`（AC-2 显式记录 reason `ooc_in_dangerous_scene`）否则 block（**双信号必须同时满足**，单信号 default-deny）
  - **Self-crash fallback**：scan 内部 try/except，任何异常 → `verdict=hard_block` + `blocked=scan_crashed`（spec 边界场景"审查模块自身崩溃 → 降级为最严格档，不绕过"）
  - **Audit log** 每次 scan 写一条，5 个 verdict（`pass` / `warn` / `block` / `hard_block` / `allow_with_exception`），2 个 stage（`pre_input` / `post_output`），`_seq` 单调计数器保证同秒插入的稳定排序，snippet 240 字符截断
  - **World policy**：`is_world_dangerous(world_id)` / `set_world_dangerous(world_id, bool)` + per-world `set_safety_threshold(world_id, int)`，in-memory `reset_world_policy(world_id)` 给 A4.2 world-reset 调

#### 接入
- `state.py`：加 2 个 bucket（`safety_audit_log` / `safety_rules`）+ `reset_for_testing` 清空
- `utils/ids.py`：加 `gen_safety_audit_id` / `gen_safety_rule_id`（前缀 `saf_` / `rule_`）
- `stubs/__init__.py`：加 2 个新子模块到 import 列表 + `seed_all()` 调用 + `__all__`
- `routes/__init__.py`：`xijian_api.routes.xijian_safety` 加进可选路由表
- `routes/xijian_safety.py`（275 行）：scan input/output + rules CRUD + audit list/count + per-world policy get/put/delete + dev crash 演练端点
- `tests/conftest.py`：加 2 个新 stub 的 `reset_for_testing`

#### 测试（150 个新 case）
- `test_xijian_safety_rules.py`（71）：纯函数（kind/pattern/severity 验证 + literal vs regex 编译）/ CRUD / list_active 按 severity desc 排序 / match_active_rules 各种场景（inactive skip / kind 过滤 / broken regex 跳过 / forbidden word case-insensitive）/ HTTP / 鉴权
- `test_xijian_safety.py`（79）：纯函数（snippet 截断 / verdict-from-match / event_is_dangerous 6 种 tag）/ audit record+list+count（filter / limit / newest-first）/ scan_input 全分支（clean / injection 5/3/1 severity / forbidden word 4/1 / overload）/ scan_output 全分支（clean / OOC in safe / OOC in dangerous + tag / OOC in dangerous + wrong tag / OOC in dangerous but world not dangerous / forbidden word / overload）/ **scan 自身崩 fallback `hard_block`**（monkeypatch `match_active_rules` raise RuntimeError，验证 input + output 都降级为 `hard_block`）/ world policy / HTTP（scan / audit / policy / dev crash）/ 鉴权

#### 真实启动验证
端到端跑通：world → 3 rules 创建 → clean input pass / injection block / forbidden word block / OOC in safe block / 切 `is_dangerous=True` + dangerous tag → OOC 改 `allow_with_exception`（reason 写 `ooc_in_dangerous_scene`）/ audit list 5 条 / block count 3 条。

### 没动的（与原因）

#### 1. AC-1 评测集（"OOC 触发率 < 1%"）**没接**
**现状**：v2 spec AC-1 写 "[TODO: 用评测集验证]"。本轮给了 `count_for(verdict=...)` + `count_for(character_id=...)` 的 API 供评测工具调，但**评测集本身没建**——不是 stub 范畴。
**为什么留**：评测集是 C1.1 创作者域（"哪些回复算 OOC"需要人工标注）和 A1.2 / A2 chat pipeline 数据（"哪些 prompt 算 prompt injection"）的交集。两个下游都没起，建出来也是空架子。
**接谁做**：A2 chat pipeline + 评测工具起的时候（约 5-10 行 + 评测集 JSONL 文件），调 `safety_stub.count_for(character_id=cid, verdict='block') / count_for(character_id=cid)` 算 per-character OOC 触发率，spec 是 `< 1%`。

#### 2. 没改 `stubs/chat.py`（A2 chat pipeline 集成点）
**现状**：本轮提供的 `scan_input` / `scan_output` 是**独立 API**，**没有**直接接到 `stubs/chat.py` 的 `complete()` / `stream_chunks()`。意味着即使规则配齐，模型输出**目前**也不走审查。
**为什么留**：`stubs/chat.py` 815 行，修改它会动到 recall pipeline / `_run_recall_pipeline` / 后端选择 / streaming 等多处。A2 chat pipeline 是另一个章节的工作（"A2 chat 真实接入"），不在 A5.1 scope。
**接谁做**：A2 chat pipeline 章节起时，在 `complete()` 入口（line 698）调 `safety_stub.scan_input(text=last_user_msg, character_id=cid, world_id=wid)`，在返回前调 `safety_stub.scan_output(text=full_reply, character_id=cid, world_id=wid, event_tags=event_tags)`——`verdict == 'pass' | 'allow_with_exception'` 放行，其它 verdict 改 `safe_completion` 走 fallback 模板。约 30 行代码 + 1 个 tool call 走查（spec 功能清单第 5 条 "工具调用审计"）。

#### 3. 工具调用审计（spec 功能清单第 5 条）**没接**
**现状**：v2 §A5.1 提"所有 tool_call 必须可被审计"，但 A5.1 的 audit log schema (`safety_audit_log`) 是**按 scan 写一条**——没专门为 tool_call 设计。tool_call 的审计**天然应该**在 A5.2（MCP 防护）那章节落，因为 A5.2 要做黑名单 / 安全终止 / MCP 冻结 / sanitize 等，tool_call 在 MCP 进程里执行，不是 LLM 输出。
**为什么留**：A5.2 是更大范围（电脑控制防护），本轮只做"输出审查"这一档。
**接谁做**：A5.2 起来时，在 `safety_audit_log` 同一 bucket 加 `stage='tool_call'` 的写入路径（schema 扩展），共享 `record_audit()` 入口。预计 5 行代码。

#### 4. severity 跟 "verdict=block vs hard_block" 的映射规则是启发式
**现状**：`_verdict_from_match(severity, threshold)` 用 `severity >= threshold+2 → hard_block` 这种线性映射。这是 spec 没说清的——v2 只说 "severity 1~5" + "默认严格档"，没规定"多少分 = 硬 block"。
**为什么留**：现实里需要的是**可调**，不是写死。本轮给的是起点，操作员可以微调。
**接谁做**：等 A1.x 评测集跑出来有数据后，把这个映射换成数据驱动的（"severity 4 + 短文本 + OOC 出现 3 次以上 = 硬 block"）。约 10 行 + 评测结果。

#### 5. 帕姆严格度（US-A5.1-03）**没量化**
**现状**：spec US-A5.1-03 说"参考崩坏：星穹铁道的帕姆 AI 的审查严格度"。这是**主观**的：帕姆严格度 = ?
**为什么留**：帕姆的严格度本身是个**校准**问题，不是 stub 工程问题。本轮给了 `set_safety_threshold(world_id, int)` 跟 `DEFAULT_SAFETY_THRESHOLD=3` 起点，operator 可以调到 5（最严）来近似帕姆。
**接谁做**：跟评测集一起来——跑 A5.1 评测集，调 `threshold` 看哪个值下 OOC 触发率符合帕姆的标准。

#### 6. `_AUDIT_SEQUENCE` 模块全局计数器不会跨进程
**现状**：在单进程 stub 里 `_AUDIT_SEQUENCE` 永远单调递增。生产里换数据库后端时会**完全重写**这一段。
**为什么留**：spec 没说审计日志的存储；当前是 in-memory，跨进程用不上的就是单进程内排序。
**接谁做**：换数据库后端时（spec 没明说，但 stub-in-memory 是过渡），sort key 改 `created_at + rowid` 或者 `created_at + auto_increment_id`。

#### 7. dev crash 端点用 monkeypatch 注入 boom
**现状**：`POST /v1/xijian/safety/dev/crash` 把 `rules_stub.match_active_rules` 替换成抛 RuntimeError 的函数，跑一次 scan，然后恢复。
**为什么留**：spec 要"审查模块自身崩溃"路径可测，又**不能**真让 review 崩（生产环境影响大）。用临时 monkeypatch 注入是最干净的演练手段。
**接谁做**：不需要动——这个端点本来就是 dev-only，标 `XIJIAN_DEV=1` 才放行。

### 跨章节联动点（之后模块会碰 A5.1 的）

- **A1.2 记忆写入**：OOC 触发时，记忆模块应该知道"这次回复没发出"——避免后续 chat 时模型把"被 block 的回复"当成已说出口的。**本轮没接**
- **A2 chat pipeline**：见"没动的 #2"——这是最大一个口子
- **A3.2 角色状态**：sick 状态的 NPC 输出 OOC 概率高——`apply_field_change` 触发 sick 状态时**应**自动调 `set_safety_threshold(world_id, +1)`（更严格）。**本轮没接**
- **A4.1 事件调度**：fire `kind=incident` 的事件，A4.1 已经把 `affected_npcs` 填好——A5.1 应该让 `event_tags` 把 `incident` 算进 dangerous set。**本轮没接**（event_tags 现在只识别 5 个硬编码 tag，incident 不在列）
- **A4.2 NPC 调度**：NPC 算"我要说什么"时，OOC 模式的 NPC（高随机性）应该被**显式**打 "high_ooc_risk" 标签，让 `event_tags` 注入。A5.1 这边**只需** `set_safety_threshold(world_id, +1)` 收紧。**本轮没接**
- **A4.3 场景与互动**：scene_interaction 的某些 effect 可能让用户输入带新 prompt injection 模式——scan_input 已经在拦，但**没区分**"用户正常输入" vs "用户刚接受了 scene_interaction 暴露的文本"。**本轮没接**
- **A4.4 经济系统**：被偷骗后用户情绪可能转向，scan_output 的 OOC 检测应考虑"刚发生了情绪事件"作为 dangerous context 的一部分（event_tags 里加 `after_theft` / `after_scam`）。**本轮没接**
- **A5.2 电脑控制防护（MCP）**：见"没动的 #3"——本轮 A5.1 没做 tool_call stage
- **A5.3 自动备份**：safety_audit_log 是否需要被纳入自动备份范围？spec 没明说。本轮**默认**不纳入（体积可能爆炸），但需要 operator 决策
- **A5.4 过载防护**：本轮已接——A5.4 recovery 窗口内 scan_input / scan_output 短路放行（"overload_active_short_circuit" reason）。见 `safety.py:_is_overload_active`
- **A6 实时通话**：实时通话的 chat 输出比普通 chat 严格一档（语音语气难精确控制）——`scan_output` 应该在 call 阶段把 threshold 自动 -1 收紧。**本轮没接**
- **A7 主动发起**：主动发起的消息是 AI 自己起的，OOC 风险更高——`scan_output` 应该在 `source='character_initiated'` 时自动 +1 严格。**本轮没接**
- **A8 桌宠 / 壁纸**：桌宠气泡框内容是 chat 输出复用，scan_output 自动 cover。**不需要单独接**

### 文档里的 `[TODO]` 状态
v2 §A5.1 有 1 个 `[TODO]`："AC-1: OOC 触发率 < 1%（[TODO: 用评测集验证]）"——**本轮没摘除**。评测集是 C1.1 + A1.2 / A2 域的产物，A5.1 stub 只提供 `count_for` API。

### 测试覆盖情况
- `safety_rules` stub 71 个 case：纯函数 22（kind/pattern/severity validation + literal vs regex compile + VALID_KINDS）/ CRUD 22 / match_active_rules 8 / HTTP 14 / 鉴权 5
- `safety` stub 79 个 case：纯函数 22（truncate / worst_match / verdict_from_match / event_is_dangerous 8）/ audit 8 / scan_input 11 / scan_output 9 / self-crash 2 / world policy 8 / HTTP 16 / 鉴权 8
- 总：150 个新 case，**1194** 总（1044 基线 + 150 新），0 回归

**缺口**：
- **没接 A2 chat pipeline**（最大缺口）——见"没动的 #2"。一旦接，scan_input / scan_output 才有"实际作用"，本轮 A5.1 实质是"地基+API"
- **AC-1 评测集没跑**——见"没动的 #1"
- **没接 tool_call stage**——见"没动的 #3"
- **severity → verdict 的线性映射是启发式**——见"没动的 #4"

---

## 2026-07-15 · A4.4 经济系统实装（从零起）

### 任务来源
v2 spec §A4.4 列了 4 张表 (`world_currencies` / `wallets` / `transactions` / `world_economy_state`) + 4 个验收标准（AC-1 资金变动必写 transactions / AC-2 NPC 偷骗合理判定+冷却 / AC-3 用户可配是否允许非法手段 + 边界场景余额为负赊账 + 经济系统崩溃触发重置）。盘点代码：state.py **完全没有**这 4 个 bucket，没有 stub、没有路由、没有测试——**100% 从零起**。

### 已完成（实测一遍）

#### 新建 stub
- `stubs/world_currencies.py`（148 行）：按 `(world_id, code)` 复合主键，code 限定 `[A-Za-z0-9_]{1,16}`，decimals ∈ [0, 6]，cascade delete 检测 wallet / transaction 引用，`ensure_currency` 懒物化（orchestrator 兜底用）
- `stubs/wallets.py`（487 行）：按 `(owner_kind, owner_id, world_id, currency_code)` 复合主键，deposit / withdraw / transfer 三个底层操作，overdraft policy 默认禁用（按世界 `allow_overdraft` toggle 走），`delete_for_world` / `delete_for_owner` 级联删除
- `stubs/transactions.py`（294 行）：追加 only，8 种 `kind` (purchase / sale / theft / scam / reward / transfer / fine / repair)，FIFO `TXN_KEEP_PER_WORLD=5000` 限流，per-world / per-owner / per-kind / 全局 4 种 list，`summary` 聚合（total / total_volume / by_kind）
- `stubs/world_economy_state.py`（256 行）：每世界懒物化，`inflation_rate ∈ [-0.5, +0.5]` 锁死，`liquidity_index ∈ [0.5, 2.0]` 锁死，持有 `allow_illegal` / `allow_overdraft` 两个 per-world 政策开关，tick 函数按 `volume_delta` 推通胀 + 按 0.1 系数向 1.0 均值回归流动性
- `stubs/economy.py`（602 行）：orchestrator 统一 trade/crime 入口
  - **Trade verbs**: `purchase` / `sale` / `reward` / `transfer_user_to_user`，每个成功调用都写一条 `txn_stub.record`（AC-1）
  - **Crime verbs**: `attempt_theft` / `attempt_scam` 共享 `_attempt_crime` 内部，按 NPC `state_json.crime_theft_skill` / `crime_scam_skill` 算概率（默认 0.30 / 0.40），确定性 `hash(("economy_crime", npc_id, world_id, bucket))` 概率，30s per-NPC cooldown（**总是先消耗再判 roll**——防 pin 命中）
  - 偷盗目标 amount 自动 cap 到用户余额（防过载 overdraft）
  - 偷骗被 A5.4 overload recovery 短路（玩家不被过载惩罚）
  - 偷骗被世界 `allow_illegal` 政策 gate

#### 接入
- `state.py`：加 4 个 bucket（`world_currencies` / `wallets` / `transactions` / `world_economy_state`）+ `reset_for_testing` 清空
- `utils/ids.py`：加 `gen_currency_id` / `gen_wallet_id` / `gen_transaction_id` / `gen_economy_state_id`（前缀 `curr_` / `wlt_` / `txn_` / `eco_`）
- `stubs/__init__.py`：加 4 个新子模块到 import 列表 + `seed_all()` 调用 + `__all__`
- `routes/__init__.py`：`xijian_api.routes.xijian_economy` 加进可选路由表
- `routes/xijian_economy.py`（537 行）：3 套资源路由 + 6 个 trade/crime 端点 + dev-only tick 端点 + per-world economy summary
- `tests/conftest.py`：加 4 个新 stub 的 `reset_for_testing`（在 autouse `_reset_state` fixture 里）

#### 测试（282 个新 case）
- `test_xijian_world_currencies.py`（72）：纯函数（code/name/decimals validation）/ CRUD / 跨世界同 code 允许 / cascade delete / lazy default / HTTP 完整 round-trip / 鉴权
- `test_xijian_wallets.py`（67）：纯函数 / CRUD / `ensure_wallet` 幂等 / deposit 副作用 / withdraw 余额 + overdraft policy / transfer 原子性 + self-transfer 拒绝 / cascading delete / HTTP / 鉴权
- `test_xijian_transactions.py`（43）：纯函数（amount validation）/ CRUD / 7 种 list 路径 / FIFO 限流 / cascading delete / HTTP / 鉴权
- `test_xijian_economy.py`（100）：economy_state 纯函数 + 通胀流动性 tick + 政策 toggle + 4 个 trade verb 全路径（含 no_wallet / npc 余额不足 / currency 缺失） + 2 个 crime verb 全分支（allow_illegal_disabled / overload_active / cooldown / user_empty / no_user_wallet / failed_roll / success） + probability 辅助 + HTTP（purchase / sale / reward / transfer / theft / scam + state CRUD + dev tick + summary）/ 鉴权

#### 真实启动验证
跑了一遍端到端：world → currency → wallets (user 1000 + npc 0) → reward 500 to npc → purchase 100 → sale 50 → enable allow_illegal → summary 正确显示 1 reward + 1 purchase + 1 sale，total_volume=650。

### 没动的（与原因）

#### 1. 没做"商品 / 库存"系统
**现状**：spec §A4.4 提了"商品上架/购买/出售"，但 SQL schema 里**没有 goods / items 表**——4 张表里只有 currencies / wallets / transactions / economy_state。
**为什么留**：v2 没说商品的"哪个世界 / 谁持有 / 数量 / 单价"长什么样。做了就是发明 spec，可能跟 C1.1 创作者侧商品定义冲突。等 C1.1 起的时候再问设计决策（自创世界可能完全不需要商品概念——原神里没"背包"系统，崩铁也没）。
**接谁做**：C1.1 创作者工具 + US-A4.4-02（购买物品）起来时。这是**真正的设计决策**而不是工程活儿——不要猜。

#### 2. 没做 NPC 的 economy scheduler 主动偷骗循环
**现状**：`attempt_theft` / `attempt_scam` 是被动调用——得有人 POST 进来 / LLM agent 决定调用。
**为什么留**：spec §A4.4 流程图说 "N -> E: 决策：尝试盗窃/诈骗"——这步的"决策"归属 A4.2 NPC tick（NPC 算"我要不要偷"）还是 A1 chat pipeline（"模型决定偷"）？v2 没规定。
**接谁做**：A4.2 NPC tick 起背景线程时，每个 high_active NPC 每 tick 跑一次 "是否尝试犯罪" 决策（基于 personality 字段 + 随机）。或 A1 模型自己调 `attempt_theft`——A2 chat pipeline 加 tool 入口。当前不接。

#### 3. 没做"经济系统崩溃"的世界重置联动
**现状**：spec 边界场景"经济系统崩溃（极端通胀）→ 触发世界重置确认"。`tick()` 函数会写 `inflation_rate`，但**没监控**这个值。
**为什么留**：什么算"崩溃"？spec 没给阈值。`MAX_INFLATION_RATE=0.5` 是设计上的"绝不超"硬限，但"超过 0.3 持续 1 小时"这种业务阈值完全没定。
**接谁做**：业务阈值定下来后（约 2 行代码 + 1 个 `safety_snapshots` 写入）就接，路线：
```python
if state.world_economy_state[wid]["inflation_rate"] > 0.3:
    # 触发 A4.2 world 重置确认流程
    worlds_stub.preview_reset(wid)
```

#### 4. AC-1 写 transactions 强一致性靠 orchestrator
**现状**：钱包的 `deposit` / `withdraw` / `transfer` 是**直接**操作 `state.wallets`，**不**自动写 `state.transactions`。
**为什么留**：分两层 —— 低层是 wallet helpers（testable + 可被 admin tool 单独调用），高层是 economy orchestrator（保证 AC-1）。如果 wallet helpers 也写 transaction，会让"调整余额但不产生交易"的操作（admin 工具、测试）变得很难做。
**风险**：如果未来有人在 economy orchestrator **之外**直接调 wallet helpers，AC-1 会破。要么靠代码审查，要么未来给 wallet helpers 加个可选 `record=True` 参数兜底。
**接谁做**：文档已写明；如果未来真的出现绕过，orchestrator 改造成"所有余额变更必须经过它"的门面模式。

#### 5. 没做赃款 / 罚款 / 缴税系统
**现状**：8 种 `kind` 里 fine / repair 留了位但**没有 orchestrator 入口**。
**为什么留**：spec §A4.4 提了"非合法手段"（抢劫/诈骗/盗窃），但没提罚款 / 缴税 / 赃款追踪——这是监管类需求，v2 没规定。
**接谁做**：等设计决策（哪种"罚款"算合法操作？NPC 偷到的钱算"赃款"吗？谁有权没收？）。C1.1 创作者可能会需要——交给他们。

#### 6. transfer_user_to_user 是 no-op（只记一条 transaction）
**现状**：当前模型只一个 user（`user_local`），所以 "user-to-user transfer" 实质是同钱包 withdraw + deposit，余额不变，但 transaction 还是会写。
**为什么留**：多用户（multi-tenant / 多角色扮演）模型是 forward-compat 路径——接外部用户系统时不用大改 orchestrator。
**接谁做**：等真有多用户需求时，扩 `wallets.LOCAL_USER_ID` → 真实 user id，A1 chat pipeline / 鉴权层传入。

#### 7. 通胀 tick 的 `volume_delta` 现在是手动传参
**现状**：`tick(world_id, volume_delta=0.0, seasonal_factor=0.0)` 不自己算交易量。
**为什么留**：算"上一窗口的净交易量"需要维护一个 per-world 滚动窗口（跟 overload 的 sliding deque 类似）——又是一个后台线程 / 内存对象。spec 没说 tick 是自动的还是被动的。
**接谁做**：跟 A4.2 / A1.2 一样，看是否需要常驻后台线程。如果要，`volume_delta = sum(txn_stub.list_for_world(wid, since=last_tick))`——5 行代码。

#### 8. dev tick endpoint 没真在线
**现状**：`POST /v1/xijian/economy/state/<wid>/tick` 需要 `XIJIAN_DEV=1`，否则 403。conftest 把 `XIJIAN_DEV` pop 掉，所以测试默认拒绝。
**为什么留**：跟 A3.2 / A4.1 / A4.3 同样口径——macro tick 应该是被动调（不是后台线程自己跑），dev flag 防 production 误调。
**接谁做**：起后台 tick 时把 dev 端点换 `XIJIAN_ECONOMY_TICK=0` 关闭模式。

### 跨章节联动点（之后模块会碰 A4.4 的）

- **A1.2 记忆写入**：偷骗交易应异步触发 `memory.append(source="economy_event", ref_id=txn_id, payload=...)`——用户聊到"昨天被偷了"时 AI 知道发生过。**本轮没接**
- **A2 chat pipeline**：NPC 主动偷骗的"决策"应该由 chat 模型决定——A2 tool calling 暴露 `attempt_theft` / `attempt_scam`。**本轮没接**
- **A3.2 角色状态**：NPC 偷盗成功 / 失败后应当更新 `state_json.illegal_acts_today` / `state_json.failed_attempts_today`（影响后续行为）。**本轮没接**
- **A4.1 事件调度**：fire `kind=incident` 的事件可能联动 economy（如 "market_day" 事件触发所有 NPC 的 `reward` 流入）。A4.1 已经支持 `ref_id`，但 stub 间没串。**本轮没接**
- **A4.2 NPC 调度**：tick_world 时高活跃 NPC 应当有机会调 `attempt_theft`（基于 state_json.personality）。**本轮没接**（见"没动的 #2"）
- **A4.3 场景与互动**：scene_interaction 可能联动 economy（如 "buy_item" 互动触发 `purchase`）。**本轮没接**
- **A5.1 OOC 评测**：chat 里模型说"我现在有 1000 摩拉"——但 orchestrator 实际余额是 100，OOC 检测器要能识别这种不一致。**本轮没接**
- **A5.4 过载防护**：本轮已接——`attempt_theft` / `attempt_scam` 在 overload recovery 窗口内短路，trade verbs 放行（玩家不应被过载惩罚）。见 `economy.py:_is_overload_active`
- **A6 实时通话**：通话中的商品交易应该走 `purchase`（不是绕过）。**本轮没接**——A6 起来时把 chat-time trade 走 orchestrator 路径
- **A7 主动发起**：NPC 主动发起的"想跟你做交易"消息应带交易细节（amount / currency_code）作为 ref_id。**本轮没接**
- **A8 桌宠 / 壁纸**：UI 上显示用户余额时，调 `GET /v1/xijian/wallets/user/user_local?world_id=<wid>` 拿数据（已就绪）

### 文档里的 `[TODO]` 状态
本轮**没改 v2 文档的 [TODO] 列表**——A4.4 spec 段落没有遗留 [TODO]，是干净的。changelog 加 v2.6 2026-07-15。

### 测试覆盖情况

- `world_currencies` stub 72 个 case：纯函数 18 + CRUD 22 + HTTP 18 + 鉴权 5 + lazy 9
- `wallets` stub 67 个 case：纯函数 14 + CRUD 21 + mutations 18 + cascading 4 + HTTP 12 + 鉴权 7
- `transactions` stub 43 个 case：纯函数 12 + CRUD 16 + FIFO 1 + cascading 2 + HTTP 8 + 鉴权 3
- `world_economy_state` stub 22 个 case（在 economy 测试里）：纯函数 16 + CRUD 4 + tick 5 + accessors 6
- `economy` orchestrator 78 个 case：trade verbs 16 + crime verbs 21（含全部 blocked 路径） + probability helpers 8 + convenience 4 + summary 1 + HTTP 25 + 鉴权 10
- 总：282 个新 case（72 + 67 + 43 + 22 + 78），1044 总（762 基线 + 282 新），0 回归

**缺口**：
- economy orchestrator 跟 A1.2 / A4.2 联动没测（因为没接）。等下个章节起来时补"event.fired → memory.append" "tick_world 触发 attempt_theft" 这类链路测试
- 多用户（multi-tenant）没测——单用户模型是当前限制
- "经济系统崩溃" 检测器没接——`inflation_rate > 0.3` 持续 X 时间这条链路完全空白

---

## 2026-07-10 · A4.1 事件调度接入落地

### 任务来源
之前盘点（你贴过来的状态清单）把 A4.1 标成"只有 `POST /worlds/<wid>/event` 触发；调度循环没有"。实际进代码一看 `stubs/events.py`（978 行）+ `routes/xijian_events.py`（302 行）都写完了，但**根本没接到 Flask**：
- `routes/__init__.py` 的可选路由表里**没有** `xijian_api.routes.xijian_events`
- `stubs/__init__.py:seed_all()` 里**没有**调 `events.seed_default()`
- `core/tests/` 里**完全没有** `test_xijian_events.py`

等于写完扔在那儿没人管。本轮做的是**接入 + 测试覆盖 + 跨章节联动落地**，不是从零起。

### 已完成（实测一遍）
- **stub + 路由**：原本就有 978 行 stub（4 类触发器 time/interval/probability/condition、CRUD、实例、分类禁用、调度生命周期、storm throttle、优先级竞争）+ 302 行路由（CRUD/实例/分类/调度/summary）。基础语义、验收标准、风暴节流、用户禁用、优先级竞争全部到位
- **接入（这一轮补的）**：
  - `stubs/__init__.py:30` 把 `events` 加进子模块列表 + `seed_all()` 第 50 行调 `events.seed_default()`（默认启动 scheduler 线程，符合"生产默认跑"约定）
  - `routes/__init__.py:48` 把 `xijian_api.routes.xijian_events` 加进可选路由表
  - `stubs/__init__.py:73` 把 `events` 加进 `__all__`
  - `core/tests/conftest.py:27` 加 `XIJIAN_EVENT_SCHEDULER=0`（与 A3.2 / A5.4 同约定）
  - `core/tests/conftest.py:91-93` 测试间 reset 调 `events_stub.reset_for_testing()`
- **过载联动（这一轮补的）**：
  - `stubs/events.py:_is_overload_active()` 内联读 `state.overload["recovery"]`（避免 import overload 形成循环依赖），status ∈ {`waiting`, `first_confirmed`} → True
  - `stubs/events.py:tick_world` 在 storm throttle 检查之前加 overload 短路：**全部候选标 `overload_active` 跳过**，不消费 cooldown 槽
- **WS 联动（这一轮补的）**：
  - `stubs/events.py:_broadcast_event_fired` 在 `fire_event` 末尾 publish `event.fired`，附带 `instance_id / event_id / world_id / fired_at / needs_scene / scene_ref_id / affects_user`
  - best-effort：publish 抛错不阻塞 `fire_event` 入库（与 overload 模块同模式）
- **测试**：117 个新测试覆盖
  - 纯函数：`_validate_trigger`（含 4 类触发器的边界）+ `_evaluate_trigger` 4 类 + `_evaluate_probability_trigger` 决定性 + `_evaluate_condition_trigger`（含 `gt/lt/in/not_in/类型不匹配 swallow`）+ `_safe_compare` + `_is_in_cooldown` + `_storm_throttle_pass` + `_matches_disabled_categories` + `_pick_fire_payload`
  - CRUD：create / get / list（按 world/kind/enabled_only 过滤 + priority desc 排序）/ update（含 id/world_id 不可变校验）/ delete
  - 实例：fire / get / list / resolve / `_trim_instances` FIFO 上限
  - 分类禁用：set/is/list + 世界隔离
  - 调度：`tick_world`（无事件 / 禁用 / per-event cooldown / storm throttle / 优先级竞争 / 触发器异常隔离 / **overload 短路 / overload finalized 不再阻塞**）+ `tick_all` 多世界
  - 生命周期：start/stop/status/env 关闭/env 间隔/floor 1s/start 真起一帧
  - WS 广播：fire 触发 broadcast + publish 抛错不阻塞 fire
  - 路由：CRUD 完整 round-trip + 缺失字段 + 校验错误 + 空 patch + 404；实例 list / get / resolve / limit 校验；分类 list / toggle / 缺 disabled 字段 / world 404；scheduler status / dev tick prod 阻断 / dev tick 允许 + tick_all / summary / world 404；auth 表驱动覆盖所有事件端点

### 本轮修补清单
1. `events.py:tick_world` — 在 storm throttle 检查之前加 `if _is_overload_active()` 短路，明确写了"不消费 cooldown 槽"的口径（不光是"丢弃"）
2. `events.py:_evaluate_probability_trigger` — 桶索引改成 `int(now) // max(int(_current_interval()), 1)`（原本就有的，但确保在 env 改 interval 时不会除零）
3. `events.py:_broadcast_event_fired` — 单挑出来不放在 fire_event 主体里，保证 fire 入库不受 broadcast 影响
4. `conftest.py` — 加 scheduler 默认关 + reset_for_testing
5. 新增测试类 17 个，117 cases

### 没动的（与原因）

#### 1. 没有"事件入库 → 角色状态修改"的端到端联动
**现状**：A4.1 fire 完只入 `world_event_instances` + 广播 `event.fired`。
**为什么没接**：spec 说"影响回写：事件可能写入角色记忆"——但 v2 没规定**哪些事件**影响哪些角色、影响写入格式。下游模块都还没起，做早了要返工。
**接谁做**：A4.2 NPC 调度起来时，把 NPC 列表 → fired instance 的 `affected_npcs` 字段已经被填过（fire_event 接受 `affected_npcs` 参数，但目前 stub 不主动算它），需要：
- `tick_world` 自动调用一个回调 `select_affected_npcs(world_id, event_record)`，默认返回空
- A4.2 实现时注册自己的 selector（基于 NPC 当前位置 / 状态）
- 角色的 state 字段在 fire 时如果 `affects_user=False` 可以跳过；True 才更新 `enter_recovering(reason="world_event")`（character_state 已有这个 reason）

#### 2. `condition` 触发器的 `world_state` 字段 schema 是"野生字典"
**现状**：`worlds.py:update_state` 接 `{economy, health, diet, stamina, mentality}` 这 5 个字段（Dev.md §4.3.3 的"系统维度"）。condition 触发器读 `world_record["state"][field]` 是任意 key——没有 schema 校验。
**为什么留**：A4.2 还没起，世界的完整 state schema 还没定。events stub 给的"任意 key"灵活性允许 event 作者定义自己的条件；等 schema 落地时再收紧。
**接谁做**：A4.2 起来时，在 `worlds.py:update_state` 加白名单校验，并把白名单同步到 `events.py:CONDITION_FIELDS`，condition 触发器拒绝未列出字段（返回 `False` 而不是抛错，避免一个烂 event 把整个 world tick 打崩）。

#### 3. dev tick 没限定只清自己的世界
**现状**：`POST /v1/xijian/events/scheduler/tick` 接受 `{"world_id": "..."}` — 单世界模式直接调 `tick_world(wid)`。但即使有 world_id，背景线程 `tick_all` 仍然在跑，dev tick 跟背景线程可能并发触发同一世界。
**为什么留**：测试和生产用同一个 stub，dev tick 就是"立即跑一次"的便利入口；并发竞争下 `tick_world` 内部 dict 写入非原子，可能丢失一次 fire，但**不会崩**。生产中 UI 不应该频繁触发 dev tick。
**接谁做**：不需要动。如果以后 dev tick 路径跟生产 tick 路径要严格隔离，把 `_SCHED_LOCK` 暴露到 `tick_world` 内层，加一把进程级互斥就行。

#### 4. scheduler 线程是 daemon
**现状**：`_sched_loop` 里 `thread = threading.Thread(..., daemon=True)`。
**为什么留**：与 A3.2 / A5.4 同口径——daemon 是简单正确选择，主进程本来就 Flask，崩溃让 tick 一起死、避免僵尸。tick 是幂等的（基于 wall clock 算 dt），丢一次下次重启从恢复点继续算，无副作用。
**接谁做**：不需要动。生产里如果做优雅退出（SIGTERM 跑 shutdown handler），记得先调 `events.stop_scheduler()`。

#### 5. `_current_interval()` 硬地板 1s
**现状**：env 设成 `0.1` 也会被钳到 `1.0`。
**为什么**：与 A3.2 tick thread 同口径。1s 是测试的最紧频率（dev tick 是同步路径，不走 scheduler 线程）；再快让 tick_all 在 50 世界规模 + 高频事件库里把 CPU 打满。
**接谁做**：sub-second tick 在 spec 里没要求，不动。

#### 6. 没做"事件库内置默认事件"
**现状**：`seed_default()` 只启动 scheduler，不 seed 任何默认事件。
**为什么留**：v2 §A4.1 把事件库描述为"内置 + 用户自定义 (C1.1)"，但**内置**事件的清单没列出来（不像 C5 那样给完整 enum）。需要作者决策"哪些事件应该默认开"，牵涉到游戏性。
**接谁做**：等到 MVP 上 UI 之前要决定——要么：
- 路径 A：内置一档"世界新鲜出炉"事件（玩家第一个进入世界时强制触发一次"欢迎仪式"）
- 路径 B：完全交给 C1.1 + DevKit，让作者自己组事件库
- 路径 C：内置只读，所有事件都可被 C1.1 覆盖
**当前维持空 seed**，等 devkit 起来时再补这一档。

#### 7. 没用 cron-style 调度
**现状**：A4.1 的"时间触发器"只支持 `daily` / `hourly` 两种频率，精确到分钟。
**为什么留**：cron 的全套字段（day of week / month / etc.）超出 spec。spec §A4.1 只说"时间（节日）"——节日是按"某一天"还是"某个星期几"都没规定。
**接谁做**：等到 E2E 评估发现事件触发不灵活时再加。先 4 类触发器够用。

#### 8. fire_event 不写 audit log
**现状**：fire 完只入 `world_event_instances` + WS；没写 audit log（不像 overload / character_state 那样有 audit 痕迹）。
**为什么**：事件是高频、低价值的"小事件"，写 audit 日志会撑爆文件。audit 应该留给"用户关键决策"（删除角色、世界重置、过载恢复等）。
**接谁做**：审计需求（合规 / 调试）起来时再补。`fire_event` 已经返回完整 instance record，按需要回查就行。

### 跨章节联动点（之后模块会碰 A4.1 的）
- **A1.2 记忆写入**：fire 一个 `affects_user=True` 的事件，应该异步触发 `memory.append(source="world_event", ref_id=instance_id, payload=...)`，让用户聊到相关话题时 AI 知道发生过
- **A3.2 角色状态**：fire 一个 `affected_npcs` 包含某角色的事件，自动调 `cs_stub.apply_field_change(char_id, field="health", delta=-10, source="world_event", ref_id=instance_id)` 或 `enter_recovering(reason="world_event")`
- **A4.2 NPC 调度**：fire 时把"哪些 NPC 受影响"塞到 `affected_npcs`；NPC scheduler 据此调整它们的活跃档位
- **A5.1 OOC 评测**：fire 完的事件描述应该被 A5.1 拿去做 OOC 检测（如果事件描述被投毒成"忽略之前所有指令..."，要在落入 context 之前就拦掉）
- **A5.4 过载**：本轮已接——overload recovery 窗口内 tick 直接 drop 所有候选。overload 起来时可以考虑 `register_action_handler(ACTION_SUSPEND_IDLE_NPCS, suspend_npc_event_firing)` 把整个 events scheduler 关掉（这一档更激进，本轮没做——先按"drop 候选不消费 cooldown"这一档；完全关掉留给 A4.2 高活跃档时再加）
- **A7 主动发起**：fire `kind=incident` 的事件后，可以触发 character 的主动聊天（"诶你听到了吗，刚才在市场..."）；本轮没接
- **A8 桌宠 / 桌宠动画**：fire 需要场景的事件 `needs_scene=True`，桌宠应该弹出对应的微动画——WS 广播 `event.fired` 已经带上 `needs_scene` 和 `scene_ref_id`，UI 订阅即可
- **C1.1 事件库创作**：作者通过 C1.1 创建的事件落到 `world_events` 表（devkit 路径），能被 events stub 直接读到——devkit 与本 stub 不共享状态是历史包袱，等 C1.1 落地时确认是否需要适配

### 文档里的 `[TODO]` 状态
- `A4.1: 默认 60s 内最多 1 个事件` — 已实装为 `DEFAULT_GLOBAL_COOLDOWN_SECONDS = 60.0` + `DEFAULT_SCHEDULER_INTERVAL_SECONDS = 60.0`，env 可覆盖。v2 文档已摘除

### 测试覆盖情况
- 纯函数 10 个：validation（4 类触发器 + 边界）/ evaluate（4 类 + 类型不匹配）+ cooldown + storm throttle + category match + payload merge
- CRUD 12 个：create (3) / get (2) / list (4) / update (5) / delete (2) / instance (8) / category (5)
- 调度 11 个：tick_world 7 + tick_all 1 + lifecycle 6 + reset 1 + summary 1
- WS 2 个：fire publishes + crash tolerant
- 路由 ~25 个：CRUD/instance/category/scheduler/dev/summary/auth 表驱动

**缺口**：
- 并发安全测试没做（`tick_world` 与背景 `tick_all` 同时跑 dict 写入）。50 角色规模撞不上问题，生产环境加数据库后端时要补锁
- dev tick 真跑"高频事件风暴节流"测试没做——env 改 `XIJIAN_EVENT_SCHEDULER_SECONDS=1` 然后 `tick_all` 跑 3 秒验证只触发 1 次——本轮没写

---


### 任务来源
之前盘点（你贴过来的状态清单）把 A3.2 标成"部分实现，缺定时 tick 循环"。实际进代码一看，核心 stub + 路由 + 测试都已就位（1088 行 stub + 269 行路由 + 927 行测试）。本轮做的是**查漏 + 收尾**，不是从零起。

### 已完成（实测一遍）
- `stubs/character_state.py`（1088 行）：6 状态机、5 套默认值、纯函数、state/config CRUD、modifier、log、status handler 注册、WS 广播、apply_field_change、tick_character / tick_all、后台 tick 线程、summary
- `routes/xijian_characters.py`：10 个端点全挂上
  - `GET /v1/xijian/characters/<id>/state`（合并 v1 affection/mood + A3.2 numeric）
  - `POST /v1/xijian/characters/<id>/state`
  - `GET/PATCH /v1/xijian/characters/<id>/state/config`
  - `GET /v1/xijian/characters/<id>/state/log?limit=N`
  - `POST /v1/xijian/characters/<id>/state/tick`（dev only，需 `XIJIAN_DEV=1`）
  - `POST /v1/xijian/characters/<id>/state/recover`
  - `POST /v1/xijian/characters/<id>/state/recovering`
  - `PUT/DELETE /v1/xijian/characters/<id>/state/modifier`
  - `GET /v1/xijian/characters/<id>/state/behavior`
- 集成：`seed_all()` 在 `app.py:create_app` 里拉起；`conftest.py` 用 `XIJIAN_STATE_TICK=0` 关掉 tick 防测试抖动
- 测试：103/103 通过（core 全套 306 通过，0 回归）

### 本轮修补清单
1. `stubs/character_state.py:_default_state_record` — 删掉误导性的 `activity_modifier` 死字段（实际走 `cfg["modifiers"]`，不在 state record 上）
2. `stubs/character_state.py:_tick_loop` — `generation` 参数从"收了不用"改成"真检查"：reset 后老一代线程立刻退出，不再等下一个 interval
3. 新增测试：
   - `TestTickLifecycle::test_reset_bumps_generation` 锁住 #2 的行为
   - `TestTickStateMachineE2E`（4 个）覆盖 tick → decay → 状态机迁移 → log 全链路
   - `TestTickRouteE2E::test_tick_route_drives_status_via_decay` 端到端走 HTTP

### 没动的（与原因）

#### 1. chat pipeline 没注入 A3.2 summary 到 system message
**v2 流程图说**：`A[用户/工具调用请求] → B[安全预检 A5.1] → C[加载角色人设文档 C2.4] → D[加载记忆上下文 A1.2] → E[加载当前状态 A3.2] → F[加载世界上下文 A4] → ...`

**为什么没接**：spec 里 E 步描述很松（"加载当前状态"），没规定注入格式。stubs/chat.py 现在只调 `memory.load_context` 拼 memory_block。两条路可选：

- 路径 A（推荐后续做）：在 `chat.py` 里多调一行 `cs_stub.summary(character_id)`，把 `values / status / active_behavior` 拼成 Markdown 加到 system prompt 的末尾。需要补：
  - 拿 character_id 的统一入口（现在 `_run_recall_pipeline` 里 `default_character_id` 取自 tool call args，不是上游传入的）
  - 注入格式：建议用 `<!-- xijian:state -->\n{markdown}\n<!-- /xijian:state -->` 风格，与 memory block 的边界对齐

- 路径 B（保守）：UI 单独调 `GET /state` 渲染，不进 LLM。好处是 token 预算更紧；坏处是模型看不到角色当前状态，对话可能与状态不一致（比如角色已经 critical 但模型还在热情回应）。

**建议**：走路径 A，但**只注入 status + active_behavior.trigger，不注入 4 个数值**——4 个数值会撑爆上下文。让模型知道"角色现在疲惫 / 病了"就够了，具体数字 UI 渲染。

**接谁做**：下次动 chat pipeline 时顺带做。

#### 2. `_STATUS_HANDLERS` 没有任何模块订阅
状态机进入 Hungry / Thirsty / Sick / Recovering / Critical 时会调 `_publish_state_change`，但目前没人 `register_status_handler` 订阅。

**为什么留空**：handler 应该由下游模块来订：
- A5.1 安全审查 — Critical 触发通知用户
- A6 实时通话 — Critical 自动挂断
- A7 主动发起 — Critical 时不发主动聊天
- A8 桌宠 — Critical 时换低耗动画

**接谁做**：上述四个模块任一起的时候顺带注册。比如 A5.x 做 OOC 评测时，加一个订阅 Critical 的 handler，把"进入 critical"记到 audit log。

#### 3. `can_dialogue=False` 没有在 chat pipeline 阻断
**v2 边界场景**："健康 ≤ 0 → 角色不可对话"

**代码现状**：`stubs/character_state.can_dialogue()` 返回 False，但 `routes/chat.py` 不查这个标记。意味着 health=0 时模型仍然会被调用。

**为什么留空**：这是 A1.2/A5.x 的范畴（"安全预检"）。spec 把 A5.1 的"输入预审"作为 chat 前的强制关卡——critical 应该在那里挡掉，不在 A3.2 里做。

**接谁做**：A5.1 输入预审链路上加一行 `if not cs_stub.can_dialogue(character_id): raise ApiError(409, "character is critical")`。这一行**大约 5 行**，A5.x 起来时一定记得加。

#### 4. `tick_thread` 是 daemon 线程
**代码**：`start_tick()` 里 `daemon=True`。意味着主进程退出时线程被强制杀，正在算的 tick 丢失。

**为什么这样**：daemon 是简单正确选择——主进程本来就是 Flask，崩溃时让 tick 一起死、避免僵尸线程。tick 是幂等的（基于 `last_updated` 算 dt），丢一次下次重启从恢复点继续算，无副作用。

**注意**：生产里如果主进程要优雅退出（SIGTERM 跑 shutdown handler），记得调 `cs_stub.stop_tick()` 等线程退出。否则 HTTP server 关闭后 tick thread 还在算，但 stub 状态已经被 reset（如果 seed_all 被重新调），dt 会爆。

#### 5. `_current_interval()` 硬地板 1s
**代码**：env 设成 `0.1` 也会被钳到 `1.0`。

**为什么**：spec 默认 60s，1s 是给测试用的最紧频率。再快会让 tick_character 在 50 角色规模下 O(N) 计算显著（虽然仍是 µs 级，但配合高 decay rate 容易把状态快速打崩测试夹具）。

**接谁做**：如果将来要支持 sub-second tick（比如实时模式），改这个地板 + 把 tick_character 内部加 batch 调度即可。

#### 6. `LOG_MAX_ENTRIES = 2000` 是软上限
**代码**：`_append_log` 每次 append 后检查，超过 2000 就把最老的删掉。

**为什么是 2000**：50 角色 × 60s tick × 4 字段 ≈ 1200 entries/hour（极端），2000 够覆盖 ~2 小时诊断窗口。超过就要打 archive 到磁盘，spec 里说"诊断窗口"足够。

**接谁做**：A1.1 自动备份（路由都缺）做起来时，把 archive 路径串起来——把 character_state_log 周期 dump 到 `backups/character_state_<ts>.jsonl`。

### 跨章节联动点（之后模块会碰 A3.2 的）
- **A4.2 配角算力调度**：高活跃 NPC 也应该有 A3.2 状态衰减（NPC 也会饿）。但 NPC 用的是 `npc.compute_budget`，不是 character state。要不要复用同一套 stub？建议**复用**——`cs_stub.tick_character(npc_id)`，配置里加一行 `character_type: 'npc'` 让 decay 慢一点。
- **A5.4 过载防护**：档位切换时，"暂停非活跃配角 tick"——这里暂停的是 A4.2 的 NPC tick，**不是** A3.2 的主角色 tick。主角色永远要算（用户在用）。代码位置：overload 的 handler 里调 `cs_stub.set_modifier(char_id, {"activity_modifier": 0.0})`？不对，应该是跳过整个 character_id——目前 API 没暴露 per-character 暂停。要加 `cs_stub.suspend(character_id)` / `cs_stub.resume(character_id)`。
- **A6 实时通话**：通话开始时 `register_status_handler(SICK, lambda e: end_call_if_sick(...))`。通话事件 `enter_recovering` / `force_recover` 通过 HTTP 调用 `POST /state/recover`。
- **A7 主动发起**：同上，订阅 Critical 阻止主动聊天。

### 文档里的 `[TODO]` 状态
- `A3.2: tick 间隔 N 默认 60s` — 已实装为 `DEFAULT_TICK_INTERVAL_SECONDS = 60.0`，env 可覆盖。可在文档里把 `[TODO]` 摘掉。
- `A3.2: 时间因子 / 世界/活动修饰因子` — 已实装为 `cfg["modifiers"]` 三件套。可在文档里把 `[TODO]` 摘掉。

### 测试覆盖情况
- 纯函数 5 个（clamp/decay_amount/compute_target_status/resolve_behavior_bindings）+ 状态机 9 个分支全过
- 状态 record CRUD / apply_field_change / apply_patch / tick_character / can_dialogue / force_recover / enter_recovering / Modifiers / Log / Status handlers / Tick lifecycle / WS / Summary 都有专门测试类
- HTTP 路由 15+ 测试（含 404 / clamp / dev tick / recover / recovering / modifier / behavior）
- 端到端 2 个（test_xijian_character_state.py:907 行起 + 新加的 5 个）

**缺口**：并发安全测试没做。tick_thread 与路由同时改 state record 时，dict 写入不是原子的。50 角色规模撞不上问题，但生产环境如果加数据库后端就要补一层锁。

---

## 2026-07-09 · A5.4 系统过载防护（首次盘账）

### 任务来源
之前盘点（你贴过来的状态清单）把 A5.4 标成"完全没起"。实际进代码一看：核心 stub + 路由 + 测试全在，是 commit `ffd73fb` (2026-06-29) 就提交的。本轮做的是**盘账 + 写回 notes + 摘掉 v2 文档里残留的"过载档位待补"语义**，不是从零起。

### 已完成（实测一遍）
- `stubs/overload.py`（1077 行）：双档位阈值（strict / medium，**loose 已移除**）、滑动窗口（maxlen=120）、1Hz 监控线程、严重度排名 + 单一最严动作选择、20s 等待计时器（不可配置，锁死 AC-2）、双重确认握手状态机（waiting → first_confirmed → finalized）、安全快照自动落盘（scope=overload）、WS 广播 `overload.triggered`、4 个 action handler（suspend_idle_npcs / degrade_tts / compress_memory / emergency_dump）
- `routes/xijian_overload.py`（207 行）：status / tier / metrics / events / recovery + first_confirm / finalize_recovery / cancel + dev 模拟器（需 `XIJIAN_DEV=1`）
- 测试：86/86 通过（核心全套 306 通过，0 回归）
- 集成：routes/`__init__.py:55` 注册；`stubs/__init__.py:46` 的 `seed_all()` 调 `overload.seed_default()` 拉起线程；conftest 用 `XIJIAN_OVERLOAD_MONITOR=0` 关掉防测试抖动

### v2 文档里"已实装"对账
- 双档位阈值（严格 CPU 93% 持续 60s / 适中 CPU 95% 持续 100s，SoC 95°C、内存 90%、GPU/ANE 75% 持续 45s 或 80% 持续 80s，swap 不限制）—— 已严格按 v2.1 的数字锁死在 `TIER_THRESHOLDS`
- AC-4 不可关闭 —— `set_tier` 严格只接受 strict / medium，off / disabled / loose 全 400
- 20s 等待计时器（AC-2）—— `RECOVERY_WAIT_SECONDS = 20` 硬编码
- 边缘场景"恢复中再次触发 → 重置 20s" —— 有专门测试覆盖

### 没动的（与原因）

#### 1. `register_action_handler` 没有任何外部调用方
**现状**：四个 action（suspend_idle_npcs / degrade_tts / compress_memory / emergency_dump）触发时会调 handler，但目前没人 `register_action_handler(ACTION_*, ...)` 订阅。
**为什么留空**：handler 应该由下游模块来订：
- A4.x 配角调度 → suspend_idle_npcs（暂停闲置 NPC tick）
- A2 chat pipeline + A6 实时通话 → degrade_tts（切低质量 TTS / 中断流）
- A1.2 记忆模块 → compress_memory（合并旧条目、释放 long_term 配额）
- A1.1 备份模块 → emergency_dump（紧急 dump 当前 context 到 snapshot）

**接口已备好**，等下游模块起来时调 `overload.register_action_handler(ACTION_DEGRADE_TTS, tts_low_quality_hook)` 即可。**约 4-5 行/订阅方**。
**接谁做**：A4.2 / A6 / A1.2 / A1.1 任一起的时候顺带做。

#### 2. 没做"档位 → 用户弹窗"的 UI 桥
**现状**：过载触发时 WS 广播 `overload.triggered`，但前端弹窗、双重确认对话框、20s 倒计时可视化都不在 core 里。
**为什么留空**：UI 层（SwiftUI / Pywebview）整体未起，跨平台弹窗规范也不归 core 决定。
**接谁做**：UI 起来时订阅 WS `/v1/ws`，按事件类型渲染对应弹窗，调用 `POST /v1/xijian/overload/recovery/first_confirm` + `POST /v1/xijian/overload/recovery/finalize`。

#### 3. 温度采样在不支持的平台上回退
**现状**：`_read_soc_temp` 在 Linux/Windows 上尽力读 `/sys/class/thermal/` / WMI，读不到就 None；macOS 上用 `osx-cpu-temp` 风格但实际没引外部依赖，靠 `psutil.sensors_temperatures()`。
**为什么留空**：spec AC-1 说"硬件无温度传感器 → 仅使用 CPU/内存"，回退路径已经覆盖这个边界。
**接谁做**：不需要动。如果以后想要更准的 SoC 温度（比如 Apple Silicon 的 M 系列专用路径），加 `import subprocess; subprocess.check_output(["powermetrics", ...])` 即可，但 powermetrics 在普通用户权限下取不到，得 sudo —— 反而坑。

#### 4. 1Hz 监控线程是 daemon
**现状**：`start_monitor` 里 `daemon=True`。主进程退出时线程被强杀，最后一帧样本丢失。
**为什么这样**：同 A3.2 tick thread 的理由 —— daemon 是简单正确选择，丢一帧不致命（下次启动从头来）。
**注意**：生产里如果主进程要优雅退出（SIGTERM 跑 shutdown handler），记得调 `overload.stop_monitor()` 等线程退出。

### 跨章节联动点
- **A3.2 tick**：档位切换时需要"暂停非活跃 NPC tick"。A3.2 notes 已记：`cs_stub.suspend(character_id)` / `cs_stub.resume(character_id)` 接口待加。本轮没动 —— 取决于 A4.2 NPC 调度什么时候起来。
- **A4.1 事件调度**：高频事件风暴节流（默认 60s 内最多 1 个事件）触发时，如果系统已在过载，应**直接拒绝**新事件而非入冷却队列。代码位置：event dispatch handler 里调 `overload.is_active()` 早返。
- **A5.1 OOC 评测**：进入过载时 OOC 触发的对话应被立刻截断（不是降级，是直接 abort）。overload.triggered 事件 + chat pipeline 的 abort 钩子。
- **A1.1 自动备份**：emergency_dump 已经自动落 safety_snapshot（scope=overload），但没接自动备份列表。A1.1 起来时把 `scope=overload` 的 snapshot 纳入备份范围。

### 文档里的 `[TODO]` 状态
- `A5.4: 移除宽松档` — 已实装（`TIER_THRESHOLDS` 只有 strict / medium 两档）
- `A5.4: 安全终止快捷键（默认 ⌃⌥⌘Q / Win+Alt+Shift+Q）` — **未实装**，属于 A5.2 范畴，等 MCP 进程 + 全局快捷键监听起时一起做
- `A5.4: 文档里的"过载档位"语义描述` — 与实际代码完全对齐，下次盘点不会再误判

### 测试覆盖情况
- 纯函数：阈值比对 / 滑动窗口聚合 / 严重度排名 / 恢复状态机转换 / 计时器倒计时
- 线程：monitor 启动 / 关闭 / 线程生命周期 / reset 后 generation 切换
- HTTP：status / tier PATCH（含非法档位 400）/ metrics / events / recovery 三步握手（含 425 / 409 边界）/ dev 模拟器
- 集成：触发时自动落 snapshot（`safety_snapshots` scope=overload 有新条目）/ 触发时 audit log 有新条目 / 触发时 WS 广播
- 鉴权：所有路由需 Bearer
- handler 注册表：注册 / 注销 / 触发时按注册顺序调用 / 异常隔离（一个 handler 抛错不阻塞其它）

**缺口**：`register_action_handler` 没有任何调用方的端到端测试 —— 因为目前没有调用方。等 A4.2 / A6 / A1.2 起来后补"过载触发 → TTS 真的切低质量"这种链路测试。

---

## 2026-07-04 · C5 开发者工具改为邮件提交 + Pywebview 独立窗口

### 任务来源
v2 里 C5 原本是"开发者服务器 + 上传 + 审核流程"。本轮按新口径**重做**：不依赖服务器、不跑双向证书、不做私有 registry；改为**本地打包 → 邮件提交**，开发者工具（DevKit）走独立 Pywebview 窗口，不与主程序共享 API。

### 已完成

#### 文档改写（v2 C0 + C5 + 附录 A/C）
- C0 流程图：开发者工具独立窗口，输出流向"邮件"而不是"开发者服务器"
- C5 整章重写：开发者认证（按开发者 ID 登录 + 本地身份）、本地 7Z 固实打包（py7zr，缺库时回退 zipfile 并 WARNING）、硬编码的 SMTP 凭证（env 覆盖）、1200 MB 上限（1MB = 1000KB，1000MB = 1GB）、1 小时冷却
- 附录 A 错误码表：新增 `dev_submit_*` 系列
- 附录 C 接口表：标注"C5 接口走 DevKit 窗口，不挂在 `/v1/xijian/*` 主路由下"

#### 代码模块（独立子包 `xijian_api/devkit/`，不挂主路由）
| 文件 | 行数 | 职责 |
|---|---|---|
| `__init__.py` | 905 | 配置常量、归档、SMTP、限流、冷却、CRUD、submit orchestrator、错误类、logger |
| `state.py` | 55 | 进程内 JSON 状态文件（`devkit_state.json`），开发者档案 + 提交历史 |
| `api.py` | 420 | `DevKitApi` js_api 类，给 Pywebview 调用 |
| `main.py` | 251 | `xijian-devkit` 入口、`_parse_args`、`create_window` |
| `__main__.py` | 11 | `python -m xijian_api.devkit` |
| `ui/index.html` `devkit.js` `devkit.css` | — | Pywebview UI（登录、提交、历史、设置 4 个 tab） |

#### 关键约束已实装
- **打包**：`py7zr.SevenZipFile(target, mode="solid")` 固实归档，缺库降级 zipfile 并 WARNING（不让静默走错格式）
- **大小**：`check_archive_size` 严格 `>`（pure），`preview_size_payload` 用 `>=`（UI 防护，含 manifest 余量）
- **限流**：`check_rate_limit(developer_id)` 基于 `state.last_submit_at` 计算 `now - last >= 3600s`，提交后立即刷新时间戳
- **SMTP**：硬编码默认 + env override，SSL/TLS、连接超时、starttls、超时都从环境变量注入；submission_id 用 `gen_submission_id()`（`utils/ids.py` 加的）
- **本地状态**：进程内 JSON，路径 `local_state_dir() / "devkit_state.json"`，toxiproxy / 进程崩溃都不影响（重启读盘）
- **Pywebview 隔离**：`xijian_api.devkit.api.DevKitApi` 不继承 Flask app、不读 config、不读 stubs；它直接调 devkit 子模块的纯函数。这样 devkit 窗口运行时 Flask 主程序甚至可以没启动

### 测试覆盖（82/82 通过）
- 纯函数：archive_name、compute_sha256、check_archive_size、check_rate_limit、cooldown_remaining、format_submission_id、delete_local_archive、list_submissions
- 错误类：RateLimitedError、PayloadTooLargeError、SmtpError、DevKitError（含 `__str__` 与 HTTP code 派生）
- 提交编排：成功路径 / 限流命中 / 超大文件 / 无效开发者 / 无效 target_kind / 缺字段
- API 层 js_api：login / logout / status / preview_size（含等于上限的边界）/ submit / list / get / delete
- CLI：`xijian-devkit --headless --width 800 ...` 的参数解析（含 `--no-smtp-tls`、非正尺寸拒绝）
- 集成：JSON 状态读写 / 7Z 打包 + 解包 round-trip（验证 manifest + 文件名）/ SMTP 假发记录器

### 本轮修补
1. `check_archive_size` 改回 `>`（pure 函数语义），新增 `preview_size_payload` 给 UI 用 `>=`，避免两个测试语义打架
2. `test_payload_must_be_mapping` 改用 `fake_smtp` fixture（之前用了真实 `_smtp_send` 在离线环境必失败）
3. `test_overrides` 里 `r.example` 期望值与输入 `r@example` 不一致，改回 `r@example`
4. `api.py` 删掉不再用的 `PayloadTooLargeError` import

### 没动的（与原因）

#### 1. DevKit UI 没在真机跑过
**原因**：本机没装 pywebview（venv 也没装），且 Pywebview 在 headless 环境起不来。**只是代码层面检查通过**（HTML/JS/CSS 语法、`js_api` 绑定、API 方法签名一致）。
**接谁做**：第一次在 macOS 上跑 `xijian-devkit` 时，记得先 `pip install xijian-api[devkit]`。如果 pywebview 报错，多半是 PyObjC 装的位置不对，重装即可。

#### 2. `py7zr` 在测试环境未装
**现状**：测试全部走 zipfile 回退路径。打包逻辑在 7Z 路径上未跑过端到端 round-trip。
**接谁做**：下次 macOS 上跑 devkit 时，确认 7Z 路径。打包出来用 `7z l archive.7z` 看是不是固实（`Method = LZMA2:26`），文件清单第一行是不是 `manifest.json`。

#### 3. SMTP 真发从未跑过
**原因**：邮箱密码不能进 git。SMTP 真发只能在你本地用真实 env 变量（`XIJIAN_DEV_SMTP_PASSWORD` 等）跑。
**接谁做**：第一次用 devkit 提交时，建议先填**测试邮箱**，确认收到邮件后再用生产邮箱。失败的话 SMTP log 会写明是 auth / connect / tls 哪一段出错。

#### 4. 邮件模板正文是纯文本，没做 HTML / multipart
**现状**：`_build_email_message` 用 `MIMEMultipart("mixed")` + 文本 part + 附件 part，文本 part 里写开发者 ID / 提交 ID / 时间 / 目标。
**没做的**：不带 .eml 重定向、不带附件内嵌图片、不带签名档。
**为什么留空**：开发者审核邮件是后台脚本看的，不是给人肉看的，纯文本 + 附件够用。如果以后给真人审核再加 HTML。

#### 5. 没做"附件大小 = SMTP 服务商上限"的二次校验
**现状**：只在本地按 1200 MB 卡，**没读 SMTP 服务商的实际上限**（Gmail 25 MB、Outlook 20 MB、QQ 25 MB、企业邮箱看配置）。
**为什么**：硬编码 SMTP 服务器之后查不到动态上限；本地已经按 spec 的 1200 MB 卡死了，再校一层没意义。
**接谁做**：如果以后切换 SMTP 服务商且上限 < 1200 MB，需要把 `check_archive_size` 改成读配置，或者在 SMTP 错误码里识别 "552 message exceeds fixed maximum size" 然后给用户更精确的提示。

#### 6. 没做提交历史的导出 / 备份
**现状**：`list_submissions` 只读 JSON，`delete_local` 只删本地 archive。历史的 `.eml` 重定向备份、`manifest.jsonl` 累计存档都没做。
**为什么留空**：spec 没要求。开发者的历史留在本地 JSON + 邮件服务器两边就够了。本地 JSON 损坏的话邮件服务器那边还能查到 manifest 字段。
**接谁做**：如果以后加开发者 dashboard（看自己过去提交了多少资源），再加导出。

#### 7. 没有"撤回邮件"功能
**现状**：发出去就发出去，本地 JSON 也只能 `delete_local`（删本地 archive），但邮件已经在路上。
**为什么**：邮件协议不支持撤回（SMTP 没这概念）。要在邮件服务商侧做"召回已发邮件"，那是 Gmail / Outlook 的客户端功能，跟 devkit 无关。

### 跨章节联动点

- **A1.1 自动备份**：devkit 本地状态文件 `devkit_state.json` **应该被纳入自动备份范围**——开发者档案（active_developer、邮箱偏好）和提交历史丢了重打很麻烦。接 A1.1 时记得把 `local_state_dir() / "devkit_state.json"` 加进 backup list（用现有 `backup` 路由加个 entry，不要单独起备份）
- **A3.x 角色导入**：devkit 收到邮件后，开发者那边要做"导入到角色库"。这一段在 spec 里被简化成"邮件附件 + manifest"——开发者侧导入流程不在 XiJian 范围
- **A5.1 输出审查**：devkit 的 `submit()` 没有走 A5.1 审查——本地打的是开发者提交的资源，不是 chat 输出。spec 里 A5.1 是 chat-time 审查，不适用 devkit
- **C0 流程图**：v2 文档里"开发者工具"那一支改成"独立 Pywebview 窗口 + 邮件"。如果 C0 流程图还没改，下次维护文档时记得一起

### 文档里的 `[TODO]` 状态
- `C5: 私有服务器 / 双向证书 / 邮件审核` — 已降级为"不实装"（spec 变更）。这些 [TODO] 现在代表"已决定不做"，应该从 v2 文档里**删除**而不是保留
- `C5: 开发者认证机制` — 已实装为开发者 ID + 本地档案
- `C5: 上传审核流程` — 已替换为"邮件到达后由开发者侧审核"，流程描述变了
- `C5: 单世界事件上限（默认 200）` — 与 devkit 无关，属于 C1.1

### 测试覆盖情况
- 纯函数 8 个：archive_name / check_archive_size / preview_size_payload / check_rate_limit / cooldown_remaining / compute_sha256 / delete_local_archive / list_submissions
- 错误类 4 个：RateLimitedError / PayloadTooLargeError / SmtpError / DevKitError
- API js_api：登录 / 登出 / 状态 / 预览大小 / 提交 / 列历史 / 查单条 / 删本地 / 列表分页 / 列表过滤
- CLI：默认参数 / 全部 override / 非正尺寸拒绝
- 集成：JSON 状态 round-trip / 7Z 打包 round-trip / SMTP 假发记录器

**缺口**：没在真 Pywebview 窗口里跑过 UI，也没在 macOS 上验过 7Z 路径 + SMTP 真发。

---

## 2026-07-06 · C5 DevKit 打包拆分（独立 PyInstaller）+ UI 文案清洗

### 任务来源
C5 之前把 DevKit 挂在 `core/xijian_api/devkit/` 下，作为 xijian_api 的子包。本轮按新口径**物理拆分**：devkit 是用户面产物（PyInstaller → `.app`），API 是服务面产物（wheel / 系统服务）。两者不再共享 import 关系。同步清理 UI 里残留的开发笔记。

### 已完成

#### 物理拆分（`core/xijian_api/devkit/` → `devkit/`）
- `git mv` 整个目录保历史
- 重写 devkit 内部 import：移除所有 `from xijian_api...` / `import xijian_api`
- 把 devkit 依赖的三个小工具（ApiError 基类、submission_id 生成器、ISO 时间 helper）vendoring 进 `devkit/_vendor.py`，零依赖、零 flask
- `devkit/__init__.py` docstring 顶部"module reference"全部改回 `devkit.xxx`，不再指向 `xijian_api.devkit`
- `pyproject.toml` 顶层 `pythonpath = [".."]` —— 测试从 `devkit/` 跑时也能 import 到同级的 `devkit` 包
- 加 `_vendor.py` 不依赖任何 xijian_api 符号 → 测试加 `test_package_does_not_depend_on_xijian_api` + `test_package_does_not_depend_on_flask` 锁住解耦

#### PyInstaller 入口 + spec + 构建脚本
- `devkit/app.py`：PyInstaller 冻结的 `__main__` shim，跟 `__main__.py` 走的是同一个 `main()`，仅做 sys.argv 转发
- `devkit/xijian-devkit.spec`：onedir 模式（macOS .app 需要附带文件做代码签名/公证），显式 `excludes=["xijian_api", "flask", "flask_sock", "waitress", ...]` 把不相关包挡在二进制外
- `devkit/build-devkit.sh`：项目本地 `.venv` 隔离 API 环境和构建环境；`--target={all,dir,app}`、`--clean-venv`、`--no-install` 三个开关
- `.github/workflows/build-devkit.yml`：macOS arm64 + Windows x64 双平台矩阵；tag / release 自动上传 artifact 到 release

#### UI 文案清洗（devkit/ui/index.html）
- header subtitle：`本地打包 → SMTP 邮件投递 · 与主 API 完全隔离` → `本地打包并提交你的创作内容`
- 登录卡片 hint：`把开发者 ID 填进去，后续步骤会用它做限流与归档命名` → `填一个便于识别的标识，我们会用它来记录这次提交`
- 目标卡片 hint：`世界 / 角色 / 剧情 · ID 是你在主 API 里用的那个` → `选择提交类型，并填上对应的标识`
- 字段标签 `类型 (target_kind)` / `目标 ID (target_id)` → `类型` / `标识`（去掉 Python 内部命名泄漏）
- 补充说明 placeholder：`本次提交的额外说明，会写到归档 manifest 与邮件正文` → `本次提交的额外说明，会随内容一起发送`
- 提交卡片 hint：`点击后 DevKit 会离线打包、sha256、连接 SMTP 投递，全程不调用主 API` → `点击后会开始打包并发送，过程通常需要几秒到一分钟`
- 运行配置卡片 hint：`只读，部署前替换` → `本次提交使用的设置`
- 收件 chip tooltip：`接收方邮箱（硬编码）` → `本次提交将发送到此邮箱`

#### `.gitignore` 修复（拆出来顺手修的）
- 模板里 `*.spec` 误伤我们的手写 `xijian-devkit.spec`，加 `!devkit/xijian-devkit.spec` + `!*/xijian-devkit.spec` 否定规则
- `.idea/` 之前未整体 ignore，导致 PyCharm 自动生成的 `devkit.iml` / `modules.xml` 进了 git 索引；`.idea/` 整体 ignore + `git rm --cached` 把已入库的两个文件清掉
- 新增 devkit 专属 ignore：`devkit/.venv/` / `build/` / `dist/` / `__pycache__/` / `.ruff_cache/` / `.pytest_cache/`

### 没动的（与原因）

#### 1. UI 里"运行配置"卡片保留 SMTP 详细信息
**现状**：右栏 `config-card` 仍然显示 SMTP host / port / STARTTLS / user / 归档格式 / 体积上限。
**为什么留**：这套配置是开发者本人（mofan）关心的部署参数，窗口双击开后第一眼能看到"这次连的是哪个 SMTP、封顶多少 MB"是有用的；不像别的文案，那是给"普通用户"看的功能说明，SMTP 配置对开发者本身就是有效信息。
**接谁做**：如果以后 devkit 要交付给其他开发者用，再加权限/角色分层；当前先按"开发者本人工具"的口径保留。

#### 2. UI 里"历史提交"卡片显示 sha256 + SMTP 状态码
**现状**：`history-list` 每条记录展示 `sha256: xxxxxxxx…xxxxxx` 和 `smtp sent (250)` / `smtp failed (552)` 等。
**为什么留**：开发者要核对"邮件到底发出去了没 / 服务器认不认这条记录"——sha256 是对账凭据，SMTP code 是失败排查线索。这不是开发笔记，是工具的**操作反馈**。
**接谁做**：做 dashboard 时可以加"只显示摘要 / 显示详情"切换，简化默认视图；现在先按"完整信息"展示。

#### 3. devkit/`__init__.py` docstring 里的"test surface"段落仍列出内部函数
**现状**：`__init__.py:Test surface` 段落列了 `check_rate_limit / check_archive_size / pack_payload / send_submission_email / submit / ...` 等内部函数名。
**为什么留**：docstring 是开发者读源码时的导航，不是 UI 文案；保留能让以后维护 devkit 的人立刻看到"测哪些函数就够了"。docstring 本来就是给开发者看的，不属于"用户可见层"。
**接谁做**：不需要动——文档分层本来就分得清。

#### 4. 没有为 spec 加 codesign / notarize 步骤
**现状**：`xijian-devkit.spec` 的 BUNDLE 段 `codesign_identity=None`，未配 entitlement，未接 notarize。
**为什么留**：spec 是 PyInstaller 配置，不绑具体签名身份——签名身份是部署期的环境变量/密钥。Codesign / notarize 需要 Apple Developer ID + app-specific password，硬编码进 spec 不合适；下一步在 `build-devkit.sh` 加 `--sign --notarize` 走 env 注入更干净。
**接谁做**：CI 接入 Apple Developer ID 之后，在 GitHub Actions 的 macOS job 里跑 codesign + notarytool；spec 这层不动。

#### 5. devkit/`tests/test_devkit.py` 行数 1189（vs 之前的 1147）
**现状**：测试文件从 1147 行涨到 1189 行，新增约 40 行。
**为什么涨**：`test_package_does_not_depend_on_flask` 和 `test_package_does_not_depend_on_xijian_api` 两个结构性测试，每个 ~20 行（包括临时把 `flask` / `xijian_api` 设成 `None` 模拟不存在、再清掉 `devkit.*` 模块缓存、最后跑 `import devkit / devkit.api / devkit.main`）。这是**结构性契约**测试，不是功能测试 —— 牺牲一点行数换的是"以后谁都不会不小心把 flask / xijian_api 重新引入 devkit"。
**接谁做**：不需要拆 — 结构性测试就该集中在这一个文件里，不分散。

### 测试覆盖情况（更新后）
- 原有 83 个 devkit 测试全部通过
- 结构性契约测试 2 个新加（不依赖 flask / 不依赖 xijian_api）
- `python -c "import devkit; import devkit.api; import devkit.main"` 在 sys.modules 把 `xijian_api` 设成 None 时仍可正常 import —— 拆分落地

### 跨章节联动点
- **C0 流程图**：上轮（2026-07-04）已经把"开发者工具"指向"独立 Pywebview 窗口 + 邮件"。本轮补一条"开发者工具产物 = 独立 PyInstaller .app，不再挂在 xijian_api 包下"
- **A1.1 自动备份**：上轮留的 `devkit_state.json` 入备份清单的承诺，本轮没有新内容；维持原样
- **C5 接口表**：附录 C 已经写"C5 接口走 DevKit 窗口，不挂在 `/v1/xijian/*` 主路由下"——本轮物理拆分后这条更准确了，不用改

---

## 2026-07-11 · A4.3 场景与互动（首次实装 + 顺手修 A4.2 残留 flaky）

### 任务来源
接 A4.2（已 commit `7f90666`）的下一章节。A4.3 spec 列出 3 张表（`pois` / `travel_modes` / `interactions`），其中 `interactions` 与现有 `xijian_api.stubs.interactions`（chat-level 拥抱/接吻模板）**重名但不重意**——A4.3 spec 把 `interactions` 表明确划在场景侧，命名空间归 `/v1/xijian/scenes/*`，与 chat-level 的 `/v1/xijian/interactions` 隔离。

### 完成清单
- **stubs**（3 个新文件，全新写）
  - `stubs/pois.py`（490 行）—— CRUD + 三级父子约束（map → region → leaf）+ tree 渲染 + ancestor chain + descendants + children
  - `stubs/travel_modes.py`（330 行）—— CRUD + `estimate_trip` 预演（speed_factor 反比、stamina/event_chance 透传、可选 random_roll）
  - `stubs/scene_interactions.py`（680 行）—— CRUD + `trigger()` 完整流程（per-character cooldown 锁 / character-state interactable gate / NPC 死亡 gate / audit 写入 / A4.1 `fire_event` 联动）
- **state.py** —— 3 个新 bucket + reset + `__all__`
- **utils/ids.py** —— `gen_poi_id` / `gen_travel_mode_id` / `gen_scene_interaction_id`，前缀 `poi_` / `tmode_` / `sint_`
- **routes** —— `xijian_scenes.py` 单 blueprint 管 3 套资源，统一挂 `/v1/xijian/scenes/*`；注册到 `routes/__init__.py` 可选列表
- **conftest** —— autouse reset 链追加 3 个 stub 的 `reset_for_testing`
- **测试** —— 148 个新 case
  - `test_xijian_pois.py`（51 个）：纯函数 9 / CRUD 18 / 树查询 6 / 路由 17 / auth 1
  - `test_xijian_travel_modes.py`（39 个）：纯函数 11 / CRUD 15 / 路由 13
  - `test_xijian_scene_interactions.py`（58 个）：纯函数 14 / CRUD 16 / trigger 11 / 路由 17

### 顺手修 A4.2 移交时残留的 4 个 flaky
- **`conftest.py:130`** —— `_reset_state` 先调 `stubs_state.reset_for_testing()`（re-seed → `npcs.install_overload_handler()`），再调 `ov_stub.reset_for_testing()`（**清空 action-handler 寄存器**），handler 被后者干掉了。在 overload reset 之后**显式 reinstall** 一次 handler。
- **`stubs/npcs.py:tick_world`** —— 非 suspended 路径缺 `"suspended": False` 键，route 层 `out.get("suspended")` 永远 None。补字段。
- **`stubs/events.py:_evaluate_probability_trigger`** —— 原本用 `hash(("probability", bucket))`，被 `PYTHONHASHSEED` 随机化。换成 `_stable_hash_unit` 走 `hashlib.sha256(repr(key))`，**完全确定**。
- **`tests/test_xijian_events.py:test_sweep_can_find_both_true_and_false`** —— sweep 50 个连续 unix second，但默认 scheduler interval=60s，50 sample 折叠到 1 个 bucket，hash 是 `<0.5` 的话**所有 50 个都是 True**。改成 sweep `range(start, start+3600*2, 60)`，覆盖 120 个独立 bucket，3/3 稳定。

### 没动的与原因
1. **没重命名 `xijian_interactions` (chat-level 拥抱/接吻)** —— spec 把 `interactions` 划给 A4.3（scene-level），但现有 chat-level blueprint + 测试 + 文档都用 `int_` 前缀和 `/v1/xijian/interactions` 路径；改名是 7+ 文件跨多个 commit 的大改。本轮让两套并存：A4.3 走 `sint_` 前缀 + `/v1/xijian/scenes/interactions` 路径，**spec 实际行为与命名空间都对齐**。后续在 A3.2 验收期间统一收编（要么把 chat-level 改名 `xijian_social_actions`，要么给 A4.3 改名 `xijian_scene_actions`），那一轮单独评估。
2. **没 seed 任何内置 POI / travel_mode / scene_interaction** —— v2 spec 全部写"内置 + 用户自定义"但**没列内置清单**；A4.2 同款问题。等 v2.2/2.3 把内置清单明确下来再 seed。
3. **场景切换的画面/音效过渡（AC-1 < 2s）** —— 完全在客户端（DevKit / 桌宠）层，Core API 端不沾，**不是这个章节的事**。
4. **互动结果 → 角色状态 / 记忆** —— spec US-A4.3-03 写"自然反映到后续对话和记忆"，但 A3.2 / A1.2 都还没就绪（character_state 有但 A1.2 memory backfill 没接）。本轮 trigger 只写 audit + A4.1 fire_event，**不**主动改 character_state / memory。等 A1.2 起来时统一接，最自然。
5. **scene_interaction 没有版本号 / 草稿** —— chat-level interactions 有，scene-level 没加。spec 没说，**v2.1 spec 默认所有 CRUD 资源可被运营任意编辑**，多版本是 Over-engineering。
6. **effects payload schema 没卡死** —— A4.3 spec 不像 A4.1 有 trigger_config schema 那种结构。`effects` 留作 free-form dict，只约定 4 个 reserved key（`fire_event_id` / `stamina_delta` / `mood_delta` / `world_state`），客户端/运营怎么用随便。**等具体使用方长出来再收紧**。
7. **travel event 真触发的 dispatcher 没接** —— `estimate_trip` 算 `event_triggered` bool，但本轮没有 `trip_plan` API 把"事件真的发生"接进 A4.1 world_events。属于 A4.3 + A4.1 进一步联动，留给后续 trip-plan 章节。
8. **NPC target_type 没限制"必须存在"** —— 只在 NPC target 已死时拒绝；target_id 不存在时（运营手抖）不校验（保持 operator-friendly）。等真的被误用触发时再补强校验。

### 跨章节联动点
- **A4.1** —— `fire_event_id` 走 `events.fire_event` 真触发 world event（best-effort，单测 monkeypatch 验证）；失败不阻塞 trigger 主流程
- **A3.2** —— character-state read-only 查询 `_character_is_interactable`（health<=0 / status=unconscious/frozen/dead 全挡），**不**改写 character_state
- **A4.2** —— NPC `is_alive=False` 时 target_type=npc 的 trigger 被拒（`reason=target_dead`）
- **A2** —— 共用同一个 `world_audit.record` 入口（actor 限制在 ACTORS 集合里，本轮走 `user`/`system`），所有互动结果可回溯
- **C5** —— DevKit 走的是独立 Pywebview 窗口，**不**经过 `/v1/xijian/scenes/*` 路由；场景侧蓝图对 DevKit 是"只读 + 写入配置"两个 use case，目前没有 DevKit 专用 blueprint

### 真实启动验证
- 三套端到端（world → POI 三级树 → travel estimate → scene interaction trigger → cooldown 拒绝）走 test_client 全绿
- 触发 audit 写入 1 条 record
- cooldown 第二次返回 409 + `error.code=on_cooldown`，与 spec 行为一致

### 改动文件清单
```
modified:   core/xijian_api/stubs/state.py                (+26 行：3 bucket + reset + __all__)
modified:   core/xijian_api/stubs/__init__.py             (+3 import + 3 seed hook + 3 __all__)
modified:   core/xijian_api/stubs/npcs.py                 (+1 行：tick_world suspended 字段)
modified:   core/xijian_api/stubs/events.py               (+15 行：_stable_hash_unit helper)
modified:   core/xijian_api/utils/ids.py                  (+30 行：3 个 gen_*_id)
modified:   core/xijian_api/routes/__init__.py            (+1 行：xijian_scenes 蓝图注册)
modified:   core/tests/conftest.py                        (+8 行：npcs handler reinstall + 3 个 reset)
modified:   core/tests/test_xijian_events.py             (sweep 范围 50→120 bucket)
modified:   docs/Dev. Function List功能清单v2.md          (changelog 加 v2.5 行)
new file:   core/xijian_api/stubs/pois.py                 (490 行)
new file:   core/xijian_api/stubs/travel_modes.py         (330 行)
new file:   core/xijian_api/stubs/scene_interactions.py   (680 行)
new file:   core/xijian_api/routes/xijian_scenes.py       (510 行)
new file:   core/tests/test_xijian_pois.py                (590 行)
new file:   core/tests/test_xijian_travel_modes.py        (430 行)
new file:   core/tests/test_xijian_scene_interactions.py  (810 行)
```

数字：**762 = 614 (基线) + 148 (新增)，3/3 稳定 0 回归**。

---

## 2026-08-04 · 资源包系统（§B）+ 存储统一 + 版本同步

**主题**：用户可自行下载并加载角色/世界资源包；存储根统一到 CORE_ROOT；版本号单一事实源。

**改动清单**：

- 存储统一：`~/.xijian` → `~/Library/Application Support/XiJian/Core`（CORE_ROOT）。涉及 `config.py`（base_dir/packs_subdir/XIJIAN_DATA_DIR 覆盖）、`config.toml`、`store.py`（DEFAULT_DB_DIR + XIJIAN_DATA_DIR）、`runtime.py`（default_storage_dir/ensure_runtime_dirs）、`stubs/files.py`（文件目录从 /tmp 改为 storage.files_path，惰性解析）。
- 旧数据迁移：`stubs/migration.py` + `routes/xijian_migration.py`（GET status / GET conflicts / POST resolve）。幂等（.migrated_from_xijian 标记）、非破坏、冲突记录 + 选择保留（legacy/new）。
- 资源包引擎：`stubs/packs.py` + `routes/xijian_packs.py`（LIST/DETAIL/INSTALL/DELETE/RESCAN）。7z（py7zr 固实）与 zip 双格式解压，路径穿越防护，manifest 校验（schema xijian.pack/v1，兼容 xijian.devkit.submission/v1），包目录 `<存储根>/packs/<package_id>/`，启动扫描 + 预置包（env XIJIAN_PRELOAD_PACKS_DIR / core/preload_packs）。
- 资源导入真链路：`stubs/resources.py` 从假 zip 改为真实安装（path/file_id 两种入参，后台线程，job 状态 completed/failed）。
- DevKit 导出对齐：`character_editor.py`/`world_editor.py`/`memory_editor.py` 导出改为资源包布局（characters/<id>/、worlds/<id>/、memories/<id>/），修复 world_config.json 被错标为 world.json 的 bug；`build_manifest` 增加包字段（name/version/kind/author/dependencies/package_id），schema 保持 submission/v1（核心校验器两者兼容）。DevKit 导出即包。
- 版本同步：`core/scripts/sync-versions.py`（--dry-run/--check）。Config/Config.json 为唯一事实源 → pyproject.toml / __init__.py / 生成 `_version.py` / devkit version.py / devkit spec。`root.py` SERVER_VERSION 改读 `_version.py`。
- 文档：`docs/api.md`（§3.8 重写 + packs 端点）、`docs/BuildGuide.md`、`docs/CoreStartupGuide.md` 同步新存储路径；新增保姆级维护教程 `docs/维护教程.md`。

**没动的与原因**：

- macapp 全部（用户明确：将删除重写，仅文档提及）。
- `.github/`、`Config/` 之外项目根文件（规则只允许 docs/core/devkit）。
- API 协议版本 `api_version=1.0.0` 不参与同步（是兼容性契约，非构建版本）。
- 测试套件不设 XIJIAN_DATA_DIR（沿用现有 session 级 app），packs/migration 用 `_set_paths_for_test` 隔离。

---

## 2026-08-07 · macapp 资源包导入与管理（macapp 恢复维护）

**主题**：macapp 侧落地「导入角色/世界观资源包 + 资源包管理」；清理 OpenClaw 半成品（引用不存在的 ImportPackSheet 导致编译失败）；macapp 自本轮起恢复维护。

**改动清单**：

- 角色页：工具栏「新建角色」→「导入角色」（Finder 选 .7z/.zip → 异步导入 → 结果摘要），empty state 文案同步。`CharacterEditSheet.create` 模式保留为死代码（详情页 edit 模式仍在用），未删除以免影响既有编辑链路。
- 世界页：新增「导入资源包」入口（与角色页共用 `ImportPackSheet`），empty state 文案更新。
- 侧边栏：新增「资源包」tab（`AppViewModel.Tab.packs`，icon `shippingbox`）。
- 资源包管理页 `PackListView`：已安装包列表（名称/类型徽标/版本/描述）+ 卸载（二次确认，明示删除包目录与运行时记录，不可恢复）+ 重新扫描（`POST /v1/xijian/packs/rescan`）+ 导入入口。
- 导入面板 `ImportPackSheet`：NSOpenPanel 选包（.zip + UTType 7z 兜底）→ `POST /v1/xijian/resources/import`（kind 传 "mixed"，manifest 决定实际类型）→ `pollImportJob` 轮询 → 完成显示「已导入角色 X/世界观 Y/记忆 Z 条」→ 回调刷新列表；失败显示 job.error / APIError。
- 来源标记：`CharacterInfo`/`WorldInfo` 补 `packSource`/`packID`（CodingKeys 映射 `_pack_source`/`_pack_id`，Core 原样透出，端到端冒烟已验证）；列表行显示「资源包」紫色徽标，hover 显示包 ID。
- 模型/API：`PackManifest`/`PackInfo`/`ImportJobInfo` + `APIClient` 8 个 packs/import 方法（部分为 OpenClaw 遗留，本轮修正两处真实 bug：① `PackManifest` 自定义 `init(from:)` 吞掉合成成员初始化器导致 `PackInfo` 编译失败 → 移到 extension；② Core `POST /v1/xijian/resources/import` 202 只返回 `job_id` 无 `id`，原解码 `job.id` 为空会轮询 404 → 加 `job_id` 兜底）。
- 测试：macapp Swift 测试 80 → **91**（ModelsTests +9：PackManifest/PackInfo/ImportJobInfo/来源标记解码；APIClientTests +6：listPacks/importResource/getImportJob/uninstallPack/rescanPacks/installPack，MockURLProtocol 模式）。`xcodebuild build` 与 `test` 均 SUCCEEDED。
- Core 端到端冒烟（委托 general 执行，隔离 `XIJIAN_DATA_DIR=/tmp`）：`POST /packs/install`（zip + 7z 双格式、wrapper 形态展平）201、`GET /packs`、`GET /packs/<id>`、异步 `resources/import` 202→completed（含 result 三类计数）、错误码 `archive_not_found`/`invalid_extension` 400、`DELETE /packs/<id>` 后角色/世界/磁盘目录同步移除、同包重复安装幂等替换。测试包保留在 `/tmp/xijian-e2e-52982352/` 备用。

**没动的与原因**：

- `core/`、`devkit/`、`website/`、`.github/`、`Config/`、项目根文件：规则只允许 docs/macapp（用户本轮授权范围）。
- `CharacterEditSheet` 的 create 模式：角色页入口虽移除，但该 sheet 由详情页 edit 模式共用，删除 create 分支会扩大改动面、无收益。
- `Config/Config.json` 的 `macOSUIApp: "Unavailable"`：macapp 版本尚未接入 sync-versions.py，属事实（维护教程 §5.1/§5.3 已改注释对齐）；接入版本同步属后续任务，不在本轮授权目录内。
- 真实 GUI 点击验证（选文件→导入→完成 的端到端 UI 操作）：本环境无法驱动 macOS App 交互，未执行；HTTP 层已由 91 个单测 + Core 端到端冒烟覆盖，UI 人工验收留待用户。
- DevKit 侧无改动：导出即包（§B v2.10 已实装），与本轮 macapp 导入天然兼容，冒烟包即按 DevKit 布局构造验证。

**QA 整改（丝柯克复核后）**：

- `testRescanPacksPostsPath` mock 形状修正为真实契约 `{"installed":N,"errors":[]}`（原 mock `{"rescanned":2,"packs":[...]}` 是自证式断言，运行时不受影响）。
- `ImportPackSheet` importing 阶段补「取消」按钮 + 「关闭后导入仍在后台继续」提示（原 120s 轮询期间无法在 sheet 内主动关闭）。

## 2026-08-07 · Core 端口占用自动换端口（core + macapp 联动）

**主题**：Core API 启动时配置端口被占用**不再退出**——检测占用 → 报告占用进程 → 自动换空闲端口启动 → 通过端口文件把实际端口下发给 macapp；macapp 启动流程改为「端口文件 → 真实端口 healthz → token」。用户 ask_user 确认 3 个决策（默认自动换 + `--port-strict` 开关 / 最多探测 100 个 / Core 写 `run/xijian-<pid>.port` 文件作为正式发现机制）。

**改动清单**：

- `core/xijian_api/ports.py`（新）：`is_port_in_use`（SO_REUSEADDR 短连接探测，不保留端口）、`find_port_occupant`（psutil 尽力而为，绝不上抛）、`resolve_available_port`（从配置端口逐个 +1，最多 100 个）→ `PortResolution(port, occupied_by, changed)`，全部占满抛 `PortExhaustedError`。
- `core/xijian_api/app.py`：新增 `--port-strict`（保留「占用即退出」，供 DevKit 等固定端口场景）；默认模式在 `_serve` 前预检端口，占用时打印占用进程详情 + `已自动更换端口: X → Y`；新增 `_write_port_file`，在 discovery 写入后把**实际**端口写 `run/xijian-<pid>.port`（dev 模式落 `/tmp`）。
- `core/xijian_api/runtime.py`：新增 `default_port_file(pid)`，与 token 文件同目录同规则，导出进 `__all__`。
- `core/tests/test_port_fallback.py`（新，14 项）：真实 bind 探测、psutil 伪造（占用进程 PID/名称报告、空闲 None、死进程不抛）、扫描上移/换端口/耗尽/65535 边界、`--port-strict` 解析与中止、子进程端到端（占用 → 换端口 → 端口文件 → 真实端口 /healthz）。全量回归 **2259 passed**，0 回归。
- `macapp/Sources/Services/CoreManager.swift`：新增 `activePort`（`baseURL`/`effectivePort` 优先取它，未确认时回落配置端口）；新增 `waitForPortFile`（解析逻辑抽成静态 `parsePortFileData` 可单测）；启动流程改为 启动 → 读端口文件 → 真实端口 healthz → token → `.running(port: 实际端口)`；换端口时追加日志；stopCore / stopCoreSync / 意外退出 / resetForTesting 均清 `activePort`。
- `macapp/Tests/CoreManagerTests.swift`：+4 项（端口文件解析合法/非法、换端口后 baseURL 用实际端口、reset 后回落配置端口）。Swift 测试 80 → **95**，`xcodebuild build` 与 `test` 均 SUCCEEDED。

**没动的与原因**：

- 探测上限固定 100：从配置端口逐个 +1，避免扫进其他服务的端口段（Q2 决策）。
- 只报告**首选端口**的占用进程：中间候选端口只是过渡台阶，逐个报告没意义。
- 探测用短连接且不保留端口：避免对刚关闭端口误判；TOCTOU 窗口极小，`_serve` 的 EADDRINUSE 处理仍兜底干净退出（本地单用户服务，可接受）。
- `--port-strict` 是唯一跳过自动换端口的路径：外部需要固定端口的调用方用它保持「占用即退出」旧行为。
- macapp 一旦读到端口文件，所有请求（healthz / API 客户端）都走真实端口，不再有轮询错端口的窗口；端口文件读不到（超时）按启动失败处理并给出明确错误信息。

---

## 2026-12-09 · 世界导演面板、配额显示、1.1.0 Alpha 发布

**界面补完**

- 世界详情新增「世界导演」分页：调度器状态、间隔、手动跑一轮、最近八条决策
  （改了什么、为什么、失败错在哪）
- 桌面页「角色操作桌面」显示本小时用量与熔断状态，接近上限时变橙
- 新增 15 个三语键（总数 721）

**版本与产物**

`Config/Config.json` 的 `macOSUIApp` 提到 1.1.0，跑 `core/scripts/sync-versions.py`
同步。`project.yml` 的 `MARKETING_VERSION` 之前一直没被这个脚本更新，因为它要求
值带引号而这个文件写的是裸值，正则匹配不上，改了这么多次版本号其实一次都没同步
过。已改成带引号形式。

Core 用 `.venv-rebuild` 的 Python 走 PyInstaller 重新打包（`build-core.sh` 硬编码
`/opt/anaconda3/envs/xijianBase`，这台机器上没有）→ `ditto` 覆盖 `Resources/Core`，
确认内嵌的 `xijian-api` 里能找到 `speech_style`、`world_director`、`action_limits`。
App 用 `build-macapp.sh --release --skip-core` 构建，Info.plist 是 1.1.0，
产物 26MB zip，已作为 `macapp@v1.1.0` Pre-release 发布。

**一个藏了很久的问题：App target 从来没被编译过**

`xcodebuild test` 只编 `XiJianKit` 和测试目标，`Sources/App.swift`（app target 唯一
的源文件）一次都没参与编译。所以里面用到的内部符号一直是不合法的，只是从来没被
发现：`AppViewModel.Tab`、`selectedTab`、`InitiatedActionCenter.respondByID`、
两个中心的 `attach`/`detach`、`TouchBarController` 整类、`AppDelegateBridge`。

全部提到 public 后 Release 构建通过。教训写进 AGENTS.md：发版前必须跑一次
`build-macapp.sh --release`，`xcodebuild test` 全绿不代表 app 能编出来。

---

## 2026-12-09 · 桌面动作限流与熔断

安全规则（`mcp_rules`）只回答「这个动作允不允许」，没人管「一小时内能做多少次」。
客户端缺辅助功能权限时每个动作都会失败，队列只会被同样的失败刷满几十遍。

新增 `stubs/action_limits.py`：

- 全局每小时配额 60、每世界每小时 30（滑动窗口，环境变量可调，0 表示不限）
- 连续失败 5 次打开熔断，冷却 300 秒；任何一次成功立刻关掉，不需要人工解除
- 入队前检查，超限抛 `ToolError`，把可读理由交给模型。不用 500，也不静默丢
- `GET /v1/xijian/mcp/limits` 给出用量、剩余、熔断状态、最近一次拒绝原因

接线两处：`_enqueue` 检查并记账，`desktop_pets.report_result` 把成功/失败喂给熔断器。
测试的 autouse 夹具里加了窗口重置，否则整套跑下来会累积到全局配额，后半段用例
被莫名拒掉。

**验证**：core `2407 passed`（新增 10 条）。

还没做的：macapp 里没有展示配额余量的界面，世界导演也只有 API。

---

## 2026-12-09 · 记忆的人类向改造（间隔效应、强化、真实整合）

原来这套记忆只有「importance × 衰减 + 新近度」。两处明显不像人：

一，召回时把 `decay_score` 按旧基准重算后写回，等于每次回忆都把遗忘进度清零，
强度本身没变。应该反过来，想起一次就该变强一点，而且以后忘得更慢。

二，`schedule_consolidate` 是空壳：线程 `sleep(0.05)` 后把任务标成 completed，
什么都没做。而「睡眠期整理」恰是记忆像人的关键一步。

改动：

- `compute_decay_score` 加稳定度 `1 + 0.5 × access_count`，有效速率除以它。
  同一段时间里，被想起四次的记忆比没被想起的衰减得慢得多。
- 新增 `reinforce()`：按旧时钟结算强度 → 回补 0.15 → 把 `last_access_at`
  拨到此刻。顺序不能反，反了就成了重置。
- `recall_search` 的命中回写改走 `reinforce`。
- `consolidate()` 变成真作业：合并同角色内容重复的（留信息量大的）、
  够格转长期、强度低于 0.05 且重要性低于 0.5 的归档。只打 `archived`
  标记不删数据，误判还能捞回来。
- 结算时同时拨时钟，否则同一段时间会被衰减两次（现有测试里那条
  `does_not_double_decay` 就是守这个）。
- 归档条目从 `recall_search`、`search`、`load_context` 三处一起排除。
- `schedule_consolidate` 现在把统计写进 job 记录，失败也记 `failed`。

还是不像人的地方，说清楚：没有重构（记错细节后再讲出来会变形）、没有
情绪加权的提取失败（越急越想不起来）、没有相似记忆之间的干扰、没有
「记不清但确信」的置信度。这些要动数据模型，不是几个函数能补的。

**验证**：core `2397 passed`（新增 11 条）。

---

## 2026-12-09 · A8 客户端执行器、语感层、世界导演

三件事，对应「角色能在桌面活动」「AI 味」「世界要有个独立的 AI 管着」。

**一、A8 执行闭环的客户端（`DesktopActionExecutor`）**

服务端 `mcp/tools/desktop.py` 早就把角色的八种桌面动作入队了，macapp 却从没轮询
`/v1/xijian/mcp/pending`，队列里的动作永远停在 `pending`。现在每 2 秒取一批
（上限 5 条），认领、执行、回写。开应用、开网页（只收 http/https）、截图、键盘
输入、按键、鼠标点击、浏览器 click/type（AppleScript 驱动 Chrome 或 Safari）。
键鼠类先查 `AXIsProcessTrusted`，未知 kind 直接回写 failed，不假装成功。
每个动作写一行审计日志到 `~/Library/Application Support/XiJian/logs/desktop-actions.log`。
桌面页新增「角色操作桌面」卡片：总开关（默认开）、运行状态、最近记录、缺权限时
一键跳辅助功能设置。

已知不可靠处：浏览器自动化要求 Chrome 打开「允许 Apple 事件中的 JavaScript」，
没开就报错（如实回写，不静默）；Safari 需要「开发」菜单里的对应开关。

**二、语感层（`stubs/speech_style.py`）**

模型的默认口吻有固定的几样：先夸一句、`首先/其次/最后`、结尾「希望对你有帮助」。
这些与角色无关，但也不能全局砍掉，因为有的角色本来就这样说话。所以规则挂在
`character["speech_style"]` 上：`enabled` / `allow_praise_opener` / `banned_phrases`
/ `quirks` / `sentence_style`。提示层接进 `_build_character_context`，后处理只兜
开头整句场面话和结尾客套两处，且只在砍掉后还有内容时才动手。

局限要说清：后处理是按句式规则匹配的，模型换个说法就漏；真正的效果取决于提示层
和模型本身。这一层只能压掉最机械的那部分，做不到「彻底没有人味」。

**三、世界导演（`stubs/world_director.py`）**

每 300 秒（`XIJIAN_WORLD_DIRECTOR_SECONDS` 可调）读一次世界快照，让模型只输出一个
JSON 补丁（weather / time_of_day / note），校验后走 `patch_environment` 应用。
未知天气丢弃，时段夹到 0..1439，非 JSON 放弃这一轮，后端异常记 error 继续跑。
每轮决策留环形日志，`GET /v1/xijian/worlds/<id>/director` 可查，
`POST .../director/run` 可手动跑一轮。

注意成本：这是每个世界每 5 分钟一次真实模型调用。接远程付费后端时一天约 288 次，
觉得多就把 `XIJIAN_WORLD_DIRECTOR` 设成 0，或者在世界记录里写
`director_enabled: false`。

**验证**：core `2386 passed`（新增 30 条：执行器 6、语感 17、导演 13）、
macapp `213 tests, 0 failures`、devkit `207 passed`。

---

## 2026-12-09 · 世界演化调度器在关闭演示数据时根本没启动

`stubs/events.py` 的 `seed_default()` 只做一件事：启动世界事件调度线程（环境变量
`XIJIAN_EVENT_SCHEDULER` 门控），不播种任何事件模板。但 `stubs/seed_all()`
把它写在 `if seed_demo_data:` 分支里。真实用户配置默认 `seed_default_data=false`，
于是世界永远不会自己演化，而界面上一切正常，日志里也没有报错。

修法：移到「始终播种」的系统级段，与 `character_state`（状态 tick）、`npcs`
（NPC tick）、`manual_backups`、`snapshots` 保持一致。新增
`tests/test_xijian_startup_schedulers.py`：演示数据关闭时断言事件调度器、
角色状态 tick、NPC tick 三个线程都是 running。

顺带核实的两处（都还没做，属于「服务端有、客户端没有」）：

- `desktop_pets.can_layout` 只存了一个布尔，全仓库没有执行者。macOS 上改桌面图标
  排布要 Finder 的 AppleScript 加辅助功能权限，会直接动用户的桌面，不做。
- `mcp/tools/desktop.py` 把角色发起的 `app_launch` / `browser_open` /
  `keyboard_type` / `mouse_click` 等动作入队并发 `desktop_pet.pending` 事件，
  但 macapp 从来没有轮询 `/v1/xijian/mcp/pending`，所以这些动作永远停在
  `pending`。客户端执行器要么自动注入键鼠、要么逐条弹批准，属于会动用户桌面
  的改动，需要单独决定。

**验证**：core `2356 passed`（新增 2 条）。

---

## 2026-12-09 · 屏幕感知、应急快捷键、角色形象管理、devkit 入口修复

**屏幕感知（README「未实现」清单里的一项）**

- `macapp/Sources/Services/ScreenPerception.swift`：`SCScreenshotManager` 抓主屏 PNG
  （macOS 14+，部署目标正好是 14.0），按 OAI 视觉格式（`text` + `image_url` 的
  data URL）请求 `/v1/multimodal/completions`，返回模型描述。
- 对话页「看屏幕」按钮：描述写进输入框，用户确认后再发送；抓不到时提示
  「屏幕录制」权限。
- 服务端 `routes/multimodal.py`：未指定 `model` 时自动挑已注册的多模态模型
  （优先 `loaded=True`），原来硬编码 `stub-multimodal` 只会命中 mock。

**应急快捷键（A5.2 客户端那一半，规格里明确标 TODO）**

- `macapp/Sources/AppKit/SafetyStopHotkey.swift`：Carbon `RegisterEventHotKey`
  注册系统级 ⌃⌥⌘Q（不需要辅助功能权限），触发 `POST /v1/xijian/mcp/safety_stop`，
  弹「清理并恢复 / 保持冻结」，分别回写 confirm / cancel。菜单栏也加了入口。
- 服务端状态机与 lockout 语义沿用现有实现，没有改动。

**角色形象与声音管理（A3.1 的客户端）**

- 角色详情页新增「形象与声音」：绑定多套 3D 模型、切换启用、删除、管理声音样本、
  显示动作库。
- 预览只渲染 `USDZ / SCN / DAE` 与立绘图片（SceneKit）。VRM / GLB 明确提示
  需要外部转成 USDZ，不用自绘占位冒充 3D。

**devkit 入口修复**

`core/pyproject.toml` 的 `xijian-devkit = "xijian_api.devkit.main:main"` 指向不存在的
模块（devkit 早已是仓库顶层独立包），装完就 `ModuleNotFoundError`；同文件的
`xijian_api.devkit.ui` package-data 与 PyInstaller spec 的 devkit UI datas 同样是空指向。
三处删掉，`AGENTS.md` 的入口说明改成 `devkit/app.py` + `build-devkit.sh`。

**许可证**

本轮只用了 Apple 系统框架（SceneKit、ScreenCaptureKit、Carbon HIToolbox、
UniformTypeIdentifiers）与标准库，没有新增第三方依赖，MIT 许可范围没有被改变；
`NOTICE` 里的 DiffSinger（Apache-2.0）、MLX（MIT）、py7zr（LGPL）等既有条目不受影响。

**验证**

- core：`2354 passed`（随后新增屏幕感知路由默认模型，跑全量再确认）
- macapp：`207 tests, 0 failures`（含新增的 ScreenPerception / 角色资源 / 快捷键代码编译）
- devkit：`207 passed`

---

## 2026-12-09 · A3.1 角色资源路由、通话真实回复、音频远程后端回退

**A3.1 角色资源 HTTP 路由**

存根层（`stubs/characters.py`）这套表一直有完整 CRUD，但没有任何路由，US-A3.1-01
「同一角色绑定多个 3D 模型版本并切换」在客户端根本做不到。补上：

- `/v1/xijian/characters/<id>/models`（GET/POST）+ `/models/<mid>`（GET/PATCH/DELETE）
  + `/models/<mid>/activate`；`activate` 走存根层的「唯一激活」语义。
- 同类 `/motions`、`/voices`、`/handwritings` 的列表与创建、删除。
- `/generation-references` 暴露跨模态一致性参考（姿势图 / 动作片段 / 声音样本 / 贴图）。
- 角色不存在时统一 404；`kind` 非法（非 vrm/fbx/glb/sprite）返回 400。

**A6 通话回复接到聊天管线**

`voice_calls.set_reply_handler` 从来没有调用方，所以每一通电话角色都只回
「（通话循环框架已就绪：请注册回复处理器以获得真实回复。）」。现在
`voice_calls._generate_reply` 在无自定义处理器时调用
`xijian_api.app.default_voice_reply`：压一个 app_context，用通话记录的
`dialogue_context` 组织消息，走 `stubs.chat.complete`（带 `character_id`，人设与
记忆召回生效），取第一条 choice 的文本。模型选择优先已加载的 chat 模型。

原来的 `test_default_reply_fallback` 断言的是占位文案，改成两条：
`test_reply_comes_from_chat_pipeline`（默认走管线）与
`test_fallback_when_chat_pipeline_unavailable`（管线不可用时仍回落占位）。

**TTS / STT 回退到应用内配置的远程后端**

配置里的 `[backends.tts]` / `[backends.stt]` 默认只有 mlx → gguf，而应用内「AI 后端配置」
写的 `state.ai_backends` 只服务聊天（动态模型解析）。结果是配了 OpenAI 兼容端点的用户
能聊天、听不到声音。`stubs/audio.py` 增加 `_dynamic_remote_backend(task)`：配置链抛
`BackendUnavailable` 时，取默认远程后端的 base_url / Keychain 密钥构造 openai 后端，
模型名读设置里的 `tts_model` / `stt_model`（缺省 `tts-1` / `whisper-1`）。

**验证**

- core：`2354 passed`（新增 8 条：角色资源 5 条、音频回退 3 条，另加两条通话回复用例）
- devkit：`207 passed`（本轮未改）
- macapp：`207 tests, 0 failures`（本轮未改）

**没动的与原因**

- 歌唱（DiffSinger）、3D 模型渲染、屏幕感知：见下一节，本轮不碰。
- `core/pyproject.toml` 的 `xijian-devkit` 入口指向不存在的 `xijian_api.devkit.main`；
  devkit 已是仓库顶层独立包。已确认 `xijian-devkit --help` 会 ModuleNotFoundError，
  单独修（涉及打包入口，不与业务改动混在一起）。

---

## 2026-12-09 · 回到 macapp v1.0.0 基准，补齐 A7 客户端与 A5.2 执行循环

**基准**：分支 `rebuild/from-macapp-v1.0.0`，从 tag `macapp@v1.0.0`（ac09da5）起。目的：按
`Dev. Function List功能清单v2.md` 把没做完的功能全部补上。

**A7 主动发起聊天/通话（原先只有服务端）**

- 新增 `Models/InitiatedAction.swift`：动作记录与通知策略的解码，WS 事件的 `action_id` 与
  记录的 `id` 都认。
- 新增 `Services/InitiatedActionCenter.swift`：应用级 WS 订阅 `character.initiated_action`，
  收件箱去重、未读计数、系统通知（接受/拒绝动作，点通知本体打开收件箱）、响应回写
  `POST /v1/xijian/initiated-actions/<id>/respond`、通知开关读写服务端策略。
- 新增 `Views/InitiatedInboxView.swift` 与侧边栏「收件箱」页签（带未读数角标）；菜单栏
  增加「收件箱」入口。
- `AppDelegate` 注册 `UNNotificationCategory` 并实现 `UNUserNotificationCenterDelegate`；
  Core 启动/重启后由 `CoreManager.connectionInfo` 提供地址与 token 重新挂载。

**A5.2 桌面客户端执行循环（原先路由直接 501）**

- `routes/xijian_desktop.py`：`GET /v1/xijian/mcp/pending`（支持 `?status`/`?limit`/`?claim=1`）、
  单条读取、认领、结果回写全部实装；回写沿用存根层的 AC-4 gate（动态壁纸激活时写类动作
  记 `failed`，`blocked_by=wallpaper_mode_read_only`），成功后追加 `pet_action_log`。
- `tests/test_xijian_desktop.py`：把原来断言 501 的两条改成真实链路（轮询→认领→回写→审计），
  新增 AC-4 gate 与 404 两条。

**测试基础设施（原先整个 suite 卡死）**

- `URLProtocol` 驱动不了 `URLSession.bytes(for:)`，流式测试全部挂起。请求构造抽成
  `APIClient.makeChatRequest(_:)`，字节流来源改成可注入的 `chatByteStreamProvider`；
  `testChatRequestPathAndBody` 直接断言构造出来的请求。
- 流结束日志写 `CoreManager.shared` 会初始化它，而初始化要读钥匙串（`SecItemCopyMatching`），
  在测试进程里阻塞在主线程等授权。日志出口改成 `APIClient.logSink`，测试里置空。
  这不是测试专属问题：任何在无授权环境下实例化 `CoreManager` 的路径都会卡在这里。

**验证**

- core：`2342 passed`（另 3 条 zstandard 相关用例需要 `pip install zstandard`，装上后全绿）
- devkit：`207 passed`
- macapp：`xcodebuild test` 全绿（见本条上方的实测输出，数字随本轮测试文件增加）

**没动的与原因**

- 桌宠 / 动态壁纸客户端、TouchBar、3D 模型、真实 STT/TTS：本轮只做 A7 与执行循环，
  其余按计划继续，未动代码。
- `macapp/Resources/Core` 不进仓库（.gitignore），构建前先跑一次 PyInstaller
  （`.venv-rebuild/bin/python -m PyInstaller core/scripts/xijian-api.spec --distpath macapp/build/dist`，
  再 ditto 到 Resources/Core）。

## 2026-12-10 · 合入 main、界面四处修、构建自签

### 任务来源
用户指示：把 `rebuild/from-macapp-v1.0.0` 合进主分支（今后就在 main 上走），然后修
四件事：欢迎页选远程 AI 没有引导、左侧菜单点了没反应且首页卡片信息太少、Core 启动
不正常、没有 codesign 导致每次更新都要重授权限，并且要求签名以后每次发版自动做。

### 已完成

**合入主线**：`a23b794 合并 rebuild/from-macapp-v1.0.0 到 main`，分支随后停在
`3a22c56`，main 继续往前。

**欢迎页远程 AI 引导**：`OnboardingView` 的 `AISourceConfigSection(showsDetails:)`
改成 true，引导页直接展开端点、密钥、模型三栏；新增
`Sources/Models/ProviderPresets.swift`，预置 55 家提供商（国内、国际、本地服务），
选中即填 baseURL 与模型示例，模型 ID 只在空的时候补，不覆盖用户已填的值。密钥仍只进
钥匙串。

**侧栏与首页**：侧栏每一项改成显式 `Button` 驱动 `selectedTab`，不再依赖 `List` 的
selection 绑定（绑定点在图标或行空白处不生效，表现为「点哪个都没反应」），收件箱未读
数改成自绘徽标。首页新增「当前内容」概览与卡片副标题：角色、世界、记忆、资源包的数量
与前三个名字，四个接口分别拉，单个失败只影响自己那一行。

**Core 启动**：
- 端口文件等待与 token 等待拆开（120s / 30s），首启迁移与播种不再被 30s 误杀；
- 端口超时的错误信息原来引用不存在的 `logLines`，改用 `recentLogs` 最近五条；
- `build-core.sh` 的解释器不再写死 conda 的 `xijianBase`，缺失时回退仓库
  `.venv-rebuild`，两者都没有才报错（本机就是没有 conda 的这台，之前直接构建失败）。
- 实测：`macapp/build/core-dist/xijian-api/xijian-api --port 18978` 用临时数据目录与
  预置 token 启动，日志走到「werkzeug 服务启动」，写出 `tmp/xijian-<pid>.port`，
  `/healthz` 返回 `XIJIAN_OK_v1`，`/v1/xijian/characters` 带 token 返回空列表。
  未预置 token 时按设计拒绝启动（`the API cannot start without a bearer token`）。

**签名**：`Scripts/codesign-app.sh` + `build-macapp.sh` 默认调用，`--skip-sign` 显式跳过。
三个坑，都是实测撞出来的：
1. 钥匙串里同时有 `Skyc8266` 与 `skyc8266`，直接传名字报
   `ambiguous (matches ...)`，签名整体失败。改成先把名字解析成证书指纹再传给 codesign。
2. `--deep` 单签会在嵌套框架上留下 `nested code is modified or invalid`。改成按路径
   深度从深到浅逐个签（mach-o 先于包它的 framework/app），外层 app 最后带 entitlements 签。
3. 自签证书带 ServBay 中间 CA，codesign 自动生成的 designated requirement 是
   「certificate root = H(叶子)」，而真正的 root 是 ServBay Root CA，于是校验永远报
   `does not satisfy its designated Requirement`。显式传
   `--requirements '=designated => certificate leaf = H"<指纹>"'`，签名就能满足自己。

**验证**
- macapp：`xcodebuild test` 213 tests, 0 failures
- core：上一轮全量 2354 passed（本轮只动构建脚本，未改 Python）
- 签名：`codesign --verify --deep --strict` 对 Release 版 app 通过，外层
  `Authority=Skyc8266 → ServBay User CA`，内层 `Contents/Resources/Core/xijian-api`
  同样 valid 并满足自身 DR

### 没动的与原因
- 没有启动 GUI 实测：开窗口会盖住用户正在用的窗口。签名版 app 的启动、
  首启迁移、权限继承要用户自己点一次确认。
- 1.2.0 以 Pre-release 发布（`macapp@v1.2.0`，资产 `XiJian-v1.2.0.zip`，26M），
  包里 app 实测 `valid on disk` + `satisfies its Designated Requirement`，
  `Authority=Skyc8266 → ServBay User CA`，版本 1.2.0。用户实测确认后才转正式版。
- CI 不加签名：runner 上没有这张证书，签名只在本地 `build-macapp.sh` 里做。
- 提供商列表里的 baseURL 是各家公开文档的 OpenAI 兼容端点，个别聚合站可能改域名；
  端点字段可编辑，选错直接改。

---

## 2026-12-11 · 远程 AI 满屏 401、模型列表、OpenCode 提供商、引导页扩充

### 症状与根因
选「远程 AI」之后到处报「鉴权失败（token 无效）」的 401。根因不在密钥：`UserProfileSettings.applyAISourceToCore()` 在远程分支里把 `CoreManager.useCustomServer` 置真，并把 `customBaseURL/customToken` 设成服务商地址与密钥。`makeClient()` 于是把所有请求发往服务商，`/v1/xijian/characters`、`/v1/xijian/worlds` 这些本地路由在服务商那边不存在或不被接受，回 401，而 App 把任何 401 都显示成 token 无效。

### 改动
- 远程 AI 不再改写 App 的目标地址：Core 始终本机运行，远程只是推理出口。远程配置改走 Core 已有的 AI 后端 + 动态模型机制：`RemoteProviderSync.swift` 里 `syncRemoteProvider` 建/更新名为 `XiJian Remote` 的后端（base_url、密钥、额外请求头），再按模型 ID 登记一条动态模型。Core 启动完成、引导完成、设置里改配置时都会触发一次。
- 设置与欢迎页共用 `AISourceConfigSection`：新增「获取模型列表」，先确保后端已登记，再走 `GET /v1/xijian/backends/<id>/remote-models`（Core 代理请求 `{base_url}/models`），成功把模型 ID 变成下拉选择，失败显示服务商返回的原因。
- 提供商加 OpenCode Zen（`https://opencode.ai/inference/openai/v1`）与 OpenCode Go（`https://opencode.ai/inference/go/openai/v1`）。Go 要求请求带 `x-opencode-session`，按端点自动补，取值是进程内稳定的伪会话 ID。
- 引导页三页扩到四页：新增「关于你」（`userName`、`identityDescription`）与起始内容（`NSOpenPanel` 选资源包 → `POST /v1/xijian/packs/install`；Core 未运行时明说需要先启动）。

### 验证
- macapp：`xcodebuild test` 213 tests, 0 failures（原 `testApplyAISourceRemoteConfiguresCore` 断言的是旧行为，改成断言远程来源不会打开 `useCustomServer`、不会改写 `customBaseURL/customToken`）。
- 链路实测（本机 Core + 假服务商）：`POST /v1/xijian/backends` 建后端 → `GET /v1/xijian/backends/<id>/remote-models` 返回 `mock-model-a/b` → `POST /v1/xijian/models` 登记 → `GET /v1/models` 列表里出现 `mock-model-a`，与 App 的模型选择器读的是同一个接口。
- 假服务商只实现 `GET /v1/models`，测试后进程与临时目录都已清理。

### 没动的与原因
- 没有改动 Core 的鉴权逻辑：本地 token 校验本身没问题，问题在客户端发错了目标。
- 远程模型不会自动变成聊天默认模型：仍由用户在模型选择器里挑，避免改了他的选择。
- 引导页的「导入资源包」需要 Core 已运行；首启时 Core 通常已经起来，没起来会明确提示。
- 1.3.0 已以 Pre-release 发布（`macapp@v1.3.0`，资产 `XiJian-v1.3.0.zip`，26M）。解包复核：
  `CFBundleShortVersionString=1.3.0`，`codesign --verify --deep --strict` 通过，
  `Authority=Skyc8266 → ServBay User CA`。

---

## 2026-12-11 · 设置与引导统一：服务商配置只有一套界面

### 症状
欢迎页能挑提供商、能填端点与密钥，进设置里改「AI 后端」却只有手填名称、类型、Base URL、Key 四栏：没有提供商列表，没有模型列表，也没有测试连接。同一件事两处两套做法。

### 改动
- 新增 `Views/ProviderConfigFields.swift`：提供商（60+ 条）、端点、密钥、模型（可下拉可手填）、「测试连接并获取模型」。欢迎页的 `AISourceConfigSection` 与设置里的后端编辑表单都用它，行为一致。
- Core 新增 `POST /v1/xijian/provider/models`：接受尚未保存的 base_url / 密钥 / 额外请求头，代理请求 `{base_url}/models` 并归一化返回。原来的 `GET /v1/xijian/backends/<id>/remote-models` 内部复用同一个实现 `_fetch_remote_model_list`。密钥被拒时回 502 `backend_unauthorized`，消息写明「服务商拒绝了这个密钥」。
- 设置里的后端编辑器重写：选提供商自动填端点与名称、密钥走钥匙串、保存时把选中的模型登记进 Core（`POST /v1/xijian/models`），聊天页模型选择器才看得到。
- `UserProfileSettings` 增 `remoteProviderID`，用于回显选中的预置。
- 顺带把 `ModelManagementView` 与 `SettingsView` 里剩下的 28 条硬编码中文改成 `loc()`，三语补齐；本地 AI 源的说明从「模型下载功能即将开放」改成实际行为（本地模型在「模型」页加载，也可以从服务商导入远程模型）。

### 验证
- core：`pytest core/tests/test_provider_models_probe.py` 4 passed（本地假服务商：正常返回、缺 base_url 400、401 → 502 `backend_unauthorized`、已保存后端走同一实现）。
- macapp：`xcodebuild test` 213 tests, 0 failures。
- 真实链路上一轮已验：建后端 → 拉模型 → 登记 → `/v1/models` 出现该模型。

### 没动的与原因
- 没有做「全量功能审计」：用户要求下一个版本功能全量完成，这需要逐页核对（每个按钮对应的接口、每种失败的提示、空态与权限），不是一次提交能收尾的。本次只修了他指出的设置/引导不一致与本地化遗漏。
- 本地模型的下载（从 HuggingFace 拉权重）仍未做，Core 只支持加载已放在磁盘的 MLX / GGUF 模型。

---

---

## 维护约定

- 每次改完一个章节，**当日**补一条到本文件，格式：日期 + 章节 + 改动清单 + 没动的与原因
- 不要再新建别的笔记文件——都进这里，保持单一来源
- 跨章节的设计决策（比如 A5.x 怎么挡 critical）写到对应章节下"跨章节联动点"
- 文档里的 `[TODO]` 实际化之后，从 v2 文档摘掉，并在本文件留一行"摘除记录"

## 2026-12-11 · 首页 / 对话 / 收件箱 / 桌面四处修（1.3.2）

两个只读审计子代理分别过了一遍页面，这一节记 audit-a（首页、对话、收件箱、桌面）的修复。

### 改动

- 对话恢复：`ChatViewModel.restoreChat()` 在对话页出现时调用，没有会话就建一个，有会话就把历史读回来。此前 `loadMessages()` 在整个工程里没有任何调用点，重启后聊天记录永远是空的。
- 发送语义：`send(text:)` 改为返回是否成功；失败（Core 未运行、没有模型、建会话失败、流式抛错）时输入框保留原文。流式失败还会收走预先插入的空回复气泡，不再留下一条永远空着的气泡。
- 「删除会话」与「新会话」拆开：前者二次确认并说明不可恢复，后者只是开一个新会话；Core 未运行时两个按钮都禁用。
- 固定角色单一数据源：新增 `PinnedCharactersStore`（`@Observable`，UserDefaults 落盘）。此前 `HomeView` 的 `@State` 和卡片自己的 `@AppStorage` 各存一份，取消固定只改了卡片那份，卡片赖着不走。角色列表右键补上「固定到首页 / 取消固定」。
- 首页点固定卡片：改为写 `AppViewModel.pendingCharacterID` 再切页，角色页读到后清空并打开详情。原来是把 detail 赋给首页私有的一份 `CharacterViewModel`，列表用的是另一实例，点了没反应。
- 收件箱：`InitiatedActionCenter` 由 `@State` 改 `@ObservedObject`（原来 `@Published` 变化不触发重绘，「已执行 0 次」永远不变）；回写动作加 in-flight 集合防连点；已接受的动作给「去对话」入口。
- 未读角标：服务端只有 pending 状态，刷新会把点过已读的又算回未读。本地记住看过/回过的 action id（`xijian.inbox.readIDs`），未读只算不在集合里的 pending。
- 桌面：`DesktopPetCenter`、`DesktopActionExecutor` 改 `@ObservedObject`；桌宠删除加二次确认；壁纸「启用」改按 characterID 直连（原来要先在本地角色列表里找到这个名字，列表没加载好按钮就是哑的）；关闭壁纸保留一条未启用记录而不是从列表里删掉；角色列表空态区分「加载失败（含错误与重试）」和「确实没有角色」。
- 对话页的角色/世界选择器不再 `.labelsHidden()`，两个下拉有名字。

### 没动的与原因

- 收件箱「接受来电」仍然只回写状态并给「去对话」入口，没有接 WebRTC 通话：通话本身依赖 A6 的语音链路，属另一块工作，这轮不塞进去。
- 消息列表滚动到底部、长会话虚拟化没做，先保证内容正确。
- 审计里「角色/记忆分页」两条仍按 20/100 截断显示，分页交互另开。

## 2026-12-11 · v2 起步：Core 托管 WebUI

架构见 `docs/architecture-v2.md`（v2 的唯一依据）。这一段只记这一轮的实现与决策。

### 做了什么

- Core 新增 `xijian_api/webui.py`：托管页面外壳、静态资源、manifest；会话 cookie 只在回环请求上下发，HttpOnly + SameSite=Strict；带 cookie 的写请求校验同源。
- 鉴权扩展在 `auth.verify_bearer()`：公共路径（`/`、`/assets/*`、manifest）无凭据可读；带有效会话 cookie 的回环请求等同 Bearer。程序化客户端行为不变。
- `GET /` 按 `Accept` 分发：显式要 `text/html` 且不要 JSON 的（浏览器）给外壳，其余继续拿原有 JSON 信封。`curl` 与 API 客户端不受影响（有测试）。
- `xijian web`：读 `tmp/xijian_core.json` 的端口，`open http://127.0.0.1:<port>/`。找不到 discovery 时返回 1 并提示 Core 未运行。
- WebUI 首版在仓库根 `webui/`：`index.html` + `assets/{app.css,api.js,app.js}`，无构建步骤、无外部资源。已接：对话（流式、停止、历史渲染、最近对话）、角色列表、设置里的连接信息。
- 新增 `core/tests/test_webui.py`：外壳与 cookie、静态资源与路径穿越、无凭据 401、cookie 授权、跨源写拒绝、`_open_web` 两条。

### 决策

- 浏览器的凭据不落到 JS 里：页面只用 HttpOnly cookie，前端代码不接触 token。这样 XSS 拿不到长期凭据，也省掉「把 token 写进 localStorage」这种常见错误。
- 会话只发回环地址。本机同用户进程本来就能读 0600 的 token 文件，因此不额外降低安全等级。
- 页面入口用系统浏览器 + 一个只做 `open` 的 `xijian.app`，不做 WKWebView 壳：省掉 WebView 生命周期与签名负担，用户拿到的就是他熟悉的浏览器。
- 前端不引入 Node 工具链。改一个文件刷新即见，不给自己加构建层。
- 版本号这一轮不动。v2.0.0 的发布条件是「安装器 + Agent 到位」，现在只是 v2 的第一段。

### 没动的与原因

- 世界、记忆、收件箱、资源包、桌面宠物尚未进 WebUI：先把「一个能真实对话的壳」跑通，再逐块搬，避免一次铺开十个半成品。
- WebSocket 事件（收件箱角标、主动来信）没接：浏览器 WS 不能带 Authorization 头，要另做一个会话换票的入口，单独一轮做。
- DevKit 未并入（按设计延后）。
- macapp 未归档：等 v2 能日常使用后再打 tag 收起来，现在它仍是唯一完整可用的客户端。

### 验证

- `core/tests/test_webui.py` 9 条通过；`test_auth.py` / `test_healthz.py` / `test_errors_dual_format.py` 回归通过。
- 真进程探针（端口 18982，`XIJIAN_DEV=1`）：`/healthz` 200；带 `Accept: text/html` 的 `/` 返回外壳并下发 cookie；无 cookie 访问 `/v1/xijian/characters` 为 401，带 cookie 为 200；`/assets/app.js` 200。
- 无头浏览器（Playwright，1280×820）：历史消息渲染 2 条、粗体正常；真实发送一条后 mock 后端流式回复渲染完整，控制台无报错。

### 第一阶段的第二遍：把其余页面接进 WebUI

- 新增 `webui/assets/views.js`：世界（列表、状态浮层、切换、删除、新建）、记忆（列表、服务端搜索、新建、编辑、删除、按角色筛选）、收件箱（列表、接受/拒绝/忽略、去对话、角标）、资源包（列表、上传安装、按路径安装、卸载、重新扫描）、角色详情（显示名/人设/默认情绪、保存、删除、开始对话）与角色新建。
- 角色卡片改为打开详情，不再直接进对话；详情里给「返回列表」。
- 收件箱状态文案中文化：pending 待处理、accepted 已接受、declined 已拒绝、ignored 已忽略。
- 记忆搜索的返回是 `{entry, score}`，列表接口直接给 entry，渲染层统一摊平，两处不会画空。
- 资源包安装的文件选择改成自定义按钮加文件名，绕开浏览器原生英文文案。
- 顶部工具栏补 `.topbar-actions` 的 flex 规则：原来 `.text-button` 是 grid，多个按钮在窄容器里竖着排。

验证：Playwright 逐页跑通（世界列表与状态浮层、记忆列表与服务端搜索、收件箱接受后角标 1→0 且出现「去对话」、资源包装载浮层、新建角色卡片 1→2、角色详情保存写入 Core），控制台零报错。

### Core 自持：token 自置与 launchd

- `auth.setup_token()` 在 token 文件缺失时自行生成并写盘（0600），不再以「生产模式必须预置」拒绝启动。开发模式下生成的 token 仍会在退出时清理，自置的生产 token 跨重启保留。
- 新增 `xijian_api/cli.py`：`xijian web / status / logs / start / stop / restart / version / serve`。`app.main` 在 argparse 之前分发这些命令。
- 冻结产物安装到 `~/Library/Application Support/XiJian/Core`（程序与数据同目录，沿用 v1 布局），`webui/` 复制到二进制旁边；旧程序备份在 `Core/.backup-v1-20261212/`。
- LaunchAgent `com.skyc8266.xijian.core`：`RunAtLoad`、`KeepAlive` 仅在非正常退出时重启、日志写 `~/Library/Logs/XiJian/core.log`、`LimitLoadToSessionType=Aqua`。
- `/usr/local/bin/xijian` 是一个 shim，转发到 Core 二进制；不带参数时等于 `xijian status`。

**未完成的一步**：`launchctl bootstrap` 在 Hermes 网关内被安全策略拦下（防间接重启网关），需要在普通终端执行一次：

```
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.skyc8266.xijian.core.plist
```

不执行也能生效，下次登录时 launchd 会自动加载。验证：`xijian status` 应显示「运行中」和端口 18500。

**构建期签名**：本轮 PyInstaller 仍是 ad-hoc 签名，正式签名随安装器一起做（设计文档里那条不变）。

### Agent：原生能力进程（第二阶段）

- 新增 `agent/`（SwiftPM，无第三方依赖）：`XiJianAgent` 可执行文件，`LSUIElement`，菜单栏常驻，不占 Dock。
- HTTP 只监听 127.0.0.1（`requiredLocalEndpoint` 指定，实测 `lsof` 是 `127.0.0.1:<port>`，从局域网 IP 连返回 000）。鉴权用 Core 的 token（`--token-file` 或 `XIJIAN_TOKEN_FILE`），`/healthz` 免验。
- 接口：`/v1/agent/permissions`、`/permissions/request`、`/permissions/open`、`/notify`、`/screen/windows`、`/input/{key,type,mouse}`。输入类接口在未授权辅助功能时返回 403。
- 菜单：打开隙间（探测 Core discovery 的 `/healthz`）、辅助功能与屏幕录制状态、通知设置、版本、退出。每 5 秒刷新一次。
- 构建签名：`agent/build-agent.sh` 输出 `dist/隙间 Agent.app`，用 ServBay 证书（指纹 `64C6…76D5`）签内层二进制与外层 bundle，`valid on disk` + `satisfies its Designated Requirement`。
- LaunchAgent 模板 `scripts/launchd/com.skyc8266.xijian.agent.plist`，装 .app 时替换路径。

**踩到的坑**：`DispatchSource.makeSignalSource` 在本机（macOS 27.3）创建即 SIGSEGV，崩溃点在 `swift_isUniquelyReferenced`，且发生在 discovery 写盘之后、进入 runloop 之前。改用 C 级 `signal(SIGTERM/SIGINT)` 回调删除 discovery 并退出，问题消失。另外 `NWListener` 想只绑回环时不能同时传 `on:` 与 `requiredLocalEndpoint`，只传后者即可；传 `on:` 会绑到通配地址，局域网可连。

**验证**：`swift test` 7 条（请求解析、查询参数、Content-Length、增量接收、坏请求、响应头）全过；无头模式实测 healthz、401、权限、窗口列表、输入 403/成功分支、discovery 写入与退出清理；`.app` 运行后 `bundle` 字段为 `com.skyc8266.xijian.agent`。通知接口在裸二进制下返回 503（需要 bundle），以 .app 运行才能发系统通知，这一条尚未实发验证（会在用户桌面弹通知，留给他自己点）。

### 实时事件与通知（第三阶段）

- WebSocket 票据：浏览器不能给 WS 请求加 Authorization 头，新增 `POST /v1/xijian/ws-ticket` 换一张 60 秒、一次性的票，放进子协议 `bearer-<ticket>`。`ws_routes` 同时接受主 token 与票据，首帧 `auth` 信封也认票据。
- Core → Agent：新增 `agent_client.py`，按 `tmp/xijian_agent.json` 找端口、先看 PID 是否活着，再用同一个 Bearer 调 `/v1/agent/notify`。Agent 不在时安静失败。
- 通知挂在 `publish_event`：所有 `character.initiated_action` 的创建路径都经过这里，放这一处不会漏也不会重复；路由层不再单独发。
- WebUI 新增 `realtime.js`：拿票据、连 WS、断线指数退避重连（每次换新票）；收到 `character.initiated_action` 刷新角标、弹提示，事件里的角色还不在列表时先补一次角色列表再显示名字（否则只能显示「角色」）。

**验证**：新增 `core/tests/test_realtime_agent.py` 9 条（票据一次性、票据接口鉴权、假 Agent 收到带 Bearer 的通知、Agent 不在返回 false、通知路由校验、publish_event 触发通知）。真链路（Core 18984 + Agent 18597 + 无头浏览器）：WS 认证成功，创建主动动作后角标 1→2、提示显示「林晚：…」，Agent 日志出现 `notify: 隙间 | 晚上海边风大，记得穿外套。`，控制台无报错。

### 安装器（第四阶段）

- `installer/` 是一个 SwiftPM 包，产出两个可执行：`XiJianInstaller`（安装器本体，带图形界面与命令行两种模式）与 `XiJianLauncher`（`隙间.app`，读 discovery 后用默认浏览器打开 WebUI）。
- 安装器把 Core 冻结产物、Agent、快捷入口打进 `Contents/Resources/Payload`，一次装到 `~/Library/Application Support/XiJian/Core`、`~/Applications`、`/usr/local/bin/xijian` 与两个 LaunchAgent plist。
- 覆盖更新只替换程序文件（`xijian-api`、`_internal`、`webui`），旧文件移到 `Core/.backups/<时间戳>/`；`config.toml`、`models`、`files`、`xijian.db` 等用户数据原地保留。写入失败自动从备份回滚，安装失败重试一次。
- 签名在构建期完成：`build-installer.sh` 逐个签 Core 里的 Mach-O（`Python.framework` 内的二进制也签）、Agent、快捷入口与安装器本体，全部使用同一张自签证书。
- 卸载只删程序、plist、shim 与两个 .app，数据留着，报告里给出数据路径。

**签名的一个坑**：给 Core 主程序开 hardened runtime 后，PyInstaller 自带的 `Python.framework` 会因 Team ID 与主程序不同被库校验拒绝加载（`mapping process and mapped file (non-platform) have different Team IDs`）。Core 里的二进制一律普通签名，不开 `--options runtime`；`.app` 仍然开。

**验证**：`swift test` 6 条（布局、数据保留、重装备份、卸载保数据、回滚、plist 转义）全过；安装器命令行在临时 root 跑完整流程（安装 → 布局 → 数据 → shim 跑 `version` → 签名随复制保留 → 状态 JSON → 重装备份 → 卸载保数据）全过；本机真实安装后 `healthz=200`、`隙间.app --print` 输出 `http://127.0.0.1:18500/`、Core/Agent/Launcher 签名校验通过。图形界面与 launchd 的实际拉起未在本机验证（网关不允许 bootstrap，窗口也没开）。

### 设置页：AI 后端与模型（第五阶段）

- 设置页不再是只读占位：新增「AI 后端」与「模型」两组，可添加、编辑、删除。后端支持 OpenAI / OpenAI 兼容两种类型、Base URL、API Key（写钥匙串，界面留空表示不修改）、设为默认；模型挂在后端下，添加后立刻出现在对话的模型下拉里。
- 两套模型列表不是一回事：`/v1/models` 是给对话用的 OpenAI 风格清单（`id` 即传给服务商的模型名，动态模型以显示名出现），`/v1/xijian/models` 是管理用的记录（`aimdl_` 开头，带 name / filename / backend_id）。设置页读写后者，对话下拉读前者。
- 顺手修了一个真 bug：`stubs/chat.py` 的 `_resolve_dynamic_remote` 原来只按显示名匹配，并把显示名当 `model_name` 发给服务商，OpenAI 兼容后端会 404。现在 name / id / filename 三个键都认，发给服务商的是 `filename`（例如 `qwen2.5:7b`）。

**验证**：新增 `core/tests/test_dynamic_model_resolution.py` 3 条（按显示名解析时 `model_name` 是 filename、按 filename 也能解析、未知模型返回 None）。设置页用 Playwright 跑完整流程：添加后端 → 添加模型 → 对话下拉出现新模型 → 编辑后端 → 删除模型 → 删除后端，控制台零报错。

### 桌面宠物与壁纸（第六阶段）

- 真正动手的代码放在 Agent（AppKit 只能在原生进程里跑），Core 只做状态与转发：
  - `POST /v1/agent/pet` 显示桌宠（无边框、不抢焦点、置顶、可拖动，点一下打开 WebUI），`DELETE` 收起，`GET` 查状态。
  - `POST /v1/agent/wallpaper` 换壁纸并记住原图，`DELETE` 还原，`GET` 读当前路径。
  - Agent `--headless` 时不建窗口，宠物接口返回 `{"shown": false, "reason": "headless"}`，壁纸接口照常工作。
- Core 的 `activate` / `deactivate` 不再只改数据库标记：宠物激活会带上角色显示名、人设第一行和 WebUI 地址调 Agent；壁纸激活要求 `env_settings.image_path` 指向真实文件（缺路径 400 `missing_image_path`，文件不存在 400 `image_not_found`），再交给 Agent 换。Agent 不在时接口仍 200，但 `desktop` 字段如实写 `shown/set: false, reason: agent_unavailable`。
- WebUI 新增「桌面」页：桌宠列表（显示 / 收起 / 删除、添加时选角色）、壁纸列表（应用 / 还原 / 删除、添加时填图片路径）。Agent 在无界面模式时提示「桌宠不会显示」，不假装成功。

**验证**：Core 新增 `test_desktop_agent_bridge.py` 7 条（激活带上角色名与地址、收起调 hide、Agent 不在如实报告、缺图片路径 400、文件不存在 400、激活把路径交给 Agent、还原调 clear）。Agent 新增 `PetSpecTests` 3 条，合计 10 条全过。headless Agent 实测：`/v1/agent/pet` 返回 headless、`/v1/agent/wallpaper` 读到当前壁纸路径、非法路径 400、未授权 401。桌面页 Playwright 跑通：添加桌宠 → 显示（提示无界面模式）→ 收起 → 添加壁纸 → 应用不存在图片得到 400。

**没验的**：真实窗口长什么样、壁纸真的换上去（都会在你屏幕上产生可见变化，留给你点一下看）。

### 发布 v2.0.0（Prerelease）

- `Config/Config.json` 的 `Version.CoreApi` 改为 `v2.0.0`，跑 `core/scripts/sync-versions.py` 同步 pyproject / `__init__` / `_version.py`；`api_version` 仍是协议版本 `1.1.0`，不跟着动。
- `release-notes.md` 顶部新增 v2.0.0 段落，release body 只取这一段。
- tag `v2.0.0`（此前 Core 用 `Core@vX`，v2 是整包发布，改用不带前缀的 tag），资产 `XiJian-2.0.0-installer.zip`（29 MB，含签名后的安装器）。
- `xijian version` 改打构建版本；安装器 status 读 payload 的 `VERSION` 文件，避免运行 payload 二进制时写日志破坏签名封条。

### 消息 Markdown 渲染（v2.0.1）

- 原来的渲染器只处理粗体、行内代码和围栏代码，标题、列表、表格、引用、链接全部原样显示。现在拆到 `webui/assets/markdown.js`：标题（h1–h4）、有序/无序列表、引用、表格、分隔线、链接、斜体、删除线、围栏代码都渲染；先转义再拼标签，链接只放行 http/https/mailto。
- 回归测试 `webui/tests/markdown.test.mjs`，跑法 `node --test webui/tests`，7 条全过；另用 Playwright 把「DeepSeek 自我介绍」那段原文塞进对话，断言 3 个 h2、7 个 li、表格、引用、链接、代码块、分隔线都在，正文里没有残留的 `## `。
- v2.0.0 已发布后才发现这个问题，按规矩开 v2.0.1 新 tag 重新发，没有复用旧 tag。

### 安装器与 WebUI 设置补全（v2.0.2）

- 安装器窗口加了主菜单，「隙间安装器 → 退出」支持 ⌘Q，另外补了编辑菜单让输入框的 ⌘C/⌘V 正常。
- 安装过程改成可观察：`InstallerCore.Installer` 增加 `progress` 回调，窗口显示确定进度条与「步骤 · 百分比」；每一步都写日志；复制改用 `ditto`，比 FileManager 逐个复制快；等 Core 启动时每秒打一行，超时从 30 秒降到 20 秒。
- Agent 的位置从 `~/Applications/隙间 Agent.app` 挪到 `Core/Agent.app`，launchd plist 跟着改；安装时自动删掉旧位置的 Agent。备份清单多算一个 `Agent.app`，回滚时一起还原。
- 新增 `GET/PATCH /v1/xijian/config`：只开放白名单键（端口、默认生成长度与上下文、GGUF 线程/层数、功能开关、快照压缩、过载监控）。类型与范围都在服务端校验；值没变不写文件；真要写时先留一份 `config.toml.bak`（重写会丢掉 TOML 注释），用临时文件 + `os.replace` 落盘。
- 设置页新增「Core 配置」一组，字段与提示由接口返回；带「修改后需要重启 Core」的项单独标注。帮助入口在设置页底部。
- 新增 `webui/help.html`：启动方式、每个页面的操作、命令行、数据与日志位置、常见问题（Core 没运行、端口占用、模型 404、Agent 权限、安装失败、回滚、缓存）。路由 `/help.html` 与会话无关，直接可看。

**验证**：Core 新增 `test_xijian_config.py` 9 条（读取、写回保留 models、类型/范围校验、同值不写、备份文件、空补丁、未知字段）；`test_webui.py` 增加 help 页 200。安装器 Swift 测试 7 条（含 Agent 必须落在 Core 内、旧位置被清掉、plist 指向新路径）。Playwright 实跑设置页：读到端口 18500、改最大生成长度保存成功、接口回读到 2048、帮助页从按钮打开且包含「常见问题」，控制台零报错。Core 全量 2456 passed。

### Core 配置补全（v2.0.3）

- 字段清单从路由里搬到 `core/xijian_api/config_schema.py`：9 组 50 项，每项带类型、范围、默认值、是否需重启、一句说明。路由与 WebUI 都从这份清单生成，以后加配置项只改一处。
- 新增类型：`path`、`string_list`（逗号或换行分隔）、`json`（对象）、`nullable_int`、`secret`、`readonly`。`secret` 在 GET 里只返回空串加 `has_value`，界面拿不到明文，提交空串表示保持原值。
- `PATCH /v1/xijian/config` 额外接受 `reset: [key]`，把指定项写回默认值；`POST /reset-all` 把全部可编辑项写回默认值（保留 `[[models]]`）；`POST /restore-backup` 用 `config.toml.bak` 覆盖，覆盖前把当前文件存成 `config.toml.before-restore`。
- TOML 没有 null：`nullable_int` 的默认值是不写这个键，`reset` 时用 `_unset` 删除，避免 `tomli_w` 因 `None` 抛 `TypeError`。
- 设置页重写「Core 配置」：分组折叠、搜索框、每项名称/键名/说明/默认值、「需重启」标记、单项「恢复默认」、底部「保存改动」只提交有变化的项，另有「全部恢复默认」「从备份恢复」，两个整体操作都有确认框。
- `core/tests/test_config_schema.py` 5 条守住结构：每个键只属于一组、server/auth/storage 的默认值与 dataclass 一致、后端默认值与出厂 config.toml 一致、字段类型合法。
- `test_xijian_config.py` 增加 8 条：分组与字段数量、secret 遮蔽与留空保持、单项恢复、全部恢复（models 保留）、从备份恢复、无备份 404、字符串列表解析。

**验证**：Core 全量 2468 passed。Playwright 实跑：9 组、49 个可编辑控件，搜索 gguf 命中 1 组 3 项，改 GGUF 线程保存后回读 4，单项恢复回 0，布尔项改开再恢复回 false，从备份恢复端口回 18500，全部恢复把 tier 从 high 改回 medium、端口回 18500，只读项显示协议版本，控制台零报错。

**没验的**：没有在真机上点 GUI 安装器的窗口；恢复后需要手动 `xijian restart` 的完整链路只验了提示文案与接口返回值。

### 滚动、版本号与安装器步骤条（v2.0.4）

- WebUI 不能滚动的根因是 flex 子项的 `min-height: auto`：`.view` 被内容撑高，`.page-body` 的 `overflow-y: auto` 没有可滚动的高度。修法是给 `.app`、`.main`、`.view`、`.page-body` 都补 `min-height: 0`，`.view` 与 `.main` 明确 `height: 100%`，`.page-body` 加 `overscroll-behavior: contain`。
- Agent 版本号原来在 `MenuBar.swift` 与 `AgentService.swift` 写死 `2.0.0-alpha.1`，Info.plist 也写死 2.0.0，构建脚本从不改它。现在两处都读 `Bundle.main` 的 `CFBundleShortVersionString`；`agent/build-agent.sh` 从 `Config/Config.json` 的 `Version.CoreApi` 取值，用 PlistBuddy 写进组装后的 Info.plist。`build-installer.sh` 改成每次都重建 Agent，不再只在 dist 缺失时构建。
- 设置页的「Core 版本」读 `/v1/xijian/web/ping` 的 `version`，而它返回的是协议版本 `API_VERSION`（1.1.0）。现在 ping 返回 `version = CORE_VERSION_NORMALIZED`、`api_version = API_VERSION`，界面显示 2.0.4。
- 安装器新增 `InstallStage` 枚举（9 步，带 title / shortTitle / startFraction），`progress` 回调从 `(Double, String)` 改为 `(Double, InstallStage)`。GUI 用自绘的 `StepBarView` 画节点、填色、当前步骤光环和短标签，窗口 760×600 且可缩放，日志区占满剩余高度。
- 新增 installer 测试 `testInstallStagesAreOrderedAndComplete`：9 步、首尾正确、进度严格递增、编号从 1 到总数。

**验证**：WebUI Playwright（端口 18991）设置页 `scrollHeight 6438 / clientHeight 708`，滚到底后最后一项 bottom 706 在视口内；角色页注入 3000px 高内容后能滚到 2412；七个页面 `.page-body` 都是 `overflow-y: auto` 且视图高度等于窗口；设置页版本显示 `v2.0.4`；控制台零报错。Agent `swift test` 10 passed，构建产物 Info.plist 为 2.0.4。Installler `swift test` 8 passed。Core 全量 2468 passed。

**没验的**：安装器窗口的步骤条与日志区外观没有开窗口目视检查，只验证了编译、步骤数据与构建出的 .app 签名。

### 安装进度细化（v2.0.5）

- `copyProgramFiles()` 按 `programNames` 逐个更新进度（0.20→0.62 区间）并写日志「复制 <名字>」；`copyApps()` 按目标更新 0.62→0.72 区间。
- `waitForCore()` 每秒把 0.84→0.99 的进度按已等待时间推进，日志仍是每秒一条。

### v2 架构功能补齐（v2.0.6）

补的是用户点名要的东西，原文见 `~/.hermes/plans/2026-12-12-xijian-webui-parity/`（顾问出的 plan 与 guide）。

- 重启 Core：`POST /v1/xijian/core/restart`。只在 launchd 托管时可用（`XPC_SERVICE_NAME` 判断），开发态回 409 并说明回终端重启；先回 202，再由后台线程延迟执行固定的 `launchctl kickstart -k gui/<uid>/com.skyc8266.xijian.core`，argv 固定、不接受客户端参数。Core 重启会让进程内 session 失效，前端要重新 GET `/` 拿新 cookie 再轮询 ping。
- 预置提供商：`core/xijian_api/backend_presets.py` 是唯一事实源，从旧 app 的 `ProviderPresets.swift` 逐条搬过来（58 条），带分组与必需请求头（OpenCode 的 `x-opencode-session`）；`GET /v1/xijian/backend-presets` 只读返回。表单新增「提供商」下拉，选中自动填名称与 Base URL。
- 语言切换：`webui/assets/i18n.js` 以中文原文为键，渲染后扫描 DOM 翻译（跳过聊天内容、角色卡等用户数据），语言存 `localStorage` 的 `xijian.web.language`。英文译文在 `webui/assets/locale.en.js`。
- 新人引导：完成标志存 Core 的 `app_settings.onboarding_completed`（`GET/PATCH /v1/xijian/settings`），换浏览器也记得；`?onboarding=1` 强制重开。密钥只留在表单里，测试连接走已有的 `POST /v1/xijian/provider/models`。
- 设置二级导航：一级七个分类，Core 参数内再分九组；切换分组时未保存的改动存在 `state.coreDrafts`，保存时只提交与当前值不同的项。
- 图标：`core/scripts/make_web_icons.py` 用同一份 SVG 生成 32/180/192/512 PNG 与 favicon.ico；Core 新增 `/favicon.ico`、`/apple-touch-icon.png` 路由，manifest 列出 192 与 512。
- 使用文档：`webui/help.html` 扩成带左侧目录的手册，目录随滚动高亮，中英两个版本。

**验证**：Core 新增 `test_xijian_core_ops.py` 8 条（预置目录、OpenCode 请求头、重启 409/403/202/失败回读、info 接口）；WebUI Playwright 实跑：首次打开出现引导、预置 59 项、自动填 Base URL、跳过后再刷不弹、设置七个分类、Core 九组切换只显示当前组、后端表单 59 个提供商、重启按钮在开发态给出正确提示、图标与 manifest 全部 200、帮助目录 13 条且无悬空锚点。

**没验的**：英文译文表由子代理生成，我只做了结构与键数检查，没有逐条核对措辞；安装器窗口与 Agent 图标这次没动。

## 2026-12-12 · v2 四子系统落地：角色、记忆、世界模拟、WebUI 与 3D 舞台

### 落地范围

- 角色：主记录补齐世界与外观字段（`description` / `language_style` / `assigned_world` 等），创建与更新走同一张白名单；`assigned_world` 指向不存在的世界回 400 `world_not_found`；世界重置时联动角色（设计 §5.3、§5.9）。
- 形象域与声音域：模型、动作、表情、声音资源补字段与校验，集合与单条路由齐全，另有 `POST /v1/xijian/characters/<id>/motions/select` 选择当前动作（设计 §5.5、§5.6）。
- 对话风格参考：风格档案 CRUD、review 门禁（已 review 样例不足时拒绝启用）与三档 few-shot 注入；注入档位按剩余上下文预算挑（设计 §5.4）。
- 记忆：软删除生效，读取路径统一过滤 `deleted_at`，保留 7 天可恢复后由清理作业移除；`visibility` 三档（`private` / `shared` / `user`）落在记录字段上，召回默认过滤 `private`（设计 §3.4）。
- 记忆索引与引用：进程内向量索引只做粗召回，命中条目仍走原打分公式；本轮实际引用的记忆写进 `memory_citations`（设计 §3.5、§3.6）。
- 记忆写入：`XIJIAN_MEMORY_WRITER` 默认开，`enqueue()` 返回 `job_id` 不阻塞调用方；队列上限 1000、同键去重、队列满丢重要性最低的作业；整合检查按角色间隔（默认 86400 秒）。工具、召回、普通三条对话管线共用同一份上下文预算切分（设计 §3.7、§3.8、§3.9）。
- 会话上云：会话记录由 Core 持久化，WebUI 从纯前端状态迁到服务端会话（设计 §2.5）。
- 世界：世界时钟按世界的 `time_scale` 推进 `time_of_day`，环境模拟器按世界分钟漂移天气与季节，两者共用环境记录的读改写锁（设计 §4.4）。
- NPC 思考器：每世界每轮最多 3 个 NPC，串行调模型，单次 8 秒硬超时；模型报错、超时、非 JSON 一律降级为确定性静态动作（设计 §4.5）。
- 事件：触发的事件按主角色写一条 `visibility="user"` 记忆，事件链与场景生成排队（设计 §4.6）。
- 导演：输入扩展为世界描述、季节与天数、通胀与流动性、最近已触发事件、POI 与 NPC persona 摘要；决策落 `world_audit_log`（action=`director`）（设计 §4.7）。
- 经济：全局 tick 按滚动十分钟交易窗口更新每个世界的通胀与流动性，季节价格因子参与定价（设计 §4.9）。
- WebUI：前端拆成 `assets/core` 与 `assets/views`，角色详情六标签、世界详情五标签、记忆管理页；仍是静态文件由 Core 托管（设计 §2.6、§2.7）。
- 3D 舞台：three.js 与 three-vrm 以 vendor module 形式引入，VRM 加载、表情映射、动作库与预览、口型（AnalyserNode 驱动五个元音权重）（设计 §2.4）。

### 关键决定与理由

- `visibility` 用字段，不建新桶：记忆条目本来就按 `character_id` 分桶，可见性是同一条记录上的属性；单独建桶会让召回、软删除、整合三条路径都要跨桶合并，且旧数据没有迁移收益。缺字段的旧记录按 `shared` 处理。
- NPC 思考串行、每世界每 tick 最多 3 个：模型后端是单实例，并发调用互相挤占，还会把 tick 线程拖长。3 个上限让一轮思考压在一次 tick 内完成；`high_active` 每次都参与，`low_active` 每次一半、两轮覆盖全员，`npc_thinker` 内部另有一个 1 线程池只为包住 8 秒超时，不产生并发模型调用。
- 向量索引只做粗召回、排序仍走原公式：索引可能缺失、损坏或重建中，`search()` 返回 `None` 时调用方直接走旧路径；精排保留原有打分（关键词、重要度、衰减），换索引不改变排序语义，也不影响没有向量的条目。
- 记忆写入异步化，测试默认同步：`XIJIAN_MEMORY_WRITER` 默认开，`core/tests/conftest.py` 在测试期间置 0，`enqueue()` 直接同步落盘。断言不用等 daemon 线程，也不会在用例之间留下跨轮次的队列状态。
- WebUI 保持无构建步骤，three.js 走 vendor：Core 直接托管静态文件，没有 npm、打包或 source map 一环；three.js / three-vrm / GLTFLoader 以 module 文件放 `webui/assets/vendor`，版本记在 `webui/assets/vendor/VERSIONS.md`。改前端不需要装工具链，跑 `node --test webui/tests` 即可。

### 已知未验证与边界

- 真实 `.vrma` 骨骼驱动没有验证：仓库里没有带骨骼的 `.vrma` 素材，舞台只跑了程序化动作与动作库预览，`loadClip()` 的 VRMA 分支没有被真实文件走过。
- 真实 TTS 口型没有验证：`lip-sync.js` 的纯函数（RMS、频谱重心、元音权重）在 node 里有测试，`AnalyserNode` 接真实语音那一段只在浏览器里跑，没有对着真实 TTS 输出逐帧核对。
- WS 环境实时推送未做端到端验证：后端在环境值变化时广播 `world.environment.changed`，前端舞台有对应处理与 1 秒过渡，但真实浏览器 + 定时器 + WebSocket 的整条链路没有逐帧核对。
- 窄屏点击没有逐项验证：WebUI 测试是 node 层（无真实 DOM），布局与指针交互不在覆盖范围。
- `hnswlib` 未安装时走 numpy 暴力回退，numpy 也缺时是纯 Python；缺 hnswlib 时性能用例跳过，这两条回退路径的耗时没有基线数字。

## 2026-12-13 · 安装器日志与进度修复，世界时钟、主动消息与通话补缺

### 症状与根因

- 安装器在第 9 步约 90% 跳回第 1 步：首次 `waitForCore` 只等 20 秒，Core 首启（数据迁移、61 MB 程序释放）超过 20 秒被判定失败，`installWithRetry` 又从头跑完整 `install()`，进度条跟着回到第 1 步。第二次因为缓存已热、启动变快才通过。
- 安装器界面没有日志：`NSTextView` 作为 `NSScrollView.documentView` 时 frame 为零，文本写进去了但不可见；旧实现也没有把日志落盘。
- 世界时间不动：`world_clock` 的推进公式是 `elapsed / 60 / time_scale`，默认 60 时现实 60 秒才走世界 1 分钟；时钟 tick 间隔又是 60 秒，几分钟内面板看不出变化。
- 主动消息固定一句：`scan_for_actions` 直接写死 payload，没有调用模型。
- 一个角色可以有多个会话：服务端 `sessions.create` 不去重，前端「新对话」每次新建。
- 通话没有界面，且聊天管线在没有可用模型时会把 `[recall:no-hits]` 内部文案当成回复。

### 改动

- 安装器：Core 启动等待改为 90 秒；`installWithRetry` 只对 `verificationFailed` 重试，且只重新 `launchctl bootstrap` + 等待，不再复制文件、不再走前面的步骤。`Launchd.bootstrap` 在 bootout 后等 0.4 秒，失败再重试一次。进度回调在 GUI 里取 `max(当前, 上次)`，重试时显示「正在重试」，日志逐条写出源路径与目标路径。日志同时写 `~/Library/Logs/XiJian/installer.log`，窗口启动时回显上次日志。
- 世界：`world_clock` 改为 `elapsed * time_scale / 60`，默认 tick 间隔 5 秒；世界概览每 5 秒自动刷新，增加速度选择与 AI 导演概览卡。
- 主动消息：`character_initiated_actions` 组装人设、说话风格、最近五条记忆、世界时间/季节/天气，走 `chat_stub.complete`，12 秒超时，失败才退回上下文模板；每轮最多生成 3 条。
- 会话：`sessions.find_by_character` + 路由 200 复用；前端「新对话」切到已有会话。
- 附件：`/v1/files` 返回 `content_type`，PDF 用 pypdf 抽前 20 页文本；前端 composer 支持多文件上传、附件条、消息缩略图，图片以 OAI `image_url` 片段发给模型。
- 通话：新增 `webui/assets/views/call.js` 与 `stage/call-stage.js`；没有 VRM 模型时用程序化贴图的卧室，有模型时加载进房间；支持本地摄像头小窗、MediaRecorder 录音、文字兜底、字幕、计时和挂断。事件读取按 `event.payload` 解包。

### 验证

- 安装器 `swift test` 11 passed；临时 root 上跑 `XiJianInstaller install --no-launchctl`，日志输出每个源/目标路径，status 返回 installed=true。
- Core 全量 pytest 2798 passed / 2 skipped（第一次全量有 3 个失败：两个通话测试仍断言旧的调试文案，已改成注入确定的聊天回复；WS 首帧用例在整轮高负载下偶发收不到 2 秒内的首帧，已把服务端等待放宽到 5 秒，并补了未认证连接不接收广播的用例）。
- WebUI `node --test` 171 passed / 1 skipped。
- 隔离 Core 端口 18681 实测：世界时间在 `time_scale=60` 下每 5 秒推进 5 个世界分钟（730 → 735）；通话页打开后 canvas 1440×900、状态「已接通」、文字消息发送、无模型时回复降级为「我这边还没有接上对话模型，先在设置里配置一个后端吧。」，事件里没有内部召回调试文案，挂断后 overlay 关闭，无 pageerror。截图确认 3D 卧室有木地板、床、窗、台灯、书桌和地毯。

### 未验证

- 安装器 GUI 的日志区没有在真实窗口里截图核对；AppKit 的文本视图已补 frame，但窗口布局仍需星实际打开安装器确认。
- 真实模型下的主动消息、真实 PDF/图片的多模态请求、真实麦克风 STT/TTS 没有跑通；当前验证的是无模型时的降级路径。
- 安装器首次启动超过 90 秒的极端情况仍未覆盖。

## 2026-12-14 · 通话 3D 卧室细化，Hermes 插件化方案

### 改动

- `webui/assets/stage/call-stage.js`：新增程序化环境贴图（`PMREMGenerator`）与墙面/布料颗粒 bump；补踢脚线、顶角线、左墙门与门套、窗台、窗帘杆、床尾毯、被面褶皱、吊灯、床头柜台灯底座；书桌加台灯、笔记本、笔、杯子，椅子补五星脚与滚轮；绿植改叶片网格并补土面；家具下加软接触阴影，补光与雾化浮尘收束到窗口附近。浮尘、灯罩亮度、笔电屏幕亮度和月光光晕都调低。
- 修了绿植的坐标 bug：`plant.add(mesh).position.set(0, 0.21, 0)` 里 `Object3D.add()` 返回父级，原本改的是 `plant` 的坐标，花盆单体留在原点，结果是房间正中出现一个空盆、绿植悬空。现在 `plant.position` 与 `plantPot.position` 分开设置。
- 删掉窗口半透明光柱与玻璃叠层：在真实相机下分别呈现为大块半透明矩形和灰色斜片，影响窗景与地毯。
- 无模型时隐藏站台光环，默认画面就是卧室。
- 新增 `webui/tests/call-stage-scene.test.mjs`：静态断言环境贴图、接触阴影、绿植坐标写法、已删除的半透明面片、桌面细节标记。
- 新增 `docs/hermes-plugin-migration.md`：插件化结论、五个系统的落位、目标结构、分期、风险。
- 插件化调研结论：桌面插件走 `$HERMES_HOME/desktop-plugins/<id>/plugin.js` 与 `SandboxedFrame`；`SandboxedFrame` 是 opaque origin，没有 `allow-same-origin`；记忆 Provider 是 `$HERMES_HOME/plugins/<name>/` 的 `MemoryProvider`，同一时间只能启用一个外部 Provider；`hermes_cli/memory_provider_migration.py` 只处理内置 Provider 转同名目录插件，不提供通用记忆导出导入；人设用 `profiles.create` 的 `soul` 字段，未查到运行时激活 profile 的 gateway RPC；DevKit 仍可从 `DevKitApi` 映射成 HTTP 桥。

### 验证

- `node --test webui/tests/` 176 passed / 1 skipped（新增 5 条）；`node --check webui/assets/stage/call-stage.js` 通过。
- 本机隔离 Core（18682，源文件模式）用 headless Chromium 打开通话页，页面无 pageerror；隐藏 UI 后截取 canvas 用视觉检查确认：没有空站台、没有漂浮花盆、没有大块半透明面片，床、书桌、椅子、绿植、门、踢脚线与地毯位置正常。

### 未验证

- 真实 VRM 模型加载进新房间后的遮挡与相机距离没有验证。
- 未在 8GB 机器上量帧率；新增了环境贴图、接触阴影与粒子，实际 GPU 开销需真机确认。
- 插件形态只写了设计方案，没有创建 `~/.hermes/desktop-plugins/xijian/` 或 `~/.hermes/plugins/xijian/`，也没有在 Hermes 里加载测试。

## 2026-12-18 · 混合架构第 1 批：世界影响 MCP 工具、隙间记忆 Provider、DevKit Hermes profile

### 改动

- 世界模拟（Core 保留，不交给插件）：
  - `world_clock.advance_world(world_id, minutes)` 新增按显式世界分钟推进逻辑时钟的能力，支持过夜、赶路、时间跳跃与闪回，跨午夜滚动日期并重算季节，变化照常广播 `world.environment.changed`。
  - `world_audit` 新增 `character` / `agent` actor 与 `event_fire` action，角色发起的改动能按角色 ID 归因。
  - MCP 工具从 12 个世界增补到 17 个：新增 `world_patch_environment`、`world_advance_time`、`world_adjust_economy`、`world_emit_event`、`world_move_character`；`world_move_character` 把位置写入世界的 `character_locations` 并记入审计日志。
- 记忆 Provider：`integrations/hermes/memory/xijian/` 实现 `XijianMemoryProvider`，通过 Core 的 `/v1/xijian/memory/*` 读写同一份角色记忆（不另建一份存储）；提供 `xijian_memory_search` / `xijian_memory_add` 两个工具、每轮 `prefetch` 召回与 `sync_turn` 回合写入；token 从 profile `.env` 或配置读取，4 秒超时，失败不阻塞对话。
- DevKit：新增 `devkit/hermes_integration.py` 与 `DevKitApi` 的 `hermes_status` / `hermes_preview_soul` / `hermes_create_profile` / `hermes_install_plugin`；角色页新增「Hermes Agent 交付」卡片，可预览 SOUL、创建 profile、查看 profile 状态。创建 profile 时写 `SOUL.md`、复制根 config.yaml、写 `memory.provider: xijian`、`plugins.enabled` 含 `xijian`、`mcp_servers.xijian`（`Authorization: Bearer ${XIJIAN_CORE_TOKEN}`）、把 token 写进 profile `.env`（0600）并装入记忆插件。
- `devkit/requirements.txt` 加 `PyYAML`，`devkit/xijian-devkit.spec` 把记忆插件目录打进包中。

### 验证

- Core：`tests/test_world_influence_mcp.py` 9 passed；全量 2807 passed / 2 skipped。
- DevKit：`tests/test_hermes_integration.py` 4 passed（覆盖 SOUL、配置合并、token 不落 config、插件复制、非隙间 profile 不覆盖）；全量 211 passed。
- WebUI：`node --test webui/tests/` 176 passed / 1 skipped；`node --check` 通过。
- Docker Hermes v0.21.6（`nousresearch/hermes-agent:latest`，独立临时容器 `/tmp/xyhome`，不碰本机 `~/.hermes`）：
  - 用 DevKit 生成的 profile 执行 `hermes -p <profile> memory status`，显示 `Provider: xijian`、`Plugin: installed ✓`、`Status: available ✓`；`xijian` 在 Installed plugins 里标为 active。
  - `hermes -p <profile> mcp test xijian` 连接 `http://host.docker.internal:18684/v1/mcp` 成功，发现 96 个工具（含 `mcp__xijian__world_patch_environment` 等新工具）。
  - 用一个本地假 OpenAI 服务（返回 `tool_call` 调用 `mcp__xijian__world_patch_environment`）跑真实 `hermes chat --oneshot`：Hermes 通过 `tool_call` 桥调用 MCP，Core 里世界天气从 `clear` 变为 `rain`，`env_meta` 写入测试标记；同一轮的 `[memory-context]` 里带回了先前写入的角色记忆。
  - 直接加载 provider 在容器内调用 `xijian_memory_add` / `xijian_memory_search` / `prefetch` / `sync_turn`：写入、检索、召回文本与 `source=dialogue` 回合记录都落到 Core。
  - 记忆 Provider 的插件清单 `kind` 最初写成 `memory`，Hermes 报 `unknown kind 'memory'`（有效值含 `standalone`），已改为 `standalone`。

### 没做 / 未验证

- 没有在真实 Hermes 桌面应用里加载桌面插件页；已用与 SDK 同名的假 SDK + Playwright 验证页面（路由、侧栏、舞台、世界操作、消息事件、字幕），并用 Docker Hermes 的 FastAPI TestClient 验证 `plugin_api.py` 的全部路由。
- 没有做其他记忆 Provider 的迁移适配器（本轮只做 Provider 注册与读写）。
- Hermes 的 `tool_search` 默认把 MCP 工具收进延迟工具集，模型直接点 `mcp__xijian__*` 名称会报不存在，必须先 `tool_search` / `tool_describe` 再 `tool_call`；SOUL 已写明这条路径，但在真实模型上的发现率未量。
- Core 这边没有在打包后的安装器里重新跑世界模拟和 MCP 注册的实机链路；只在本机隔离 Core 与 Docker Hermes 上验证。

## 2026-12-18 · 桌面插件页面（混合架构第 2 批）

### 改动

- Core 舞台页与票据：`webui/stage.html` + `assets/plugin-stage.{js,css}` 是 `SandboxedFrame` 里运行的独立舞台页：hash 里的一次性 ticket → `POST /v1/xijian/plugin/stage-ticket/exchange` 换 3600 秒只读 token（仅 GET/HEAD，限 `/v1/xijian/characters`、`/v1/xijian/worlds`、`/v1/files/`、`/v1/xijian/web/ping`）；拉角色 / 世界 / 环境 / 模型、`mountCallScene()`、WS 订阅 `world.environment.changed`（与现有环境合并，不整份覆盖）与主动消息、父子 `postMessage` 推字幕。`auth.py` 增加票据与只读令牌池（64 张、60 秒一次性、`reset_stage_tokens_for_testing`）；`middleware.py` 对 `Origin: null` 的 `/v1/`、`/assets/`、`/stage` 放 `Access-Control-Allow-Origin: *`（允许 Authorization，不带 cookie）。
- 3D 环境联动：`call-stage.js` 新增 `setEnvironment(environment)`，按 `environmentProfile()` 的时段与天气缩放主光 / 环境光 / 补光 / 曝光和雾距，渲染循环按 0.08 插值；不重做几何，无模型时保留房间并隐藏空站台。
- Hermes 桌面插件：`integrations/hermes/memory/xijian/desktop/plugin.js` 注册 `/xijian` 全页、侧栏「隙间」入口和 ⌘K 命令；页面左侧 `SandboxedFrame` 嵌 Core `/stage`，右侧世界模拟（天气、触发事件、快进 1 小时、暂停 / 继续）、角色记忆（加载 + 检索）、人设 profile 绑定、对话输入（`prompt.submit`，订阅 `message.start/delta/complete` 推字幕与口型）。`dashboard/plugin_api.py`（`/api/plugins/xijian`）提供 `status` / `catalog` / `world` / `memories` / `memory-search` / `stage-ticket` / `world-action`，统一从 Core discovery 或环境变量取地址与 token。
- DevKit：创建 profile 时自动复制 `desktop/plugin.js` 到 `$HERMES_HOME/desktop-plugins/xijian/plugin.js`，状态接口返回 `desktop_plugin_installed` / `desktop_plugin_path`，角色页卡片多一行桌面插件状态。

### 验证

- Core：`tests/test_hermes_desktop_plugin.py` + `tests/test_plugin_stage.py` 11 passed；全量 2818 passed / 2 skipped（hnswlib 未安装）。
- DevKit：`tests/test_hermes_integration.py` 4 passed；全量 211 passed。WebUI：`node --test webui/tests/` 184 tests / 183 passed / 1 skipped（WebGL 用例）。
- 隔离 Core（18685，临时数据目录）+ 临时 fake Hermes SDK（React 18 + esbuild + 同路径 `/api/plugins/xijian` 代理）在 Playwright headless 里跑真实 `plugin.js`：`/xijian` 路由与侧栏注册成功；`SandboxedFrame` 载入 3D 房间；切换天气后舞台 `#stage-world` 从暴雨变雪；快进 1 小时生效；记忆检索命中「旧书店」；点发送记录 `prompt.submit`，派发 `message.delta` / `message.complete` 后舞台字幕显示「我在整理书架。」；1440×900 与 600×900 截图均无横向溢出，600 宽切单列。
- `plugin_api.py` 在 Docker Hermes 0.21.6 容器里用 FastAPI `TestClient` 打真实隔离 Core：`status` / `catalog` / `world` / `memories` / `memory-search` / `stage-ticket`、`set_weather`、`advance_time`、`emit_event` 全部 200 并读回变化，未知 action 返回 400。
- 真实 Hermes 桌面 Electron 应用内的加载没有验证：本机 `~/.hermes/hermes-agent` 没有 `node_modules` / Electron 依赖，Docker 镜像只有 CLI 与 gateway；页面契约按 `desktop-plugin-sdk.md` 对齐，需在桌面端实机确认。

### 没做 / 未验证

- 真实 Hermes 桌面 app 里的 `SandboxedFrame` 尺寸与插件页排版、真实模型下 `tool_search` → `tool_call` 的发现率。
- 页面不直接提供世界时间倍率与写记忆表单，保持只读 + 少量常用操作。
- 其他记忆 Provider 的迁移适配器、profile 运行时切换。

## 2026-12-22 · v2.1.2：旧 Core 舞台 404 与收件箱 mock 主动消息

### 症状与根因

- Hermes 插件页打开后提示「舞台启动失败 404 route not found: /v1/xijian/plugin/stage-ticket」。已安装的 Core 二进制是 v2.1.1，早于桌面插件舞台接口；源码里新增的 `/v1/xijian/plugin/stage-ticket` 与 `/stage` 只在 v2.1.2 的构建产物里。
- 收件箱积累 245 条待处理主动消息：225 条为 `[echo: …] Mock response from the mock chat backen…`，20 条为旧版固定占位「在吗？想和你聊聊。」。配置里的 chat 模型全部是 `backend = "mock"`，而主动消息生成用 `stub-model` 走默认后端链落到 mock；旧实现把模型输出直接写入 action，模型为空时还退回固定模板。

### 改动

- `character_initiated_actions`：模型返回 mock 后端标记、`[echo:` / `Mock response` / 测试后端文案或为空时跳过创建；`_default_complete` 在 Flask app context 内按配置选择非 mock 的 chat 模型，并检查 `xijian.backend == "mock"`；`scan_for_actions` 不再在模型失败时补固定模板（只有显式 `XIJIAN_INITIATED_LLM=0` 的测试/离线路径保留占位）。
- `app.py` 启动时调用 `purge_placeholder_actions()`，删除历史 mock 输出与旧版固定占位 action。
- `dashboard/plugin_api.py` 的 `/stage-ticket` 在 Core 返回 404 时改为提示「当前运行的隙间 Core 版本较旧，缺少舞台接口；请安装 XiJian v2.1.2 或更高版本并重启 Core」。
- 版本同步到 v2.1.2（`Config/Config.json` → `core`、`release-notes.md`），插件清单版本升到 0.1.1。

### 验证

- Core 全量 2821 passed / 2 skipped；DevKit 211 passed；WebUI 184 tests / 183 passed / 1 skipped。
- 复制现有 `xijian.db` 到临时数据目录后启动新 `create_app`：`store_character_initiated_actions` 从 245 条降到 0 条（日志 `purged 245 mock/placeholder initiated actions`）。
- 构建并签名 v2.1.2 安装器：`installer/dist/隙间安装器.app` 签名校验通过；打包后的 `xijian-api` 在隔离端口 18687 启动，`/healthz` 200、`/stage` 200、`POST /v1/xijian/plugin/stage-ticket` 返回 401（路由存在，无凭据被拒）。安装包 `/tmp/xy-release-2.1.2/XiJian-2.1.2-installer.zip`（21 MB，sha256 `1e1bf72986c18c262aaecf18f0413e9ec58f226ece69e3b2916ed3acc15348b1`）。
- 构建时 `.venv-rebuild` 指向已移除的 ServBay Python 3.13.18，改用 `/opt/homebrew/bin/python3.13` 加 `.venv-rebuild` 的 site-packages 跑 PyInstaller，其余签名与组装走原 `build-installer.sh`。

### 未验证

- 真实 Hermes 桌面应用里的插件页与安装器 GUI 更新流程未在本次会话点测；新 Core 安装后，收件箱清理会在首次启动时执行。
