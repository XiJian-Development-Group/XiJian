> 这是开发过程中**有意保留的口径笔记**：哪些做了、哪些没做、为什么、之后接谁做。
>
> 2026-07 ~ 2026-09 那段 Core / DevKit / 剧情系统（Galgame 引擎）时代的历史流水
> 已从本文件移出，整段留在 git 分支 `archive/plot-system-P0P4-2026-10-11`
> （tag `plot-system-snapshot-before-freeze`）里，要查当时的决策去那儿翻。
>
> 判断「现在是什么样」以 [功能清单.md](功能清单.md)、[Dev.md](Dev.md)、[macapp.md](macapp.md) 和代码为准。
>
> 历史上的 `Dev. Function List功能清单v2.md` 已由 `功能清单.md` 取代（2026-11-15 重写，内容全部改为当前 macapp 现状）。

---


## 2026-11-09 · macapp 编译修复：Swift 6.4 下 min/max 与 url 的 shadowing

**问题**：仓库 HEAD（e4f2f9e）在 Xcode 27 / Swift 6.4.2 下**编译不过**，不是警告而是 error：

```
ScrollZoomModifier.swift:24:42: error: use of 'min' refers to instance method rather than global function 'min' in module 'Swift'
ScrollZoomModifier.swift:26:42: error: use of 'max' refers to instance method rather than global function 'max' in module 'Swift'
```

**改动清单**：

- `macapp/Sources/Views/ScrollZoomModifier.swift`：`min(...)` / `max(...)` 改为 `Swift.min(...)` / `Swift.max(...)`。
  根因是这个 struct 自己声明了 `public let min: Double` / `public let max: Double`，在类型作用域内把 Swift 标准库的全局 `min`/`max` 遮住了。Swift 6.x 对「实例成员 vs 全局函数」的歧义直接报错，早期 Swift 只在特定条件下才提示。
- `macapp/Sources/Services/HermesInstaller.swift`：局部常量 `url` 改名为 `apiURL`。
  根因同类的命名遮蔽（`url` 与 `URLRequest(url:)` 参数语义混淆），提前消歧避免后续误读。
- `macapp/Tests/.gitkeep`：删除。
  `macapp/Tests/` 下已有 12 个真实 XCTest 文件，`.gitkeep` 是空占位，目录不可能为空，留着只会让人误以为「这里本来没测试」。

**验证**：

- `xcodebuild -scheme XiJianManager -destination 'platform=macOS' build` → `** BUILD SUCCEEDED **`
- `xcodebuild ... test` → `Executed 77 tests, with 0 failures`
- 反向验证：把两处改动还原回原样后重新编译，稳定复现上面两条 error —— 确认是这处改动修好的，不是别处顺带带过去的。

**没动的与原因**：

- **部署目标 / Swift 版本 / 工程配置**：`project.yml` 仍是 `swiftVersion 5.9` + `MACOSX_DEPLOYMENT_TARGET 26.0`，没升。
  这次是源码级歧义，不需要动语言模式；动 Swift 版本会连带改整套并发检查行为，风险与本次修复不成比例。
- **其余 `min`/`max` 同类命名**：只改了实际报错的 `ScrollZoomModifier` 一处。其他文件目前没有触发 Swift 的这条歧义诊断，不做无差别全局重命名 —— 那种改动噪音大、回归面广。
- **`macapp/XiJianManager.xcodeproj`**：在 `.gitignore` 里（`*.xcodeproj/`），靠 `xcodegen generate` 从 `project.yml` 重新生成，不入库。

---

## 2026-10-11 · 项目转型：隙间 → XiJian Manager（Hermes Agent 桌面管理器）

**方向决策**：隙间从「二次元聊天产品」转型为「Hermes Agent 桌面管理器」。所有功能改为让 Hermes Agent 做聊天，隙间只负责配置 + 管理。

