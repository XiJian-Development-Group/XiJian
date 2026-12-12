"""动态远程模型：发给服务商的必须是 filename，不是显示名。"""

from __future__ import annotations

import pytest


@pytest.fixture()
def clean_state(monkeypatch):
    from xijian_api.stubs import chat, state

    monkeypatch.setattr(chat, "_dynamic_remote_backends", {})
    monkeypatch.setitem(state.ai_backends, "bknd_test", {
        "id": "bknd_test",
        "name": "测试后端",
        "type": "openai_compatible",
        "base_url": "http://127.0.0.1:9/v1",
        "headers": {},
        "api_key": "",
        "has_api_key": False,
    })
    monkeypatch.setitem(state.ai_models, "aimdl_test", {
        "id": "aimdl_test",
        "name": "Qwen 7B",
        "filename": "qwen2.5:7b",
        "backend_id": "bknd_test",
    })
    yield
    state.ai_backends.pop("bknd_test", None)
    state.ai_models.pop("aimdl_test", None)


def test_resolve_by_display_name_uses_filename(monkeypatch, clean_state):
    from xijian_api.stubs import chat

    captured = {}

    class FakeBackend:
        def __init__(self):
            self.loaded = False

        def load(self, config, context_length=0, **kwargs):
            captured.update(kwargs)
            self.loaded = True

        def is_loaded(self):
            return self.loaded

    monkeypatch.setattr("xijian_api.ai.registry.get_chat_backend", lambda name, kinds: FakeBackend())

    backend = chat._resolve_dynamic_remote("Qwen 7B")

    assert backend is not None
    assert captured["model_name"] == "qwen2.5:7b"
    assert captured["base_url"] == "http://127.0.0.1:9/v1"


def test_resolve_by_filename(monkeypatch, clean_state):
    from xijian_api.stubs import chat

    class FakeBackend:
        def load(self, config, context_length=0, **kwargs):
            self.loaded = True

        def is_loaded(self):
            return getattr(self, "loaded", False)

    monkeypatch.setattr("xijian_api.ai.registry.get_chat_backend", lambda name, kinds: FakeBackend())
    assert chat._resolve_dynamic_remote("qwen2.5:7b") is not None


def test_unknown_model_returns_none(clean_state):
    from xijian_api.stubs import chat

    assert chat._resolve_dynamic_remote("nope") is None
