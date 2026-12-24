"""E2B-compatible mode. Switch with one line:

    - from e2b import Sandbox, AsyncSandbox
    + from quietrobot_sandboxes.e2b import Sandbox, AsyncSandbox

The calls keep their names and shapes: Sandbox() / Sandbox.create(), connect, list, kill, pause, set_timeout,
commands.run (foreground and background), files, pty, get_host, run_code, create_snapshot, get_metrics, and the
exceptions. AsyncSandbox has the same calls to await. e2b_code_interpreter and e2b_desktop have modules of their own
here, quietrobot_sandboxes.e2b_code_interpreter and .e2b_desktop.
Reads QR_API_KEY. Every command still goes through your organization's policy, so one a rule holds waits for a
person's approval.

Differences worth knowing:
  * Templates: E2B's `base`, `code-interpreter-v1` and `desktop` are ours of the same kind. Any other name is one
    of your own templates here, and one that doesn't exist raises TemplateNotFoundException.
  * Commands run as `sandbox`. user="root" runs them with sudo.
    A script a command starts may call sudo itself, unless your approval rules would hold sudo.
  * get_host(port) exposes the port as a public preview URL the first time. Use expose_port(port, "private") for a
    private one.
  * allow_internet_access maps to egress; left out, your policy's default applies.
  * A process id is a string. commands.run waits for its answer however short request_timeout is.
  * fork() makes at most 10 copies at a time. Code contexts are Python only.
  * git sends a user name and password outside the command, so your audit log doesn't have them.
  * Template builds your own template from the same chain of calls. It becomes a Dockerfile, built from nothing each
    time, and its start command runs as each sandbox starts, not once while building.
  * download_url and upload_url links need a card on file, and last a day unless you say, 7 days at most.
  * Not here: template tags, templates that start from one of your own or from a private registry, dev containers,
    volumes' own files and MCP.
"""

from __future__ import annotations

import contextlib
import io
import shlex
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from . import _e2b_git
from . import _e2b_types as _t
from ._e2b_git import *  # noqa: F403 (its __all__)
from ._e2b_types import *  # noqa: F403 (its __all__)
from ._e2b_types import (
    CommandResult,
    Context,
    EntryInfo,
    Execution,
    ExecutionError,
    FileNotFoundException,
    FilesystemEvent,
    InvalidArgumentException,
    OutputMessage,
    ProcessInfo,
    PtySize,
    Result,
    SandboxesError,
    SandboxException,
    SandboxInfo,
    SandboxMetrics,
    SandboxNotFoundException,
    SnapshotInfo,
    WriteInfo,
    connect_client,
)
from ._e2b_template import (
    BuildException,
    BuildInfo,
    BuildStatusReason,
    FileUploadException,
    LogEntry,
    LogEntryEnd,
    LogEntryStart,
    ReadyCmd,
    Template,
    TemplateBase,
    TemplateBuilder,
    TemplateBuildStatus,
    TemplateBuildStatusResponse,
    TemplateClass,
    TemplateFinal,
    default_build_logger,
    wait_for_file,
    wait_for_port,
    wait_for_process,
    wait_for_timeout,
    wait_for_url,
)
from .client import HOME as _HOME
from .client import Process, Terminal
from .client import Sandbox as _QrSandbox

__all__ = [
    *_t.__all__,
    *_e2b_git.__all__,
    "AsyncGit",
    "AsyncCommandHandle",
    "AsyncSandbox",
    "AsyncSandboxPaginator",
    "AsyncTemplate",
    "AsyncWatchHandle",
    "BuildException",
    "BuildInfo",
    "BuildStatusReason",
    "CommandHandle",
    "Commands",
    "FileUploadException",
    "Filesystem",
    "LogEntry",
    "LogEntryEnd",
    "LogEntryStart",
    "Pty",
    "ReadyCmd",
    "Sandbox",
    "SandboxPaginator",
    "Template",
    "TemplateBase",
    "TemplateBuildStatus",
    "TemplateBuildStatusResponse",
    "TemplateBuilder",
    "TemplateClass",
    "TemplateFinal",
    "WatchHandle",
    "default_build_logger",
    "wait_for_file",
    "wait_for_port",
    "wait_for_process",
    "wait_for_timeout",
    "wait_for_url",
]


