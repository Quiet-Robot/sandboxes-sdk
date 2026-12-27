"""The E2B-shaped layer: what it asks the API for, the errors it raises, and its async half."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import threading
import time
from typing import Any, Dict, List

import pytest

from quietrobot_sandboxes import client, e2b, e2b_desktop
from quietrobot_sandboxes.e2b import AsyncSandbox, Sandbox

DONE = {"id": "exe_1", "cmd": "x", "status": "completed", "exitCode": 0, "stdout": "ok", "stderr": ""}

# How the layer runs something as root, the template's PATH kept.
ROOT = 'sudo -E PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"'


class Api:
    """Stands in for the API: `answers` by command, everything else as a running sandbox would say it."""

    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.answers: Dict[str, Any] = {}
        self.output: List[Dict[str, Any]] = []
        self.status = "running"
        self.ports: List[Dict[str, Any]] = []
        self.timeout: Any = None
        self.lock = threading.Lock()

    @property
    def commands(self) -> List[str]:
        return [body["cmd"] for method, path, body in self.calls if path.endswith("/exec")]

    @property
    def created(self) -> Dict[str, Any]:
        return next(body for method, path, body in self.calls if (method, path) == ("POST", "/sandboxes"))

    def info(self, **more: Any) -> Dict[str, Any]:
        at = "2026-12-23T10:00:00.000Z"
        return {"id": "sbx_1", "status": self.status, "template": "base", "createdAt": at, "deadlineAt": at, "cpus": 1, "memoryMb": 2048, **more}

    def __call__(self, _client: Any, method: str, path: str, body: Any = None, **kw: Any) -> Any:
        sent = {k: v for k, v in body.items() if v is not None} if isinstance(body, dict) else body
        with self.lock:
            self.calls.append((method, path, sent))
            self.timeout = kw.get("timeout")
        if path.endswith("/exec"):
            answer = self.answers.get(sent["cmd"], DONE)
            if isinstance(answer, Exception):
                raise answer
            return dict(answer, status="running") if sent.get("background") else answer
        if "/output" in path:
            return self.output.pop(0) if self.output else {"out": 0, "err": 0, "done": True, "exitCode": 0}
        if path.endswith("/terminal"):
            return dict(DONE, status="running")
        if path.startswith("/executions/"):
            return DONE
        if path.startswith("/sandboxes?"):
            return {"sandboxes": [self.info(id=f"sbx_{i}") for i in range(3)]}
        if path.endswith("/ports"):
            return {"ports": (sent or {}).get("ports", self.ports)}
        if "/files" in path and method == "GET":
            raise client.SandboxesError(404, "file_error", "open /home/sandbox/x: no such file or directory")
        if "/files" in path:
            return b'{"path": "/home/sandbox/x", "bytes": 1}'
        return self.info()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    fake = Api()
    monkeypatch.setenv("QR_API_KEY", "qr_live_x")
    monkeypatch.delenv("E2B_API_KEY", raising=False)
    monkeypatch.setattr(client.Sandboxes, "request", lambda self, *a, **k: fake(self, *a, **k))
    return fake


# -- starting one ------------------------------------------------------------


@pytest.mark.parametrize(
    ("template", "sent"),
    [
        (None, {}),
        ("base", {"template": "base"}),
        ("code-interpreter-v1", {"template": "code-interpreter"}),
        ("my-own", {"template": "my-own"}),
        ("snp_abc", {"snapshotId": "snp_abc"}),
        ("dsk_abc", {"snapshotId": "dsk_abc"}),
    ],
)
def test_a_template_name_reaches_the_api(api: Api, template: Any, sent: dict) -> None:
    Sandbox.create(template)
    assert {k: v for k, v in api.created.items() if k in ("template", "snapshotId")} == sent


def test_a_template_that_does_not_exist_is_an_error(monkeypatch: pytest.MonkeyPatch, api: Api) -> None:
    def refuse(self: Any, *a: Any, **k: Any) -> None:
        raise client.SandboxesError(400, "invalid_request", "Unknown template. Use one of: base")

    monkeypatch.setattr(client.Sandboxes, "request", refuse)
    for name in (e2b.TemplateNotFoundException, e2b.NotFoundException):  # older E2B programs catch the second
        with pytest.raises(name, match="Unknown template"):
            Sandbox.create("theirs")


@pytest.mark.parametrize(
    ("options", "egress"),
    [
        ({}, None),
        ({"allow_internet_access": True}, {"mode": "open"}),
        ({"allow_internet_access": False}, {"mode": "deny"}),
        ({"network": {"deny_out": [e2b.ALL_TRAFFIC], "allow_out": ["pypi.org"]}}, {"mode": "allowlist", "allow": ["pypi.org"]}),
        ({"network": {"deny_out": ["evil.example"]}}, {"mode": "open", "deny": ["evil.example"]}),
    ],
)
def test_network_options_become_egress_rules(api: Api, options: dict, egress: Any) -> None:
    Sandbox.create(**options)
    assert api.created.get("egress") == egress


@pytest.mark.parametrize(
    ("lifecycle", "deleted"),
    [
        (None, False),
        ({"on_timeout": "pause"}, False),
        ({"on_timeout": {"action": "pause"}}, False),
        ({"on_timeout": "kill"}, True),
        ({"on_timeout": {"action": "kill"}}, True),
    ],
)
def test_only_kill_deletes_a_sandbox_when_its_time_is_up(api: Api, lifecycle: Any, deleted: bool) -> None:
    Sandbox.create(lifecycle=lifecycle)
    assert api.created.get("ephemeral", False) is deleted


RUNNING_RULES = [
    ({"deny_out": [e2b.ALL_TRAFFIC]}, {"mode": "deny", "allow": [], "deny": []}),
    ({"allow_internet_access": False}, {"mode": "deny", "allow": [], "deny": []}),
    ({"deny_out": [e2b.ALL_TRAFFIC], "allow_out": ["pypi.org"]}, {"mode": "allowlist", "allow": ["pypi.org"], "deny": []}),
    ({"deny_out": ["evil.example"]}, {"mode": "open", "allow": [], "deny": ["evil.example"]}),
    ({}, {"mode": "open", "allow": [], "deny": []}),
]


@pytest.mark.parametrize(("network", "rules"), RUNNING_RULES)
def test_a_running_sandboxs_network_is_changed_as_asked(api: Api, network: dict, rules: dict) -> None:
    async def main() -> None:
        await (await AsyncSandbox.create()).update_network(network)

    Sandbox().update_network(network)
    _run(main)
    assert [b for _, path, b in api.calls if path.endswith("/egress")] == [rules, rules]


@pytest.mark.parametrize("options", [{"mcp": {"x": {}}}, {"network": {"dns_servers": ["1.1.1.1"]}}])
def test_an_option_we_do_not_have_is_refused_not_dropped(api: Api, options: dict) -> None:
    with pytest.raises(e2b.InvalidArgumentException, match="isn't supported here"):
        Sandbox.create(**options)


def test_closing_every_port_is_refused_not_dropped(api: Api) -> None:
    with pytest.raises(e2b.InvalidArgumentException, match="expose_port"):
        Sandbox.create(network={"allow_public_traffic": False})
    Sandbox.create(network={"allow_public_traffic": True})


def test_an_e2b_key_or_address_gives_way_to_ours(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    c = Sandbox.create(api_key="e2b_123", domain="e2b.app").raw._client
    assert (c.api_key, c.root) == ("qr_live_x", client.DEFAULT_BASE_URL)
    c = Sandbox.create(api_key="e2b_123", domain="e2b.example.com").raw._client
    assert (c.api_key, c.root) == ("qr_live_x", client.DEFAULT_BASE_URL)  # ours never goes to a self-hosted E2B
    monkeypatch.delenv("QR_API_KEY")
    with pytest.raises(e2b.AuthenticationException, match="E2B key"):
        Sandbox.create(api_key="e2b_123")
    monkeypatch.setenv("E2B_API_KEY", "qr_live_y")
    assert Sandbox.create().raw._client.api_key == "qr_live_y"


@pytest.mark.parametrize(("status", "resumed"), [("running", False), ("paused", True), ("archived", True)])
def test_connect_wakes_a_paused_sandbox(api: Api, status: str, resumed: bool) -> None:
    api.status = status
    assert Sandbox.connect("sbx_1").sandbox_id == "sbx_1"
    assert (("POST", "/sandboxes/sbx_1/resume", None) in api.calls) == resumed


def test_connect_to_one_that_ended_says_it_was_not_found(api: Api) -> None:
    api.status = "stopped"
    with pytest.raises(e2b.SandboxNotFoundException):
        Sandbox.connect("sbx_1")


# -- commands ----------------------------------------------------------------


@pytest.mark.parametrize(("limit", "sent"), [(0, (True, 0)), (None, (True, 0)), (5, (None, 5000))])
def test_a_limit_of_zero_is_no_limit_in_the_foreground(api: Api, limit: Any, sent: tuple) -> None:
    Sandbox().commands.run("make", timeout=limit)
    body = next(b for _, path, b in api.calls if path.endswith("/exec"))
    assert (body.get("background"), body["timeoutMs"]) == sent


def test_root_goes_through_sudo_and_user_is_ours(api: Api) -> None:
    s = Sandbox()
    s.commands.run("apt-get update && echo 'x'", user="root")
    s.commands.run("ls", user="root", cwd="app")
    s.commands.run("id", user="bob")
    s.commands.run("ls", user="user")
    s.commands.run("ls", shell=["/bin/sh", "-c"])
    assert api.commands == [
        ROOT + " bash -c 'cd -- /root || exit; apt-get update && echo '\"'\"'x'\"'\"''",
        ROOT + " bash -c 'cd -- /root/app || exit; ls'",
        "sudo -E -u bob " + ROOT[len("sudo -E ") :] + " bash -c id",
        "ls",
        "/bin/sh -c ls",
    ]
    assert all("cwd" not in b or b["cwd"] is None for _, path, b in api.calls if path.endswith("/exec"))


def test_a_script_that_calls_sudo_by_itself_may(api: Api) -> None:
    s = Sandbox()
    s.commands.run("sh install.sh")
    s.commands.run("sh install.sh", background=True)
    s.run_code("sudo id", language="bash")
    s.raw.exec("sh install.sh")
    assert [b.get("sudo") for _, path, b in api.calls if path.endswith("/exec")] == ["auto", "auto", "auto", None]


def test_a_failed_command_says_what_it_wrote_to_stderr(api: Api) -> None:
    api.answers["cat x"] = dict(DONE, status="failed", exitCode=2, stdout="part", stderr="no such file")
    with pytest.raises(e2b.CommandExitException) as failed:
        Sandbox().commands.run("cat x")
    assert str(failed.value) == "Command exited with code 2 and error:\nno such file"
    assert (failed.value.exit_code, failed.value.stdout) == (2, "part")
    assert isinstance(failed.value, e2b.SandboxException) and isinstance(failed.value, client.SandboxesError)


def test_a_command_past_its_limit_raises_a_timeout(api: Api) -> None:
    api.answers["sleep 9"] = dict(DONE, status="failed", exitCode=137, timedOut=True)
    with pytest.raises(e2b.TimeoutException, match="limit of 1 s"):
        Sandbox().commands.run("sleep 9", timeout=1)


def test_a_denied_command_is_caught_by_either_name(api: Api) -> None:
    api.answers["rm"] = dict(DONE, status="denied", approval={"decidedBy": "ann", "note": "no"})
    for name in (e2b.SandboxException, client.CommandDeniedError):
        with pytest.raises(name, match="denied by ann: no"):
            Sandbox().commands.run("rm")


@pytest.mark.parametrize(
    ("status", "code", "message", "expected"),
    [
        (401, "unauthorized", "no", e2b.AuthenticationException),
        (404, "not_found", "Sandbox not found", e2b.SandboxNotFoundException),
        (404, "agent_error", "open x: no such file or directory", e2b.FileNotFoundException),
        (409, "not_running", "Sandbox is stopped", e2b.SandboxNotRunningException),
        (429, "rate_limited", "slow down", e2b.RateLimitException),
        (500, "file_error", "write x: no space left on device", e2b.NotEnoughSpaceException),
        (503, "capacity", "busy", e2b.ServiceBusyException),
        (502, "agent_error", "?", e2b.SandboxException),
    ],
)
def test_api_errors_have_e2b_names_and_keep_ours(status: int, code: str, message: str, expected: type) -> None:
    from quietrobot_sandboxes._e2b_types import translate

    e = translate(client.SandboxesError(status, code, message, 7))
    assert type(e) is expected and (e.status, e.code, str(e), e.retry_after) == (status, code, message, 7)


# -- files, lists and code ---------------------------------------------------


def test_files_take_e2bs_options(api: Api) -> None:
    files = Sandbox().files
    assert files.write("x", "1", user="user", request_timeout=5).name == "x"
    assert [w.path for w in files.write_files([{"path": "x", "data": b"1"}])] == ["/home/sandbox/x"]
    with pytest.raises(e2b.NotFoundException):
        files.read("x", request_timeout=5)


def test_request_timeout_reaches_the_call_it_is_for(api: Api) -> None:
    files = Sandbox().files
    files.write("a", "1", request_timeout=5)
    assert api.timeout == 5
    files.write("a", "1")
    assert api.timeout is None


def test_a_request_past_its_timeout_raises_a_timeout() -> None:
    with socket.create_server(("127.0.0.1", 0)) as silent:
        c = e2b._t.Client(api_key="qr_live_x", base_url=f"http://127.0.0.1:{silent.getsockname()[1]}")
        with c.limit(0.1), pytest.raises(e2b.TimeoutException, match="request_timeout"):
            c.request("POST", "/sandboxes", {})


def test_a_file_for_root_is_moved_with_sudo(api: Api) -> None:
    Sandbox().files.write("/etc/app/x y", "1", user="root")
    (command,) = api.commands
    assert command.startswith(ROOT + " bash -c 'cd -- /root || exit; mkdir -p -- /etc/app && cat /home/sandbox/.qr/")
    assert [m for m, path, _ in api.calls if "/files" in path] == ["PUT", "DELETE"]


def test_the_list_is_a_list_and_a_paginator(api: Api) -> None:
    pages = Sandbox.list(limit=2)
    assert len(pages) == 3 and pages[0]["sandbox_id"] == pages[0].sandbox_id == "sbx_0"
    assert pages.has_next and [len(pages.next_items()), len(pages.next_items())] == [2, 1] and not pages.has_next
    assert "status=running%2Cpausing%2Cpaused%2Carchived" in api.calls[0][1]


def _cell(**answer: Any) -> Dict[str, Any]:
    return {"stdout": "", "stderr": "", "results": [], "error": None, "execution": {}, **answer}


def test_the_main_result_is_the_last_expression(monkeypatch: pytest.MonkeyPatch, api: Api) -> None:
    shown = [{"text": "V", "svg": "<svg/>"}, {"text": "7", "main": True}, {"text": "<Figure>", "png": "cG5n"}]
    monkeypatch.setattr(client.Sandbox, "run_code", lambda self, *a, **k: _cell(stdout="a\nb\n", results=shown))
    lines: list = []
    x = Sandbox().run_code("...", on_stdout=lines.append)
    assert (x.text, [r.is_main_result for r in x.results], list(x.results[0].formats())) == ("7", [False, True, False], ["text", "svg"])
    assert lines == ["a\n", "b\n"] and lines[0].line == "a\n" and not lines[0].error
    assert x.results[2]._repr_png_() == "cG5n" and str(x.results[1]) == "7"


def test_code_stopped_at_its_time_limit_says_so(monkeypatch: pytest.MonkeyPatch, api: Api) -> None:
    stopped = dict(DONE, exitCode=137, stdout="", timedOut=True)
    monkeypatch.setattr(client.Sandbox, "exec", lambda self, *a, **k: stopped)
    s = Sandbox()
    error = s.raw.run_code("while True: pass")["error"]
    assert error["name"] == "TimeoutError" and error["value"].startswith("The cell ran past its 300 s limit")
    with pytest.raises(e2b.TimeoutException, match="limit of 3 s"):
        s.run_code("while True: pass", timeout=3)


def test_other_languages_run_as_scripts(api: Api) -> None:
    api.answers["bash -s"] = dict(DONE, status="failed", exitCode=1, stdout="", stderr="x: not found\n")
    s = Sandbox()
    assert s.run_code("console.log(1)", language="js").logs.stdout == ["ok"]
    assert s.run_code("x", language="bash").error.value == "x: not found"
    assert api.calls[-1][2]["stdin"] == "x"
    with pytest.raises(e2b.InvalidArgumentException, match="not r"):
        s.run_code("x", language="r")


def test_a_script_that_never_finished_is_an_error(api: Api) -> None:
    """The API says "failed" with no exit code when the sandbox stops answering."""
    api.answers["bash -s"] = dict(DONE, status="failed", exitCode=None, stdout="", stderr="The sandbox didn't respond")
    told: list = []
    x = Sandbox().run_code("npm test", language="bash", on_error=told.append)
    assert x.error and x.error.value == "The sandbox didn't respond" and told == [x.error]


def test_a_file_command_that_never_finished_is_an_error(api: Api) -> None:
    files = Sandbox().files
    api.answers["mv -- a b"] = api.answers["test -e a"] = dict(DONE, status="failed", exitCode=None, stderr="The sandbox didn't respond")
    for call in (lambda: files.rename("a", "b"), lambda: files.exists("a")):
        with pytest.raises(e2b.SandboxException, match="didn't respond"):
            call()


def test_agent_tools_give_the_last_expression_as_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    from quietrobot_sandboxes.integrations.core import SandboxTools

    class Cell:
        def __init__(self, *results: dict) -> None:
            self.run_code = lambda code: _cell(results=list(results))

    head, five, figure = {"text": "<head>"}, {"text": "5", "main": True}, {"text": "<Figure>", "png": "cG5n"}
    answer = lambda *r: json.loads(SandboxTools(sandbox=Cell(*r)).run_code("..."))  # type: ignore[arg-type]  # noqa: E731
    assert answer(head, five, figure) == {"stdout": "", "stderr": "", "result": "5", "displayed": "<head>", "figures": "1 figure(s) made"}
    assert answer(five) == {"stdout": "", "stderr": "", "result": "5"}
    assert answer(head)["result"] == "<head>"


# -- terminals ---------------------------------------------------------------

SCREEN = [{"out": 4, "err": 0, "stdout": "h\u00e9$ "}]
SIZE = e2b.PtySize(rows=24, cols=80)


def _asked(api: Api, end: str) -> list:
    return [body for _, path, body in api.calls if path.endswith(end)]


def test_a_terminal(api: Api) -> None:
    pty, seen = Sandbox().pty, []
    for opened in (lambda: pty.create(SIZE, cwd="/srv", envs={"A": "1"}), lambda: pty.connect("exe_1")):
        api.output = list(SCREEN)
        handle = opened()
        assert handle.pid == "exe_1" and handle.wait(on_pty=seen.append).exit_code == 0
    assert seen == ["h\u00e9$ ".encode()] * 2
    assert _asked(api, "/terminal") == [{"cols": 80, "rows": 24, "cwd": "/srv", "env": {"A": "1"}, "sudo": "auto"}]
    pty.resize("exe_1", e2b.PtySize(rows=30, cols=100))
    assert _asked(api, "/exe_1/resize") == [{"cols": 100, "rows": 30}]
    pty.send_stdin("exe_1", b"ls\n")
    assert _asked(api, "/exe_1/stdin")[0]["data"] == "ls\n"


def test_an_async_terminal(api: Api) -> None:
    async def main() -> list:
        pty, seen = (await AsyncSandbox.create()).pty, []
        for opened in (lambda: pty.create(SIZE, seen.append), lambda: pty.connect("exe_1", seen.append)):
            api.output = list(SCREEN)
            assert (await (await opened()).wait()).exit_code == 0
        await pty.resize("exe_1", e2b.PtySize(rows=30, cols=100))
        return seen

    assert _run(main) == ["h\u00e9$ ".encode()] * 2
    assert _asked(api, "/terminal") == [{"cols": 80, "rows": 24, "sudo": "auto"}]
    assert _asked(api, "/exe_1/resize") == [{"cols": 100, "rows": 30}]


def test_a_terminal_for_root_goes_through_sudo(api: Api) -> None:
    async def main() -> None:
        await (await AsyncSandbox.create()).pty.create(SIZE, user="root", cwd="app")

    Sandbox().pty.create(SIZE, user="root", cwd="app")
    _run(main)
    assert _asked(api, "/terminal") == [{"cols": 80, "rows": 24, "cmd": ROOT + " bash -c 'cd -- /root/app || exit; exec bash -l'", "sudo": "auto"}] * 2


# -- watching a folder -------------------------------------------------------

SEEN = [("create", "a.txt"), ("write", "a.txt"), ("remove", "b")]


def _changes(api: Api) -> None:
    """The watcher's output, cut in the middle of a line as the API may cut it."""
    pieces = ["rea", 'dy\n["create", "a.t', 'xt"]\n["write", "a.txt"]\n["rem', 'ove", "b"]\n']
    api.output = [{"out": i, "err": 0, "stdout": p} for i, p in enumerate(pieces, 1)]


