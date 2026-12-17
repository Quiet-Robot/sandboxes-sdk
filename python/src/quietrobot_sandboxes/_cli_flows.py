"""Agent Playground flows, agents, and recipes CLI commands."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from ._cli_common import _kv, _print
from ._cli_runs import _flow_yaml, _follow, _graph_file, _guard_args, _guards_size, _guards_text, _run_exit, _run_line, _step_line, _text
from .client import Sandboxes


def _flow_line(f: dict) -> str:
    steps = f["steps"] if "steps" in f else len((f.get("graph") or {}).get("nodes") or [])
    made = f"  (from {f['recipe']})" if f.get("recipe") else ""
    return f"{f['id']:<22} {'ready' if f.get('runnable') else 'draft':<6} {steps:>2} steps  {f.get('name') or ''}{made}"


def cmd_recipes(qr: Sandboxes, a: argparse.Namespace) -> int:
    rs = qr.recipes.list(level=getattr(a, "level", None))
    lines = []
    for r in rs:
        key = "  (needs a Claude key)" if r.get("needsKey") else ""
        lines.append(f"{r['id']:<22} {r.get('level') or '':<9} {r.get('category') or '':<9} {r.get('name') or ''}{key}")
        if r.get("description"):
            lines.append(f"  {r['description']}")
        lines.append(f"  {_guards_text(r.get('guards') or {})}")
    _print(a, rs, "\n".join(lines) or "none")
    return 0


def _memory_use_part(x: dict) -> list:
    if not x.get("memory"):
        return []
    waiting = x.get("memoryWaiting") or 0
    return [f"memory, {waiting} to approve" if waiting else "memory"]


def _uses_text(x: dict) -> str:
    """What an agent uses, in a few words: memory, approvals, skills, helpers and apps."""
    parts = _memory_use_part(x)
    if x.get("approvals"):
        n = x["approvals"]
        parts.append(f"{n} approval{'' if n == 1 else 's'}")
    parts += [f"skill {k}" for k in x.get("skills") or []]
    parts += [f"helper {h}" for h in x.get("helpers") or []]
    parts += list(x.get("apps") or [])
    return ", ".join(parts)


def _format_agent_entry(x: dict) -> list:
    last = (x.get("lastRun") or {}).get("status") or "never run"
    lines = [f"{x['id']:<22} {'ready' if x.get('runnable') else 'draft':<6} {last:<10} {x.get('name') or ''}"]
    if x.get("purpose"):
        lines.append(f"  {x['purpose']}")
    uses = _uses_text(x)
    if uses:
        lines.append(f"  uses: {uses}")
    if x.get("problem"):
        lines.append(f"  can't run yet: {x['problem']}")
    return lines


def _agents_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.agents.list()
    lines = [line for x in rows for line in _format_agent_entry(x)]
    _print(a, rows, "\n".join(lines) or "no agents yet (qr agents library, then qr agents use ID)")
    return 0


def _agents_library(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.agents.library()
    lines = []
    for x in rows:
        key = "  (needs a Claude key)" if x.get("needsKey") else ""
        lines.append(f"{x['id']:<22} {x.get('category') or '':<9} {x.get('name') or ''}{key}")
        lines.append(f"  {x.get('purpose') or ''}")
        uses = _uses_text(x)
        if uses:
            lines.append(f"  uses: {uses}")
    _print(a, rows, "\n".join(lines) or "none")
    return 0


def _warn_if_draft(f: dict) -> None:
    if not f.get("runnable") and f.get("problem"):
        print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)


def _agents_use(qr: Sandboxes, a: argparse.Namespace) -> int:
    f = qr.agents.use(a.id, name=a.name)
    _warn_if_draft(f)
    _print(a, f, f["id"])
    return 0


_AGENT_ACTIONS = {
    "list": _agents_list,
    "ls": _agents_list,
    "library": _agents_library,
    "use": _agents_use,
}


def cmd_agents(qr: Sandboxes, a: argparse.Namespace) -> int:
    action = getattr(a, "action", None) or "list"
    handler = _AGENT_ACTIONS.get(action)
    if handler is None:
        raise SystemExit(f"qr: unknown agents action {action}")
    return handler(qr, a)


def _flows_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.flows.list()
    _print(a, rows, "\n".join(_flow_line(f) for f in rows) or "no flows yet (qr flows create --recipe ID)")
    return 0


def _create_flow_from_args(qr: Sandboxes, a: argparse.Namespace) -> dict:
    y = _flow_yaml(a.file) if a.file else None
    if y is not None:
        f = qr.flows.create_from_yaml(y)
        return qr.flows.update(f["id"], name=a.name) if a.name else f
    data = _graph_file(a.file) if a.file else {}
    return qr.flows.create(data.get("graph"), recipe=a.recipe, name=a.name or data.get("name"), guards=data.get("guards"), layout=data.get("layout"))


def _flows_create(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.file and a.recipe:
        raise SystemExit("qr: give a graph file or --recipe ID, not both")
    f = _create_flow_from_args(qr, a)
    _warn_if_draft(f)
    _print(a, f, f["id"])
    return 0


def _flows_run(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.flows.run(a.id, metadata=_kv(a.meta, "--meta"), **_guards_size(a))
    if a.wait:
        print(f"qr: started {r['id']}", file=sys.stderr)
        return _follow(qr, a, r["id"])
    _print(a, r, r["id"])
    return 0


def _flows_logs(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.follow:
        return _follow(qr, a, a.id)
    r = qr.runs.get(a.id)
    _print(a, r, "\n".join([_run_line(r)] + [_step_line(st) for st in r.get("steps") or []]))
    return _run_exit(r) if r.get("status") in ("done", "failed", "stopped", "cancelled") else 0


def _flows_delete(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.flows.delete(a.id), f"{a.id} deleted")
    return 0


def _extract_rules(data: Any) -> Any:
    if isinstance(data, dict) and isinstance(data.get("graph"), dict):
        data = data["graph"]
    if isinstance(data, dict) and isinstance(data.get("policy"), dict):
        data = data["policy"]
    return data.get("rules") if isinstance(data, dict) else data


def _flows_rules_test(qr: Sandboxes, a: argparse.Namespace) -> int:
    rules = _extract_rules(json.loads(_text(a.file)))
    try:
        args = json.loads(a.args) if a.args else {}
    except ValueError:
        raise SystemExit('qr: --args must be JSON, like \'{"amount": 750}\'')
    call: dict = {"tool": a.tool, "args": args}
    if a.app:
        call["app"] = a.app
    r = qr.flows.test_rules(rules or [], call, step=a.step)
    rule = r.get("rule") or {}
    suffix = f"\n  rule: {rule.get('description')}" if rule.get("description") else ""
    _print(a, r, f"{r['decision']}: {r['why']}{suffix}")
    return 0


def _run_flow_validation(qr: Sandboxes, a: argparse.Namespace) -> dict:
    if not a.file:
        return qr.flows.validate(flow=a.flow)
    y = _flow_yaml(a.file)
    return qr.flows.validate_yaml(y) if y is not None else qr.flows.validate(_graph_file(a.file))


def _format_validation_lines(v: dict) -> list:
    lines = ["valid: it will run" if v.get("valid") else "not valid:"]
    for p in v.get("problems") or []:
        path = f" ({p['path']})" if p.get("path") else ""
        lines.append(f"  {p['message']}{path}")
    sb = v.get("sandboxes") or {}
    if sb.get("atOnce") is not None:
        lines.append(f"  sandboxes at once: {sb['atOnce']} of {sb.get('limit')}")
    lines += [f"  {step}: {note}" for step, note in (v.get("policy") or {}).items()]
    return lines


def _flows_validate(qr: Sandboxes, a: argparse.Namespace) -> int:
    if bool(a.file) == bool(a.flow):
        raise SystemExit("qr: give a flow file or --flow ID")
    v = _run_flow_validation(qr, a)
    _print(a, v, "\n".join(_format_validation_lines(v)))
    return 0 if v.get("valid") else 1


def _write_draft_output(d: dict, output: str) -> None:
    doc = {"name": d.get("name"), "graph": d.get("graph"), "guards": d.get("guards")}
    with open(output, "w") as f:
        f.write(json.dumps(doc, indent=2) + "\n")


def _format_draft_lines(d: dict, output: Optional[str]) -> list:
    lines = [d.get("name") or "Drafted flow"]
    lines += [f"  {i}. {s}" for i, s in enumerate(d.get("summary") or [], 1)]
    if d.get("flowId"):
        lines.append(f"saved as {d['flowId']} (qr flows run {d['flowId']} --wait)")
    if output:
        lines.append(f"written to {output}")
    if d.get("costUsd") is not None:
        lines.append(f"drafting cost about ${d['costUsd']:.3f} on your key")
    return lines


def _flows_draft(qr: Sandboxes, a: argparse.Namespace) -> int:
    d = qr.flows.draft(" ".join(a.description), key=a.key, save=not a.no_save)
    if a.output:
        _write_draft_output(d, a.output)
    _print(a, d, "\n".join(_format_draft_lines(d, a.output)))
    return 0


def _flows_export(qr: Sandboxes, a: argparse.Namespace) -> int:
    as_yaml = a.yaml or bool(a.output and a.output.lower().endswith((".yaml", ".yml")))
    text = qr.flows.export_yaml(a.id).rstrip("\n") if as_yaml else json.dumps(qr.flows.export(a.id), indent=2)
    if a.output:
        with open(a.output, "w") as fh:
            fh.write(text + "\n")
        print(f"qr: wrote {a.output}", file=sys.stderr)
    else:
        print(text)
    return 0


def _update_flow_from_file(qr: Sandboxes, a: argparse.Namespace) -> dict:
    y = _flow_yaml(a.file)
    if y is not None:
        f = qr.flows.update_from_yaml(a.id, y)
        return qr.flows.update(a.id, name=a.name) if a.name else f
    data = _graph_file(a.file)
    return qr.flows.update(a.id, name=a.name or data.get("name"), graph=data.get("graph"), guards=data.get("guards"), layout=data.get("layout"))


def _flows_update(qr: Sandboxes, a: argparse.Namespace) -> int:
    f = _update_flow_from_file(qr, a)
    _warn_if_draft(f)
    _print(a, f, f"{a.id} saved")
    return 0


def _flows_schema(qr: Sandboxes, _a: argparse.Namespace) -> int:
    print(json.dumps(qr.flows.schema(), indent=2))
    return 0


def _read_memory_input(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path) as fh:
        return fh.read()


def _apply_memory_update(qr: Sandboxes, a: argparse.Namespace) -> None:
    if not (a.set or a.auto_approve):
        return
    content = _read_memory_input(a.set) if a.set else None
    auto_approve = None if not a.auto_approve else a.auto_approve == "on"
    qr.flows.update_memory(a.id, content=content, auto_approve=auto_approve)


def _format_memory_waiting(waiting: list) -> list:
    if not waiting:
        return []
    lines = []
    for w in waiting:
        lines.append(f"\nwaiting {w['id']}: {w.get('step') or 'an agent'}: {w.get('reason') or ''}".rstrip())
        lines += [f"  {l['op']} {l['text']}" for l in w.get("diff") or [] if l["op"] != " "]
    lines.append("\napprove or reject these in the dashboard: the flow's Flow settings > Memory")
    return lines


def _flows_memory(qr: Sandboxes, a: argparse.Namespace) -> int:
    _apply_memory_update(qr, a)
    m = qr.flows.memory(a.id)
    waiting = qr.flows.memory_changes(a.id, status="pending") if m.get("pending") else []
    state = "on" if m.get("on") else "off (turn on with graph.memory: true)"
    who = "agents' updates saved on their own" if m.get("autoApprove") else "agents' updates wait for a person"
    lines = [f"memory {state}, {who}", m.get("content") or "(empty)"] + _format_memory_waiting(waiting)
    _print(a, {**m, "waiting": waiting}, "\n".join(lines))
    return 0


def _flows_get(qr: Sandboxes, a: argparse.Namespace) -> int:
    f = qr.flows.get(a.id)
    g = f.get("graph") or {}
    lines = [_flow_line(f)]
    if f.get("problem"):
        lines.append(f"  can't run yet: {f['problem']}")
    lines.append(f"  {_guards_text(f.get('guards') or {})}")
    lines += [f"  {n.get('id', ''):<14} {n.get('kind') or 'run':<8} {n.get('label') or ''}".rstrip() for n in g.get("nodes") or []]
    _print(a, f, "\n".join(lines))
    return 0


_FLOW_ACTIONS = {
    "list": _flows_list,
    "ls": _flows_list,
    "create": _flows_create,
    "run": _flows_run,
    "logs": _flows_logs,
    "delete": _flows_delete,
    "rm": _flows_delete,
    "rules-test": _flows_rules_test,
    "validate": _flows_validate,
    "draft": _flows_draft,
    "describe": _flows_draft,
    "export": _flows_export,
    "update": _flows_update,
    "schema": _flows_schema,
    "memory": _flows_memory,
}


def cmd_flows(qr: Sandboxes, a: argparse.Namespace) -> int:
    handler = _FLOW_ACTIONS.get(a.action, _flows_get)
    return handler(qr, a)


def add_flows_and_agents_parsers(sub: Any, common: argparse.ArgumentParser) -> None:
    fl = sub.add_parser("flows", aliases=["flow"], help="saved flows: list, get, create (from a JSON file or a recipe), draft (from plain words), update, validate, export, run, delete")
    fl.set_defaults(fn=cmd_flows)
    fa = fl.add_subparsers(dest="action", required=True)
    fa.add_parser("list", aliases=["ls"], parents=[common], help="your flows, newest change first")
    fa.add_parser("get", parents=[common], help="a flow and its steps (--json for its whole graph)").add_argument("id")
    fc = fa.add_parser("create", parents=[common], help="save a new flow from a graph file or a recipe (blank with neither); prints its id")
    fc.add_argument("file", nargs="?", help="a graph as JSON, or {graph, guards, layout, name} as JSON or YAML (.yaml/.yml; - for stdin)")
    fc.add_argument("--recipe", metavar="ID", help="start from a recipe (qr recipes list)")
    fc.add_argument("--name")
    fr = fa.add_parser("run", parents=[common], help="run a flow; guards left out are the flow's")
    fr.add_argument("id")
    _guard_args(fr)
    fr.add_argument("--wait", action="store_true", help="print its steps as they happen until it ends")
    fr.add_argument("--meta", action="append", metavar="KEY=VALUE")
    fa.add_parser("delete", aliases=["rm"], parents=[common], help="delete a flow and its versions (its runs stay)").add_argument("id")
    fv = fa.add_parser("validate", aliases=["check"], parents=[common], help="check a flow file (JSON or YAML) or a saved flow without running it; exits 1 when it wouldn't run")
    fv.add_argument("file", nargs="?", help="a flow file, JSON or YAML (.yaml/.yml; - for stdin)")
    fv.add_argument("--flow", metavar="ID", help="a saved flow instead of a file")
    fk = fa.add_parser("rules-test", parents=[common], help="try a flow's action rules on one tool call, without saving or running anything")
    fk.add_argument("file", help="a JSON file of the rules (a list), a policy ({rules}) or a flow ({graph}); - for stdin")
    fk.add_argument("--tool", required=True, help="the tool: Bash, WebFetch..., or an app's tool name")
    fk.add_argument("--app", help="the app connection's id, for an app's tool")
    fk.add_argument("--args", metavar="JSON", help="the call's arguments as JSON, like '{\"amount\": 750}'")
    fk.add_argument("--step", help="only the rules that cover this agent step")
    fd = fa.add_parser("draft", aliases=["describe"], parents=[common], help="draft a flow from plain words with your saved Claude key, and save it")
    fd.add_argument("description", nargs="+", help="what the flow should do, in plain words")
    fd.add_argument("--key", metavar="SECRET", help="the saved Claude key to draft with (default ANTHROPIC_API_KEY)")
    fd.add_argument("--no-save", action="store_true", help="only print it; don't save a flow")
    fd.add_argument("-o", "--output", metavar="FILE", help="also write the flow JSON to a file")
    fe = fa.add_parser("export", parents=[common], help="a flow as JSON or YAML, to keep, edit or copy (qr flows create FILE)")
    fe.add_argument("id")
    fe.add_argument("-o", "--output", metavar="FILE", help="write it to a file instead of printing it (a .yaml or .yml file gets YAML)")
    fe.add_argument("--yaml", action="store_true", help="YAML instead of JSON")
    fu = fa.add_parser("update", parents=[common], help="save a flow file (JSON or YAML) over a flow (fields the file leaves out keep their value)")
    fu.add_argument("id")
    fu.add_argument("file", help="a flow file, JSON or YAML (.yaml/.yml; - for stdin)")
    fu.add_argument("--name")
    fa.add_parser("schema", parents=[common], help="the flow JSON schema, for editors")
    fm = fa.add_parser("memory", parents=[common], help="a flow's memory between runs and the agents' changes waiting for a person")
    fm.add_argument("id")
    fm.add_argument("--set", metavar="FILE", help="write the memory from a Markdown file (or - for stdin)")
    fm.add_argument("--auto-approve", choices=["on", "off"], help="save agents' updates without a person (on needs the dashboard)")
    fl_logs = fa.add_parser("logs", parents=[common], help="a run's steps and what each printed (-f follows it until it ends)")
    fl_logs.add_argument("id", help="a run id (run_…), as qr flows run prints it")
    fl_logs.add_argument("-f", "--follow", action="store_true")
    _add_agents_and_recipes_parsers(sub, common)


def _add_agents_and_recipes_parsers(sub: Any, common: argparse.ArgumentParser) -> None:
    ag = sub.add_parser("agents", aliases=["agent"], parents=[common], help="agents: your flows with an agent step, and ready-made ones to copy")
    ag.set_defaults(fn=cmd_agents, action=None)
    aa = ag.add_subparsers(dest="action")
    aa.add_parser("list", aliases=["ls"], parents=[common], help="your flows with an agent step: what each uses, its last run, memory changes waiting")
    aa.add_parser("library", parents=[common], help="ready-made agents to copy")
    au = aa.add_parser("use", parents=[common], help="copy a Library agent into your flows; prints the new flow's id")
    au.add_argument("id", help="a Library agent's id (qr agents library)")
    au.add_argument("--name", help="the flow's name (default the agent's)")

    rc = sub.add_parser("recipes", aliases=["recipe"], help="recipes: ready-made flows to start from")
    rc.set_defaults(fn=cmd_recipes)
    rl = rc.add_subparsers(dest="action", required=True).add_parser("list", aliases=["ls"], parents=[common], help="the recipes, with their level and default guards")
    rl.add_argument("--level", choices=["everyday", "advanced"], help="only this level")
