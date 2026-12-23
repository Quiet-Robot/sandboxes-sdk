"""The tools every framework adapter shares, as plain Python functions."""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional

from ..client import CommandDeniedError, Sandbox, Sandboxes, SandboxesError

MAX_OUTPUT = 20_000

DESCRIPTIONS = {
    "run_command": "Run a shell command in the sandbox (a Linux microVM, home /home/sandbox) and return its exit code, stdout and stderr.",
    "run_code": "Run Python in a notebook-style kernel inside the sandbox. Variables persist between calls. Returns printed output, the last expression's value and any error.",
    "read_file": "Read a text file from the sandbox.",
    "write_file": "Write a text file in the sandbox, creating it or replacing it.",
    "list_files": "List a folder in the sandbox.",
    "expose_port": "Give a web server running in the sandbox a URL. Private URLs need a token; public ones are open to anyone.",
}


def _clip(s: Optional[str]) -> str:
    s = s or ""
    return s if len(s) <= MAX_OUTPUT else s[: MAX_OUTPUT // 2] + f"\n...[{len(s) - MAX_OUTPUT} characters cut]...\n" + s[-MAX_OUTPUT // 2 :]


class SandboxTools:
    """One sandbox an agent works in, started on first use.

    Pass sandbox= to use one you made, or create= with arguments for
    Sandboxes.create (egress, secrets, timeout_sec, ...). Call close() (or use
    `with`) to destroy a sandbox this object started.
    """

    def __init__(self, sandbox: Optional[Sandbox] = None, client: Optional[Sandboxes] = None, create: Optional[Dict[str, Any]] = None):
        self._sbx = sandbox
        self._own = sandbox is None
        self._client = client
        self._create = create or {}
        self._lock = threading.Lock()

    @property
    def sandbox(self) -> Sandbox:
        with self._lock:
            if self._sbx is None:
                self._client = self._client or Sandboxes()
                self._sbx = self._client.create(**self._create)
            return self._sbx

    def close(self) -> None:
        if self._sbx is not None and self._own:
            try:
                self._sbx.destroy()
            except SandboxesError:
                pass
            self._sbx = None

    def __enter__(self) -> "SandboxTools":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- the tools: each returns text for the model ----------------------

    def run_command(self, command: str, cwd: Optional[str] = None, timeout_seconds: Optional[int] = None) -> str:
        try:
            e = self.sandbox.exec(command, cwd=cwd, timeout_ms=int(timeout_seconds * 1000) if timeout_seconds else None)
        except CommandDeniedError as err:
            return f"Denied: {err.message}. Do not retry this command; try another way or ask the user."
        return json.dumps({"exitCode": e.get("exitCode"), "status": e["status"], "stdout": _clip(e.get("stdout")), "stderr": _clip(e.get("stderr"))})

    def run_code(self, code: str) -> str:
        try:
            r = self.sandbox.run_code(code)
        except CommandDeniedError as err:
            return f"Denied: {err.message}."
        out: Dict[str, Any] = {"stdout": _clip(r["stdout"]), "stderr": _clip(r["stderr"])}
        shown = [x for x in r["results"] if x.get("text") != "<Figure>"]
        value = next((x for x in shown if x.get("main")), shown[0] if shown else None)
        if value:
            out["result"] = _clip(value.get("text"))
        if len(shown) > 1:  # what display() was given
            out["displayed"] = _clip("\n".join(x.get("text") or "" for x in shown if x is not value))
        figs = sum(1 for x in r["results"] if x.get("png"))
        if figs:
            out["figures"] = f"{figs} figure(s) made"
        if r.get("error"):
            out["error"] = _clip(r["error"]["traceback"] or r["error"]["value"])
        return json.dumps(out)

    def read_file(self, path: str) -> str:
        try:
            return _clip(self.sandbox.files.read_text(path))
        except SandboxesError as err:
            return f"Error: {err.message}"

    def write_file(self, path: str, content: str) -> str:
        try:
            r = self.sandbox.files.write(path, content)
        except SandboxesError as err:
            return f"Error: {err.message}"
        return f"Wrote {r.get('bytes')} bytes to {r.get('path')}"

    def list_files(self, path: Optional[str] = None) -> str:
        try:
            r = self.sandbox.files.list(path)
        except SandboxesError as err:
            return f"Error: {err.message}"
        return "\n".join(f"{e['type']}\t{e['size']}\t{e['path']}" for e in r["entries"]) or "(empty)"

    def expose_port(self, port: int, public: bool = False) -> str:
        try:
            p = self.sandbox.ports.expose(int(port), "public" if public else "private")
        except SandboxesError as err:
            return f"Error: {err.message}"
        return json.dumps({"url": p.get("url"), "shareUrl": p.get("shareUrl")})

    def functions(self, names: Optional[List[str]] = None) -> list:
        """The tool functions, to hand to any framework that takes plain callables."""
        names = names or list(DESCRIPTIONS)
        return [getattr(self, n) for n in names]
