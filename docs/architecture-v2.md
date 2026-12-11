# XiJian v2 架构

本文件是 v2 架构的唯一依据。v2 起版本号进入 2.x，v1 的 macapp 只作为历史归档保留。

## 一句话

Core 是主体，常驻后台；WebUI 是用户看到的那一层，跑在浏览器里；Agent 是一个很小的原生进程，只做 Core 用 Python 做不到的系统集成。三者都可以单独重启，Core 活着，角色就活着。

## 组件

### Core

Python 实现，沿用现有 `xijian_api`，业务接口不变。v2 增加的只有外壳能力：

- 自己持有生命周期：token 文件、端口写盘、discovery 文件都在 Core 内完成，不再依赖界面进程拉起
- 自己托管 WebUI 静态文件与网页会话
- 提供 `xijian` 命令行入口
- 由 launchd（`~/Library/LaunchAgents`）在登录时启动，崩溃后自动重启

Core 的数据目录不变，仍是 `~/Library/Application Support/XiJian`。v1 到 v2 不做数据迁移，只做原地接管：安装器识别已有目录则直接沿用，不覆盖 `Core/`、`tmp/` 以外的用户内容。

### Agent

Swift 原生，`LSUIElement`（不进 Dock、无主窗口），随 Core 一起安装，登录时常驻。只负责这些：

- 系统通知
- 菜单栏图标与菜单
- 屏幕读取（截图、窗口列表）
- 输入注入（键鼠、辅助功能）
- 桌面宠物窗口、动态壁纸

不承载任何业务逻辑，不存数据。与 Core 之间走本地 HTTP（只绑 127.0.0.1，token 由 Core 下发），Core 主动调用 Agent。Agent 不主动连 Core，避免两边互相拉起。

需要的 TCC 权限（通知、辅助功能、屏幕录制）在首次使用时由 Agent 引导到系统设置，用户手动授权。这一步不能被任何自动化绕过。

### WebUI

网页，由 Core 托管，不带构建步骤（原生 HTML/CSS/JS，不引入 Node 工具链）。设计遵循 Apple HIG：

- 系统字体、系统配色、深浅色跟随系统
- 左栏导航、主区内容两段式布局，窄窗口折叠为单栏
- 键盘可达：Tab 焦点环、Esc 关闭浮层、⌘K 全局搜索
- 动画克制，尊重「减弱动态效果」

入口有两个：

1. `xijian.app`（一个极小的 Swift .app，随 Core 安装）点击后执行 `open http://127.0.0.1:<port>/`，交给系统默认浏览器
2. 命令行 `xijian web`，同上

`xijian.app` 不含界面，只负责找到当前端口并打开浏览器。它本身要签名，否则 Gatekeeper 会拦。

### DevKit

v2 暂不并入。现有的独立 DevKit 继续按原方式运行，等 WebUI 主体稳定后再把六个编辑器逐个搬进来。

## 打包

Core 的 PyInstaller 产物旁边要带一个 `webui/` 目录（`<可执行文件所在目录>/webui`），`webui.py` 按这个位置找页面；开发时回落到仓库根的 `webui/`。spec 里加一条 datas 即可。

## 鉴权

- 程序化客户端：`Authorization: Bearer <token>`，token 在 `~/Library/Application Support/XiJian/tmp/xijian.token`，权限 600
- 浏览器：只接受回环地址，首次访问 `/` 时由服务端下发 HttpOnly 会话 cookie（SameSite=Strict）。本机同一用户的任何进程本来就能读到 token 文件，所以回环会话不额外降低安全等级
- WebUI 服务只绑 127.0.0.1，不做局域网暴露
- 写操作要求同源：校验 `Origin` 与 `Sec-Fetch-Site`

## 签名

所有交付二进制在构建期签名，安装时不签（用户机器没有私钥）。

- Swift 组件（xijian.app、Agent、安装器）：`codesign` 逐层签，沿用 `macapp/Scripts/codesign-app.sh` 的证书指纹与 designated requirement 做法
- Core：PyInstaller 构建时用 `--codesign-identity`，`_internal` 内每个 Mach-O 在打包阶段签好
- 安装器只复制已签好的文件，复制后校验签名

## 安装器

Swift 原生 .app，内含 Core、Agent、xijian.app、CLI shim。

- 已安装时保数据覆盖更新；覆盖前备份被替换的 Core 程序目录（不含用户数据）
- 安装失败自动重试一次，仍失败则展示可复制的错误详情
- 把 `xijian` 符号链接放到 `/usr/local/bin`（提权一次）；不修改任何 shell 的 rc 文件
- 写入 LaunchAgent 并按需启动
- 卸载走 `xijian uninstall`：停服务、删 LaunchAgent、删符号链接，用户数据目录保留并提示位置

## 版本

- v2.0.0 起点：Core 自持 + WebUI 可用 + `xijian` CLI + 构建期签名
- 后续小版本：Agent、安装器、DevKit 并入
- v1 的 macapp 打 tag 归档，代码保留在仓库，不再维护

## 与 Hermes Agent 的区别

只借它的骨架（后端常驻、前端只渲染、多入口），不借它的会话协议、工具循环与审批模型。XiJian 的主线是角色扮演、世界模拟、记忆，界面重心是角色与对话，不是任务与工具面板。
