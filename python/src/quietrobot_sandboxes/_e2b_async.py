"""AsyncSandbox: the E2B-compatible layer to await. Import it from quietrobot_sandboxes.e2b.

Each call runs the sync layer's one in a thread (see _threads). A running command is read from the event loop,
one request at a time, so waiting for it holds a thread only while a request is out."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Union

from . import _e2b_types as _t
from . import _e2b_git, _threads, e2b
from ._e2b_types import CommandResult, Context, EntryInfo, Execution, FilesystemEvent, ProcessInfo, PtySize, SandboxesError, SandboxException, WriteInfo
from ._e2b_template import BuildInfo, Template, TemplateBase, TemplateBuildStatusResponse
from .client import Process, Terminal
from .client import Sandbox as _QrSandbox

_run = _threads.run


class AsyncCommandHandle:
    """A running command. Its output is read from the start: the callbacks run as it arrives, and wait() gives
    the result."""

    def __init__(self, proc: Process, on_stdout=None, on_stderr=None, on_pty=None, limit: Optional[float] = None):
        self._proc = proc
        self._limit = limit
        self._callbacks = {"stdout": on_stdout, "stderr": on_stderr, "pty": on_pty}
        self.stdout = ""
        self.stderr = ""
        self._reading = asyncio.create_task(self._read())
        # A handle nobody waits for must not log "exception was never retrieved".
        self._reading.add_done_callback(lambda t: t.cancelled() or t.exception())

    async def _read(self) -> Dict[str, Any]:
        while not self._proc.done:
            began = time.monotonic()
            c = await _run(self._proc.read)
            out, err = c.get("stdout"), c.get("stderr")
            if out:
                self.stdout += out
                pty = isinstance(self._proc, Terminal)
                await self._tell("pty" if pty else "stdout", out.encode() if pty else out)
            if err:
                self.stderr += err
                await self._tell("stderr", err)
            # A paused sandbox answers at once with nothing new.
            if not out and not err and not c.get("done") and time.monotonic() - began < 1:
                await asyncio.sleep(1)
        # Everything is read, so this only waits for how it ended.
        return await _run(self._proc.wait)

    async def _tell(self, stream: str, data: Any) -> None:
        if self._callbacks[stream]:
            await _threads.call(self._callbacks[stream], data)

    @property
    def pid(self) -> str:
        """Pass it to commands.connect, kill or send_stdin. A string here."""
        return self._proc.id

    @property
    def exit_code(self) -> Optional[int]:
        return self._proc.exit_code if self._proc.done else None

    @property
    def error(self) -> Optional[str]:
        if not self._reading.done() or self._reading.cancelled() or self._reading.exception():
            return None
        return (self.stderr or "Command failed") if self._reading.result()["status"] == "failed" else None

    async def wait(self) -> CommandResult:
        """Waits for the end. Raises CommandExitException for a non-zero exit code."""
        try:
            # Shielded: a wait() given up on leaves the command, and its output, going.
            end = await asyncio.shield(self._reading)
        except asyncio.CancelledError:
            if self._reading.cancelled():
                raise SandboxException("The command was disconnected") from None
            raise
        return _t.command_result(dict(end, stdout=self.stdout, stderr=self.stderr), self._limit)

    async def send_stdin(self, data: Union[str, bytes], request_timeout: Optional[float] = None) -> None:
        await _run(self._proc.send_stdin, e2b._text(data))

    async def close_stdin(self, request_timeout: Optional[float] = None) -> None:
        await _run(self._proc.close_stdin)

    async def kill(self) -> bool:
        return await _run(e2b._kill, self._proc)

    async def disconnect(self) -> None:
        """Stops reading output; the command keeps running."""
        self._reading.cancel()


class _AsyncProcesses:
    def __init__(self, sbx: _QrSandbox):
        self._s = sbx
        self._sync = e2b._Processes(sbx)

    async def kill(self, pid: str, request_timeout: Optional[float] = None) -> bool:
        return await _run(self._sync.kill, pid)

    async def send_stdin(self, pid: str, data: Union[str, bytes], request_timeout: Optional[float] = None) -> None:
        await _run(self._sync.send_stdin, pid, data)


class AsyncCommands(_AsyncProcesses):
    def __init__(self, sbx: _QrSandbox):
        super().__init__(sbx)
        self._commands = e2b.Commands(sbx)

    async def run(
        self,
        cmd: str,
        background: Optional[bool] = None,
        envs: Optional[Dict[str, str]] = None,
        user: Optional[str] = None,
        cwd: Optional[str] = None,
        on_stdout: Any = None,
        on_stderr: Any = None,
        stdin: Optional[bool] = None,
        timeout: Optional[float] = 60,
        request_timeout: Optional[float] = None,
        *,
        retain_output: bool = True,
        shell: Optional[Sequence[str]] = None,
    ) -> Union[CommandResult, AsyncCommandHandle]:
        """Runs a shell command and returns its result, or an AsyncCommandHandle with background=True.

        timeout is in seconds (default 60; 0 or None: no limit). A command that runs past it raises
        TimeoutException, and one that exits with a non-zero code CommandExitException. user="root" runs it with
        sudo. The callbacks may be async."""
        if not (background or stdin or on_stdout or on_stderr) and timeout and timeout <= 300:
            return await _run(self._commands.run, cmd, envs=envs, user=user, cwd=cwd, timeout=timeout, shell=shell)
        p = await _run(
            self._s.spawn, _t.as_user(cmd, user, shell, cwd), cwd=None if _t.other_user(user) else cwd, env=envs, timeout_ms=int(timeout * 1000) if timeout else 0, interactive=bool(stdin), sudo="auto"
        )
        h = AsyncCommandHandle(p, on_stdout, on_stderr, limit=timeout)
        if background:
            return h
        try:
            return await h.wait()
        finally:
            await h.disconnect()

    async def connect(
        self, pid: str, timeout: Optional[float] = 60, request_timeout: Optional[float] = None, on_stdout: Any = None, on_stderr: Any = None, **_: Any
    ) -> AsyncCommandHandle:
        """A command started earlier, by its pid."""
        return AsyncCommandHandle(await _run(self._s.process, pid), on_stdout, on_stderr)

    async def close_stdin(self, pid: str, request_timeout: Optional[float] = None) -> None:
        await _run(self._commands.close_stdin, pid)

    async def list(self, request_timeout: Optional[float] = None) -> List[ProcessInfo]:
        """The commands running now."""
        return await _run(self._commands.list)


class AsyncPty(_AsyncProcesses):
    """Terminals: sandbox.pty."""

    def __init__(self, sbx: _QrSandbox):
        super().__init__(sbx)
        self._pty = e2b.Pty(sbx)

    async def create(
        self,
        size: PtySize,
        on_data: Any = None,
        user: Optional[str] = None,
        cwd: Optional[str] = None,
        envs: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = 60,
        request_timeout: Optional[float] = None,
    ) -> AsyncCommandHandle:
        """Opens a shell; on_data gets its output as bytes. It runs until it exits or you kill it; timeout is
        accepted and not used."""
        h = await _run(self._pty.create, size, user, cwd, envs)
        return AsyncCommandHandle(h._proc, on_pty=on_data)

    async def connect(self, pid: str, on_data: Any = None, timeout: Optional[float] = 60, request_timeout: Optional[float] = None) -> AsyncCommandHandle:
        return AsyncCommandHandle(await _run(self._pty._terminal, pid), on_pty=on_data)

    async def resize(self, pid: str, size: PtySize, request_timeout: Optional[float] = None) -> None:
        await _run(self._pty.resize, pid, size)


class AsyncWatchHandle:
    """What files.watch_dir returns: the callback runs for each change until stop()."""

    def __init__(self, proc: Process, on_event: Any, on_exit: Any = None):
        self._proc = proc
        self._on_event, self._on_exit = on_event, on_exit
        self._stopped = self._telling = False
        self._ready = asyncio.get_running_loop().create_future()
        self._reading = asyncio.create_task(self._read())

    async def _read(self) -> None:
        lines, error = _t.WatchLines(), None
        try:
            while not self._proc.done:
                c = await _run(self._proc.read)
                events: List[FilesystemEvent] = lines.feed(c.get("stdout") or "")
                if lines.ready and not self._ready.done():
                    self._ready.set_result(None)
                for event in events:
                    self._telling = True
                    try:
                        await _threads.call(self._on_event, event)
                    finally:
                        self._telling = False
                    if self._stopped:
                        return
                if self._proc.done and not lines.ready:
                    error = _t.not_watched(c.get("stderr"))
        except Exception as e:  # noqa: BLE001 (on_exit is told)
            error = e
        if not self._ready.done():
            self._ready.set_exception(error or _t.not_watched(None))
        elif self._on_exit:
            await _threads.call(self._on_exit, error)

    async def stop(self) -> None:
        """Ends the watching. on_event may call it: a call that is under way is finished, and is the last one."""
        self._stopped = True
        if not self._telling:
            self._reading.cancel()
        await _run(e2b._kill, self._proc)


async def _pieces(data: Any) -> AsyncIterator[bytes]:
    for piece in data:
        yield piece


class AsyncFilesystem:
    def __init__(self, sbx: _QrSandbox):
        self._s = sbx
        self._files = e2b.Filesystem(sbx)

    async def read(
        self, path: str, format: str = "text", user: Optional[str] = None, request_timeout: Optional[float] = None, **_: Any
    ) -> Union[str, bytearray, AsyncIterator[bytes]]:
        """format: "text", "bytes" (a bytearray) or "stream" (pieces of bytes, with async for)."""
        data = await _run(self._files.read, path, format, user, request_timeout)
        return _pieces(data) if format == "stream" else data  # type: ignore[return-value]

    async def write(
        self, path: Union[str, List[Dict[str, Any]]], data: Any = None, user: Optional[str] = None, request_timeout: Optional[float] = None, **_: Any
    ) -> Union[WriteInfo, List[WriteInfo]]:
        """Writes a file, making the folders it is in. data: text, bytes or an open file."""
        return await _run(self._files.write, path, data, user, request_timeout)

    async def write_files(self, files: Sequence[Dict[str, Any]], user: Optional[str] = None, request_timeout: Optional[float] = None, **_: Any) -> List[WriteInfo]:
        """Writes several files: [{"path": ..., "data": ...}]."""
        return await _run(self._files.write_files, files, user, request_timeout)

    async def list(self, path: str, depth: Optional[int] = 1, user: Optional[str] = None, request_timeout: Optional[float] = None) -> List[EntryInfo]:
        """What is in a folder, and with depth in the folders inside it."""
        return await _run(self._files.list, path, depth, user, request_timeout)

    async def exists(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> bool:
        return await _run(self._files.exists, path, user, request_timeout)

    async def get_info(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> EntryInfo:
        """One file or folder, with its owner and permissions."""
        return await _run(self._files.get_info, path, user, request_timeout)

    async def make_dir(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> bool:
        """Makes a folder and the ones it is in. False when it was there already."""
        return await _run(self._files.make_dir, path, user, request_timeout)

    async def remove(self, path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> None:
        """Removes a file, or a folder with everything in it."""
        await _run(self._files.remove, path, user, request_timeout)

    async def rename(self, old_path: str, new_path: str, user: Optional[str] = None, request_timeout: Optional[float] = None) -> EntryInfo:
        return await _run(self._files.rename, old_path, new_path, user, request_timeout)

    async def watch_dir(
        self,
        path: str,
        on_event: Any,
        on_exit: Any = None,
        user: Optional[str] = None,
        request_timeout: Optional[float] = None,
        timeout: Optional[float] = 60,
        recursive: bool = False,
        **_: Any,
    ) -> AsyncWatchHandle:
        """Calls on_event for each change in a folder, until stop() or timeout seconds (0: no limit). It looks
        twice a second and needs Python in the sandbox. A rename is a remove and a create."""
        p = await _run(self._s.spawn, _t.as_user(_t.watch_command(path, recursive), user), timeout_ms=int(timeout * 1000) if timeout else 0)
        h = AsyncWatchHandle(p, on_event, on_exit)
        await h._ready
        return h


class AsyncGit:
    """Git in the sandbox: sandbox.git. The same calls as Git, to await."""

    def __init__(self, git: _e2b_git.Git):
        self._git = git


def _awaited(fn: Any) -> Any:
    @functools.wraps(fn)
    async def call(self: AsyncGit, *args: Any, **kwargs: Any) -> Any:
        return await _run(fn, self._git, *args, **kwargs)

    return call


for _name, _fn in vars(_e2b_git.Git).items():
    if not _name.startswith("_"):
        setattr(AsyncGit, _name, _awaited(_fn))


class AsyncSandboxPaginator:
    """AsyncSandbox.list()'s answer: await next_items() while has_next."""

    def __init__(self, fetch: Any, limit: Optional[int] = None):
        self._fetch, self._limit = fetch, limit
        self._rows: Optional[e2b.SandboxPaginator] = None
        self.next_token: Optional[str] = None

    @property
    def has_next(self) -> bool:
        return self._rows is None or self._rows.has_next

    async def next_items(self, **_: Any) -> List[Any]:
        if self._rows is None:
            self._rows = await _run(self._fetch, limit=self._limit)
        return self._rows.next_items()


