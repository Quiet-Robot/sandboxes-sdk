"""E2B-compatible mode. Switch with one line:

    - from e2b import Sandbox                 # or e2b_code_interpreter
    + from quietrobot_sandboxes.e2b import Sandbox

The common calls keep their names and shapes: Sandbox() / Sandbox.create(),
Sandbox.connect(id), kill(), commands.run (foreground and background,
on_stdout/on_stderr), files.read / write / list / remove / exists / make_dir,
get_host(port), set_timeout, run_code, pause. Reads QR_API_KEY. Every command
still goes through your organization's policy, so one a rule holds waits for a
person's approval.

Differences worth knowing:
  * Templates are ours (base, minimal) or a snapshot id; E2B template names
    fall back to base.
  * get_host(port) exposes the port as a public preview URL the first time.
    Use expose_port(port, "private") for a private one.
  * allow_internet_access maps to egress; left out, your policy's default applies.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

from .client import CommandDeniedError, Process, Sandboxes, SandboxesError
from .client import Sandbox as _QrSandbox

__all__ = [
    "Sandbox",
    "CommandResult",
    "CommandExitException",
    "CommandHandle",
    "Execution",
    "Result",
    "Logs",
    "ExecutionError",
    "EntryInfo",
    "SandboxesError",
    "CommandDeniedError",
]


@dataclass
class CommandResult:
    stderr: str
    stdout: str
    exit_code: int
    error: Optional[str] = None


class CommandExitException(SandboxesError):
    """Raised when a command exits with a non-zero code, like E2B."""

    def __init__(self, result: CommandResult):
        why = result.error or f"Command exited with code {result.exit_code}"
        if result.stderr and result.stderr not in why:
            why += f"\n{result.stderr}"
        super().__init__(0, "command_exit", why)
        self.stdout = result.stdout
        self.stderr = result.stderr
        self.exit_code = result.exit_code
        self.error = result.error


def _result(e: Dict[str, Any]) -> CommandResult:
    code = e.get("exitCode")
    if code is None:
        code = 0 if e["status"] == "completed" else 1
    error = None
    if e.get("timedOut"):
        error = "Command timed out"
    elif e["status"] == "failed":
        error = e.get("stderr") or "Command failed"
    return CommandResult(stderr=e.get("stderr") or "", stdout=e.get("stdout") or "", exit_code=code, error=error)


def _check(r: CommandResult) -> CommandResult:
    if r.exit_code != 0:
        raise CommandExitException(r)
    return r


class CommandHandle:
    """A background command: what commands.run(background=True) returns."""

    def __init__(self, proc: Process, on_stdout=None, on_stderr=None):
        self._proc = proc
        self._on_stdout = on_stdout
        self._on_stderr = on_stderr
        self.stdout = ""
        self.stderr = ""

    @property
    def pid(self) -> str:
        """Our execution id. E2B calls it pid; pass it to commands.connect / kill."""
        return self._proc.id

    @property
    def exit_code(self) -> Optional[int]:
        return self._proc.exit_code if self._proc.done else None

    def wait(self, on_stdout=None, on_stderr=None) -> CommandResult:
        out_cb = on_stdout or self._on_stdout
        err_cb = on_stderr or self._on_stderr

        def o(d: str) -> None:
            self.stdout += d
            if out_cb:
                out_cb(d)

        def e(d: str) -> None:
            self.stderr += d
            if err_cb:
                err_cb(d)

        return _check(_result(self._proc.wait(o, e)))

    def send_stdin(self, data: str) -> None:
        self._proc.send_stdin(data)

    def kill(self) -> bool:
        self._proc.kill("KILL")
        return True

    def disconnect(self) -> None:
        """Stop reading output; the command keeps running."""


class Commands:
    def __init__(self, sbx: _QrSandbox):
        self._s = sbx

    def run(
        self,
        cmd: str,
        background: bool = False,
        envs: Optional[Dict[str, str]] = None,
        user: Optional[str] = None,
        cwd: Optional[str] = None,
        on_stdout: Optional[Callable[[str], None]] = None,
        on_stderr: Optional[Callable[[str], None]] = None,
        stdin: bool = False,
        timeout: Optional[float] = 60,
        request_timeout: Optional[float] = None,
    ) -> Union[CommandResult, CommandHandle]:
        """timeout is in seconds (default 60); 0 or None means no limit."""
        timeout_ms = int(timeout * 1000) if timeout else 0
        # Only a spawned command can run without a limit.
        if background or stdin or not timeout_ms:
            p = self._s.spawn(cmd, cwd=cwd, env=envs, timeout_ms=timeout_ms, interactive=stdin)
            h = CommandHandle(p, on_stdout, on_stderr)
            return h if background else h.wait()
        e = self._s.exec(cmd, cwd=cwd, env=envs, timeout_ms=timeout_ms, on_stdout=on_stdout, on_stderr=on_stderr)
        return _check(_result(e))

    def connect(self, pid: str, on_stdout=None, on_stderr=None) -> CommandHandle:
        return CommandHandle(self._s.process(pid), on_stdout, on_stderr)

    def kill(self, pid: str) -> bool:
        self._s.process(pid).kill("KILL")
        return True

    def send_stdin(self, pid: str, data: str) -> None:
        self._s.process(pid).send_stdin(data)

    def list(self) -> List[Dict[str, Any]]:
        return [{"pid": e["id"], "cmd": e["cmd"], "status": e["status"]} for e in self._s.executions()]


@dataclass
class EntryInfo:
    name: str
    type: str  # "file" or "dir"
    path: str
    size: int = 0


class Filesystem:
    def __init__(self, sbx: _QrSandbox):
        self._s = sbx

    def read(self, path: str, format: str = "text") -> Union[str, bytes]:
        b = self._s.files.read(path)
        return b if format in ("bytes", "stream") else b.decode("utf-8", "replace")

    def write(self, path_or_files: Union[str, List[Dict[str, Any]]], data: Union[str, bytes, None] = None):
        def one(path: str, d: Union[str, bytes]) -> EntryInfo:
            r = self._s.files.write(path, d)
            return EntryInfo(name=r["path"].rsplit("/", 1)[-1], type="file", path=r["path"], size=r.get("bytes", 0))

        if isinstance(path_or_files, str):
            return one(path_or_files, data if data is not None else b"")
        return [one(f["path"], f["data"]) for f in path_or_files]

    write_files = write

    def list(self, path: str) -> List[EntryInfo]:
        r = self._s.files.list(path)
        return [
            EntryInfo(name=e["name"], type="dir" if e["type"] in ("dir", "directory") else "file", path=e["path"], size=e.get("size") or 0)
            for e in r["entries"]
        ]

    def exists(self, path: str) -> bool:
        return self._s.exec(f"test -e {shlex.quote(path)}").get("exitCode") == 0

    def make_dir(self, path: str) -> bool:
        if self.exists(path):
            return False
        self._s.exec(f"mkdir -p {shlex.quote(path)}")
        return True

    def remove(self, path: str) -> None:
        self._s.files.remove(path)

    def rename(self, old_path: str, new_path: str) -> EntryInfo:
        e = self._s.exec(f"mv {shlex.quote(old_path)} {shlex.quote(new_path)}")
        if e.get("exitCode") != 0:
            raise SandboxesError(400, "rename_failed", e.get("stderr") or "rename failed")
        return EntryInfo(name=new_path.rsplit("/", 1)[-1], type="file", path=new_path)


@dataclass
class Result:
    text: Optional[str] = None
    html: Optional[str] = None
    png: Optional[str] = None
    json: Any = None
    is_main_result: bool = False


@dataclass
class Logs:
    stdout: List[str] = field(default_factory=list)
    stderr: List[str] = field(default_factory=list)


@dataclass
class ExecutionError:
    name: str
    value: str
    traceback: str


@dataclass
class Execution:
    """run_code()'s answer, shaped like e2b_code_interpreter's Execution."""

    results: List[Result] = field(default_factory=list)
    logs: Logs = field(default_factory=Logs)
    error: Optional[ExecutionError] = None

    @property
    def text(self) -> Optional[str]:
        for r in self.results:
            if r.is_main_result:
                return r.text
        return None


class _either:
    """A method that works on the class (with a sandbox id) and on an instance, like E2B's."""

    def __init__(self, cls_fn, inst_fn):
        self.cls_fn, self.inst_fn = cls_fn, inst_fn

    def __get__(self, obj, owner):
        if obj is None:
            return lambda *a, **k: self.cls_fn(owner, *a, **k)
        return lambda *a, **k: self.inst_fn(obj, *a, **k)


