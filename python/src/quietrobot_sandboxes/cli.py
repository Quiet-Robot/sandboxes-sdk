"""`qr`: command-line tool for Quiet Robot Sandboxes.

    export QR_API_KEY=qr_live_...
    qr create --egress allowlist --allow pypi.org
    qr exec sbx_123 "python3 -c 'print(42)'"
    qr ls
    qr rm sbx_123

Add --json to any command for machine-readable output.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, List, Optional

from . import __version__
from .client import CommandDeniedError, Sandboxes, SandboxesError


def _print(args: argparse.Namespace, data: Any, text: Optional[str] = None) -> None:
    if args.json or text is None:
        print(json.dumps(data, indent=2))
    else:
        print(text)


def _row(s: dict) -> str:
    return f"{s['id']:<28} {s['status']:<9} {s['cpus']}x{s['memoryMb'] // 1024}GB  {s.get('region') or '-':<5} {s.get('name') or ''}"


def _kv(pairs: Optional[List[str]], flag: str) -> Optional[dict]:
    if not pairs:
        return None
    out = {}
    for p in pairs:
        if "=" not in p:
            raise SystemExit(f"{flag} expects KEY=VALUE, got {p!r}")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def cmd_create(qr: Sandboxes, a: argparse.Namespace) -> int:
    egress = None
    if a.egress or a.allow or a.deny:
        egress = {"mode": a.egress or "allowlist", "allow": a.allow or [], "deny": a.deny or []}
    sbx = qr.create(
        name=a.name,
        template=a.template,
        cpu_class=a.cpu_class,
        cpus=a.cpus,
        memory_mb=a.memory_mb,
        timeout_sec=a.timeout,
        region=a.region,
        snapshot_id=a.snapshot,
        egress=egress,
        env=_kv(a.env, "--env"),
        metadata=_kv(a.meta, "--meta"),
    )
    _print(a, sbx.info, sbx.id)
    return 0


def cmd_ls(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.list(a.status)
    _print(a, rows, "\n".join(_row(s) for s in rows) if rows else "No sandboxes.")
    return 0


def cmd_get(qr: Sandboxes, a: argparse.Namespace) -> int:
    s = qr.get(a.id).info
    _print(a, s)
    return 0


def cmd_exec(qr: Sandboxes, a: argparse.Namespace) -> int:
    sbx = qr.get(a.id)
    cmd = " ".join(a.cmd)

    def pending(e: dict) -> None:
        reason = (e.get("approval") or {}).get("reason") or "a policy rule"
        print(f"Waiting for approval ({reason}). Approve it in the dashboard.", file=sys.stderr)

    try:
        e = sbx.exec(
            cmd,
            cwd=a.cwd,
            env=_kv(a.env, "--env"),
            timeout_ms=a.timeout_ms,
            wait_for_approval=not a.no_wait,
            on_pending=pending,
        )
    except CommandDeniedError as err:
        print(str(err), file=sys.stderr)
        return 126
    if a.json:
        _print(a, e)
    else:
        if e.get("stdout"):
            sys.stdout.write(e["stdout"])
        if e.get("stderr"):
            sys.stderr.write(e["stderr"])
        if e["status"] == "pending_approval":
            print(f"{e['id']} is waiting for approval.", file=sys.stderr)
            return 0
    code = e.get("exitCode")
    return code if isinstance(code, int) else (0 if e["status"] == "completed" else 1)


def cmd_simple(method: str):
    def run(qr: Sandboxes, a: argparse.Namespace) -> int:
        sbx = qr.get(a.id)
        info = getattr(sbx, method)()
        _print(a, info, f"{info['id']} {info['status']}")
        return 0

    return run


def cmd_timeout(qr: Sandboxes, a: argparse.Namespace) -> int:
    info = qr.get(a.id).set_timeout(a.seconds)
    _print(a, info, f"{info['id']} now ends at {info['deadlineAt']}")
    return 0


def cmd_snapshot(qr: Sandboxes, a: argparse.Namespace) -> int:
    snap = qr.get(a.id).snapshot(a.name)
    _print(a, snap, snap["id"])
    return 0


def cmd_snapshots(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.snapshots()
    text = "\n".join(f"{s['id']:<28} {s['status']:<9} {s['sizeBytes'] / 1e6:.1f} MB  {s.get('name') or ''}" for s in rows)
    _print(a, rows, text or "No snapshots.")
    return 0


def cmd_cat(qr: Sandboxes, a: argparse.Namespace) -> int:
    sys.stdout.buffer.write(qr.get(a.id).files.read(a.path))
    return 0


def cmd_put(qr: Sandboxes, a: argparse.Namespace) -> int:
    data = sys.stdin.buffer.read() if a.local == "-" else open(a.local, "rb").read()
    r = qr.get(a.id).files.write(a.path, data)
    _print(a, r, f"Wrote {r['bytes']} bytes to {r['path']}")
    return 0


def cmd_files(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).files.list(a.path)
    text = "\n".join(f"{e['type']:<5} {e['size']:>10}  {e['path']}" for e in r["entries"])
    _print(a, r, text or "(empty)")
    return 0


def cmd_audit(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.get(a.id).audit() if a.id else qr.audit(limit=a.limit)
    text = "\n".join(f"{e['createdAt']}  {e['action']:<22} {e.get('actorLabel') or e['actorKind']}" for e in rows)
    _print(a, rows, text or "No events.")
    return 0


def cmd_usage(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.usage())
    return 0


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print JSON")
    common.add_argument("--api-key", help="defaults to $QR_API_KEY")
    common.add_argument("--base-url", help="defaults to $QR_BASE_URL or the hosted service")

    p = argparse.ArgumentParser(prog="qr", description="Quiet Robot Sandboxes. Options such as --json go after the command.")
    p.add_argument("--version", action="version", version=f"qr {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, fn, help: str, aliases=()):
        sp = sub.add_parser(name, help=help, aliases=list(aliases), parents=[common])
        sp.set_defaults(fn=fn)
        return sp

    c = add("create", cmd_create, "start a sandbox")
    c.add_argument("--name")
    c.add_argument("--template")
    c.add_argument("--cpu-class", choices=["standard", "performance"])
    c.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
    c.add_argument("--memory-mb", type=int)
    c.add_argument("--timeout", type=int, help="session length in seconds")
    c.add_argument("--region")
    c.add_argument("--snapshot", help="start from this snapshot id")
    c.add_argument("--egress", choices=["deny", "allowlist", "open"])
    c.add_argument("--allow", action="append", metavar="RULE", help="allowed domain, IP or CIDR range, optional :port (repeatable)")
    c.add_argument("--deny", action="append", metavar="RULE", help="blocked domain, IP or CIDR range (repeatable)")
    c.add_argument("--env", action="append", metavar="KEY=VALUE")
    c.add_argument("--meta", action="append", metavar="KEY=VALUE")

    ls = add("ls", cmd_ls, "list sandboxes", ["list"])
    ls.add_argument("--status", choices=["starting", "running", "paused", "stopped", "error"])

    add("get", cmd_get, "show one sandbox").add_argument("id")

    e = add("exec", cmd_exec, "run a command (waits for approval if a rule holds it)")
    e.add_argument("id")
    e.add_argument("cmd", nargs=argparse.REMAINDER)
    e.add_argument("--cwd")
    e.add_argument("--env", action="append", metavar="KEY=VALUE")
    e.add_argument("--timeout-ms", type=int)
    e.add_argument("--no-wait", action="store_true", help="return at once if the command needs approval")

    for name, method, help in [("pause", "pause", "pause a sandbox"), ("resume", "resume", "resume a paused sandbox")]:
        add(name, cmd_simple(method), help).add_argument("id")
    add("rm", cmd_simple("destroy"), "destroy a sandbox", ["destroy"]).add_argument("id")

    t = add("timeout", cmd_timeout, "set the deadline to now + seconds")
    t.add_argument("id")
    t.add_argument("seconds", type=int)

    s = add("snapshot", cmd_snapshot, "save a sandbox's files as a snapshot")
    s.add_argument("id")
    s.add_argument("--name")
    add("snapshots", cmd_snapshots, "list snapshots")

    cat = add("cat", cmd_cat, "print a file from a sandbox")
    cat.add_argument("id")
    cat.add_argument("path")
    put = add("put", cmd_put, "upload a local file (or - for stdin)")
    put.add_argument("id")
    put.add_argument("local")
    put.add_argument("path")
    f = add("files", cmd_files, "list a folder in a sandbox")
    f.add_argument("id")
    f.add_argument("path", nargs="?")

    au = add("audit", cmd_audit, "show the audit log (for one sandbox, or the organization)")
    au.add_argument("id", nargs="?")
    au.add_argument("--limit", type=int)
    add("usage", cmd_usage, "show this month's usage and limits")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    if a.command == "exec" and not a.cmd:
        print("qr exec: give a command to run", file=sys.stderr)
        return 2
    try:
        qr = Sandboxes(api_key=a.api_key, base_url=a.base_url)
        return a.fn(qr, a)
    except ValueError as err:
        print(f"qr: {err}", file=sys.stderr)
        return 2
    except SandboxesError as err:
        hint = f" (retry in {err.retry_after} s)" if err.retry_after else ""
        print(f"qr: {err.message} [{err.status} {err.code}]{hint}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
