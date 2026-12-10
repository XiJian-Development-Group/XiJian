# 从 macapp v1.0.0 补齐功能清单 v2

基准：tag `macapp@v1.0.0`（commit ac09da5，2026-08-22），分支 `rebuild/from-macapp-v1.0.0`。
规格：`docs/Dev. Function List功能清单v2.md`（v1.0.0 树内 1969 行，唯一权威）。

基线（2026-12-09 实测）：
- core 2342 个测试通过（缺 zstandard 时 4 红，装上即全绿）
- devkit 207 个测试通过
- macapp `xcodebuild build` 通过（需要先跑一次 PyInstaller 生成 Resources/Core）

剩余缺口（按规格章节）：

## A7 主动发起聊天或通话（服务端已完成，客户端无）
- 全局 WebSocket 监听 `character.initiated_action`
- 本地通知（UNUserNotificationCenter）+ 接受/拒绝动作
- 收件箱界面 + 响应回写 `/v1/xijian/initiated-actions/<id>/respond`
- 通知权限开关（服务端 `/notifications` 已有）

## A8 桌宠 / 动态壁纸（服务端已完成，客户端无）
- 透明置顶宠物窗口、自主移动、可多点
- 宠物"捣乱"：鼠标/键盘注入（需辅助功能权限），全部写审计
- 动态壁纸窗口（桌面层级、不挡图标），世界时间/环境渲染
- 壁纸激活时禁用桌宠写操作（AC-4，服务端已 gate）

## B TouchBar（v1.0.0 未做）
- NSTouchBar：标签切换、Core 状态/重启、查看日志、聊天页发送/停止/新会话

## A6 实时通话（链路在，缺真实后端与动作联动）
- 服务端 STT/TTS 后端选择（本机有 openai 兼容远程后端）
- VRM 动作联动（A6 US-A6-02）
- DiffSinger 唱歌钩子

## A3 3D 模型回应（未实现）
- VRM/3D 形象渲染（macOS 侧 RealityKit 或 2D 立绘先行）

顺序：A7 → A8 桌宠 → A8 壁纸 → B → A6/A3。
每个阶段：写代码 → 单元测试 → xcodebuild 绿 → 文档（功能清单/notes）→ commit。
