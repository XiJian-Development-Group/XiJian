"""Core 自持：token 自置与 ``xijian`` 命令行的离线行为。

这里不碰 launchd，也不启动服务器。
"""

from __future__ import annotations

import os

from xijian_api import auth, cli


class _Config:
    testing = False
    dev = False
    keep_token_file = True


def test_token_is_provisioned_once_and_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("XIJIAN_TOKEN_FILE", raising=False)
    auth.reset_for_testing()

    token = auth.setup_token(_Config())
    token_file = tmp_path / "tmp" / "xijian.token"

    assert token_file.is_file()
    assert token_file.read_text(encoding="utf-8").strip() == token
    assert (token_file.stat().st_mode & 0o777) == 0o600

    # 再启动一次（模拟 launchd 重启）应读回同一个 token，而不是换一个新的。
    auth.reset_for_testing()
    again = auth.setup_token(_Config())
    assert again == token


def test_cli_status_without_discovery(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XIJIAN_DATA_DIR", str(tmp_path))
    code = cli.dispatch(["status"])
    out = capsys.readouterr().out
    assert code == 1
    assert "未运行" in out


def test_cli_version(capsys):
    assert cli.dispatch(["version"]) == 0
    assert "xijian" in capsys.readouterr().out


def test_cli_logs_without_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "LOG_FILE", tmp_path / "missing.log")
    assert cli.dispatch(["logs"]) == 1
    assert "还没有日志" in capsys.readouterr().out


def test_cli_unknown_command(capsys):
    assert cli.dispatch(["nope"]) == 2
