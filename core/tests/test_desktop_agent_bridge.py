"""桌宠与壁纸：Core 把激活请求转给 Agent，Agent 不在时如实报告。"""

from __future__ import annotations

import pytest

from xijian_api import agent_client
from xijian_api.stubs import characters as characters_stub
from xijian_api.stubs import state


@pytest.fixture()
def character():
    record = characters_stub.create({"display_name": "林晚", "persona_doc": "安静，画海边的灯塔。"})
    yield record
    state.characters.pop(record["id"], None)


@pytest.fixture()
def calls(monkeypatch):
    seen: dict[str, object] = {}

    def pet_show(spec):
        seen["pet_show"] = spec
        return {"shown": True, "name": spec.get("name")}

    def pet_hide():
        seen["pet_hide"] = True
        return {"shown": False}

    def set_wallpaper(path):
        seen["set_wallpaper"] = path
        return {"set": True, "path": path}

    def clear_wallpaper():
        seen["clear_wallpaper"] = True
        return {"restored": "/tmp/old.jpg"}

    monkeypatch.setattr(agent_client, "pet_show", pet_show)
    monkeypatch.setattr(agent_client, "pet_hide", pet_hide)
    monkeypatch.setattr(agent_client, "set_wallpaper", set_wallpaper)
    monkeypatch.setattr(agent_client, "clear_wallpaper", clear_wallpaper)
    return seen


def _auth(client):
    client.get("/", headers={"Accept": "text/html"})


def test_activate_pet_sends_character_name(client, character, calls):
    _auth(client)
    pet = client.post("/v1/xijian/desktop/pets", json={"character_id": character["id"]}).get_json()
    response = client.post(f"/v1/xijian/desktop/pets/{pet['id']}/activate")
    assert response.status_code == 200
    body = response.get_json()
    assert body["is_active"] is True
    assert body["desktop"]["shown"] is True
    assert calls["pet_show"]["name"] == "林晚"
    assert calls["pet_show"]["text"].startswith("安静")
    assert calls["pet_show"]["url"].startswith("http://")


def test_deactivate_pet_hides_window(client, character, calls):
    _auth(client)
    pet = client.post("/v1/xijian/desktop/pets", json={"character_id": character["id"]}).get_json()
    response = client.post(f"/v1/xijian/desktop/pets/{pet['id']}/deactivate")
    assert response.status_code == 200
    assert response.get_json()["is_active"] is False
    assert calls.get("pet_hide") is True


def test_agent_missing_is_reported(client, character, monkeypatch):
    _auth(client)
    monkeypatch.setattr(agent_client, "pet_show", lambda spec: None)
    pet = client.post("/v1/xijian/desktop/pets", json={"character_id": character["id"]}).get_json()
    body = client.post(f"/v1/xijian/desktop/pets/{pet['id']}/activate").get_json()
    assert body["desktop"]["shown"] is False
    assert body["desktop"]["reason"] == "agent_unavailable"


def test_wallpaper_requires_image_path(client, character, calls):
    _auth(client)
    wallpaper = client.post(
        "/v1/xijian/desktop/wallpapers", json={"character_id": character["id"]}
    ).get_json()
    response = client.post(f"/v1/xijian/desktop/wallpapers/{wallpaper['id']}/activate")
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "missing_image_path"
    assert "set_wallpaper" not in calls


def test_wallpaper_missing_file_is_rejected(client, character, calls):
    _auth(client)
    wallpaper = client.post(
        "/v1/xijian/desktop/wallpapers",
        json={"character_id": character["id"], "env_settings": {"image_path": "/tmp/nope-xijian.jpg"}},
    ).get_json()
    response = client.post(f"/v1/xijian/desktop/wallpapers/{wallpaper['id']}/activate")
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "image_not_found"


def test_wallpaper_activation_reaches_agent(client, character, calls, tmp_path):
    _auth(client)
    image = tmp_path / "wall.jpg"
    image.write_bytes(b"not really a jpeg, core does not decode")
    wallpaper = client.post(
        "/v1/xijian/desktop/wallpapers",
        json={"character_id": character["id"], "env_settings": {"image_path": str(image)}},
    ).get_json()
    body = client.post(f"/v1/xijian/desktop/wallpapers/{wallpaper['id']}/activate").get_json()
    assert body["is_active"] is True
    assert body["desktop"]["set"] is True
    assert calls["set_wallpaper"] == str(image)


def test_wallpaper_deactivate_restores(client, character, calls, tmp_path):
    _auth(client)
    image = tmp_path / "wall.jpg"
    image.write_bytes(b"x")
    wallpaper = client.post(
        "/v1/xijian/desktop/wallpapers",
        json={"character_id": character["id"], "env_settings": {"image_path": str(image)}},
    ).get_json()
    client.post(f"/v1/xijian/desktop/wallpapers/{wallpaper['id']}/activate")
    body = client.post(f"/v1/xijian/desktop/wallpapers/{wallpaper['id']}/deactivate").get_json()
    assert body["is_active"] is False
    assert calls.get("clear_wallpaper") is True
    assert body["desktop"]["restored"] == "/tmp/old.jpg"