def _text(data: Union[str, bytes]) -> str:
    return data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else data


class CommandHandle:
    """A running command: what commands.run(background=True) returns. Iterate it for (stdout, stderr, pty)
    pieces, or wait()."""

    def __init__(self, proc: Process, on_stdout=None, on_stderr=None, limit: Optional[float] = None):
        self._proc = proc
        self._on_stdout = on_stdout
        self._on_stderr = on_stderr
        self._limit = limit
        self._left = False
        self._end: Optional[Dict[str, Any]] = None
        #: What was read so far.
        self.stdout = ""
        self.stderr = ""

    @property
    def pid(self) -> str:
        """Pass it to commands.connect, kill or send_stdin. A string here."""
        return self._proc.id

    @property
    def exit_code(self) -> Optional[int]:
        """None until the end was read."""
        return self._proc.exit_code if self._proc.done else None

    def __iter__(self) -> Iterator[Tuple[Optional[str], Optional[str], Optional[bytes]]]:
        for stream, data in self._proc:
            if stream == "stdout":
                self.stdout += data
                yield (None, None, data.encode()) if isinstance(self._proc, Terminal) else (data, None, None)
            else:
                self.stderr += data
                yield None, data, None
            if self._left:
                return

    def wait(self, on_pty=None, on_stdout=None, on_stderr=None) -> CommandResult:
        """Waits for the end. Raises CommandExitException for a non-zero exit code."""
        on_stdout, on_stderr = on_stdout or self._on_stdout, on_stderr or self._on_stderr
        for out, err, pty in self:
            for data, callback in ((out, on_stdout), (err, on_stderr), (pty, on_pty)):
                if data is not None and callback:
                    callback(data)
        if self._end is None:
            # Everything was read above, so this only waits for how it ended.
            self._end = self._proc.wait()
        return _t.command_result(dict(self._end, stdout=self.stdout, stderr=self.stderr), self._limit)

    def send_stdin(self, data: Union[str, bytes], request_timeout: Optional[float] = None) -> None:
        self._proc.send_stdin(_text(data))

    def close_stdin(self, request_timeout: Optional[float] = None) -> None:
        self._proc.close_stdin()

    def kill(self) -> bool:
        return _kill(self._proc)

    def disconnect(self) -> None:
        """Stops reading output; the command keeps running."""
        self._left = True


def _kill(proc: Process) -> bool:
    """False when it had already ended."""
    try:
        proc.kill("KILL")
        return True
    except SandboxesError as e:
        if e.status in (404, 409):
            return False
        raise


class _Processes:
    """What commands and pty share: a process by its id."""

    def __init__(self, sbx: _QrSandbox):
        self._s = sbx

    def kill(self, pid: str, request_timeout: Optional[float] = None) -> bool:
        try:
            return _kill(self._s.process(pid))
        except _t.NotFoundException:
            return False

    def send_stdin(self, pid: str, data: Union[str, bytes], request_timeout: Optional[float] = None) -> None:
        self._s.process(pid).send_stdin(_text(data))


