"""Verifies CLI module layout, circular-import safety, and decomposed command dispatchers."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from quietrobot_sandboxes import _cli_workspace, cli


class _FakeRunners:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    def list(self) -> list:
        self._calls.append(("runners.list",))
        return [{"id": "ghr_1", "name": "acme", "cpus": 2, "cpuClass": "eco", "enabled": True}]

    def jobs(self, limit: Any = None, repo: Any = None, status: Any = None, **only: Any) -> list:
        assert only == {"q": None, "failed": None, "before": None}
        self._calls.append(("runners.jobs", limit, repo, status))
        return [{"repo": "acme/app", "jobName": "ci", "githubJobId": 1, "status": "done", "cpus": 2, "costUsd": 0.0125, "githubUsd": 0.04}]

    def job(self, job_id: str) -> dict:
        self._calls.append(("runners.job", job_id))
        return {
            "job": {
                "repo": "acme/app",
                "workflow": "CI",
                "jobName": "test",
                "status": "done",
                "conclusion": "success",
                "waitSec": 3,
                "billedSec": 45,
                "costUsd": 0.0125,
                "githubUsd": 0.04,
                "steps": [{"name": "Run tests", "conclusion": "success", "seconds": 12}],
            }
        }

    def job_log(self, job_id: str, sections: bool = False) -> dict:
        self._calls.append(("runners.job_log", job_id, sections))
        return {"sections": [{"name": "Run tests", "failed": False, "lines": [{"t": "ok"}]}]}

    def rerun_job(self, job_id: str, debug: bool = False) -> dict:
        self._calls.append(("runners.rerun_job", job_id, debug))
        return {"runUrl": "https://github.com/acme/app/actions/runs/99"}

    def summary(self, days: Any = None) -> dict:
        self._calls.append(("runners.summary", days))
        return {"days": days or 30, "jobs": 10, "minutes": 40, "costUsd": 1.25, "githubUsd": 4.0, "savedUsd": 2.75, "savedPct": 69, "medianStartSec": 4}

    def setup(self, size: Any = None) -> dict:
        self._calls.append(("runners.setup", size))
        return {
            "checklist": {"current": None, "items": [{"done": True, "title": "Connected", "detail": "acme"}]},
            "credit": {"message": "ok"},
            "runsOn": "quietrobot",
            "agentInstructions": "Use runs-on: quietrobot",
        }

    def cache(self, conn: str, repository: Any = None) -> dict:
        self._calls.append(("runners.cache", conn, repository))
        return {"enabled": True, "totalBytes": 5_000_000, "limitBytes": 5_000_000_000, "orgLimitBytes": 50_000_000_000, "unusedDays": 7, "repositories": [], "use": {"days": 30, "docker": {"hits": 41, "misses": 9, "hitRate": 0.82}, "actions": {"hits": 0, "misses": 0, "hitRate": None}, "repositories": []}}

    def purge_cache(self, conn: str, repo: str) -> dict:
        self._calls.append(("runners.purge_cache", conn, repo))
        return {"deleted": 2, "repository": repo, "freedBytes": 2_000_000}

    def app(self) -> dict:
        self._calls.append(("runners.app",))
        return {"available": True, "installUrl": "https://github.com/apps/quietrobot", "installations": [{"account": "acme"}]}


class _FakeSandbox:
    def __init__(self, sid: str, calls: list) -> None:
        self.id = sid
        self.status = "running"
        self.info = {"id": sid, "cpus": 4, "memoryMb": 4096}
        self._calls = calls

    def browser_act(self, action: str, **kwargs: Any) -> dict:
        self._calls.append(("browser_act", action, kwargs))
        return {"result": f"did {action}", "snapshot": "[1] button \"Go\""}

    def browser_budget(self) -> dict:
        self._calls.append(("browser_budget",))
        return {"limitCents": 5000, "autoUnderCents": 1000, "merchants": ["shop.example"], "otherMerchants": "ask", "spentCents": 250}

    def set_browser_budget(self, **kwargs: Any) -> dict:
        self._calls.append(("set_browser_budget", kwargs))
        return {"limitCents": kwargs["limit_cents"], "autoUnderCents": kwargs["auto_under_cents"], "merchants": kwargs["merchants"], "otherMerchants": kwargs["other_merchants"], "spentCents": 0}

    def resize(self, **kwargs: Any) -> "_FakeSandbox":
        self._calls.append(("resize", kwargs))
        return _FakeSandbox("sbx_resized", self._calls)

    def solve_captcha(self, kind: str, site_key: str, url: str, wait_sec: Any = None) -> dict:
        self._calls.append(("solve_captcha", kind, site_key, url, wait_sec))
        return {"status": "solved", "token": "tok_123"}


class _FakeFlows:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    def validate(self, doc: Any = None, flow: Any = None) -> dict:
        self._calls.append(("flows.validate", doc, flow))
        return {"valid": True, "problems": []}


class _FakeClient:
    calls: list = []

    def __init__(self, **_: Any) -> None:
        self.github_runners = _FakeRunners(self.calls)
        self.flows = _FakeFlows(self.calls)

    def get(self, sid: str) -> _FakeSandbox:
        return _FakeSandbox(sid, self.calls)

    def captcha_solver(self) -> dict:
        self.calls.append(("captcha_solver",))
        return {"enabled": False, "configured": False}


def test_cli_exports_and_import_order_without_cycles() -> None:
    for name in ("RUN_ACTIONS", "Sandboxes", "_STDIN", "_browser", "cmd_run", "download", "main", "parser", "run_parser", "upload"):
        assert hasattr(cli, name), f"quietrobot_sandboxes.cli missing {name}"

    src_dir = Path(__file__).resolve().parents[1] / "src"
    pkg_dir = src_dir / "quietrobot_sandboxes"
    cli_modules = sorted(p.stem for p in pkg_dir.glob("_cli_*.py"))
    assert len(cli_modules) >= 9

    env = {**os.environ, "PYTHONPATH": str(src_dir)}
    for mod in cli_modules:
        proc = subprocess.run(
            [sys.executable, "-c", f"import quietrobot_sandboxes.{mod}, quietrobot_sandboxes.cli"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"import order {mod} -> cli failed:\n{proc.stderr}"


def test_runners_cli_actions_dispatch_cleanly(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    _FakeClient.calls = []
    monkeypatch.setattr(cli, "Sandboxes", _FakeClient)

    assert cli.main(["runners", "list"]) == 0
    assert cli.main(["runners", "ls"]) == 0
    assert cli.main(["runners", "jobs", "--limit", "5"]) == 0
    assert cli.main(["runners", "job", "ghj_1", "--log"]) == 0
    assert cli.main(["runners", "rerun", "ghj_1", "--debug"]) == 0
    assert cli.main(["runners", "savings", "--days", "7"]) == 0
    assert cli.main(["runners", "setup", "--agent"]) == 0
    assert cli.main(["runners", "cache", "ghr_1"]) == 0
    assert cli.main(["runners", "cache", "ghr_1", "--purge", "--repo", "acme/app"]) == 0
    assert cli.main(["runners", "app"]) == 0
    out = capsys.readouterr().out
    assert "$1.2500" in out and "Started again." in out
    assert "hits in the last 30 days: Docker builds: 41 of 50 (82%); Actions caches: none yet" in out
    assert _FakeClient.calls == [
        ("runners.list",),
        ("runners.list",),
        ("runners.jobs", 5, None, None),
        ("runners.job", "ghj_1"),
        ("runners.job_log", "ghj_1", True),
        ("runners.rerun_job", "ghj_1", True),
        ("runners.summary", 7),
        ("runners.setup", None),
        ("runners.cache", "ghr_1", None),
        ("runners.purge_cache", "ghr_1", "acme/app"),
        ("runners.app",),
    ]

    with pytest.raises(SystemExit, match="--purge needs --repo"):
        cli.main(["runners", "cache", "ghr_1", "--purge"])


def test_browser_act_dispatch_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeClient.calls = []
    monkeypatch.setattr(cli, "Sandboxes", _FakeClient)

    assert cli.main(["browser-act", "sbx_1", "go", "https://example.com"]) == 0
    assert cli.main(["browser-act", "sbx_1", "back"]) == 0
    assert cli.main(["browser-act", "sbx_1", "click", "[12]"]) == 0
    assert cli.main(["browser-act", "sbx_1", "type", "4", "hello", "world"]) == 0
    assert cli.main(["browser-act", "sbx_1", "press", "Enter"]) == 0
    assert cli.main(["browser-act", "sbx_1", "select", "7", "USD"]) == 0
    assert cli.main(["browser-act", "sbx_1", "scroll", "down"]) == 0
    assert cli.main(["browser-act", "sbx_1", "wait", "250"]) == 0
    assert cli.main(["browser-act", "sbx_1", "dialog", "dismiss"]) == 0
    assert cli.main(["browser-act", "sbx_1", "dialog", "accept", "Jo", "Li"]) == 0
    assert cli.main(["browser-act", "sbx_1", "hover", "[4]"]) == 0
    assert cli.main(["browser-act", "sbx_1", "double-click", "4"]) == 0
    assert cli.main(["browser-act", "sbx_1", "drag", "4", "5"]) == 0
    assert cli.main(["browser-act", "sbx_1", "drag", "4"]) == 2
    assert cli.main(["browser-act", "sbx_1", "upload", "7", "my report.csv"]) == 0
    assert cli.main(["browser-act", "sbx_1", "save"]) == 0
    assert cli.main(["browser-act", "sbx_1", "bogus"]) == 2
    assert cli.main(["browser-act", "sbx_1", "dialog", "maybe"]) == 2
    assert cli.main(["browser-act", "sbx_1", "click", "notanint"]) == 2
    assert _FakeClient.calls == [
        ("browser_act", "go", {"url": "https://example.com"}),
        ("browser_act", "back", {}),
        ("browser_act", "click", {"id": 12}),
        ("browser_act", "type", {"id": 4, "text": "hello world"}),
        ("browser_act", "press", {"key": "Enter"}),
        ("browser_act", "select", {"id": 7, "option": "USD"}),
        ("browser_act", "scroll", {"direction": "down"}),
        ("browser_act", "wait", {"ms": 250}),
        ("browser_act", "dialog", {"accept": False}),
        ("browser_act", "dialog", {"accept": True, "text": "Jo Li"}),
        ("browser_act", "hover", {"id": 4}),
        ("browser_act", "double_click", {"id": 4}),
        ("browser_act", "drag", {"id": 4, "to": 5}),
        ("browser_act", "upload", {"id": 7, "path": "my report.csv"}),
        ("browser_act", "save", {}),
    ]


def test_budget_resize_and_captcha_dispatch(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    _FakeClient.calls = []
    monkeypatch.setattr(cli, "Sandboxes", _FakeClient)

    assert cli.main(["budget", "sbx_1"]) == 0
    assert cli.main(["budget", "sbx_1", "--limit", "25.50", "--auto-under", "5", "--merchant", "shop.example", "--other", "block"]) == 0
    assert cli.main(["resize", "sbx_1"]) == 2
    assert cli.main(["resize", "sbx_1", "--cpus", "4"]) == 0
    assert cli.main(["resize", "sbx_1", "--cpus", "4", "--stop-running"]) == 0
    assert cli.main(["captcha"]) == 0
    with pytest.raises(SystemExit, match="needs --kind, --site-key and --url"):
        cli.main(["captcha", "sbx_1", "--kind", "turnstile"])
    assert cli.main(["captcha", "sbx_1", "--kind", "turnstile", "--site-key", "sk", "--url", "https://example.com"]) == 0
    assert "tok_123" in capsys.readouterr().out
    assert _FakeClient.calls == [
        ("browser_budget",),
        ("set_browser_budget", {"limit_cents": 2550, "auto_under_cents": 500, "merchants": ["shop.example"], "other_merchants": "block"}),
        ("resize", {"cpus": 4, "memory_mb": None, "disk_gb": None, "cpu_class": None, "stop_running": False}),
        ("resize", {"cpus": 4, "memory_mb": None, "disk_gb": None, "cpu_class": None, "stop_running": True}),
        ("captcha_solver",),
        ("solve_captcha", "turnstile", "sk", "https://example.com", 180),
    ]


def test_flows_validate_stdin_caches_once(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    reads = []

    class _CountingStdin:
        def read(self) -> str:
            reads.append(1)
            return '{"graph": {"nodes": []}}'

    _FakeClient.calls = []
    monkeypatch.setattr(cli, "Sandboxes", _FakeClient)
    monkeypatch.setattr(cli, "_STDIN", None)
    monkeypatch.setattr(sys, "stdin", _CountingStdin())

    assert cli.main(["flows", "validate", "-"]) == 0
    assert len(reads) == 1
    assert "valid: it will run" in capsys.readouterr().out
    assert _FakeClient.calls == [("flows.validate", {"graph": {"nodes": []}}, None)]


def test_a_blocked_site_is_named_after_the_commands_output(capsys: pytest.CaptureFixture) -> None:
    help_ = "Blocked by this sandbox's network rules: deb.debian.org. It isn't on its allow list."
    e = {"id": "exe_1", "status": "completed", "exitCode": 100, "network": {"blocked": [{"host": "deb.debian.org", "port": 80}], "help": help_}}
    args = argparse.Namespace(json=False)
    assert _cli_workspace._format_exec_exit(args, e) == 100
    assert capsys.readouterr().err == f"qr: {help_}\n"
    # An older API sends no network, and one that worked sends null.
    for quiet in ({}, {"network": None}):
        assert _cli_workspace._format_exec_exit(args, {"id": "exe_1", "status": "completed", "exitCode": 0, **quiet}) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("argv", "cmd", "no_wait", "as_json"),
    [
        (["sbx_1", "--no-wait", "--json", "--", "npm", "test"], ["--", "npm", "test"], True, True),
        (["sbx_1", "--no-wait", "npm", "test", "--json"], ["npm", "test", "--json"], True, False),
        (["--no-wait", "sbx_1", "--", "ls", "-la"], ["--", "ls", "-la"], True, False),
        (["sbx_1", "ls", "--no-wait"], ["ls", "--no-wait"], False, False),
    ],
)
def test_exec_takes_its_options_on_either_side_of_the_id(argv: list, cmd: list, no_wait: bool, as_json: bool) -> None:
    from quietrobot_sandboxes._cli_workspace import read_options_after_id

    a = cli.parser().parse_args(["exec", *argv])
    read_options_after_id(a, cli._common_options())
    # argparse drops a leading "--" on some Python versions; _command drops it on the others.
    assert [c for c in a.cmd if c != "--"] == [c for c in cmd if c != "--"]
    assert (a.id, a.no_wait, a.json) == ("sbx_1", no_wait, as_json)


def test_exec_does_not_wait_when_no_wait_follows_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list = []

    class Box:
        def exec(self, cmd: str, **kwargs: Any) -> dict:
            ran.append((cmd, kwargs["wait_for_approval"]))
            return {"id": "ex_1", "status": "done", "exitCode": 0}

    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(get=lambda sid: Box()))
    assert cli.main(["exec", "sbx_1", "--no-wait", "--", "npm", "test"]) == 0
    assert ran == [("npm test", False)]


def test_audit_prints_where_a_connection_was_going(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    at = {"createdAt": "2026-12-23T05:19:34Z", "actorKind": "system", "actorLabel": "egress proxy"}
    events = [
        {**at, "action": "egress.blocked", "detail": {"host": "example.com", "port": "443"}},
        {**at, "action": "sandbox.pause", "detail": {"host": "h1"}},
    ]
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(audit=lambda **_: events))
    assert cli.main(["audit"]) == 0
    blocked, paused = capsys.readouterr().out.splitlines()
    assert blocked.endswith("example.com:443") and paused.endswith("egress proxy")


def test_search_logs_and_trace(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    asked: list = []
    command = {"executionId": "exe_1", "cmd": "npm test", "exitCode": 1, "timedOut": False, "stdout": "1 failed\n", "stderr": "", "outputCut": False}
    entry = {"id": 9, "at": "2027-01-15T09:00:00.000Z", "text": "", "failed": True, "sandbox": {"id": "sbx_1", "name": "web"}, "command": command}
    trace = {
        "id": "sbx_1", "name": "web", "startedAt": "2027-01-15T09:00:00.000Z", "cut": False,
        "spans": [{"startedAt": "2027-01-15T09:00:02.000Z", "endedAt": "2027-01-15T09:00:04.500Z", "failed": True, "parentId": "sbx_1", "cmd": "npm test", "name": "npm"}],
        "events": [{"at": "2027-01-15T09:00:01.000Z", "failed": True, "text": "Blocked outbound connection to example.com:443"}],
    }

    def search(q: Any, **kw: Any) -> dict:
        asked.append((q, kw["failed"], kw["sandbox_id"]))
        return {"entries": [entry], "next": 9, "from": "2027-01-14T09:00:00.000Z"}

    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(search_logs=search, trace=lambda ref, before: {**trace, "id": before or trace["id"]}))
    assert cli.main(["search-logs", "npm", "test", "--failed", "--sandbox", "web"]) == 0
    assert asked == [("npm test", True, "web")]
    out = capsys.readouterr().out
    assert "FAILED npm test  (exit 1, exe_1)\n    1 failed\n" in out and "--before 9" in out
    assert cli.main(["trace", "sbx_1"]) == 0
    head, blocked, ran = capsys.readouterr().out.splitlines()
    assert head.startswith("web (sbx_1)") and "example.com" in blocked and "2.5 s" in ran and ran.endswith("npm test")
    trace.update(cut=True, next="2027-01-15T08:00:00.000Z")
    assert cli.main(["trace", "sbx_1", "--before", "2027-01-15T08:30:00Z"]) == 0
    assert "(2027-01-15T08:30:00Z), started 2027-01-15T09:00:00Z, the oldest are left out (--before 2027-01-15T08:00:00.000Z shows them)" in capsys.readouterr().out
    trace["run"] = {"status": "done", "workingMs": 60_000, "waitingMs": 90_000, "waitingForPersonMs": 30_000, "costUsd": 0.09, "aiCostUsd": 1.06, "error": None}
    assert cli.main(["trace", "run_1"]) == 0
    assert "done: worked 1.0 min, waited 1.5 min (0.5 min for a person). Quiet Robot charges $0.09, AI provider usage $1.06" in capsys.readouterr().out


def test_search_logs_in_everything(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    base = {"at": "2027-01-15T09:00:00.000Z", "failed": True, "durationMs": 5, "sandbox": None, "run": None, "job": None}
    job = {**base, "source": "job", "id": "ghj_1", "text": "CI / test", "status": "failed", "job": {"id": "ghj_1", "repo": "acme/app"},
           "log": {"count": 1, "matches": [{"step": "Run npm test", "text": "ECONNREFUSED"}], "truncated": False}}
    step = {**base, "source": "run", "id": "st_1", "text": "Load", "status": "failed", "run": {"id": "run_1", "name": "Import", "step": "Load"}, "output": {"text": "no answer", "cut": False}}
    found = {"items": [job, step], "next": "abc", "from": "2027-01-14T09:00:00.000Z", "leftOut": ["sandboxes"], "jobLogs": {"saving": False, "noPermission": 0}}
    asked: list[Any] = []
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(search_all_logs=lambda q, **o: asked.append((q, o)) or found))
    assert cli.main(["search-logs", "refused", "--in", "all", "--failed", "--before", "xyz"]) == 0
    assert asked[0][0] == "refused" and asked[0][1]["source"] == "all" and asked[0][1]["before"] == "xyz"
    out = capsys.readouterr().out
    assert "acme/app             FAILED CI / test  (failed, ghj_1)\n    Run npm test: ECONNREFUSED" in out
    assert "Import               FAILED Load  (failed, run_1)\n    no answer" in out
    assert "left out: sandboxes" in out and "save-logs CONNECTION on" in out and out.endswith("older: --before abc\n")


def test_runners_search_logs(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    job = {"id": "ghj_1", "repo": "acme/app", "workflow": "CI", "name": "test", "conclusion": "failure", "endedAt": "2027-01-15T09:00:00.000Z"}
    hit = {"job": job, "count": 3, "matches": [{"step": "Run npm test", "text": "ECONNREFUSED", "error": True, "before": [], "after": []}], "truncated": False}
    found = {"jobs": [hit], "next": "ghj_1", "from": "2027-01-08T09:00:00.000Z", "saving": True, "noPermission": 0}
    asked: list[Any] = []
    gr = SimpleNamespace(search_logs=lambda q, **o: asked.append((q, o)) or found, update=lambda ref, **o: asked.append((ref, o)) or {})
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(github_runners=gr))
    assert cli.main(["runners", "search-logs", "connection", "refused", "--failed", "--repo", "acme/app"]) == 0
    assert asked[0][0] == "connection refused" and asked[0][1]["failed"] is True and asked[0][1]["repo"] == "acme/app"
    out = capsys.readouterr().out
    assert "acme/app  CI / test  [failure]  ghj_1\n    Run npm test: ECONNREFUSED\n    and 2 more lines\nolder: --before ghj_1" in out
    found.update(jobs=[], next=None, saving=False)
    cli.main(["runners", "search-logs", "x1"])
    assert "qr runners save-logs CONNECTION on" in capsys.readouterr().out
    cli.main(["runners", "save-logs", "ghr_1", "off"])
    assert asked[-1] == ("ghr_1", {"saveLogs": False})


def test_alerts(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    alert = {"id": "alr_1", "runId": "run_1", "runName": "Import", "text": "No progress for 37 min", "createdAt": "2027-01-15T09:00:00.000Z", "mutedUntil": None}
    qr = SimpleNamespace(alerts=lambda **_: {"alerts": [alert]}, mute_alert=lambda ref, minutes: alert, unmute_alert=lambda ref: alert)
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: qr)
    assert cli.main(["alerts"]) == 0
    assert capsys.readouterr().out == "alr_1  2027-01-15T09:00Z  Import (run_1): No progress for 37 min\n"
    assert cli.main(["alerts", "--mute", "alr_1"]) == 0
    assert "Muted alr_1 for the rest of the run" in capsys.readouterr().out
    assert cli.main(["alerts", "--unmute", "alr_1"]) == 0
    assert "Unmuted alr_1" in capsys.readouterr().out


def test_alerts_to_slack(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(update_alert_settings=lambda c: sent.append(c) or {}))
    monkeypatch.setattr("sys.stdin", io.StringIO("https://hooks.slack.com/services/T0/B0/x\n"))
    assert cli.main(["alerts", "--slack", "on"]) == 0
    assert cli.main(["alerts", "--slack", "off"]) == 0
    assert sent == [{"slack": {"url": "https://hooks.slack.com/services/T0/B0/x"}}, {"slack": None}]
    assert "hooks.slack.com" not in capsys.readouterr().out


def test_audit_all_exports_every_event(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(export_audit=lambda **o: asked.append(o) or []))
    assert cli.main(["audit", "sbx_1", "--all", "--action", "exec.run", "--from", "2027-01-15"]) == 0
    assert asked == [{"sandbox_id": "sbx_1", "action": "exec.run", "from_time": "2027-01-15", "to_time": None}]
    with pytest.raises(SystemExit):
        cli.main(["audit", "--all", "--limit", "5"])


def test_snapshot_disk(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    asked: list[Any] = []
    sbx = SimpleNamespace(snapshot=lambda name, **o: asked.append((name, o)) or {"id": "dsk_1"})
    row = {"id": "dsk_1", "status": "ready", "sizeBytes": 2_000_000, "name": "tools", "kind": "disk"}
    monkeypatch.setattr(cli, "Sandboxes", lambda **_: SimpleNamespace(get=lambda _id: sbx, snapshots=lambda: [row]))
    assert cli.main(["snapshot", "sbx_1", "--name", "tools", "--disk"]) == 0
    assert cli.main(["snapshot", "sbx_1"]) == 0
    assert asked == [("tools", {"memory": None, "disk": True}), (None, {"memory": None, "disk": None})]
    assert cli.main(["snapshots"]) == 0
    assert "tools  (whole disk)" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["snapshot", "sbx_1", "--disk", "--memory"])
