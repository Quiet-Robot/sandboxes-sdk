"""Sandbox tokens: sbx.tokens and `qr token`, against a client that records each call."""

from __future__ import annotations

import datetime

import pytest

from quietrobot_sandboxes import cli
from quietrobot_sandboxes.client import Sandbox

TOKEN = {"id": "sbt_1", "token": "qr_sbt_x", "allow": ["terminal"], "origins": ["https://a.example"], "status": "active", "expiresAt": "2026-12-23T12:00:00Z"}


class _Client:
    calls: list = []

    def __init__(self, *_a, **_k) -> None:
        pass

    def get(self, sid: str) -> Sandbox:
        return Sandbox(self, {"id": sid, "status": "running"})

    def request(self, method: str, path: str, body=None):
        _Client.calls.append((method, path, body))
        return {"tokens": [TOKEN]} if method == "GET" else TOKEN


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    _Client.calls = []
    monkeypatch.setattr(cli, "Sandboxes", _Client)


T = "/sandboxes/sbx_1/tokens"


def test_library() -> None:
    tokens = _Client().get("sbx_1").tokens
    tokens.create(["output"], ["https://a.example"], executions=["exe_1"], expires_at=datetime.datetime(2026, 12, 24))
    assert tokens.list() == [TOKEN]
    tokens.extend("sbt_1")
    tokens.revoke("sbt_1")
    assert [c[:2] for c in _Client.calls] == [("POST", T), ("GET", T), ("PATCH", f"{T}/sbt_1"), ("DELETE", f"{T}/sbt_1")]
    assert _Client.calls[0][2]["executions"] == ["exe_1"]
    assert _Client.calls[0][2]["expiresAt"].startswith("2026-12-24T00:00:00")
    assert _Client.calls[2][2] == {}


def test_cli(capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["token", "create", "sbx_1", "--allow", "terminal", "--allow", "files:read", "--origin", "https://a.example", "--expires", "1h"]) == 0
    assert _Client.calls[-1] == ("POST", T, {"allow": ["terminal", "files:read"], "origins": ["https://a.example"], "expiresIn": "1h"})
    assert capsys.readouterr().out.startswith("qr_sbt_x\n")
    assert cli.main(["token", "ls", "sbx_1"]) == 0
    assert "qr_sbt_x" not in capsys.readouterr().out
    assert cli.main(["token", "extend", "sbx_1", "sbt_1", "--expires", "2h"]) == 0
    assert cli.main(["token", "revoke", "sbx_1", "sbt_1"]) == 0
    assert _Client.calls[-1][:2] == ("DELETE", f"{T}/sbt_1")
