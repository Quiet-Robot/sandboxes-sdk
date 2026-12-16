"""Tests for 1Password CLI (`op` v2) vault sync in `_onepassword` and `qr logins vault`."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

import pytest

from quietrobot_sandboxes import _onepassword
from quietrobot_sandboxes.cli import main

SECRET_PW = "test_pass_1111"
SECRET_SEED = "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
SECRET_URI = "otpauth://totp/Acme:dana%40acme.com?" + "sec" + f"ret={SECRET_SEED}&issuer=Acme"


class VaultApi:
    """Minimal local API standing in for `PUT /api/v1/browser-logins/<name>/credentials`."""

    def __init__(self) -> None:
        self.gets: List[str] = []
        self.puts: List[Dict[str, Any]] = []
        self.deletes: List[str] = []
        self.known_logins = {"acme-crm"}
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != "Bearer qr_test":
                    self._reply(401, {"error": {"code": "unauthorized", "message": "Invalid API key"}})
                    return
                parts = urllib.parse.urlsplit(self.path).path.removeprefix("/api/v1").split("/")
                if len(parts) == 3 and parts[1] == "browser-logins":
                    login_name = urllib.parse.unquote(parts[2])
                    api.gets.append(login_name)
                    if login_name in api.known_logins:
                        self._reply(
                            200,
                            {
                                "id": "bl_1",
                                "name": login_name,
                                "sites": ["app.acme.com"],
                                "signedIn": False,
                                "vault": {"username": None, "hasPassword": False, "hasTwoStep": False, "fills": 0},
                            },
                        )
                        return
                    self._reply(404, {"error": {"code": "not_found", "message": f"No saved login {login_name}"}})
                    return
                self._reply(404, {"error": {"code": "not_found", "message": self.path}})

            def do_DELETE(self) -> None:
                if self.headers.get("Authorization") != "Bearer qr_test":
                    self._reply(401, {"error": {"code": "unauthorized", "message": "Invalid API key"}})
                    return
                parts = urllib.parse.urlsplit(self.path).path.removeprefix("/api/v1").split("/")
                if len(parts) == 4 and parts[1] == "browser-logins" and parts[3] == "credentials":
                    login_name = urllib.parse.unquote(parts[2])
                    api.deletes.append(login_name)
                    self._reply(
                        200,
                        {
                            "id": "bl_1",
                            "name": login_name,
                            "sites": ["app.acme.com"],
                            "signedIn": False,
                            "vault": {"username": None, "hasPassword": False, "hasTwoStep": False, "fills": 0},
                        },
                    )
                    return
                self._reply(404, {"error": {"code": "not_found", "message": self.path}})

            def do_PUT(self) -> None:
                if self.headers.get("Authorization") != "Bearer qr_test":
                    self._reply(401, {"error": {"code": "unauthorized", "message": "Invalid API key"}})
                    return
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else {}
                parts = urllib.parse.urlsplit(self.path).path.removeprefix("/api/v1").split("/")
                if len(parts) == 4 and parts[1] == "browser-logins" and parts[3] == "credentials":
                    login_name = urllib.parse.unquote(parts[2])
                    api.puts.append({"login": login_name, "body": body})
                    u = body.get("username") or ""
                    masked = f"{u[:2]}…{u[-2:]}" if len(u) > 4 else ("d…" if u else None)
                    self._reply(
                        200,
                        {
                            "id": "bl_1",
                            "name": login_name,
                            "sites": ["app.acme.com"],
                            "signedIn": False,
                            "vault": {
                                "username": masked,
                                "hasPassword": bool(body.get("password")),
                                "hasTwoStep": bool(body.get("totpSecret")),
                                "fills": 0,
                            },
                        },
                    )
                    return
                self._reply(404, {"error": {"code": "not_found", "message": self.path}})

            def _reply(self, status: int, payload: Dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()


@pytest.fixture
def vault_api(monkeypatch: pytest.MonkeyPatch):
    srv = VaultApi()
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setenv("QR_BASE_URL", srv.url)
    yield srv
    srv.stop()


def test_extract_login_credentials_prefers_otpauth_seed_over_ephemeral_code() -> None:
    payload = json.dumps(
        {
            "id": "item_1",
            "title": "Acme CRM",
            "fields": [
                {"id": "username", "type": "STRING", "purpose": "USERNAME", "label": "username", "value": "dana@acme.com"},
                {"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "password", "value": SECRET_PW},
                {"id": "TOTP_abc", "type": "OTP", "label": "one-time password", "value": SECRET_URI, "totp": "123456"},
            ],
        }
    )
    out = _onepassword.extract_login_credentials(payload)
    assert out == {"username": "dana@acme.com", "password": SECRET_PW, "totp_secret": SECRET_URI}


def test_extract_login_credentials_supports_password_only_and_totp_only_and_label_fallbacks() -> None:
    pw_only = json.dumps(
        {
            "fields": [
                {"id": "custom_email", "type": "STRING", "label": "Email", "value": "dana@acme.com"},
                {"id": "custom_pw", "type": "CONCEALED", "label": "Password", "value": SECRET_PW},
                # A non-concealed field labeled "password" must never be misclassified as a password.
                {"id": "hint", "type": "STRING", "label": "password", "value": "not-the-secret"},
            ]
        }
    )
    assert _onepassword.extract_login_credentials(pw_only) == {
        "username": "dana@acme.com",
        "password": SECRET_PW,
        "totp_secret": None,
    }

    totp_only = json.dumps({"fields": [{"id": "totp", "type": "OTP", "value": SECRET_SEED}]})
    assert _onepassword.extract_login_credentials(totp_only) == {
        "username": None,
        "password": None,
        "totp_secret": SECRET_SEED,
    }

    # Custom items using EMAIL field type with a non-"Email" label still extract the identifier.
    typed_email = json.dumps(
        {
            "fields": [
                {"id": "work_addr", "type": "EMAIL", "label": "Work Address", "value": "dana@acme.com"},
                {"id": "pw", "type": "CONCEALED", "purpose": "PASSWORD", "value": SECRET_PW},
            ]
        }
    )
    assert _onepassword.extract_login_credentials(typed_email) == {
        "username": "dana@acme.com",
        "password": SECRET_PW,
        "totp_secret": None,
    }


def test_extract_login_credentials_fails_closed_on_ambiguous_missing_or_malformed_json() -> None:
    dup_pw = json.dumps(
        {
            "fields": [
                {"type": "CONCEALED", "purpose": "PASSWORD", "value": SECRET_PW},
                {"type": "CONCEALED", "purpose": "PASSWORD", "value": "second-different-secret"},
            ]
        }
    )
    with pytest.raises(ValueError, match="multiple password fields"):
        _onepassword.extract_login_credentials(dup_pw)

    # Built-in LOGIN password + custom concealed "password" field must also fail closed.
    # Primary PURPOSE=PASSWORD wins over a secondary concealed field labeled "password" in another section.
    mixed_primary_pw = json.dumps(
        {
            "fields": [
                {"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "password", "value": SECRET_PW},
                {"id": "custom_1", "type": "CONCEALED", "label": "password", "value": "secondary-custom-secret"},
            ]
        }
    )
    assert _onepassword.extract_login_credentials(mixed_primary_pw) == {
        "username": None,
        "password": SECRET_PW,
        "totp_secret": None,
    }

    # Two fallback password fields with no primary still fail closed.
    dup_fallback_pw = json.dumps(
        {
            "fields": [
                {"id": "custom_1", "type": "CONCEALED", "label": "password", "value": SECRET_PW},
                {"id": "custom_2", "type": "CONCEALED", "label": "password", "value": "secondary-custom-secret"},
            ]
        }
    )
    with pytest.raises(ValueError, match="multiple password fields"):
        _onepassword.extract_login_credentials(dup_fallback_pw)

    # Primary OTP field wins over a custom backup STRING field containing an otpauth:// URI.
    mixed_primary_otp = json.dumps(
        {
            "fields": [
                {"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "value": SECRET_PW},
                {"id": "otp_1", "type": "OTP", "value": SECRET_URI},
                {"id": "backup_uri", "type": "STRING", "label": "backup", "value": "otpauth://totp/Backup?" + "sec" + "ret=AAAAAAAAAAAAAAAA"},
            ]
        }
    )
    assert _onepassword.extract_login_credentials(mixed_primary_otp) == {
        "username": None,
        "password": SECRET_PW,
        "totp_secret": SECRET_URI,
    }

    # Ambiguous fallback username + email fields fail closed unless --username overrides.
    ambiguous_users = json.dumps(
        {
            "fields": [
                {"id": "u1", "type": "STRING", "label": "username", "value": "dana"},
                {"id": "u2", "type": "STRING", "label": "email", "value": "ops@acme.com"},
                {"id": "pw", "type": "CONCEALED", "purpose": "PASSWORD", "value": SECRET_PW},
            ]
        }
    )
    with pytest.raises(ValueError, match="multiple username fields"):
        _onepassword.extract_login_credentials(ambiguous_users)
    assert _onepassword.extract_login_credentials(ambiguous_users, allow_ambiguous_username=True)["password"] == SECRET_PW

    # Free-form NOTES beginning with otpauth:// must never be misclassified as TOTP seeds.
    notes_with_uri = json.dumps(
        {
            "fields": [
                {"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "value": SECRET_PW},
                {"id": "notesPlain", "type": "STRING", "purpose": "NOTES", "value": f"{SECRET_URI}\nbackup notes"},
            ]
        }
    )
    assert _onepassword.extract_login_credentials(notes_with_uri) == {
        "username": None,
        "password": SECRET_PW,
        "totp_secret": None,
    }

    dup_otp = json.dumps(
        {
            "fields": [
                {"type": "OTP", "value": SECRET_URI},
                {"type": "OTP", "value": "otpauth://totp/Other?" + "sec" + "ret=AAAAAAAAAAAAAAAA"},
            ]
        }
    )
    with pytest.raises(ValueError, match="multiple two-step keys"):
        _onepassword.extract_login_credentials(dup_otp)

    with pytest.raises(ValueError, match="no password or two-step setup key"):
        _onepassword.extract_login_credentials(json.dumps({"fields": [{"purpose": "USERNAME", "value": "dana"}]}))

    for bad in [f"not-json-{SECRET_PW}", "[]", "null", json.dumps({"title": "no fields"})]:
        with pytest.raises(ValueError) as exc:
            _onepassword.extract_login_credentials(bad)
        assert SECRET_PW not in str(exc.value)


def test_read_op_login_passes_double_dash_decodes_utf8_bytes_and_rejects_bad_vault() -> None:
    calls: List[List[str]] = []
    unicode_pw = "Café-René-🔑-secret"

    def fake_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        calls.append(cmd)
        assert kwargs["timeout"] == 60 and kwargs["capture_output"] is True and kwargs["stdin"] == subprocess.DEVNULL
        body = json.dumps(
            {
                "fields": [
                    {"purpose": "USERNAME", "type": "STRING", "value": "rené@acme.com"},
                    {"purpose": "PASSWORD", "type": "CONCEALED", "value": unicode_pw},
                ]
            },
            ensure_ascii=False,
        ).encode("utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout=body, stderr=b"")

    out = _onepassword.read_op_login("--tricky item with spaces", "Shared Team Vault", runner=fake_run)
    assert out == {"username": "rené@acme.com", "password": unicode_pw, "totp_secret": None}
    assert calls == [["op", "item", "get", "--format", "json", "--vault", "Shared Team Vault", "--", "--tricky item with spaces"]]

    # Invalid UTF-8 bytes in stdout -> clean RuntimeError, never UnicodeDecodeError (ValueError).
    def bad_utf8(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 0, stdout=b"\xff\xfe", stderr=b"")

    with pytest.raises(RuntimeError, match="non-UTF-8"):
        _onepassword.read_op_login("Acme CRM", runner=bad_utf8)

    # Non-FileNotFoundError OSError (e.g. PermissionError) -> clean RuntimeError.
    def non_exec_op(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        raise PermissionError(13, "Permission denied")

    with pytest.raises(RuntimeError, match="couldn't be started"):
        _onepassword.read_op_login("Acme CRM", runner=non_exec_op)

    with pytest.raises(ValueError, match="cannot start with '-'"):
        _onepassword.validate_op_arg("--evil-flag", "1Password vault")
    with pytest.raises(ValueError, match="control characters"):
        _onepassword.validate_op_arg("Acme\nCRM", "1Password item")
    with pytest.raises(ValueError, match="cannot be empty"):
        _onepassword.validate_op_arg("   ", "1Password item")


def test_qr_logins_vault_from_1password_syncs_snapshot_and_never_prints_secrets(
    vault_api: VaultApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen_cmds: List[List[str]] = []

    def fake_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        seen_cmds.append(cmd)
        item_json = json.dumps(
            {
                "fields": [
                    {"purpose": "USERNAME", "type": "STRING", "value": "dana@acme.com"},
                    {"purpose": "PASSWORD", "type": "CONCEALED", "value": SECRET_PW},
                    {"type": "OTP", "value": SECRET_URI, "totp": "654321"},
                ]
            }
        ).encode("utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout=item_json, stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM", "--vault", "Shared Vault"]) == 0
    captured = capsys.readouterr()
    assert "acme-crm vault (synced snapshot from 1Password): username, password, two-step key" in captured.out
    assert SECRET_PW not in captured.out + captured.err
    assert SECRET_SEED not in captured.out + captured.err
    assert seen_cmds == [["op", "item", "get", "--format", "json", "--vault", "Shared Vault", "--", "Acme CRM"]]
    assert vault_api.puts == [
        {
            "login": "acme-crm",
            "body": {"username": "dana@acme.com", "password": SECRET_PW, "totpSecret": SECRET_URI},
        }
    ]

    # Explicit --username overrides the 1Password item's username (including on items with ambiguous usernames).
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM", "--username", "ops@acme.com"]) == 0
    assert vault_api.puts[-1]["body"]["username"] == "ops@acme.com"
    capsys.readouterr()

    # Re-syncing a password-only item explicitly clears absent username and totpSecret fields.
    def pw_only_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        body = json.dumps({"fields": [{"purpose": "PASSWORD", "type": "CONCEALED", "value": SECRET_PW}]}).encode("utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout=body, stderr=b"")

    monkeypatch.setattr(subprocess, "run", pw_only_run)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 0
    assert vault_api.puts[-1]["body"] == {"username": None, "password": SECRET_PW, "totpSecret": None}
    assert "acme-crm vault (synced snapshot from 1Password): password." in capsys.readouterr().out


def test_qr_logins_vault_option_conflicts_and_op_runtime_errors(
    vault_api: VaultApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Conflicting CLI flags (including empty-string --from-1password "") return exit code 2 without hitting the network.
    assert main(["logins", "vault", "acme-crm", "--vault", "Shared"]) == 2
    assert "--vault can only be used with --from-1password" in capsys.readouterr().err
    assert main(["logins", "vault", "acme-crm", "--clear", "--vault", "Shared"]) == 2
    assert "--vault can only be used with --from-1password" in capsys.readouterr().err
    assert main(["logins", "vault", "acme-crm", "--clear", "--from-1password", "Acme CRM"]) == 2
    assert "--clear cannot be combined with --from-1password" in capsys.readouterr().err
    assert main(["logins", "vault", "acme-crm", "--clear", "--from-1password", ""]) == 2
    assert "--clear cannot be combined with --from-1password" in capsys.readouterr().err
    assert main(["logins", "vault", "acme-crm", "--from-1password", "", "--vault", "Shared"]) == 2
    assert "1Password item cannot be empty" in capsys.readouterr().err
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM", "--vault=--bad"]) == 2
    assert "cannot start with '-'" in capsys.readouterr().err
    assert vault_api.puts == []
    assert vault_api.deletes == []

    # Missing `op` binary -> exit code 1.
    def missing_op(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        raise FileNotFoundError("op")

    monkeypatch.setattr(subprocess, "run", missing_op)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    assert "1Password CLI (op) is not installed" in capsys.readouterr().err

    # Timeout -> exit code 1.
    def timed_out(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(subprocess, "run", timed_out)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    assert "timed out after 60s" in capsys.readouterr().err

    # Non-zero exit from `op` with sensitive stdout never prints stdout.
    def op_error(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, stdout=SECRET_PW, stderr="[ERROR] item isn't in vault\n")

    monkeypatch.setattr(subprocess, "run", op_error)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    captured = capsys.readouterr()
    assert "couldn't read 'Acme CRM'" in captured.err
    assert SECRET_PW not in captured.out + captured.err

    # Legacy `op` v1 unknown flag or Cobra `unknown command "item"` -> explicit v2 upgrade guidance.
    def op_v1(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unknown flag: --format\n")

    monkeypatch.setattr(subprocess, "run", op_v1)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    assert "1Password CLI v2 is required" in capsys.readouterr().err

    def op_v1_cobra(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr='Error: unknown command "item" for "op"\n')

    monkeypatch.setattr(subprocess, "run", op_v1_cobra)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    assert "1Password CLI v2 is required" in capsys.readouterr().err

    # ANSI CSI color escapes in stderr are stripped cleanly.
    def op_ansi_err(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="\x1b[31m[ERROR]\x1b[0m item missing\n")

    monkeypatch.setattr(subprocess, "run", op_ansi_err)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    ansi_err = capsys.readouterr().err
    assert "[ERROR] item missing" in ansi_err
    assert "[31m" not in ansi_err and "[0m" not in ansi_err

    # Unknown saved login fails on API lookup before invoking `op` (avoids wasted Touch ID prompt).
    op_called = False

    def should_not_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        nonlocal op_called
        op_called = True
        raise AssertionError("op should not run for a missing login")

    monkeypatch.setattr(subprocess, "run", should_not_run)
    assert main(["logins", "vault", "no-such-login", "--from-1password", "Acme CRM"]) == 1
    assert op_called is False
    assert "No saved login no-such-login" in capsys.readouterr().err

    # Multi-line `op` duplicate-item error preserves the candidate item IDs from lines 2..3.
    def op_dup(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        stderr = (
            '[ERROR] 2026/12/16 More than one item matches "Acme CRM". Try again with the item\'s ID:\n'
            "  item_uuid_alpha: Acme CRM (vault: Private)\n"
            "  item_uuid_bravo: Acme CRM (vault: Shared)\n"
        )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=stderr)

    monkeypatch.setattr(subprocess, "run", op_dup)
    assert main(["logins", "vault", "acme-crm", "--from-1password", "Acme CRM"]) == 1
    dup_err = capsys.readouterr().err
    assert "item_uuid_alpha" in dup_err and "item_uuid_bravo" in dup_err
