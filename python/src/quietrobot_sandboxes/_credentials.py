"""Where `qr login` keeps its sign-in, and how a client finds a key.

A key is looked for in this order: the api_key argument (or --api-key), then
$QR_API_KEY, then the sign-in saved by `qr login` for the same API address.

`qr login` signs in through the browser with OAuth 2.1 and PKCE (the same
sign-in the hosted MCP server uses). The access token is an ordinary API key
that lasts an hour; the refresh token lasts 60 days and is replaced on every
use, so it is refreshed here, shortly before the hour is up, and saved again.
`qr login --api-key` saves a key you paste instead.

The file is $QR_CONFIG_DIR/credentials.json, else
$XDG_CONFIG_HOME/quietrobot/credentials.json (~/.config/quietrobot on Linux and
macOS, %APPDATA%\\quietrobot on Windows), readable only by you.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from . import _tls

#: Refresh this many seconds before the access token runs out.
_EARLY = 120


def config_dir() -> str:
    if os.environ.get("QR_CONFIG_DIR"):
        return os.environ["QR_CONFIG_DIR"]
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "quietrobot")


def path() -> str:
    return os.path.join(config_dir(), "credentials.json")


def _root(base_url: str) -> str:
    return base_url.rstrip("/")


def load_all() -> Dict[str, Any]:
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("profiles"), dict) else {"profiles": {}}
    except (OSError, ValueError):
        return {"profiles": {}}


def save_all(data: Dict[str, Any]) -> None:
    d = config_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    if os.name == "posix":
        # makedirs leaves a folder that already existed as it was. One that others can write to
        # could have the file swapped under us, so tighten it when it is ours.
        st = os.stat(d)
        if st.st_mode & 0o022 and st.st_uid == os.getuid():
            os.chmod(d, 0o700)
    # A name nobody can guess, created only if it doesn't exist and never through a link, readable
    # only by its owner, then moved into place in one step.
    tmp = path() + f".{os.getpid()}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get(base_url: str) -> Optional[Dict[str, Any]]:
    return load_all()["profiles"].get(_root(base_url))


def put(base_url: str, profile: Dict[str, Any]) -> None:
    data = load_all()
    data["profiles"][_root(base_url)] = profile
    save_all(data)


def remove(base_url: str) -> Optional[Dict[str, Any]]:
    data = load_all()
    old = data["profiles"].pop(_root(base_url), None)
    save_all(data)
    return old


def post_form(url: str, fields: Dict[str, str], timeout: float = 30.0) -> Dict[str, Any]:
    """POSTs a form (the OAuth endpoints take forms) and returns the JSON answer.
    An OAuth error comes back as {"error": ..., "error_description": ...}."""
    req = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_tls.context()) as res:
            body = res.read()
    except urllib.error.HTTPError as err:
        body = err.read()
    try:
        out = json.loads(body) if body else {}
    except ValueError:
        out = {"error": "bad_response", "error_description": body[:200].decode(errors="replace")}
    return out if isinstance(out, dict) else {}


def tokens_profile(tokens: Dict[str, Any], client_id: str, email: Optional[str] = None) -> Dict[str, Any]:
    return {
        "kind": "oauth",
        "client_id": client_id,
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "expires_at": int(time.time()) + int(tokens.get("expires_in") or 3600),
        **({"email": email} if email else {}),
    }


def refresh(base_url: str, profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Swaps the refresh token for a new pair and saves it. None when the
    sign-in has ended (revoked, or unused for 60 days)."""
    root = _root(base_url)
    out = post_form(
        root + "/oauth/token",
        {"grant_type": "refresh_token", "refresh_token": profile.get("refresh_token") or "", "client_id": profile.get("client_id") or ""},
    )
    if out.get("access_token"):
        p = {**profile, **tokens_profile(out, profile.get("client_id") or "")}
        put(root, p)
        return p
    # Another qr process may have refreshed it a moment ago: the refresh token
    # is replaced on every use, so read the file again before giving up.
    again = get(root)
    if again and again.get("refresh_token") != profile.get("refresh_token") and again.get("expires_at", 0) > time.time() + 30:
        return again
    return None


def stored_key(base_url: str) -> str:
    """The key saved by `qr login` for this API address, refreshed when due; "" when none."""
    p = get(base_url)
    if not p:
        return ""
    if p.get("kind") == "api_key":
        return p.get("api_key") or ""
    if p.get("kind") == "oauth":
        if p.get("expires_at", 0) - _EARLY > time.time():
            return p.get("access_token") or ""
        fresh = refresh(base_url, p)
        return (fresh or {}).get("access_token") or ""
    return ""
