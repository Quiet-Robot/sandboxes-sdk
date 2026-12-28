"""Sandbox execution, shell, file transfer, code kernel, editor, and port CLI commands."""

from __future__ import annotations

import argparse
import io
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
from typing import Any

from ._cli_account import preview_text
from ._cli_common import _command, _create, _kv, _pending, _print, _write, create_args
from .client import CommandDeniedError, Sandbox, Sandboxes, SandboxesError


def cmd_exec(qr: Sandboxes, a: argparse.Namespace) -> int:
    sbx = qr.get(a.id)
    cmd = _command(a.cmd)
    if a.preview:
        return _preview(sbx, cmd, a)

    pending = _pending
    return _run(sbx, cmd, a, pending)


def _preview(sbx: Sandbox, cmd: str, a: argparse.Namespace) -> int:
    """Tries cmd on a copy and shows what it changed there. The command itself waits for a person."""
    r = sbx.preview_command(cmd, cwd=a.cwd, env=_kv(a.env, "--env"), timeout_ms=a.timeout_ms, stdin=_read_optional_stdin(a))
    e, p = r["execution"], r["preview"]
    _print(a, r, f"{preview_text(p)}\n\n{e['id']} hasn't run. To approve or deny it: qr approvals approve {e['id']}")
    return 0 if p and p["status"] == "ready" else 1


def _read_optional_stdin(a: argparse.Namespace) -> Any:
    path = getattr(a, "stdin", None)
    if not path:
        return None
    return sys.stdin.read() if path == "-" else open(path).read()


def _print_blocked(e: dict) -> None:
    """Which sites the sandbox's network rules refused, and how to allow them."""
    network = e.get("network")
    if network:
        print(f"qr: {network['help']}", file=sys.stderr)


def _format_exec_exit(a: argparse.Namespace, e: dict) -> int:
    if a.json:
        _print(a, e)
    elif e["status"] == "pending_approval":
        print(f"{e['id']} is waiting for approval.", file=sys.stderr)
        return 0
    elif e.get("timedOut"):
        print("qr: the command timed out", file=sys.stderr)
    if not a.json:
        _print_blocked(e)
    code = e.get("exitCode")
    return code if isinstance(code, int) else (0 if e["status"] == "completed" else 1)


def _run(sbx: Sandbox, cmd: str, a: argparse.Namespace, pending=_pending) -> int:
    """Runs cmd, streaming its output unless --json. Returns its exit code."""
    stdin = _read_optional_stdin(a)
    sudo = "keep" if getattr(a, "sudo_keep", False) else "auto" if getattr(a, "sudo", False) else None
    if getattr(a, "background", False):
        p = sbx.spawn(cmd, cwd=a.cwd, env=_kv(a.env, "--env"), timeout_ms=a.timeout_ms, stdin=stdin, on_pending=pending, sudo=sudo)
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
            sudo=sudo,
        )
    except CommandDeniedError as err:
        print(str(err), file=sys.stderr)
        return 126
    return _format_exec_exit(a, e)


def _print_app_link(a: argparse.Namespace, r: Any, command: str) -> int:
    """Prints the link `qr editor`, `qr t3` or `qr screens` got, or how to get it once someone approves."""
    if r.get("status") == "ready":
        _print(a, r, r["url"])
        return 0
    _print(a, r, f"Waiting for approval. Once someone approves it, run: qr {command} {a.id} --execution {r.get('executionId')}")
    return 3


def cmd_editor(qr: Sandboxes, a: argparse.Namespace) -> int:
    return _print_app_link(a, qr.get(a.id).open_editor(a.execution), "editor")


def cmd_t3(qr: Sandboxes, a: argparse.Namespace) -> int:
    return _print_app_link(a, qr.get(a.id).open_t3_code(a.execution), "t3")


def cmd_screens(qr: Sandboxes, a: argparse.Namespace) -> int:
    return _print_app_link(a, qr.get(a.id).open_screens(a.execution), "screens")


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


