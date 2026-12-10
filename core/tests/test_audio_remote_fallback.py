"""TTS / STT 在配置链不可用时回退到应用内配置的远程后端。

真实场景：用户只在「AI 后端配置」里填了 OpenAI 兼容端点（没有本地 mlx 模型），
聊天能用但语音没声音。这里验证音频链路会退回那个远程后端。
"""

from __future__ import annotations

import pytest

from xijian_api.stubs import audio as audio_stub
from xijian_api.stubs import state as stubs_state


@pytest.fixture()
def remote_backend():
    record = {
        "id": "be_test",
        "name": "测试远程后端",
        "type": "openai_compatible",
        "base_url": "https://example.invalid/v1",
        "api_key": "",
        "headers": {},
        "is_default": True,
        "created_at": 1,
        "updated_at": 1,
    }
    stubs_state.ai_backends[record["id"]] = record
    yield record
    stubs_state.ai_backends.pop(record["id"], None)


def test_tts_falls_back_to_configured_remote_backend(remote_backend, monkeypatch):
    calls = {}

    def fake_remote_tts(cfg, *, text, voice, response_format, speed):
        calls["text"] = text
        calls["model"] = cfg.model_name
        calls["base_url"] = cfg.base_url
        return b"FAKE-AUDIO"

    monkeypatch.setattr(
        "xijian_api.ai.backends.openai.tts.remote_tts", fake_remote_tts
    )
    # 本地链（mlx / gguf）在本机不可用 → 应退回远程后端
    data = audio_stub.synth("你好", voice="alloy", response_format="mp3")
    assert data == b"FAKE-AUDIO"
    assert calls["text"] == "你好"
    assert calls["model"] == "tts-1"
    assert calls["base_url"] == "https://example.invalid/v1"


def test_stt_falls_back_to_configured_remote_backend(remote_backend, monkeypatch):
    seen = {}

    def fake_remote_stt(cfg, *, audio_bytes, filename, language, prompt,
                        response_format):
        seen["bytes"] = audio_bytes
        seen["model"] = cfg.model_name
        return {"text": "测试转录"}

    monkeypatch.setattr(
        "xijian_api.ai.backends.openai.stt.remote_stt", fake_remote_stt
    )
    result = audio_stub.transcribe(b"\x00\x01", response_format="json", language="zh")
    assert result == {"text": "测试转录"}
    assert seen["bytes"] == b"\x00\x01"
    assert seen["model"] == "whisper-1"


def test_without_any_backend_returns_503(monkeypatch):
    from xijian_api.errors import BackendError

    # 清掉所有后端记录 → 无远程兜底
    saved = dict(stubs_state.ai_backends)
    stubs_state.ai_backends.clear()
    try:
        with pytest.raises(BackendError) as exc:
            audio_stub.synth("hi")
        assert exc.value.status == 503
    finally:
        stubs_state.ai_backends.update(saved)
