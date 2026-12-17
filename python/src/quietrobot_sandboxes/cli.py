"""`qr`: command-line tool for Quiet Robot Sandboxes.

    qr login                              # sign in with your browser (or: export QR_API_KEY=qr_live_...)
    qr create --egress allowlist --allow pypi.org
    qr exec sbx_123 "python3 -c 'print(42)'"
    qr ls
    qr shell sbx_123                      # an interactive terminal
    qr cp ./src sbx_123:app               # copy a file or folder in (or out)
    qr expose sbx_123 3000                # a preview URL for a web server
    qr link sbx_123 3000 --expires 1h     # a private link that stops working in an hour
    qr run --upload . -- npm test         # start, upload, run, clean up
    qr graph simulate fix.json            # what a graph will cost before it runs
    qr run start fix.json --wait          # run a graph, print its steps as they happen
    qr flows create --recipe fix-until-pass   # save a flow from a recipe (qr recipes list)
    qr flows run flw_123 --wait           # run a saved flow
    qr flows export flw_123 -o flow.json  # the flow as JSON; edit it, then:
    qr flows validate flow.json           # check it (plan limits, Policies) without running
    qr flows export flw_123 -o flow.yaml  # the same flow as YAML; create, update and validate take it back
    qr flows rules-test rules.json --tool create_refund --args '{"amount": 750}'   # what the action rules do with a call
    qr flows draft "every Monday, summarize last week's issues and ask me before posting"
    qr flows memory flw_123               # what its agents remember between runs, and changes waiting
    qr agents                             # your flows with an agent step; qr agents library: ready-made ones
    qr agents use research-assistant      # copy one from the Library into your flows
    qr secrets roll OPENAI_API_KEY        # paste the new key; it's tested, then swapped in
    qr approvals                          # commands waiting for a person
    qr rm sbx_123

Add --json to any command for machine-readable output.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shlex
import sys
import tarfile
import threading
from typing import Any, List, Optional

from . import __version__
from . import _cli_account
from .docs import search_docs
from .client import Channels, CommandDeniedError, Sandbox, Sandboxes, SandboxesError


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


def _limit(text: str, flag: str) -> dict:
    """requests=200,usd=2 -> {"requests": 200, "usd": 2.0}"""
    out: dict = {}
    for part in text.split(","):
        k, _, v = part.strip().partition("=")
        try:
            if k == "requests":
                out["requests"] = int(v)
            elif k == "usd":
                out["usd"] = float(v.lstrip("$"))
            else:
                raise ValueError
        except ValueError:
            raise SystemExit(f"{flag} expects requests=N and/or usd=X, got {text!r}")
    return out


def _secret_budgets(pairs: Optional[List[str]]) -> Optional[dict]:
    if not pairs:
        return None
    out = {}
    for p in pairs:
        name, sep, rest = p.partition(":")
        if not sep:
            raise SystemExit(f"--secret-budget expects NAME:requests=N,usd=X, got {p!r}")
        out[name] = _limit(rest, "--secret-budget")
    return out


def _rules(lines: List[str]) -> List[dict]:
    """'POST,GET /v1/chat/completions /v1/models/*' -> {"methods": [...], "paths": [...]}"""
    out = []
    for line in lines:
        words = line.split()
        if len(words) < 2:
            raise SystemExit(f"--rule expects methods then paths, like 'POST /v1/chat/completions', got {line!r}")
        out.append({"methods": words[0].split(","), "paths": words[1:]})
    return out


def _describe_limit(lim: Optional[dict]) -> str:
    if not lim:
        return ""
    parts = []
    if lim.get("requests") is not None:
        parts.append(f"{lim['requests']} calls")
    if lim.get("usd") is not None:
        parts.append(f"${lim['usd']:g}")
    return " / ".join(parts)


def cmd_wallets(qr: Sandboxes, a: argparse.Namespace) -> int:
    action = a.action or "list"
    out: Any
    if action in ("list", "ls"):
        rows = qr.wallets()
        text = "\n".join(f"{w['name']:<16} {w['address']}  chains {', '.join(map(str, w['rules'].get('chains', []))) or 'none (set rules)'}" for w in rows) or "no wallets yet (make one on the dashboard's Wallets page, or: qr wallets create NAME)"
        _cli_account._print(a, rows, text)
    elif action == "create":
        rules = json.loads(open(a.rules).read()) if a.rules else None
        out = qr.create_wallet(a.name, rules=rules)
        _cli_account._print(a, out, f"made {out['name']}: {out['address']}\nit signs nothing until its rules are set: qr wallets rules {out['name']} --set rules.json")
    elif action == "rules":
        out = qr.set_wallet_rules(a.name, json.loads(open(a.set).read())) if a.set else qr.wallet(a.name)
        _cli_account._print(a, out["rules"], json.dumps(out["rules"], indent=2))
    elif action == "requests":
        rows = qr.wallet_requests(status=a.status, wallet=a.wallet_name)
        text = "\n".join(f"{r['createdAt'][:19]}  {r['status']:<8} {r.get('wallet', ''):<12} {r['summary']}" for r in rows) or "no requests"
        _cli_account._print(a, rows, text)
    elif action == "delete":
        out = qr.delete_wallet(a.name)
        _cli_account._print(a, out, f"deleted {out['name']} and its key")
    else:
        raise SystemExit(f"qr wallets: unknown action {action}")
    return 0


def cmd_secrets(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "limits":
        return cmd_secret_limits(qr, a)
    return _cli_account.cmd_secrets(qr, a, _describe_limit)


def cmd_secret_limits(qr: Sandboxes, a: argparse.Namespace) -> int:
    changes: dict = {}
    if a.clear_rules:
        changes["rules"] = None
    elif a.rule:
        changes["rules"] = _rules(a.rule)
    if a.clear_budget:
        changes["budget"] = None
    else:
        budget: dict = {}
        if a.per_run:
            budget["perRun"] = _limit(a.per_run, "--per-run")
        if a.per_month:
            budget["perMonth"] = _limit(a.per_month, "--per-month")
        if a.usd_per_request is not None:
            budget["usdPerRequest"] = a.usd_per_request
        if budget:
            current = next((s for s in qr.secrets() if s["name"] == a.name), None)
            changes["budget"] = {**((current or {}).get("budget") or {}), **budget}
    if getattr(a, "clear_spend", False):
        changes["spend"] = None
    elif getattr(a, "spend", None):
        try:
            changes["spend"] = json.loads(a.spend)
        except ValueError:
            raise SystemExit('qr: --spend must be JSON, like \'{"provider": "privacy", "autoUnder": 5000, "blockOver": 20000}\'')
    if not changes:
        raise SystemExit("nothing to change: pass --rule, --per-run, --per-month, --usd-per-request, --clear-rules, --clear-budget, --spend or --clear-spend")
    _print(a, qr.update_secret(a.name, **changes), f"{a.name}: rules and budget saved")
    return 0


def cmd_spend(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "holds":
        holds = qr.spend_holds(a.status)
        _print(a, holds, "\n".join(f"{h['id']}  {h['status']:<9} {h['summary']}" for h in holds) or "nothing is waiting")
        return 0
    try:
        rules = json.loads(a.rules)
        event = json.loads(a.event) if a.event else None
        call = json.loads(a.call) if a.call else None
    except ValueError:
        raise SystemExit("qr: --rules, --event and --call must be JSON")
    r = qr.test_spend_rules(rules, event=event, call=call)
    _print(a, r, f"{r['action']}: {r['reason']}")
    return 0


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


def _create(qr: Sandboxes, a: argparse.Namespace) -> Sandbox:
    return qr.create(**_create_options(a))


def _create_options(a: argparse.Namespace) -> dict:
    # Only what was asked for: everything left out comes from the organization's
    # default network (the dashboard's Policies page). --allow alone means allowlist.
    egress: dict = {}
    if a.egress or a.allow:
        egress["mode"] = a.egress or "allowlist"
    if a.allow:
        egress["allow"] = a.allow
    if a.deny:
        egress["deny"] = a.deny
    if a.lock is not None:
        egress["lock"] = a.lock
    key = getattr(a, "idempotency_key", None)
    return dict(
        **({"idempotency_key": key} if key else {}),
        name=a.name,
        template=a.template,
        cpu_class=a.cpu_class,
        cpus=a.cpus,
        memory_mb=a.memory_mb,
        disk_gb=getattr(a, "disk_gb", None),
        timeout_sec=a.timeout,
        region=a.region,
        snapshot_id=a.snapshot,
        egress=egress or None,
        env=_kv(a.env, "--env"),
        metadata=_kv(a.meta, "--meta"),
        secrets=a.secret,
        secret_budgets=_secret_budgets(a.secret_budget),
        channels=a.channel,
        wallets=getattr(a, "wallet", None),
        ephemeral=a.ephemeral or None,
        auto_pause_sec=a.auto_pause,
        browser_login=a.login,
        browser=_browser(a),
    )


def _browser(a: argparse.Namespace) -> "dict | None":
    """--chrome or --light and --timezone/--locale/--screen/--proxy/--signed, as the create option browser.
    Left out, browser-agent starts as Chrome and browser light (the server decides)."""
    b = {k: v for k, v in (("timezone", a.browser_timezone), ("locale", a.browser_locale), ("screen", a.browser_screen), ("proxy", a.browser_proxy), ("signed", a.browser_signed or None), ("residential", a.browser_residential)) if v}
    if getattr(a, "browser_no_raw_cdp", False):
        b["rawCdp"] = False
    if getattr(a, "light", False):
        return {"mode": "light", **b}
    if a.chrome or b:
        return {"mode": "chrome", **b}
    return None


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
    cmd = _command(a.cmd)

    pending = _pending
    return _run(sbx, cmd, a, pending)


def _pending(e: dict) -> None:
    reason = (e.get("approval") or {}).get("reason") or "a policy rule"
    print(f"Waiting for approval ({reason}). Approve it in the dashboard.", file=sys.stderr)


def _command(parts: List[str]) -> str:
    """One argument is a shell string as typed; several are joined with quoting kept."""
    return parts[0] if len(parts) == 1 else shlex.join(parts)


def _write(stream):
    def w(d: str) -> None:
        stream.write(d)
        stream.flush()

    return w


def _run(sbx: Sandbox, cmd: str, a: argparse.Namespace, pending=_pending) -> int:
    """Runs cmd, streaming its output unless --json. Returns its exit code."""
    stdin = None
    if getattr(a, "stdin", None):
        stdin = sys.stdin.read() if a.stdin == "-" else open(a.stdin).read()
    if getattr(a, "background", False):
        p = sbx.spawn(cmd, cwd=a.cwd, env=_kv(a.env, "--env"), timeout_ms=a.timeout_ms, stdin=stdin, on_pending=pending)
        _print(a, p.execution, p.id)
        return 0
    stream = not a.json
    try:
        e = sbx.exec(
            cmd,
            cwd=a.cwd,
            env=_kv(a.env, "--env"),
            timeout_ms=a.timeout_ms or (600_000 if stream else None),
            stdin=stdin,
            on_stdout=_write(sys.stdout) if stream else None,
            on_stderr=_write(sys.stderr) if stream else None,
            wait_for_approval=not getattr(a, "no_wait", False),
            on_pending=pending,
        )
    except CommandDeniedError as err:
        print(str(err), file=sys.stderr)
        return 126
    if a.json:
        _print(a, e)
    elif e["status"] == "pending_approval":
        print(f"{e['id']} is waiting for approval.", file=sys.stderr)
        return 0
    elif e.get("timedOut"):
        print("qr: the command timed out", file=sys.stderr)
    code = e.get("exitCode")
    return code if isinstance(code, int) else (0 if e["status"] == "completed" else 1)


def cmd_simple(method: str):
    def run(qr: Sandboxes, a: argparse.Namespace) -> int:
        sbx = qr.get(a.id)
        info = getattr(sbx, method)()
        _print(a, info, f"{info['id']} {info['status']}")
        return 0

    return run


def cmd_rm(qr: Sandboxes, a: argparse.Namespace) -> int:
    meta = _kv(a.meta, "--meta")
    if not a.ids and not meta:
        print("qr rm: give sandbox ids, or --meta KEY=VALUE to destroy the ones that match. It never destroys everything.", file=sys.stderr)
        return 2
    if len(a.ids) == 1 and not meta:
        info = qr.get(a.ids[0]).destroy()
        _print(a, info, f"{info['id']} {info['status']}")
        return 0
    if a.ids:
        # destroy_many takes 200 ids a call.
        r: dict = {"destroyed": [], "notFound": [], "failed": [], "more": False}
        for i in range(0, len(a.ids), 200):
            part = qr.destroy_many(a.ids[i : i + 200], metadata=meta)
            for k in ("destroyed", "notFound", "failed"):
                r[k] += part[k]
    else:
        r = qr.destroy_matching(meta)
    for ref in r["notFound"]:
        print(f"qr: {ref} not found" + (" or its metadata doesn't match" if meta else ""), file=sys.stderr)
    for f in r["failed"]:
        print(f"qr: {f['id']} wasn't destroyed: {f.get('message')} [{f.get('code')}]", file=sys.stderr)
    if r["more"]:
        print("qr: more sandboxes match, but the last call couldn't destroy any; run it again", file=sys.stderr)
    _print(a, r, "\n".join(r["destroyed"]) if r["destroyed"] else "No sandboxes destroyed.")
    return 1 if r["failed"] or r["notFound"] or r["more"] else 0


def cmd_timeout(qr: Sandboxes, a: argparse.Namespace) -> int:
    info = qr.get(a.id).set_timeout(a.seconds)
    _print(a, info, f"{info['id']} now has no time limit" if info.get("noTimeLimit") else f"{info['id']} now ends at {info['deadlineAt']}")
    return 0


def cmd_snapshot(qr: Sandboxes, a: argparse.Namespace) -> int:
    snap = qr.get(a.id).snapshot(a.name)
    _print(a, snap, snap["id"])
    return 0


def cmd_editor(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).open_editor(a.execution)
    if r.get("status") == "ready":
        _print(a, r, r["url"])
        return 0
    _print(a, r, f"Waiting for approval. Once someone approves it, run: qr editor {a.id} --execution {r.get('executionId')}")
    return 3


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
    _print(a, qr.usage(a.days))
    return 0


def cmd_ai_usage(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.ai_key_usage(days=a.days, key=a.key)
    money = lambda n: "$0" if not n else (f"${n:.4f}" if n < 0.01 else f"${n:.3f}" if n < 1 else f"${n:.2f}")
    lines = [f"Your AI keys, {r['from']} to {r['to']}: {money(r['total']['usd'])} estimated, {r['total']['requests']} calls"]
    for k in r["keys"]:
        lines.append(f"  {k['key']}  {money(k['total']['usd'])}")
        for s in k["bySource"]:
            tokens = s["tokensIn"] + s["tokensOut"] + s["cacheRead"] + s["cacheWrite"]
            lines.append(f"    {s['label']:<18} {s['requests']:>6} calls  {tokens:>10} tokens  {money(s['usd'])}")
    if not r["keys"]:
        lines.append("  No calls with your AI keys in this window.")
    lines.append("Estimated at list price; your provider's bill is the record.")
    _print(a, r, "\n".join(lines))
    return 0


def cmd_logs(qr: Sandboxes, a: argparse.Namespace) -> int:
    e = qr.execution(a.execution)
    if e["status"] != "running" or not a.follow:
        if a.json:
            _print(a, e)
        else:
            sys.stdout.write(e.get("stdout") or "")
            sys.stderr.write(e.get("stderr") or "")
        return 0
    from .client import Process

    e = Process(qr, e).wait(_write(sys.stdout), _write(sys.stderr))
    code = e.get("exitCode")
    return code if isinstance(code, int) else 0


def cmd_kill(qr: Sandboxes, a: argparse.Namespace) -> int:
    e = qr.request("POST", f"/executions/{a.execution}/kill", {"signal": a.signal})
    _print(a, e, f"{e['id']} {e['status']}")
    return 0


def cmd_shell(qr: Sandboxes, a: argparse.Namespace) -> int:
    """An interactive terminal: raw keyboard in, screen out, resized with the window."""
    sbx = qr.get(a.id)
    cols, rows = os.get_terminal_size() if sys.stdout.isatty() else (100, 30)
    t = sbx.terminal(cols=cols, rows=rows, cmd=_command(a.cmd) if a.cmd else None, on_pending=_pending)
    if t.execution["status"] != "running":
        print(f"qr: terminal {t.execution['status']}", file=sys.stderr)
        return 1
    tty = sys.stdin.isatty()
    old = None
    if tty:
        import signal
        import termios
        import tty as ttymod

        old = termios.tcgetattr(sys.stdin.fileno())
        ttymod.setraw(sys.stdin.fileno())

        def on_resize(*_):
            try:
                c, r = os.get_terminal_size()
                t.resize(c, r)
            except Exception:
                pass

        signal.signal(signal.SIGWINCH, on_resize)

    def pump() -> None:
        fd = sys.stdin.fileno()
        while not t.done:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            try:
                if not data:
                    t.close_stdin()
                    break
                t.send_stdin(data.decode("utf-8", "replace"))
            except SandboxesError:
                break

    threading.Thread(target=pump, daemon=True).start()
    out = sys.stdout.buffer
    try:
        for _, data in t:
            out.write(data.encode())
            out.flush()
    finally:
        if old is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old)
    return t.exit_code or 0


def _split(target: str):
    """sbx_123:path -> ("sbx_123", "path"); a local path -> (None, path)."""
    if ":" in target and not os.path.exists(target):
        sid, _, path = target.partition(":")
        if sid and "/" not in sid:
            return sid, path or "."
    return None, target


def upload(sbx: Sandbox, local: str, remote: str) -> str:
    """Copies a local file or folder into the sandbox. Folders go as one tar."""
    if os.path.isdir(local):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name in sorted(os.listdir(local)):
                if name in (".git", "node_modules", ".venv", "__pycache__"):
                    continue
                tar.add(os.path.join(local, name), arcname=name)
        tmp = ".qr/upload.tgz"
        sbx.exec("mkdir -p ~/.qr")
        sbx.files.write(tmp, buf.getvalue())
        q = shlex.quote(remote)
        e = sbx.exec(f"mkdir -p {q} && tar -xzf ~/{tmp} -C {q} && rm -f ~/{tmp}")
        if e.get("exitCode") != 0:
            raise SandboxesError(500, "upload_failed", e.get("stderr") or "tar failed")
        return f"Copied {local} to {remote} ({len(buf.getvalue())} bytes compressed)"
    with open(local, "rb") as f:
        data = f.read()
    if remote.endswith("/") or remote == ".":
        remote = remote.rstrip("/") + "/" + os.path.basename(local) if remote != "." else os.path.basename(local)
    r = sbx.files.write(remote, data)
    return f"Wrote {r['bytes']} bytes to {r['path']}"


def download(sbx: Sandbox, remote: str, local: str) -> str:
    q = shlex.quote(remote)
    is_dir = sbx.exec(f"test -d {q}").get("exitCode") == 0
    if is_dir:
        tmp = ".qr/download.tgz"
        e = sbx.exec(f"mkdir -p ~/.qr && tar -czf ~/{tmp} -C {q} .")
        if e.get("exitCode") != 0:
            raise SandboxesError(500, "download_failed", e.get("stderr") or "tar failed")
        data = sbx.files.read(tmp)
        sbx.exec(f"rm -f ~/{tmp}")
        os.makedirs(local, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            try:
                tar.extractall(local, filter="data")
            except TypeError:  # Python before 3.12
                tar.extractall(local)
        return f"Copied {remote} to {local}"
    data = sbx.files.read(remote)
    if os.path.isdir(local):
        local = os.path.join(local, os.path.basename(remote.rstrip("/")))
    with open(local, "wb") as f:
        f.write(data)
    return f"Wrote {len(data)} bytes to {local}"


def cmd_cp(qr: Sandboxes, a: argparse.Namespace) -> int:
    src_id, src = _split(a.src)
    dst_id, dst = _split(a.dst)
    if bool(src_id) == bool(dst_id):
        print("qr cp: one side must be a sandbox path (sbx_123:path), the other a local path", file=sys.stderr)
        return 2
    if dst_id:
        msg = upload(qr.get(dst_id), src, dst)
    else:
        msg = download(qr.get(src_id), src, dst)
    print(msg)
    return 0


def cmd_ports(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.get(a.id).ports.list()
    def when(p: dict) -> str:
        return " (expired)" if p.get("expired") else (f" (expires {p['expiresAt']})" if p.get("expiresAt") else "")

    text = "\n".join(f"{p['port']:<6} {p['access']:<8} {p['url']}{when(p)}" + (f"\n       share: {p['shareUrl']}" if p.get("shareUrl") else "") for p in rows)
    _print(a, rows, text or "No ports exposed.")
    return 0


def cmd_expose(qr: Sandboxes, a: argparse.Namespace) -> int:
    p = qr.get(a.id).ports.expose(a.port, "public" if a.public else "private", expires_in=a.expires)
    text = p["url"] + (f"\nShare link (signs a browser in): {p['shareUrl']}" if p.get("shareUrl") else "")
    if p.get("expiresAt"):
        text += f"\nExpires {p['expiresAt']}"
    _print(a, p, text)
    return 0


def cmd_link(qr: Sandboxes, a: argparse.Namespace) -> int:
    p = qr.get(a.id).ports.link(a.port, expires_in=a.expires)
    _print(a, p, p["shareUrl"] + (f"\nExpires {p['expiresAt']}" if p.get("expiresAt") else ""))
    return 0


def cmd_unexpose(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.get(a.id).ports.close(a.port)
    _print(a, rows, f"Port {a.port} closed.")
    return 0


def cmd_fork(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).fork(a.count, snapshot_id=a.snapshot, name=a.name, cpu_class=a.cpu_class, cpus=a.cpus, memory_mb=a.memory_mb, disk_gb=a.disk_gb)
    ids = [s.id for s in r["sandboxes"]]
    for err in r.get("errors") or []:
        print(f"qr: a copy failed: {err}", file=sys.stderr)
    _print(a, {"snapshot": r["snapshot"], "sandboxes": [s.info for s in r["sandboxes"]], "errors": r.get("errors")}, "\n".join(ids))
    return 0 if ids else 1


def cmd_clone(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).clone(a.count, name=a.name, timeout_sec=a.timeout)
    ids = [s.id for s in r["sandboxes"]]
    for err in r.get("errors") or []:
        print(f"qr: a copy failed: {err}", file=sys.stderr)
    _print(a, {**r, "sandboxes": [s.info for s in r["sandboxes"]]}, "\n".join(ids))
    return 0 if ids else 1


def cmd_policy(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.policy()
    d = r.get("defaults") or {}
    lines = ["Defaults for new sandboxes:"]
    net = d.get("egressMode", "?")
    if d.get("egressAllow"):
        net += " (" + ", ".join(d["egressAllow"]) + ")"
    lines.append(f"  network      {net}{' locked' if d.get('egressLock') else ''}")
    if d.get("egressDeny"):
        lines.append(f"  always block {', '.join(d['egressDeny'])}")
    lines.append(f"  time limit   {d.get('timeoutSec')} s")
    lines.append(f"  at once      {d.get('maxConcurrent')}")
    cap = d.get("spendCapUsd")
    lines.append(f"  spend cap    {'none' if cap is None else f'${cap}'}")
    rules = [x for x in r.get("approvalRules") or [] if x.get("enabled")]
    lines.append(f"Approval rules ({len(rules)} on):")
    for x in rules:
        lines.append(f"  {x.get('pattern')}  {x.get('description') or ''}".rstrip())
    lines.append("Change them on the dashboard's Policies page.")
    _print(a, r, "\n".join(lines))
    return 0


def cmd_resize(qr: Sandboxes, a: argparse.Namespace) -> int:
    if not (a.cpu_class or a.cpus or a.memory_mb or a.disk_gb):
        print("qr: give --cpus, --memory-mb, --disk-gb or --cpu-class", file=sys.stderr)
        return 2
    s = qr.get(a.id).resize(cpu_class=a.cpu_class, cpus=a.cpus, memory_mb=a.memory_mb, disk_gb=a.disk_gb)
    _print(a, s.info, f"{a.id} is now {s.id} ({s.info.get('cpus')} vCPU, {s.info.get('memoryMb')} MB, {s.status})")
    return 0


def cmd_rewind(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).rewind(a.snapshot, a.save_current or None)
    saved = r.get("savedSnapshot")
    _print(a, r, f"{r['sandbox']['id']} rewound" + (f"; saved the state before as {saved['id']}" if saved else ""))
    return 0


def cmd_metrics(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.get(a.id).metrics(a.hours))
    return 0


def _msg_line(m: dict) -> str:
    body = m.get("body")
    text = body if isinstance(body, str) else json.dumps(body)
    who = (m.get("from") or {}).get("label") or ""
    return f"{m['seq']:>6}  {who:<28} {text}"


def cmd_channels(qr: Optional[Sandboxes], a: argparse.Namespace) -> int:
    """Channels: from your machine with an API key, or inside a sandbox started
    with --channel (through $QR_CHANNELS_URL, no key)."""
    ch = qr.channels if qr is not None else Channels.in_sandbox()
    if a.action in ("list", "ls"):
        rows = ch.list()
        text = "\n".join(f"{c['name']:<32} last {c['lastSeq']:<7} kept {c['messages']:<7} waiting {c['waiting']}" for c in rows)
        _print(a, rows, text or "No channels yet. qr channels send <name> <message> makes one.")
    elif a.action == "send":
        raw = sys.stdin.read() if a.body == "-" else a.body
        try:
            body = json.loads(raw) if a.as_json else raw
        except ValueError:
            print("qr channels send: --json-body was given but the message isn't JSON", file=sys.stderr)
            return 2
        m = ch.send(a.name, body)
        _print(a, m, f"sent #{m['seq']} to {a.name}")
    elif a.action == "read":
        after: Any = a.after
        while True:
            r = ch.read(a.name, after=after, limit=a.limit, wait=25 if a.follow else a.wait)
            if a.json:
                for m in r["messages"]:
                    print(json.dumps(m), flush=True)
            else:
                for m in r["messages"]:
                    print(_msg_line(m), flush=True)
                if not r["messages"] and not a.follow:
                    print("No messages." if after in (0, "0") else f"No messages after #{after}.")
            after = r["next"]
            if not a.follow:
                break
    elif a.action == "take":
        m = ch.take(a.name, lease_sec=a.lease, wait=a.wait)
        if m is None:
            _print(a, None, "Nothing to take.")
            return 3
        _print(a, m, _msg_line(m) + (f"\n(ack it within {a.lease} s: qr channels ack {a.name} {m['seq']})" if a.lease else ""))
    elif a.action == "ack":
        _print(a, ch.ack(a.name, a.seq), f"acked #{a.seq}")
    elif a.action == "delete":
        _print(a, ch.delete(a.name), f"deleted {a.name} and its messages")
    return 0


def _usd(n: Any) -> str:
    return "-" if n is None else f"${n:.4f}" if n < 1 else f"${n:.2f}"


def cmd_runners(qr: Sandboxes, a: argparse.Namespace) -> int:
    """GitHub Actions runners: connections, recent jobs with their cost, savings, and the app install link."""
    gr = qr.github_runners
    if a.action in ("list", "ls"):
        rows = gr.list()
        text = "\n".join(
            f"{p['id']:<24} {p['name']:<24} {p.get('source', 'token'):<6} {p['cpus']} vCPU {p['cpuClass']:<12} "
            f"{'on' if p['enabled'] else 'off':<4} forks {p.get('forkPullRequests', 'block')}"
            for p in rows
        )
        _print(a, rows, text or "No GitHub connections. qr runners app prints the link that installs the GitHub App.")
    elif a.action == "jobs":
        rows = gr.jobs(limit=a.limit, repo=a.repo, status=a.status)
        text = "\n".join(
            f"{j['repo']:<28} {(j.get('jobName') or str(j['githubJobId']))[:28]:<28} {j['status']:<9} {j['cpus']} vCPU "
            f"cost {_usd(j.get('costUsd')):<9} github {_usd(j.get('githubUsd'))}"
            for j in rows
        )
        _print(a, rows, text or "No jobs yet. Put runs-on: quietrobot in a workflow.")
    elif a.action == "job":
        r = gr.job(a.job)
        j = r["job"]
        steps = "\n".join(f"  {(st.get('conclusion') or '-'):<10} {st.get('name', '')}  {st['seconds']} s" if st.get("seconds") is not None else f"  {(st.get('conclusion') or '-'):<10} {st.get('name', '')}" for st in j.get("steps") or [])
        head = (
            f"{j['repo']}  {j.get('workflow') or ''} {j.get('jobName') or ''}  [{j['status']}{'/' + j['conclusion'] if j.get('conclusion') else ''}]\n"
            f"waited {j.get('waitSec')} s, billed {j.get('billedSec')} s, cost {_usd(j.get('costUsd'))}, GitHub-hosted {_usd(j.get('githubUsd'))}"
            + (f"\n{j['failure']['message']}" if j.get("failure") else "")
            + (f"\n{j['githubUrl']}" if j.get("githubUrl") else "")
        )
        if a.log:
            lg = gr.job_log(a.job, sections=True)
            body = "\n".join(f"\n== {sec['name']}{' (failed)' if sec['failed'] else ''}\n" + "\n".join(ln["t"] for ln in sec["lines"]) for sec in lg["sections"])
            _print(a, {**r, "log": lg}, head + ("\n" + steps if steps else "") + "\n" + body)
        else:
            _print(a, r, head + ("\n" + steps if steps else ""))
    elif a.action == "rerun":
        r = gr.rerun_job(a.job, debug=a.debug)
        _print(a, r, f"Started again. The new job shows up in `qr runners jobs` in a few seconds. {r['runUrl']}")
    elif a.action == "savings":
        s = gr.summary(days=a.days)
        pct = f" ({s['savedPct']}% less)" if s.get("savedPct") is not None else ""
        wait = f"{s['medianStartSec']} s" if s.get("medianStartSec") is not None else "-"
        _print(
            a,
            s,
            f"Last {s['days']} days: {s['jobs']} jobs, {s['minutes']} sandbox minutes, {_usd(s['costUsd'])}.\n"
            f"GitHub-hosted runners would have charged {_usd(s['githubUsd'])} for the same jobs: saved {_usd(s['savedUsd'])}{pct}.\n"
            f"Median wait to start: {wait}.",
        )
    elif a.action == "setup":
        r = gr.setup(size=a.size)
        todo = r["checklist"]["current"]
        lines = [f"{'x' if i['done'] else ' '} {i['title']}: {i['detail']}" for i in r["checklist"]["items"]]
        text = "\n".join(lines) + f"\n\nNext: {todo or 'all done'}. Credit: {r['credit']['message']}\nruns-on: {r['runsOn']}"
        if a.agent:
            text = r["agentInstructions"]
        _print(a, r, text)
    elif a.action == "cache":
        if a.purge:
            if not a.repo:
                raise SystemExit("--purge needs --repo owner/name")
            _print(a, (r := gr.purge_cache(a.connection, a.repo)), f"Removed {r['deleted']} caches of {r['repository']} ({r['freedBytes'] / 1e6:.1f} MB).")
        else:
            c = gr.cache(a.connection, repository=a.repo)
            text = "\n".join(f"{r['repository']:<36} {r['sizeBytes'] / 1e6:>9.1f} MB  {r['entries']} entries" for r in c["repositories"])
            head = f"{'on' if c['enabled'] else 'off'}: {c['totalBytes'] / 1e6:.1f} MB; limit {c['limitBytes'] / 1e9:.0f} GB per repository, {c['orgLimitBytes'] / 1e9:.0f} GB in all; unused {c['unusedDays']} days are removed"
            _print(a, c, head + ("\n" + text if text else ""))
    elif a.action == "app":
        r = gr.app()
        if not r.get("available"):
            _print(a, r, "The GitHub App isn't offered yet. Connect with a token on the dashboard's GitHub runners page.")
        else:
            inst = ", ".join(i["account"] for i in r.get("installations", [])) or "none yet"
            _print(a, r, f"Install the GitHub App (opens GitHub in your browser): {r['installUrl']}\nConnected: {inst}")
    return 0


def cmd_volumes(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.volumes()
    text = "\n".join(f"{v['id']:<24} {v['name']:<20} {v.get('mode', 'exclusive'):<10} {(v.get('sizeBytes') or 0) / 1e6:.1f} MB" for v in rows)
    _print(a, rows, text or "No volumes.")
    return 0


def cmd_support(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Support requests: ask a person at Quiet Robot for help, and read our answers."""
    if a.action == "new":
        message = a.message if a.message != "-" else sys.stdin.read()
        r = qr.contact_support(message, subject=a.subject, topic=a.topic, sandbox_id=a.sandbox)
        _print(a, r, f"#{r['number']} {r['id']}: {r['message']}")
    elif a.action == "show":
        r = qr.support_request(a.id)
        lines = [f"#{r['number']} {r['subject']} ({r['status']})", ""]
        for m in r["messages"]:
            who = "You" if m["from"] == "you" else "Quiet Robot" + (f" ({m['authorName']})" if m.get("authorName") else "")
            lines += [f"{m['createdAt']}  {who}", m["body"], ""]
        _print(a, r, "\n".join(lines).rstrip())
    elif a.action == "reply":
        message = a.message if a.message != "-" else sys.stdin.read()
        _print(a, qr.reply_to_support(a.id, message), "sent")
    else:
        rows = qr.support_requests()
        text = "\n".join(f"#{r['number']:<5} {r['status']:<8} {r['lastMessageAt'][:16].replace('T', ' ')}  {r['id']}  {r['subject']}" for r in rows)
        _print(a, rows, text or "No support requests. Ask with: qr support new \"what you need\"")
    return 0


