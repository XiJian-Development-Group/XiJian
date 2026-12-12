"""Tests for the §5.4 dialogue-style reference module and its injection.
对话风格参考（设计 §5.4）模块与注入的测试。

Covers:
覆盖范围：

* profile shape / CRUD and the review gate (AC-2);
  档案形状 / CRUD 与 review 门禁 (AC-2)；
* the three injection tiers and their token caps (AC-1 / AC-3);
  三档注入与各自 token 上限 (AC-1 / AC-3)；
* ``reviewed=False`` and ``enabled=False`` never reach the prompt;
  ``reviewed=False`` 与 ``enabled=False`` 永不进入提示；
* samples travel as ``user`` / ``assistant`` few-shot pairs;
  样例以 ``user`` / ``assistant`` few-shot 消息对传递；
* generation produces 8 unreviewed samples from a mock backend and
  refuses non-JSON replies without writing placeholders;
  生成从 mock 后端产出 8 条未 review 样例，非 JSON 回复直接报错、
  不写占位样例；
* the chat pipelines (plain / tools / recall) all receive the layer.
  聊天三条管线（普通 / 工具 / 召回）都会收到角色层。
"""

from __future__ import annotations

import json

import pytest

from xijian_api.ai.types import ChatChoice, ChatChunk
from xijian_api.stubs import chat as chat_stub
from xijian_api.stubs import characters as chars_stub
from xijian_api.stubs import dialogue_style as ds_stub


@pytest.fixture(autouse=True)
def _reset_dialogue_style_runtime():
    """Clear the module-level generation guard around every test.
    每条用例前后清除模块级生成占用标记。"""
    ds_stub.reset_for_testing()
    yield
    ds_stub.reset_for_testing()


_SCENES = ("日常", "冲突", "安慰", "调情")


def _new_character(**overrides) -> dict:
    """Create a character with a persona the generator can use.
    创建一个可供生成器使用人设的角色。"""
    payload = {
        "name": "测试角色",
        "display_name": "小隙",
        "persona_doc": "小隙说话短促，喜欢猫，偶尔用省略号。",
    }
    payload.update(overrides)
    return chars_stub.create(payload)


def _fill_samples(character_id: str, count: int = 8, *, reviewed: bool = True) -> list[dict]:
    """Append ``count`` samples cycling through the four scenes.
    循环四个场景追加 ``count`` 条样例。"""
    samples = []
    for index in range(count):
        samples.append(
            ds_stub.add_sample(
                character_id,
                {
                    "user": f"样例用户第{index}句",
                    "assistant": f"样例角色第{index}句",
                    "scene": _SCENES[index % len(_SCENES)],
                    "reviewed": reviewed,
                },
            )
        )
    return samples


def _enabled_profile(
    *,
    style_doc: str = "短句，冷幽默，偶尔停顿。",
    words: tuple[str, ...] = ("希望", "赋能"),
    catchphrases: tuple[str, ...] = ("唔", "……"),
) -> str:
    """Create a character with an enabled, fully reviewed profile.
    创建一个档案已启用且样例全部 review 过的角色。"""
    character = _new_character()
    ds_stub.upsert_profile(
        character["id"],
        {
            "style_doc": style_doc,
            "forbidden_words": list(words),
            "catchphrases": list(catchphrases),
        },
    )
    _fill_samples(character["id"], 8, reviewed=True)
    ds_stub.upsert_profile(character["id"], {"enabled": True})
    return character["id"]


def _oai_response(content: str) -> dict:
    """Build a minimal non-streaming OAI completion envelope.
    构造最小非流式 OAI 补全信封。"""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "capture",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }


class _CapturingBackend:
    """Fake chat backend that records every prompt it receives.
    记录收到的每个提示的假聊天后端。"""

    name = "capture"

    def __init__(self) -> None:
        self.prompts: list[list[dict]] = []

    def chat(self, messages, params, *, stream: bool = False, abort_signal=None):
        def _as_dict(message):
            if isinstance(message, dict):
                return dict(message)
            return {
                "role": getattr(message, "role", ""),
                "content": getattr(message, "content", ""),
            }

        self.prompts.append([_as_dict(message) for message in messages])
        return [
            ChatChunk(
                id="chatcmpl-capture",
                model="capture",
                created=0,
                choices=[ChatChoice(index=0, delta={"content": "好的"}, finish_reason="stop")],
            )
        ]


