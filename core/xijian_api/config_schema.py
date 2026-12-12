"""config.toml 的可编辑字段清单。

每个字段带类型、默认值、范围、是否要重启，以及一句说明。
路由与 WebUI 都从这份清单生成，新增配置项只改这里。
"""

from __future__ import annotations

from typing import Any

from xijian_api.config import API_VERSION, AuthConfig, ServerConfig, StorageConfig

_SERVER = ServerConfig()
_AUTH = AuthConfig()
_STORAGE = StorageConfig()

_TRUE_FALSE = "布尔值"

GROUPS: list[dict[str, Any]] = [
    {
        "id": "server",
        "title": "服务器",
        "description": "Core 监听地址与运行模式。改动端口或监听方式后需要重启 Core。",
        "fields": [
            {
                "key": "server.host",
                "label": "监听地址",
                "type": "enum",
                "values": ["127.0.0.1"],
                "default": _SERVER.host,
                "restart": True,
                "description": "只允许本机回环地址；对外开放需要自己加反向代理。",
            },
            {
                "key": "server.port",
                "label": "端口",
                "type": "int",
                "min": 1024,
                "max": 65535,
                "default": _SERVER.port,
                "restart": True,
                "description": "WebUI 与 API 共用的端口。被占用时 Core 起不来。",
            },
            {
                "key": "server.dev",
                "label": "开发模式",
                "type": "bool",
                "default": _SERVER.dev,
                "restart": True,
                "description": "关闭部分生产限制，仅开发时打开。",
            },
            {
                "key": "server.keep_token_file",
                "label": "保留 token 文件",
                "type": "bool",
                "default": _SERVER.keep_token_file,
                "restart": True,
                "description": "退出时不删除 tmp 下的 token。一般不用开。",
            },
            {
                "key": "server.testing",
                "label": "测试模式",
                "type": "bool",
                "default": _SERVER.testing,
                "restart": True,
                "description": f"{_TRUE_FALSE}，仅自动测试用；会放宽一些校验。",
            },
            {
                "key": "server.driver",
                "label": "WSGI 驱动",
                "type": "enum",
                "values": ["auto", "werkzeug", "waitress"],
                "default": _SERVER.server_driver,
                "restart": True,
                "description": "auto 会选 werkzeug；WebSocket 端点要求它。",
            },
            {
                "key": "server.api_version",
                "label": "API 协议版本",
                "type": "readonly",
                "default": API_VERSION,
                "description": "协议兼容版本，由代码决定，不可修改。",
            },
        ],
    },
    {
        "id": "auth",
        "title": "认证",
        "description": "Bearer token 的存放位置。",
        "fields": [
            {
                "key": "auth.token_file",
                "label": "token 文件路径",
                "type": "string",
                "default": _AUTH.token_file,
                "restart": True,
                "description": "支持 {pid} 占位符与 ~。改到别处后旧 token 不再使用。",
            }
        ],
    },
    {
        "id": "storage",
        "title": "存储",
        "description": "模型、上传文件、快照、审计与资源包的根目录。改动前先确认新目录可写。",
        "fields": [
            {
                "key": "storage.base_dir",
                "label": "数据根目录",
                "type": "path",
                "default": _STORAGE.base_dir,
                "restart": True,
                "description": "所有数据的根。搬家时改这里，然后重启 Core。",
            },
            {
                "key": "storage.files_subdir",
                "label": "上传文件子目录",
                "type": "string",
                "default": _STORAGE.files_subdir,
                "restart": True,
                "description": "相对根目录；默认 files。",
            },
            {
                "key": "storage.models_subdir",
                "label": "模型子目录",
                "type": "string",
                "default": _STORAGE.models_subdir,
                "restart": True,
                "description": "模型权重放在这里，按类型与 id 分层。",
            },
            {
                "key": "storage.snapshots_subdir",
                "label": "快照子目录",
                "type": "string",
                "default": _STORAGE.snapshots_subdir,
                "restart": True,
                "description": "自动备份快照的位置。",
            },
            {
                "key": "storage.audit_subdir",
                "label": "审计子目录",
                "type": "string",
                "default": _STORAGE.audit_subdir,
                "restart": True,
                "description": "桌宠动作等审计日志的位置。",
            },
            {
                "key": "storage.packs_subdir",
                "label": "资源包子目录",
                "type": "string",
                "default": _STORAGE.packs_subdir,
                "restart": True,
                "description": "安装后的资源包存放位置。",
            },
        ],
    },
]