def cmd_logins(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Saved logins for the Quiet Robot Agent Browser. People sign in on the dashboard's Saved logins page."""
    if a.action == "add":
        r = qr.create_browser_login(a.name, a.sites)
        _print(a, r, f"added {r['name']}: sign in on the dashboard's Saved logins page, then qr create --template browser-agent --login {r['name']}")
    elif a.action == "rm":
        _print(a, qr.delete_browser_login(a.name), f"deleted {a.name}")
    elif a.action == "vault":
        from_1p = getattr(a, "from_1password", None)
        op_vault = getattr(a, "vault", None)
        if op_vault is not None and from_1p is None:
            raise ValueError("--vault can only be used with --from-1password")
        if a.clear and from_1p is not None:
            raise ValueError("--clear cannot be combined with --from-1password")
        if a.clear:
            _print(a, qr.clear_browser_login_credentials(a.name), f"removed the password and two-step key from {a.name}")
            return 0
        if from_1p is not None:
            from . import _onepassword

            # Validate CLI args before any network call, then verify the saved
            # login exists before invoking `op` (so typos don't trigger Touch ID).
            clean_item = _onepassword.validate_op_arg(from_1p, "1Password item")
            clean_vault = _onepassword.validate_op_arg(op_vault, "1Password vault") if op_vault is not None else None
            qr.get_browser_login(a.name)
            try:
                creds = _onepassword.read_op_login(
                    clean_item,
                    clean_vault,
                    allow_ambiguous_username=a.username is not None,
                )
            except RuntimeError as err:
                print(f"qr: {err}", file=sys.stderr)
                return 1
            username = a.username if a.username is not None else (creds["username"] or "")
            r = qr.set_browser_login_credentials(
                a.name,
                username=username,
                password=creds["password"] or "",
                totp_secret=creds["totp_secret"] or "",
            )
            v = r.get("vault") or {}
            have = [x for x, on in (("username", v.get("username")), ("password", v.get("hasPassword")), ("two-step key", v.get("hasTwoStep"))) if on]
            _print(a, r, f"{a.name} vault (synced snapshot from 1Password): {', '.join(have) or 'empty'}. Agents use it with: qr fill SANDBOX {a.name}")
            return 0
        import getpass

        # Asked for, never taken as arguments, so they stay out of shell history.
        pw = getpass.getpass("Password (Enter keeps the saved one): ")
        key = getpass.getpass("Two-step setup key (Enter keeps the saved one): ")
        r = qr.set_browser_login_credentials(a.name, username=a.username, password=pw or None, totp_secret=key or None)
        v = r.get("vault") or {}
        have = [x for x, on in (("username", v.get("username")), ("password", v.get("hasPassword")), ("two-step key", v.get("hasTwoStep"))) if on]
        _print(a, r, f"{a.name} vault: {', '.join(have) or 'empty'}. Agents use it with: qr fill SANDBOX {a.name}")
    else:
        rows = qr.browser_logins()
        def vault(l: dict) -> str:
            v = l.get("vault") or {}
            return "password" if v.get("hasPassword") or v.get("hasTwoStep") else ""

        text = "\n".join(f"{l['name']:<20} {'signed in' if l.get('signedIn') else 'not signed in yet':<18} {vault(l):<9} {', '.join(l.get('sites') or [])}" for l in rows)
        _print(a, rows, text or "No saved logins. Add one on the dashboard's Saved logins page, or: qr logins add NAME SITE")
    return 0


def cmd_proxies(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Browser proxies: ways out for the Quiet Robot Agent Browser's traffic."""
    if a.action == "add":
        import getpass

        # Asked for, so the password stays out of shell history.
        url = a.url or getpass.getpass("Proxy address (http://user:pass@host:port): ")
        r = qr.put_browser_proxy(a.name, url, a.country)
        _print(a, r, f"saved {r['name']} ({r['host']}): qr create --template browser-agent --proxy {r['name']}")
    elif a.action == "rm":
        _print(a, qr.delete_browser_proxy(a.name), f"deleted {a.name}")
    else:
        rows = qr.browser_proxies()
        text = "\n".join(f"{p['name']:<20} {p['host']:<32} {p.get('country') or ''}" for p in rows)
        _print(a, rows, text or "No browser proxies. Add one: qr proxies add NAME --country de")
    return 0


def cmd_fill(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Types a saved login's password and two-step code into a sandbox's browser."""
    r = qr.get(a.id).fill_login(a.login, submit=not a.no_submit)
    _print(a, r, f"typed {', '.join(r.get('filled') or []) or 'nothing'} on {r.get('host')}" + (" and pressed Enter" if r.get("submitted") else ""))
    return 0


def cmd_fill_card(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Types a Privacy card into the checkout page in a sandbox's browser; the number is never shown."""
    r = qr.get(a.id).fill_card(a.secret, a.card, sites=a.site or None, submit=a.submit)
    _print(a, r, f"typed {', '.join(r.get('filled') or []) or 'nothing'} (card ending {r.get('last4')}) on {r.get('host')}")
    return 0


def cmd_browser_look(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Prints a sandbox browser's open page as text (numbered lines to act on)."""
    r = qr.get(a.id).browser_look(max_chars=a.max_chars, all=a.all)
    _print(a, r, r.get("snapshot", ""))
    return 0


def cmd_browser_act(qr: Sandboxes, a: argparse.Namespace) -> int:
    """One action on a sandbox browser's open page; prints the result and the new page."""
    args: Dict[str, Any] = {}
    act, rest = a.action[0], a.action[1:]
    try:
        if act == "go" and len(rest) == 1:
            args["url"] = rest[0]
        elif act in ("back",) and not rest:
            pass
        elif act == "click" and len(rest) == 1:
            args["id"] = int(rest[0].strip("[]"))
        elif act == "type" and len(rest) >= 2:
            args["id"], args["text"] = int(rest[0].strip("[]")), " ".join(rest[1:])
        elif act == "press" and len(rest) == 1:
            args["key"] = rest[0]
        elif act == "select" and len(rest) >= 2:
            args["id"], args["option"] = int(rest[0].strip("[]")), " ".join(rest[1:])
        elif act == "scroll" and len(rest) == 1:
            args["direction"] = rest[0]
        elif act == "wait" and len(rest) == 1:
            args["ms"] = int(rest[0])
        else:
            raise ValueError
    except ValueError:
        print("usage: qr browser-act SANDBOX go URL | back | click ID | type ID TEXT | press KEY | select ID OPTION | scroll up|down | wait MS", file=sys.stderr)
        return 2
    r = qr.get(a.id).browser_act(act, **args)
    _print(a, r, f"{r.get('result')}\n\n{r.get('snapshot', '')}")
    return 1 if r.get("refused") else 0


def cmd_ask_help(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Asks a person to solve a CAPTCHA or sign-in step in a sandbox's browser, and waits."""
    r = qr.get(a.id).ask_for_help(a.reason, message=a.message, url=a.url, wait_sec=0 if a.no_wait else a.wait)
    st = r.get("status")
    text = {
        "open": f"asked ({r['id']}): waiting for a person. Check with: qr ask-help {a.id} --no-wait",
        "done": f"done by {r.get('finishedBy')}" + (f": {r['note']}" if r.get("note") else ""),
    }.get(st, f"{st}: nobody helped")
    _print(a, r, text)
    return 0 if st in ("open", "done") else 1


def _cents(text: str) -> int:
    """19.99 or $19.99 -> 1999."""
    t = text.strip().lstrip("$").replace(",", "")
    try:
        return int(round(float(t) * 100))
    except ValueError:
        raise SystemExit(f"{text!r} isn't an amount. Use dollars, such as 19.99")


def cmd_buy(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Says what the browser agent is about to buy and waits for the budget or a person to answer."""
    items = []
    for it in a.item:
        name, sep, price = it.rpartition(":")
        if sep and price.strip().lstrip("$").replace(",", "").replace(".", "", 1).isdigit():
            items.append({"name": name, "quantity": 1, "priceCents": _cents(price)})
        else:
            items.append({"name": it, "quantity": 1})
    shot = None
    if a.screenshot:
        import base64

        with open(a.screenshot, "rb") as f:
            shot = base64.b64encode(f.read()).decode()
    r = qr.get(a.id).request_purchase(a.url, items, _cents(a.total), currency=a.currency, merchant=a.merchant, note=a.note, screenshot=shot, wait_sec=0 if a.no_wait else a.wait)
    st = r.get("status")
    text = {
        "approved": f"approved ({r['id']}): {r['reason']} Check out, then: qr receipt {a.id} {r['id']} --total AMOUNT",
        "pending": f"asked ({r['id']}): waiting for a person to approve it on the Approvals page. Check with: qr buy {a.id} --no-wait ...",
    }.get(st, f"{st}: don't buy. {r.get('reason') or ''}")
    _print(a, r, text)
    return 0 if st in ("approved", "pending") else 1


def cmd_receipt(qr: Sandboxes, a: argparse.Namespace) -> int:
    """After checkout: the order number, the total charged and the card's last four digits."""
    r = qr.get(a.id).purchase_receipt(a.purchase, _cents(a.total), currency=a.currency, order_id=a.order_id, last4=a.last4, confirmation_url=a.confirmation_url, note=a.note)
    _print(a, r, "recorded" + (f". WARNING: {r['mismatch']}" if r.get("mismatch") else ""))
    return 1 if r.get("mismatch") else 0


def cmd_budget(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Shows or sets what a sandbox's browser may buy."""
    sbx = qr.get(a.id)
    if a.limit is None and a.auto_under is None and not a.merchant and a.other is None:
        b = sbx.browser_budget()
    else:
        b = sbx.set_browser_budget(
            limit_cents=_cents(a.limit) if a.limit is not None else None,
            auto_under_cents=_cents(a.auto_under) if a.auto_under is not None else None,
            merchants=a.merchant,
            other_merchants=a.other or "ask",
        )
    lim = "no limit" if b.get("limitCents") is None else f"limit ${b['limitCents'] / 100:.2f}"
    auto = "every purchase asks" if b.get("autoUnderCents") is None else f"no approval under ${b['autoUnderCents'] / 100:.2f}"
    sites = ", ".join(b.get("merchants") or []) or "any site"
    _print(a, b, f"{lim}; {auto}; sites: {sites} (others: {b.get('otherMerchants')}); spent ${b.get('spentCents', 0) / 100:.2f}")
    return 0


def cmd_captcha(qr: Sandboxes, a: argparse.Namespace) -> int:
    """With a sandbox: asks your own CAPTCHA-solving account to solve one and prints the token. Without: shows the setting."""
    if not a.id:
        r = qr.captcha_solver()
        text = ("on" if r["enabled"] else "off") + (f", {r['provider']} {r['keyHint']}, {r['maxPerSession']} per sandbox" if r["configured"] else ", no account set. An owner or admin sets one under CAPTCHA solving on the dashboard")
        _print(a, r, text)
        return 0
    if not (a.kind and a.site_key and a.url):
        raise SystemExit("qr captcha SANDBOX needs --kind, --site-key and --url")
    r = qr.get(a.id).solve_captcha(a.kind, a.site_key, a.url, wait_sec=a.wait)
    ok = r.get("status") == "solved"
    _print(a, r, r.get("token") if ok else f"{r.get('status')}: {r.get('reason') or 'not solved'}. Ask a person instead: qr ask-help {a.id}")
    return 0 if ok else 1


def cmd_identity(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Shows what the browser presents against where its traffic leaves, and what disagrees."""
    r = qr.get(a.id).browser_identity()
    if not r.get("configured"):
        _print(a, r, r["notes"][0])
        return 0
    p, l = r["presents"], r["leaves"]
    exit_ = {"region": f"the {l['region']} region", "residential": f"residential {l['country']}", "your_proxy": "your proxy"}[l["via"]]
    lines = [
        f"presents: {p['mode']} Chrome, {p['timezone']}, {p['locale']}, {p['screen']}" + (", signed" if p["signed"] else ""),
        f"leaves from: {exit_}" + (f" (expects {r['expected']['timezone']}, {r['expected']['locale']})" if r.get("expected") else ""),
        "consistent" if r["consistent"] else "NOT consistent",
    ] + [f"- {n}" for n in r["notes"]]
    _print(a, r, "\n".join(lines))
    return 0 if r["consistent"] else 1


def cmd_templates(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.templates()
    lines = ["Ours:"] + [f"  {t['name']:<18} {t.get('title') or ''}" for t in r.get("official", [])]
    lines += ["Yours:"] + ([f"  {t['name']:<18} {t['status']:<9} FROM quietrobot/{t.get('base') or '?'}" for t in r.get("templates", [])] or ["  none yet (qr template build NAME Dockerfile)"])
    _print(a, r, "\n".join(lines))
    return 0


def cmd_template_build(qr: Sandboxes, a: argparse.Namespace) -> int:
    dockerfile = sys.stdin.read() if a.dockerfile == "-" else open(a.dockerfile).read()
    try:
        existing = qr.template(a.name)
    except SandboxesError as err:
        if err.status != 404:
            raise
        existing = None
    if existing:
        qr.rebuild_template(a.name, dockerfile)
        t = qr.wait_for_template(a.name) if not a.no_wait else qr.template(a.name)
    else:
        t = qr.create_template(a.name, dockerfile, a.description, wait=not a.no_wait)
    for w in t.get("warnings") or []:
        print(f"warning: {w}", file=sys.stderr)
    _print(a, t, f"{t['name']} {t['status']}" + ("" if t["status"] == "ready" else f" (check with: qr template {t['name']})"))
    return 0


def cmd_template(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.template(a.name)
    builds = t.get("builds") or []
    text = f"{t['name']} {t['status']} FROM quietrobot/{t.get('base') or '?'}"
    if builds and a.log:
        text += "\n" + (qr.template_build(builds[0]["id"]).get("log") or "")
    elif builds and builds[0].get("error"):
        text += f"\nlast build failed: {builds[0]['error']}"
    _print(a, t, text)
    return 0


def cmd_template_rm(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.delete_template(a.name), f"{a.name} deleted")
    return 0


def cmd_report(qr: Sandboxes, a: argparse.Namespace) -> int:
    sbx = qr.get(a.id)
    if a.pdf:
        data = sbx.report_pdf()
        with open(a.pdf, "wb") as f:
            f.write(data)
        print(f"wrote {a.pdf} ({len(data)} bytes)")
        return 0
    _print(a, sbx.report())
    return 0


def cmd_undo(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.undo(a.execution)
    saved = r.get("savedSnapshot")
    _print(a, r, f"{r['sandbox']['id']}: files put back to before {a.execution}" + (f"; saved the state before as {saved['id']}" if saved else ""))
    return 0


def cmd_learn(qr: Sandboxes, a: argparse.Namespace) -> int:
    sbx = qr.get(a.id)
    if a.action == "start":
        _print(a, sbx.learn_egress(), f"{sbx.id}: learning; run your workload, then qr learn {sbx.id} show")
    elif a.action == "show":
        r = sbx.learned_egress()
        _print(a, r, "\n".join(x["rule"] for x in r.get("suggestions", [])) or "Nothing seen yet.")
    elif a.action == "apply":
        _print(a, sbx.apply_learned_egress(a.allow or None), f"{sbx.id}: now allows only what it reached")
    else:
        _print(a, sbx.stop_learning_egress(), f"{sbx.id}: old rules back")
    return 0


def cmd_docs(qr: Optional[Sandboxes], a: argparse.Namespace) -> int:
    """Search the docs. Needs no key."""
    r = search_docs(" ".join(a.query), product=a.product, limit=a.limit)
    text = "\n\n".join(
        f"{h['title']}{': ' + h['heading'] if h['heading'] else ''}\n  {h['markdown']}\n  {h['snippet']}" for h in r["results"]
    ) or (f"Nothing found. Did you mean: {r['didYouMean']}?" if r.get("didYouMean") else "Nothing found. The index is https://www.quietrobot.ai/docs/llms.txt")
    _print(a, r, text)
    return 0


def cmd_spend_cap(qr: Sandboxes, a: argparse.Namespace) -> int:
    cap = None if a.dollars.lower() == "none" else float(a.dollars)
    _print(a, qr.get(a.id).set_spend_cap(cap), f"{a.id}: spend cap {'removed' if cap is None else f'${cap:g}'}")
    return 0


def cmd_code(qr: Sandboxes, a: argparse.Namespace) -> int:
    code = sys.stdin.read() if a.file == "-" else open(a.file).read()
    r = qr.get(a.id).run_code(code, on_pending=_pending)
    if a.json:
        r.pop("execution", None)
        _print(a, r)
    else:
        sys.stdout.write(r["stdout"])
        sys.stderr.write(r["stderr"])
        for x in r["results"]:
            if x.get("png"):
                print(f"[figure: {len(x['png']) * 3 // 4} byte PNG]")
            elif x.get("text"):
                print(x["text"])
        if r.get("error"):
            sys.stderr.write(r["error"]["traceback"] or r["error"]["value"])
    return 1 if r.get("error") else 0


def cmd_run(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Start a sandbox, copy files in, run one command, copy results out, clean up."""
    # A one-off run is thrown away afterwards, so nothing is saved unless --keep.
    if not a.keep:
        a.ephemeral = True
    sbx = _create(qr, a)
    print(f"qr: started {sbx.id}", file=sys.stderr)
    code = 1
    try:
        for up in a.upload or []:
            local, _, remote = up.partition(":")
            print("qr: " + upload(sbx, local, remote or "work"), file=sys.stderr)
        workdir = a.cwd or (((a.upload or [""])[0].partition(":")[2] or "work") if a.upload else None)
        a.cwd = workdir
        code = _run(sbx, _command(a.cmd), a)
        for down in a.download or []:
            remote, _, local = down.partition(":")
            try:
                print("qr: " + download(sbx, remote, local or "."), file=sys.stderr)
            except SandboxesError as err:
                print(f"qr: could not copy {remote}: {err.message}", file=sys.stderr)
    finally:
        if a.keep:
            print(f"qr: kept {sbx.id}", file=sys.stderr)
        else:
            try:
                sbx.destroy()
            except SandboxesError:
                pass
    return code


# -- loops and graphs ----------------------------------------------------------

#: `qr run ACTION ...` manages graph runs; any other `qr run` runs a command.
RUN_ACTIONS = ("start", "list", "ls", "show", "cancel")


def _graph_args(c: argparse.ArgumentParser) -> None:
    c.add_argument("file", nargs="?", help="a graph as JSON (or - for stdin)")
    c.add_argument("--recipe", metavar="ID", help="a recipe instead of a file (qr recipes list)")
    c.add_argument("--flow", metavar="ID", help="a saved flow instead of a file (qr flows list)")
    c.add_argument("--template", metavar="ID", help="the old name for --recipe")
    _guard_args(c)


def _guard_args(c: argparse.ArgumentParser) -> None:
    c.add_argument("--max-loops", type=int, help="guard: stop after this many loops (default 5)")
    c.add_argument("--time-sec", type=int, help="guard: stop after this many seconds (default 300)")
    c.add_argument("--budget", type=float, metavar="DOLLARS", help="guard: stop once it has spent this much (default 0.25)")
    c.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
    c.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
    c.add_argument("--memory-mb", type=int)


_STDIN: Optional[str] = None


def _text(path: str) -> str:
    """A file's text, or stdin's for "-" (read once, so a check and a read can share it)."""
    global _STDIN
    if path == "-":
        if _STDIN is None:
            _STDIN = sys.stdin.read()
        return _STDIN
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


def _graph_file(path: str) -> dict:
    """A file holds a graph, or {"graph": ..., "guards": ..., ...}. Returns the
    second shape either way."""
    if path != "-" and path.lower().endswith((".yaml", ".yml")):
        raise SystemExit("qr: this command takes a JSON file. Save a YAML flow with `qr flows create FILE.yaml`, then use its id")
    data = json.loads(_text(path))
    if isinstance(data, dict) and "graph" in data and "nodes" not in data:
        return data
    return {"graph": data}


def _guards_size(a: argparse.Namespace, guards: Optional[dict] = None) -> dict:
    """{guards, size} from the flags, on top of the guards a file gave."""
    guards = dict(guards or {})
    for key, val in (("maxLoops", a.max_loops), ("timeSec", a.time_sec), ("budgetUsd", a.budget)):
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


def _usd(v: Any) -> str:
    return "-" if v is None else f"${v:.4f}"


def _secs(v: Any) -> str:
    return "-" if v is None else f"{v:.0f}s" if v >= 10 else f"{v:.1f}s"


def _forecast_text(f: dict) -> str:
    c, t, lo, o = f.get("costUsd") or {}, f.get("seconds") or {}, f.get("loops") or {}, f.get("outcomes") or {}
    n = f.get("trials") or sum(o.values()) or 1
    pct = lambda k: f"{100 * (o.get(k) or 0) / n:.0f}%"  # noqa: E731
    lines = [
        f"Forecast from {f.get('trials')} simulated runs:",
        f"  cost     p50 {_usd(c.get('p50'))}  p90 {_usd(c.get('p90'))}  max {_usd(c.get('max'))}",
        f"  time     p50 {_secs(t.get('p50'))}  p90 {_secs(t.get('p90'))}",
        f"  loops    mean {lo.get('mean')}  p90 {lo.get('p90')}",
        f"  outcome  done {pct('done')}  failed {pct('failed')}  stopped by a guard {pct('guard')}",
        f"  worst case {_usd(f.get('worstCaseUsd'))}: {f.get('worstCaseWhy') or '-'}",
    ]
    hits = {k: v for k, v in (f.get("guardHits") or {}).items() if v}
    if hits:
        lines.append("  guards hit  " + "  ".join(f"{k} {100 * v:.0f}%" for k, v in hits.items()))
    return "\n".join(lines)


def _step_line(s: dict) -> str:
    ms = s.get("durationMs")
    took = _secs(ms / 1000) if ms is not None else ""
    cost = _usd(s["costUsd"]) if s.get("costUsd") is not None else ""
    msg = (s.get("message") or "").splitlines()[0] if s.get("message") else ""
    return f"  {s.get('seq', ''):>3}  {s.get('node', ''):<14} {s.get('status', ''):<8} {took:>6} {cost:>8}  {msg}".rstrip()


def _run_line(r: dict) -> str:
    why = f" ({r['stopReason']})" if r.get("stopReason") else f" ({r['error']})" if r.get("error") else ""
    return (f"{r['id']:<28} {r.get('status', ''):<9} loops {r.get('loops', 0):<3} {_usd(r.get('costUsd')):>8} "
            f"{_secs(r.get('elapsedSec')):>6}  {r.get('name') or ''}{why}")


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


def cmd_graph_run(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "start":
        r = qr.runs.create(**_graph_source(a), metadata=_kv(a.meta, "--meta"))
        if a.wait:
            print(f"qr: started {r['id']}", file=sys.stderr)
            return _follow(qr, a, r["id"])
        _print(a, r, r["id"])
        return 0
    if a.action in ("list", "ls"):
        rows = qr.runs.list(a.limit)
        _print(a, rows, "\n".join(_run_line(r) for r in rows) or "no runs yet")
        return 0
    if a.action == "activity":
        r = qr.runs.activity(a.id, tone=a.tone, step=a.step)
        lines = [f"{e['n']:>3} {(e.get('at') or '')[11:19]:<8} {'!' if e['tone'] == 'fail' else '?' if e['tone'] == 'wait' else ' '} {e['title']}" for e in r["events"]]
        if r.get("note"):
            lines.append(r["note"])
        _print(a, r, "\n".join(lines) or "nothing yet")
        return 0
    if a.action == "rerun":
        r = qr.runs.rerun(a.id, a.step, version="latest" if a.latest else None)
        for w in r.get("warnings") or []:
            print(f"qr: {w}", file=sys.stderr)
        if a.wait:
            print(f"qr: started {r['id']} from {r['rerunOf']['label']}", file=sys.stderr)
            return _follow(qr, a, r["id"])
        _print(a, r, r["id"])
        return 0
    if a.action == "cancel":
        r = qr.runs.cancel(a.id)
        _print(a, r, _run_line(r))
        return 0
    if a.wait:
        return _follow(qr, a, a.id)
    r = qr.runs.get(a.id)
    steps = r.get("steps") or []
    _print(a, r, "\n".join([_run_line(r)] + [_step_line(s) for s in steps]))
    return _run_exit(r) if r.get("status") in ("done", "failed", "stopped", "cancelled") else 0


# -- flows and recipes ---------------------------------------------------------


def _guards_text(g: dict) -> str:
    return f"guards: {g.get('maxLoops')} loops, {g.get('timeSec')} s, ${g.get('budgetUsd')}"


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


def _uses_text(x: dict) -> str:
    """What an agent uses, in a few words: memory, approvals, skills, helpers and apps."""
    parts = []
    if x.get("memory"):
        waiting = x.get("memoryWaiting") or 0
        parts.append(f"memory, {waiting} to approve" if waiting else "memory")
    if x.get("approvals"):
        n = x["approvals"]
        parts.append(f"{n} approval{'' if n == 1 else 's'}")
    parts += [f"skill {k}" for k in x.get("skills") or []]
    parts += [f"helper {h}" for h in x.get("helpers") or []]
    parts += list(x.get("apps") or [])
    return ", ".join(parts)


def cmd_agents(qr: Sandboxes, a: argparse.Namespace) -> int:
    action = getattr(a, "action", None) or "list"
    if action in ("list", "ls"):
        rows = qr.agents.list()
        lines = []
        for x in rows:
            last = (x.get("lastRun") or {}).get("status") or "never run"
            lines.append(f"{x['id']:<22} {'ready' if x.get('runnable') else 'draft':<6} {last:<10} {x.get('name') or ''}")
            if x.get("purpose"):
                lines.append(f"  {x['purpose']}")
            if _uses_text(x):
                lines.append(f"  uses: {_uses_text(x)}")
            if x.get("problem"):
                lines.append(f"  can't run yet: {x['problem']}")
        _print(a, rows, "\n".join(lines) or "no agents yet (qr agents library, then qr agents use ID)")
        return 0
    if action == "library":
        rows = qr.agents.library()
        lines = []
        for x in rows:
            key = "  (needs a Claude key)" if x.get("needsKey") else ""
            lines.append(f"{x['id']:<22} {x.get('category') or '':<9} {x.get('name') or ''}{key}")
            lines.append(f"  {x.get('purpose') or ''}")
            if _uses_text(x):
                lines.append(f"  uses: {_uses_text(x)}")
        _print(a, rows, "\n".join(lines) or "none")
        return 0
    if action == "use":
        f = qr.agents.use(a.id, name=a.name)
        if not f.get("runnable") and f.get("problem"):
            print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)
        _print(a, f, f["id"])
        return 0
    raise SystemExit(f"qr: unknown agents action {action}")


def cmd_flows(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action in ("list", "ls"):
        rows = qr.flows.list()
        _print(a, rows, "\n".join(_flow_line(f) for f in rows) or "no flows yet (qr flows create --recipe ID)")
        return 0
    if a.action == "create":
        if a.file and a.recipe:
            raise SystemExit("qr: give a graph file or --recipe ID, not both")
        y = _flow_yaml(a.file) if a.file else None
        if y is not None:
            f = qr.flows.create_from_yaml(y)
            if a.name:
                f = qr.flows.update(f["id"], name=a.name)
            if not f.get("runnable") and f.get("problem"):
                print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)
            _print(a, f, f["id"])
            return 0
        data = _graph_file(a.file) if a.file else {}
        f = qr.flows.create(data.get("graph"), recipe=a.recipe, name=a.name or data.get("name"), guards=data.get("guards"), layout=data.get("layout"))
        if not f.get("runnable") and f.get("problem"):
            print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)
        _print(a, f, f["id"])
        return 0
    if a.action == "run":
        r = qr.flows.run(a.id, metadata=_kv(a.meta, "--meta"), **_guards_size(a))
        if a.wait:
            print(f"qr: started {r['id']}", file=sys.stderr)
            return _follow(qr, a, r["id"])
        _print(a, r, r["id"])
        return 0
    if a.action == "logs":
        if a.follow:
            return _follow(qr, a, a.id)
        r = qr.runs.get(a.id)
        _print(a, r, "\n".join([_run_line(r)] + [_step_line(st) for st in r.get("steps") or []]))
        return _run_exit(r) if r.get("status") in ("done", "failed", "stopped", "cancelled") else 0
    if a.action in ("delete", "rm"):
        _print(a, qr.flows.delete(a.id), f"{a.id} deleted")
        return 0
    if a.action == "rules-test":
        data = json.loads(_text(a.file))
        if isinstance(data, dict) and isinstance(data.get("graph"), dict):
            data = data["graph"]
        if isinstance(data, dict) and isinstance(data.get("policy"), dict):
            data = data["policy"]
        rules = data.get("rules") if isinstance(data, dict) else data
        try:
            args = json.loads(a.args) if a.args else {}
        except ValueError:
            raise SystemExit("qr: --args must be JSON, like '{\"amount\": 750}'")
        call: dict = {"tool": a.tool, "args": args}
        if a.app:
            call["app"] = a.app
        r = qr.flows.test_rules(rules or [], call, step=a.step)
        rule = r.get("rule") or {}
        _print(a, r, f"{r['decision']}: {r['why']}" + (f"\n  rule: {rule.get('description')}" if rule.get("description") else ""))
        return 0
    if a.action == "validate":
        if bool(a.file) == bool(a.flow):
            raise SystemExit("qr: give a flow file or --flow ID")
        y = _flow_yaml(a.file) if a.file else None
        v = qr.flows.validate_yaml(y) if y is not None else qr.flows.validate(_graph_file(a.file)) if a.file else qr.flows.validate(flow=a.flow)
        lines = ["valid: it will run" if v.get("valid") else "not valid:"]
        for p in v.get("problems") or []:
            where = f" ({p['path']})" if p.get("path") else ""
            lines.append(f"  {p['message']}{where}")
        sb = v.get("sandboxes") or {}
        if sb.get("atOnce") is not None:
            lines.append(f"  sandboxes at once: {sb['atOnce']} of {sb.get('limit')}")
        for step, note in (v.get("policy") or {}).items():
            lines.append(f"  {step}: {note}")
        _print(a, v, "\n".join(lines))
        return 0 if v.get("valid") else 1
    if a.action in ("draft", "describe"):
        d = qr.flows.draft(" ".join(a.description), key=a.key, save=not a.no_save)
        if a.output:
            doc = {"name": d.get("name"), "graph": d.get("graph"), "guards": d.get("guards")}
            with open(a.output, "w") as f:
                f.write(json.dumps(doc, indent=2) + "\n")
        lines = [d.get("name") or "Drafted flow"]
        lines += [f"  {i}. {s}" for i, s in enumerate(d.get("summary") or [], 1)]
        if d.get("flowId"):
            lines.append(f"saved as {d['flowId']} (qr flows run {d['flowId']} --wait)")
        if a.output:
            lines.append(f"written to {a.output}")
        if d.get("costUsd") is not None:
            lines.append(f"drafting cost about ${d['costUsd']:.3f} on your key")
        _print(a, d, "\n".join(lines))
        return 0
    if a.action == "export":
        as_yaml = a.yaml or bool(a.output and a.output.lower().endswith((".yaml", ".yml")))
        text = qr.flows.export_yaml(a.id).rstrip("\n") if as_yaml else json.dumps(qr.flows.export(a.id), indent=2)
        if a.output:
            with open(a.output, "w") as fh:
                fh.write(text + "\n")
            print(f"qr: wrote {a.output}", file=sys.stderr)
        else:
            print(text)
        return 0
    if a.action == "update":
        y = _flow_yaml(a.file)
        if y is not None:
            f = qr.flows.update_from_yaml(a.id, y)
            if a.name:
                f = qr.flows.update(a.id, name=a.name)
            if not f.get("runnable") and f.get("problem"):
                print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)
            _print(a, f, f"{a.id} saved")
            return 0
        data = _graph_file(a.file)
        f = qr.flows.update(a.id, name=a.name or data.get("name"), graph=data.get("graph"), guards=data.get("guards"), layout=data.get("layout"))
        if not f.get("runnable") and f.get("problem"):
            print(f"qr: saved as a draft: {f['problem']}", file=sys.stderr)
        _print(a, f, f"{a.id} saved")
        return 0
    if a.action == "schema":
        print(json.dumps(qr.flows.schema(), indent=2))
        return 0
    if a.action == "memory":
        if a.set or a.auto_approve:
            content = None
            if a.set:
                content = (sys.stdin if a.set == "-" else open(a.set)).read()
            qr.flows.update_memory(a.id, content=content, auto_approve=None if not a.auto_approve else a.auto_approve == "on")
        m = qr.flows.memory(a.id)
        waiting = qr.flows.memory_changes(a.id, status="pending") if m.get("pending") else []
        state = "on" if m.get("on") else "off (turn on with graph.memory: true)"
        who = "agents' updates saved on their own" if m.get("autoApprove") else "agents' updates wait for a person"
        lines = [f"memory {state}, {who}"]
        lines.append(m.get("content") or "(empty)")
        for w in waiting:
            lines.append(f"\nwaiting {w['id']}: {w.get('step') or 'an agent'}: {w.get('reason') or ''}".rstrip())
            lines += [f"  {l['op']} {l['text']}" for l in w.get("diff") or [] if l["op"] != " "]
        if waiting:
            lines.append("\napprove or reject these in the dashboard: the flow's Flow settings > Memory")
        _print(a, {**m, "waiting": waiting}, "\n".join(lines))
        return 0
    f = qr.flows.get(a.id)
    g = f.get("graph") or {}
    lines = [_flow_line(f)]
    if f.get("problem"):
        lines.append(f"  can't run yet: {f['problem']}")
    lines.append(f"  {_guards_text(f.get('guards') or {})}")
    lines += [f"  {n.get('id', ''):<14} {n.get('kind') or 'run':<8} {n.get('label') or ''}".rstrip() for n in g.get("nodes") or []]
    _print(a, f, "\n".join(lines))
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

    def create_args(c: argparse.ArgumentParser) -> None:
        c.add_argument("--name")
        c.add_argument("--template")
        c.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
        c.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
        c.add_argument("--memory-mb", type=int, help="memory in MB, a multiple of 256 from 1024 (default 2048)")
        c.add_argument("--disk-gb", type=int, choices=[8, 16, 32], help="root disk in GB (default 8); a bigger disk starts slower")
        c.add_argument("--timeout", type=int, help="session length in seconds; 0 for no time limit (plans with a card)")
        c.add_argument("--region")
        c.add_argument("--snapshot", help="start from this snapshot id")
        c.add_argument("--egress", choices=["deny", "allowlist", "open"])
        c.add_argument("--allow", action="append", metavar="RULE", help="allowed domain, IP or CIDR range, optional :port (repeatable)")
        c.add_argument("--deny", action="append", metavar="RULE", help="blocked domain, IP or CIDR range (repeatable)")
        c.add_argument("--lock", action="store_true", default=None, help="the network rules can never be widened later")
        c.add_argument("--no-lock", dest="lock", action="store_false", help="not locked, even if your default network is")
        c.add_argument("--env", action="append", metavar="KEY=VALUE")
        c.add_argument("--meta", action="append", metavar="KEY=VALUE")
        c.add_argument("--secret", action="append", metavar="NAME", help="a stored secret the sandbox may use (repeatable)")
        c.add_argument("--wallet", action="append", metavar="NAME", help="a wallet the sandbox may ask to sign transactions, at $QR_WALLET_URL; its key never enters the sandbox (repeatable)")
        c.add_argument(
            "--channel",
            action="append",
            metavar="NAME",
            help='a channel programs in the sandbox may use at $QR_CHANNELS_URL with no key, or "*" for all (repeatable)',
        )
        c.add_argument(
            "--secret-budget",
            action="append",
            metavar="NAME:requests=N,usd=X",
            help="a tighter limit on a secret for this sandbox's run; can only lower the secret's own budget (repeatable)",
        )
        c.add_argument(
            "--ephemeral",
            action="store_true",
            help="delete it when it stops (sandboxes are saved by default: files kept, kept until you delete it on a paid plan, deleted after 7 days unused on Free)",
        )
        # Saved is the default now; the old flag still works and changes nothing.
        c.add_argument("--durable", action="store_true", help=argparse.SUPPRESS)
        c.add_argument("--auto-pause", type=int, metavar="SECONDS", help="pause after this many idle seconds")
        c.add_argument(
            "--chrome",
            action="store_true",
            help="run the Quiet Robot Agent Browser as a normal Chrome, with the time zone, language and screen of the region it runs in (the default for browser-agent)",
        )
        c.add_argument("--light", action="store_true", help="run the Quiet Robot Agent Browser as the small headless build: fastest to start (the default for browser)")
        c.add_argument("--timezone", dest="browser_timezone", metavar="TZ", help="with --chrome: a time zone, like Europe/Berlin")
        c.add_argument("--locale", dest="browser_locale", metavar="LANG", help="with --chrome: a language, like de-DE")
        c.add_argument("--screen", dest="browser_screen", metavar="WxH", help="with --chrome: a screen size, like 1920x1080")
        c.add_argument("--proxy", dest="browser_proxy", metavar="NAME", help="send the browser's traffic through one of your browser proxies (see qr proxies)")
        c.add_argument("--residential", dest="browser_residential", metavar="COUNTRY", help=argparse.SUPPRESS)
        c.add_argument("--no-raw-cdp", dest="browser_no_raw_cdp", action="store_true", help="close the browser's DevTools port, so it is driven only with qr browser-look and browser-act. Raw DevTools access (Playwright, Puppeteer, browser-use) can reveal passwords, secrets and card details on the page")
        c.add_argument("--signed", dest="browser_signed", action="store_true", help="sign the browser's https requests with Quiet Robot's agent identity, so sites that check can tell it's a known agent")
        c.add_argument(
            "--login",
            metavar="NAME",
            help="a saved login: the Quiet Robot Agent Browser starts signed in (template browser-agent or browser; see qr logins)",
        )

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
    ls.add_argument("--status", choices=["starting", "running", "paused", "stopped", "error"])

    add("get", cmd_get, "show one sandbox").add_argument("id")

    e = add("exec", cmd_exec, "run a command (waits for approval if a rule holds it)")
    e.add_argument("id")
    e.add_argument("cmd", nargs=argparse.REMAINDER)
    e.add_argument("--cwd")
    e.add_argument("--env", action="append", metavar="KEY=VALUE")
    e.add_argument("--timeout-ms", type=int)
    e.add_argument("--no-wait", action="store_true", help="return at once if the command needs approval")
    e.add_argument("--stdin", metavar="FILE", help="send a file (or - for this stdin) to the command")
    e.add_argument("--background", action="store_true", help="start it and print its execution id; read it with qr logs")

    r = add("run", cmd_run, "start a sandbox, copy files in, run a command, copy results out, then destroy it; "
            "or qr run start|list|show|cancel for runs of a graph")
    create_args(r)
    r.add_argument("--upload", action="append", metavar="LOCAL[:REMOTE]", help="copy a file or folder in first (default folder: work); the command runs there")
    r.add_argument("--download", action="append", metavar="REMOTE[:LOCAL]", help="copy a file or folder out afterwards (repeatable)")
    r.add_argument("--cwd")
    r.add_argument("--timeout-ms", type=int, help="the command's time limit (default 10 minutes)")
    r.add_argument("--keep", action="store_true", help="don't destroy the sandbox afterwards")
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="the command, after --")

    gr = add("graph", cmd_graph, "loops and graphs: forecast the cost and time of a graph, a recipe or a flow")
    gr.add_argument("action", choices=["templates", "simulate"], help="templates is the old name for qr recipes list")
    _graph_args(gr)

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

    sh = add("shell", cmd_shell, "open an interactive terminal in a sandbox", ["terminal", "ssh"])
    sh.add_argument("id")
    sh.add_argument("cmd", nargs=argparse.REMAINDER, help="a program to run instead of a login shell")

    lg = add("logs", cmd_logs, "print a command's output (follow a running one with -f)")
    lg.add_argument("execution")
    lg.add_argument("-f", "--follow", action="store_true")
    k = add("kill", cmd_kill, "stop a running command")
    k.add_argument("execution")
    k.add_argument("--signal", default="TERM", choices=["TERM", "KILL", "INT", "HUP", "QUIT", "USR1", "USR2"])

    cp = add("cp", cmd_cp, "copy a file or folder in or out: qr cp ./src sbx_123:app, qr cp sbx_123:out ./out")
    cp.add_argument("src")
    cp.add_argument("dst")

    co = add("code", cmd_code, "run Python in the sandbox's notebook kernel (variables persist)")
    co.add_argument("id")
    co.add_argument("file", nargs="?", default="-", help="a .py file, or - for stdin")

    add("ports", cmd_ports, "list a sandbox's preview URLs").add_argument("id")
    ex = add("expose", cmd_expose, "give a port a preview URL")
    ex.add_argument("id")
    ex.add_argument("port", type=int)
    ex.add_argument("--public", action="store_true", help="anyone with the URL (default: needs the token or share link)")
    ex.add_argument("--expires", help='stop answering after this long: 30m, 1h, 24h, 7d (default: never)')
    lk = add("link", cmd_link, "make a private link to a port that expires")
    lk.add_argument("id")
    lk.add_argument("port", type=int)
    lk.add_argument("--expires", default="24h", help="how long the link works: 30m, 1h, 24h, 7d (default 24h)")
    un = add("unexpose", cmd_unexpose, "stop exposing a port")
    un.add_argument("id")
    un.add_argument("port", type=int)

    fk = add("fork", cmd_fork, "start copies of a sandbox (its files as they are now)")
    fk.add_argument("id")
    fk.add_argument("--count", type=int, default=1)
    fk.add_argument("--snapshot", help="copy this snapshot instead of taking a new one")
    fk.add_argument("--name")
    fk.add_argument("--cpu-class", choices=["eco", "standard", "performance"], help="a different CPU class for the copies")
    fk.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16], help="a different size for the copies (how a sandbox is resized)")
    fk.add_argument("--memory-mb", type=int)
    fk.add_argument("--disk-gb", type=int, choices=[8, 16, 32], help="a different disk for the copies, in GB")
    cl = add("clone", cmd_clone, "start running copies of a sandbox: memory, programs and files as they are this instant")
    cl.add_argument("id")
    cl.add_argument("--count", type=int, default=1, help="1 to 10")
    cl.add_argument("--name", help="copies are named NAME-1, NAME-2, ...")
    cl.add_argument("--timeout", type=int, help="each copy's time limit in seconds from now")
    rz = add("resize", cmd_resize, "change a sandbox's size (copies it at the new size, then destroys the original; prints the new id)")
    rz.add_argument("id")
    rz.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
    rz.add_argument("--memory-mb", type=int)
    rz.add_argument("--disk-gb", type=int, choices=[8, 16, 32])
    rz.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
    rw = add("rewind", cmd_rewind, "put a sandbox's files back to a snapshot (the latest by default)")
    rw.add_argument("id")
    rw.add_argument("--snapshot")
    rw.add_argument("--save-current", action="store_true", help="snapshot the current state first")

    m = add("metrics", cmd_metrics, "CPU, memory, disk and network for a sandbox")
    m.add_argument("id")
    m.add_argument("--hours", type=int)
    add("volumes", cmd_volumes, "list volumes")

    lg = add("logins", cmd_logins, "saved logins for the Quiet Robot Agent Browser: list, add, rm, vault")
    lga = lg.add_subparsers(dest="action")
    lgadd = lga.add_parser("add", help="add an empty saved login, then sign in on the dashboard", parents=[common])
    lgadd.add_argument("name")
    lgadd.add_argument("sites", nargs="+", metavar="SITE", help="websites it is for, like app.acme.com")
    lgrm = lga.add_parser("rm", help="delete a saved login", parents=[common])
    lgrm.add_argument("name")
    lgv = lga.add_parser("vault", help="set the password and two-step key agents can have typed in (asked for, never shown)", parents=[common])
    lgv.add_argument("name")
    lgv.add_argument("--username", help="the username or email to type")
    lgv.add_argument("--from-1password", metavar="ITEM", help="read username, password and two-step key from a 1Password item (uses op)")
    lgv.add_argument("--vault", metavar="VAULT", help="with --from-1password: the 1Password vault name or id")
    lgv.add_argument("--clear", action="store_true", help="remove the password and two-step key")

    px = add("proxies", cmd_proxies, "browser proxies for the Quiet Robot Agent Browser: list, add, rm")
    pxa = px.add_subparsers(dest="action")
    pxadd = pxa.add_parser("add", help="add or replace a proxy (asks for its address)", parents=[common])
    pxadd.add_argument("name")
    pxadd.add_argument("--url", help="http://user:pass@host:port (left out: asked for, so it stays out of shell history)")
    pxadd.add_argument("--country", help="where its traffic leaves, like de: sets the browser's time zone and language")
    pxrm = pxa.add_parser("rm", help="delete a proxy", parents=[common])
    pxrm.add_argument("name")

    sp = add("support", cmd_support, "ask Quiet Robot for help and read our answers: list, new, show, reply")
    spa = sp.add_subparsers(dest="action")
    spn = spa.add_parser("new", help="open a support request; we answer by email", parents=[common])
    spn.add_argument("message", help="what you need help with (or - for stdin)")
    spn.add_argument("--subject", help="a short title (default: the topic or the message's first line)")
    spn.add_argument("--topic", help="what it's about", choices=["Something isn't working", "Billing", "Account access", "My account is frozen", "Feature request", "Other"])
    spn.add_argument("--sandbox", help="the sandbox it's about")
    spa.add_parser("show", help="a request and its conversation", parents=[common]).add_argument("id", help="the request's id, from qr support")
    spr = spa.add_parser("reply", help="add to a request (a closed one opens again)", parents=[common])
    spr.add_argument("id", help="the request's id, from qr support")
    spr.add_argument("message", help="your reply (or - for stdin)")

    fl = add("fill", cmd_fill, "type a saved login's password and two-step code into a sandbox's browser")
    fl.add_argument("id", help="the sandbox")
    fl.add_argument("login", help="the saved login")
    fl.add_argument("--no-submit", action="store_true", help="don't press Enter after the last field")

    bl = add("browser-look", cmd_browser_look, "print a sandbox browser's open page as text (numbered lines to act on; password and card fields show dots)")
    bl.add_argument("id", help="the sandbox")
    bl.add_argument("--max-chars", type=int, help="size of the snapshot (default 3000)")
    bl.add_argument("--all", action="store_true", help="mark nothing as new")

    ba = add("browser-act", cmd_browser_act, "do one thing on a sandbox browser's page: go, back, click, type, press, select, scroll, wait")
    ba.add_argument("id", help="the sandbox")
    ba.add_argument("action", nargs="+", help="go URL | back | click ID | type ID TEXT | press KEY | select ID OPTION | scroll up|down | wait MS")

    fc = add("fill-card", cmd_fill_card, "type a Privacy card into the checkout page in a sandbox's browser (the number is never shown)")
    fc.add_argument("id", help="the sandbox whose browser has the checkout page open")
    fc.add_argument("secret", help="the saved Privacy key")
    fc.add_argument("card", help="the card's token")
    fc.add_argument("--site", action="append", help="only type into a page on this host (repeatable)")
    fc.add_argument("--submit", action="store_true", help="press Enter after the last field")

    ah = add("ask-help", cmd_ask_help, "ask a person to solve a CAPTCHA or sign-in step in a sandbox's browser, and wait")
    ah.add_argument("id", help="the sandbox")
    ah.add_argument("--reason", choices=["captcha", "sign_in", "code", "other"], default="captcha")
    ah.add_argument("--message", help="a short note for the person")
    ah.add_argument("--url", help="the page it's stuck on")
    ah.add_argument("--wait", type=float, default=1800, help="seconds to wait for the person (default 1800)")
    ah.add_argument("--no-wait", action="store_true", help="ask and return at once")

    by = add("buy", cmd_buy, "say what the browser agent is about to buy and wait for the budget or a person to approve it")
    by.add_argument("id", help="the sandbox")
    by.add_argument("--url", required=True, help="the checkout page")
    by.add_argument("--total", required=True, help="the total in dollars, such as 19.99")
    by.add_argument("--item", action="append", default=[], required=True, metavar="NAME[:PRICE]", help='something in the cart; repeat for more, such as --item "USB cable:8.99"')
    by.add_argument("--currency", default="USD")
    by.add_argument("--merchant", help="the shop's name")
    by.add_argument("--note", help="why it is buying this")
    by.add_argument("--screenshot", metavar="FILE", help="a PNG, JPEG or WebP of the checkout page")
    by.add_argument("--wait", type=float, default=1800, help="seconds to wait for a person (default 1800)")
    by.add_argument("--no-wait", action="store_true", help="ask and return at once")

    rc = add("receipt", cmd_receipt, "record what was bought after checkout")
    rc.add_argument("id", help="the sandbox")
    rc.add_argument("purchase", help="the purchase id qr buy printed")
    rc.add_argument("--total", required=True, help="what was charged, in dollars")
    rc.add_argument("--currency", default="USD")
    rc.add_argument("--order-id")
    rc.add_argument("--last4", help="the last four digits of the card, nothing more")
    rc.add_argument("--confirmation-url")
    rc.add_argument("--note")

    cp = add("captcha", cmd_captcha, "solve a CAPTCHA with your own solving account, or show whether it is on")
    cp.add_argument("id", nargs="?", help="the sandbox (leave out to show the setting)")
    cp.add_argument("--kind", choices=["recaptcha_v2", "hcaptcha", "turnstile"])
    cp.add_argument("--site-key", help="the page's public site key")
    cp.add_argument("--url", help="the page that shows the CAPTCHA")
    cp.add_argument("--wait", type=float, default=180, help="seconds to wait for the answer")

    idn = add("identity", cmd_identity, "show what the browser presents against where its traffic leaves")
    idn.add_argument("id", help="the sandbox")

    bd = add("budget", cmd_budget, "show or set what a sandbox's browser may buy")
    bd.add_argument("id", help="the sandbox")
    bd.add_argument("--limit", help="the most it may spend in all, in dollars")
    bd.add_argument("--auto-under", help="purchases at or under this need no approval, in dollars")
    bd.add_argument("--merchant", action="append", help="a site it may buy from (repeat for more)")
    bd.add_argument("--other", choices=["ask", "block"], help="what any other site gets (default ask)")

    chp = sub.add_parser(
        "channels",
        aliases=["channel"],
        help="messages between sandboxes: list, send, read (-f follows), take, ack, delete. Works inside a sandbox started with --channel, with no key",
    )
    chp.set_defaults(fn=cmd_channels)
    cha = chp.add_subparsers(dest="action", required=True)
    cha.add_parser("list", aliases=["ls"], parents=[common], help="channels you can use, with counts")
    cs = cha.add_parser("send", parents=[common], help="send a message (text, or JSON with --json-body; - reads stdin)")
    cs.add_argument("name")
    cs.add_argument("body")
    cs.add_argument("--json-body", dest="as_json", action="store_true", help="the message is JSON (an object, list or number), not text")
    cr = cha.add_parser("read", parents=[common], help="messages after a number, oldest first")
    cr.add_argument("name")
    cr.add_argument("--after", default=0, help='a message number, or "latest" for only new ones (default 0: the oldest kept)')
    cr.add_argument("--limit", type=int)
    cr.add_argument("--wait", type=int, help="seconds to wait for a message (up to 25)")
    cr.add_argument("-f", "--follow", action="store_true", help="keep printing new messages")
    ct = cha.add_parser("take", parents=[common], help="take the next message nobody has (exit 3 when none)")
    ct.add_argument("name")
    ct.add_argument("--lease", type=int, metavar="SECONDS", help="give it back unless acked in time")
    ct.add_argument("--wait", type=int, help="seconds to wait for one (up to 25)")
    ck = cha.add_parser("ack", parents=[common], help="mark a message you took with a lease as done")
    ck.add_argument("name")
    ck.add_argument("seq", type=int)
    cha.add_parser("delete", parents=[common], help="delete a channel and its messages").add_argument("name")

    rup = sub.add_parser("runners", aliases=["runner"], help="GitHub Actions runners: list connections, jobs with cost, savings vs GitHub-hosted, app (the install link)")
    rup.set_defaults(fn=cmd_runners)
    rua = rup.add_subparsers(dest="action", required=True)
    rua.add_parser("list", aliases=["ls"], parents=[common], help="connected GitHub accounts and repositories")
    rj = rua.add_parser("jobs", parents=[common], help="recent jobs, newest first, with cost and GitHub's price for the same")
    rj.add_argument("--limit", type=int, help="how many jobs (up to 200)")
    rj.add_argument("--repo", help="only one repository, owner/name")
    rj.add_argument("--status", help="only one status, such as done, failed or skipped")
    rjob = rua.add_parser("job", parents=[common], help="one job: status, steps, cost; --log adds GitHub's log split into steps")
    rjob.add_argument("job", help="the job's id (qr runners jobs --json)")
    rjob.add_argument("--log", action="store_true", help="also read GitHub's log of the job")
    rre = rua.add_parser("rerun", parents=[common], help="re-run a finished job on GitHub, like its Re-run button")
    rre.add_argument("job", help="the job's id")
    rre.add_argument("--debug", action="store_true", help="turn on GitHub's debug logging for the new run")
    rua.add_parser("savings", parents=[common], help="spend, GitHub-hosted price for the same jobs, and the median wait").add_argument("--days", type=int)
    rsu = rua.add_parser("setup", parents=[common], help="the guided setup: next step, machines with prices, credit check, the runs-on label")
    rsu.add_argument("--size", help="a size id like eco-2 or performance-4")
    rsu.add_argument("--agent", action="store_true", help="print the instructions to paste into a coding agent")
    rc = rua.add_parser("cache", parents=[common], help="what a connection's Actions cache holds; --purge --repo clears one repository")
    rc.add_argument("connection", help="the connection's id (qr runners list)")
    rc.add_argument("--repo", help="one repository, owner/name")
    rc.add_argument("--purge", action="store_true", help="remove every cache of --repo (cannot be undone)")
    rua.add_parser("app", parents=[common], help="the link that installs the GitHub App, and what's connected")

    def limits_args(sl: argparse.ArgumentParser) -> None:
        sl.add_argument("name")
        sl.add_argument(
            "--rule",
            action="append",
            metavar="'METHODS PATHS'",
            help="an allowed call, like 'POST /v1/chat/completions' or 'GET,HEAD /v1/models/*'; * is one path part, ** any number. Once set, other calls are refused (repeatable; replaces the list)",
        )
        sl.add_argument("--clear-rules", action="store_true", help="allow any call to the secret's hosts again")
        sl.add_argument("--per-run", metavar="requests=N,usd=X", help="limit for one sandbox, or one whole Playground run")
        sl.add_argument("--per-month", metavar="requests=N,usd=X", help="limit for a calendar month (UTC)")
        sl.add_argument("--usd-per-request", type=float, metavar="X", help="what one call costs, for services that don't report usage")
        sl.add_argument("--clear-budget", action="store_true", help="remove the budget")
        sl.add_argument("--spend", metavar="JSON", help="spending rules for a card key (Privacy.com), in cents: '{\"provider\": \"privacy\", \"autoUnder\": 5000, \"blockOver\": 20000, \"newMerchants\": \"ask\"}'")
        sl.add_argument("--clear-spend", action="store_true", help="remove the spending rules")

    _cli_account.add_secrets_parser(sub, common, cmd_secrets, limits_args)
    limits_args(add("secret-limits", cmd_secret_limits, "set which calls a stored secret may make and how much it may be used"))
    sp = add("spend", cmd_spend, "card keys: see what is waiting for a person, or try spending rules")
    spa = sp.add_subparsers(dest="action", required=True)
    sph = spa.add_parser("holds", parents=[common], help="card actions and charges waiting for a person (a person decides them on the Approvals page)")
    sph.add_argument("--status", choices=["pending", "approved", "denied", "used", "expired"], help="only holds in this state")
    spt = spa.add_parser("test", parents=[common], help="try spending rules on one card action or charge, without saving or sending anything")
    spt.add_argument("--rules", required=True, metavar="JSON", help='spending rules in cents, like {"provider": "privacy", "autoUnder": 5000, "blockOver": 20000}')
    spt.add_argument("--event", metavar="JSON", help='like {"kind": "charge", "amountCents": 4200, "merchant": "Acme"}')
    spt.add_argument("--call", metavar="JSON", help='a call to Privacy\'s API, like {"method": "POST", "path": "/v1/cards", "body": {"type": "SINGLE_USE", "spend_limit": 2500}}')
    _cli_account.add_approvals_parser(sub, common, _cli_account.cmd_approvals)
    wl = sub.add_parser(
        "wallets",
        aliases=["wallet"],
        parents=[common],
        help="wallets whose keys sign for sandboxes but never leave: list, create, rules, requests",
        description="Wallets whose private keys never leave Quiet Robot. A sandbox started with --wallet NAME asks one for each transaction; the rules sign it, hold it for a person, or refuse it.",
    )
    wl.set_defaults(fn=cmd_wallets, action=None)
    wa = wl.add_subparsers(dest="action")
    wa.add_parser("list", aliases=["ls"], parents=[common], help="your wallets with addresses and rules (never keys)")
    wc = wa.add_parser("create", parents=[common], help="make a wallet whose key is generated on our servers (an owner or admin signed in to the dashboard; with a key, use the dashboard)")
    wc.add_argument("name")
    wc.add_argument("--rules", metavar="FILE", help="a JSON file of rules to start with")
    wr = wa.add_parser("rules", parents=[common], help="show a wallet's rules, or replace them from a JSON file")
    wr.add_argument("name")
    wr.add_argument("--set", metavar="FILE", help="replace the rules with this JSON file")
    wq = wa.add_parser("requests", aliases=["requests"], parents=[common], help="what sandboxes asked wallets to sign")
    wq.add_argument("--status", choices=["signed", "held", "approved", "denied", "expired", "refused"])
    wq.add_argument("--wallet", dest="wallet_name")
    wd = wa.add_parser("delete", parents=[common], help="delete a wallet and its key for good")
    wd.add_argument("name")
    _cli_account.add_account_parsers(sub, common)

    for name, method, help in [("pause", "pause", "pause a sandbox"), ("resume", "resume", "resume a paused sandbox")]:
        add(name, cmd_simple(method), help).add_argument("id")
    rm = add("rm", cmd_rm, "destroy sandboxes: by id, or every one whose metadata matches --meta", ["destroy"])
    rm.add_argument("ids", nargs="*", metavar="id", help="sandbox ids or saved sandbox names")
    rm.add_argument(
        "--meta",
        action="append",
        metavar="KEY=VALUE",
        help="destroy the sandboxes not yet stopped whose metadata has every KEY=VALUE given (repeatable); with ids, only those ids that match",
    )

    t = add("timeout", cmd_timeout, "set the deadline to now + seconds (0: no time limit)")
    t.add_argument("id")
    t.add_argument("seconds", type=int, help="seconds from now, at least 10; 0 removes the time limit on plans with a card")

    s = add("snapshot", cmd_snapshot, "save a sandbox's files as a snapshot")
    s.add_argument("id")
    s.add_argument("--name")
    add("snapshots", cmd_snapshots, "list snapshots")

    ed = add("editor", cmd_editor, "open a sandbox's code editor and print its private link")
    ed.add_argument("id")
    ed.add_argument("--execution", help="the executionId from an approval, to get the link once it's approved")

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
    add("usage", cmd_usage, "show this month's usage and limits").add_argument("--days", type=int)
    add("policy", cmd_policy, "show your organization's rules: defaults for new sandboxes and the approval rules")
    aiu = add("ai-usage", cmd_ai_usage, "show what your own Claude and OpenAI keys were used for, and the estimated cost")
    aiu.add_argument("--days", type=int, help="1 to 400, default 30")
    aiu.add_argument("--key", help="one key, by its secret name")
    add("templates", cmd_templates, "list our templates and yours")
    tb = add("template-build", cmd_template_build, "build (or rebuild) your own template from a Dockerfile", ["build"])
    tb.add_argument("name")
    tb.add_argument("dockerfile", help="path to the Dockerfile, or - for stdin")
    tb.add_argument("--description")
    tb.add_argument("--no-wait", action="store_true", help="return once the build has started")
    tg = add("template", cmd_template, "show one of your templates")
    tg.add_argument("name")
    tg.add_argument("--log", action="store_true", help="print the latest build's log")
    add("template-rm", cmd_template_rm, "delete one of your templates").add_argument("name")
    rp = add("report", cmd_report, "what the agent did in a sandbox, from the audit log")
    rp.add_argument("id")
    rp.add_argument("--pdf", metavar="FILE", help="save it as a PDF")
    add("undo", cmd_undo, "put a sandbox's files back to just before a command ran").add_argument("execution")
    le = add("learn", cmd_learn, "learn mode: record the hosts a sandbox reaches, then allow only those")
    le.add_argument("id")
    le.add_argument("action", choices=["start", "show", "apply", "stop"])
    le.add_argument("--allow", action="append", metavar="HOST", help="with apply: allow only these (default: everything seen)")
    dc = add("docs", cmd_docs, "search the docs (no key needed); each answer links its Markdown page")
    dc.add_argument("query", nargs="+", help="what you want to know, in plain words")
    dc.add_argument("--product", choices=["sandboxes", "runners", "playground", "kip", "sithu", "insights"], help="only this product's docs")
    dc.add_argument("--limit", type=int, default=6, help="how many sections (default 6)")
    sc = add("spend-cap", cmd_spend_cap, "cap what a sandbox may spend (an API key may only lower it)")
    sc.add_argument("id")
    sc.add_argument("dollars", help="a dollar amount, or none")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    if a.command == "run" and a.cmd and a.cmd[0] in RUN_ACTIONS:
        outer = a
        a = run_parser().parse_args(a.cmd)
        a.fn = cmd_graph_run
        a.json = a.json or outer.json
        a.api_key = a.api_key or outer.api_key
        a.base_url = a.base_url or outer.base_url
    elif a.command in ("exec", "run"):
        if a.cmd and a.cmd[0] == "--":
            a.cmd = a.cmd[1:]
        if not a.cmd:
            print(f"qr {a.command}: give a command to run", file=sys.stderr)
            return 2
    try:
        if getattr(a, "account", None):
            return a.account(a)
        # Inside a sandbox started with channels: no key, the sandbox's own address.
        if getattr(a, "fn", None) is cmd_docs:
            return a.fn(None, a)
        if getattr(a, "fn", None) is cmd_channels and os.environ.get("QR_CHANNELS_URL") and not (a.api_key or os.environ.get("QR_API_KEY")):
            return a.fn(None, a)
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