def _json_samples(count: int = 8) -> str:
    """Render ``count`` generated-sample objects as a JSON array.
    把 ``count`` 条生成样例渲染成 JSON 数组。"""
    rows = [
        {
            "user": f"生成用户第{index}句",
            "assistant": f"生成角色第{index}句",
            "scene": _SCENES[index % len(_SCENES)],
        }
        for index in range(count)
    ]
    return json.dumps(rows, ensure_ascii=False)


# ---------------------------------------------------------------------------
# build_injection — 三档与过滤
# ---------------------------------------------------------------------------


class TestBuildInjection:
    def test_no_profile_means_no_injection(self):
        character = _new_character()
        assert ds_stub.build_injection(character["id"], budget_tokens=5000) is None

    def test_disabled_profile_does_not_inject(self):
        character = _new_character()
        ds_stub.upsert_profile(character["id"], {"style_doc": "很短的风格。"})
        _fill_samples(character["id"], 8, reviewed=True)
        # enabled 仍为 False。
        assert ds_stub.build_injection(character["id"], budget_tokens=5000) is None

    def test_unreviewed_samples_are_never_injected(self):
        character_id = _enabled_profile()
        ds_stub.add_sample(
            character_id,
            {
                "user": "这条没有审核",
                "assistant": "未审核回答",
                "scene": "日常",
                "reviewed": False,
            },
        )
        injection = ds_stub.build_injection(character_id, budget_tokens=5000)
        assert injection is not None
        assert injection["sample_count"] == 8
        contents = [message["content"] for message in injection["messages"]]
        assert "这条没有审核" not in contents
        assert "未审核回答" not in contents

    def test_tier_selection_and_token_caps(self):
        character_id = _enabled_profile(style_doc="短句，冷幽默，偶尔停顿。")

        full = ds_stub.build_injection(character_id, budget_tokens=5000)
        assert full is not None
        assert full["tier"] == "full"
        assert full["tokens"] <= ds_stub.FULL_TIER_TOKENS
        assert "短句，冷幽默，偶尔停顿。" in full["system"]
        # 8 reviewed samples → 8 pairs → 16 messages.
        assert len(full["messages"]) == 16
        assert full["messages"][0] == {"role": "user", "content": "样例用户第0句"}
        assert full["messages"][1] == {"role": "assistant", "content": "样例角色第0句"}

        compact = ds_stub.build_injection(character_id, budget_tokens=400)
        assert compact is not None
        assert compact["tier"] == "compact"
        assert compact["tokens"] <= ds_stub.COMPACT_TIER_TOKENS
        assert len(compact["messages"]) == 6  # 3 轮
        assert [m["role"] for m in compact["messages"]] == [
            "user",
            "assistant",
        ] * 3

        minimal = ds_stub.build_injection(character_id, budget_tokens=120)
        assert minimal is not None
        assert minimal["tier"] == "minimal"
        assert minimal["tokens"] <= ds_stub.MINIMAL_TIER_TOKENS
        assert minimal["messages"] == []
        assert "绝不使用" in minimal["system"]
        assert "常用口癖" in minimal["system"]
        assert "短句，冷幽默" not in minimal["system"]

        assert ds_stub.build_injection(character_id, budget_tokens=119) is None

    def test_compact_style_doc_is_truncated_to_400_chars(self):
        long_doc = "一二三四五六七八九十" * 100  # 1000 chars
        character_id = _enabled_profile(style_doc=long_doc)
        injection = ds_stub.build_injection(character_id, budget_tokens=400)
        assert injection is not None
        assert injection["tier"] == "compact"
        assert long_doc[:400] in injection["system"]
        assert long_doc[:401] not in injection["system"]

    def test_full_tier_truncates_oversized_style_doc(self):
        huge_doc = "很长的风格描述。" * 2000  # 18000 chars < MAX_STYLE_DOC_CHARS
        character_id = _enabled_profile(style_doc=huge_doc)
        injection = ds_stub.build_injection(character_id, budget_tokens=5000)
        assert injection is not None
        assert injection["tier"] == "full"
        assert injection["tokens"] <= ds_stub.FULL_TIER_TOKENS
        assert len(injection["system"]) < len(huge_doc)

    def test_compact_picks_one_sample_per_scene(self):
        character_id = _enabled_profile()
        injection = ds_stub.build_injection(character_id, budget_tokens=400)
        assert injection is not None
        assert [m["content"] for m in injection["messages"] if m["role"] == "user"] == [
            "样例用户第0句",  # 日常
            "样例用户第1句",  # 冲突
            "样例用户第2句",  # 安慰
        ]

    def test_word_lists_union_with_speech_style_and_leave_it_untouched(self):
        character = _new_character(
            speech_style={"banned_phrases": ["首先"], "quirks": ["呀"]}
        )
        ds_stub.upsert_profile(
            character["id"],
            {"forbidden_words": ["希望"], "catchphrases": ["唔"]},
        )
        _fill_samples(character["id"], 8, reviewed=True)
        ds_stub.upsert_profile(character["id"], {"enabled": True})

        injection = ds_stub.build_injection(character["id"], budget_tokens=120)
        assert injection is not None
        assert set(injection["forbidden_words"]) == {"希望", "首先"}
        assert set(injection["catchphrases"]) == {"唔", "呀"}
        assert "希望" in injection["system"] and "首先" in injection["system"]

        # Isolated copy of the union: the character record is untouched.
        # 角色记录未被修改。
        stored = chars_stub.get(character["id"])
        assert stored["speech_style"]["banned_phrases"] == ["首先"]
        assert stored["speech_style"]["quirks"] == ["呀"]