def cmd_logs(qr: Sandboxes, a: argparse.Namespace) -> int:
    e = qr.execution(a.execution)
    if e["status"] != "running" or not a.follow:
        if a.json:
            _print(a, e)
        else:
            sys.stdout.write(e.get("stdout") or "")
            sys.stderr.write(e.get("stderr") or "")
            _print_blocked(e)
        return 0
    from .client import Process

    e = Process(qr, e).wait(_write(sys.stdout), _write(sys.stderr))
    _print_blocked(e)
    code = e.get("exitCode")
    return code if isinstance(code, int) else 0


def cmd_kill(qr: Sandboxes, a: argparse.Namespace) -> int:
    e = qr.request("POST", f"/executions/{a.execution}/kill", {"signal": a.signal})
    _print(a, e, f"{e['id']} {e['status']}")
    return 0


def _enable_raw_tty(t: Any) -> Any:
    if not sys.stdin.isatty():
        return None
    import signal
    import termios
    import tty as ttymod

    old = termios.tcgetattr(sys.stdin.fileno())
    ttymod.setraw(sys.stdin.fileno())

    def on_resize(*_: Any) -> None:
        try:
            c, r = os.get_terminal_size()
            t.resize(c, r)
        except Exception:
            pass

    signal.signal(signal.SIGWINCH, on_resize)
    return old


def _pump_terminal_stdin(t: Any) -> None:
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


def cmd_shell(qr: Sandboxes, a: argparse.Namespace) -> int:
    """An interactive terminal: raw keyboard in, screen out, resized with the window."""
    sbx = qr.get(a.id)
    cols, rows = os.get_terminal_size() if sys.stdout.isatty() else (100, 30)
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    t = sbx.terminal(cols=cols, rows=rows, cmd=_command(cmd) if cmd else None, on_pending=_pending, sudo="keep" if a.sudo_keep else None)
    if t.execution["status"] != "running":
        print(f"qr: terminal {t.execution['status']}", file=sys.stderr)
        return 1
    old = _enable_raw_tty(t)
    threading.Thread(target=_pump_terminal_stdin, args=(t,), daemon=True).start()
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


_SKIP_DIRS = frozenset((".git", "node_modules", ".venv", "__pycache__"))
_SECRET_NAMES = frozenset((".env", ".npmrc", ".pypirc", ".netrc", ".git-credentials"))
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


def _looks_secret(name: str) -> bool:
    n = name.lower()
    if n in _SECRET_NAMES or n.startswith(".env.") or n.endswith(_SECRET_SUFFIXES):
        return True
    return n.startswith(("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")) and not n.endswith(".pub")


def _tar_local_dir(local: str, skipped: "list[str] | None" = None, include_secrets: bool = False) -> bytes:
    """Packs a folder. Build folders and `.git` are left out at the top level. Files that commonly
    hold secrets (.env, .npmrc, keys) are left out unless include_secrets; their names go into
    `skipped` when it is given."""

    def keep(info: tarfile.TarInfo) -> "tarfile.TarInfo | None":
        parts = info.name.split("/")
        if parts[0] in _SKIP_DIRS:
            return None
        if not include_secrets and not info.isdir() and _looks_secret(parts[-1]):
            if skipped is not None:
                skipped.append(info.name)
            return None
        return info

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in sorted(os.listdir(local)):
            tar.add(os.path.join(local, name), arcname=name, filter=keep)
    return buf.getvalue()


