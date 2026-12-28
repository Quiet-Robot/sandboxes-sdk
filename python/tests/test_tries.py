"""One project tried several ways in the Python SDK and `qr try`, with the API's answers made up here.

    pip install -e python pytest && pytest python/tests/test_tries.py
"""

import pytest

from quietrobot_sandboxes import Sandboxes, SandboxesError
from quietrobot_sandboxes.cli import main


def way(n, status, **more):
    base = {"way": n, "status": status, "costUsd": 0.02, "agentName": "Claude Code", "direction": "Bold", "files": [], "moreFiles": 0, "siteUrl": None, "error": None}
    return {**base, **more}


def a_try(*ways, status="open"):
    return {"id": "try_1", "sandboxId": "sbx_1", "status": status, "costUsd": 0.04, "folder": "app", "task": "Redesign", "leftOut": [".env"], "ways": list(ways)}


DONE = a_try(way(1, "done", files=[{"path": "a.html"}], siteUrl="https://site.example"), way(2, "failed", error="It broke"))


@pytest.fixture
def api(monkeypatch):
    """The calls made, and the answers still to give (the last one is repeated)."""
    calls, answers = [], [{"try": DONE, "tries": [DONE], "folder": "app", "snapshotId": "snp_1"}]

    def request(self, method, path, body=None, **kw):
        sent = {k: v for k, v in (body or {}).items() if v is not None}
        calls.append((method, path, sent, kw.get("idempotency_key")))
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(Sandboxes, "request", request)
    monkeypatch.setenv("QR_API_KEY", "qr_live_test")
    return calls, answers


def test_every_call(api):
    calls, _ = api
    tries = Sandboxes().tries
    tries.start("sbx_1", "Redesign", ["Bold", {"direction": "Quiet", "agent": "codex"}], max_minutes=10, idempotency_key="k1")
    assert tries.list("sbx_1") == [DONE]
    tries.get("try_1", diff=True)
    tries.stop("try_1")
    assert tries.keep("try_1", 2, beside=True)["folder"] == "app"
    tries.close("try_1", keep_sandboxes=True)
    ways = ["Bold", {"direction": "Quiet", "agent": "codex"}]
    assert calls == [
        ("POST", "/sandboxes/sbx_1/tries", {"task": "Redesign", "ways": ways, "maxMinutes": 10}, "k1"),
        ("GET", "/sandboxes/sbx_1/tries", {}, None),
        ("GET", "/tries/try_1?diff=true", {}, None),
        ("POST", "/tries/try_1/stop", {}, None),
        ("POST", "/tries/try_1/keep", {"way": 2, "beside": True}, None),
        ("DELETE", "/tries/try_1?keepSandboxes=true", {}, None),
    ]


def test_wait(api):
    calls, answers = api
    answers[:] = [{"try": a_try(way(1, "working"))}, {"try": a_try(way(1, "waiting"))}]
    assert Sandboxes().tries.wait("try_1", poll=0)["ways"][0]["status"] == "waiting"
    assert len(calls) == 2
    answers[:] = [{"try": a_try(way(1, "working"))}]
    with pytest.raises(SandboxesError, match="still going"):
        Sandboxes().tries.wait("try_1", timeout=-1)


def test_cli_start_and_show(api, capsys):
    calls, _ = api
    assert main(["try", "start", "sbx_1", "Redesign", "--way", "Bold", "--way", "Quiet", "--agent", "claude-code", "--agent", "codex", "--wait"]) == 0
    assert calls[0][2]["ways"] == [{"direction": "Bold", "agent": "claude-code"}, {"direction": "Quiet", "agent": "codex"}]
    out = capsys.readouterr().out
    for said in ("1 file changed", "https://site.example", "It broke", ".env"):
        assert said in out
    three_ways_two_agents = ["--way", "a", "--way", "b", "--way", "c", "--agent", "codex", "--agent", "codex"]
    assert main(["try", "start", "sbx_1", "Redesign", *three_ways_two_agents]) == 2


def test_cli_keep_says_how_to_undo_and_what_to_do_on_a_clash(api, capsys):
    _, answers = api
    assert main(["try", "keep", "try_1", "1"]) == 0
    assert "qr rewind sbx_1 --snapshot snp_1" in capsys.readouterr().out
    answers[:] = [SandboxesError(409, "project_changed", "The project has changed")]
    assert main(["try", "keep", "try_1", "1"]) == 1
    assert "qr try keep try_1 1 --beside" in capsys.readouterr().err
