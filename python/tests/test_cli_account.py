"""qr login / logout / whoami, qr secrets (set, roll, test, delete) and qr
approvals, against a small stand-in for the API and its sign-in (standard
library only).

    pip install -e python pytest && pytest python/tests
"""

import base64
import hashlib
import io
import json
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from quietrobot_sandboxes import Sandboxes, _cli_account, _credentials
from quietrobot_sandboxes.cli import main

GOOD = "sk-good-1234567890"


class Fake:
    """The parts of the API these commands use. Keys starting sk-good pass a test."""

    def __init__(self) -> None:
        self.secrets = {
            "OPENAI_API_KEY": {"name": "OPENAI_API_KEY", "value": "sk-old", "hosts": ["api.openai.com"], "rules": None, "budget": None, "rolledAt": None, "failing": {"since": "2026-12-04T10:00:00Z", "status": 401}},
            "GITHUB_TOKEN": {"name": "GITHUB_TOKEN", "value": "ghp_x", "hosts": ["api.github.com"], "rules": None, "budget": None, "rolledAt": None, "failing": None},
        }
        self.executions = {
            "exe_1": {"id": "exe_1", "sandboxId": "sbx_1", "status": "pending_approval", "cmd": "git push", "requestedBy": {"label": "key ci"}, "approval": {"reason": "Pushes need a person"}, "createdAt": "2026-12-04T10:00:00Z"},
        }
        self.calls = []
        self.valid = {"qr_live_paste"}  # API keys the API accepts
        self.codes = {}
        self.refresh_tokens = {}
        self.revoked = []
        self.n = 0
        self.iss_promised = False  # metadata says every answer carries iss
        self.iss = "own"  # what the answer carries as iss: its own address, another, or None for none
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                u = urllib.parse.urlsplit(self.path)
                status, body, headers = fake.handle(method, u.path, dict(urllib.parse.parse_qsl(u.query)), raw, self.headers)
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._go("GET")

            def do_POST(self):
                self._go("POST")

            def do_PATCH(self):
                self._go("PATCH")

            def do_DELETE(self):
                self._go("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()

    def public(self, s):
        return {k: v for k, v in s.items() if k != "value"}

    def test(self, value):
        if value.startswith("sk-good"):
            return {"tested": True, "ok": True, "status": 200, "service": "OpenAI", "message": "Key works"}
        return {"tested": True, "ok": False, "status": 401, "service": "OpenAI", "message": "Incorrect API key"}

    def handle(self, method, path, q, raw, headers):
        self.calls.append((method, path))
        u = self.url
        if path == "/.well-known/oauth-authorization-server":
            return 200, {"issuer": u, "authorization_endpoint": u + "/authorize", "token_endpoint": u + "/oauth/token", "registration_endpoint": u + "/oauth/register", "revocation_endpoint": u + "/oauth/revoke", **({"authorization_response_iss_parameter_supported": True} if self.iss_promised else {})}, None
        if path == "/oauth/register":
            body = json.loads(raw)
            assert body["redirect_uris"] == ["http://127.0.0.1/callback"] and body["token_endpoint_auth_method"] == "none"
            return 201, {"client_id": "mcpc_1"}, None
        if path == "/authorize":
            # Stands in for the person approving on the consent page.
            code = f"code{len(self.codes)}"
            self.codes[code] = q
            loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"], **({"iss": u if self.iss == "own" else self.iss} if self.iss else {})})
            return 302, None, {"Location": loc}
        if path == "/oauth/token":
            f = dict(urllib.parse.parse_qsl(raw.decode()))
            if f["grant_type"] == "authorization_code":
                req = self.codes.pop(f["code"])
                challenge = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                assert challenge == req["code_challenge"] and f["redirect_uri"] == req["redirect_uri"] and f["client_id"] == "mcpc_1"
            elif f["refresh_token"] not in self.refresh_tokens:
                return 400, {"error": "invalid_grant"}, None
            else:
                del self.refresh_tokens[f["refresh_token"]]
            self.n += 1
            access, rt = f"qr_live_oauth{self.n}", f"qr_rt_{self.n}"
            self.valid.add(access)
            self.refresh_tokens[rt] = access
            return 200, {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "refresh_token": rt}, None
        if path == "/oauth/revoke":
            self.revoked.append(dict(urllib.parse.parse_qsl(raw.decode()))["token"])
            return 200, None, None

        key = (headers.get("Authorization") or "").replace("Bearer ", "")
        if key not in self.valid:
            return 401, {"error": {"code": "unauthorized", "message": "Invalid, revoked or expired API key"}}, None
        p = path.removeprefix("/api/v1")
        body = json.loads(raw) if raw else {}
        if p == "/usage":
            return 200, {"plan": "payg", "organization": {"name": "Acme"}}, None
        if p == "/secrets" and method == "GET":
            return 200, {"secrets": [self.public(s) for s in self.secrets.values()]}, None
        if p == "/secrets" and method == "POST":
            s = self.secrets.get(body["name"], {"rules": None, "budget": None, "rolledAt": None, "failing": None})
            s.update(name=body["name"], value=body["value"], hosts=body["hosts"])
            self.secrets[body["name"]] = s
            return 201, self.public(s), None
        if p == "/approvals":
            return 200, {"approvals": [e for e in self.executions.values() if e["status"] == "pending_approval"]}, None
        if p.startswith("/executions/"):
            e = self.executions.get(p.split("/")[2])
            return (200, e, None) if e else (404, {"error": {"code": "not_found", "message": "No execution"}}, None)
        parts = p.split("/")
        if len(parts) >= 3 and parts[1] == "secrets":
            s = self.secrets.get(urllib.parse.unquote(parts[2]))
            if not s:
                return 404, {"error": {"code": "not_found", "message": "No secret with that name"}}, None
            if len(parts) == 4 and parts[3] == "test":
                if s["hosts"] == ["api.github.com"]:
                    return 200, {"tested": False}, None
                return 200, self.test(body.get("value") or s["value"]), None
            if method == "PATCH":
                if "value" in body:
                    if s["hosts"] != ["api.github.com"] and not self.test(body["value"])["ok"]:
                        return 400, {"error": {"code": "key_rejected", "message": "OpenAI refused the new key (401)"}}, None
                    s.update(value=body["value"], rolledAt="2026-12-04T18:00:00Z", failing=None)
                if "hosts" in body:
                    s["hosts"] = body["hosts"]
                return 200, self.public(s), None
            if method == "DELETE":
                del self.secrets[s["name"]]
                return 200, self.public(s), None
        return 404, {"error": {"code": "not_found", "message": p}}, None


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("QR_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("QR_API_KEY", raising=False)
    f = Fake()
    monkeypatch.setenv("QR_BASE_URL", f.url)
    f.valid.add("qr_test")
    yield f
    f.stop()


def stdin(monkeypatch, text, tty=False):
    s = io.StringIO(text)
    s.isatty = lambda: tty  # type: ignore[method-assign]
    monkeypatch.setattr("sys.stdin", s)


def browser_that_approves(monkeypatch):
    opened = []

    def open_(url):
        opened.append(url)
        # The consent page redirects back to qr's listener; urllib follows it.
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=10).read(), daemon=True).start()
        return True

    monkeypatch.setattr("webbrowser.open", open_)
    return opened


