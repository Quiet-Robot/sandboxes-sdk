"""Loops and graphs in the Python SDK and the qr CLI, against the stand-in API
in langgraph/tests/fake_api.py (standard library only).

    pip install -e python pytest && pytest python/tests
"""

import json
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "langgraph", "tests"))
from fake_api import FakeApi  # noqa: E402

from quietrobot_sandboxes import Sandboxes, SandboxesError  # noqa: E402
from quietrobot_sandboxes.cli import main  # noqa: E402

GRAPH = {
    "name": "Count to three",
    "start": "count",
    "nodes": [{"id": "count", "kind": "run", "cmd": "echo 1"}, {"id": "done", "kind": "end"}],
    "edges": [{"from": "count", "to": "count", "when": "fail"}, {"from": "count", "to": "done", "when": "pass"}],
}


@pytest.fixture
def api():
    a = FakeApi()
    yield a
    a.stop()


@pytest.fixture
def qr(api):
    return Sandboxes(api_key="qr_test", base_url=api.url)


def test_templates_and_simulate(api, qr):
    (t,) = qr.graphs.templates()
    assert t["id"] == "fix-until-pass" and t["guards"]["maxLoops"] == 5
    sim = qr.graphs.simulate(template="fix-until-pass", guards={"maxLoops": 3}, size={"cpus": 2})
    assert sim["template"] == "fix-until-pass" and sim["guards"]["maxLoops"] == 3 and sim["size"] == {"cpus": 2}
    assert sim["forecast"]["trials"] == 2000
    assert qr.graphs.simulate(GRAPH)["graph"] == "Count to three"
    with pytest.raises(ValueError, match="just one of a graph, a recipe id or a flow id"):
        qr.graphs.simulate()
    with pytest.raises(ValueError):
        qr.graphs.simulate(GRAPH, template="fix-until-pass")
    with pytest.raises(SandboxesError) as err:
        qr.graphs.simulate({"nodes": []})
    assert err.value.status == 400 and err.value.code == "bad_graph"


def test_create_list_get_cancel(api, qr):
    run = qr.runs.create(GRAPH, guards={"budgetUsd": 0.1}, metadata={"who": "test"})
    assert run["status"] == "queued" and run["guards"]["budgetUsd"] == 0.1 and run["metadata"] == {"who": "test"}
    other = qr.runs.create(template="fix-until-pass")
    assert [r["id"] for r in qr.runs.list()] == [other["id"], run["id"]]
    assert [r["id"] for r in qr.runs.list(limit=1)] == [other["id"]]
    assert qr.runs.get(run["id"])["graph"] == GRAPH
    assert qr.runs.cancel(run["id"])["status"] == "cancelled"
    with pytest.raises(SandboxesError) as err:
        qr.runs.get("run_nope")
    assert err.value.status == 404


def test_wait_reports_each_step_change(api, qr):
    run = qr.runs.create(GRAPH)

    def play():
        time.sleep(0.1)
        api.advance(run["id"], [{"node": "count", "status": "fail"}])
        time.sleep(0.1)
        api.advance(run["id"], [{"node": "count", "status": "ok"}, {"node": "done", "status": "ok"}], "done")

    threading.Thread(target=play).start()
    seen = []
    done = qr.runs.wait(run["id"], on_step=lambda s, r: seen.append((s["seq"], s["node"], s["status"])), interval=0.02)
    assert done["status"] == "done"
    assert seen == [(1, "count", "fail"), (2, "count", "ok"), (3, "done", "ok")]


def test_wait_times_out(api, qr):
    run = qr.runs.create(GRAPH)
    with pytest.raises(SandboxesError) as err:
        qr.runs.wait(run["id"], timeout_sec=0.05, interval=0.02)
    assert err.value.code == "run_timeout"