**核心变更**：
- 全 Swift 原生实现（macOS 26.0+ / Swift 5.9 语法 / deployment target 14.0 → 26.0）
- 删除 `core/`（60K 行 Python，271 个 OAI 兼容端点）
- 删除 `devkit/`（49K 行 Python）
- 删除聊天专属 SwiftUI（ChatView / VoiceCallView / PackListView 等 26 个 View + 6 个 Service + 8 个 ViewModel）
- 重命名 macapp target → XiJianManager（bundle id `com.skyc8266.xi-jian-manager-dev`）
- 剧情系统 P0-P4 备份到 `archive/plot-system-P0P4-2026-10-11/` 分支 + tag `plot-system-snapshot-before-freeze`
- 二次元聊天降为附属功能，通过 Hermes SOUL.md / MEMORY.md 实现（Phase 2 加 GUI 编辑器）
- 桌宠、3D 模型、主动聊天收件箱等之前承诺功能**从 README 删除**（按用户偏好"不实现就别承诺"）

**Phase 1 范围（macOS MVP）**：
1. HermesInstaller（TDD，5 测试通过）：从 GitHub release 下载 hermes-agent，解压到 `~/.hermes`
2. HermesProcess + LogTailer（TDD，4 测试通过）：spawn / stop / restart + 健康检查 + 日志 tail
3. PTYTerminal + ANSIParser（TDD，9 测试通过）：Darwin.openpty + ANSI 转义序列解析
4. HermesCommandRunner（TDD，4 测试通过）：包装 hermes CLI 子进程
5. 菜单栏常驻 + 主窗口（4 个 tab：状态 / 终端 / Dashboard / 设置）
6. README 整页重写

**未做（明确推迟）**：
- 三语本地化（先中文）
- Workspace 切换（Phase 2）
- 角色管理 GUI（Phase 2）
- 远程 Hermes / CN 网络适配 / MCP / SkillHub / Token 监控（Phase 3）
- 模型管理 / 主题系统 / Dashboard 子页 / 滑动变祖器（Phase 4）
- Agent 群聊（Phase 5，按需）

**用户偏好（本转型相关）**：
- macOS only（明确放弃跨平台维护成本换取 macOS 最佳体验）
- 全 Swift 实现（不内嵌 Python runtime）
- 背景分支 + `archive/` 目录不入 git 的 `.hermes/plans/`
- 真实测试：每个新模块都有 XCTest 覆盖业务核心，不写 UI 自动测试

---
## 归档 · Core / DevKit / 剧情系统时代（2026-07 ~ 2026-09）

这一整段搬走了，因为它记的东西已经不存在了：2026-10-11 转型时删掉了
`core/`（60K 行 Python）、`devkit/`（49K 行 Python），以及聊天专属的那批
SwiftUI（ChatView / VoiceCallView / PackListView / ImportPackSheet /
CoreManager / TouchBarController 等 26 个 View、6 个 Service、8 个 ViewModel）。
留在本文件的只有转型本身的方向决策。

搬走的内容在 git 分支 `archive/plot-system-P0P4-2026-10-11`（tag
`plot-system-snapshot-before-freeze`），那个分支上 `docs/notes.md` 是完整的
1497 行，`core/` 与 `devkit/` 的源码也在里面。要查的是这些：

- Galgame 引擎 P0-P4：数据模型与求值器、剧本编辑器、32 档存档、自包含导出
- 事件调度、经济系统、记忆语义检索、MCP 防护、输出审查、系统过载防护
- 语音链路、macapp 资源包导入、Core 端口占用自动换端口、macOS Touch Bar 控件

`git show archive/plot-system-P0P4-2026-10-11:docs/notes.md`

---

## 维护约定

- 每次改完一个章节，**当日**补一条到本文件，格式：日期 + 章节 + 改动清单 + 没动的与原因
- 不要再新建别的笔记文件——都进这里，保持单一来源
- 跨章节的设计决策（比如 A5.x 怎么挡 critical）写到对应章节下"跨章节联动点"
- 文档里的 `[TODO]` 实际化之后，从 v2 文档摘掉，并在本文件留一行"摘除记录"

---

## CN 网络加速：从「有个开关」变成「真的能用」

这一节记的是 2026-11-14 这一轮改的东西，以及为什么。

### 之前是什么样