# -- login ----------------------------------------------------------------------------


def test_browser_login_saves_a_refreshing_sign_in(api, monkeypatch, capsys):
    opened = browser_that_approves(monkeypatch)
    assert main(["login"]) == 0
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(opened[0]).query))
    assert q["code_challenge_method"] == "S256" and q["scope"] == "sandboxes" and q["redirect_uri"].startswith("http://127.0.0.1:")
    prof = _credentials.get(api.url)
    assert prof["kind"] == "oauth" and prof["access_token"] == "qr_live_oauth1" and prof["refresh_token"] == "qr_rt_1"
    # Readable only by the person who signed in.
    import os
    import stat

    assert stat.S_IMODE(os.stat(_credentials.path()).st_mode) == 0o600
    # Commands use it with no QR_API_KEY.
    assert main(["whoami"]) == 0
    out = capsys.readouterr().out
    assert "browser sign-in" in out and "Acme" in out and "qr login" in out
    # Close to the end of its hour it is refreshed (and the refresh token replaced) before use.
    prof["expires_at"] = int(time.time()) + 10
    _credentials.put(api.url, prof)
    qr = Sandboxes()
    assert qr.api_key == "qr_live_oauth2" and _credentials.get(api.url)["refresh_token"] == "qr_rt_2"
    # A second sign-in reuses this computer's registration.
    assert main(["login"]) == 0
    assert api.calls.count(("POST", "/oauth/register")) == 1