class Commands(_Processes):
    def run(
        self,
        cmd: str,
        background: Optional[bool] = None,
        envs: Optional[Dict[str, str]] = None,
        user: Optional[str] = None,
        cwd: Optional[str] = None,
        on_stdout: Optional[Callable[[str], None]] = None,
        on_stderr: Optional[Callable[[str], None]] = None,
        stdin: Optional[bool] = None,
        timeout: Optional[float] = 60,
        request_timeout: Optional[float] = None,
        *,
        retain_output: bool = True,
        shell: Optional[Sequence[str]] = None,
    ) -> Union[CommandResult, CommandHandle]:
        """Runs a shell command and returns its result, or a CommandHandle with background=True.

        timeout is in seconds (default 60; 0 or None: no limit). A command that runs past it raises
        TimeoutException, and one that exits with a non-zero code CommandExitException. user="root" runs it with sudo."""
        cmd = _t.as_user(cmd, user, shell, cwd)
        cwd = None if _t.other_user(user) else cwd
        timeout_ms = int(timeout * 1000) if timeout else 0
        # Only a spawned command can run without a limit.
        if background or stdin or not timeout_ms:
            p = self._s.spawn(cmd, cwd=cwd, env=envs, timeout_ms=timeout_ms, interactive=bool(stdin), sudo="auto")
            h = CommandHandle(p, on_stdout, on_stderr, timeout)
            return h if background else h.wait()
        e = self._s.exec(cmd, cwd=cwd, env=envs, timeout_ms=timeout_ms, on_stdout=on_stdout, on_stderr=on_stderr, sudo="auto")
        return _t.command_result(e, timeout)

    def connect(
        self, pid: str, timeout: Optional[float] = 60, request_timeout: Optional[float] = None, on_stdout=None, on_stderr=None, **_: Any
    ) -> CommandHandle:
        """A command started earlier, by its pid."""
        return CommandHandle(self._s.process(pid), on_stdout, on_stderr)

    def close_stdin(self, pid: str, request_timeout: Optional[float] = None) -> None:
        self._s.process(pid).close_stdin()

    def list(self, request_timeout: Optional[float] = None) -> List[ProcessInfo]:
        """The commands running now."""
        return [_t.process_info(e) for e in self._s.executions() if e["status"] == "running"]


class Pty(_Processes):
    """Terminals: sandbox.pty."""

    def create(
        self,
        size: PtySize,
        user: Optional[str] = None,
        cwd: Optional[str] = None,
        envs: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = 60,
        request_timeout: Optional[float] = None,
    ) -> CommandHandle:
        """Opens a shell. It runs until it exits or you kill it; timeout is accepted and not used."""
        cmd = _t.as_user("exec bash -l", user, cwd=cwd) if _t.other_user(user) else None
        cwd = None if cmd else cwd
        return CommandHandle(self._s.terminal(cols=size.cols, rows=size.rows, cmd=cmd, cwd=cwd, env=envs, sudo="auto"))

    def connect(self, pid: str, timeout: Optional[float] = 60, request_timeout: Optional[float] = None) -> CommandHandle:
        return CommandHandle(self._terminal(pid))

    def resize(self, pid: str, size: PtySize, request_timeout: Optional[float] = None) -> None:
        self._terminal(pid).resize(size.cols, size.rows)

    def _terminal(self, pid: str) -> Terminal:
        p = self._s.process(pid)
        return Terminal(p._client, p.execution)


class WatchHandle:
    """What files.watch_dir returns."""

    def __init__(self, proc: Process):
        self._proc = proc
        self._lines = _t.WatchLines()
        self._early: List[FilesystemEvent] = []
        while not self._lines.ready:
            c = proc.read()
            self._early += self._lines.feed(c.get("stdout") or "")
            if proc.done:
                raise _t.not_watched(c.get("stderr"))

    def get_new_events(self, request_timeout: Optional[float] = None) -> List[FilesystemEvent]:
        """What changed since the last call."""
        events, self._early = self._early, []
        while not self._proc.done:
            new = self._proc.read(wait_ms=0).get("stdout")
            if not new:
                break
            events += self._lines.feed(new)
        return events

    def stop(self, request_timeout: Optional[float] = None) -> None:
        _kill(self._proc)


