"""list()'s filters, `qr ls`, and what run_code() makes of a cell's command.

    pip install -e python pytest && pytest python/tests
"""

import json
from typing import Any, List, Tuple

from quietrobot_sandboxes import Sandboxes, cli
from quietrobot_sandboxes.client import Sandbox

ANSWER = {"stdout": "hi\n", "stderr": "", "results": [], "error": None}


def run(execution: Any, file: Any = None, removed: Any = None, **kwargs: Any) -> Tuple[Any, List[str]]:
    read: List[str] = []
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, **_: Any) -> Any:
        if method == "DELETE":
            (removed if removed is not None else []).append(path.split("path=")[1])
            return {}
        if "/files?path=" in path:
            read.append(path.split("path=")[1])
            return json.dumps(file).encode()
        return {"id": "exe_1", "status": "completed", "exitCode": 0, "stdout": "", "stderr": "", **execution}

    qr.request = request  # type: ignore[method-assign]
    return Sandbox(qr, {"id": "sbx_1", "status": "running"}).run_code("1", timeout_ms=4000, **kwargs), read


def test_an_answer_on_the_line_is_used_as_it_is() -> None:
    r, read = run({"stdout": json.dumps(ANSWER) + "\n"})
    assert (r["stdout"], r["execution"]["id"], read) == ("hi\n", "exe_1", [])


def test_a_long_answer_is_read_from_the_file_the_line_names() -> None:
    r, read = run({"stdout": '{"file": "/home/sandbox/.qr/reply-1.json"}\n'}, {**ANSWER, "stdout": "a" * 100_000})
    assert len(r["stdout"]) == 100_000
    assert len(read) == 1 and read[0].endswith("reply-1.json")


def test_the_file_is_removed_once_read_unless_a_retry_may_read_it_again() -> None:
    line, removed = {"stdout": '{"file": "/home/sandbox/.qr/reply-1.json"}\n'}, []  # type: Any, List[str]
    run(line, ANSWER, removed)
    assert len(removed) == 1 and removed[0].endswith("reply-1.json")
    run(line, ANSWER, removed, idempotency_key="k")
    assert len(removed) == 1


def test_a_cell_past_its_time_limit_is_a_timeout_error_that_says_what_to_do() -> None:
    r, _ = run({"timedOut": True, "exitCode": 137})
    assert r["error"]["name"] == "TimeoutError"
    assert "4 s limit" in r["error"]["value"] and "timeout_ms" in r["error"]["value"]


def test_no_answer_is_a_kernel_error_with_what_the_command_printed() -> None:
    r, _ = run({"exitCode": 127, "stderr": "sh: python3: not found\n"})
    assert (r["error"]["name"], r["error"]["value"]) == ("KernelError", "sh: python3: not found")


def test_list_and_ls_send_their_filters(monkeypatch: Any) -> None:
    paths: List[str] = []

    def request(self: Any, method: str, path: str, body: Any = None, **_: Any) -> Any:
        paths.append(path)
        return {"sandboxes": []}

    monkeypatch.setattr(Sandboxes, "request", request)
    monkeypatch.setenv("QR_API_KEY", "qr_live_x")
    qr = Sandboxes()
    qr.list()
    qr.list("running")
    qr.list(["running", "paused"], metadata={"task": "a b"}, limit=5)
    assert cli.main(["ls", "--status", "paused", "--meta", "task=a", "--limit", "2"]) == 0
    assert paths == [
        "/sandboxes",
        "/sandboxes?status=running",
        "/sandboxes?metadata=task%3Da+b&status=running%2Cpaused&limit=5",
        "/sandboxes?metadata=task%3Da&status=paused&limit=2",
    ]