def test_watch_dir_tells_what_changed(api: Api) -> None:
    _changes(api)
    handle = Sandbox().files.watch_dir("src")
    assert [(e.type.value, e.name) for e in handle.get_new_events()] == SEEN


def test_async_watch_dir_calls_back_for_each_change(api: Api) -> None:
    _changes(api)

    async def main() -> list:
        got: list = []
        ended = asyncio.Event()
        s = await AsyncSandbox.create()
        await s.files.watch_dir("src", lambda e: got.append((e.type.value, e.name)), on_exit=lambda _: ended.set())
        await ended.wait()
        return got

    assert _run(main) == SEEN


def test_an_async_watch_can_be_stopped_from_its_own_callback(api: Api) -> None:
    _changes(api)

    async def main() -> list:
        got: list = []
        stopped = asyncio.Event()
        s = await AsyncSandbox.create()

        async def on_event(e: Any) -> None:
            got.append(e.name)
            await handle.stop()
            stopped.set()

        handle = await s.files.watch_dir("src", on_event, timeout=0)
        await stopped.wait()
        await handle._reading
        return got

    assert _run(main) == ["a.txt"]
    assert ("POST", "/executions/exe_1/kill", {"signal": "KILL"}) in api.calls


def test_watching_a_folder_that_is_not_there_says_so(api: Api) -> None:
    gone = {"out": 0, "err": 9, "stderr": "nope: No such file or directory\n", "done": True, "exitCode": 1}

    async def main() -> None:
        s = await AsyncSandbox.create()
        with pytest.raises(e2b.FileNotFoundException):
            await s.files.watch_dir("nope", print)

    api.output = [gone]
    with pytest.raises(e2b.FileNotFoundException):
        Sandbox().files.watch_dir("nope")
    api.output = [gone]
    _run(main)


