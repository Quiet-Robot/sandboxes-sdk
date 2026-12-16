"""1Password CLI (`op` v2) helper for `qr logins vault --from-1password`.

Reads a login item's username, password and two-step setup key from the local
1Password CLI over an in-memory pipe (`shell=False`, `--` option termination)
so secret values never enter shell history, command-line arguments, temporary
files, or terminal output.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Callable, Dict, List, Optional

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_op_arg(value: str, what: str) -> str:
    """Validates an item title/UUID or vault name passed to `op item get`."""
    cleaned = (value or "").strip()
    if not cleaned or _has_control_chars(cleaned):
        raise ValueError(f"{what} cannot be empty or contain control characters")
    if what == "1Password vault" and cleaned.startswith("-"):
        raise ValueError("1Password vault name cannot start with '-'")
    return cleaned


def _distinct(values: List[str]) -> List[str]:
    seen: List[str] = []
    for v in values:
        if v not in seen:
            seen.append(v)
    return seen


def extract_login_credentials(
    raw_json: str,
    *,
    allow_ambiguous_username: bool = False,
) -> Dict[str, Optional[str]]:
    """Extracts username, password and TOTP setup key from `op item get --format json`."""
    try:
        data = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        raise ValueError("1Password CLI returned invalid JSON") from None

    if not isinstance(data, dict) or not isinstance(data.get("fields"), list):
        raise ValueError("1Password item has no fields")

    primary_users: List[str] = []
    fallback_users: List[str] = []
    primary_passwords: List[str] = []
    fallback_passwords: List[str] = []
    primary_otps: List[str] = []
    fallback_otps: List[str] = []

    for entry in data["fields"]:
        if not isinstance(entry, dict):
            continue
        purpose = str(entry.get("purpose") or "").upper()
        if purpose == "NOTES":
            continue
        raw_val = entry.get("value")
        if not isinstance(raw_val, str) or not raw_val.strip():
            continue
        ftype = str(entry.get("type") or "").upper()
        fid = str(entry.get("id") or "").lower()
        label = str(entry.get("label") or "").strip().lower()

        if ftype in ("OTP", "TOTP") or fid == "totp":
            primary_otps.append(raw_val.strip())
            continue
        if raw_val.strip().lower().startswith("otpauth://"):
            fallback_otps.append(raw_val.strip())
            continue

        if purpose == "USERNAME":
            primary_users.append(raw_val.strip())
        elif ftype not in ("CONCEALED", "OTP", "TOTP") and (
            ftype == "EMAIL" or fid in ("username", "email") or label in ("username", "email")
        ):
            fallback_users.append(raw_val.strip())

        if purpose == "PASSWORD":
            primary_passwords.append(raw_val)
        elif ftype == "CONCEALED" and (fid == "password" or label == "password"):
            fallback_passwords.append(raw_val)

    users = _distinct(primary_users or fallback_users)
    passwords = _distinct(primary_passwords or fallback_passwords)
    totps = _distinct(primary_otps or fallback_otps)

    if len(users) > 1 and not allow_ambiguous_username:
        raise ValueError(
            "That 1Password item has multiple username fields; pass --username to choose one."
        )
    if len(passwords) > 1:
        raise ValueError(
            "That 1Password item has multiple password fields; keep one login password per item or enter it with qr logins vault."
        )
    if len(totps) > 1:
        raise ValueError(
            "That 1Password item has multiple two-step keys; keep one per item or enter it with qr logins vault."
        )
    if not passwords and not totps:
        raise ValueError("That 1Password item has no password or two-step setup key.")

    return {
        "username": users[0] if users else None,
        "password": passwords[0] if passwords else None,
        "totp_secret": totps[0] if totps else None,
    }


def _clean_stderr_reason(stderr: Optional[str], returncode: int) -> str:
    cleaned_lines: List[str] = []
    for raw_line in (stderr or "").splitlines():
        no_ansi = _ANSI_CSI_RE.sub("", raw_line)
        stripped = "".join(ch for ch in no_ansi.strip() if ord(ch) >= 32 and ch != "\x7f")
        if stripped:
            cleaned_lines.append(stripped)
        if len(cleaned_lines) >= 4:
            break
    if not cleaned_lines:
        return f"exit status {returncode}"
    joined = " | ".join(cleaned_lines)
    return joined[:320] or f"exit status {returncode}"


def read_op_login(
    item: str,
    vault: Optional[str] = None,
    *,
    allow_ambiguous_username: bool = False,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> Dict[str, Optional[str]]:
    """Reads a login item from `op item get` without touching disk or echoing secrets."""
    clean_item = validate_op_arg(item, "1Password item")
    clean_vault = validate_op_arg(vault, "1Password vault") if vault is not None else None
    run_fn = subprocess.run if runner is None else runner

    cmd = ["op", "item", "get", "--format", "json"]
    if clean_vault:
        cmd.extend(["--vault", clean_vault])
    cmd.extend(["--", clean_item])

    try:
        res = run_fn(cmd, capture_output=True, stdin=subprocess.DEVNULL, check=False, timeout=60)
    except FileNotFoundError:
        raise RuntimeError(
            "1Password CLI (op) is not installed. Install op v2 from 1password.com/downloads/command-line."
        ) from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "1Password CLI timed out after 60s waiting for unlock or network. Unlock 1Password or set OP_SERVICE_ACCOUNT_TOKEN and try again."
        ) from None
    except OSError as err:
        raise RuntimeError(f"1Password CLI couldn't be started: {err.strerror or err}") from None

    stderr_text = (
        res.stderr.decode("utf-8", errors="replace")
        if isinstance(res.stderr, (bytes, bytearray))
        else (res.stderr or "")
    )
    if res.returncode != 0:
        reason = _clean_stderr_reason(stderr_text, res.returncode)
        lowered = reason.lower()
        if "unknown flag" in lowered or "not a valid subcommand" in lowered or "unknown command" in lowered:
            raise RuntimeError("1Password CLI v2 is required (`op --version` must be 2.x).")
        raise RuntimeError(f"1Password CLI couldn't read {clean_item!r}: {reason}")

    if isinstance(res.stdout, (bytes, bytearray)):
        try:
            stdout_text = res.stdout.decode("utf-8")
        except UnicodeDecodeError:
            raise RuntimeError("1Password CLI returned non-UTF-8 output.") from None
    else:
        stdout_text = res.stdout or ""

    try:
        return extract_login_credentials(stdout_text, allow_ambiguous_username=allow_ambiguous_username)
    except ValueError as err:
        raise RuntimeError(str(err)) from None
