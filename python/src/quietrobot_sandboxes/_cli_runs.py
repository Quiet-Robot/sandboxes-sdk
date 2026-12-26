"""Graph simulation, graph run management, and shared flow/run input helpers for the `qr` CLI."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from ._cli_common import _kv, _print, _usd
from .client import Sandboxes

#: `qr run ACTION ...` manages graph runs; any other `qr run` runs a command.
RUN_ACTIONS = ("start", "list", "ls", "show", "activity", "rerun", "continue", "cancel")


def _graph_args(c: argparse.ArgumentParser) -> None:
    c.add_argument("file", nargs="?", help="a graph as JSON (or - for stdin)")
    c.add_argument("--recipe", metavar="ID", help="a recipe instead of a file (qr recipes list)")
    c.add_argument("--flow", metavar="ID", help="a saved flow instead of a file (qr flows list)")
    c.add_argument("--template", metavar="ID", help="the old name for --recipe")
    _guard_args(c)


def _guard_args(c: argparse.ArgumentParser) -> None:
    c.add_argument("--max-loops", type=int, help="limit: the most loops (default 5)")
    c.add_argument("--time-sec", type=int, help="limit: the most seconds of work (default 3600)")
    c.add_argument("--budget", type=float, metavar="DOLLARS", help="limit: the most it may spend (default 2)")
    c.add_argument("--day-budget", type=float, metavar="DOLLARS", help="limit: the most it may spend in one day (UTC)")
    c.add_argument("--at-limit", choices=["pause", "stop"], help="at a limit: pause until someone continues it (default), or stop")
    c.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
    c.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
    c.add_argument("--memory-mb", type=int)


def _text(path: str) -> str:
    """A file's text, or stdin's for "-" (read once, so a check and a read can share it)."""
    if path == "-":
        from . import cli

        if cli._STDIN is None:
            cli._STDIN = sys.stdin.read()
        return cli._STDIN
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _flow_yaml(path: str) -> Optional[str]:
    """The text when the file holds a flow as YAML (a .yaml or .yml file, or
    stdin that doesn't start with { or [), else None. The API reads the YAML."""
    if path != "-" and not path.lower().endswith((".yaml", ".yml")):
        return None
    text = _text(path)
    if path == "-" and text.lstrip("\ufeff \t\r\n").startswith(("{", "[")):
        return None
    return text


def _is_wrapped_graph_doc(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    return "graph" in data and "nodes" not in data


def _graph_file(path: str) -> dict:
    """A file holds a graph, or {"graph": ..., "guards": ..., ...}. Returns the
    second shape either way."""
    if path != "-" and path.lower().endswith((".yaml", ".yml")):
        raise SystemExit("qr: this command takes a JSON file. Save a YAML flow with `qr flows create FILE.yaml`, then use its id")
    data = json.loads(_text(path))
    if _is_wrapped_graph_doc(data):
        return data
    return {"graph": data}


def _guards_size(a: argparse.Namespace, guards: Optional[dict] = None) -> dict:
    """{guards, size} from the flags, on top of the guards a file gave."""
    guards = dict(guards or {})
    for key, val in (("maxLoops", a.max_loops), ("timeSec", a.time_sec), ("budgetUsd", a.budget), ("dayUsd", a.day_budget), ("atLimit", a.at_limit)):
        if val is not None:
            guards[key] = val
    size = {k: v for k, v in (("cpuClass", a.cpu_class), ("cpus", a.cpus), ("memoryMb", a.memory_mb)) if v is not None}
    return {"guards": guards or None, "size": size or None}


def _graph_source(a: argparse.Namespace) -> dict:
    """{graph | recipe | flow | template, guards, size} from a file or --recipe,
    --flow or --template, and the flags."""
    if sum(bool(v) for v in (a.file, a.recipe, a.flow, a.template)) != 1:
        raise SystemExit("qr: give a graph file, --recipe ID or --flow ID")
    out: dict = {"recipe": a.recipe, "flow": a.flow, "template": a.template}
    data = _graph_file(a.file) if a.file else {}
    if a.file:
        out["graph"] = data["graph"]
    out.update(_guards_size(a, data.get("guards")))
    return out


def _secs(v: Any) -> str:
    return "-" if v is None else f"{v:.0f}s" if v >= 10 else f"{v:.1f}s"


def _guards_text(g: dict) -> str:
    return f"guards: {g.get('maxLoops')} loops, {g.get('timeSec')} s, ${g.get('budgetUsd')}"


def _outcome_pct(outcomes: dict, trials: int, key: str) -> str:
    return f"{100 * (outcomes.get(key) or 0) / trials:.0f}%"


def _dict(d: dict, key: str) -> dict:
    return d.get(key) or {}


def _forecast_guard_hits(f: dict) -> list:
    hits = [(k, v) for k, v in _dict(f, "guardHits").items() if v]
    if not hits:
        return []
    return ["  guards hit  " + "  ".join(f"{k} {100 * v:.0f}%" for k, v in hits)]


def _forecast_text(f: dict) -> str:
    c, t, lo, o = _dict(f, "costUsd"), _dict(f, "seconds"), _dict(f, "loops"), _dict(f, "outcomes")
    n = f.get("trials") or sum(o.values()) or 1
    lines = [
        f"Forecast from {f.get('trials')} simulated runs:",
        f"  cost     p50 {_usd(c.get('p50'))}  p90 {_usd(c.get('p90'))}  max {_usd(c.get('max'))}",
        f"  time     p50 {_secs(t.get('p50'))}  p90 {_secs(t.get('p90'))}",
        f"  loops    mean {lo.get('mean')}  p90 {lo.get('p90')}",
        f"  outcome  done {_outcome_pct(o, n, 'done')}  failed {_outcome_pct(o, n, 'failed')}  stopped by a guard {_outcome_pct(o, n, 'guard')}",
        f"  worst case {_usd(f.get('worstCaseUsd'))}: {f.get('worstCaseWhy') or '-'}",
    ] + _forecast_guard_hits(f)
    return "\n".join(lines)


def _step_line(s: dict) -> str:
    ms = s.get("durationMs")
    took = _secs(ms / 1000) if ms is not None else ""
    cost = _usd(s["costUsd"]) if s.get("costUsd") is not None else ""
    msg = (s.get("message") or "").splitlines()[0] if s.get("message") else ""
    return f"  {s.get('seq', ''):>3}  {s.get('node', ''):<14} {s.get('status', ''):<8} {took:>6} {cost:>8}  {msg}".rstrip()


def _run_line(r: dict) -> str:
    p = r.get("paused") or {}
    why = f" ({p['why']}: qr run continue {r['id']})" if p else f" ({r['stopReason']})" if r.get("stopReason") else f" ({r['error']})" if r.get("error") else ""
    return (
        f"{r['id']:<28} {r.get('status', ''):<9} loops {r.get('loops', 0):<3} {_usd(r.get('costUsd')):>8} "
        f"{_secs(r.get('elapsedSec')):>6}  {r.get('name') or ''}{why}"
    )


def _run_exit(r: dict) -> int:
    return 0 if r.get("status") == "done" else 1


def cmd_graph(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "templates":
        ts = qr.graphs.templates()
        lines = []
        for t in ts:
            g = t.get("guards") or {}
            lines.append(f"{t['id']:<22} {t.get('name') or (t.get('graph') or {}).get('name') or ''}")
            if t.get("description"):
                lines.append(f"  {t['description']}")
            lines.append(f"  {_guards_text(g)}")
        _print(a, ts, "\n".join(lines) or "none")
        return 0
    r = qr.graphs.simulate(**_graph_source(a))
    _print(a, r, _forecast_text(r.get("forecast") or {}))
    return 0


def run_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print JSON")
    common.add_argument("--api-key", help="defaults to $QR_API_KEY")
    common.add_argument("--base-url", help="defaults to $QR_BASE_URL or the hosted service")
    p = argparse.ArgumentParser(prog="qr run", description="Runs of a graph. (qr run -- CMD runs a command in a new sandbox.)")
    sub = p.add_subparsers(dest="action", required=True)
    st = sub.add_parser("start", parents=[common], help="start a run of a graph file, a recipe or a saved flow")
    _graph_args(st)
    st.add_argument("--wait", action="store_true", help="print its steps as they happen until it ends")
    st.add_argument("--meta", action="append", metavar="KEY=VALUE")
    ls = sub.add_parser("list", aliases=["ls"], parents=[common], help="recent runs, newest first")
    ls.add_argument("--limit", type=int)
    sh = sub.add_parser("show", parents=[common], help="a run and its steps")
    sh.add_argument("id")
    sh.add_argument("--wait", action="store_true", help="follow it until it ends")
    ac = sub.add_parser("activity", parents=[common], help="everything a run did, in time order")
    ac.add_argument("id")
    ac.add_argument("--tone", choices=["ok", "fail", "wait", "info"], help="only what went well, wrong or waited (fail: only problems)")
    ac.add_argument("--step", help="only this step's id")
    co = sub.add_parser("continue", parents=[common], help="let a run that paused at a limit go on where it was")
    co.add_argument("id")
    co.add_argument("--budget", type=float, metavar="DOLLARS", help="the new budget for the whole run")
    co.add_argument("--day-budget", type=float, metavar="DOLLARS", help="the new daily limit")
    co.add_argument("--time-sec", type=int, help="the new limit on seconds of work, for the whole run")
    co.add_argument("--max-loops", type=int, help="the new limit on loops, for the whole run")
    co.add_argument("--note", help="words for the agents at work, such as what to try instead")
    co.add_argument("--wait", action="store_true", help="print its steps as they happen until it ends or pauses again")
    sub.add_parser("cancel", parents=[common], help="stop a run").add_argument("id")
    rr = sub.add_parser("rerun", parents=[common], help="rerun a finished run from one of its steps (the steps before it don't run again)")
    rr.add_argument("id")
    rr.add_argument("--step", required=True, help="a step's id in the flow, or a step row id from qr run show --json")
    rr.add_argument("--latest", action="store_true", help="play the saved flow as it is now (after a fix), not the version the run played")
    rr.add_argument("--wait", action="store_true", help="print its steps as they happen until it ends")
    return p


def _follow(qr: Sandboxes, a: argparse.Namespace, run_id: str) -> int:
    if not a.json:
        print("  seq  step           status     took     cost  message")
    r = qr.runs.wait(run_id, on_step=None if a.json else (lambda s, _r: print(_step_line(s), flush=True)))
    _print(a, r, _run_line(r))
    return _run_exit(r)


def _graph_run_start(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.runs.create(**_graph_source(a), metadata=_kv(a.meta, "--meta"))
    if a.wait:
        print(f"qr: started {r['id']}", file=sys.stderr)
        return _follow(qr, a, r["id"])
    _print(a, r, r["id"])
    return 0


def _graph_run_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.runs.list(a.limit)
    _print(a, rows, "\n".join(_run_line(r) for r in rows) or "no runs yet")
    return 0


def _activity_marker(tone: str) -> str:
    return "!" if tone == "fail" else "?" if tone == "wait" else " "


def _graph_run_activity(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.runs.activity(a.id, tone=a.tone, step=a.step)
    lines = [f"{e['n']:>3} {(e.get('at') or '')[11:19]:<8} {_activity_marker(e['tone'])} {e['title']}" for e in r["events"]]
    if r.get("note"):
        lines.append(r["note"])
    _print(a, r, "\n".join(lines) or "nothing yet")
    return 0


def _graph_run_rerun(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.runs.rerun(a.id, a.step, version="latest" if a.latest else None)
    for w in r.get("warnings") or []:
        print(f"qr: {w}", file=sys.stderr)
    if a.wait:
        print(f"qr: started {r['id']} from {r['rerunOf']['label']}", file=sys.stderr)
        return _follow(qr, a, r["id"])
    _print(a, r, r["id"])
    return 0


def _graph_run_continue(qr: Sandboxes, a: argparse.Namespace) -> int:
    limits = (("maxLoops", a.max_loops), ("timeSec", a.time_sec), ("budgetUsd", a.budget), ("dayUsd", a.day_budget))
    r = qr.runs.continue_(a.id, guards={k: v for k, v in limits if v is not None} or None, note=a.note)
    if a.wait:
        return _follow(qr, a, a.id)
    _print(a, r, _run_line(r))
    return 0


def _graph_run_cancel(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.runs.cancel(a.id)
    _print(a, r, _run_line(r))
    return 0


def _graph_run_show(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.wait:
        return _follow(qr, a, a.id)
    r = qr.runs.get(a.id)
    steps = r.get("steps") or []
    _print(a, r, "\n".join([_run_line(r)] + [_step_line(s) for s in steps]))
    return _run_exit(r) if r.get("status") in ("done", "failed", "stopped", "cancelled") else 0


_GRAPH_RUN_ACTIONS = {
    "start": _graph_run_start,
    "list": _graph_run_list,
    "ls": _graph_run_list,
    "activity": _graph_run_activity,
    "rerun": _graph_run_rerun,
    "continue": _graph_run_continue,
    "cancel": _graph_run_cancel,
}


def cmd_graph_run(qr: Sandboxes, a: argparse.Namespace) -> int:
    handler = _GRAPH_RUN_ACTIONS.get(a.action, _graph_run_show)
    return handler(qr, a)


def add_graph_parser(add: Any) -> None:
    gr = add("graph", cmd_graph, "loops and graphs: forecast the cost and time of a graph, a recipe or a flow")
    gr.add_argument("action", choices=["templates", "simulate"], help="templates is the old name for qr recipes list")
    _graph_args(gr)