def test_login_is_refused_when_a_promised_issuer_is_missing_or_wrong(api, monkeypatch):
    import pytest

    from quietrobot_sandboxes import _cli_account

    assert _cli_account._metadata(api.url)["iss_required"] == ""
    api.iss_promised = True
    assert _cli_account._metadata(api.url)["iss_required"] == "1"
    # The server promised an issuer and the answer has none: nothing is saved.
    api.iss = None
    browser_that_approves(monkeypatch)
    with pytest.raises(SystemExit, match="who it came from"):
        main(["login"])
    assert _credentials.get(api.url) is None
    # An answer that names another server is refused too.
    api.iss = "https://evil.test"
    with pytest.raises(SystemExit, match="unexpected server"):
        main(["login"])
    assert _credentials.get(api.url) is None


def test_a_401_refreshes_once_and_retries(api, monkeypatch):
    browser_that_approves(monkeypatch)
    main(["login"])
    qr = Sandboxes()
    api.valid.discard(qr.api_key)  # revoked early on the server
    assert qr.secrets()[0]["name"] == "OPENAI_API_KEY"
    assert qr.api_key == "qr_live_oauth2"


def test_logout_revokes_and_forgets(api, monkeypatch):
    browser_that_approves(monkeypatch)
    main(["login"])
    assert main(["logout"]) == 0
    assert api.revoked == ["qr_rt_1"] and _credentials.get(api.url) is None
    with pytest.raises(ValueError, match="qr login"):
        Sandboxes()


def test_login_with_a_pasted_key(api, monkeypatch):
    stdin(monkeypatch, "qr_live_paste\n")
    assert main(["login", "--with-key"]) == 0
    assert _credentials.get(api.url) == {"kind": "api_key", "api_key": "qr_live_paste"}
    assert Sandboxes().api_key == "qr_live_paste"
    stdin(monkeypatch, "qr_live_wrong\n")
    with pytest.raises(SystemExit, match="didn't work"):
        main(["login", "--with-key"])
    assert _credentials.get(api.url)["api_key"] == "qr_live_paste"


def test_qr_api_key_wins_over_the_saved_sign_in(api, monkeypatch):
    stdin(monkeypatch, "qr_live_paste\n")
    main(["login", "--with-key"])
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    qr = Sandboxes()
    assert qr.api_key == "qr_test" and qr.key_source == "env"


# -- secrets -------------------------------------------------------------------------


@pytest.fixture
def keyed(api, monkeypatch):
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    return api


def test_secrets_list_shows_hosts_and_failing_never_values(keyed, capsys):
    assert main(["secrets"]) == 0
    out = capsys.readouterr().out
    assert "allowed hosts: api.openai.com" in out and "FAILING" in out and "qr secrets roll OPENAI_API_KEY" in out
    assert "sk-old" not in out and "ghp_x" not in out
    assert main(["secrets", "list", "--json"]) == 0
    assert "value" not in json.loads(capsys.readouterr().out)[0]


def test_roll_tests_then_swaps(keyed, monkeypatch, capsys):
    stdin(monkeypatch, GOOD + "\n")
    assert main(["secrets", "roll", "OPENAI_API_KEY"]) == 0
    assert keyed.secrets["OPENAI_API_KEY"]["value"] == GOOD and keyed.secrets["OPENAI_API_KEY"]["failing"] is None
    assert keyed.secrets["OPENAI_API_KEY"]["hosts"] == ["api.openai.com"]
    assert ("POST", "/api/v1/secrets/OPENAI_API_KEY/test") in keyed.calls and ("PATCH", "/api/v1/secrets/OPENAI_API_KEY") in keyed.calls
    captured = capsys.readouterr()
    assert "rolled" in captured.out and GOOD not in captured.out + captured.err


def test_roll_keeps_the_old_value_when_the_new_one_is_refused(keyed, monkeypatch, capsys):
    stdin(monkeypatch, "sk-typo\n")
    assert main(["secrets", "roll", "OPENAI_API_KEY"]) == 1
    assert keyed.secrets["OPENAI_API_KEY"]["value"] == "sk-old"
    assert ("PATCH", "/api/v1/secrets/OPENAI_API_KEY") not in keyed.calls
    assert "kept the old value" in capsys.readouterr().err