def test_the_watcher_itself_sees_changes(tmp_path: Any) -> None:
    from quietrobot_sandboxes._e2b_types import WatchLines, watch_command

    p = subprocess.Popen(watch_command(str(tmp_path), True), shell=True, stdout=subprocess.PIPE, text=True)
    lines, got = WatchLines(), []
    try:
        lines.feed(p.stdout.readline())
        assert lines.ready
        (tmp_path / "x").write_text("1")
        while len(got) < 2:
            got += [(e.type.value, e.name) for e in lines.feed(p.stdout.readline())]
    finally:
        p.kill()
        p.communicate()
    assert got == [("create", "x"), ("write", "x")]


# -- async -------------------------------------------------------------------


def _run(main: Any) -> Any:
    return asyncio.run(asyncio.wait_for(main(), 20))


def test_the_async_sandbox_has_every_public_call_of_the_sync_one(api: Api) -> None:
    async def main() -> None:
        a, s = await AsyncSandbox.create(), Sandbox()
        for one, other in ((a, s), (a.commands, s.commands), (a.files, s.files), (a.pty, s.pty)):
            assert {n for n in dir(other) if n[0] != "_"} - {n for n in dir(one) if n[0] != "_"} == set()

    _run(main)


def test_async_commands_run_side_by_side_and_off_the_event_loop(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.Sandbox, "exec", lambda self, *a, **k: (time.sleep(0.3), DONE)[1])

    async def main() -> float:
        s = await AsyncSandbox.create()
        began = time.monotonic()
        # More than the default executor of a small machine has threads for.
        results = await asyncio.gather(*(s.commands.run("x") for _ in range(60)))
        assert {r.stdout for r in results} == {"ok"}
        return time.monotonic() - began

    assert _run(main) < 2