class _on_class_or_sandbox:
    """An async call of the sync Sandbox, on the class with a sandbox id or on a sandbox."""

    def __init__(self, name: str):
        self._name = name
        self.__doc__ = e2b.Sandbox.__dict__[name].__doc__

    def __get__(self, obj: Any, owner: Any) -> Any:
        fn = getattr(e2b.Sandbox if obj is None else obj._sync, self._name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await _run(fn, *args, **kwargs)

        call.__name__, call.__doc__ = self._name, self.__doc__
        return call


class AsyncSandbox:
    """An E2B-shaped sandbox to await. Start one with `await AsyncSandbox.create()`."""

    default_template: Optional[str] = None

    def __init__(self, _sync: Optional[e2b.Sandbox] = None, **_: Any):
        if not isinstance(_sync, e2b.Sandbox):
            raise SandboxException("Use `await AsyncSandbox.create()` to start a sandbox")
        self._sync = _sync
        #: Our own Sandbox (its calls block), for everything E2B's doesn't have.
        self.raw = _sync.raw
        self.commands = AsyncCommands(self.raw)
        self.files = AsyncFilesystem(self.raw)
        self.pty = AsyncPty(self.raw)
        self.git = AsyncGit(_sync.git)

    @classmethod
    async def create(
        cls,
        template: Optional[str] = None,
        timeout: Optional[int] = None,
        metadata: Optional[Dict[str, str]] = None,
        envs: Optional[Dict[str, str]] = None,
        **opts: Any,
    ) -> "AsyncSandbox":
        """Starts a sandbox. timeout is its life in seconds (default 300). Also takes allow_internet_access,
        network, lifecycle, volume_mounts, cpu_count, memory_mb, idempotency_key, api_key and quietrobot."""
        return cls(await _run(e2b.Sandbox, template or cls.default_template, timeout, metadata, envs, **opts))

    beta_create = create

    async def _connect_cls(cls, sandbox_id: str, timeout: Optional[int] = None, **opts: Any) -> "AsyncSandbox":
        return cls(await _run(e2b.Sandbox.connect, sandbox_id, timeout, **opts))

    async def _connect_inst(self, timeout: Optional[int] = None, **_: Any) -> "AsyncSandbox":
        """The sandbox, running: a paused one is resumed. Raises SandboxNotFoundException for one that ended."""
        await _run(self._sync.connect, timeout)
        return self

    connect = e2b._either(_connect_cls, _connect_inst)

    @classmethod
    def list(cls, query: Any = None, limit: Optional[int] = None, **opts: Any) -> AsyncSandboxPaginator:
        """The running and paused sandboxes, newest first; query narrows it by state or metadata. Not awaited:
        await next_items() on what it returns."""
        return AsyncSandboxPaginator(lambda limit: e2b.Sandbox.list(query, limit, **opts), limit)

    kill = _on_class_or_sandbox("kill")
    set_timeout = _on_class_or_sandbox("set_timeout")
    get_info = _on_class_or_sandbox("get_info")
    get_metrics = _on_class_or_sandbox("get_metrics")
    pause = beta_pause = _on_class_or_sandbox("pause")
    create_snapshot = _on_class_or_sandbox("create_snapshot")

    async def _fork_cls(cls, sandbox_id: str, timeout: Optional[int] = None, count: Optional[int] = None, **opts: Any) -> List[Union["AsyncSandbox", Exception]]:
        return cls._copies(await _run(e2b.Sandbox.fork, sandbox_id, timeout, count, **opts))

    async def _fork_inst(self, timeout: Optional[int] = None, count: Optional[int] = None, **_: Any) -> List[Union["AsyncSandbox", Exception]]:
        """Running copies of it with its memory, programs and files, while it goes on. See Sandbox.fork."""
        return self._copies(await _run(self._sync.fork, timeout, count))

    @classmethod
    def _copies(cls, forks: List[Any]) -> List[Any]:
        return [f if isinstance(f, Exception) else cls(f) for f in forks]

    fork = e2b._either(_fork_cls, _fork_inst)

    def _list_snapshots_cls(cls, sandbox_id: Optional[str] = None, limit: Optional[int] = None, **opts: Any) -> AsyncSandboxPaginator:
        return AsyncSandboxPaginator(lambda limit: e2b.Sandbox.list_snapshots(sandbox_id, limit, **opts), limit)

    def _list_snapshots_inst(self, limit: Optional[int] = None, **_: Any) -> AsyncSandboxPaginator:
        """This sandbox's snapshots. Not awaited: await next_items() on what it returns."""
        return AsyncSandboxPaginator(self._sync.list_snapshots, limit)

    list_snapshots = e2b._either(_list_snapshots_cls, _list_snapshots_inst)

    @classmethod
    async def delete_snapshot(cls, snapshot_id: str, **opts: Any) -> bool:
        """False when there is none."""
        return await _run(e2b.Sandbox.delete_snapshot, snapshot_id, **opts)

    @property
    def sandbox_id(self) -> str:
        return self.raw.id

    @property
    def sandbox_domain(self) -> str:
        return self._sync.sandbox_domain

    async def is_running(self, request_timeout: Optional[float] = None) -> bool:
        return await _run(self._sync.is_running)

    async def update_network(self, network: Dict[str, Any], **_: Any) -> None:
        """Changes which hosts it can reach: allow_out, deny_out and allow_internet_access."""
        await _run(self._sync.update_network, network)

    def get_host(self, port: int) -> str:
        """The preview host for a port. Like E2B's this isn't awaited, so the first call for a port blocks
        for a few short requests: it makes the port public, unless it is shared already. `await expose_port(port)` before it avoids that."""
        return self._sync.get_host(port)

    def download_url(self, path: str, user: Optional[str] = None, use_signature_expiration: Optional[int] = None) -> str:
        """A link that downloads the file with no API key. Like E2B's this isn't awaited, so it blocks for one
        short request. `await asyncio.to_thread(sbx.download_url, path)` doesn't."""
        return self._sync.download_url(path, user, use_signature_expiration)

    def upload_url(self, path: Optional[str] = None, user: Optional[str] = None, use_signature_expiration: Optional[int] = None) -> str:
        """A link that uploads the file with no API key. Like E2B's this isn't awaited: see download_url."""
        return self._sync.upload_url(path, user, use_signature_expiration)

    async def expose_port(self, port: int, access: str = "public") -> Dict[str, Any]:
        """Exposes a port and returns {"port", "access", "url", "shareUrl", "token"}."""
        return await _run(self._sync.expose_port, port, access)

    async def create_code_context(self, cwd: Optional[str] = None, language: Optional[str] = None, request_timeout: Optional[float] = None) -> Context:
        """A Python kernel of its own, for run_code(context=...). See Sandbox.create_code_context."""
        return await _run(self._sync.create_code_context, cwd, language)

    async def list_code_contexts(self) -> List[Context]:
        return await _run(self._sync.list_code_contexts)

    async def restart_code_context(self, context: Union[Context, str]) -> None:
        """Clears a context's variables and ends a cell still running in it."""
        await _run(self._sync.restart_code_context, context)

    async def remove_code_context(self, context: Union[Context, str]) -> None:
        """Ends a context and what its cells started."""
        await _run(self._sync.remove_code_context, context)

    async def run_code(
        self,
        code: str,
        language: Optional[str] = None,
        context: Union[Context, str, None] = None,
        on_stdout: Any = None,
        on_stderr: Any = None,
        on_result: Any = None,
        on_error: Any = None,
        envs: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        request_timeout: Optional[float] = None,
    ) -> Execution:
        """Runs Python in a kernel that keeps variables between calls, like a notebook. See Sandbox.run_code.
        The callbacks may be async."""
        x = await _run(self._sync.run_code, code, language, context, envs=envs, timeout=timeout)
        for callback, items in e2b._callbacks(x, on_stdout, on_stderr, on_result, on_error):
            for item in items:
                await _threads.call(callback, item)
        return x

    async def __aenter__(self) -> "AsyncSandbox":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        with contextlib.suppress(SandboxesError):
            await _run(self._sync.kill)


class AsyncTemplate(TemplateBase):
    """Template, with the calls that reach the network to await. on_build_logs may be async."""

    @staticmethod
    async def _call(method: Any, *args: Any, on_build_logs: Any = None, **opts: Any) -> Any:
        return await _run(method, *args, on_build_logs=_threads.callback(on_build_logs), **opts)

    @classmethod
    async def build(cls, template: TemplateBase, name: Optional[str] = None, **opts: Any) -> BuildInfo:
        """See Template.build."""
        return await cls._call(Template.build, template, name, **opts)

    @classmethod
    async def build_in_background(cls, template: TemplateBase, name: Optional[str] = None, **opts: Any) -> BuildInfo:
        return await cls._call(Template.build_in_background, template, name, **opts)

    @classmethod
    async def get_build_status(cls, build_info: BuildInfo, logs_offset: Optional[int] = None, **opts: Any) -> TemplateBuildStatusResponse:
        return await _run(Template.get_build_status, build_info, logs_offset, **opts)

    @classmethod
    async def exists(cls, name: str, **opts: Any) -> bool:
        return await _run(Template.exists, name, **opts)

    alias_exists = exists

    @classmethod
    async def delete(cls, name: str, **opts: Any) -> None:
        await _run(Template.delete, name, **opts)
