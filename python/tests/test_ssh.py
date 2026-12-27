"""SSH access: sbx.ssh, `qr ssh` and `qr ssh-access`, against a client that records each call and a stand-in for ssh."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from quietrobot_sandboxes import _cli_workspace, cli
from quietrobot_sandboxes.client import Sandbox, SandboxesError

MADE = {"id": "ssh_1", "token": "qr_ssh_secret", "user": "qr_ssh_secret", "host": "ssh.example.test", "port": 22, "command": "ssh qr_ssh_secret@ssh.example.test"}
ACCESS = {**MADE, "name": None, "type": "token", "status": "active", "expiresAt": "2026-12-27T12:00:00Z"}
LISTED = {**{k: v for k, v in ACCESS.items() if k not in ("token", "user")}, "command": None}
S = "/sandboxes/sbx_1/ssh"


class _Client:
    calls: list = []
    refuse: str = ""

    def __init__(self, *_a, **_k) -> None:
        pass

    def get(self, sid: str) -> Sandbox:
        return Sandbox(self, {"id": sid, "status": "running"})

    def request(self, method: str, path: str, body=None):
        _Client.calls.append((method, path, body))
        if _Client.refuse and method == "POST":
            raise SandboxesError(403, _Client.refuse, "Connecting with SSH needs a card.")
        return {"access": [LISTED]} if method == "GET" else ACCESS


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    _Client.calls, _Client.refuse = [], ""
    monkeypatch.setattr(cli, "Sandboxes", _Client)


def _fake_ssh(folder: Path, monkeypatch: pytest.MonkeyPatch, code: int = 0) -> Path:
    """An ssh that writes down its arguments and config, and the config's mode."""
    seen = folder / "seen"
    ssh = folder / "ssh"
    ssh.write_text(f'#!/bin/sh\necho "$@" > {seen}\nls -l "$2" >> {seen}\ncat "$2" >> {seen}\nexit {code}\n')
    ssh.chmod(ssh.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return seen


def test_library() -> None:
    ssh = _Client().get("sbx_1").ssh
    assert ssh.create()["token"] == "qr_ssh_secret"
    ssh.create(public_key="ssh-ed25519 AAAA", name="ci", expires_in="7d")
    assert ssh.list() == [LISTED]
    ssh.revoke("ssh_1")
    assert _Client.calls == [
        ("POST", S, {}),
        ("POST", S, {"publicKey": "ssh-ed25519 AAAA", "name": "ci", "expiresIn": "7d"}),
        ("GET", S, None),
        ("DELETE", f"{S}/ssh_1", None),
    ]


@pytest.mark.skipif(os.name == "nt", reason="the stand-in for ssh is a shell script")
def test_qr_ssh_runs_ssh_and_revokes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _fake_ssh(tmp_path, monkeypatch, code=7)
    assert cli.main(["ssh", "sbx_1", "-L", "3000:localhost:3000", "uname", "-a"]) == 7
    args, mode, *config = seen.read_text().splitlines()
    assert args.endswith("sbx_1 -L 3000:localhost:3000 uname -a")
    assert "qr_ssh_" not in args, "the token is in the process list"
    assert mode.startswith("-rw-------")
    assert config[:4] == ["Host sbx_1", "  HostName ssh.example.test", "  Port 22", "  User qr_ssh_secret"]
    assert not os.path.exists(args.split()[1]), "the config with the token is left behind"
    assert [c[:2] for c in _Client.calls] == [("POST", S), ("DELETE", f"{S}/ssh_1")]


@pytest.mark.skipif(os.name == "nt", reason="the stand-in for ssh is a shell script")
def test_qr_ssh_without_ssh_on_the_account_opens_a_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    _fake_ssh(tmp_path, monkeypatch)
    opened = []
    monkeypatch.setattr(_cli_workspace, "cmd_shell", lambda _qr, a: opened.append(a.id) or 0)
    _Client.refuse = "plan_limit"
    assert cli.main(["ssh", "sbx_1"]) == 0
    assert opened == ["sbx_1"]
    assert "needs a card" in capsys.readouterr().err
    # What only ssh can do isn't silently left out.
    assert cli.main(["ssh", "sbx_1", "-L", "3000:localhost:3000"]) != 0
    assert opened == ["sbx_1"]


def test_qr_ssh_access(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    key = tmp_path / "id.pub"
    key.write_text("ssh-ed25519 AAAA me@home\n")
    assert cli.main(["ssh-access", "create", "sbx_1", "--public-key", str(key), "--expires", "7d"]) == 0
    assert _Client.calls[-1] == ("POST", S, {"publicKey": "ssh-ed25519 AAAA me@home\n", "expiresIn": "7d"})
    assert capsys.readouterr().out.startswith("ssh qr_ssh_secret@ssh.example.test\n")
    assert cli.main(["ssh-access", "ls", "sbx_1"]) == 0
    assert "qr_ssh_" not in capsys.readouterr().out
    assert cli.main(["ssh-access", "revoke", "sbx_1", "ssh_1"]) == 0
    assert _Client.calls[-1][:2] == ("DELETE", f"{S}/ssh_1")