def _upload_directory(sbx: Sandbox, local: str, remote: str, include_secrets: bool = False) -> str:
    skipped: list[str] = []
    archive = _tar_local_dir(local, skipped, include_secrets)
    tmp = ".qr/upload.tgz"
    sbx.exec("mkdir -p ~/.qr")
    sbx.files.write(tmp, archive)
    q = shlex.quote(remote)
    e = sbx.exec(f"mkdir -p {q} && tar -xzf ~/{tmp} -C {q} && rm -f ~/{tmp}")
    if e.get("exitCode") != 0:
        raise SandboxesError(500, "upload_failed", e.get("stderr") or "tar failed")
    note = ""
    if skipped:
        names = ", ".join(sorted(skipped)[:10]) + (", ..." if len(skipped) > 10 else "")
        note = f"; left out {len(skipped)} file{'s' if len(skipped) != 1 else ''} that may hold secrets ({names}). Add --include-secrets to copy them"
    return f"Copied {local} to {remote} ({len(archive)} bytes compressed{note})"


def _upload_file(sbx: Sandbox, local: str, remote: str) -> str:
    with open(local, "rb") as f:
        data = f.read()
    if remote == ".":
        remote = os.path.basename(local)
    elif remote.endswith("/"):
        remote = remote.rstrip("/") + "/" + os.path.basename(local)
    r = sbx.files.write(remote, data)
    return f"Wrote {r['bytes']} bytes to {r['path']}"


def upload(sbx: Sandbox, local: str, remote: str, include_secrets: bool = False) -> str:
    """Copies a local file or folder into the sandbox. Folders go as one tar; files that commonly
    hold secrets are left out of a folder unless include_secrets."""
    if os.path.isdir(local):
        return _upload_directory(sbx, local, remote, include_secrets)
    return _upload_file(sbx, local, remote)


def _check_member(member: tarfile.TarInfo, dest: str) -> None:
    """Refuses an archive entry that would be written outside `dest` or is not a plain file, folder or safe link."""
    root = os.path.realpath(dest)
    name = member.name
    if os.path.isabs(name) or ".." in name.split("/") or (os.sep != "/" and ".." in name.split(os.sep)):
        raise SandboxesError(500, "download_failed", f"The archive has an unsafe path: {name!r}")
    target = os.path.realpath(os.path.join(root, name))
    if target != root and not target.startswith(root + os.sep):
        raise SandboxesError(500, "download_failed", f"The archive has an unsafe path: {name!r}")
    if member.issym() or member.islnk():
        # A symbolic link is resolved from the folder that holds it (not from where an existing link of
        # the same name already points); a hard link names a path from the archive's root.
        base = os.path.realpath(os.path.join(root, os.path.dirname(name))) if member.issym() else root
        link = os.path.realpath(os.path.join(base, member.linkname))
        if os.path.isabs(member.linkname) or (link != root and not link.startswith(root + os.sep)):
            raise SandboxesError(500, "download_failed", f"The archive has a link that leaves the folder: {name!r}")
    elif not (member.isfile() or member.isdir()):
        raise SandboxesError(500, "download_failed", f"The archive has an entry that isn't a file or folder: {name!r}")


