"""Flows as YAML in the Python SDK and the qr CLI: YAML text goes to the API
as it is, with Content-Type: application/yaml (the API reads it), and export
asks for ?format=yaml.

    pip install -e python pytest && pytest python/tests
"""

import json
from typing import Any, List, Optional, Tuple

import pytest

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.cli import main

YAML = "name: Mine\ngraph:\n  start: test\n  nodes:\n    - id: test\n      kind: run\n      cmd: pytest -q\n"
FLOW = {"id": "flw_1", "name": "Mine", "graph": {"start": "test", "nodes": [{"id": "test", "kind": "run", "cmd": "pytest -q"}]}, "runnable": True, "problem": None}

Call = Tuple[str, str, Any, Optional[str]]


def fake(calls: List[Call]):
    def request(self: Sandboxes, method: str, path: str, body: Any = None, raw: bool = False, content_type: Optional[str] = None, **_: Any) -> Any:
        calls.append((method, path, body, content_type))
        if raw:
            return YAML.encode()
        if path == "/flows/validate":
            return {"valid": True, "problems": [], "policy": {}}
        return dict(FLOW, name=(body or {}).get("name", "Mine") if isinstance(body, dict) else "Mine")

    return request


@pytest.fixture
def calls(monkeypatch) -> List[Call]:
    got: List[Call] = []
    monkeypatch.setattr(Sandboxes, "request", fake(got))
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setenv("QR_BASE_URL", "https://example.invalid")
    return got


def test_client_sends_yaml_as_yaml(calls):
    qr = Sandboxes(api_key="qr_x", base_url="https://example.invalid")
    assert qr.flows.validate_yaml(YAML)["valid"] is True
    assert qr.flows.create_from_yaml(YAML)["id"] == "flw_1"
    qr.flows.update_from_yaml("flw_1", YAML)
    assert qr.flows.export_yaml("flw_1") == YAML
    assert calls == [
        ("POST", "/flows/validate", YAML, "application/yaml"),
        ("POST", "/flows", YAML, "application/yaml"),
        ("PUT", "/flows/flw_1", YAML, "application/yaml"),
        ("GET", "/flows/flw_1/export?format=yaml", None, None),
    ]


def test_cli_reads_and_writes_yaml_files(calls, tmp_path, capsys):
    f = tmp_path / "flow.yaml"
    f.write_text(YAML)
    assert main(["flows", "validate", str(f)]) == 0
    assert calls[-1] == ("POST", "/flows/validate", YAML, "application/yaml")
    assert main(["flows", "create", str(f), "--name", "Renamed"]) == 0
    assert calls[-2][2:] == (YAML, "application/yaml") and calls[-1][:2] == ("PUT", "/flows/flw_1")
    assert main(["flows", "update", "flw_1", str(f)]) == 0
    assert calls[-1] == ("PUT", "/flows/flw_1", YAML, "application/yaml")
    out = tmp_path / "out.yml"
    assert main(["flows", "export", "flw_1", "-o", str(out)]) == 0
    assert out.read_text() == YAML
    capsys.readouterr()
    assert main(["flows", "export", "flw_1", "--yaml"]) == 0
    assert capsys.readouterr().out == YAML


def test_cli_json_files_still_go_as_json(calls, tmp_path):
    f = tmp_path / "flow.json"
    f.write_text(json.dumps({"name": "Mine", "graph": FLOW["graph"]}))
    assert main(["flows", "validate", str(f)]) == 0
    assert calls[-1][3] is None and isinstance(calls[-1][2], dict)


def test_cli_stdin_yaml_or_json(calls, monkeypatch):
    import io

    import quietrobot_sandboxes.cli as cli

    for text, kind in ((YAML, "application/yaml"), (json.dumps({"graph": FLOW["graph"]}), None)):
        monkeypatch.setattr(cli, "_STDIN", None)
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        assert main(["flows", "validate", "-"]) == 0
        assert calls[-1][3] == kind


def test_run_and_simulate_point_yaml_to_flows_create(calls, tmp_path):
    f = tmp_path / "flow.yaml"
    f.write_text(YAML)
    with pytest.raises(SystemExit, match="qr flows create FILE.yaml"):
        main(["graph", "simulate", str(f)])