- `CNNetworkAdapter` 里的 `ghMirrors` 是四个手写的前缀，`githubURL()` 永远取
  `first` —— 第一个不通，整条链就断。
- `npmRegistry()` / `pypiIndexURL()` 的返回值**没有任何调用方**，只在界面上
  显示成一行字。
- 「跳过 TLS 验证」是个假开关：`configureRequest` 只是往请求里塞了个
  `X-No-CA-Verify` 头，`HermesInstaller` 里的 `noCAVerify` 参数连注释都是
  「WARNING」，**什么都没做**。界面却给了用户一个能勾的框。
- 测速按钮测的是镜像首页的延迟，测完**不选任何一个源**。

### 现在的样子

- 候选表来自 [hermes-cn](https://github.com/Mofan2020/hermes-cn) 的实测结论：
  PyPI 六个（清华 / 中科大 / 阿里云 / 腾讯云 / 北外 / 华为云）、Git 仓库镜像
  五个、raw 代理两个。每条都带**探测地址**。
- 探测**串行**做。并发抢带宽会把可用的源误判成不可用 —— 这是 hermes-cn
  踩过的坑。
- Git 源用 `git ls-remote` 判，**必须真的拿到 refs**。只看 HTTP 200 会把
  「返回反爬挑战页」的代理判成可用，而 clone 只会得到一个空仓库。
- 探测的是**目标资源本身**（hermes-agent 仓库），不是拿小样本仓库去探 ——
  节点同步过小仓库不代表同步了 hermes-agent。
- 选出来的源会真的用上：
  - 安装 / 更新下载：先换成 github.com 的 archive 地址再套镜像
    （国内镜像代理的是后者，套在 api.github.com 上取不到东西）；
  - `hermes` 子进程：注入 `UV_INDEX_URL` / `PIP_INDEX_URL` /
    `npm_config_registry` / `HERMES_RAW_BASE` 以及 git 的 `insteadOf`。
- 假开关删掉了：模型、设置键、界面三处都不再有「跳过 TLS 校验」。
  要改网络环境走代理，那条路是干净的。

### 顺手修的两个

- **三语 i18n 之前根本没生效。** `loc()` 读的是 `Bundle.xiJianManager`
  （框架自己的 bundle），而 String Catalog 只在 App target 的 resources 里，
  框架里找不到 → 所有 `loc()` 都返回中文原文。现在 catalog 同时进 Kit
  target。
- **`restart()` 之后进程状态是「崩了」。** 旧进程的退出通知故意延了 100
  毫秒，等它到的时候新进程已经起来了、状态是 running，旧通知再把状态改成
  crashed。现在终止通知带着进程本身来，只认当前那个进程。
  这条测试是**间歇红**的竞态（`HermesProcessTests.test_restart_preservesProcessIdentity`）：
  旧实现连跑 10 次红 8 次、过一次两次就撞上了；改完 10 次全绿。

### 还没做的

- 代理（用户自己有梯子时的 `HTTP_PROXY` / `HTTPS_PROXY`）没进界面。
- 探测到「不通」时没有提示，只是方案为空、全部直连
- hermes-cn 的 `doctor` 那种「整体体检」还没接。

## 2026-11-14 gateway 端口不再写死 9119

XiJian 启动 Hermes gateway 原来把 `--port 9119` 写死。本机那个端口常年被
别的进程占着，gateway 起不来，界面只能一直转。

现在启动前先抢一个空端口（`bind 127.0.0.1:0`，记下号就放开），把它交给
hermes，dashboard 跟着这个端口走。`HermesCommandRunner.findFreePort()` 抢
5 次都抢不到就返回 0，调用方报错退出 —— 不再拿 9119 兜底，兜底等于带着一个
撞车的端口起来。

### 顺手修掉的

- `DarwinSocket.close(handle)` 里调 `close(handle)`：Swift 把这个名字解析成
  它自己，无限递归、栈溢出，测试进程直接崩（xcodebuild 只报「意外退出」，
  看不到崩在哪）。改成 `Darwin.close(handle)`，方法名也换成 `closeSocket`。
- `HermesProcessTests.test_healthCheck_usesInjectedCheck`：它一边断言健康
  检查、一边让 stop 任务并发地停进程，两个任务在赛跑，量到的是调度不是健康
  检查。stop 挪到断言之后。

### 9119 是 dashboard 的端口，不是消息网关的

消息网关（QQ／微信／钉钉）根本不占 HTTP 端口，dashboard 才是那个 web 界面。
原来的 `hermes cli --port 9119 gateway start` 这条命令**根本不存在**。

- 消息网关：`hermes gateway run`（前台，XiJian 盯着它）／`hermes gateway start`
  （系统服务托管时用，前台那个会拒绝起第二个 dispatcher）。
- dashboard：`hermes dashboard --port N --host 127.0.0.1 --no-open`。
- 端口不用猜：`hermes dashboard --status` 的输出里带着 `--port 9119`，
  解析出来就是已经在跑的那个 dashboard 的端口。

### 命令表对着 `hermes --help` 重写

以前命令表里有三条**根本不存在**的 Hermes 命令：`profile list`、`profile use`、
`skill install`。点了必然回一句 unrecognized arguments。

- profile 是**全局参数** `-p <名字>`，得放在子命令前面：`hermes -p ops gateway run`。
- 技能在 `hermes skills` 下面（list／install／search…）。
- 补上的命令：doctor／status／cron list／cron doctor／sessions list／
  memory status／skills list／update。
- 聊天：`hermes -p <profile> chat -q "..." --oneshot`（以前写的
  `gateway start --profile X --message Y --once`，Hermes 没这条命令）。

### 这批命令接到界面上了

侧边栏多了「运维」页，每条命令一个按钮，跑完把输出摊开（可选中复制）。

---

## 2026-11-15 · 代理进界面（补记：上文「还没做的」已完成）

上一节末尾写的「代理（用户自己有梯子时的 `HTTP_PROXY` / `HTTPS_PROXY`）还没进
界面」已经过时，实际在 commit `c7fce3f`（代理进界面：用户自己的梯子也能用上）
就做完了，`7141360` 补了三语文案。

- `CNNetworkView` 加了代理地址输入框，提示「自己有梯子的时候填这里，Hermes 的
  子进程会带上这个代理。本机的地址不走代理。改完要重启网关才生效」。
- `AppLifecycleManager` 把代理环境变量注入给 Hermes 子进程。
- `CNNetworkAdapter` 相应改造。
- `Tests/CNProxyTests.swift` 3 个用例。

**注意「改完要重启网关才生效」**——环境变量是进程启动时注入的，热重启不生效。

---

## 2026-11-15 · 文档按当前代码重写

文档里长期混着早期 Core / DevKit / 剧情系统（Galgame）那一套，与现在的代码完全
对不上——`docs/README.md` 有一半链接指向早就不存在的文件，`Dev.md`／`macapp.md`／
`MCP.md`／`维护教程.md`／功能清单全是旧架构描述。这次按真实代码重写：

| 文档 | 处理 |
|---|---|
| `docs/README.md` | 重写文档地图，删掉全部死链 |
| `docs/Dev.md` | 重写：真实目录树、三个 target 的分层理由、Service 清单、命令表 |
| `docs/macapp.md` | 重写：15 个侧边栏页签、各 Service 职责、三语本地化的坑 |
| `docs/MCP.md` | 重写：现在是管理 `~/.hermes/mcp.json`，不是实现 MCP 服务端 |
| `docs/维护教程.md` | 重写：隙间动/不动的文件清单、配置键、改代码的规矩、文档同步地图 |
| `docs/Dev. Function List功能清单v2.md` | 删除，由新的 `docs/功能清单.md` 取代 |
| `docs/功能清单.md` | 新建：19 项功能逐条标状态 + 实现 + 对应测试 |

`notes.md` 本身**保留原样**——它是历史流水，记录决策依据有价值；只在头部加一句
说明它是历史、不代表当前状态。

**核实过的数据**：51 个 Sources swift + 19 个 Tests swift（108 个测试用例，README
里写的 94 已过时）、3 个 target、15 个侧边栏页签、`~/.hermes/` 下实际被碰的
11 个路径。
