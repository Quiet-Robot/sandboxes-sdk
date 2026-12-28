"""`qr try`: one project tried several ways, each in its own copy."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from ._cli_common import _print, _usd
from .client import Sandboxes, SandboxesError


def _changed(way: dict) -> str:
    n = len(way["files"]) + way["moreFiles"]
    return f"{n} {'file' if n == 1 else 'files'} changed" if way["status"] in ("done", "stopped") else ""


def _way_lines(way: dict) -> list:
    head = f"  {way['way']}  {way['status']:<8} {_usd(way['costUsd']):<8} {way['agentName']}: {way['direction']}"
    notes = [_changed(way), way["siteUrl"], way["error"], way.get("diff")]
    return [head, *(f"     {n}" for n in notes if n)]


def _show(t: dict) -> str:
    lines = [f"{t['id']}  {t['status']}  {_usd(t['costUsd'])}  {t['folder']}: {t['task']}"]
    for way in t["ways"]:
        lines += _way_lines(way)
    if t["leftOut"]:
        lines.append(f"  Not copied, as they may hold keys: {', '.join(t['leftOut'])}")
    return "\n".join(lines)


def _ways(a: argparse.Namespace) -> list:
    """Each --way with the one --agent, or with an --agent of its own in the same order."""
    agents = a.agent or []
    if len(agents) not in (0, 1, len(a.way)):
        raise ValueError("Give one --agent for every --way, or one for all of them")
    if len(agents) <= 1:
        agents = [agents[0] if agents else "claude-code"] * len(a.way)
    return [{"direction": d, "agent": g} for d, g in zip(a.way, agents)]


def _start(qr: Sandboxes, a: argparse.Namespace) -> int:
    try:
        ways = _ways(a)
    except ValueError as err:
        print(f"qr try start: {err}", file=sys.stderr)
        return 2
    t = qr.tries.start(a.id, a.task, ways, folder=a.folder, max_minutes=a.minutes)
    if a.wait:
        print(f"Started {t['id']}. Waiting for the agents.", file=sys.stderr)
        t = qr.tries.wait(t["id"])
    _print(a, t, _show(t))
    return 0


def _list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.tries.list(a.id)
    _print(a, rows, "\n".join(_show(t) for t in rows) or "No tries yet. qr try start makes one.")
    return 0


def _get(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.tries.get(a.try_id, diff=a.diff)
    _print(a, t, _show(t))
    return 0


def _stop(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.tries.stop(a.try_id, a.way)
    _print(a, t, _show(t))
    return 0


def _keep(qr: Sandboxes, a: argparse.Namespace) -> int:
    try:
        r = qr.tries.keep(a.try_id, a.way, beside=a.beside)
    except SandboxesError as err:
        if err.code != "project_changed":
            raise
        print(f"{err}\nTo put it in a folder next to the project: qr try keep {a.try_id} {a.way} --beside", file=sys.stderr)
        return 1
    undo = f" To undo: qr rewind {r['try']['sandboxId']} --snapshot {r['snapshotId']}" if r["snapshotId"] else ""
    _print(a, r, f"Kept way {a.way} in {r['folder']}.{undo}")
    return 0


def _close(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.tries.close(a.try_id, keep_sandboxes=a.keep_sandboxes)
    _print(a, t, f"Closed {t['id']}. " + ("Its sandboxes are yours to keep." if a.keep_sandboxes else "Its sandboxes are deleted."))
    return 0


def _add_start(actions: Any, common: argparse.ArgumentParser) -> None:
    s = actions.add_parser("start", parents=[common], help="copy the project and start an agent on each way")
    s.set_defaults(fn=_start)
    s.add_argument("id", help="a t3-code or coding-agent sandbox with the project in it")
    s.add_argument("task", help="what every agent is asked to do")
    s.add_argument("--way", action="append", required=True, metavar="DIRECTION", help="one way to try it, 2 to 5 times")
    s.add_argument("--agent", action="append", choices=["claude-code", "codex"], help="once for all ways, or once per --way (default claude-code)")
    s.add_argument("--folder", help="the project's folder, when the sandbox has several")
    s.add_argument("--minutes", type=int, help="when an agent is stopped: 5 to 60 (default 30)")
    s.add_argument("--wait", action="store_true", help="wait until the agents are done")


def add_try_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    t = sub.add_parser("try", parents=[common], help="try one project several ways, each in its own copy, and keep the best")
    actions = t.add_subparsers(dest="action", required=True)
    _add_start(actions, common)

    def add(name: str, fn: Any, text: str, arg: str = "try_id") -> argparse.ArgumentParser:
        p = actions.add_parser(name, parents=[common], help=text)
        p.set_defaults(fn=fn)
        p.add_argument(arg)
        return p

    add("list", _list, "a sandbox's tries", "id")
    add("show", _get, "how each way is doing").add_argument("--diff", action="store_true", help="with the changes line by line")
    add("stop", _stop, "stop the agents; what they changed stays to compare").add_argument("--way", type=int, help="only this one")
    k = add("keep", _keep, "bring one way into the project and delete the copies")
    k.add_argument("way", type=int)
    k.add_argument("--beside", action="store_true", help="put it in a folder next to the project instead")
    c = add("close", _close, "keep nothing and delete the copies")
    c.add_argument("--keep-sandboxes", action="store_true", help="leave the copies as sandboxes of their own")