def test_external_run_reports_steps_until_a_guard_stops_it(api, qr):
    import datetime

    run = qr.runs.create(GRAPH, mode="external", guards={"maxLoops": 2})
    assert run["mode"] == "external" and run["status"] == "running"
    t0 = datetime.datetime(2026, 12, 4, 10, 0, 0)
    a = qr.runs.report_step(run["id"], "count", "running", sandbox_id="sbx_1", snapshot_id="snp_1", started_at=t0)
    assert a["stop"] is False and a["step"]["sandboxId"] == "sbx_1" and a["step"]["startedAt"] == "2026-12-04T10:00:00+00:00"
    assert qr.runs.report_step(run["id"], "count", "fail", message="not yet")["step"]["seq"] == 1, "a running step is updated"
    assert qr.runs.report_step(run["id"], "count", "running")["stop"] is False
    qr.runs.report_step(run["id"], "count", "fail")
    stop = qr.runs.report_step(run["id"], "count", "running")
    assert stop["stop"] is True and "loop guard" in stop["reason"]
    assert qr.runs.get(run["id"])["status"] == "stopped"


def test_external_run_finish(api, qr):
    run = qr.runs.create(GRAPH, mode="external")
    qr.runs.report_step(run["id"], "count", "ok")
    done = qr.runs.finish(run["id"], "failed", error="boom")
    assert done["status"] == "failed" and done["error"] == "boom"


# -- the CLI -------------------------------------------------------------------


@pytest.fixture
def env(api, monkeypatch):
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setenv("QR_BASE_URL", api.url)
    return api


def test_cli_graph_templates_and_simulate(env, tmp_path, capsys):
    assert main(["graph", "templates"]) == 0
    out = capsys.readouterr().out
    assert "fix-until-pass" in out and "5 loops, 300 s, $0.25" in out
    f = tmp_path / "g.json"
    f.write_text(json.dumps({"graph": GRAPH, "guards": {"maxLoops": 2}}))
    assert main(["graph", "simulate", str(f), "--budget", "0.5"]) == 0
    out = capsys.readouterr().out
    assert "Forecast from 2000 simulated runs" in out and "p90 $0.0014" in out and "worst case $0.0031" in out
    assert main(["graph", "simulate", "--template", "fix-until-pass", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["template"] == "fix-until-pass"
    with pytest.raises(SystemExit, match="graph file, --recipe ID or --flow ID"):
        main(["graph", "simulate"])


def test_cli_run_start_list_show_cancel(env, tmp_path, capsys):
    f = tmp_path / "g.json"
    f.write_text(json.dumps(GRAPH))
    assert main(["run", "start", str(f), "--max-loops", "3", "--meta", "k=v"]) == 0
    rid = capsys.readouterr().out.strip()
    run = env.runs[rid]
    assert run["guards"]["maxLoops"] == 3 and run["metadata"] == {"k": "v"}
    assert main(["run", "list"]) == 0
    assert rid in capsys.readouterr().out
    env.advance(rid, [{"node": "count", "status": "ok", "durationMs": 1830, "costUsd": 0.0001, "message": "counted\nmore"}], "done")
    assert main(["run", "show", rid]) == 0
    out = capsys.readouterr().out
    assert "done" in out and "count" in out and "1.8s" in out and "counted" in out and "more" not in out
    other = env.graphs("POST", ["runs"], {}, {"template": "fix-until-pass"})[1]["id"]
    assert main(["run", "--json", "cancel", other]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "cancelled"
    assert main(["run", "show", other]) == 1, "a run that did not finish done exits 1"


def test_cli_run_start_wait_prints_steps(env, capsys):
    def play():
        for _ in range(100):
            if env.runs:
                break
            time.sleep(0.02)
        rid = next(iter(env.runs))
        env.advance(rid, [{"node": "test", "status": "fail", "message": "1 failed"}])
        time.sleep(1.2)
        env.advance(rid, [{"node": "fix", "status": "ok"}, {"node": "test", "status": "ok"}], "done")

    threading.Thread(target=play).start()
    assert main(["run", "start", "--template", "fix-until-pass", "--wait"]) == 0
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert "test" in lines[1] and "fail" in lines[1] and "1 failed" in lines[1]
    assert "fix" in lines[2] and "done" in lines[-1]


def test_cli_run_with_a_command_still_runs_a_command(env, monkeypatch):
    # `qr run -- start` runs a program named start; only a bare action word manages graph runs.
    from quietrobot_sandboxes import cli

    called = []
    monkeypatch.setattr(cli, "cmd_run", lambda qr, a: called.append(a.cmd) or 0)
    assert main(["run", "--", "start", "x"]) == 0
    assert main(["run", "--upload", ".", "--", "npm", "test"]) == 0
    assert called == [["start", "x"], ["npm", "test"]]
    assert env.runs == {}
