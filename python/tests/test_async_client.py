"""The async client: written from client.py, awaiting the same calls, with async objects in its answers."""

import asyncio
import inspect
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, List

import pytest

from quietrobot_sandboxes import AsyncSandbox, AsyncSandboxes, SandboxesError, aio, client

ROOT = Path(__file__).resolve().parents[2]
DONE = {"id": "exe_1", "cmd": "x", "status": "completed", "exitCode": 0, "stdout": "ok", "stderr": ""}


@pytest.mark.skipif(not (ROOT / "scripts/async-client.py").exists() or sys.version_info < (3, 10), reason="needs the repository and Python 3.10")
def test_it_is_what_the_script_writes() -> None:
    check = subprocess.run([sys.executable, str(ROOT / "scripts/async-client.py"), "--check"], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr


def test_every_call_has_the_same_parameters() -> None:
    for sync, twin in aio._TWINS.items():
        for name, member in vars(sync).items():
            if name.startswith("_") or not callable(member):
                continue
            ours, theirs = inspect.signature(member).parameters, inspect.signature(vars(twin)[name]).parameters
            assert [(p.name, p.kind, p.default) for p in ours.values()] == [(p.name, p.kind, p.default) for p in theirs.values()], f"{sync.__name__}.{name}"


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> List[Any]:
    seen: List[Any] = []

    def request(self: Any, method: str, path: str, body: Any = None, **_: Any) -> Any:
        seen.append((method, path))
        if path.endswith("/exec"):
            return dict(DONE, status="running" if body.get("background") else "completed")
        if "/output" in path:
            return {"out": 1, "err": 0, "stdout": "o", "done": True, "exitCode": 0}
        if "/messages?" in path:
            return {"messages": [{"seq": 1}, {"seq": 2}], "next": 2}
        if path.startswith("/executions/"):
            return DONE
        if path == "/sandboxes/sbx_none":
            raise SandboxesError(404, "not_found", "Sandbox not found")
        return {"id": "sbx_1", "status": "running", "sandboxes": [{"id": "sbx_2", "status": "running"}], "errors": []}

    monkeypatch.setattr(client.Sandboxes, "request", request)
    return seen


def test_a_whole_run(calls: List[Any]) -> None:
    async def main() -> None:
        got: List[Any] = []

        async def on_stdout(data: str) -> None:
            got.append((data, threading.current_thread() is threading.main_thread()))

        async with AsyncSandboxes(api_key="qr_live_x") as qr:
            async with await qr.create(template="base") as sbx:
                assert isinstance(sbx, AsyncSandbox) and sbx.id == "sbx_1"
                assert (await sbx.exec("x"))["stdout"] == "ok"
                assert (await sbx.exec("x", on_stdout=on_stdout))["stdout"] == "o"
                assert [piece async for piece in await sbx.spawn("x")] == [("stdout", "o")]
                copies = await sbx.clone(1)
                assert isinstance(copies["sandboxes"][0], AsyncSandbox) and copies["errors"] == []
            assert calls[-1] == ("DELETE", "/sandboxes/sbx_1")
            with pytest.raises(SandboxesError, match="not found"):
                await qr.get("sbx_none")
            async for message in qr.channels.listen("c"):
                assert message["seq"] == 1
                break
        assert got == [("o", True)]

    asyncio.run(asyncio.wait_for(main(), 20))
