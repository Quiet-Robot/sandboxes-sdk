"""Sandbox lifecycle, snapshot, volume, and sizing CLI commands."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from ._cli_common import _create, _create_options, _kv, _print, _row, create_args, keep_machine_time
from .client import Sandboxes


def cmd_create(qr: Sandboxes, a: argparse.Namespace) -> int:
    if getattr(a, "count", None) is not None:
        r = qr.create_many(a.count, **_create_options(a))
        ids = [s.id for s in r["sandboxes"]]
        for err in r["failed"]:
            print(f"qr: a sandbox didn't start: {err.get('message')} [{err.get('code')}]", file=sys.stderr)
        _print(a, {"sandboxes": [s.info for s in r["sandboxes"]], "failed": r["failed"]}, "\n".join(ids))
        return 0 if ids else 1
    sbx = _create(qr, a)
    _print(a, sbx.info, sbx.id)
    return 0


def cmd_ls(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.list(a.status, metadata=_kv(a.meta, "--meta"), limit=a.limit)
    _print(a, rows, "\n".join(_row(s) for s in rows) if rows else "No sandboxes.")
    return 0


def cmd_get(qr: Sandboxes, a: argparse.Namespace) -> int:
    s = qr.get(a.id).info
    _print(a, s)
    return 0


def cmd_simple(method: str):
    def run(qr: Sandboxes, a: argparse.Namespace) -> int:
        sbx = qr.get(a.id)
        info = getattr(sbx, method)()
        _print(a, info, f"{info['id']} {info['status']}")
        return 0

    return run


def cmd_persist(qr: Sandboxes, a: argparse.Namespace) -> int:
    info = qr.get(a.id).persist(name=a.name)
    _print(a, info, f"{info['id']} {info.get('mode', 'persistent')}")
    return 0


def _time_label(sec: int) -> str:
    n, unit = (sec // 86400, "day") if sec % 86400 == 0 else (sec // 3600, "hour") if sec % 3600 == 0 else (sec, "second")
    return f"{n} {unit}{'' if n == 1 else 's'}"


def cmd_keep_machine(qr: Sandboxes, a: argparse.Namespace) -> int:
    info = qr.get(a.id).keep_machine(a.time)
    until = (info.get("storage") or {}).get("machineUntil")
    kept = "until you delete it" if a.time == 0 else "for your plan's default time" if a.time is None else f"for {_time_label(a.time)}"
    _print(a, info, f"{info['id']}: a pause keeps the whole machine {kept}" + (f" (this one until {until})" if until else ""))
    return 0


def cmd_release(qr: Sandboxes, a: argparse.Namespace) -> int:
    if not a.yes:
        print("qr release: this deletes the sandbox's stored copy, and a stop then deletes its files. Add --yes to confirm.", file=sys.stderr)
        return 2
    info = qr.get(a.id).release(confirm=True)
    _print(a, info, f"{info['id']} {info.get('mode', 'ephemeral')}")
    return 0


def _destroy_ids_in_chunks(qr: Sandboxes, ids: list, meta: Any, discard: bool = False) -> dict:
    # destroy_many takes 200 ids a call.
    r: dict = {"destroyed": [], "notFound": [], "failed": [], "more": False}
    for i in range(0, len(ids), 200):
        part = qr.destroy_many(ids[i : i + 200], metadata=meta, discard_volume_changes=discard)
        for k in ("destroyed", "notFound", "failed"):
            r[k] += part[k]
    return r


def _print_rm_warnings(r: dict, has_meta: bool) -> None:
    suffix = " or its metadata doesn't match" if has_meta else ""
    for ref in r["notFound"]:
        print(f"qr: {ref} not found{suffix}", file=sys.stderr)
    for f in r["failed"]:
        print(f"qr: {f['id']} wasn't destroyed: {f.get('message')} [{f.get('code')}]", file=sys.stderr)
    if r["more"]:
        print("qr: more sandboxes match, but the last call couldn't destroy any; run it again", file=sys.stderr)


def cmd_rm(qr: Sandboxes, a: argparse.Namespace) -> int:
    meta = _kv(a.meta, "--meta")
    if not a.ids and not meta:
        print("qr rm: give sandbox ids, or --meta KEY=VALUE to destroy the ones that match. It never destroys everything.", file=sys.stderr)
        return 2
    if len(a.ids) == 1 and not meta:
        info = qr.get(a.ids[0]).destroy(discard_volume_changes=a.discard_volume_changes)
        _print(a, info, f"{info['id']} {info['status']}")
        return 0
    r = (
        _destroy_ids_in_chunks(qr, a.ids, meta, a.discard_volume_changes)
        if a.ids
        else qr.destroy_matching(meta, discard_volume_changes=a.discard_volume_changes)
    )
    _print_rm_warnings(r, bool(meta))
    _print(a, r, "\n".join(r["destroyed"]) if r["destroyed"] else "No sandboxes destroyed.")
    return 1 if any((r["failed"], r["notFound"], r["more"])) else 0


def cmd_timeout(qr: Sandboxes, a: argparse.Namespace) -> int:
    info = qr.get(a.id).set_timeout(a.seconds)
    _print(a, info, f"{info['id']} now has no time limit" if info.get("noTimeLimit") else f"{info['id']} now ends at {info['deadlineAt']}")
    return 0


def cmd_snapshot(qr: Sandboxes, a: argparse.Namespace) -> int:
    snap = qr.get(a.id).snapshot(a.name, memory=a.memory or None, disk=a.disk or None)
    _print(a, snap, snap["id"])
    return 0


def cmd_start_snapshot(qr: Sandboxes, a: argparse.Namespace) -> int:
    return _print_copies(a, qr.start_snapshot(a.id, a.count, name=a.name, timeout_sec=a.timeout))


_SNAPSHOT_NOTES = {"memory": "  (with memory)", "disk": "  (whole disk)"}


def cmd_snapshots(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.snapshots()
    text = "\n".join(f"{s['id']:<28} {s['status']:<9} {s['sizeBytes'] / 1e6:.1f} MB  {s.get('name') or ''}{_SNAPSHOT_NOTES.get(s.get('kind'), '')}" for s in rows)
    _print(a, rows, text or "No snapshots.")
    return 0


def cmd_fork(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).fork(a.count, snapshot_id=a.snapshot, name=a.name, cpu_class=a.cpu_class, cpus=a.cpus, memory_mb=a.memory_mb, disk_gb=a.disk_gb)
    ids = [s.id for s in r["sandboxes"]]
    for err in r.get("errors") or []:
        print(f"qr: a copy failed: {err}", file=sys.stderr)
    _print(a, {"snapshot": r["snapshot"], "sandboxes": [s.info for s in r["sandboxes"]], "errors": r.get("errors")}, "\n".join(ids))
    return 0 if ids else 1


def cmd_clone(qr: Sandboxes, a: argparse.Namespace) -> int:
    return _print_copies(a, qr.get(a.id).clone(a.count, name=a.name, timeout_sec=a.timeout))


def _print_copies(a: argparse.Namespace, r: Any) -> int:
    ids = [s.id for s in r["sandboxes"]]
    for err in r.get("errors") or []:
        print(f"qr: a copy failed: {err}", file=sys.stderr)
    _print(a, {**r, "sandboxes": [s.info for s in r["sandboxes"]]}, "\n".join(ids))
    return 0 if ids else 1


def _has_resize_target(a: argparse.Namespace) -> bool:
    return any((a.cpu_class, a.cpus, a.memory_mb, a.disk_gb))


def cmd_resize(qr: Sandboxes, a: argparse.Namespace) -> int:
    if not _has_resize_target(a):
        print("qr: give --cpus, --memory-mb, --disk-gb or --cpu-class", file=sys.stderr)
        return 2
    s = qr.get(a.id).resize(
        cpu_class=a.cpu_class, cpus=a.cpus, memory_mb=a.memory_mb, disk_gb=a.disk_gb, stop_running=a.stop_running
    )
    _print(a, s.info, f"{a.id} is now {s.id} ({s.info.get('cpus')} vCPU, {s.info.get('memoryMb')} MB, {s.status})")
    return 0


def _ports(ports: list, none: str) -> str:
    return ", ".join(str(p) for p in ports) or none


def cmd_private_networks(qr: Sandboxes, a: argparse.Namespace) -> int:
    networks = qr.private_networks()
    lines = []
    for n in networks:
        lines.append(n["name"])
        lines.extend(f"  {s['address']}  {_ports(s['ports'], 'no port open')}  {s['id']} {s['status']}" for s in n["sandboxes"])
    _print(a, networks, "\n".join(lines) or "No private networks yet. qr create --private-network NAME starts one.")
    return 0


def cmd_private_network(qr: Sandboxes, a: argparse.Namespace) -> int:
    s = qr.get(a.id)
    ports = [] if a.no_ports else a.port
    if a.leave:
        info = s.leave_private_network()
    elif a.network is None and a.host is None and ports is None:
        info = s.info
    else:
        info = s.set_private_network(name=a.network, host=a.host, ports=ports)
    n = info.get("privateNetwork")
    _print(a, info, f"{n['address']} in {n['name']}, open ports: {_ports(n['ports'], 'none')}" if n else f"{info['id']} is in no private network")
    return 0


def cmd_rewind(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).rewind(a.snapshot, a.save_current or None)
    saved = r.get("savedSnapshot")
    _print(a, r, f"{r['sandbox']['id']} rewound" + (f"; saved the state before as {saved['id']}" if saved else ""))
    return 0


def cmd_metrics(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.get(a.id).metrics(a.hours))
    return 0


def cmd_volumes(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.volumes()
    text = "\n".join(f"{v['id']:<24} {v['name']:<20} {v.get('mode', 'exclusive'):<10} {(v.get('sizeBytes') or 0) / 1e6:.1f} MB" for v in rows)
    _print(a, rows, text or "No volumes.")
    return 0


def cmd_undo(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.undo(a.execution)
    saved = r.get("savedSnapshot")
    _print(a, r, f"{r['sandbox']['id']}: files put back to before {a.execution}" + (f"; saved the state before as {saved['id']}" if saved else ""))
    return 0


def cmd_spend_cap(qr: Sandboxes, a: argparse.Namespace) -> int:
    cap = None if a.dollars.lower() == "none" else float(a.dollars)
    _print(a, qr.get(a.id).set_spend_cap(cap), f"{a.id}: spend cap {'removed' if cap is None else f'${cap:g}'}")
    return 0


def add_create_ls_get_parsers(add: Any) -> None:
    cr = add("create", cmd_create, "start a sandbox, or --count N of them in one call")
    create_args(cr)
    cr.add_argument(
        "--idempotency-key",
        metavar="KEY",
        help="a key you make up so retrying after a timeout returns the first answer instead of starting another sandbox (kept 24 hours)",
    )
    cr.add_argument(
        "--count",
        type=int,
        metavar="N",
        help="start N alike sandboxes (1 to 100) in one call and print their ids; with --name they are NAME-1, NAME-2, ...",
    )

    ls = add("ls", cmd_ls, "list sandboxes", ["list"])
    ls.add_argument("--status", choices=["starting", "running", "pausing", "paused", "archived", "stopped", "error"])
    ls.add_argument("--meta", action="append", metavar="KEY=VALUE", help="only sandboxes whose metadata has it (repeatable; all must match)")
    ls.add_argument("--limit", type=int, metavar="N", help="how many at most, newest first (default 100, up to 500)")

    add("get", cmd_get, "show one sandbox").add_argument("id")


def add_copy_and_size_parsers(add: Any) -> None:
    fk = add("fork", cmd_fork, "start copies of a sandbox (its files as they are now)")
    fk.add_argument("id")
    fk.add_argument("--count", type=int, default=1)
    fk.add_argument("--snapshot", help="copy this snapshot instead of taking a new one")
    fk.add_argument("--name")
    fk.add_argument("--cpu-class", choices=["eco", "standard", "performance"], help="a different CPU class for the copies")
    fk.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16], help="a different size for the copies: 1, 2, 4, 8 or 16 vCPUs (qr resize changes a sandbox's own size)")
    fk.add_argument("--memory-mb", type=int)
    fk.add_argument("--disk-gb", type=int, choices=[8, 16, 32], help="a different disk for the copies, in GB")
    cl = add("clone", cmd_clone, "start running copies of a sandbox: memory, programs and files as they are this instant")
    cl.add_argument("id")
    cl.add_argument("--count", type=int, default=1, help="1 to 10")
    cl.add_argument("--name", help="copies are named NAME-1, NAME-2, ...")
    cl.add_argument("--timeout", type=int, help="each copy's time limit in seconds from now")
    rz = add("resize", cmd_resize, "change a sandbox's size (a copy at the new size replaces it and keeps its files and saved state; prints the new id)")
    rz.add_argument("id")
    rz.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16], help="how many vCPUs: 1, 2, 4, 8 or 16 (16 is Performance only); a size we don't offer is refused with size_not_offered")
    rz.add_argument("--memory-mb", type=int)
    rz.add_argument("--disk-gb", type=int, choices=[8, 16, 32])
    rz.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
    rz.add_argument("--stop-running", action="store_true", help="stop streamed commands still running, such as a dev server, and go ahead")
    add("private-networks", cmd_private_networks, "list your private networks and the sandboxes in them")
    pn = add("private-network", cmd_private_network, "show or change a sandbox's private network, its name there and its open ports")
    pn.add_argument("id")
    pn.add_argument("--network", metavar="NAME", help="move it to this network")
    pn.add_argument("--host", metavar="NAME", help="what the others there call it: db is reached at db.internal")
    pn.add_argument("--port", action="append", type=int, metavar="PORT", help="a port the others may reach (repeatable); replaces the open ones")
    pn.add_argument("--no-ports", action="store_true", help="close every port")
    pn.add_argument("--leave", action="store_true", help="take it out of the network for good")
    rw = add("rewind", cmd_rewind, "put a sandbox's files back to a snapshot (the latest by default)")
    rw.add_argument("id")
    rw.add_argument("--snapshot")
    rw.add_argument("--save-current", action="store_true", help="snapshot the current state first")

    m = add("metrics", cmd_metrics, "CPU, memory, disk and network for a sandbox")
    m.add_argument("id")
    m.add_argument("--hours", type=int)
    add("volumes", cmd_volumes, "list volumes")


def add_lifecycle_and_snapshot_parsers(add: Any) -> None:
    for name, method, help in [("pause", "pause", "pause a sandbox"), ("resume", "resume", "resume a paused sandbox")]:
        add(name, cmd_simple(method), help).add_argument("id")
    pe = add("persist", cmd_persist, "make a running ephemeral sandbox persistent, in place (no restart)")
    pe.add_argument("id")
    pe.add_argument("--name", help="give it a name (a persistent sandbox's name also works as its id)")
    km = add("keep-machine", cmd_keep_machine, "how long a pause keeps a persistent sandbox's whole machine (memory, running programs, everything on its disk)")
    km.add_argument("id")
    km.add_argument("time", type=keep_machine_time, help="12h, 30d (an hour to a year), forever for until you delete it, or default for your plan's own")
    rl = add("release", cmd_release, "make a running persistent sandbox ephemeral, in place; deletes its stored copy")
    rl.add_argument("id")
    rl.add_argument("--yes", action="store_true", help="confirm that its stored copy is deleted")
    rm = add("rm", cmd_rm, "destroy sandboxes: by id, or every one whose metadata matches --meta", ["destroy"])
    rm.add_argument("ids", nargs="*", metavar="id", help="sandbox ids or saved sandbox names")
    rm.add_argument(
        "--meta",
        action="append",
        metavar="KEY=VALUE",
        help="destroy the sandboxes not yet stopped whose metadata has every KEY=VALUE given (repeatable); with ids, only those ids that match",
    )
    rm.add_argument(
        "--discard-volume-changes",
        action="store_true",
        help="destroy a sandbox even when the latest changes in its volumes can't be saved; each volume keeps its last saved copy",
    )

    t = add("timeout", cmd_timeout, "set the deadline to now + seconds (0: no time limit)")
    t.add_argument("id")
    t.add_argument("seconds", type=int, help="seconds from now, at least 10; 0 removes the time limit on plans with a card")

    s = add("snapshot", cmd_snapshot, "save a sandbox's files as a snapshot")
    s.add_argument("id")
    s.add_argument("--name")
    what = s.add_mutually_exclusive_group()
    what.add_argument("--memory", action="store_true", help="save its memory and running programs too, to start copies with qr start-snapshot")
    what.add_argument("--disk", action="store_true", help="save its whole disk, system packages included, to start sandboxes of any size with qr create --snapshot; disk_snapshots_unavailable until it is on for your organization")
    st = add("start-snapshot", cmd_start_snapshot, "start running copies from a snapshot saved with --memory")
    st.add_argument("id", help="the snapshot's id")
    st.add_argument("--count", type=int, default=1, help="1 to 100")
    st.add_argument("--name", help="copies are named NAME-1, NAME-2, ...")
    st.add_argument("--timeout", type=int, help="each copy's time limit in seconds from now")
    add("snapshots", cmd_snapshots, "list snapshots")


def add_undo_parser(add: Any) -> None:
    add("undo", cmd_undo, "put a sandbox's files back to just before a command ran").add_argument("execution")


def add_spend_cap_parser(add: Any) -> None:
    sc = add("spend-cap", cmd_spend_cap, "cap what a sandbox may spend (an API key may only lower it)")
    sc.add_argument("id")
    sc.add_argument("dollars", help="a dollar amount, or none")