def _client(api_key: Optional[str] = None, domain: Optional[str] = None) -> Sandboxes:
    return Sandboxes(api_key=api_key, base_url=domain)


class Sandbox:
    """An E2B-shaped sandbox. Sandbox() and Sandbox.create() both start one."""

    def __init__(
        self,
        template: Optional[str] = None,
        timeout: Optional[int] = 300,
        metadata: Optional[Dict[str, str]] = None,
        envs: Optional[Dict[str, str]] = None,
        api_key: Optional[str] = None,
        domain: Optional[str] = None,
        allow_internet_access: Optional[bool] = None,
        quietrobot: Optional[Dict[str, Any]] = None,
        _sandbox: Optional[_QrSandbox] = None,
        **_ignored: Any,
    ):
        """quietrobot takes anything else our create() takes: region, egress, secrets, durable, volumes..."""
        if _sandbox is None:
            body: Dict[str, Any] = {"timeout_sec": max(10, int(timeout or 300)), "env": envs, "metadata": metadata}
            if allow_internet_access is True:
                body["egress"] = {"mode": "open"}
            elif allow_internet_access is False:
                body["egress"] = {"mode": "deny"}
            if template and template.startswith("snap_"):
                body["snapshot_id"] = template
            elif template in ("base", "minimal"):
                body["template"] = template
            body.update(quietrobot or {})
            _sandbox = _client(api_key, domain).create(**body)
        self.raw = _sandbox
        self.commands = Commands(_sandbox)
        self.files = Filesystem(_sandbox)
        self._exposed: Dict[int, Any] = {}

    @classmethod
    def create(cls, template: Optional[str] = None, **kwargs: Any) -> "Sandbox":
        return cls(template, **kwargs)

    @classmethod
    def connect(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_ignored: Any) -> "Sandbox":
        sbx = _client(api_key, domain).get(sandbox_id)
        if sbx.status == "paused":
            sbx.resume()
        return cls(_sandbox=sbx)

    @classmethod
    def list(cls, api_key: Optional[str] = None, domain: Optional[str] = None, **_ignored: Any) -> List[Dict[str, Any]]:
        return [
            {"sandbox_id": s["id"], "template_id": s["template"], "name": s.get("name"), "metadata": s.get("metadata") or {},
             "started_at": s.get("startedAt") or s["createdAt"], "end_at": s["deadlineAt"], "state": s["status"]}
            for s in _client(api_key, domain).list()
        ]

    @property
    def sandbox_id(self) -> str:
        return self.raw.id

    def _kill_cls(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> bool:
        try:
            _client(api_key, domain).get(sandbox_id).destroy()
            return True
        except SandboxesError as e:
            if e.status == 404:
                return False
            raise

    def _kill_inst(self) -> bool:
        self.raw.destroy()
        return True

    kill = _either(_kill_cls, _kill_inst)

    def _set_timeout_cls(cls, sandbox_id: str, timeout: int, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> None:
        _client(api_key, domain).get(sandbox_id).set_timeout(max(10, int(timeout)))

    def _set_timeout_inst(self, timeout: int) -> None:
        """timeout is in seconds, like E2B's Python SDK."""
        self.raw.set_timeout(max(10, int(timeout)))

    set_timeout = _either(_set_timeout_cls, _set_timeout_inst)

    def get_host(self, port: int) -> str:
        """The preview host for a port: f"{port}-{id}.quietrobot.dev". The first
        call exposes the port publicly; call expose_port() to make it private."""
        if port not in self._exposed:
            self._exposed[port] = self.raw.ports.expose(port, "public")
        return self.raw.host(port)

    def expose_port(self, port: int, access: str = "public") -> Dict[str, Any]:
        """Exposes a port and returns {"port", "access", "url", "shareUrl", "token"}."""
        self._exposed[port] = p = self.raw.ports.expose(port, access)
        return p

    def is_running(self) -> bool:
        return self.raw.refresh()["status"] == "running"

    def get_info(self) -> Dict[str, Any]:
        s = self.raw.refresh()
        return {"sandbox_id": s["id"], "template_id": s["template"], "name": s.get("name"), "metadata": s.get("metadata") or {},
                "started_at": s.get("startedAt") or s["createdAt"], "end_at": s["deadlineAt"], "state": s["status"]}

    def pause(self) -> bool:
        """Pauses (memory, files and processes kept). Resume with Sandbox.connect(id)."""
        self.raw.pause()
        return True

    beta_pause = pause

    def run_code(
        self,
        code: str,
        language: Optional[str] = None,
        on_stdout: Optional[Callable[[Any], None]] = None,
        on_stderr: Optional[Callable[[Any], None]] = None,
        on_result: Optional[Callable[[Result], None]] = None,
        on_error: Optional[Callable[[ExecutionError], None]] = None,
        envs: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = 300,
        **_ignored: Any,
    ) -> Execution:
        """Runs Python in a kernel that keeps variables between calls, like
        e2b_code_interpreter. Only Python is supported."""
        if language and language.lower() not in ("python", "python3", "py"):
            raise SandboxesError(400, "unsupported_language", f"run_code supports Python only, not {language}")
        r = self.raw.run_code(code, env=envs, timeout_ms=int((timeout or 300) * 1000))
        stdout = r["stdout"].splitlines(keepends=True) if r["stdout"] else []
        stderr = r["stderr"].splitlines(keepends=True) if r["stderr"] else []
        results = [
            Result(text=x.get("text"), html=x.get("html"), png=x.get("png"), json=x.get("json"), is_main_result=(i == 0 and x.get("text") != "<Figure>"))
            for i, x in enumerate(r["results"])
        ]
        err = ExecutionError(**r["error"]) if r.get("error") else None
        for line in stdout:
            on_stdout and on_stdout(line)
        for line in stderr:
            on_stderr and on_stderr(line)
        for x in results:
            on_result and on_result(x)
        if err and on_error:
            on_error(err)
        return Execution(results=results, logs=Logs(stdout, stderr), error=err)

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.raw.destroy()
        except SandboxesError:
            pass
