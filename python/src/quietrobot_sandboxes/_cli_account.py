"""`qr login`, `qr logout`, `qr whoami`, `qr secrets` and `qr approvals`.

Kept apart from cli.py because these commands handle sign-ins and key values:
a value is only ever read from a hidden prompt or stdin (never an argument,
which shell history and `ps` would keep) and is never printed.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import http.server
import json
import os
import platform
import re
import secrets as _random
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional

from . import _credentials, _tls
from .client import DEFAULT_BASE_URL, Sandboxes, SandboxesError

#: Allowed hosts filled in for well-known key names when --allowed-host is left out.
KNOWN_HOSTS = {
    "ANTHROPIC_API_KEY": ["api.anthropic.com"],
    "OPENAI_API_KEY": ["api.openai.com"],
}

LOGIN_TIMEOUT_SEC = 300


def _print(a: argparse.Namespace, data: Any, text: Optional[str] = None) -> None:
    if getattr(a, "json", False) or text is None:
        print(json.dumps(data, indent=2))
    else:
        print(text)


def _root(a: argparse.Namespace) -> str:
    return (a.base_url or os.environ.get("QR_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _tty() -> bool:
    return sys.stdin.isatty()


def _confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not _tty():
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def read_value(prompt: str, from_stdin: bool = False) -> str:
    """A key value from a hidden prompt, or from stdin when it isn't a terminal
    (or --stdin). Surrounding whitespace and a trailing newline are dropped."""
    if from_stdin or not _tty():
        value = sys.stdin.read()
    else:
        value = getpass.getpass(prompt)
    value = value.strip()
    if not value:
        raise SystemExit("qr: no value given")
    return value


# -- login ------------------------------------------------------------------------


def _get_json(url: str) -> Dict[str, Any]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30, context=_tls.context()) as res:
            return json.loads(res.read() or b"{}")
    except (urllib.error.URLError, ValueError, OSError):
        return {}


def _post_json(url: str, body: Dict[str, Any]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30, context=_tls.context()) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return json.loads(err.read() or b"{}")
        except ValueError:
            return {"error": f"HTTP {err.code}"}


def _origin(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.netloc}".lower()


def _metadata(root: str) -> Dict[str, str]:
    """The sign-in addresses the API names. The server that answers is only trusted for what it can be
    held to: it must name itself, and the places a code or token is sent must be on its own origin.
    The page the person approves on (authorization_endpoint) may be elsewhere, such as the dashboard,
    but must be https (or this computer)."""
    m = _get_json(root + "/.well-known/oauth-authorization-server")
    home = _origin(root)
    if m.get("issuer") and _origin(m["issuer"]) != home:
        raise SystemExit(f"qr: {root} named a different server as its sign-in issuer; nothing was sent")
    out = {
        "issuer": m.get("issuer") or root,
        "authorization_endpoint": m.get("authorization_endpoint") or "",
        "token_endpoint": m.get("token_endpoint") or root + "/oauth/token",
        "registration_endpoint": m.get("registration_endpoint") or root + "/oauth/register",
        "revocation_endpoint": m.get("revocation_endpoint") or root + "/oauth/revoke",
        "iss_required": "1" if m.get("authorization_response_iss_parameter_supported") else "",
    }
    for key in ("token_endpoint", "registration_endpoint", "revocation_endpoint"):
        if _origin(out[key]) != home:
            raise SystemExit(f"qr: {root} named a sign-in address on another server ({key}); nothing was sent")
    auth = urllib.parse.urlsplit(out["authorization_endpoint"]) if out["authorization_endpoint"] else None
    if auth and not (auth.scheme == "https" or (auth.scheme == "http" and (auth.hostname or "") in ("localhost", "127.0.0.1", "::1"))):
        raise SystemExit("qr: the sign-in page isn't served over https; nothing was sent")
    return out


def _client_id(root: str, meta: Dict[str, str]) -> str:
    """This computer's qr, registered once per API address (RFC 7591) and remembered."""
    data = _credentials.load_all()
    clients = data.setdefault("clients", {})
    if clients.get(root):
        return clients[root]
    host = socket.gethostname().split(".")[0][:30] or platform.system()
    out = _post_json(
        meta["registration_endpoint"],
        {
            "client_name": f"qr on {host}",
            # A loopback address matches any port (RFC 8252), so one registration does.
            "redirect_uris": ["http://127.0.0.1/callback"],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    cid = out.get("client_id")
    if not cid:
        raise SystemExit(f"qr: could not start sign-in: {out.get('error_description') or out.get('error') or 'no client id'}")
    clients[root] = cid
    _credentials.save_all(data)
    return cid


_DONE_PAGE = (
    "<!doctype html><meta charset=utf-8><title>qr</title>"
    "<body style='font:16px system-ui;margin:4rem auto;max-width:28rem;text-align:center'>"
    "<h1 style='font-size:1.4rem'>{title}</h1><p>{body}</p></body>"
)


def _wait_for_code(state: str, open_browser: bool, url_for) -> Dict[str, str]:
    """Opens a one-use listener on 127.0.0.1, sends the person to the sign-in
    page and returns the query the browser comes back with."""
    got: Dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server's name)
            u = urllib.parse.urlsplit(self.path)
            if u.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            ok = q.get("state") == state and "code" in q
            if q.get("state") == state:
                got.update(q)
                done.set()
            title, body = (
                ("Signed in", "You can close this tab and go back to your terminal.")
                if ok
                else ("Sign-in didn't finish", "Go back to your terminal for details.")
            )
            page = _DONE_PAGE.format(title=title, body=body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = url_for(f"http://127.0.0.1:{port}/callback")
        print("Opening your browser to sign in. If it doesn't open, visit:\n\n  " + url + "\n", file=sys.stderr)
        if open_browser:
            try:
                webbrowser.open(url)
            except webbrowser.Error:
                pass
        if not done.wait(LOGIN_TIMEOUT_SEC):
            raise SystemExit("qr: sign-in timed out after 5 minutes. Run qr login again, or qr login --api-key on a computer without a browser.")
        got["redirect_uri"] = f"http://127.0.0.1:{port}/callback"
        return got
    finally:
        server.shutdown()
        server.server_close()


def browser_login(root: str, open_browser: bool = True) -> Dict[str, Any]:
    meta = _metadata(root)
    if not meta["authorization_endpoint"]:
        raise SystemExit(f"qr: {root} doesn't offer browser sign-in. Use qr login --api-key.")
    cid = _client_id(root, meta)
    verifier = _random.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = _random.token_urlsafe(16)

    def url_for(redirect: str) -> str:
        q = {
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": redirect,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "scope": "sandboxes",
        }
        return meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(q)

    back = _wait_for_code(state, open_browser, url_for)
    if back.get("error"):
        raise SystemExit(f"qr: sign-in refused: {back.get('error_description') or back['error']}")
    if back.get("iss") is None and meta.get("iss_required"):
        raise SystemExit("qr: sign-in answered without saying who it came from; nothing was saved")
    if back.get("iss") and back["iss"].rstrip("/") != meta["issuer"].rstrip("/"):
        raise SystemExit("qr: sign-in answered by an unexpected server; nothing was saved")
    tokens = _credentials.post_form(
        meta["token_endpoint"],
        {"grant_type": "authorization_code", "code": back["code"], "redirect_uri": back["redirect_uri"], "client_id": cid, "code_verifier": verifier},
    )
    if not tokens.get("access_token"):
        if tokens.get("error") == "invalid_client":
            # The registration is gone (cleaned up on the server): forget it so the next try registers again.
            data = _credentials.load_all()
            data.get("clients", {}).pop(root, None)
            _credentials.save_all(data)
        raise SystemExit(f"qr: sign-in failed: {tokens.get('error_description') or tokens.get('error') or 'no token'}")
    profile = _credentials.tokens_profile(tokens, cid)
    _credentials.put(root, profile)
    return profile


def cmd_login(a: argparse.Namespace) -> int:
    root = _root(a)
    if a.with_key or a.key_stdin:
        key = read_value("Paste your API key (qr_live_…): ", from_stdin=a.key_stdin)
        try:
            Sandboxes(api_key=key, base_url=root).usage()
        except SandboxesError as err:
            raise SystemExit(f"qr: that key didn't work: {err.message}")
        _credentials.put(root, {"kind": "api_key", "api_key": key})
        print(f"Saved. qr uses this key for {root}.", file=sys.stderr)
    else:
        browser_login(root, open_browser=not a.no_browser)
        print(f"Signed in. qr now works with your organization at {root}.", file=sys.stderr)
    if os.environ.get("QR_API_KEY"):
        print("Note: QR_API_KEY is set in this shell and is used before the saved sign-in. Unset it to use the sign-in.", file=sys.stderr)
    return 0


def cmd_logout(a: argparse.Namespace) -> int:
    root = _root(a)
    p = _credentials.get(root)
    if not p:
        print(f"Not signed in to {root}.", file=sys.stderr)
        return 0
    if p.get("kind") == "oauth" and p.get("refresh_token"):
        # Ends the whole connection on the server: the refresh token and its key.
        _credentials.post_form(_metadata(root)["revocation_endpoint"], {"token": p["refresh_token"], "client_id": p.get("client_id") or ""})
    _credentials.remove(root)
    print(f"Signed out of {root}." + (" The pasted API key still works; delete it in the dashboard if you're done with it." if p.get("kind") == "api_key" else ""), file=sys.stderr)
    return 0


def cmd_whoami(a: argparse.Namespace) -> int:
    root = _root(a)
    qr = Sandboxes(api_key=a.api_key, base_url=root)
    source = {"argument": "--api-key", "env": "QR_API_KEY", "login": "qr login"}[qr.key_source]
    p = _credentials.get(root) or {}
    kind = "browser sign-in" if qr.key_source == "login" and p.get("kind") == "oauth" else "API key"
    u = qr.usage()
    out = {"baseUrl": root, "source": source, "kind": kind, "keyPrefix": qr.api_key[:14], "plan": u.get("plan"), "organization": u.get("organization")}
    org = u.get("organization")
    org_name = org.get("name") if isinstance(org, dict) else org
    lines = [f"API:    {root}", f"Key:    {qr.api_key[:14]}… ({kind}, from {source})"]
    if org_name:
        lines.append(f"Org:    {org_name}")
    if u.get("plan"):
        plan = u["plan"]
        lines.append(f"Plan:   {plan.get('name') if isinstance(plan, dict) else plan}")
    _print(a, out, "\n".join(lines))
    return 0


# -- secrets ----------------------------------------------------------------------


def _ago(iso: Optional[str]) -> str:
    if not iso:
        return "never"
    try:
        import datetime as dt

        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        s = (dt.datetime.now(dt.timezone.utc) - t).total_seconds()
    except ValueError:
        return iso
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{int(s // n)}{unit} ago"
    return "just now"


def _secret_text(s: Dict[str, Any], describe_limit) -> str:
    rules = "; ".join(f"{','.join(r['methods'])} {' '.join(r['paths'])}" for r in (s.get("rules") or [])) or "any call"
    b = s.get("budget") or {}
    budget = ", ".join(
        x
        for x in (
            f"{describe_limit(b.get('perRun'))} a run" if b.get("perRun") else "",
            f"{describe_limit(b.get('perMonth'))} a month" if b.get("perMonth") else "",
        )
        if x
    ) or "no budget"
    used = s.get("usedThisMonth")
    used_txt = f" (used {used['requests']} calls, ${used.get('usd') or 0:.2f} this month)" if used else ""
    failing = s.get("failing")
    flag = f"  FAILING since {_ago(failing.get('since'))} (status {failing.get('status')}): qr secrets roll {s['name']}" if failing else ""
    return (
        f"{s['name']}{flag}\n"
        f"  allowed hosts: {', '.join(s.get('hosts') or [])}\n"
        f"  calls: {rules}\n"
        f"  budget: {budget}{used_txt}\n"
        f"  rolled: {_ago(s.get('rolledAt'))}   last used: {_ago(s.get('lastUsedAt'))}"
    )


def _hosts(a: argparse.Namespace, name: str, required: bool) -> Optional[List[str]]:
    hosts: List[str] = []
    for h in a.allowed_host or []:
        hosts += [x.strip() for x in h.split(",") if x.strip()]
    if hosts:
        return hosts
    if name in KNOWN_HOSTS:
        return KNOWN_HOSTS[name]
    if required:
        raise SystemExit(
            f"qr: give --allowed-host for {name}, like --allowed-host api.example.com. "
            "The key is only added to calls to these hosts. Everything else is blocked."
        )
    return None


def _test_line(t: Dict[str, Any]) -> str:
    if not t.get("tested"):
        return "This key's service can't be checked automatically."
    svc = t.get("service") or "the service"
    if t.get("ok"):
        return f"{svc} accepted it."
    status = f" ({t['status']})" if t.get("status") else ""
    return f"{svc} refused it{status}: {t.get('message') or 'invalid key'}"


def cmd_secrets(qr: Sandboxes, a: argparse.Namespace, describe_limit) -> int:
    action = {"rotate": "roll", None: "list"}.get(a.action, a.action)
    if action in ("list", "ls"):
        rows = qr.secrets()
        _print(a, rows, "\n".join(_secret_text(s, describe_limit) for s in rows) or "no secrets yet (qr secrets set NAME)")
        return 0

    if action == "set":
        existing = next((s for s in qr.secrets() if s["name"] == a.name), None)
        if existing and not a.replace:
            if not _confirm(f"This will replace the existing key {a.name}. Continue?", False):
                raise SystemExit(f"qr: {a.name} already exists. To change its value use qr secrets roll {a.name} (it tests the new key first), or pass --replace.")
        hosts = _hosts(a, a.name, required=not existing)
        value = read_value(f"Value for {a.name} (hidden): ", a.stdin)
        out = qr.set_secret(a.name, value, hosts or existing["hosts"])
        _print(a, out, f"{a.name} saved. Allowed hosts: {', '.join(out.get('hosts') or [])}")
        return 0

    if action == "roll":
        if not any(s["name"] == a.name for s in qr.secrets()):
            raise SystemExit(f"qr: no secret named {a.name}. Add it with qr secrets set {a.name}.")
        value = read_value(f"New value for {a.name} (hidden): ", a.stdin)
        if not a.no_test:
            t = qr.test_secret(a.name, value)
            if t.get("tested") and not t.get("ok"):
                print(f"qr: {_test_line(t)}\nqr: kept the old value of {a.name}.", file=sys.stderr)
                return 1
            if t.get("tested"):
                print(f"qr: {_test_line(t)}", file=sys.stderr)
            elif not _confirm(f"{_test_line(t)} Swap it in anyway?", a.yes):
                print(f"qr: kept the old value of {a.name}. Pass --yes to swap in a key that can't be tested.", file=sys.stderr)
                return 1
        try:
            out = qr.roll_secret(a.name, value, hosts=_hosts(a, a.name, required=False) if a.allowed_host else None)
        except SandboxesError as err:
            if err.code in ("key_rejected", "key_check_failed"):
                print(f"qr: {err.message}\nqr: kept the old value of {a.name}.", file=sys.stderr)
                return 1
            raise
        _print(a, out, f"{a.name} rolled. Running sandboxes use the new value on their next call.")
        return 0

    if action == "test":
        value = read_value(f"Value to test for {a.name} (hidden, not saved): ", a.stdin) if a.value else None
        t = qr.test_secret(a.name, value)
        _print(a, t, _test_line(t))
        if not t.get("tested"):
            return 3
        return 0 if t.get("ok") else 1

    if action in ("delete", "rm"):
        if not _confirm(f"Delete {a.name}? Sandboxes using it lose access at once.", a.yes):
            raise SystemExit(f"qr: not deleted. Pass --yes to delete {a.name} without asking.")
        out = qr.delete_secret(a.name)
        _print(a, out, f"{a.name} deleted")
        return 0

    raise SystemExit(f"qr secrets: unknown action {action}")


def add_secrets_parser(sub, common: argparse.ArgumentParser, fn, limits_args) -> None:
    hosts_help = "a host the key may be sent to, like api.openai.com (repeatable, or comma separated). The key is only added to calls to these hosts. Everything else is blocked."
    sp = sub.add_parser(
        "secrets",
        aliases=["secret"],
        parents=[common],
        help="keys a sandbox can use without holding them: list, set, roll, test, delete, limits",
        description="Keys a sandbox can use without holding them. Values are read from a hidden prompt or stdin and never printed.",
    )
    sp.set_defaults(fn=fn, action=None)
    acts = sp.add_subparsers(dest="action")
    acts.add_parser("list", aliases=["ls"], parents=[common], help="your secrets with allowed hosts, rules, budgets and when each was rolled (never values)")
    st = acts.add_parser("set", parents=[common], help="add a secret; prompts for the value (or reads stdin)")
    st.add_argument("name")
    st.add_argument("--allowed-host", "--allowed-hosts", dest="allowed_host", action="append", metavar="HOST", help=hosts_help)
    st.add_argument("--stdin", action="store_true", help="read the value from stdin even in a terminal")
    st.add_argument("--replace", action="store_true", help="replace a secret that already exists without asking")
    rl = acts.add_parser("roll", aliases=["rotate"], parents=[common], help="replace a secret's value: prompts for (or reads from stdin) the new key, tests it, then swaps it in")
    rl.add_argument("name")
    rl.add_argument("--stdin", action="store_true", help="read the new value from stdin even in a terminal")
    rl.add_argument("--allowed-host", "--allowed-hosts", dest="allowed_host", action="append", metavar="HOST", help="change the allowed hosts too (default: keep them)")
    rl.add_argument("--yes", "-y", action="store_true", help="swap in a key whose service can't be tested without asking")
    rl.add_argument("--no-test", action="store_true", help=argparse.SUPPRESS)
    ts = acts.add_parser("test", parents=[common], help="check a saved key with its service (exit 0 accepted, 1 refused, 3 can't be tested)")
    ts.add_argument("name")
    ts.add_argument("--value", action="store_true", help="test a different value first, without saving it (prompts, or reads stdin)")
    ts.add_argument("--stdin", action="store_true", help="with --value: read it from stdin")
    dl = acts.add_parser("delete", aliases=["rm"], parents=[common], help="delete a secret; sandboxes using it lose access at once")
    dl.add_argument("name")
    dl.add_argument("--yes", "-y", action="store_true")
    lm = acts.add_parser("limits", parents=[common], help="which calls a secret may make and how much it may be used (same as qr secret-limits)")
    limits_args(lm)


# -- approvals --------------------------------------------------------------------


_ASK_MARK = "# qr-question "
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _visible(text: Any) -> str:
    """Text with its control characters written as escapes, such as \\x1b. Newlines and tabs stay."""
    return _CONTROL.sub(lambda m: m.group().encode("unicode_escape").decode("ascii"), str(text))


def _held_text(cmd: Any) -> str:
    """A held command, or question, as a person reads it."""
    return _visible(_held_body(cmd or ""))


def _held_body(cmd: str) -> str:
    """The command, or for a question (an agent's AskUser, or a flow's Ask a
    person step) what it asks, its choices and the draft to edit."""
    # A question is one line of JSON, then `true`. Any other text is shown as a command.
    line, _, rest = cmd[len(_ASK_MARK):].partition("\n")
    if not cmd.startswith(_ASK_MARK) or rest != "true":
        return f"$ {cmd}"
    try:
        j = json.loads(line)
    except ValueError:
        return f"$ {cmd}"
    if not isinstance(j, dict) or not isinstance(j.get("question"), str):
        return f"$ {cmd}"
    out = f"? {j.get('question', '')}"
    labels = [o.get("label") for o in j.get("options") or [] if isinstance(o, dict) and o.get("label")]
    if labels:
        out += "\n  Answers: " + ", ".join(labels)
    if j.get("reply") == "edit":
        draft = str(j.get("draft") or "")
        out += "\n  Draft to check:\n    " + (draft[:400] + ("…" if len(draft) > 400 else "")).replace("\n", "\n    ")
    return out + "\n  (answer it in the dashboard: qr approvals open)"


def _approval_line(e: Dict[str, Any]) -> str:
    who = (e.get("requestedBy") or {}).get("label") or "?"
    reason = (e.get("approval") or {}).get("reason") or ""
    return f"{e['id']:<24} {e['sandboxId']:<26} {_ago(e.get('createdAt')):<9} {_visible(who)}\n  {_visible(reason)}\n  {_held_text(e.get('cmd'))}"


def _open(url: str, no_browser: bool) -> None:
    print(url)
    if not no_browser:
        try:
            webbrowser.open(url)
        except webbrowser.Error:
            pass


def preview_text(p: Optional[Dict[str, Any]]) -> str:
    """A preview as lines to read: the verdict, why it is unclear, then the files."""
    if not p:
        return "The preview hasn't started yet."
    if p["status"] != "ready":
        return _visible(p.get("error") or "The preview is still running.")
    r = p["report"]
    lines = [f"{'UNCLEAR: ' if p['verdict'] == 'unclear' else ''}{_visible(p['headline'])}"]
    if p.get("outOfDate"):
        lines.append("  Something ran in the sandbox since. Preview it again before you decide.")
    lines += [f"  ? {_visible(x)}" for x in r["unclear"]] + [f"  ! {_visible(x)}" for x in r["notes"]]
    mark = {"created": "+", "modified": "~", "deleted": "-"}
    for i in r["files"]["items"][:40]:
        counts = f"  +{i['linesAdded']} -{i['linesRemoved']}" if "linesAdded" in i else f"  ({i['files']} files)" if i.get("files") else ""
        lines.append(f"  {mark[i['change']]} {_visible(i['path'])}{'/' if i['type'] == 'folder' else ''}{counts}")
    if len(r["files"]["items"]) > 40:
        lines.append("  ... more (--json has them)")
    return "\n".join(lines)


def cmd_approvals(qr: Sandboxes, a: argparse.Namespace) -> int:
    action = a.action or "list"
    if action in ("list", "ls"):
        rows = qr.approvals()
        _print(a, rows, "\n".join(_approval_line(e) for e in rows) or "Nothing is waiting.")
        return 0
    if action == "open":
        _open(qr.approval_url(), a.no_browser)
        return 0
    if action == "preview":
        p = qr.preview_execution(a.id)
        _print(a, p, preview_text(p))
        return 0 if p["status"] == "ready" else 1
    # approve / deny: a person decides in the dashboard. API keys (and so this
    # CLI's sign-in, which is a key) can't, so a key inside a sandbox can never
    # let its own command through.
    e = qr.request("GET", f"/executions/{urllib.parse.quote(a.id, safe='')}")
    if e.get("status") != "pending_approval":
        _print(a, e, f"{a.id} isn't waiting for approval (it's {e.get('status')}).")
        return 1
    print(f"{_held_text(e.get('cmd'))}\n  {_visible((e.get('approval') or {}).get('reason') or '')}", file=sys.stderr)
    print(f"Approving and denying happen in the dashboard, signed in as a person. Opening {a.id} there ({action}):", file=sys.stderr)
    _open(qr.approval_url(a.id), a.no_browser)
    if not a.wait:
        return 0
    print("Waiting for the decision…", file=sys.stderr)
    while True:
        time.sleep(2)
        e = qr.request("GET", f"/executions/{urllib.parse.quote(a.id, safe='')}")
        if e.get("status") != "pending_approval":
            break
    by = (e.get("approval") or {}).get("decidedBy") or "someone"
    if e.get("status") == "denied":
        _print(a, e, f"Denied by {by}.")
        return 1
    _print(a, e, f"Approved by {by}; the command is {e.get('status')}.")
    return 0


def add_approvals_parser(sub, common: argparse.ArgumentParser, fn) -> None:
    ap = sub.add_parser(
        "approvals",
        aliases=["approval"],
        parents=[common],
        help="commands a rule is holding for a person: list, preview, approve, deny, open",
        description="Commands a rule is holding until a person decides. Listing works with any key; approving and denying open the dashboard, because only a person signed in there can decide.",
    )
    ap.set_defaults(fn=fn, action=None)
    acts = ap.add_subparsers(dest="action")
    acts.add_parser("list", aliases=["ls"], parents=[common], help="what's waiting, newest first")
    for name, verb in (("approve", "approve"), ("deny", "deny")):
        x = acts.add_parser(name, parents=[common], help=f"open a held command in the dashboard to {verb} it")
        x.add_argument("id", help="the execution id (exe_…) from qr approvals list")
        x.add_argument("--wait", action="store_true", help="wait for the decision and exit 0 if approved, 1 if denied")
        x.add_argument("--no-browser", action="store_true", help="print the link without opening it")
    v = acts.add_parser("preview", parents=[common], help="try a held command on a copy of its sandbox and show what it would change (Pro)")
    v.add_argument("id", help="the execution id (exe_…) from qr approvals list")
    o = acts.add_parser("open", parents=[common], help="open the Approvals page")
    o.add_argument("--no-browser", action="store_true", help="print the link without opening it")


def add_account_parsers(sub, common: argparse.ArgumentParser) -> None:
    lg = sub.add_parser(
        "login",
        parents=[common],
        help="sign in with your browser (or save an API key) so you don't need QR_API_KEY",
        description="Signs in through your browser and saves the sign-in for this computer. It renews itself; qr logout ends it. "
        "On a computer without a browser, use --with-key to paste an API key from the dashboard.",
    )
    lg.add_argument("--with-key", action="store_true", help="paste an API key instead of signing in with a browser")
    lg.add_argument("--key-stdin", action="store_true", help="read the API key from stdin (for scripts)")
    lg.add_argument("--no-browser", action="store_true", help="print the sign-in link without opening a browser")
    lg.set_defaults(fn=None, account=cmd_login)
    lo = sub.add_parser("logout", parents=[common], help="forget the saved sign-in and end it on the server")
    lo.set_defaults(fn=None, account=cmd_logout)
    wh = sub.add_parser("whoami", parents=[common], help="which key qr is using, and for which organization")
    wh.set_defaults(fn=None, account=cmd_whoami)