def _extract_tar(data: bytes, local: str) -> None:
    os.makedirs(local, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        # Always check every entry first. On Python 3.12 and the patched older releases the
        # "data" filter also applies; on older ones the checks above are all there is, so a
        # link is refused outright rather than risk a write through it.
        members = tar.getmembers()
        for m in members:
            _check_member(m, local)
        if hasattr(tarfile, "data_filter"):
            tar.extractall(local, members=members, filter="data")
        else:
            for m in members:
                if m.issym() or m.islnk():
                    raise SandboxesError(500, "download_failed", f"This Python can't safely unpack links: {m.name!r}. Update Python.")
            tar.extractall(local, members=members)


def download(sbx: Sandbox, remote: str, local: str) -> str:
    q = shlex.quote(remote)
    if sbx.exec(f"test -d {q}").get("exitCode") == 0:
        tmp = ".qr/download.tgz"
        e = sbx.exec(f"mkdir -p ~/.qr && tar -czf ~/{tmp} -C {q} .")
        if e.get("exitCode") != 0:
            raise SandboxesError(500, "download_failed", e.get("stderr") or "tar failed")
        data = sbx.files.read(tmp)
        sbx.exec(f"rm -f ~/{tmp}")
        _extract_tar(data, local)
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
        msg = upload(qr.get(dst_id), src, dst, getattr(a, "include_secrets", False))
    else:
        msg = download(qr.get(src_id), src, dst)
    print(msg)
    return 0


def _domain_text(d: Any) -> str:
    """A domain in words: where it opens, or the DNS record it waits for."""
    if d["status"] == "verified":
        opens = f"opens port {d['port']} of {d['sandboxId']}" if d.get("port") else "opens nothing yet: qr domains point"
        return f"{d['hostname']} is verified and {opens}" + (f"\n{d['shareUrl']}" if d.get("shareUrl") else "")
    line = lambda r: f"  {r['type']:<6} {r['name']}  {r['value']}"  # noqa: E731
    lines = [d.get("problem") or f"Set this DNS record for {d['hostname']}:", *map(line, d["dns"]["cname"])]
    lines += ["If the name can't have a CNAME, set these instead:" if len(d["dns"]["txt"]) > 1 else "If the name can't have a CNAME, set this instead:", *map(line, d["dns"]["txt"])]
    return "\n".join([*lines, f"Then run: qr domains verify {d['hostname']}"])


def cmd_domains(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Your own domains for shared ports."""
    if a.action == "add":
        if (a.sandbox is None) != (a.port is None):
            raise ValueError("give both the sandbox and the port, or neither")
        r = qr.add_domain(a.domain, a.sandbox, a.port)
        _print(a, r, _domain_text(r))
    elif a.action == "verify":
        r = qr.verify_domain(a.domain)
        _print(a, r, _domain_text(r) + (f"\n{r['problem']}" if r["status"] == "verified" and r.get("problem") else ""))
        return 0 if r["status"] == "verified" else 1
    elif a.action == "point":
        r = qr.point_domain(a.domain, a.sandbox, a.port)
        _print(a, r, f"{r['hostname']} now opens port {r['port']} of {r['sandboxId']}")
    elif a.action == "rm":
        _print(a, qr.remove_domain(a.domain), f"removed {a.domain}")
    else:
        rows = qr.domains()
        text = "\n".join(f"{d['hostname']:<36} {d['status']:<9} {(d['sandboxId'] + ':' + str(d['port'])) if d.get('port') else '-'}" for d in rows)
        _print(a, rows, text or "No domains. Add one: qr domains add demo.example.com SANDBOX PORT")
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


def cmd_file_link(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.get(a.id).files.link(a.path, "write" if a.upload else "read", expires_in=a.expires)
    _print(a, r, f"{r['url']}\nExpires {r['expiresAt']}")
    return 0


def cmd_unexpose(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.get(a.id).ports.close(a.port)
    _print(a, rows, f"Port {a.port} closed.")
    return 0


def _ssh_config(access: dict, host: str) -> str:
    """An ssh config for one connection: the token stays out of the process list, and the person's own settings hold for the rest."""
    lines = [f"Host {host}", f"  HostName {access['host']}", f"  Port {access['port']}", f"  User {access['user']}", "Host *", "  Include ~/.ssh/config"]
    return "\n".join(lines) + "\n"


def _ssh_client(args: list) -> int:
    p = subprocess.Popen(args)
    # Ctrl-C is for the program at the other end, or ends ssh itself, and the access is revoked after it.
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return p.wait()
    finally:
        signal.signal(signal.SIGINT, before)


def cmd_ssh(qr: Sandboxes, a: argparse.Namespace) -> int:
    ssh = shutil.which("ssh")
    if not ssh:
        raise SystemExit(f"qr: ssh isn't installed here. `qr shell {a.id}` opens a terminal without it.")
    sbx = qr.get(a.id)
    try:
        access = sbx.ssh.create(name="qr ssh", expires_in="24h")
    except SandboxesError as e:
        # Without SSH on this account or server, a plain `qr ssh ID` still opens a terminal.
        if a.args or e.code not in ("plan_limit", "not_available"):
            raise
        print(f"qr: {e}\nqr: opening a terminal with `qr shell` instead", file=sys.stderr)
        a.cmd, a.sudo_keep = [], False
        return cmd_shell(qr, a)
    try:
        with tempfile.TemporaryDirectory(prefix="qr-ssh-") as folder:
            config = os.path.join(folder, "config")
            with open(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(_ssh_config(access, sbx.id))
            return _ssh_client([ssh, "-F", config, sbx.id, *a.args])
    finally:
        sbx.ssh.revoke(access["id"])


def cmd_ssh_access(qr: Sandboxes, a: argparse.Namespace) -> int:
    ssh = qr.get(a.id).ssh
    if a.action == "create":
        key = None
        if a.public_key:
            with open(os.path.expanduser(a.public_key)) as f:
                key = f.read()
        x = ssh.create(public_key=key, name=a.name, expires_in=a.expires)
        note = "Anyone who has this command can get in. It isn't shown again." if x.get("token") else "It works with that key's private half."
        _print(a, x, f"{x['command']}\n{x['id']} works until {x['expiresAt']}. {note}")
    elif a.action in ("list", "ls"):
        rows = ssh.list()
        lines = [f"{x['id']}  {x['status']:<8} {x['type']:<10}  {x['name'] or '-'}  until {x['expiresAt']}" for x in rows]
        _print(a, rows, "\n".join(lines) or "No SSH access.")
    else:
        x = ssh.revoke(a.access_id)
        _print(a, x, f"{x['id']} revoked, and its connections cut.")
    return 0


def cmd_token(qr: Sandboxes, a: argparse.Namespace) -> int:
    tokens = qr.get(a.id).tokens
    if a.action == "create":
        t = tokens.create(a.allow, a.origin, executions=a.execution, name=a.name, expires_in=a.expires)
        _print(a, t, f"{t['token']}\n{t['id']} works on pages of {', '.join(t['origins'])} until {t['expiresAt']}. The token isn't shown again.")
    elif a.action in ("list", "ls"):
        rows = tokens.list()
        lines = [f"{t['id']}  {t['status']:<8} {','.join(t['allow'])}  {', '.join(t['origins'])}  until {t['expiresAt']}" for t in rows]
        _print(a, rows, "\n".join(lines) or "No sandbox tokens.")
    elif a.action == "extend":
        t = tokens.extend(a.token_id, expires_in=a.expires)
        _print(a, t, f"{t['id']} works until {t['expiresAt']}")
    else:
        t = tokens.revoke(a.token_id)
        _print(a, t, f"{t['id']} revoked, and its terminals closed.")
    return 0


def _print_code_output(r: dict) -> None:
    sys.stdout.write(r["stdout"])
    sys.stderr.write(r["stderr"])
    for x in r["results"]:
        if x.get("png"):
            print(f"[figure: {len(x['png']) * 3 // 4} byte PNG]")
        elif x.get("text"):
            print(x["text"])
    if r.get("error"):
        sys.stderr.write(r["error"]["traceback"] or r["error"]["value"])


def _read_code(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as err:
        raise ValueError(f"can't read {path}: {err.strerror}") from err


def cmd_code(qr: Sandboxes, a: argparse.Namespace) -> int:
    code = _read_code(a.file)
    r = qr.get(a.id).run_code(code, context=a.context, on_pending=_pending)
    if a.json:
        r.pop("execution", None)
        _print(a, r)
    else:
        _print_code_output(r)
    return 1 if r.get("error") else 0


def _upload_run_inputs(sbx: Sandbox, uploads: list, include_secrets: bool = False) -> None:
    for up in uploads:
        local, _, remote = up.partition(":")
        print("qr: " + upload(sbx, local, remote or "work", include_secrets), file=sys.stderr)


def _download_run_outputs(sbx: Sandbox, downloads: list) -> None:
    for down in downloads:
        remote, _, local = down.partition(":")
        try:
            print("qr: " + download(sbx, remote, local or "."), file=sys.stderr)
        except SandboxesError as err:
            print(f"qr: could not copy {remote}: {err.message}", file=sys.stderr)


def _cleanup_run_sandbox(sbx: Sandbox, keep: bool) -> None:
    if keep:
        print(f"qr: kept {sbx.id}", file=sys.stderr)
        return
    try:
        sbx.destroy()
    except SandboxesError:
        pass


def cmd_run(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Start a sandbox, copy files in, run one command, copy results out, clean up."""
    # A one-off run is thrown away afterwards, so nothing is saved unless --keep.
    if not a.keep:
        a.ephemeral = True
    sbx = _create(qr, a)
    print(f"qr: started {sbx.id}", file=sys.stderr)
    code = 1
    try:
        uploads = a.upload or []
        _upload_run_inputs(sbx, uploads, getattr(a, "include_secrets", False))
        a.cwd = a.cwd or ((uploads[0].partition(":")[2] or "work") if uploads else None)
        code = _run(sbx, _command(a.cmd), a)
        _download_run_outputs(sbx, a.download or [])
    finally:
        _cleanup_run_sandbox(sbx, a.keep)
    return code


SUDO_KEEP_HELP = "like --sudo, and what the command leaves running goes on using sudo after it ends, until the sandbox stops"


def _exec_options(e: argparse.ArgumentParser) -> None:
    e.add_argument("--cwd")
    e.add_argument("--env", action="append", metavar="KEY=VALUE")
    e.add_argument("--timeout-ms", type=int)
    e.add_argument("--no-wait", action="store_true", help="return at once if the command needs approval")
    e.add_argument("--stdin", metavar="FILE", help="send a file (or - for this stdin) to the command")
    e.add_argument("--preview", action="store_true", help="don't run it: try it on a copy of the sandbox, show what it would change, and leave it waiting for a person (Pro)")
    e.add_argument("--background", action="store_true", help="start it and print its execution id; read it with qr logs")
    e.add_argument("--sudo", action="store_true", help="let what the command starts use sudo, such as an install script that calls it (runs without root when an approval rule would hold sudo)")
    e.add_argument("--sudo-keep", action="store_true", help=SUDO_KEEP_HELP)


def _shell_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--sudo-keep", action="store_true", help="let what is typed use sudo, and what is left running keep it, unless an approval rule would hold sudo")


def read_options_after_id(a: argparse.Namespace, common: argparse.ArgumentParser) -> None:
    """`qr exec ID --no-wait -- cmd`, `qr shell ID --sudo-keep`: argparse leaves everything after the id in a.cmd,
    so qr's own options there are read into `a` here. A command never starts with a dash."""
    if not a.cmd or a.cmd[0] == "--" or not a.cmd[0].startswith("-"):
        return
    shell = a.fn is cmd_shell
    p = argparse.ArgumentParser(prog="qr shell ID" if shell else "qr exec ID", parents=[common], allow_abbrev=False)
    (_shell_options if shell else _exec_options)(p)
    p.add_argument("cmd", nargs=argparse.REMAINDER)
    p.parse_args(a.cmd, namespace=a)


def add_exec_and_run_parsers(add: Any, cmd_run_fn: Any) -> None:
    e = add("exec", cmd_exec, "run a command (waits for approval if a rule holds it)")
    e.add_argument("id")
    e.add_argument("cmd", nargs=argparse.REMAINDER)
    _exec_options(e)

    r = add(
        "run",
        cmd_run_fn,
        "start a sandbox, copy files in, run a command, copy results out, then destroy it; "
        "or qr run start|list|show|cancel for runs of a graph",
    )
    create_args(r)
    r.add_argument("--upload", action="append", metavar="LOCAL[:REMOTE]", help="copy a file or folder in first (default folder: work); the command runs there")
    r.add_argument("--include-secrets", action="store_true", help="also copy .env, .npmrc, key files and the like when uploading a folder (left out by default)")
    r.add_argument("--download", action="append", metavar="REMOTE[:LOCAL]", help="copy a file or folder out afterwards (repeatable)")
    r.add_argument("--cwd")
    r.add_argument("--timeout-ms", type=int, help="the command's time limit (default 10 minutes)")
    r.add_argument("--sudo", action="store_true", help="let what the command starts use sudo, such as an install script that calls it (runs without root when an approval rule would hold sudo)")
    r.add_argument("--keep", action="store_true", help="don't destroy the sandbox afterwards")
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="the command, after --")


def add_interactive_and_port_parsers(add: Any, common: argparse.ArgumentParser) -> None:
    sh = add("shell", cmd_shell, "open an interactive terminal in a sandbox", ["terminal"])
    _shell_options(sh)
    sh.add_argument("id")
    sh.add_argument("cmd", nargs=argparse.REMAINDER, help="a program to run instead of a login shell")

    sc = add("ssh", cmd_ssh, "connect to a sandbox with your own ssh, for as long as it runs")
    sc.add_argument("id")
    sc.add_argument("args", nargs=argparse.REMAINDER, help="more for ssh: options such as -L 3000:localhost:3000, or a command to run")

    lg = add("logs", cmd_logs, "print a command's output (follow a running one with -f)")
    lg.add_argument("execution")
    lg.add_argument("-f", "--follow", action="store_true")
    k = add("kill", cmd_kill, "stop a running command")
    k.add_argument("execution")
    k.add_argument("--signal", default="TERM", choices=["TERM", "KILL", "INT", "HUP", "QUIT", "USR1", "USR2"])

    cp = add("cp", cmd_cp, "copy a file or folder in or out: qr cp ./src sbx_123:app, qr cp sbx_123:out ./out")
    cp.add_argument("src")
    cp.add_argument("dst")
    cp.add_argument("--include-secrets", action="store_true", help="also copy .env, .npmrc, key files and the like when uploading a folder (left out by default)")

    co = add("code", cmd_code, "run Python in the sandbox's notebook kernel (variables persist)")
    co.add_argument("--context", metavar="NAME", help="a separate kernel by a name you choose, with variables of its own")
    co.add_argument("id")
    co.add_argument("file", nargs="?", default="-", help="a .py file, or - for stdin")

    add("ports", cmd_ports, "list a sandbox's preview URLs").add_argument("id")
    ex = add("expose", cmd_expose, "give a port a preview URL")
    ex.add_argument("id")
    ex.add_argument("port", type=int)
    ex.add_argument("--public", action="store_true", help="anyone with the URL (default: needs the token or share link)")
    ex.add_argument("--expires", help="stop answering after this long: 30m, 1h, 24h, 7d (default: never)")
    lk = add("link", cmd_link, "make a private link to a port that expires")
    lk.add_argument("id")
    lk.add_argument("port", type=int)
    lk.add_argument("--expires", default="24h", help="how long the link works: 30m, 1h, 24h, 7d (default 24h)")
    un = add("unexpose", cmd_unexpose, "stop exposing a port")
    un.add_argument("id")
    un.add_argument("port", type=int)

    dm = add("domains", cmd_domains, "your own domains for shared ports: list, add, verify, point, rm")
    dma = dm.add_subparsers(dest="action")
    for name, text, target in (
        ("add", "open a shared port on a domain you own; prints the DNS record to set", "?"),
        ("verify", "check the domain's DNS record", None),
        ("point", "move a domain to another sandbox's port, with no DNS change", 1),
        ("rm", "remove a domain", None),
    ):
        one = dma.add_parser(name, help=text, parents=[common])
        one.add_argument("domain", help="like demo.example.com")
        if target == "?":
            one.add_argument("sandbox", nargs="?", help="the sandbox it opens (or point it later)")
            one.add_argument("port", nargs="?", type=int, help="one of its shared ports")
        elif target:
            one.add_argument("sandbox")
            one.add_argument("port", type=int)


def add_token_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    t = sub.add_parser("token", parents=[common], help="tokens that let a web page use one sandbox: create, list, extend, revoke")
    t.set_defaults(fn=cmd_token)
    actions = t.add_subparsers(dest="action", required=True)
    c = actions.add_parser("create", parents=[common], help="make one and print it, this once")
    c.add_argument("id")
    c.add_argument("--allow", action="append", required=True, choices=["terminal", "output", "files:read", "files:write"], help="what the page may do (repeatable). terminal is full use of the sandbox")
    c.add_argument("--origin", action="append", required=True, metavar="URL", help="a site whose pages may use it, like https://app.example.com (repeatable)")
    c.add_argument("--execution", action="append", metavar="ID", help="with --allow output: a command whose output it may read (repeatable)")
    c.add_argument("--name")
    c.add_argument("--expires", help="how long it works: 15m (the default) to 24h")
    actions.add_parser("list", aliases=["ls"], parents=[common], help="a sandbox's tokens").add_argument("id")
    e = actions.add_parser("extend", parents=[common], help="move a working token's end; the page keeps the token it has")
    e.add_argument("id")
    e.add_argument("token_id", help="the token's id (sbt_…), from qr token list")
    e.add_argument("--expires", help="how long from now: 15m (the default) to 24h")
    r = actions.add_parser("revoke", parents=[common], help="end one at once and close the terminals it opened")
    r.add_argument("id")
    r.add_argument("token_id", help="the token's id (sbt_…), from qr token list")


def add_ssh_access_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    s = sub.add_parser("ssh-access", parents=[common], help="who can connect to a sandbox with ssh: create, list, revoke")
    s.set_defaults(fn=cmd_ssh_access)
    actions = s.add_subparsers(dest="action", required=True)
    c = actions.add_parser("create", parents=[common], help="let someone in and print the ssh command, this once")
    c.add_argument("id")
    c.add_argument("--public-key", metavar="FILE", help="let this key in, such as ~/.ssh/id_ed25519.pub, instead of making a token")
    c.add_argument("--name")
    c.add_argument("--expires", help="how long it works: 1h (the default) to 24h, or to 30d with --public-key")
    actions.add_parser("list", aliases=["ls"], parents=[common], help="who can connect to a sandbox").add_argument("id")
    r = actions.add_parser("revoke", parents=[common], help="end one at once: its connections are cut and what they started stops")
    r.add_argument("id")
    r.add_argument("access_id", help="the access's id (ssh_…), from qr ssh-access list")


def add_editor_and_file_parsers(add: Any) -> None:
    ed = add("editor", cmd_editor, "open a sandbox's code editor and print its private link")
    ed.add_argument("id")
    ed.add_argument("--execution", help="the executionId from an approval, to get the link once it's approved")

    t3 = add("t3", cmd_t3, "open T3 Code in a t3-code or coding-agent sandbox and print its private link (the pairing works once, within an hour; treat the link as a secret)")
    t3.add_argument("id")
    t3.add_argument("--execution", help="the executionId from an approval, to get the link once it's approved")

    screens = add("screens", cmd_screens, "open the page with every agent's screen in a t3-code sandbox and print its private link")
    screens.add_argument("id")
    screens.add_argument("--execution", help="the executionId from an approval, to get the link once it's approved")

    fl = add("file-link", cmd_file_link, "make a link that downloads or uploads one file with no key")
    fl.add_argument("id")
    fl.add_argument("path")
    fl.add_argument("--upload", action="store_true", help="a link that uploads the file: PUT its bytes, or POST a form (default: downloads it)")
    fl.add_argument("--expires", default="1h", help="how long the link works: 30m, 1h, 24h, 7d at most (default 1h)")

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