class Filesystem:
    def __init__(self, sbx: _QrSandbox):
        self._s = sbx
        self._limit = getattr(sbx._client, "limit", None) or (lambda _: contextlib.nullcontext())

    def _run(self, cmd: str, user: Optional[str] = None) -> Dict[str, Any]:
        e = self._s.exec(_t.as_user(cmd, user))
        if e.get("exitCode") is None and _t.exit_code(e):
            raise SandboxException((e.get("stderr") or "").strip() or "The command did not finish")
        return e

    def _done(self, cmd: str, user: Optional[str] = None) -> Dict[str, Any]:
        """Runs it and raises what it said when it failed."""
        e = self._run(cmd, user)
        if e.get("exitCode"):
            why = (e.get("stderr") or "").strip() or f"exit code {e['exitCode']}"
            raise (FileNotFoundException if "No such file" in why else SandboxException)(why)
        return e

    @contextlib.contextmanager
    def _between(self) -> Iterator[str]:
        """A file of ours in between, for a path only another user can reach. Not in /tmp: even root can't write
        to someone else's file there."""
        tmp = f"{_HOME}/.qr/{uuid.uuid4().hex}"
        try:
            yield tmp
        finally:
            with contextlib.suppress(SandboxesError):
                self._s.files.remove(tmp)

    def read(
        self, path: str, format: str = "text", user: Optional[str] = None, request_timeout: Optional[float] = None, **_: Any
    ) -> Union[str, bytearray, Iterator[bytes]]:
        """format: "text", "bytes" (a bytearray) or "stream" (pieces of bytes)."""
        with self._limit(request_timeout):
            if _t.other_user(user):
                with self._between() as tmp:
                    self._s.files.write(tmp, b"")
                    self._done(f"cat -- {shlex.quote(path)} > {tmp}", user)
                    data = self._s.files.read(tmp)
            else:
                data = self._s.files.read(path)
        if format == "stream":
            return iter([data[i : i + 65536] for i in range(0, len(data), 65536)])
        return bytearray(data) if format == "bytes" else data.decode("utf-8", "replace")

    def write(
        self,
        path: Union[str, List[Dict[str, Any]]],
        data: Union[str, bytes, io.IOBase, None] = None,
        user: Optional[str] = None,
        request_timeout: Optional[float] = None,
        **_: Any,
    ) -> Union[WriteInfo, List[WriteInfo]]:
        """Writes a file, making the folders it is in. data: text, bytes or an open file."""
        if not isinstance(path, str):
            return self.write_files(path, user, request_timeout)
        read = getattr(data, "read", None)
        body: Any = read() if read else data if data is not None else b""
        with self._limit(request_timeout):
            if _t.other_user(user):
                full = _t.path_for(path, user)
                with self._between() as tmp:
                    self._s.files.write(tmp, body)
                    self._done(f"mkdir -p -- {shlex.quote(full.rsplit('/', 1)[0] or '/')} && cat {tmp} > {shlex.quote(full)}", user)
                r: Dict[str, Any] = {"path": full, "bytes": len(body.encode() if isinstance(body, str) else body)}
            else:
                r = self._s.files.write(path, body)
        return WriteInfo(name=_t.name_of(r["path"]), type=_t.FileType.FILE, path=r["path"], size=r.get("bytes", 0))

    def write_files(self, files: Sequence[Dict[str, Any]], user: Optional[str] = None, request_timeout: Optional[float] = None, **_: Any) -> List[WriteInfo]:
        """Writes several files: [{"path": ..., "data": ...}]."""
        return [self.write(f["path"], f["data"], user, request_timeout) for f in files]  # type: ignore[misc]

    def list(self, path: str, depth: Optional[int] = 1, user: Optional[str] = None, request_timeout: Optional[float] = None) -> List[EntryInfo]:
        """What is in a folder, and with depth in the folders inside it."""
        if depth is not None and depth < 1:
            raise InvalidArgumentException("depth should be at least one")
        out: List[EntryInfo] = []
        with self._limit(request_timeout):
            for e in self._s.files.list(path)["entries"]:
                found = _t.entry(e)
                out.append(found)
                if (depth or 1) > 1 and found.type == "dir":
                    out += self.list(found.path, (depth or 1) - 1)
        return out

    def exists(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> bool:
        return self._run(f"test -e {shlex.quote(path)}", user).get("exitCode") == 0

    def get_info(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> EntryInfo:
        """One file or folder, with its owner and permissions."""
        return _t.entry_from_stat(path, self._run(_t.stat_command(path), user))

    def make_dir(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> bool:
        """Makes a folder and the ones it is in. False when it was there already."""
        p = shlex.quote(path)
        e = self._run(f"[ ! -d {p} ] || exit 45; mkdir -p -- {p}", user)
        if e.get("exitCode") not in (0, 45):
            raise SandboxException((e.get("stderr") or "").strip() or f"could not make {path}")
        return e.get("exitCode") == 0

    def remove(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> None:
        """Removes a file, or a folder with everything in it."""
        if _t.other_user(user):
            self._done(f"rm -rf -- {shlex.quote(path)}", user)
            return
        with self._limit(request_timeout):
            self._s.files.remove(path)

    def rename(self, old_path: str, new_path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> EntryInfo:
        self._done(f"mv -- {shlex.quote(old_path)} {shlex.quote(new_path)}", user)
        return self.get_info(new_path, user)

    def watch_dir(
        self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None, recursive: bool = False, **_: Any
    ) -> WatchHandle:
        """Watches a folder: read what changed with the handle's get_new_events(). It looks twice a second and
        needs Python in the sandbox. A rename is a remove and a create."""
        return WatchHandle(self._s.spawn(_t.as_user(_t.watch_command(path, recursive), user)))


class SandboxPaginator(list):
    """Sandbox.list()'s answer: a list of SandboxInfo, which can also be read page by page as E2B's."""

    def __init__(self, items: List[Any], limit: Optional[int] = None):
        super().__init__(items)
        self.limit = limit
        self._at: Optional[int] = 0
        self.next_token: Optional[str] = None

    @property
    def has_next(self) -> bool:
        return self._at is not None

    def next_items(self, **_: Any) -> List[Any]:
        if self._at is None:
            raise SandboxException("No more items to fetch")
        page = self[self._at : self._at + self.limit if self.limit else None]
        end = self._at + len(page)
        self._at = end if end < len(self) else None
        return page


class _either:
    """A method that works on the class (with a sandbox id) and on an instance, like E2B's."""

    def __init__(self, cls_fn, inst_fn):
        self.cls_fn, self.inst_fn = cls_fn, inst_fn
        self.__doc__ = inst_fn.__doc__

    def __get__(self, obj, owner):
        return self.cls_fn.__get__(owner) if obj is None else self.inst_fn.__get__(obj)


class Sandbox:
    """An E2B-shaped sandbox. Sandbox() and Sandbox.create() both start one."""

    default_template: Optional[str] = None

    def __init__(
        self,
        template: Optional[str] = None,
        timeout: Optional[int] = None,
        metadata: Optional[Dict[str, str]] = None,
        envs: Optional[Dict[str, str]] = None,
        api_key: Optional[str] = None,
        domain: Optional[str] = None,
        allow_internet_access: Optional[bool] = None,
        quietrobot: Optional[Dict[str, Any]] = None,
        _sandbox: Optional[_QrSandbox] = None,
        **opts: Any,
    ):
        """quietrobot takes anything else our create() takes: region, egress, secrets, durable, volumes..."""
        if _sandbox is None:
            body = _t.create_options(
                template or self.default_template, timeout, metadata, envs, allow_internet_access, quietrobot=quietrobot, **opts
            )
            _sandbox = connect_client(api_key, domain).create(**body)
        #: Our own Sandbox, for everything E2B's doesn't have.
        self.raw = _sandbox
        self.commands = Commands(_sandbox)
        self.files = Filesystem(_sandbox)
        self.pty = Pty(_sandbox)
        self.git = _e2b_git.Git(self.commands)
        self._exposed: Dict[int, Any] = {}

    @classmethod
    def create(
        cls,
        template: Optional[str] = None,
        timeout: Optional[int] = None,
        metadata: Optional[Dict[str, str]] = None,
        envs: Optional[Dict[str, str]] = None,
        **opts: Any,
    ) -> "Sandbox":
        """Starts a sandbox. timeout is its life in seconds (default 300). Also takes allow_internet_access,
        network, lifecycle, volume_mounts, cpu_count, memory_mb, idempotency_key, api_key and quietrobot."""
        return cls(template, timeout, metadata, envs, **opts)

    beta_create = create

    @classmethod
    def _open(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None) -> _QrSandbox:
        return connect_client(api_key, domain).get(sandbox_id)

    def _connect_cls(cls, sandbox_id: str, timeout: Optional[int] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> "Sandbox":
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).connect(timeout)

    def _connect_inst(self, timeout: Optional[int] = None, **_: Any) -> "Sandbox":
        """The sandbox, running: a paused one is resumed. Raises SandboxNotFoundException for one that ended."""
        status = self.raw.refresh()["status"]
        if status in ("stopped", "error"):
            raise SandboxNotFoundException(f"Sandbox {self.raw.id} was not found: it is {'stopped' if status == 'stopped' else 'in an error state'}")
        if status not in ("running", "starting"):
            self.raw.resume()
        if timeout is not None:
            self.set_timeout(timeout)
        return self

    connect = _either(_connect_cls, _connect_inst)

    @classmethod
    def list(cls, query: Any = None, limit: Optional[int] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> SandboxPaginator:
        """The running and paused sandboxes, newest first; query narrows it by state or metadata."""
        c = connect_client(api_key, domain)
        return SandboxPaginator([_t.sandbox_info(s, c.preview_domain) for s in c.list(**_t.list_filters(query))], limit)

    @property
    def sandbox_id(self) -> str:
        return self.raw.id

    @property
    def sandbox_domain(self) -> str:
        return self.raw._client.preview_domain

    def _kill_cls(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> bool:
        try:
            cls._open(sandbox_id, api_key, domain).destroy()
            return True
        except SandboxNotFoundException:
            return False

    def _kill_inst(self, **_: Any) -> bool:
        """Ends the sandbox. False when there is none."""
        try:
            self.raw.destroy()
            return True
        except SandboxNotFoundException:
            return False

    kill = _either(_kill_cls, _kill_inst)

    def _set_timeout_cls(cls, sandbox_id: str, timeout: int, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> None:
        cls(_sandbox=cls._open(sandbox_id, api_key, domain)).set_timeout(timeout)

    def _set_timeout_inst(self, timeout: int, **_: Any) -> None:
        """The sandbox ends this many seconds from now."""
        self.raw.set_timeout(max(10, int(timeout)))

    set_timeout = _either(_set_timeout_cls, _set_timeout_inst)

    def _get_info_cls(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> SandboxInfo:
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).get_info()

    def _get_info_inst(self, **_: Any) -> SandboxInfo:
        """Its template, times, size and state."""
        return _t.sandbox_info(self.raw.refresh(), self.sandbox_domain)

    get_info = _either(_get_info_cls, _get_info_inst)

    def _get_metrics_cls(cls, sandbox_id: str, start: Any = None, end: Any = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> List[SandboxMetrics]:
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).get_metrics(start, end)

    def _get_metrics_inst(self, start: Any = None, end: Any = None, **_: Any) -> List[SandboxMetrics]:
        """CPU, memory and disk over time. start and end: datetimes with a time zone."""
        rows = _t.sandbox_metrics(self.raw.metrics(hours=168 if start else None), self.raw.info.get("diskGb"))
        return [m for m in rows if (not start or m.timestamp >= start) and (not end or m.timestamp <= end)]

    get_metrics = _either(_get_metrics_cls, _get_metrics_inst)

    def _pause_cls(cls, sandbox_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> bool:
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).pause()

    def _pause_inst(self, **_: Any) -> bool:
        """Pauses it, keeping memory, files and processes. Resume with connect()."""
        if _t.sandbox_state(self.raw.refresh()["status"]) == "paused":
            return False
        self.raw.pause()
        return True

    pause = beta_pause = _either(_pause_cls, _pause_inst)

    def _fork_cls(cls, sandbox_id: str, timeout: Optional[int] = None, count: Optional[int] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> List[Union["Sandbox", Exception]]:
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).fork(timeout, count)

    def _fork_inst(self, timeout: Optional[int] = None, count: Optional[int] = None, **_: Any) -> List[Union["Sandbox", Exception]]:
        """Running copies of it with its memory, programs and files, while it goes on. One entry for each of count
        (1 to 10, 1 unless given): a Sandbox, or the exception that says why that copy didn't start. timeout is the
        copies' life in seconds."""
        count = 1 if count is None else count
        if not 1 <= count <= 10:
            raise InvalidArgumentException("fork makes 1 to 10 copies at a time")
        r = self.raw.clone(count, timeout_sec=None if timeout is None else max(10, int(timeout)))
        failed = [_t.translate(SandboxesError({"busy": 503, "rate_limited": 429}.get(e["code"], 500), e["code"], e["message"])) for e in r["errors"]]
        return [*(type(self)(_sandbox=s) for s in r["sandboxes"]), *failed]

    fork = _either(_fork_cls, _fork_inst)

    def _create_snapshot_cls(cls, sandbox_id: str, name: Optional[str] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> SnapshotInfo:
        return cls(_sandbox=cls._open(sandbox_id, api_key, domain)).create_snapshot(name)

    def _create_snapshot_inst(self, name: Optional[str] = None, **_: Any) -> SnapshotInfo:
        """Saves the files as they are now. Sandbox.create(snapshot.snapshot_id) starts from them."""
        return _t.snapshot_info(self.raw.snapshot(name))

    create_snapshot = _either(_create_snapshot_cls, _create_snapshot_inst)

    def _list_snapshots_cls(cls, sandbox_id: Optional[str] = None, limit: Optional[int] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> SandboxPaginator:
        rows = connect_client(api_key, domain).snapshots()
        return SandboxPaginator([_t.snapshot_info(s) for s in rows if s.get("kind") != "memory" and (not sandbox_id or s.get("sourceSandboxId") == sandbox_id)], limit)

    def _list_snapshots_inst(self, limit: Optional[int] = None, **_: Any) -> SandboxPaginator:
        """This sandbox's snapshots."""
        rows = self.raw._client.snapshots()
        return SandboxPaginator([_t.snapshot_info(s) for s in rows if s.get("kind") != "memory" and s.get("sourceSandboxId") == self.sandbox_id], limit)

    list_snapshots = _either(_list_snapshots_cls, _list_snapshots_inst)

    @classmethod
    def delete_snapshot(cls, snapshot_id: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> bool:
        """False when there is none."""
        try:
            connect_client(api_key, domain).delete_snapshot(snapshot_id)
            return True
        except _t.NotFoundException:
            return False

    def update_network(self, network: Dict[str, Any], **_: Any) -> None:
        """Changes which hosts it can reach: allow_out, deny_out and allow_internet_access."""
        rules = _t._egress(None, network) or {"mode": "open"}
        self.raw.set_egress(rules["mode"], rules.get("allow", []), rules.get("deny", []))

    def get_host(self, port: int) -> str:
        """The preview host for a port: f"{port}-{id}.quietrobot.dev". The first
        call exposes the port publicly; call expose_port() to make it private. A port that is already shared
        stays as it is, private ones too."""
        if port not in self._exposed:
            # This or another program may have made it private.
            shared = next((p for p in self.raw.ports.list() if p["port"] == port and not p.get("expired")), None)
            self._exposed[port] = shared or self.raw.ports.expose(port, "public")
        return self.raw.host(port)

    def download_url(self, path: str, user: Optional[str] = None, use_signature_expiration: Optional[int] = None) -> str:
        """A link that downloads the file with no API key. use_signature_expiration is in seconds, 7 days at most.
        E2B's lasts as long as the sandbox when you leave it out; ours lasts a day."""
        return self._file_url(path, "read", user, use_signature_expiration)

    def upload_url(self, path: Optional[str] = None, user: Optional[str] = None, use_signature_expiration: Optional[int] = None) -> str:
        """A link that uploads the file with no API key: POST it as multipart/form-data, or PUT its bytes. With no
        path, a form's file goes in the home folder under its own name. It lasts a day unless
        use_signature_expiration says how many seconds, 7 days at most."""
        return self._file_url(path or "./", "write", user, use_signature_expiration)

    def _file_url(self, path: str, access: str, user: Optional[str], seconds: Optional[int]) -> str:
        if _t.other_user(user):
            raise _t.InvalidArgumentException("A file link reads and writes as the sandbox's own user, not as " + str(user))
        with _t.our_errors():
            return self.raw.files.link(path, access, **_t.link_expiry(seconds))["url"]

    def expose_port(self, port: int, access: str = "public") -> Dict[str, Any]:
        """Exposes a port and returns {"port", "access", "url", "shareUrl", "token"}."""
        self._exposed[port] = p = self.raw.ports.expose(port, access)
        return p

    def is_running(self, request_timeout: Optional[float] = None) -> bool:
        return self.raw.refresh()["status"] == "running"

    def create_code_context(self, cwd: Optional[str] = None, language: Optional[str] = None, request_timeout: Optional[float] = None) -> Context:
        """A Python kernel of its own, starting in the folder cwd: cells run with run_code(context=...) share
        variables with each other only."""
        _t.context_language(language)
        with _t.our_errors():
            c = self.raw.create_code_context(cwd=cwd)
        return Context(c["id"], cwd=c["cwd"])

    def list_code_contexts(self) -> List[Context]:
        with _t.our_errors():
            return [Context(c["id"], cwd=c["cwd"]) for c in self.raw.code_contexts()]

    def restart_code_context(self, context: Union[Context, str]) -> None:
        """Clears a context's variables and ends a cell still running in it."""
        with _t.our_errors():
            self.raw.restart_code(_t.context_id(context))

    def remove_code_context(self, context: Union[Context, str]) -> None:
        """Ends a context and what its cells started."""
        with _t.our_errors():
            self.raw.remove_code_context(_t.context_id(context))

    def run_code(
        self,
        code: str,
        language: Optional[str] = None,
        context: Union[Context, str, None] = None,
        on_stdout: Optional[Callable[[OutputMessage], None]] = None,
        on_stderr: Optional[Callable[[OutputMessage], None]] = None,
        on_result: Optional[Callable[[Result], None]] = None,
        on_error: Optional[Callable[[ExecutionError], None]] = None,
        envs: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        request_timeout: Optional[float] = None,
    ) -> Execution:
        """Runs Python in a kernel that keeps variables between calls, like a notebook. context: one of
        create_code_context()'s kernels, instead of the sandbox's own.

        language "javascript", "typescript" or "bash" runs the code as a script instead: nothing is kept
        between calls, and only what it prints comes back. timeout is in seconds (default 300, 0 for the most there is: an hour); a cell that
        runs past it raises TimeoutException. The callbacks are called once the cell has ended."""
        if context is not None and language:
            raise InvalidArgumentException("Give run_code a context or a language, not both")
        limit = 300 if timeout is None else timeout or 3600
        command = _t.script_command(language)
        if command:
            x = _t.script_execution(self.raw.exec(command, stdin=code, env=envs, timeout_ms=int(limit * 1000), sudo="auto"), limit)
        else:
            with _t.our_errors():
                r = self.raw.run_code(code, env=envs, timeout_ms=int(limit * 1000), context=None if context is None else _t.context_id(context))
            x = _t.cell_execution(r, limit)
        for callback, items in _callbacks(x, on_stdout, on_stderr, on_result, on_error):
            for item in items:
                callback(item)
        return x

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        with contextlib.suppress(SandboxesError):
            self.kill()


def _callbacks(x: Execution, on_stdout, on_stderr, on_result, on_error) -> List[Tuple[Any, List[Any]]]:
    pairs: List[Tuple[Any, List[Any]]] = [
        (on_stdout, [OutputMessage(line) for line in x.logs.stdout]),
        (on_stderr, [OutputMessage(line, error=True) for line in x.logs.stderr]),
        (on_result, x.results),
        (on_error, [x.error] if x.error else []),
    ]
    return [(callback, items) for callback, items in pairs if callback]


from ._e2b_async import AsyncCommandHandle, AsyncGit, AsyncSandbox, AsyncSandboxPaginator, AsyncTemplate, AsyncWatchHandle  # noqa: E402 (it builds on the classes above)
