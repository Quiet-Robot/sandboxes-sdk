"""Flows, their versions, and recipes in the Python SDK and the qr
CLI, against the stand-in API in langgraph/tests/fake_api.py (standard library
only).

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
    "name": "Triage, then fix",
    "start": "test",
    "nodes": [
        {"id": "test", "kind": "run", "cmd": "python3 test.py"},
        {"id": "found", "kind": "branch", "cmd": "test -s failures.txt"},
        {"id": "triage", "kind": "model", "prompt": "Tests said:\n{{steps.test.output}}", "output": "decision", "choices": ["code", "flaky"]},
        {"id": "ok", "kind": "approval", "label": "Ask first", "ask": "Apply the fix?"},
        {"id": "fix", "kind": "code", "lang": "python", "code": "print('fixed')", "network": "none"},
        {"id": "pause", "kind": "wait", "seconds": 5},
        {"id": "done", "kind": "end"},
    ],
    "edges": [
        {"from": "test", "to": "found", "when": "always"},
        {"from": "found", "to": "triage"},
        {"from": "found", "to": "done", "when": "fail"},
        {"from": "triage", "to": "ok", "when": "choice:code"},
        {"from": "triage", "to": "pause", "when": "choice:flaky"},
        {"from": "ok", "to": "fix"},
        {"from": "pause", "to": "test"},
    ],
}


@pytest.fixture
def api():
    a = FakeApi()
    yield a
    a.stop()


@pytest.fixture
def qr(api):
    return Sandboxes(api_key="qr_test", base_url=api.url)


def test_recipes_list_and_get(api, qr):
    (r,) = qr.recipes.list()
    assert r["id"] == "fix-until-pass" and r["category"] == "Coding" and r["guards"]["maxLoops"] == 5
    assert qr.recipes.get("fix-until-pass")["graph"]["start"] == "test"
    assert api.calls[-2:] == [("GET", "/recipes"), ("GET", "/recipes/fix-until-pass")]
    qr.recipes.list(level="advanced")
    assert api.calls[-1][1].startswith("/recipes")
    with pytest.raises(SandboxesError) as err:
        qr.recipes.get("nope")
    assert err.value.status == 404 and err.value.code == "not_found"


def test_create_from_a_graph_a_recipe_and_blank(api, qr):
    a = qr.flows.create(GRAPH, name="Mine", guards={"maxLoops": 3}, layout={"test": {"x": 10, "y": 20}})
    assert a["id"].startswith("flw_") and a["name"] == "Mine" and a["runnable"] is True and a["problem"] is None
    assert a["guards"]["maxLoops"] == 3 and a["layout"] == {"test": {"x": 10, "y": 20}} and a["recipe"] is None
    assert [n["kind"] for n in a["graph"]["nodes"]] == ["run", "branch", "model", "approval", "code", "wait", "end"]
    b = qr.flows.create(recipe="fix-until-pass")
    assert b["recipe"] == "fix-until-pass" and b["name"] == "Fix until tests pass"
    c = qr.flows.create()
    assert c["name"] == "Untitled flow" and len(c["graph"]["nodes"]) == 1
    with pytest.raises(ValueError, match="graph or a recipe id"):
        qr.flows.create(GRAPH, recipe="fix-until-pass")
    with pytest.raises(SandboxesError) as err:
        qr.flows.create(recipe="nope")
    assert err.value.status == 400 and err.value.code == "invalid_request"


def test_list_get_update_delete(api, qr):
    a = qr.flows.create(GRAPH)
    b = qr.flows.create(recipe="fix-until-pass", name="Second")
    rows = qr.flows.list()
    assert [f["id"] for f in rows] == [b["id"], a["id"]]
    assert rows[1]["steps"] == 7 and "graph" not in rows[1] and rows[0]["recipe"] == "fix-until-pass"
    assert qr.flows.get(a["id"])["graph"]["start"] == "test"
    saved = qr.flows.update(a["id"], name="Renamed", guards={"maxLoops": 2, "timeSec": 60, "budgetUsd": 1})
    assert saved["name"] == "Renamed" and saved["guards"]["budgetUsd"] == 1 and saved["graph"]["start"] == "test", "fields left out keep their value"
    assert api.calls[-1] == ("PUT", f"/flows/{a['id']}")
    draft = qr.flows.update(a["id"], graph={**GRAPH, "nodes": []})
    assert draft["runnable"] is False and "Add a step" in draft["problem"]
    assert qr.flows.delete(a["id"]) == {"id": a["id"], "deleted": True}
    with pytest.raises(SandboxesError) as err:
        qr.flows.get(a["id"])
    assert err.value.status == 404


def test_versions_list_get_save_restore(api, qr):
    f = qr.flows.create(GRAPH)
    qr.flows.update(f["id"], graph={**GRAPH, "nodes": GRAPH["nodes"][:1], "edges": []})
    assert qr.flows.save_version(f["id"], "One step") == 2
    assert qr.flows.save_version(f["id"]) == 3
    versions = qr.flows.versions(f["id"])
    assert [(v["version"], v["note"], v["steps"]) for v in versions] == [(3, None, 1), (2, "One step", 1), (1, "Created", 7)]
    assert "graph" not in versions[0]
    one = qr.flows.version(f["id"], 1)
    assert len(one["graph"]["nodes"]) == 7 and one["guards"]["maxLoops"] == 5
    back = qr.flows.restore(f["id"], 1)
    assert len(back["graph"]["nodes"]) == 7
    assert qr.flows.versions(f["id"])[0]["note"] == "Restored version 1"
    with pytest.raises(SandboxesError) as err:
        qr.flows.version(f["id"], 99)
    assert err.value.status == 404 and "newest 50" in err.value.message


def test_run_a_flow(api, qr):
    f = qr.flows.create(recipe="fix-until-pass", guards=None)
    a = qr.flows.run(f["id"], guards={"maxLoops": 2}, metadata={"who": "test"})
    assert a["status"] == "queued" and a["flowId"] == f["id"] and a["flowVersion"] == 1
    assert a["guards"]["maxLoops"] == 2 and a["metadata"] == {"who": "test"}
    assert api.calls[-1] == ("POST", f"/flows/{f['id']}/runs")
    b = qr.flows.run(f["id"])
    assert b["guards"] == f["guards"], "guards left out are the flow's"
    c = qr.runs.create(flow=f["id"], size={"cpus": 2})
    assert c["flowId"] == f["id"] and c["size"] == {"cpus": 2}
    assert api.calls[-1] == ("POST", "/runs")
    other = qr.runs.create(recipe="fix-until-pass")
    assert other["flowId"] is None and other["recipe"] == "fix-until-pass"
    assert [r["id"] for r in qr.flows.runs(f["id"])] == [c["id"], b["id"], a["id"]]
    assert [r["id"] for r in qr.flows.runs(f["id"], limit=1)] == [c["id"]]
    with pytest.raises(ValueError, match="just one"):
        qr.runs.create(GRAPH, flow=f["id"])
    with pytest.raises(SandboxesError) as err:
        qr.flows.run("flw_nope")
    assert err.value.status == 404


def test_simulate_a_flow_and_a_recipe(api, qr):
    f = qr.flows.create(GRAPH, guards={"maxLoops": 3})
    sim = qr.flows.simulate(f["id"], size={"cpus": 2})
    assert sim["graph"] == "Triage, then fix" and sim["guards"]["maxLoops"] == 3 and sim["size"] == {"cpus": 2}
    assert sim["forecast"]["trials"] == 2000 and set(sim["forecast"]["estimates"]) == {n["id"] for n in GRAPH["nodes"]}
    assert qr.graphs.simulate(flow=f["id"], guards={"maxLoops": 9})["guards"]["maxLoops"] == 9
    assert qr.graphs.simulate(recipe="fix-until-pass")["recipe"] == "fix-until-pass"
    with pytest.raises(SandboxesError) as err:
        qr.flows.simulate("flw_nope")
    assert err.value.status == 404


def test_agents_list_library_and_use(api, qr):
    assert qr.agents.list() == []
    lib = qr.agents.library()
    assert [a["id"] for a in lib] == ["note-taker", "fix-until-pass"] and "graph" not in lib[0]
    assert qr.agents.library_agent("note-taker")["graph"]["nodes"][0]["kind"] == "agent"
    own = qr.agents.use("note-taker")
    assert own["name"] == "Note taker" and own["recipe"] is None and own["guards"]["maxLoops"] == 1
    assert api.calls[-2:] == [("GET", "/agents/library/note-taker"), ("POST", "/flows")]
    fixer = qr.agents.use("fix-until-pass", name="Fixer")
    assert fixer["recipe"] == "fix-until-pass" and fixer["name"] == "Fixer", "a recipe agent is copied from its recipe"
    (a,) = qr.agents.list()
    assert a["id"] == own["id"] and a["memory"] is True and a["approvals"] == 1 and a["memoryWaiting"] == 0
    with pytest.raises(SandboxesError) as err:
        qr.agents.use("nope")
    assert err.value.status == 404


# -- the CLI -------------------------------------------------------------------


@pytest.fixture
def env(api, monkeypatch):
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setenv("QR_BASE_URL", api.url)
    return api


def test_cli_recipes_list(env, capsys):
    assert main(["recipes", "list"]) == 0
    out = capsys.readouterr().out
    assert "fix-until-pass" in out and "Coding" in out and "Test, fix, test again." in out and "5 loops, 300 s, $0.25" in out
    assert main(["recipes", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == "fix-until-pass"
    assert main(["recipes", "list", "--level", "advanced"]) == 0
    with pytest.raises(SystemExit):
        main(["recipes", "list", "--level", "expert"])


def test_cli_agents(env, capsys):
    assert main(["agents"]) == 0
    assert "no agents yet" in capsys.readouterr().out
    assert main(["agents", "library"]) == 0
    out = capsys.readouterr().out
    assert "note-taker" in out and "Writing" in out and "(needs a Claude key)" in out
    assert "uses: memory, 1 approval" in out and "uses: helper reviewer, GitHub" in out
    assert main(["agents", "use", "note-taker", "--name", "My notes"]) == 0
    fid = capsys.readouterr().out.strip()
    assert fid.startswith("flw_")
    assert main(["agent", "ls"]) == 0
    out = capsys.readouterr().out
    assert fid in out and "My notes" in out and "never run" in out and "uses: memory, 1 approval" in out
    assert main(["agents", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == fid
    assert main(["agents", "use", "nope"]) == 1


def test_cli_flows_create_list_get_delete(env, tmp_path, capsys):
    assert main(["flows", "list"]) == 0
    assert "no flows yet" in capsys.readouterr().out
    assert main(["flows", "create", "--recipe", "fix-until-pass"]) == 0
    first = capsys.readouterr().out.strip()
    assert env.flows[first]["recipe"] == "fix-until-pass"
    f = tmp_path / "flow.json"
    f.write_text(json.dumps({"graph": GRAPH, "guards": {"maxLoops": 2}, "layout": {"test": {"x": 1, "y": 2}}}))
    assert main(["flows", "create", str(f), "--name", "Mine"]) == 0
    second = capsys.readouterr().out.strip()
    saved = env.flows[second]
    assert saved["name"] == "Mine" and saved["guards"]["maxLoops"] == 2 and saved["layout"] == {"test": {"x": 1, "y": 2}}
    g = tmp_path / "graph.json"
    g.write_text(json.dumps(GRAPH))
    assert main(["flows", "create", str(g), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "Triage, then fix"
    assert main(["flows", "create"]) == 0
    blank = capsys.readouterr().out.strip()
    assert env.flows[blank]["name"] == "Untitled flow"
    with pytest.raises(SystemExit, match="graph file or --recipe ID, not both"):
        main(["flows", "create", str(g), "--recipe", "fix-until-pass"])

    assert main(["flows", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4 and lines[0].startswith(blank) and lines[-1].startswith(first)
    assert "ready" in lines[-1] and "2 steps" in lines[-1] and "(from fix-until-pass)" in lines[-1]
    assert main(["flows", "get", second]) == 0
    out = capsys.readouterr().out
    assert "Mine" in out and "guards: 2 loops, 300 s, $0.25" in out and "triage" in out and "model" in out and "Ask first" in out
    assert main(["flow", "get", second, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["graph"]["start"] == "test"
    assert main(["flows", "delete", second]) == 0
    assert capsys.readouterr().out.strip() == f"{second} deleted"
    assert second not in env.flows
    assert main(["flows", "get", second]) == 1, "a flow that is gone exits 1"
    assert "[404 not_found]" in capsys.readouterr().err


def test_cli_flows_create_says_when_it_saved_a_draft(env, tmp_path, capsys):
    f = tmp_path / "empty.json"
    f.write_text(json.dumps({"name": "Empty", "start": "a", "nodes": [], "edges": []}))
    assert main(["flows", "create", str(f)]) == 0
    io = capsys.readouterr()
    assert io.out.strip() in env.flows and "saved as a draft: Add a step" in io.err
    assert main(["flows", "list"]) == 0
    assert "draft" in capsys.readouterr().out


def test_cli_flows_run(env, capsys):
    assert main(["flows", "create", "--recipe", "fix-until-pass"]) == 0
    fid = capsys.readouterr().out.strip()
    assert main(["flows", "run", fid, "--max-loops", "3", "--cpus", "2", "--meta", "k=v"]) == 0
    rid = capsys.readouterr().out.strip()
    run = env.runs[rid]
    assert run["flowId"] == fid and run["flowVersion"] == 1 and run["guards"]["maxLoops"] == 3
    assert run["size"] == {"cpus": 2} and run["metadata"] == {"k": "v"}
    assert main(["flows", "run", fid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["flowId"] == fid
    assert main(["flows", "run", "flw_nope"]) == 1


def test_cli_flows_run_wait_prints_steps(env, capsys):
    assert main(["flows", "create", "--recipe", "fix-until-pass"]) == 0
    fid = capsys.readouterr().out.strip()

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
    assert main(["flows", "run", fid, "--wait"]) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert "test" in lines[1] and "fail" in lines[1] and "1 failed" in lines[1]
    assert "fix" in lines[2] and "done" in lines[-1]


def test_cli_run_start_and_simulate_take_a_flow_or_a_recipe(env, capsys):
    assert main(["flows", "create", "--recipe", "fix-until-pass"]) == 0
    fid = capsys.readouterr().out.strip()
    assert main(["run", "start", "--flow", fid, "--budget", "0.5"]) == 0
    run = env.runs[capsys.readouterr().out.strip()]
    assert run["flowId"] == fid and run["guards"]["budgetUsd"] == 0.5
    assert main(["run", "start", "--recipe", "fix-until-pass"]) == 0
    assert env.runs[capsys.readouterr().out.strip()]["recipe"] == "fix-until-pass"
    assert main(["graph", "simulate", "--flow", fid]) == 0
    assert "Forecast from 2000 simulated runs" in capsys.readouterr().out
    assert main(["graph", "simulate", "--recipe", "fix-until-pass", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["recipe"] == "fix-until-pass"
    with pytest.raises(SystemExit, match="graph file, --recipe ID or --flow ID"):
        main(["graph", "simulate", "--flow", fid, "--recipe", "fix-until-pass"])


def test_validate_export_import_schema(api, qr):
    ok = qr.flows.validate({"graph": GRAPH, "guards": {"maxLoops": 3}})
    assert ok["valid"] is True and ok["sandboxes"] == {"atOnce": 1, "limit": 3, "plan": "free"}
    assert api.calls[-1] == ("POST", "/flows/validate")
    wide = {**GRAPH, "nodes": GRAPH["nodes"] + [{"id": "split", "kind": "fork", "lanes": ["A", "B", "C"]}]}
    no = qr.flows.validate({"graph": wide})
    assert no["valid"] is False and no["problems"][0]["code"] == "plan_limit", "a problem is an answer, not an error"
    assert qr.flows.validate(recipe="fix-until-pass")["valid"] is True
    with pytest.raises(ValueError, match="just one"):
        qr.flows.validate({"graph": GRAPH}, flow="flw_1")
    f = qr.flows.create(GRAPH, name="Mine")
    assert qr.flows.validate(flow=f["id"])["valid"] is True
    doc = qr.flows.export(f["id"])
    assert api.calls[-1] == ("GET", f"/flows/{f['id']}/export")
    assert doc["name"] == "Mine" and "id" not in doc and "layout" not in doc and doc["$schema"].endswith("/flows/schema")
    copy = qr.flows.import_flow(doc, name="Copy")
    assert copy["name"] == "Copy" and copy["id"] != f["id"] and len(copy["graph"]["nodes"]) == 7
    assert qr.flows.schema()["title"] == "Agent Playground flow"


def test_cli_flows_validate_export_update(env, tmp_path, capsys):
    good = tmp_path / "flow.json"
    good.write_text(json.dumps({"name": "Mine", "graph": GRAPH}))
    assert main(["flows", "validate", str(good)]) == 0
    assert "valid: it will run" in capsys.readouterr().out
    wide = tmp_path / "wide.json"
    wide.write_text(json.dumps({"graph": {**GRAPH, "nodes": GRAPH["nodes"] + [{"id": "split", "kind": "fork", "lanes": ["A", "B", "C", "D"]}]}}))
    assert main(["flows", "validate", str(wide)]) == 1
    out = capsys.readouterr().out
    assert "not valid" in out and "Pay as you go" in out and "sandboxes at once: 5 of 3" in out
    assert main(["flows", "create", str(good)]) == 0
    fid = capsys.readouterr().out.strip()
    assert main(["flows", "validate", "--flow", fid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    out_file = tmp_path / "exported.json"
    assert main(["flows", "export", fid, "-o", str(out_file)]) == 0
    doc = json.loads(out_file.read_text())
    assert doc["name"] == "Mine" and "id" not in doc
    doc["name"] = "Edited"
    out_file.write_text(json.dumps(doc))
    assert main(["flows", "update", fid, str(out_file)]) == 0
    assert capsys.readouterr().out.strip() == f"{fid} saved"
    assert main(["flows", "get", fid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "Edited"
    assert main(["flows", "schema"]) == 0
    assert json.loads(capsys.readouterr().out)["title"] == "Agent Playground flow"


def test_ag_ui_says_where_to_connect(api, qr):
    calls = len(api.calls)
    assert qr.flows.ag_ui("flw_1") == {"url": f"{api.url}/api/v1/flows/flw_1/ag-ui", "headers": {"Authorization": "Bearer qr_test"}}
    assert qr.runs.ag_ui("run/1")["url"] == f"{api.url}/api/v1/runs/run%2F1/ag-ui"
    assert len(api.calls) == calls


def test_draft_from_plain_words(api, qr):
    d = qr.flows.draft("every Monday, summarize last week's issues")
    assert api.calls[-1] == ("POST", "/flows/draft")
    assert d["summary"][0] == "Fetches the issues." and d["key"] == "ANTHROPIC_API_KEY" and "flowId" not in d
    assert d["graph"]["nodes"][1]["question"] == "Fetch passed"
    saved = qr.flows.draft("every Monday, summarize last week's issues", key="CLAUDE_WORK", save=True)
    assert saved["key"] == "CLAUDE_WORK" and qr.flows.get(saved["flowId"])["name"] == "Weekly summary"


def test_cli_flows_draft(env, tmp_path, capsys):
    out_file = tmp_path / "drafted.json"
    assert main(["flows", "draft", "every", "Monday,", "summarize", "the", "issues", "-o", str(out_file)]) == 0
    out = capsys.readouterr().out
    assert "1. Fetches the issues." in out and "saved as flw_" in out and "about $0.040" in out
    assert json.loads(out_file.read_text())["graph"]["start"] == "fetch"
    assert main(["flows", "describe", "every Monday, summarize the issues", "--no-save", "--json"]) == 0
    assert "flowId" not in json.loads(capsys.readouterr().out)