def test_roll_of_a_key_that_cant_be_tested_needs_yes_without_a_terminal(keyed, monkeypatch):
    stdin(monkeypatch, "ghp_new\n")
    assert main(["secrets", "roll", "GITHUB_TOKEN"]) == 1
    assert keyed.secrets["GITHUB_TOKEN"]["value"] == "ghp_x"
    stdin(monkeypatch, "ghp_new\n")
    assert main(["secrets", "rotate", "GITHUB_TOKEN", "--yes"]) == 0
    assert keyed.secrets["GITHUB_TOKEN"]["value"] == "ghp_new"


def test_roll_of_an_unknown_secret(keyed, monkeypatch):
    stdin(monkeypatch, GOOD)
    with pytest.raises(SystemExit, match="qr secrets set NOPE"):
        main(["secrets", "roll", "NOPE"])


def test_test_exit_codes(keyed, monkeypatch, capsys):
    assert main(["secrets", "test", "OPENAI_API_KEY"]) == 1
    assert "refused" in capsys.readouterr().out
    assert main(["secrets", "test", "GITHUB_TOKEN"]) == 3
    stdin(monkeypatch, GOOD)
    assert main(["secrets", "test", "OPENAI_API_KEY", "--value"]) == 0
    assert keyed.secrets["OPENAI_API_KEY"]["value"] == "sk-old"  # a candidate is never saved


def test_set_fills_known_hosts_and_wont_silently_replace(keyed, monkeypatch, capsys):
    stdin(monkeypatch, "sk-ant-x\n")
    assert main(["secrets", "set", "ANTHROPIC_API_KEY"]) == 0
    assert keyed.secrets["ANTHROPIC_API_KEY"]["hosts"] == ["api.anthropic.com"]
    stdin(monkeypatch, "v\n")
    with pytest.raises(SystemExit, match="--allowed-host"):
        main(["secrets", "set", "STRIPE_KEY"])
    stdin(monkeypatch, "v\n")
    assert main(["secrets", "set", "STRIPE_KEY", "--allowed-hosts", "api.stripe.com,files.stripe.com"]) == 0
    assert keyed.secrets["STRIPE_KEY"]["hosts"] == ["api.stripe.com", "files.stripe.com"]
    stdin(monkeypatch, "sk-other\n")
    with pytest.raises(SystemExit, match="already exists"):
        main(["secrets", "set", "OPENAI_API_KEY"])
    assert keyed.secrets["OPENAI_API_KEY"]["value"] == "sk-old"
    stdin(monkeypatch, "sk-other\n")
    assert main(["secrets", "set", "OPENAI_API_KEY", "--replace"]) == 0
    assert keyed.secrets["OPENAI_API_KEY"]["hosts"] == ["api.openai.com"]


def test_delete_asks_first(keyed, monkeypatch):
    stdin(monkeypatch, "")
    with pytest.raises(SystemExit, match="--yes"):
        main(["secrets", "rm", "GITHUB_TOKEN"])
    assert main(["secrets", "delete", "GITHUB_TOKEN", "--yes"]) == 0
    assert "GITHUB_TOKEN" not in keyed.secrets


# -- approvals ------------------------------------------------------------------------


def test_approvals_list_and_approve_opens_the_dashboard(keyed, monkeypatch, capsys):
    assert main(["approvals"]) == 0
    out = capsys.readouterr().out
    assert "exe_1" in out and "git push" in out and "Pushes need a person" in out
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u: opened.append(u))
    monkeypatch.setenv("QR_DASHBOARD_URL", "https://www.example.com/app")
    assert main(["approvals", "approve", "exe_1"]) == 0
    assert opened == ["https://www.example.com/app/dashboard/approvals#exe_1"]
    # --wait follows the decision made in the dashboard.
    monkeypatch.setattr(time, "sleep", lambda s: keyed.executions["exe_1"].update(status="denied", approval={"decidedBy": "dana@acme.com"}))
    assert main(["approvals", "deny", "exe_1", "--wait", "--no-browser"]) == 1
    assert "Denied by dana@acme.com" in capsys.readouterr().out
    assert main(["approvals", "approve", "exe_1", "--no-browser"]) == 1  # no longer waiting


