"""The shapes the E2B-compatible layer shares between its sync and async halves: errors with E2B's
names, results, entries, and how E2B's options map to ours. Import them from quietrobot_sandboxes.e2b."""

from __future__ import annotations

import contextlib
import datetime as dt
import json as _json
import os
import re
import shlex
import socket
import threading
import time
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Union

from .client import HOME, CommandDeniedError, Sandboxes, SandboxesError

ALL_TRAFFIC = "0.0.0.0/0"


# -- errors ------------------------------------------------------------------


class _E2BError(SandboxesError):
    """Ours underneath: status, code, message and retry_after are set, so code written for either SDK can catch it."""

    _status = 0
    _code = "sandbox_error"

    def __init__(self, *args: Any, status_code: Optional[int] = None, code: Optional[str] = None, retry_after: Optional[int] = None):
        # By name: CommandDeniedException has a second parent with a constructor of its own.
        SandboxesError.__init__(self, status_code or self._status, code or self._code, str(args[0]) if args else "", retry_after)

    @property
    def status_code(self) -> Optional[int]:
        return self.status or None


class SandboxException(_E2BError):
    """The base of the errors a sandbox call raises."""


class TimeoutException(SandboxException):
    """A command, a cell or a request ran past its time limit."""

    _status, _code = 408, "timeout"


class InvalidArgumentException(SandboxException):
    _status, _code = 400, "invalid_request"


class NotEnoughSpaceException(SandboxException):
    _status, _code = 507, "no_space"


class NotFoundException(SandboxException):
    _status, _code = 404, "not_found"


class FileNotFoundException(NotFoundException):
    pass


class SandboxNotFoundException(NotFoundException):
    pass


class SandboxNotRunningException(TimeoutException):
    """The sandbox was stopped, paused or reached its time limit."""

    _status, _code = 409, "not_running"


class SandboxUnreachableException(TimeoutException):
    _status, _code = 502, "unreachable"


class TemplateException(SandboxException):
    pass


class TemplateNotFoundException(TemplateException, NotFoundException):
    _status, _code = 404, "template_not_found"


class RateLimitException(SandboxException):
    _status, _code = 429, "rate_limited"


class AuthenticationException(_E2BError):
    """The API key is missing or wrong. Like E2B's, not a SandboxException."""

    _status, _code = 401, "unauthorized"


class ServiceBusyException(_E2BError):
    """No room right now; try again shortly. Like E2B's, not a SandboxException."""

    _status, _code = 503, "busy"


class CommandDeniedException(SandboxException, CommandDeniedError):
    """A person denied the command. Ours: E2B has no approvals."""

    def __init__(self, denied: CommandDeniedError):
        SandboxException.__init__(self, denied.message, status_code=403, code="denied")
        self.execution = denied.execution


def translate(e: SandboxesError) -> SandboxesError:
    """One of our API errors as the E2B error a caller would look for."""
    if isinstance(e, _E2BError):
        return e
    if isinstance(e, CommandDeniedError):
        return CommandDeniedException(e)
    text = e.message
    if e.status == 401:
        kind: Any = AuthenticationException
    elif e.status == 404:
        kind = FileNotFoundException if e.code in ("file_error", "agent_error") else SandboxNotFoundException if e.code == "not_found" else NotFoundException
    elif e.code == "not_running":
        kind = SandboxNotRunningException
    elif e.status == 429:
        kind = RateLimitException
    elif e.status == 503:
        kind = ServiceBusyException
    elif e.status == 408:
        kind = TimeoutException
    elif "no space left" in text.lower():
        kind = NotEnoughSpaceException
    elif e.status == 400 and text.startswith("Unknown template"):
        kind = TemplateNotFoundException
        text += ". E2B's own templates and the ones you built there aren't here: build yours at https://quietrobot.ai/docs/sandboxes/templates"
    elif e.status == 400:
        kind = InvalidArgumentException
    else:
        kind = SandboxException
    return kind(text, status_code=e.status, code=e.code, retry_after=e.retry_after)


@contextlib.contextmanager
def our_errors() -> Iterator[None]:
    """For the errors our own Sandbox raises without asking the API, which Client doesn't see."""
    try:
        yield
    except _E2BError:
        raise
    except SandboxesError as e:
        raise translate(e) from e