# ---------------------------------------------------------------------------
# Review gate — AC-2
# ---------------------------------------------------------------------------


class TestReviewGate:
    def test_enable_without_reviewed_samples_is_400(self, client, auth_headers):
        character = _new_character()
        response = client.put(
            f"/v1/xijian/characters/{character['id']}/dialogue-style",
            headers=auth_headers,
            json={"style_doc": "短句。", "enabled": True},
        )
        assert response.status_code == 400
        body = response.get_json()
        assert body["error"]["code"] == "insufficient_samples"
        assert body["error"]["param"] == "enabled"

    def test_seven_reviewed_is_still_400_then_eighth_enables(self, client, auth_headers):
        character = _new_character()
        cid = character["id"]
        samples = []
        for index in range(8):
            created = client.post(
                f"/v1/xijian/characters/{cid}/dialogue-style/samples",
                headers=auth_headers,
                json={
                    "user": f"问{index}",
                    "assistant": f"答{index}",
                    "scene": _SCENES[index % len(_SCENES)],
                    "reviewed": index < 7,
                },
            )
            assert created.status_code == 201
            samples.append(created.get_json())

        blocked = client.put(
            f"/v1/xijian/characters/{cid}/dialogue-style",
            headers=auth_headers,
            json={"enabled": True},
        )
        assert blocked.status_code == 400
        assert blocked.get_json()["error"]["code"] == "insufficient_samples"

        review = client.patch(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples/{samples[-1]['id']}",
            headers=auth_headers,
            json={"reviewed": True},
        )
        assert review.status_code == 200
        assert review.get_json()["reviewed"] is True

        enabled = client.put(
            f"/v1/xijian/characters/{cid}/dialogue-style",
            headers=auth_headers,
            json={"enabled": True},
        )
        assert enabled.status_code == 200
        assert enabled.get_json()["enabled"] is True

    def test_unreviewing_a_needed_sample_is_rejected(self):
        character_id = _enabled_profile()
        sample = ds_stub.list_samples(character_id, reviewed=True)[0]
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.update_sample(character_id, sample["id"], reviewed=False)
        assert excinfo.value.code == "insufficient_samples"
        # The sample is still reviewed and still present.
        # 样例仍是已 review 状态且仍然存在。
        fresh = ds_stub.list_samples(character_id, reviewed=True)
        assert any(item["id"] == sample["id"] for item in fresh)

    def test_deleting_a_needed_sample_is_rejected(self):
        character_id = _enabled_profile()
        sample = ds_stub.list_samples(character_id, reviewed=True)[0]
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.delete_sample(character_id, sample["id"])
        assert excinfo.value.code == "insufficient_samples"
        assert any(
            item["id"] == sample["id"]
            for item in ds_stub.list_samples(character_id, reviewed=True)
        )