def test_dashboard_address_follows_the_api_address():
    assert Sandboxes(api_key="k", base_url="https://api.quietrobot.ai").approval_url("exe_9") == "https://www.quietrobot.ai/app/dashboard/approvals#exe_9"


def test_known_hosts_match_the_dashboard_prefill():
    assert _cli_account.KNOWN_HOSTS["ANTHROPIC_API_KEY"] == ["api.anthropic.com"]


def test_a_held_question_reads_as_a_question():
    ask = _cli_account._ASK_MARK + json.dumps({"question": "Which plan?", "options": [{"label": "Cheap"}, {"label": "Fast"}], "reply": "answer", "step": "pick"}) + "\ntrue"
    text = _cli_account._held_text(ask)
    assert text.startswith("? Which plan?")
    assert "Answers: Cheap, Fast" in text
    edit = _cli_account._ASK_MARK + json.dumps({"question": "Check the email", "options": [], "reply": "edit", "draft": "Hi Sam,\nThanks."}) + "\ntrue"
    text = _cli_account._held_text(edit)
    assert "Draft to check:" in text and "    Thanks." in text
    assert _cli_account._held_text("git push") == "$ git push"
    mark = _cli_account._ASK_MARK
    for cmd in (mark + "{not json", mark + "{not json\ntrue", mark + "[]\ntrue", mark + '{"question": 1}\ntrue', ask + "\ngit push", ask + "; git push", ask.replace("\ntrue", "\ngit push"), " " + ask):
        assert _cli_account._held_text(cmd) == f"$ {cmd}"


def test_control_characters_in_a_held_command_are_shown_as_escapes():
    raw = "a\r\x1b[2K\x00\x7f\x9b\u202e\u2066b\tc\nd é"
    shown = "a\\r\\x1b[2K\\x00\\x7f\\x9b\\u202e\\u2066b\tc\nd é"
    assert _cli_account._held_text(raw) == f"$ {shown}"
    ask = {"question": raw, "options": [{"label": raw}], "reply": "edit", "draft": raw}
    text = _cli_account._held_text(_cli_account._ASK_MARK + json.dumps(ask) + "\ntrue")
    assert text.startswith(f"? {shown}\n  Answers: {shown}\n") and not _cli_account._CONTROL.search(text)
    assert text.count("\\x1b") == 3
    line = _cli_account._approval_line({"id": "exe_1", "sandboxId": "sbx_1", "cmd": raw, "requestedBy": {"label": raw}, "approval": {"reason": raw}})
    assert line.count(shown) == 3 and not _cli_account._CONTROL.search(line)


def test_approve_shows_control_characters_as_escapes(keyed, capsys):
    keyed.executions["exe_1"].update(cmd="a\x1b[2Kb", approval={"reason": "c\rd"})
    assert main(["approvals", "approve", "exe_1", "--no-browser"]) == 0
    err = capsys.readouterr().err
    assert "$ a\\x1b[2Kb\n  c\\rd\n" in err


def test_metadata_naming_another_server_is_refused(monkeypatch):
    import pytest

    from quietrobot_sandboxes import _cli_account

    good = {"issuer": "https://api.example.test", "authorization_endpoint": "https://www.example.test/app/oauth/authorize",
            "token_endpoint": "https://api.example.test/oauth/token", "registration_endpoint": "https://api.example.test/oauth/register",
            "revocation_endpoint": "https://api.example.test/oauth/revoke"}
    monkeypatch.setattr(_cli_account, "_get_json", lambda url: dict(good))
    assert _cli_account._metadata("https://api.example.test")["token_endpoint"] == good["token_endpoint"]  # the sign-in page may live on another host
    for bad in ({"token_endpoint": "https://evil.test/token"}, {"registration_endpoint": "https://evil.test/r"}, {"revocation_endpoint": "https://evil.test/x"},
                {"issuer": "https://evil.test"}, {"authorization_endpoint": "http://www.example.test/authorize"}):
        monkeypatch.setattr(_cli_account, "_get_json", lambda url, b=bad: {**good, **b})
        with pytest.raises(SystemExit):
            _cli_account._metadata("https://api.example.test")
