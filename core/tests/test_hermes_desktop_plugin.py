"""Hermes 桌面插件包结构与舞台接入面的静态守护。

桌面插件只能在真实 Hermes 桌面应用里跑；这里拦住最容易在提交时漏掉的
结构性错误：非法 import、缺少侧栏 / 路由登记、写死舞台 URL、依赖 localStorage。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "integrations" / "hermes" / "memory" / "xijian"
PLUGIN_JS = PLUGIN_DIR / "desktop" / "plugin.js"
BACKEND = PLUGIN_DIR / "dashboard" / "plugin_api.py"
MANIFEST = PLUGIN_DIR / "dashboard" / "manifest.json"


def test_desktop_plugin_uses_only_allowed_imports():
    source = PLUGIN_JS.read_text(encoding="utf-8")
    imports = re.findall(r'from\s+"([^"]+)"', source)
    assert imports, "plugin.js 应该至少导入一个模块"
    allowed = {"@hermes/plugin-sdk", "react", "react/jsx-runtime"}
    assert set(imports) <= allowed, f"非法 import：{set(imports) - allowed}"


def test_desktop_plugin_registers_route_sidebar_and_palette():
    source = PLUGIN_JS.read_text(encoding="utf-8")
    assert "ROUTES_AREA" in source and 'ROUTE_PATH = "/xijian"' in source
    assert "SIDEBAR_NAV_AREA" in source and 'label: "隙间"' in source
    assert "PALETTE_AREA" in source and "SandboxedFrame" in source
    assert "id: PLUGIN_ID" in source and 'PLUGIN_ID = "xijian"' in source
    assert "export default" in source
    # 页面不拼 HTML，也不执行远端脚本。
    assert "dangerouslySetInnerHTML" not in source
    assert "eval(" not in source


def test_desktop_plugin_page_uses_backend_stage_ticket_and_live_events():
    source = PLUGIN_JS.read_text(encoding="utf-8")
    assert 'rest("/stage-ticket"' in source
    assert 'rest("/world-action"' in source
    assert 'rest("/memory-search"' in source
    assert 'onEvent' in source
    assert '"message.delta"' in source and '"message.complete"' in source
    assert 'host.request("prompt.submit"' in source
    assert "frameRef" in source and "contentWindow" in source


def test_dashboard_backend_manifest_and_router_exist():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest == {"name": "xijian", "api": "plugin_api.py"}
    backend = BACKEND.read_text(encoding="utf-8")
    assert "router = APIRouter()" in backend
    for route in ('@router.get("/status")', '@router.get("/catalog")', '@router.post("/stage-ticket")', '@router.post("/world-action")'):
        assert route in backend
    assert "__all__" in backend
    assert "缺少舞台接口" in backend
    # 后端不直接 import 隙间仓库内部模块（它是自包含的 Hermes 插件包）。
    assert "from xijian_api" not in backend and "import xijian_api" not in backend


def test_stage_page_does_not_depend_on_local_storage_or_main_token():
    stage_js = (REPO / "webui" / "assets" / "plugin-stage.js").read_text(encoding="utf-8")
    assert "stage-ticket/exchange" in stage_js
    assert "Authorization" in stage_js
    assert "new WebSocket" in stage_js and "xijian.v1" in stage_js
    assert "localStorage" not in stage_js
    assert "XIJIAN_CORE_TOKEN" not in stage_js
    stage_html = (REPO / "webui" / "stage.html").read_text(encoding="utf-8")
    assert "/assets/plugin-stage.js" in stage_html and "/assets/plugin-stage.css" in stage_html
    call_stage = (REPO / "webui" / "assets" / "stage" / "call-stage.js").read_text(encoding="utf-8")
    assert "setEnvironment(environment = {})" in call_stage
    assert "environmentProfile" in call_stage