class Client(Sandboxes):
    """Our client, raising E2B's errors and taking a request_timeout for the calls made inside limit()."""

    _limits = threading.local()

    @contextlib.contextmanager
    def limit(self, request_timeout: Optional[float]) -> Iterator[None]:
        before = getattr(self._limits, "seconds", None)
        self._limits.seconds = request_timeout or before
        try:
            yield
        finally:
            self._limits.seconds = before

    def request(self, method: str, path: str, body: Any = None, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", getattr(self._limits, "seconds", None))
        try:
            return super().request(method, path, body, *args, **kwargs)
        except SandboxesError as e:
            raise translate(e) from e
        except socket.timeout as e:
            raise TimeoutException("Request timed out. The 'request_timeout' option can be used to increase this timeout") from e

    def _settle(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return super()._settle(*args, **kwargs)
        except SandboxesError as e:
            raise translate(e) from e


def connect_client(api_key: Optional[str] = None, domain: Optional[str] = None) -> Client:
    """A client from E2B's options. An E2B key or address is passed over for ours, so an app that still
    sets E2B_API_KEY and passes it along works once QR_API_KEY is set. An address given with an E2B key is
    where that key belongs, such as a self-hosted E2B: ours never goes there."""
    if api_key and api_key.startswith("e2b_"):
        domain = None
    if not api_key or api_key.startswith("e2b_"):
        given, other = api_key, os.environ.get("E2B_API_KEY", "")
        api_key = os.environ.get("QR_API_KEY") or (other if other.startswith("qr_") else None)
        if given and not api_key:
            raise AuthenticationException("That is an E2B key. Set QR_API_KEY, or pass a Quiet Robot key: https://quietrobot.ai/app/dashboard/keys")
    if domain and domain.split("://")[-1].split("/")[0].split(":")[0].endswith(("e2b.dev", "e2b.app")):
        domain = None
    try:
        return Client(api_key=api_key, base_url=domain if not domain or "://" in domain else f"https://{domain}")
    except ValueError as e:
        if "API key" not in str(e):
            raise
        raise AuthenticationException(str(e)) from e


# -- options -----------------------------------------------------------------

#: E2B's own template names, and the one of ours that has the same tools.
TEMPLATES = {"code-interpreter-v1": "code-interpreter", "code-interpreter-beta": "code-interpreter", "ubuntu:24.04": "ubuntu:24.04", "ubuntu-24.04": "ubuntu-24.04"}


def own_template(name: str) -> str:
    """The name one of your own templates has here for the name E2B knew it by: lowercase letters, digits and dashes.
    my_template:v2 is my-template-v2. A name that is allowed here stays as it is, such as my--app."""
    if re.fullmatch(r"tpl_.*|[a-z][a-z0-9-]{1,47}", name):
        return name
    # E2B's names can start with the team's, and end with the default tag.
    name = re.sub(r":(latest|default)$", "", name.split("/")[-1])
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _egress(allow_internet_access: Optional[bool], network: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    net = dict(network or {})
    allow_internet_access = net.pop("allow_internet_access", allow_internet_access)
    rules = {}
    for key in ("allow_out", "deny_out"):
        value = net.pop(key, None)
        if callable(value):
            raise InvalidArgumentException(f"network.{key} takes a list of hosts here, not a function")
        rules[key] = [value] if isinstance(value, str) else list(value or [])
    # Traffic to a port is public unless asked otherwise, port by port.
    if net.pop("allow_public_traffic", None) is False:
        raise InvalidArgumentException('network.allow_public_traffic can\'t be False here. Share each port with expose_port(port, "private"): get_host() makes a port public')
    if any(v for v in net.values()):
        raise InvalidArgumentException(f"network.{sorted(k for k, v in net.items() if v)[0]} isn't supported here. See https://quietrobot.ai/docs/sandboxes/network")
    allow, deny = rules["allow_out"], [d for d in rules["deny_out"] if d != ALL_TRAFFIC]
    closed = len(deny) != len(rules["deny_out"]) or allow_internet_access is False
    if ALL_TRAFFIC in allow:
        allow, closed = [], False
        allow_internet_access = True
    # With E2B an allow list only opens what a deny list closed, so an allow list alone leaves the rest open.
    if closed:
        return {"mode": "allowlist", "allow": allow} if allow else {"mode": "deny"}
    if deny:
        return {"mode": "open", "deny": deny}
    return {"mode": "open"} if allow_internet_access or allow else None


def create_options(
    template: Optional[str] = None,
    timeout: Optional[int] = None,
    metadata: Optional[Dict[str, str]] = None,
    envs: Optional[Dict[str, str]] = None,
    allow_internet_access: Optional[bool] = None,
    network: Optional[Dict[str, Any]] = None,
    lifecycle: Optional[Dict[str, Any]] = None,
    volume_mounts: Optional[Dict[str, Any]] = None,
    cpu_count: Optional[int] = None,
    memory_mb: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    quietrobot: Optional[Dict[str, Any]] = None,
    **other: Any,
) -> Dict[str, Any]:
    """Sandbox.create's options as our create() takes them."""
    for name in ("mcp", "iam"):
        if other.get(name):
            raise InvalidArgumentException(f"{name} isn't supported here")
    body: Dict[str, Any] = {
        "timeout_sec": max(10, int(timeout or 300)),
        "env": envs,
        "metadata": metadata,
        "egress": _egress(allow_internet_access, network),
        "cpus": cpu_count,
        "memory_mb": memory_mb,
        "idempotency_key": idempotency_key,
    }
    if template and template.startswith(("snp_", "snap_", "dsk_")):
        body["snapshot_id"] = template
    elif template:
        body["template"] = TEMPLATES.get(template) or own_template(template)
    if volume_mounts:
        body["volumes"] = [{"name": v if isinstance(v, str) else v.name, "path": path} for path, v in volume_mounts.items()]
    end = (lifecycle or {}).get("on_timeout")
    if (end.get("action") if isinstance(end, dict) else end) == "kill":
        body["ephemeral"] = True
    return {**body, **(quietrobot or {})}


def other_user(user: Optional[str]) -> bool:
    """Whether files and commands for this user need sudo. Ours is `sandbox`, which E2B code calls `user`."""
    return bool(user) and user not in ("user", "sandbox")


def path_for(path: str, user: Optional[str]) -> str:
    """A path as that user means it: a relative one is in their home folder."""
    if path.startswith("/"):
        return path
    home = "/root" if user == "root" else f"/home/{user}" if other_user(user) else HOME
    return f"{home}/{path}".rstrip("/")


def sudo(user: Optional[str] = "root") -> str:
    """What runs a command as root, or as another user, with the environment the sandbox has. sudo starts PATH afresh,
    even with -E, so the template's own is put back, for tools in a folder of their own. The system's folders stay
    first: a program that `sandbox` left in one of the others can't stand in for one of theirs."""
    who = "" if user == "root" else f"-u {shlex.quote(str(user))} "
    return f'sudo -E {who}PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"'


def as_user(cmd: str, user: Optional[str] = None, shell: Optional[Sequence[str]] = None, cwd: Optional[str] = None) -> str:
    """The command as it has to run for that user. Root goes through sudo in plain sight, so an approval rule on sudo
    sees it. It changes folder after sudo: `sandbox` can't enter /root."""
    if shell is not None:
        if isinstance(shell, str) or not shell or not shell[0]:
            raise InvalidArgumentException('shell is a list: the program and its arguments, such as ["/bin/sh", "-c"]')
        cmd = " ".join(shlex.quote(a) for a in (*shell, cmd))
    if not user or not other_user(user):
        return cmd
    if cwd or user == "root":
        cmd = f"cd -- {shlex.quote(path_for(cwd or '', user))} || exit; {cmd}"
    return f"{sudo(user)} bash -c {shlex.quote(cmd)}"


# -- results -----------------------------------------------------------------


class _Row:
    """Fields that also read as a dict's, which is what this layer returned before 0.8."""

    def __getitem__(self, key: str) -> Any:
        if key not in self.keys():
            raise KeyError(key)
        return getattr(self, key)

    def keys(self) -> List[str]:
        return [f.name for f in fields(self)]  # type: ignore[arg-type]

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key) if key in self.keys() else default


@dataclass
class CommandResult:
    stderr: str
    stdout: str
    exit_code: int
    error: Optional[str] = None


class CommandExitException(SandboxException):
    """Raised when a command exits with a non-zero code."""

    def __init__(self, stderr: Union[str, CommandResult] = "", stdout: str = "", exit_code: int = 1, error: Optional[str] = None):
        r = stderr if isinstance(stderr, CommandResult) else CommandResult(stderr, stdout, exit_code, error)
        why = f"Command exited with code {r.exit_code}"
        if r.error and r.error != r.stderr:
            why += f": {r.error}"
        if r.stderr:
            why += f" and error:\n{r.stderr}"
        super().__init__(why, code="command_exit")
        self.stdout, self.stderr, self.exit_code, self.error = r.stdout, r.stderr, r.exit_code, r.error


def exit_code(e: Dict[str, Any]) -> int:
    """A command that never finished (the sandbox stopped answering) has no exit code, and didn't work."""
    code = e.get("exitCode")
    if code is None:
        return 0 if e["status"] == "completed" else 1
    return int(code)


def command_result(e: Dict[str, Any], limit: Optional[float] = None) -> CommandResult:
    """A finished execution as a CommandResult; raises when it failed or ran out of time."""
    out, err = e.get("stdout") or "", e.get("stderr") or ""
    if e.get("timedOut"):
        ran = f" of {limit:g} s" if limit else ""
        late = TimeoutException(f"The command ran past its time limit{ran} and was stopped. Pass a longer 'timeout', or 0 for none")
        late.stdout, late.stderr = out, err  # type: ignore[attr-defined]
        raise late
    code = exit_code(e)
    r = CommandResult(stderr=err, stdout=out, exit_code=code, error=(err or "Command failed") if e["status"] == "failed" else None)
    if code != 0:
        raise CommandExitException(r)
    return r


@dataclass
class PtySize:
    rows: int
    cols: int


@dataclass
class ProcessInfo(_Row):
    pid: str
    cmd: str
    status: str = "running"
    tag: Optional[str] = None
    args: List[str] = field(default_factory=list)
    envs: Dict[str, str] = field(default_factory=dict)
    cwd: Optional[str] = None


def process_info(e: Dict[str, Any]) -> ProcessInfo:
    return ProcessInfo(pid=e["id"], cmd=e["cmd"], status=e["status"], cwd=e.get("cwd"))


class FileType(str, Enum):
    FILE = "file"
    DIR = "dir"
    SYMLINK = "symlink"

    def __str__(self) -> str:
        return self.value


def _time(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value


@dataclass
class WriteInfo:
    name: str
    type: Optional[FileType]
    path: str
    size: int = 0


@dataclass
class EntryInfo(WriteInfo):
    """A file or folder. mode, permissions, owner and group come with files.get_info(), not with list()."""

    modified_time: Optional[dt.datetime] = None
    mode: Optional[int] = None
    permissions: Optional[str] = None
    owner: Optional[str] = None
    group: Optional[str] = None
    symlink_target: Optional[str] = None


def name_of(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def entry(e: Dict[str, Any]) -> EntryInfo:
    kind = {"dir": FileType.DIR, "directory": FileType.DIR, "symlink": FileType.SYMLINK}.get(e["type"], FileType.FILE)
    return EntryInfo(name=e["name"], type=kind, path=e["path"], size=e.get("size") or 0, modified_time=_time(e.get("modified")))


#: Prints one entry's fields, each on its own line, for entry_from_stat. %F last: it has spaces.
def stat_command(path: str) -> str:
    p = shlex.quote(path)
    return f'test -e {p} -o -L {p} || exit 44; realpath -ms -- {p}; stat -c "%a\n%A\n%U\n%G\n%Y\n%s\n%F" -- {p}; readlink -- {p} || true'


def entry_from_stat(path: str, e: Dict[str, Any]) -> EntryInfo:
    if e.get("exitCode") == 44:
        raise FileNotFoundException(f"{path}: no such file or directory")
    out = e.get("stdout", "").split("\n")
    if e.get("exitCode") != 0 or len(out) < 8:
        raise SandboxException(e.get("stderr") or f"could not read {path}")
    full, mode, permissions, owner, group, modified, size, kind = out[:8]
    return EntryInfo(
        name=name_of(full),
        type=FileType.DIR if kind == "directory" else FileType.SYMLINK if kind == "symbolic link" else FileType.FILE,
        path=full,
        size=int(size),
        modified_time=dt.datetime.fromtimestamp(int(modified), dt.timezone.utc),
        mode=int(mode, 8),
        permissions=permissions,
        owner=owner,
        group=group,
        symlink_target=(out[8] or None) if len(out) > 8 and kind == "symbolic link" else None,
    )


class FilesystemEventType(str, Enum):
    CHMOD = "chmod"
    CREATE = "create"
    REMOVE = "remove"
    RENAME = "rename"
    WRITE = "write"


@dataclass
class FilesystemEvent:
    name: str
    type: FilesystemEventType
    entry: Optional[EntryInfo] = None


#: Runs in the sandbox and prints a line for each change under a folder. It compares two looks half a second
#: apart, so a file made and removed in between isn't told, and a rename is a remove and a create.
_WATCHER = """
import json, os, sys, time
root, deep = sys.argv[1], sys.argv[2] == "1"
def look():
    seen, todo = {}, [""]
    while todo:
        at = todo.pop()
        try: found = list(os.scandir(os.path.join(root, at)))
        except OSError: continue
        for f in found:
            name = os.path.join(at, f.name)
            try: s = f.stat(follow_symlinks=False)
            except OSError: continue
            seen[name] = (s.st_ino, s.st_mode, None if f.is_dir(follow_symlinks=False) else (s.st_mtime_ns, s.st_size))
            if deep and f.is_dir(follow_symlinks=False): todo.append(name)
    return seen
try: os.listdir(root)
except OSError as e: sys.exit(f"{root}: {e.strerror}")
was = look()
print("ready", flush=True)
while True:
    time.sleep(0.5)
    now = look()
    for n in was.keys() - now.keys(): print(json.dumps(["remove", n]))
    for n, s in now.items():
        w = was.get(n)
        if w is None or w[0] != s[0]: print(json.dumps(["create", n]))
        if (w is None and s[2] and s[2][1]) or (w and w[2] != s[2]): print(json.dumps(["write", n]))
        if w and w[0] == s[0] and w[1] != s[1]: print(json.dumps(["chmod", n]))
    sys.stdout.flush()
    was = now
"""


def watch_command(path: str, recursive: bool) -> str:
    return f"exec python3 -c {shlex.quote(_WATCHER)} {shlex.quote(path)} {int(recursive)}"


def not_watched(stderr: Optional[str]) -> SandboxException:
    why = (stderr or "").strip() or "the folder could not be watched"
    return (FileNotFoundException if "No such file" in why else SandboxException)(why)


class WatchLines:
    """Turns the watcher's output, which comes in pieces, into events."""

    def __init__(self) -> None:
        self.ready = False
        self._rest = ""

    def feed(self, text: str) -> List[FilesystemEvent]:
        *lines, self._rest = (self._rest + text).split("\n")
        out = []
        for line in lines:
            if line == "ready":
                self.ready = True
            elif line:
                kind, name = _json.loads(line)
                out.append(FilesystemEvent(name=name, type=FilesystemEventType(kind)))
        return out


class SandboxState(str, Enum):
    PAUSED = "paused"
    RUNNING = "running"

    def __str__(self) -> str:
        return self.value


#: Ours that E2B calls paused: a call or connect() wakes them.
_PAUSED = ("pausing", "paused", "archived")


def sandbox_state(status: str) -> Union[SandboxState, str]:
    return SandboxState.RUNNING if status == "running" else SandboxState.PAUSED if status in _PAUSED else status


@dataclass
class SandboxQuery:
    metadata: Optional[Dict[str, str]] = None
    state: Optional[List[SandboxState]] = None


@dataclass
class SandboxInfo(_Row):
    sandbox_id: str
    template_id: str
    name: Optional[str]
    metadata: Dict[str, str]
    started_at: dt.datetime
    end_at: dt.datetime
    #: SandboxState.RUNNING or PAUSED. Any other of our states, such as "stopped", is that word.
    state: Union[SandboxState, str]
    cpu_count: Optional[int] = None
    memory_mb: Optional[int] = None
    sandbox_domain: Optional[str] = None


def sandbox_info(s: Dict[str, Any], domain: Optional[str] = None) -> SandboxInfo:
    return SandboxInfo(
        sandbox_id=s["id"],
        template_id=s["template"],
        name=s.get("name"),
        metadata=s.get("metadata") or {},
        started_at=_time(s.get("startedAt") or s["createdAt"]),
        end_at=_time(s["deadlineAt"]),
        state=sandbox_state(s["status"]),
        cpu_count=s.get("cpus"),
        memory_mb=s.get("memoryMb"),
        sandbox_domain=domain,
    )


def list_filters(query: Any) -> Dict[str, Any]:
    """A SandboxQuery (or a dict like one) as our list() takes it. Like E2B, running and paused ones unless asked."""
    get = query.get if isinstance(query, dict) else lambda k: getattr(query, k, None)
    wanted = [str(getattr(s, "value", s)) for s in (get("state") or ("running", "paused"))]
    states = [ours for s in wanted for ours in (_PAUSED if s == "paused" else (s,))]
    return {"status": states, "metadata": get("metadata"), "limit": 500}


@dataclass
class SandboxMetrics(_Row):
    timestamp: dt.datetime
    cpu_count: int
    cpu_used_pct: Optional[float]
    mem_used: int
    mem_total: int
    disk_used: int
    disk_total: int


def sandbox_metrics(m: Dict[str, Any], disk_gb: Optional[int]) -> List[SandboxMetrics]:
    mb = 1024 * 1024
    return [
        SandboxMetrics(
            timestamp=_time(x["at"]),
            cpu_count=m["cpus"],
            cpu_used_pct=x.get("cpuPct"),
            mem_used=(x.get("memoryMb") or 0) * mb,
            mem_total=m["memoryMb"] * mb,
            disk_used=(x.get("diskMb") or 0) * mb,
            disk_total=(disk_gb or 8) * 1024 * mb,
        )
        for x in m.get("samples") or []
    ]


@dataclass
class SnapshotInfo(_Row):
    snapshot_id: str
    names: List[str] = field(default_factory=list)


def snapshot_info(s: Dict[str, Any]) -> SnapshotInfo:
    return SnapshotInfo(snapshot_id=s["id"], names=[s["name"]] if s.get("name") else [])


# -- run_code ----------------------------------------------------------------


class OutputMessage(str):
    """A printed line. A str here, with E2B's fields on it."""

    line: str
    timestamp: int
    error: bool

    def __new__(cls, line: str, timestamp: int = 0, error: bool = False) -> "OutputMessage":
        m = super().__new__(cls, line)
        m.line, m.timestamp, m.error = line, timestamp or time.time_ns(), error
        return m


_FORMATS = ("text", "html", "markdown", "svg", "png", "jpeg", "pdf", "latex", "json", "javascript", "data", "chart")


@dataclass
class Result:
    """A value a cell showed: the last expression (is_main_result), a display() or a figure. Notebooks show it as one."""

    text: Optional[str] = None
    html: Optional[str] = None
    markdown: Optional[str] = None
    svg: Optional[str] = None
    png: Optional[str] = None
    jpeg: Optional[str] = None
    pdf: Optional[str] = None
    latex: Optional[str] = None
    json: Any = None
    javascript: Optional[str] = None
    data: Optional[Dict[str, Any]] = None
    chart: Any = None
    is_main_result: bool = False
    extra: Optional[Dict[str, Any]] = None

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)

    def formats(self) -> Iterable[str]:
        return [f for f in _FORMATS if getattr(self, f) is not None]

    def __str__(self) -> str:
        return self.text if self.text is not None else f"Result({', '.join(self.formats())})"

    def _repr_html_(self) -> Optional[str]:
        return self.html

    def _repr_markdown_(self) -> Optional[str]:
        return self.markdown

    def _repr_svg_(self) -> Optional[str]:
        return self.svg

    def _repr_png_(self) -> Optional[str]:
        return self.png

    def _repr_jpeg_(self) -> Optional[str]:
        return self.jpeg

    def _repr_latex_(self) -> Optional[str]:
        return self.latex

    def _repr_json_(self) -> Any:
        return self.json


@dataclass
class Logs:
    stdout: List[str] = field(default_factory=list)
    stderr: List[str] = field(default_factory=list)

    def to_json(self) -> str:
        return _json.dumps({"stdout": self.stdout, "stderr": self.stderr})


@dataclass
class ExecutionError:
    name: str
    value: str
    traceback: str

    def to_json(self) -> str:
        return _json.dumps({"name": self.name, "value": self.value, "traceback": self.traceback})


@dataclass
class Execution:
    """run_code()'s answer."""

    results: List[Result] = field(default_factory=list)
    logs: Logs = field(default_factory=Logs)
    error: Optional[ExecutionError] = None
    execution_count: Optional[int] = None

    @property
    def text(self) -> Optional[str]:
        """The value of the cell's last expression."""
        return next((r.text for r in self.results if r.is_main_result), None)

    def to_json(self) -> str:
        results = [{f: r[f] for f in r.formats()} for r in self.results]
        error = self.error and {"name": self.error.name, "value": self.error.value, "traceback": self.error.traceback}
        return _json.dumps({"results": results, "logs": {"stdout": self.logs.stdout, "stderr": self.logs.stderr}, "error": error})


#: The languages run_code() takes besides Python, and the command that runs a file of it from stdin.
_SCRIPTS = {
    "bash": "bash -s",
    "sh": "bash -s",
    "javascript": "node -",
    "js": "node -",
    "typescript": "node --input-type=module-typescript -",
    "ts": "node --input-type=module-typescript -",
}


def script_command(language: Optional[str]) -> Optional[str]:
    """None for Python, which goes to the kernel."""
    name = (language or "python").lower()
    if name in ("python", "python3", "py"):
        return None
    if name not in _SCRIPTS:
        raise InvalidArgumentException(f"run_code runs Python, JavaScript, TypeScript and Bash here, not {language}")
    return _SCRIPTS[name]


def script_execution(e: Dict[str, Any], limit: float) -> Execution:
    if e.get("timedOut"):
        raise _late_cell(limit)
    err = e.get("stderr") or ""
    code = exit_code(e)
    return Execution(
        logs=Logs((e.get("stdout") or "").splitlines(keepends=True), err.splitlines(keepends=True)),
        error=ExecutionError("Error", (err.strip().splitlines() or [f"exit code {code}"])[-1], err) if code else None,
    )


def _late_cell(limit: float) -> TimeoutException:
    return TimeoutException(f"The cell ran past its time limit of {limit:g} s and was stopped. Variables set before it are kept. Pass a longer 'timeout'")


def cell_execution(r: Dict[str, Any], limit: float) -> Execution:
    """Our run_code answer as an Execution; raises when the cell ran out of time or its context is gone."""
    err = r.get("error")
    if err and err["name"] == "ContextNotFound":
        raise NotFoundException(err["value"])
    if err and err["name"] == "TimeoutError" and (r.get("execution") or {}).get("timedOut"):
        raise _late_cell(limit)
    known = {f.name for f in fields(Result)}
    results = [Result(is_main_result=bool(x.get("main")), **{k: v for k, v in x.items() if k in known}) for x in r["results"]]
    logs = Logs((r["stdout"] or "").splitlines(keepends=True), (r["stderr"] or "").splitlines(keepends=True))
    return Execution(results=results, logs=logs, error=ExecutionError(**err) if err else None)


@dataclass
class Context(_Row):
    """A Python kernel of its own: what create_code_context returns, for run_code(context=...)."""

    id: str
    language: str = "python"
    #: The folder it started in.
    cwd: str = HOME


def context_language(language: Optional[str]) -> None:
    if (language or "python").lower() not in ("python", "python3", "py"):
        raise InvalidArgumentException(f'Only Python has contexts here. run_code(code, language="{language}") runs {language} as a script')


def context_id(context: Union[Context, str]) -> str:
    return context if isinstance(context, str) else context.id


class ConnectionConfig:
    """Here so that a library that names itself to E2B's SDK can keep doing so. It changes nothing."""

    @classmethod
    def set_integration(cls, integration: Optional[str]) -> None:
        pass


def link_expiry(seconds: Optional[float]) -> Dict[str, Any]:
    """files.link's expiry for E2B's use_signature_expiration. A duration can't be under a minute, but a time can."""
    if seconds is None:
        return {"expires_in": "24h"}
    if seconds >= 60:
        return {"expires_in": int(seconds)}
    return {"expires_at": dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)}


#: What quietrobot_sandboxes.e2b passes on.
__all__ = [
    "ALL_TRAFFIC", "AuthenticationException", "CommandDeniedError", "CommandDeniedException", "CommandExitException", "CommandResult",
    "ConnectionConfig", "Context", "EntryInfo", "Execution", "ExecutionError", "FileNotFoundException", "FileType", "FilesystemEvent",
    "FilesystemEventType", "InvalidArgumentException", "Logs", "NotEnoughSpaceException", "NotFoundException", "OutputMessage",
    "ProcessInfo", "PtySize", "RateLimitException", "Result", "SandboxException", "SandboxInfo", "SandboxMetrics",
    "SandboxNotFoundException", "SandboxNotRunningException", "SandboxQuery", "SandboxState", "SandboxUnreachableException",
    "SandboxesError", "ServiceBusyException", "SnapshotInfo", "TemplateException", "TemplateNotFoundException", "TimeoutException",
    "WriteInfo",
]  # fmt: skip