# ---------------------------------------------------------------------------
# HTTP CRUD
# ---------------------------------------------------------------------------


class TestDialogueStyleRoutes:
    def test_get_returns_blank_shape_before_configuration(self, client, auth_headers):
        character = _new_character()
        response = client.get(
            f"/v1/xijian/characters/{character['id']}/dialogue-style",
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.get_json()
        assert body["character_id"] == character["id"]
        assert body["style_doc"] == ""
        assert body["forbidden_words"] == []
        assert body["catchphrases"] == []
        assert body["samples"] == []
        assert body["min_samples"] == ds_stub.DEFAULT_MIN_SAMPLES
        assert body["enabled"] is False

    def test_profile_and_sample_crud(self, client, auth_headers):
        character = _new_character()
        cid = character["id"]

        put = client.put(
            f"/v1/xijian/characters/{cid}/dialogue-style",
            headers=auth_headers,
            json={
                "style_doc": "说话像朋友，句子短。",
                "forbidden_words": ["希望", "首先"],
                "catchphrases": ["唔"],
            },
        )
        assert put.status_code == 200
        assert put.get_json()["forbidden_words"] == ["希望", "首先"]

        created = client.post(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples",
            headers=auth_headers,
            json={"user": "在吗", "assistant": "在。", "scene": "日常"},
        )
        assert created.status_code == 201
        sample = created.get_json()
        assert sample["id"].startswith("dgs_")
        assert sample["reviewed"] is False

        listed = client.get(
            f"/v1/xijian/characters/{cid}/dialogue-style", headers=auth_headers
        ).get_json()
        assert [item["id"] for item in listed["samples"]] == [sample["id"]]

        patched = client.patch(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples/{sample['id']}",
            headers=auth_headers,
            json={"reviewed": True, "scene": "冲突"},
        )
        assert patched.status_code == 200
        assert patched.get_json()["reviewed"] is True
        assert patched.get_json()["scene"] == "冲突"

        deleted = client.delete(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples/{sample['id']}",
            headers=auth_headers,
        )
        assert deleted.status_code == 204
        assert client.get(
            f"/v1/xijian/characters/{cid}/dialogue-style", headers=auth_headers
        ).get_json()["samples"] == []

    def test_unknown_sample_is_404(self, client, auth_headers):
        character = _new_character()
        cid = character["id"]
        patched = client.patch(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples/dgs_missing",
            headers=auth_headers,
            json={"reviewed": True},
        )
        assert patched.status_code == 404
        assert patched.get_json()["error"]["code"] == "sample_not_found"
        deleted = client.delete(
            f"/v1/xijian/characters/{cid}/dialogue-style/samples/dgs_missing",
            headers=auth_headers,
        )
        assert deleted.status_code == 404

    def test_unknown_character_is_404(self, client, auth_headers):
        response = client.get(
            "/v1/xijian/characters/char_missing/dialogue-style", headers=auth_headers
        )
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "character_not_found"


# ---------------------------------------------------------------------------
# Generation — mock backend
# ---------------------------------------------------------------------------


class TestGenerateSamples:
    def test_generate_returns_eight_unreviewed_samples(self):
        character = _new_character()
        cid = character["id"]

        generated = ds_stub.generate_samples(
            cid, complete=lambda messages: _json_samples(8)
        )
        assert len(generated) == 8
        assert all(sample["reviewed"] is False for sample in generated)
        assert all(sample["id"].startswith("dgs_") for sample in generated)
        stored = ds_stub.list_samples(cid)
        assert len(stored) == 8

        # Unreviewed samples cannot be enabled / injected yet (AC-2).
        # 未 review 的样例还不能启用 / 注入 (AC-2)。
        assert ds_stub.build_injection(cid, budget_tokens=5000) is None
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.upsert_profile(cid, {"enabled": True})
        assert excinfo.value.code == "insufficient_samples"

    def test_generate_rejects_non_json_without_writing_placeholders(self):
        character = _new_character()
        cid = character["id"]
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.generate_samples(cid, complete=lambda messages: "抱歉，我不确定。")
        assert excinfo.value.code == "generation_failed"
        assert ds_stub.list_samples(cid) == []
        assert ds_stub.get_profile(cid) is None

    def test_generate_rejects_short_json_array(self):
        character = _new_character()
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.generate_samples(
                character["id"], complete=lambda messages: _json_samples(3)
            )
        assert excinfo.value.code == "generation_failed"

    def test_generate_route_uses_chat_backend(self, client, auth_headers, monkeypatch):
        character = _new_character()
        cid = character["id"]

        def fake_complete(messages, **kwargs):
            return _oai_response("```json\n" + _json_samples(8) + "\n```")

        monkeypatch.setattr(chat_stub, "complete", fake_complete)

        response = client.post(
            f"/v1/xijian/characters/{cid}/dialogue-style/generate",
            headers=auth_headers,
            json={},
        )
        assert response.status_code == 200
        body = response.get_json()
        assert body["object"] == "list"
        assert len(body["data"]) == 8
        assert all(sample["reviewed"] is False for sample in body["data"])
        assert len(ds_stub.list_samples(cid)) == 8

    def test_generate_reports_backend_unavailable(self, client, auth_headers, monkeypatch):
        character = _new_character()
        cid = character["id"]

        def exploding_complete(messages, **kwargs):
            raise RuntimeError("backend down")

        monkeypatch.setattr(chat_stub, "complete", exploding_complete)

        response = client.post(
            f"/v1/xijian/characters/{cid}/dialogue-style/generate",
            headers=auth_headers,
            json={},
        )
        assert response.status_code == 503
        assert response.get_json()["error"]["code"] == "generation_unavailable"
        assert ds_stub.list_samples(cid) == []


# ---------------------------------------------------------------------------
# Chat 管线注入
# ---------------------------------------------------------------------------


def _capture_tools_pipeline(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Replace ``_run_tools_pipeline`` with a recorder.
    用记录器替换 ``_run_tools_pipeline``。"""
    captured: dict = {}

    def fake_pipeline(backend, messages, **kwargs):
        captured["messages"] = [dict(message) for message in messages]
        return _oai_response("工具管线回复")

    monkeypatch.setattr(chat_stub, "_run_tools_pipeline", fake_pipeline)
    return captured


def _capture_recall_pipeline(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Replace ``_run_recall_pipeline`` with a recorder.
    用记录器替换 ``_run_recall_pipeline``。"""
    captured: dict = {}

    def fake_pipeline(backend, messages, **kwargs):
        captured["messages"] = [dict(message) for message in messages]
        return _oai_response("召回管线回复")

    monkeypatch.setattr(chat_stub, "_run_recall_pipeline", fake_pipeline)
    return captured


def _patch_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the input-safety AI review so a fake backend isn't called twice.
    跳过输入安全审查，避免假后端被第二次调用。"""
    monkeypatch.setattr(
        chat_stub,
        "_check_input_safety",
        lambda backend, messages, character_id=None: None,
    )


class TestChatPipelineInjection:
    def test_plain_pipeline_gets_style_doc_and_sample_pairs(self, monkeypatch):
        character_id = _enabled_profile()
        backend = _CapturingBackend()
        monkeypatch.setattr(chat_stub, "_resolve_backend_for", lambda model: backend)
        _patch_safety(monkeypatch)

        response = chat_stub.complete(
            [{"role": "user", "content": "真实用户消息"}],
            model="capture",
            xijian={"character_id": character_id},
        )
        assert response["choices"][0]["message"]["content"] == "好的"

        prompt = backend.prompts[-1]
        assert prompt[0]["role"] == "system"
        assert "对话风格参考" in prompt[0]["content"]
        assert "小隙" in prompt[0]["content"]  # character context block
        assert prompt[1] == {"role": "user", "content": "样例用户第0句"}
        assert prompt[2] == {"role": "assistant", "content": "样例角色第0句"}
        assert prompt[-1] == {"role": "user", "content": "真实用户消息"}

    def test_disabled_profile_adds_neither_block_nor_pairs(self, monkeypatch):
        character = _new_character()
        ds_stub.upsert_profile(
            character["id"], {"style_doc": "禁用中的风格文档。", "enabled": False}
        )
        _fill_samples(character["id"], 8, reviewed=True)

        backend = _CapturingBackend()
        monkeypatch.setattr(chat_stub, "_resolve_backend_for", lambda model: backend)
        _patch_safety(monkeypatch)

        chat_stub.complete(
            [{"role": "user", "content": "真实用户消息"}],
            model="capture",
            xijian={"character_id": character["id"]},
        )
        prompt = backend.prompts[-1]
        assert "对话风格参考" not in prompt[0]["content"]
        assert "禁用中的风格文档。" not in prompt[0]["content"]
        assert all("样例用户第0句" not in str(message) for message in prompt)
        assert [message["role"] for message in prompt] == ["system", "user"]
        assert prompt[-1]["content"] == "真实用户消息"

    def test_tools_pipeline_gets_character_layer(self, monkeypatch):
        character_id = _enabled_profile()
        captured = _capture_tools_pipeline(monkeypatch)
        backend = _CapturingBackend()
        monkeypatch.setattr(chat_stub, "_resolve_backend_for", lambda model: backend)
        _patch_safety(monkeypatch)

        response = chat_stub.complete(
            [{"role": "user", "content": "真实用户消息"}],
            model="capture",
            xijian={"character_id": character_id, "tools": {"enabled": True}},
        )
        assert response["choices"][0]["message"]["content"] == "工具管线回复"
        prompt = captured["messages"]
        assert prompt[0]["role"] == "system"
        assert "对话风格参考" in prompt[0]["content"]
        assert prompt[1] == {"role": "user", "content": "样例用户第0句"}
        assert prompt[2] == {"role": "assistant", "content": "样例角色第0句"}

    def test_recall_pipeline_gets_character_layer(self, monkeypatch):
        character_id = _enabled_profile()
        captured = _capture_recall_pipeline(monkeypatch)
        backend = _CapturingBackend()
        monkeypatch.setattr(chat_stub, "_resolve_backend_for", lambda model: backend)
        _patch_safety(monkeypatch)

        response = chat_stub.complete(
            [{"role": "user", "content": "真实用户消息"}],
            model="capture",
            xijian={
                "character_id": character_id,
                "recall": {"enabled": True, "audit": False},
            },
        )
        assert response["choices"][0]["message"]["content"] == "召回管线回复"
        prompt = captured["messages"]
        assert prompt[0]["role"] == "system"
        assert "对话风格参考" in prompt[0]["content"]
        assert prompt[1] == {"role": "user", "content": "样例用户第0句"}


# ---------------------------------------------------------------------------
# 模块级辅助
# ---------------------------------------------------------------------------


class TestModuleHelpers:
    def test_seed_default_creates_disabled_profile_without_samples(self):
        character = _new_character()
        seeded = ds_stub.seed_default(character["id"])
        assert seeded is not None
        assert seeded["enabled"] is False
        assert seeded["samples"] == []
        assert "小隙" in seeded["style_doc"]
        # Idempotent — second call returns the same stored record.
        # 幂等 —— 第二次调用返回同一份已存记录。
        again = ds_stub.seed_default(character["id"])
        assert again["updated_at"] == seeded["updated_at"]

    def test_estimate_tokens_matches_memory_style(self):
        assert ds_stub.estimate_tokens("") == 0
        assert ds_stub.estimate_tokens("abcd") == 1
        assert ds_stub.estimate_tokens("abcde") == 2

    def test_upsert_validates_word_lists_and_min_samples(self):
        character = _new_character()
        cid = character["id"]
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.upsert_profile(cid, {"forbidden_words": "不是列表"})
        assert excinfo.value.code == "invalid_forbidden_words"
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.upsert_profile(cid, {"min_samples": 0})
        assert excinfo.value.code == "invalid_min_samples"
        with pytest.raises(ds_stub.DialogueStyleError) as excinfo:
            ds_stub.upsert_profile(cid, {"enabled": "yes"})
        assert excinfo.value.code == "invalid_enabled"