# 每个任务的后端选择。key 与 config.toml 的 [backends.<id>] 对应。
_TASKS: list[tuple[str, str, str, list[str]]] = [
    ("chat", "对话", "mlx", ["gguf"]),
    ("embeddings", "向量", "mlx", ["gguf"]),
    ("tts", "语音合成", "mlx", ["gguf"]),
    ("stt", "语音识别", "mlx", ["gguf"]),
    ("image", "图像生成", "mlx", ["gguf"]),
    ("video", "视频生成", "mlx", ["gguf"]),
    ("multimodal", "多模态", "mlx", ["gguf"]),
    ("video_understanding", "视频理解", "openai", []),
]

_backend_fields: list[dict[str, Any]] = []
for _task, _label, _default, _fallbacks in _TASKS:
    _backend_fields.append(
        {
            "key": f"backends.{_task}.default",
            "label": f"{_label}默认后端",
            "type": "enum",
            "values": ["mlx", "gguf", "openai", "mock"],
            "default": _default,
            "restart": True,
            "description": "请求没有指定后端时用这个。",
        }
    )
    _backend_fields.append(
        {
            "key": f"backends.{_task}.fallbacks",
            "label": f"{_label}回退后端",
            "type": "string_list",
            "default": list(_fallbacks),
            "restart": True,
            "description": "默认后端失败时按顺序尝试；一行一个或逗号分隔。",
        }
    )

GROUPS.append(
    {
        "id": "backends",
        "title": "后端选择",
        "description": "按任务类型指定默认后端与回退顺序。",
        "fields": _backend_fields,
    }
)

GROUPS.append(
    {
        "id": "openai",
        "title": "OpenAI 兼容后端",
        "description": "backend = openai 的模型读这些全局默认值；每个模型的 extra 会覆盖它们。",
        "fields": [
            {
                "key": "backends.openai.base_url",
                "label": "Base URL",
                "type": "string",
                "default": "",
                "restart": True,
                "description": "例如 https://api.openai.com/v1；留空则读 OPENAI_BASE_URL。",
            },
            {
                "key": "backends.openai.api_key",
                "label": "API Key",
                "type": "secret",
                "default": "",
                "restart": True,
                "description": "留空表示保持原值；界面不会显示已保存的密钥。",
            },
            {
                "key": "backends.openai.default_model",
                "label": "默认模型",
                "type": "string",
                "default": "",
                "restart": True,
                "description": "模型没写 model 时用它。",
            },
            {
                "key": "backends.openai.transport",
                "label": "传输方式",
                "type": "enum",
                "values": ["httpx", "openai_sdk"],
                "default": "httpx",
                "restart": True,
                "description": "httpx 不依赖官方 SDK；openai_sdk 需要安装 openai 包。",
            },
            {
                "key": "backends.openai.video_endpoint",
                "label": "视频端点",
                "type": "string",
                "default": "/video/generations",
                "restart": True,
                "description": "相对 Base URL 的视频生成路径。",
            },
            {
                "key": "backends.openai.headers",
                "label": "额外请求头",
                "type": "json",
                "default": {},
                "restart": True,
                "description": "JSON 对象，例如 {\"X-Org\": \"team\"}。",
            },
        ],
    }
)