def test_async_callbacks_run_on_the_event_loop_as_output_comes(api: Api) -> None:
    api.output = [{"out": 2, "err": 0, "stdout": "a"}, {"out": 2, "err": 1, "stderr": "b"}, {"out": 3, "err": 1, "stdout": "c", "done": True, "exitCode": 0}]
    got: list = []

    async def main() -> None:
        async def out(data: str) -> None:
            await asyncio.sleep(0)
            got.append((data, threading.current_thread() is threading.main_thread()))

        async with await AsyncSandbox.create() as s:
            handle = await s.commands.run("x", background=True, on_stdout=out, on_stderr=lambda d: got.append(d))
            r = await handle.wait()
            assert (r.stdout, r.stderr, handle.exit_code) == ("ac", "b", 0)
        assert ("DELETE", "/sandboxes/sbx_1", None) in api.calls

    _run(main)
    assert got == [("a", True), "b", ("c", True)]


def test_a_cancelled_call_stops_asking(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command that waits for approval is asked about until it is decided: not after its task is gone."""
    from quietrobot_sandboxes import _threads

    asked: list = []

    def wait_for_approval() -> None:
        while True:
            _threads.check_cancelled()
            asked.append(1)
            time.sleep(0.01)

    async def main() -> int:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(_threads.run(wait_for_approval), 0.1)
        await asyncio.sleep(0.1)
        before = len(asked)
        await asyncio.sleep(0.1)
        return len(asked) - before

    assert _run(main) == 0


def test_one_call_after_another_keeps_its_connection() -> None:
    from quietrobot_sandboxes import _threads

    async def main() -> set:
        return {await _threads.run(threading.get_ident) for _ in range(20)}

    assert len(_run(main)) == 1


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork here")
@pytest.mark.filterwarnings("ignore:.*fork.*:DeprecationWarning")
def test_a_forked_child_starts_its_own_threads() -> None:
    from quietrobot_sandboxes import _threads, _tls

    async def ident() -> int:
        return await _threads.run(threading.get_ident)

    _run(ident)
    assert _threads._idle
    with _threads._lock, _tls._lock:  # as another thread may hold them at that moment
        child = os.fork()
        if child == 0:
            code = 1
            try:
                signal.alarm(10)  # a child that hangs is ended
                _run(ident)
                with _tls._lock:
                    code = 0
            finally:
                os._exit(code)
    assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0


def test_async_errors_and_class_calls(api: Api) -> None:
    async def main() -> None:
        s = await AsyncSandbox.connect("sbx_1")
        with pytest.raises(e2b.FileNotFoundException):
            await s.files.read("x")
        assert (await AsyncSandbox.get_info("sbx_1")).state == e2b.SandboxState.RUNNING
        assert await AsyncSandbox.kill("sbx_1") and await s.kill()
        pages = AsyncSandbox.list()
        assert pages.has_next and len(await pages.next_items()) == 3 and not pages.has_next
        with pytest.raises(e2b.SandboxException, match="await AsyncSandbox.create"):
            AsyncSandbox()

    _run(main)


# -- desktop -----------------------------------------------------------------


def test_the_desktop_starts_at_the_size_asked_for_and_clicks(api: Api) -> None:
    d = e2b_desktop.Sandbox.create(resolution=(800, 600))
    assert api.created["template"] == "desktop" and api.commands[0].startswith("size=800x600\n")
    d.left_click(3, 4)
    d.press("Ctrl-C")
    d.press(["shift", "enter"])
    d.press("ctrl++")
    d.write("it's")
    assert api.commands[1:] == [
        "xdotool mousemove 3 4 click --delay 0 1",
        "xdotool key -- Control_L+c",
        "xdotool key -- Shift_L+Return",
        "xdotool key -- Control_L+plus",
        "xdotool type --delay 75 -- 'it'\"'\"'s'",
    ]
    with pytest.raises(e2b.InvalidArgumentException):
        d.left_click(3)


def test_a_desktop_that_does_not_start_is_ended(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_screen(self: Any, cmd: str) -> str:
        raise e2b.SandboxException("no screen")

    monkeypatch.setattr(e2b_desktop.Sandbox, "_sh", no_screen)
    with pytest.raises(e2b.SandboxException, match="no screen"):
        e2b_desktop.Sandbox.create()
    assert ("DELETE", "/sandboxes/sbx_1", None) in api.calls


def test_a_stream_has_a_password_when_asked_for_one(api: Api) -> None:
    d = e2b_desktop.Sandbox.create()
    d.stream.start(require_auth=True)
    key = d.stream.get_auth_key()
    started = api.commands[-1]
    assert len(key) == 8 and key not in started
    assert [b for _, p, b in api.calls if p.endswith("/exec")][-1]["env"]["QR_VNC_PASSWORD"] == key
    assert '-rfbauth "$s/passwd" >' in started and "-nopw" not in started
    assert f"password={key}" in d.stream.get_url(auth_key=key)
    with pytest.raises(e2b.SandboxException, match="already running"):
        d.stream.start()
    d.stream.stop()
    d.stream.start()
    assert "-nopw" in api.commands[-1] and "-rfbauth" not in api.commands[-1] and "storepasswd" not in api.commands[-1]
    with pytest.raises(e2b.SandboxException, match="no auth key"):
        d.stream.get_auth_key()


# Listens on the port it is given, as x11vnc does, and says how it was started. "stuck" ignores a polite stop.
X11VNC = """#!/usr/bin/env python3
import signal, socket, sys, time
if "-storepasswd" in sys.argv: sys.exit()
open("/proc/self/comm", "w").write("x11vnc")
if "stuck" in sys.argv: signal.signal(signal.SIGTERM, signal.SIG_IGN)
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[sys.argv.index("-rfbport") + 1]))); s.listen(); time.sleep(60)
"""


@pytest.mark.skipif(not os.path.exists("/proc/self/comm"), reason="needs /proc")
@pytest.mark.parametrize("ours", [True, False], ids=["our old stream", "another program"])
def test_a_password_never_starts_beside_an_old_stream(api: Api, tmp_path: Any, ours: bool) -> None:
    d = e2b_desktop.Sandbox.create()
    d.stream.start(require_auth=True)
    fake = tmp_path / "x11vnc"
    fake.write_text(X11VNC)
    fake.chmod(0o755)
    state = tmp_path / ".local/state/qr-desktop"
    state.mkdir(parents=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    old = subprocess.Popen([str(fake), "-rfbport", str(port), "stuck"])
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.05)
        if ours:
            (state / "vnc.pid").write_text(str(old.pid))
        script = api.commands[-1].replace("5900", str(port)).replace("seq 50", "seq 3")
        env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}", "DISPLAY": ":0", "QR_VNC_PASSWORD": "x"}
        r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
        if ours:  # It is ended by force, and the new one takes its place.
            assert r.returncode == 0, r.stderr
            assert old.wait(5) == -signal.SIGKILL
            os.kill(int((state / "vnc.pid").read_text()), signal.SIGKILL)
        else:  # It isn't ours to end, and whoever watches would get it with no password.
            assert r.returncode == 1 and f"another program uses port {port}" in r.stderr
            assert old.poll() is None and not (state / "vnc.pid").exists()
    finally:
        old.kill()
        old.wait()


def test_a_stream_on_a_private_port_leaves_it_private(api: Api) -> None:
    api.ports = [{"port": 6080, "access": "private"}]
    e2b_desktop.Sandbox.create().stream.start()
    assert not [c for c in api.calls if c[0] == "PUT" and c[1].endswith("/ports")]


def test_get_host_leaves_a_port_that_is_shared_as_it_is(api: Api) -> None:
    api.ports = [{"port": 3000, "access": "private"}, {"port": 4000, "access": "public", "expired": True}]
    puts = lambda: [b["ports"] for m, p, b in api.calls if m == "PUT" and p.endswith("/ports")]  # noqa: E731
    assert Sandbox.connect("sbx_1").get_host(3000).startswith("3000-sbx-1.") and puts() == []
    Sandbox.connect("sbx_1").get_host(4000)
    Sandbox.connect("sbx_1").get_host(5000)
    assert [next(p for p in sent if p["port"] == n)["access"] for sent, n in zip(puts(), (4000, 5000))] == ["public", "public"]


def test_each_e2b_package_starts_what_e2bs_does(api: Api) -> None:
    from quietrobot_sandboxes import e2b_code_interpreter as ci

    ci.Sandbox.create()
    ci.Sandbox.create("mine")
    asyncio.run(ci.AsyncSandbox.create())
    Sandbox()
    sent = [b.get("template") for method, path, b in api.calls if (method, path) == ("POST", "/sandboxes")]
    assert sent[:3] == ["code-interpreter", "mine", "code-interpreter"] and sent[3] in (None, "base")
    assert issubclass(ci.Sandbox, Sandbox) and ci.CommandExitException is e2b.CommandExitException
