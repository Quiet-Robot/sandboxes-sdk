"""Agent Preview: preview_command asks for the command with preview: true and waits for the report, never for the approval.

    pip install -e python pytest && pytest python/tests
"""

from typing import Any, List

import pytest

from quietrobot_sandboxes import Sandboxes, SandboxesError
from quietrobot_sandboxes._cli_account import preview_text
from quietrobot_sandboxes.client import Sandbox


def _preview(status: str) -> dict:
    items = [{"path": "/w/a", "change": "deleted", "type": "file"}, {"path": "/w/b\x1b[2J", "change": "modified", "type": "file", "linesAdded": 1, "linesRemoved": 2}]
    ready = {
        "verdict": "unclear",
        "headline": "Deletes 1 file and changes 1 file, and maybe more.",
        "outOfDate": True,
        "report": {"unclear": ["It tried to reach the network.", "No file \x1b]0;x\x07"], "notes": ["It used root on the copy.", "Changes .git/hooks/\x1b[1A"], "files": {"items": items}},
    }
    return {"preview": {"executionId": "exe_1", "status": status, "error": None, **(ready if status == "ready" else {})}}


def _client(monkeypatch: pytest.MonkeyPatch, answers: List[Any]) -> Any:
    qr, calls = Sandboxes(api_key="qr_live_x", base_url="https://fake.test"), []

    def request(method: str, path: str, body: Any = None, **_: Any) -> Any:
        calls.append((method, path, body))
        if path.endswith("/exec"):
            return {"id": "exe_1", "status": "pending_approval"}
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(qr, "request", request)
    monkeypatch.setattr("quietrobot_sandboxes.client.time.sleep", lambda _: None)
    return qr, calls


def test_a_command_is_asked_for_with_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    qr, calls = _client(monkeypatch, [SandboxesError(404, "no_preview", "none"), _preview("running"), _preview("ready")])
    r = Sandbox(qr, {"id": "sbx_1", "status": "running"}).preview_command("rm -rf build")
    assert r["execution"]["status"] == "pending_approval"
    assert r["preview"]["verdict"] == "unclear"
    assert calls[0][:2] == ("POST", "/sandboxes/sbx_1/exec")
    assert calls[0][2]["preview"] is True and calls[0][2]["cmd"] == "rm -rf build"
    assert [c[:2] for c in calls[1:]] == [("GET", "/executions/exe_1/preview")] * 3


def test_a_refusal_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    qr, _ = _client(monkeypatch, [SandboxesError(403, "plan_limit", "Agent Preview is on Pro")])
    with pytest.raises(SandboxesError) as e:
        qr.preview_execution("exe_1")
    assert e.value.code == "plan_limit"


def test_the_text_says_why_it_is_unclear_and_shows_odd_names_safely() -> None:
    text = preview_text(_preview("ready")["preview"])
    assert text.startswith("UNCLEAR: Deletes 1 file")
    assert "Preview it again before you decide" in text
    assert "? It tried to reach the network." in text
    assert "- /w/a" in text and "+1 -2" in text
    assert "\x1b" not in text and "\x07" not in text
    assert "! Changes .git/hooks/\\x1b[1A" in text
    assert preview_text(None) == "The preview hasn't started yet."
