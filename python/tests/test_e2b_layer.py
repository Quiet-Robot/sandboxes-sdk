"""The E2B-shaped layer's time limits and errors, and what run_code says when it is stopped."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from quietrobot_sandboxes import client, e2b

DONE = {"id": "ex_1", "status": "completed", "exitCode": 0, "stdout": "ok", "stderr": ""}


def _commands(ran: list) -> e2b.Commands:
    def spawn(cmd: str, **kw: Any) -> SimpleNamespace:
        ran.append(("spawn", kw["timeout_ms"]))
        return SimpleNamespace(wait=lambda o, e: DONE)

    def run(cmd: str, **kw: Any) -> dict:
        ran.append(("exec", kw["timeout_ms"]))
        return DONE

    return e2b.Commands(SimpleNamespace(spawn=spawn, exec=run))


@pytest.mark.parametrize(("limit", "call"), [(0, ("spawn", 0)), (None, ("spawn", 0)), (5, ("exec", 5000))])
def test_a_limit_of_zero_is_no_limit_in_the_foreground(limit: Any, call: tuple) -> None:
    ran: list = []
    assert _commands(ran).run("make", timeout=limit).stdout == "ok"
    assert ran == [call]


def test_a_failed_command_says_what_it_wrote_to_stderr() -> None:
    err = e2b.CommandExitException(e2b.CommandResult(stderr="no such file", stdout="", exit_code=2))
    assert "exited with code 2" in str(err) and "no such file" in str(err)


def test_code_stopped_at_its_time_limit_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = {"status": "completed", "exitCode": 137, "stdout": "", "stderr": "", "timedOut": True}
    monkeypatch.setattr(client.Sandbox, "exec", lambda self, *a, **k: stopped)
    error = object.__new__(client.Sandbox).run_code("while True: pass")["error"]
    assert error["name"] == "TimeoutError" and error["value"].startswith("The cell ran past its 300 s limit")
