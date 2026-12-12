"""``xijian`` 命令行入口。

v2 起 Core 自己常驻，命令行只负责三件事：把界面打开、看状态、交给 launchd
启停。所有命令都只操作本机，不联网。

Commands
--------
``xijian web``      在默认浏览器打开运行中的 Core
``xijian status``   显示运行状态、端口、版本与路径
``xijian logs``     查看 Core 日志（``-f`` 跟随）
``xijian start``    让 launchd 启动 Core
``xijian stop``     让 launchd 停止 Core
``xijian restart``  重启 Core
``xijian version``  打印版本
``xijian serve``    前台运行 Core（等同于直接执行 xijian-api）
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from xijian_api.config import API_VERSION
from xijian_api.runtime import default_storage_dir, default_tmp_dir

#: launchd 标签，与 plist 文件名一致。
LAUNCHD_LABEL = "com.skyc8266.xijian.core"

#: 日志文件（launchd 的 StandardOut/StandardError 指向这里）。
LOG_FILE = Path("~/Library/Logs/XiJian/core.log").expanduser()

COMMANDS = {"web", "status", "logs", "start", "stop", "restart", "version", "serve"}


def plist_path() -> Path:
    return Path("~/Library/LaunchAgents").expanduser() / f"{LAUNCHD_LABEL}.plist"


def discovery_path() -> Path:
    return default_tmp_dir() / "xijian_core.json"


def read_discovery() -> dict | None:
    try:
        return json.loads(discovery_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def probe(port: int, timeout: float = 1.5) -> bool:
    """访问 ``/healthz``，确认端口上真的是 Core。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def cmd_status() -> int:
    info = read_discovery()
    print(f"Core 数据目录：{default_storage_dir()}")
    print(f"launchd 标签：{LAUNCHD_LABEL}")
    print(f"配置文件：{discovery_path()}")
    if not info:
        print("状态：未运行（找不到 discovery 文件）")
        return 1
    pid = int(info.get("pid", 0) or 0)
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    port = int(info.get("port", 0))
    healthy = probe(port) if port and alive else False
    if healthy:
        print("状态：运行中")
    elif alive:
        print("状态：进程在，但没有回应（可能正在启动）")
    else:
        print("状态：未运行（discovery 文件是上次留下的）")
    print(f"端口：{port}")
    version = info.get("version") or API_VERSION
    print(f"版本：{version}")
    if healthy:
        print(f"界面：http://127.0.0.1:{port}/")
    return 0 if healthy else 1


def cmd_logs(follow: bool, lines: int) -> int:
    if not LOG_FILE.exists():
        print(f"还没有日志：{LOG_FILE}")
        return 1
    if not follow:
        content = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in content[-lines:]:
            print(line)
        return 0
    print(f"跟随 {LOG_FILE}（Ctrl-C 退出）")
    offset = max(0, LOG_FILE.stat().st_size - 64 * 1024)
    try:
        with LOG_FILE.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            while True:
                line = handle.readline()
                if line:
                    print(line, end="")
                else:
                    time.sleep(0.4)
    except KeyboardInterrupt:
        return 0


def cmd_web() -> int:
    from xijian_api.app import _open_web

    return _open_web()


def cmd_launchd(action: str) -> int:
    if not plist_path().exists():
        print(f"还没有安装 launchd 配置：{plist_path()}")
        print("安装 Core 时会写入这一项。")
        return 1
    if action == "start":
        result = _launchctl("kickstart", "-k", f"{_domain()}/{LAUNCHD_LABEL}")
    elif action == "stop":
        result = _launchctl("kill", "SIGTERM", f"{_domain()}/{LAUNCHD_LABEL}")
    else:
        _launchctl("kickstart", "-k", f"{_domain()}/{LAUNCHD_LABEL}")
        result = _launchctl("kickstart", "-k", f"{_domain()}/{LAUNCHD_LABEL}")
    if result.returncode != 0:
        print("launchctl 返回失败：", (result.stderr or result.stdout).strip())
        return result.returncode
    print({"start": "已请求启动", "stop": "已请求停止", "restart": "已请求重启"}[action])
    return 0


def dispatch(argv: list[str]) -> int:
    command = argv[0]
    rest = argv[1:]

    if command == "web":
        return cmd_web()
    if command == "status":
        return cmd_status()
    if command == "logs":
        lines = 80
        if "-n" in rest:
            index = rest.index("-n")
            if index + 1 < len(rest):
                lines = int(rest[index + 1])
        return cmd_logs(follow="-f" in rest, lines=lines)
    if command in {"start", "stop", "restart"}:
        return cmd_launchd(command)
    if command == "version":
        # 打印构建版本，不是 API 协议版本（协议版本另见 /v1 的 api_version）。
        from xijian_api._version import CORE_VERSION

        print(f"xijian {CORE_VERSION}")
        return 0
    if command == "serve":
        from xijian_api.app import main as serve_main

        return serve_main(rest)

    print(f"未知命令：{command}", file=sys.stderr)
    print(__doc__ or "", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        args = ["status"]
    return dispatch(args)


__all__ = ["COMMANDS", "LAUNCHD_LABEL", "LOG_FILE", "dispatch", "main", "plist_path"]