GROUPS.append(
    {
        "id": "ai",
        "title": "生成与模型",
        "description": "不随请求传入时使用的默认值。GGUF 相关项在下次加载模型时生效。",
        "fields": [
            {
                "key": "ai.default_max_new_tokens",
                "label": "默认最大生成长度",
                "type": "int",
                "min": 1,
                "max": 32768,
                "default": 1024,
                "description": "回答最多生成多少 token。",
            },
            {
                "key": "ai.default_context_length",
                "label": "默认上下文长度",
                "type": "int",
                "min": 512,
                "max": 131072,
                "default": 8192,
                "description": "一次请求带上多少历史 token。",
            },
            {
                "key": "ai.mlx_cache_dir",
                "label": "MLX 缓存目录",
                "type": "path",
                "default": "",
                "description": "留空用默认缓存位置。",
            },
            {
                "key": "ai.gguf_n_ctx",
                "label": "GGUF 上下文长度",
                "type": "int",
                "min": 512,
                "max": 131072,
                "default": 4096,
                "description": "llama.cpp 的 n_ctx。",
            },
            {
                "key": "ai.gguf_n_threads",
                "label": "GGUF 线程数",
                "type": "int",
                "min": 0,
                "max": 128,
                "default": 0,
                "description": "0 表示交给 llama.cpp 自己决定。",
            },
            {
                "key": "ai.gguf_n_gpu_layers",
                "label": "GGUF GPU 层数",
                "type": "int",
                "min": 0,
                "max": 999,
                "default": 0,
                "description": "0 表示全部放在 CPU；越大越吃显存。",
            },
        ],
    }
)

GROUPS.append(
    {
        "id": "features",
        "title": "功能开关",
        "description": "可选的运行行为。改动后需要重启 Core。",
        "fields": [
            {
                "key": "features.seed_default_data",
                "label": "写入示例数据",
                "type": "bool",
                "default": False,
                "restart": True,
                "description": "首次启动时创建示例角色与世界。",
            },
            {
                "key": "features.protection_module",
                "label": "保护模块",
                "type": "bool",
                "default": True,
                "restart": True,
                "description": "内容安全规则；关掉后不做预检查。",
            },
            {
                "key": "features.rate_limit",
                "label": "请求限流",
                "type": "bool",
                "default": False,
                "restart": True,
                "description": "按路由限制请求频率；本地使用一般不需要。",
            },
            {
                "key": "features.dev_test_emit",
                "label": "开发事件接口",
                "type": "bool",
                "default": False,
                "restart": True,
                "description": "打开后允许通过接口手动注入事件，仅开发用。",
            },
        ],
    }
)

GROUPS.append(
    {
        "id": "snapshots",
        "title": "快照",
        "description": "自动备份的压缩方式与单份大小上限。",
        "fields": [
            {
                "key": "snapshots.compression_backend",
                "label": "压缩方式",
                "type": "enum",
                "values": ["auto", "zstd", "zlib"],
                "default": "auto",
                "restart": True,
                "description": "auto 优先 zstd，没有 zstandard 包时退回 zlib。",
            },
            {
                "key": "snapshots.max_single_snapshot_bytes",
                "label": "单份快照上限",
                "type": "nullable_int",
                "min": 1048576,
                "max": 10737418240,
                "default": None,
                "restart": True,
                "unit": "字节",
                "description": "留空用默认 500 MiB；填 0 也按默认处理。",
            },
        ],
    }
)

GROUPS.append(
    {
        "id": "overload",
        "title": "过载保护",
        "description": "系统负载过高时降低并发与生成速度。",
        "fields": [
            {
                "key": "overload.monitor",
                "label": "过载监控",
                "type": "bool",
                "default": True,
                "restart": True,
                "description": "打开后按 CPU/内存压力调整行为。",
            },
            {
                "key": "overload.tier",
                "label": "过载档位",
                "type": "enum",
                "values": ["low", "medium", "high"],
                "default": "medium",
                "restart": True,
                "description": "越高越早触发保护。",
            },
        ],
    }
)

#: 扁平索引：key → 字段定义（附加 group / group_title）。
FIELDS: dict[str, dict[str, Any]] = {}
for _group in GROUPS:
    for _field in _group["fields"]:
        _field["group"] = _group["id"]
        _field["group_title"] = _group["title"]
        FIELDS[_field["key"]] = _field

__all__ = ["FIELDS", "GROUPS"]
