"""A template build's output while waiting for it: each part once, also when the API has dropped a long log's start."""

from __future__ import annotations

from typing import Any

import pytest

from quietrobot_sandboxes import Sandboxes, SandboxesError, client


@pytest.fixture()
def building(monkeypatch: pytest.MonkeyPatch) -> tuple:
    long = "x" * 600
    logs = [None, "step 1\n", f"step 1\n{long}step 2\n", f"{long}step 2\nstep 3\n"]
    at = {"i": -1}

    def request(self: Any, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if path.startswith("/template-builds/"):
            return {"id": "b1", "log": logs[at["i"]]}
        at["i"] += 1
        return {"id": "t1", "name": "mine", "status": "ready", "builds": [{"id": "b1", "status": "ready" if at["i"] == len(logs) - 1 else "building"}, {"id": "b0", "status": "ready"}]}

    monkeypatch.setattr(Sandboxes, "request", request)
    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    return Sandboxes(api_key="qr_test"), long


def test_a_rebuild_gives_each_new_part_of_its_log_once(building: tuple) -> None:
    qr, long = building
    got: list = []
    assert qr.wait_for_template("mine", on_log=got.append)["status"] == "ready"
    assert got == ["step 1\n", f"{long}step 2\n", "step 3\n"]


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_a_rebuild_that_fails_raises_though_the_older_image_works(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    template = {"id": "t1", "name": "mine", "status": "ready", "builds": [{"id": "b1", "status": status, "error": "step 2 exited 1"}]}
    monkeypatch.setattr(Sandboxes, "request", lambda self, *a, **k: template)
    with pytest.raises(SandboxesError, match="step 2 exited 1") as err:
        Sandboxes(api_key="qr_test").wait_for_template("mine")
    assert err.value.code == "build_failed"


def test_a_log_that_shares_nothing_with_the_last_read_is_given_whole() -> None:
    assert client._log_added("old lines", "new lines") == "new lines"
