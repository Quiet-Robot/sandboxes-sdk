"""Signed file links: files.link, qr file-link, and E2B's download_url and upload_url."""

import asyncio
import datetime as dt
from typing import Any, Dict, List

import pytest

from quietrobot_sandboxes import SandboxesError, cli, client, e2b


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> List[Dict[str, Any]]:
    """What each files/links call sent."""
    monkeypatch.setenv("QR_API_KEY", "qr_live_test")
    sent: List[Dict[str, Any]] = []

    def request(self: Any, method: str, path: str, body: Any = None, *_: Any, **__: Any) -> Any:
        if path.endswith("/files/links"):
            assert (method, path) == ("POST", "/sandboxes/sbx_1/files/links")
            sent.append(body)
            if body.get("expiresIn") == 999_999:
                raise SandboxesError(400, "invalid_request", "A file link can last at most 7 days")
            return {"url": "https://files.example.dev/t", "path": body["path"], "access": body["access"], "expiresAt": "2026-12-24T00:00:00.000Z"}
        return {"id": "sbx_1", "status": "running", "template": "base", "metadata": {}}

    monkeypatch.setattr(client.Sandboxes, "request", request)
    return sent


def test_link(asked: List[Dict[str, Any]]) -> None:
    files = client.Sandboxes().get("sbx_1").files
    assert files.link("a b.txt")["url"] == "https://files.example.dev/t"
    at = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)
    files.link("up/", "write", expires_in="30m")
    files.link("a", expires_at=at)
    assert asked == [{"path": "a b.txt", "access": "read"}, {"path": "up/", "access": "write", "expiresIn": "30m"}, {"path": "a", "access": "read", "expiresAt": client._iso(at)}]


def test_the_command(asked: List[Dict[str, Any]], capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["file-link", "sbx_1", "a.txt"]) == 0
    assert capsys.readouterr().out.splitlines() == ["https://files.example.dev/t", "Expires 2026-12-24T00:00:00.000Z"]
    assert cli.main(["file-link", "sbx_1", "a.txt", "--upload", "--expires", "7d"]) == 0
    assert asked == [{"path": "a.txt", "access": "read", "expiresIn": "1h"}, {"path": "a.txt", "access": "write", "expiresIn": "7d"}]


def test_e2b_names(asked: List[Dict[str, Any]]) -> None:
    sbx = e2b.Sandbox.connect("sbx_1")
    assert sbx.download_url("a.txt") == "https://files.example.dev/t"
    sbx.upload_url("a.txt", user="user", use_signature_expiration=600)
    sbx.download_url("a.txt", use_signature_expiration=10)
    assert asked[:2] == [{"path": "a.txt", "access": "read", "expiresIn": "24h"}, {"path": "a.txt", "access": "write", "expiresIn": 600}]
    left = dt.datetime.fromisoformat(asked[2]["expiresAt"].replace("Z", "+00:00")) - dt.datetime.now(dt.timezone.utc)
    assert 0 < left.total_seconds() <= 10, "a link of seconds isn't stretched to a minute"
    sbx.upload_url()
    assert asked[3]["path"] == "./", "a form's file, in the home folder"
    with pytest.raises(e2b.InvalidArgumentException, match="not as root"):
        sbx.download_url("a.txt", user="root")
    with pytest.raises(e2b.InvalidArgumentException, match="7 days"):
        sbx.download_url("a.txt", use_signature_expiration=999_999)


def test_async_ones_are_not_awaited(asked: List[Dict[str, Any]]) -> None:
    async def go() -> None:
        sbx = await e2b.AsyncSandbox.connect("sbx_1")
        assert sbx.download_url("a") == sbx.upload_url("b") == "https://files.example.dev/t"

    asyncio.run(go())
    assert [b["access"] for b in asked] == ["read", "write"]
