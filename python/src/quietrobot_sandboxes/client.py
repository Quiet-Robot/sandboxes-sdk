"""Quiet Robot Sandboxes: Python client.

    from quietrobot_sandboxes import Sandboxes

    qr = Sandboxes()  # reads QR_API_KEY
    sbx = qr.create(egress={"mode": "allowlist", "allow": ["pypi.org"]})
    run = sbx.exec("python3 -c 'print(42)'")
    print(run["stdout"])
    sbx.destroy()

Uses only the standard library.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import ssl
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Union

# The hosted service. Change it with scripts/set-sdk-base-url.sh so both SDKs
# stay in step.
DEFAULT_BASE_URL = "https://sandboxes.quietrobot.ai"

# A kept-alive connection idle for longer than this is replaced rather than
# reused, so a request is not sent on a socket the server may already have
# closed.
_IDLE_SECONDS = 15.0

# Errors that mean a reused connection was already closed by the other end.
_STALE = (http.client.RemoteDisconnected, http.client.CannotSendRequest, BrokenPipeError, ConnectionResetError)

Json = Dict[str, Any]


class SandboxesError(Exception):
    """An error response from the API. `status` is the HTTP status and `code` the error code."""

    def __init__(self, status: int, code: str, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        #: Seconds to wait before retrying, set on 429 responses.
        self.retry_after = retry_after


class CommandDeniedError(SandboxesError):
    """Raised by Sandbox.exec() when a person denies the command."""

    def __init__(self, execution: Json):
        approval = execution.get("approval") or {}
        who = approval.get("decidedBy") or "an approver"
        note = approval.get("note")
        super().__init__(403, "denied", f"Command denied by {who}" + (f": {note}" if note else ""))
        self.execution = execution


def _q(path: str) -> str:
    return urllib.parse.quote(path, safe="")


class Sandboxes:
    """Client for the Sandboxes API.

    api_key defaults to $QR_API_KEY and base_url to $QR_BASE_URL (or the hosted service).
    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, timeout: float = 120.0):
        self.api_key = api_key or os.environ.get("QR_API_KEY", "")
        if not self.api_key:
            raise ValueError("Pass api_key or set QR_API_KEY")
        root = (base_url or os.environ.get("QR_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.base = root + "/api/v1"
        self.timeout = timeout
        u = urllib.parse.urlsplit(self.base)
        self._https = u.scheme == "https"
        self._host = u.hostname or ""
        self._port = u.port or (443 if self._https else 80)
        self._prefix = u.path
        self._local = threading.local()

    # -- transport -------------------------------------------------------
    # One connection per thread, kept alive between calls, so only the first
    # call pays for the TCP and TLS handshakes.

    def _connect(self) -> http.client.HTTPConnection:
        proxy = None
        proxies = urllib.request.getproxies()
        if not urllib.request.proxy_bypass(self._host):
            proxy = proxies.get("https" if self._https else "http")
        if not proxy:
            if self._https:
                return http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout, context=ssl.create_default_context())
            return http.client.HTTPConnection(self._host, self._port, timeout=self.timeout)
        p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        tunnel_headers = {}
        if p.username:
            cred = f"{urllib.parse.unquote(p.username)}:{urllib.parse.unquote(p.password or '')}"
            tunnel_headers["Proxy-Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
        if self._https:
            c: http.client.HTTPConnection = http.client.HTTPSConnection(
                p.hostname, p.port or 8080, timeout=self.timeout, context=ssl.create_default_context()
            )
        else:
            c = http.client.HTTPConnection(p.hostname, p.port or 8080, timeout=self.timeout)
        c.set_tunnel(self._host, self._port, headers=tunnel_headers)
        return c

    def _conn(self) -> "tuple[http.client.HTTPConnection, bool]":
        """The thread's connection and whether it has been used before."""
        c = getattr(self._local, "conn", None)
        if c is not None and time.monotonic() - self._local.used > _IDLE_SECONDS:
            c.close()
            c = None
        if c is None:
            c = self._connect()
            self._local.conn = c
            return c, False
        return c, True

    def _drop(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
        self._local.conn = None

    def close(self) -> None:
        """Closes this thread's kept-alive connection. Calls after this open a new one."""
        self._drop()

    def _send(self, method: str, path: str, data: Optional[bytes], headers: Dict[str, str]) -> "tuple[int, Any, bytes]":
        url = self._prefix + path
        # A request sent on a reused connection can fail because the server
        # closed it while idle. Then it is sent once more on a new connection,
        # except a POST whose request already went out: the server may have
        # received it, and POST (create, exec) must not run twice.
        for attempt in (0, 1):
            c, reused = self._conn()
            sent = False
            try:
                c.request(method, url, body=data, headers=headers)
                sent = True
                res = c.getresponse()
                payload = res.read()
            except _STALE:
                self._drop()
                if attempt == 0 and reused and (method != "POST" or not sent):
                    continue
                raise
            except (OSError, http.client.HTTPException):
                self._drop()
                raise
            if res.will_close:
                self._drop()
            else:
                self._local.used = time.monotonic()
            return res.status, res.headers, payload
        raise AssertionError("unreachable")

    def request(self, method: str, path: str, body: Any = None, raw: bool = False) -> Any:
        headers = {"Authorization": f"Bearer {self.api_key}", "User-Agent": "quietrobot-sandboxes-python/0.1.0"}
        data: Optional[bytes] = None
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
            headers["Content-Type"] = "application/octet-stream"
        elif isinstance(body, str) and raw:
            data = body.encode()
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps({k: v for k, v in body.items() if v is not None}).encode()
            headers["Content-Type"] = "application/json"
        status, res_headers, payload = self._send(method, path, data, headers)
        if status >= 400:
            try:
                err = json.loads(payload).get("error") or {}
            except (ValueError, AttributeError):
                err = {}
            retry = res_headers.get("Retry-After") if res_headers else None
            raise SandboxesError(
                status,
                err.get("code", "http_error"),
                err.get("message", f"HTTP {status}"),
                int(retry) if retry and retry.isdigit() else None,
            )
        if raw:
            return payload
        return json.loads(payload) if payload else None

    # -- sandboxes -------------------------------------------------------

    def create(
        self,
        *,
        name: Optional[str] = None,
        template: Optional[str] = None,
        cpu_class: Optional[str] = None,
        cpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        timeout_sec: Optional[int] = None,
        region: Optional[str] = None,
        reservation_id: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        pool: Optional[bool] = None,
        egress: Optional[Json] = None,
        env: Optional[Dict[str, str]] = None,
        metadata: Optional[Dict[str, str]] = None,
        run: Optional[Union[str, Json]] = None,
        secrets: Optional[List[str]] = None,
        identity_hosts: Optional[List[str]] = None,
        auto_pause_sec: Optional[int] = None,
    ) -> "Sandbox":
        """Starts a sandbox. egress is {"mode": "deny"|"allowlist"|"open", "allow": [...], "deny": [...],
        "maxMode": ...}. Rules are domains, IP addresses or CIDR ranges with an optional port.

        run is a first command (a string, or {"cmd", "cwd", "env", "timeoutMs"})
        run in the same request; its result is in sandbox.info["run"].

        secrets names secrets (see set_secret) the sandbox may use without
        holding them. Each arrives as an env var with a stand-in value; send
        calls to $QR_GATEWAY_URL/<host>/<path> with the stand-in where the key
        goes. Needs egress mode allowlist or open.

        identity_hosts gives the sandbox QR_IDENTITY_TOKEN, which the gateway
        swaps for a signed five-minute token those hosts can check.
        auto_pause_sec pauses the sandbox after that many idle seconds; any
        command or file call wakes it again.
        """
        body = {
            "name": name,
            "template": template,
            "cpuClass": cpu_class,
            "cpus": cpus,
            "memoryMb": memory_mb,
            "timeoutSec": timeout_sec,
            "region": region,
            "reservationId": reservation_id,
            "snapshotId": snapshot_id,
            "pool": pool,
            "egress": egress,
            "env": env,
            "metadata": metadata,
            "run": {"cmd": run} if isinstance(run, str) else run,
            "secrets": secrets,
            "identity": {"hosts": identity_hosts} if identity_hosts else None,
            "autoPauseSec": auto_pause_sec,
        }
        return Sandbox(self, self.request("POST", "/sandboxes", body))

    def get(self, sandbox_id: str) -> "Sandbox":
        return Sandbox(self, self.request("GET", f"/sandboxes/{_q(sandbox_id)}"))

    def list(self, status: Optional[str] = None) -> List[Json]:
        q = f"?status={_q(status)}" if status else ""
        return self.request("GET", f"/sandboxes{q}")["sandboxes"]

    # -- other resources -------------------------------------------------

    def execution(self, execution_id: str) -> Json:
        return self.request("GET", f"/executions/{_q(execution_id)}")

    def snapshots(self) -> List[Json]:
        return self.request("GET", "/snapshots")["snapshots"]

    def delete_snapshot(self, snapshot_id: str) -> Json:
        return self.request("DELETE", f"/snapshots/{_q(snapshot_id)}")

    def secrets(self) -> List[Json]:
        """Names, hosts and last use of the organization's secrets. Values never come back."""
        return self.request("GET", "/secrets")["secrets"]

    def set_secret(self, name: str, value: str, hosts: List[str]) -> Json:
        """Adds a secret, or replaces the value and hosts of one with the same name."""
        return self.request("POST", "/secrets", {"name": name, "value": value, "hosts": hosts})

    def delete_secret(self, name: str) -> Json:
        return self.request("DELETE", f"/secrets/{_q(name)}")

    def reservations(self) -> List[Json]:
        return self.request("GET", "/reservations")["reservations"]

    def usage(self) -> Json:
        return self.request("GET", "/usage")

    def audit(self, before: Optional[int] = None, limit: Optional[int] = None, action: Optional[str] = None) -> List[Json]:
        params = {k: v for k, v in {"before": before, "limit": limit, "action": action}.items() if v is not None}
        q = "?" + urllib.parse.urlencode(params) if params else ""
        return self.request("GET", f"/audit{q}")["events"]


class Files:
    """Files inside a sandbox."""

    def __init__(self, sbx: "Sandbox"):
        self._s = sbx

    def _p(self, suffix: str, path: Optional[str]) -> str:
        q = f"?path={_q(path)}" if path is not None else ""
        return f"/sandboxes/{_q(self._s.id)}/files{suffix}{q}"

    def read(self, path: str) -> bytes:
        return self._s._client.request("GET", self._p("", path), raw=True)

    def read_text(self, path: str, encoding: str = "utf-8") -> str:
        return self.read(path).decode(encoding)

    def write(self, path: str, data: Union[str, bytes]) -> Json:
        payload = data.encode() if isinstance(data, str) else data
        return json.loads(self._s._client.request("PUT", self._p("", path), payload, raw=True))

    def remove(self, path: str) -> Json:
        return self._s._client.request("DELETE", self._p("", path))

    def list(self, path: Optional[str] = None) -> Json:
        return self._s._client.request("GET", self._p("/list", path))


class Sandbox:
    """One sandbox. `info` holds its latest state from the API."""

    def __init__(self, client: Sandboxes, info: Json):
        self._client = client
        self.info = info
        self.files = Files(self)

    @property
    def id(self) -> str:
        return self.info["id"]

    @property
    def status(self) -> str:
        return self.info["status"]

    def __repr__(self) -> str:
        return f"<Sandbox {self.id} {self.status}>"

    def _set(self, path: str, method: str = "POST", body: Any = None) -> Json:
        self.info = self._client.request(method, f"/sandboxes/{_q(self.id)}{path}", body)
        return self.info

    def refresh(self) -> Json:
        return self._set("", "GET")

    def exec(
        self,
        cmd: str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout_ms: Optional[int] = None,
        wait_for_approval: bool = True,
        approval_timeout: float = 30 * 60,
        on_pending: Optional[Callable[[Json], None]] = None,
    ) -> Json:
        """Runs a shell command and returns the execution.

        If a policy rule holds it for approval, waits until a person decides
        (unless wait_for_approval is False). Raises CommandDeniedError if denied.
        """
        e = self._client.request(
            "POST", f"/sandboxes/{_q(self.id)}/exec", {"cmd": cmd, "cwd": cwd, "env": env, "timeoutMs": timeout_ms}
        )
        # "running" means the API answered before a long command finished; always wait for it.
        if e["status"] == "pending_approval":
            if not wait_for_approval:
                return e
            if on_pending:
                on_pending(e)
        elif e["status"] != "running":
            return e
        until = time.monotonic() + approval_timeout
        delay = 1.0
        while e["status"] in ("pending_approval", "running"):
            if time.monotonic() > until:
                raise SandboxesError(408, "approval_timeout", f"No decision on {e['id']} in time")
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)
            e = self._client.execution(e["id"])
        if e["status"] == "denied":
            raise CommandDeniedError(e)
        return e

    def pause(self) -> Json:
        """Freezes the sandbox, keeping memory, files and processes. Paused time isn't billed."""
        return self._set("/pause")

    def resume(self) -> Json:
        """Resumes a paused sandbox with the session time it had left."""
        return self._set("/resume")

    def set_egress(
        self,
        mode: Optional[str] = None,
        allow: Optional[List[str]] = None,
        deny: Optional[List[str]] = None,
    ) -> Json:
        """Changes the network rules while the sandbox runs. Arguments left out keep their value."""
        body: Json = {}
        if mode is not None:
            body["mode"] = mode
        if allow is not None:
            body["allow"] = allow
        if deny is not None:
            body["deny"] = deny
        return self._set("/egress", body=body, method="PUT")

    def set_timeout(self, timeout_sec: int) -> Json:
        """Resets the deadline to now + timeout_sec."""
        return self._set("/timeout", body={"timeoutSec": timeout_sec})

    def snapshot(self, name: Optional[str] = None) -> Json:
        """Saves a copy of the sandbox's home folder. Start new sandboxes from it with create(snapshot_id=...)."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/snapshots", {"name": name})

    def executions(self) -> List[Json]:
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/executions")["executions"]

    def audit(self) -> List[Json]:
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/audit")["events"]

    def destroy(self) -> Json:
        return self._set("", "DELETE")

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.destroy()
        except SandboxesError:
            pass
