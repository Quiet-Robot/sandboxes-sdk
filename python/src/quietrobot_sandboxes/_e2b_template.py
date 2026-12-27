"""E2B's template builder on our templates: the chain of calls becomes a Dockerfile, the files it copies and a start
command, and Template.build() has them built here. Import it from quietrobot_sandboxes.e2b."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import posixpath
import re
import shlex
import sys
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

from ._e2b_types import InvalidArgumentException, SandboxesError, connect_client, own_template, sudo
from ._pack import pack

PathLike = Union[str, "os.PathLike[str]"]

#: E2B's own images and templates, and the one of ours that has the same tools.
_OURS = {
    "base": "base", "e2bdev/base": "base", "code-interpreter-v1": "code-interpreter", "code-interpreter-beta": "code-interpreter",
    "e2bdev/code-interpreter": "code-interpreter", "code-interpreter": "code-interpreter", "desktop": "desktop", "claude": "coding-agent",
    "codex": "coding-agent", "opencode": "coding-agent",
}  # fmt: skip

#: The sizes a sandbox comes in: vCPUs, MB.
_SIZES = ((1, 2048), (2, 4096), (4, 8192), (8, 16384))

#: The longest a create waits for a start command.
_MAX_WAIT_SEC = 75
# Said to code that hands over a registry's password with the image: here it is saved once, apart from the code.
_LOGIN_FIRST = (
    "Save the registry's login once with qr registries add ADDRESS --username NAME, or on the dashboard "
    "(Templates, Registry logins). Then call from_image(image) with the image alone"
)

#: The folders npm -g and pip write to. E2B lets its user write there while building.
_LOCAL = "find /usr/local -xdev -type d ! -path '/usr/local/lib/qr*' -exec chmod {} {{}} + 2>/dev/null || true"


# -- errors, logs and answers ------------------------------------------------


class BuildException(SandboxesError):
    """A template couldn't be built. Like E2B's, not a SandboxException."""

    def __init__(self, message: str = "", status: int = 422, code: str = "build_failed"):
        super().__init__(status, code, message)


class FileUploadException(BuildException):
    """The files a template copies couldn't be read or sent."""


@dataclass
class LogEntry:
    """A line of a build's log."""

    timestamp: dt.datetime
    level: str
    message: str

    def __post_init__(self) -> None:
        self.message = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", self.message)

    def __str__(self) -> str:
        return f"[{self.timestamp.isoformat()}] [{self.level}] {self.message}"


@dataclass
class LogEntryStart(LogEntry):
    level: str = field(default="debug", init=False)


@dataclass
class LogEntryEnd(LogEntry):
    level: str = field(default="debug", init=False)


_LEVELS = ("debug", "info", "warn", "error")


def default_build_logger(min_level: Optional[str] = None) -> Callable[[LogEntry], None]:
    """Prints a build's log, one line each: Template.build(..., on_build_logs=default_build_logger())."""
    least = _LEVELS.index(min_level or "info")

    def log(entry: LogEntry) -> None:
        if _LEVELS.index(entry.level) >= least:
            print(f"{entry.timestamp:%H:%M:%S} {entry.level.upper():<5} {entry.message}", flush=True)

    return log


@dataclass
class BuildInfo:
    """What Template.build() returns. Start a sandbox with Sandbox.create(template=name)."""

    template_id: str
    build_id: str
    name: str
    alias: str
    tags: List[str] = field(default_factory=list)


class TemplateBuildStatus(str, Enum):
    BUILDING = "building"
    WAITING = "waiting"
    READY = "ready"
    ERROR = "error"


@dataclass
class BuildStatusReason:
    message: str
    step: Optional[str] = None
    log_entries: List[LogEntry] = field(default_factory=list)


@dataclass
class TemplateBuildStatusResponse:
    build_id: str
    template_id: str
    status: TemplateBuildStatus
    log_entries: List[LogEntry]
    logs: List[str]
    reason: Optional[BuildStatusReason] = None


_STATUS = {"queued": "waiting", "building": "building", "sealing": "building", "ready": "ready"}


# -- ready checks ------------------------------------------------------------


class ReadyCmd:
    """A command that exits 0 once a start command is ready."""

    def __init__(self, cmd: str, port: Optional[int] = None):
        self._cmd = cmd
        self._port = port

    def get_cmd(self) -> str:
        return self._cmd


def wait_for_port(port: int) -> ReadyCmd:
    """Ready once something listens on the port. Needs no tools in the image."""
    return ReadyCmd(f'[ -n "$(ss -Htuln sport = :{int(port)})" ]', int(port))


def wait_for_url(url: str, status_code: int = 200) -> ReadyCmd:
    """Ready once the URL answers with this status. Needs curl in the image."""
    return ReadyCmd(f'[ "$(curl -s -o /dev/null -w "%{{http_code}}" {shlex.quote(url)})" = "{int(status_code)}" ]')


def wait_for_process(process_name: str) -> ReadyCmd:
    """Ready once a program with this name runs. Needs pgrep in the image."""
    return ReadyCmd(f"pgrep {shlex.quote(process_name)} > /dev/null")


def wait_for_file(filename: str) -> ReadyCmd:
    """Ready once the file is there."""
    return ReadyCmd(f"[ -f {shlex.quote(filename)} ]")


def wait_for_timeout(timeout: int) -> ReadyCmd:
    """Ready after this many milliseconds."""
    return ReadyCmd(f"sleep {max(1, int(timeout) // 1000)}")


# -- the builder -------------------------------------------------------------


def _list(value: Any) -> List[str]:
    return [os.fspath(v) for v in ([value] if isinstance(value, (str, os.PathLike)) else value)]


def _packages(names: Union[str, Sequence[str], None]) -> List[str]:
    # As E2B: a string may name several. Only what a shell would trip over is quoted (pandas>=2).
    return [shlex.quote(p) if re.search(r"[<>|&;()*!$`]", p) else p for p in ([names] if isinstance(names, str) else names or [])]


def _account(user: str) -> str:
    """E2B's `user` is uid 1000 here. By number, since an image may have a name of its own for it."""
    return {"user": "1000:1000", "sandbox": "1000:1000", "root": "0:0"}.get(user, user)


def _real(path: str) -> str:
    """/home/user is a link to /home/sandbox."""
    return re.sub(r"^/home/user(?=/|$)", "/home/sandbox", path)


def _caller_folder() -> str:
    """The folder of the file that called us, which E2B's relative paths start from."""
    frame: Any = sys._getframe(1)
    here = os.path.dirname(os.path.abspath(__file__))
    while frame and os.path.dirname(os.path.abspath(frame.f_code.co_filename)) == here:
        frame = frame.f_back
    file = frame.f_code.co_filename if frame else ""
    return os.path.dirname(os.path.abspath(file)) if os.path.isfile(file) else os.getcwd()


_SHELLS = {"sh", "bash", "zsh", "ash", "/bin/sh", "/bin/bash", "/bin/zsh", "/bin/ash", "/usr/bin/bash"}


def _instructions(dockerfile: str) -> List[Tuple[str, str]]:
    """A Dockerfile's instructions, continued lines joined and heredocs' bodies left out."""
    out: List[Tuple[str, str]] = []
    lines = dockerfile.splitlines()
    while lines:
        line = lines.pop(0)
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        while line.rstrip().endswith("\\") and lines:
            line = line.rstrip()[:-1] + " "
            while lines and lines[0].lstrip().startswith("#"):
                lines.pop(0)
            line += lines.pop(0) if lines else ""
        name, args = (line.split(None, 1) + [""])[:2]
        name = name.upper()
        if name in ("RUN", "COPY", "ADD"):
            for strip, _, word in re.findall(r"<<(-?)([\"']?)([A-Za-z_]\w*)\2", args):
                while lines and (lines[0].lstrip("\t") if strip else lines[0]) != word:
                    lines.pop(0)
                if lines:
                    lines.pop(0)
        out.append((name, args.strip()))
    return out


def _on_ours(start: str) -> bool:
    """Whether the last stage builds on one of our images."""
    stages = [args.split() for name, args in _instructions(start) if name == "FROM"]
    image = [w for w in stages[-1] if not w.startswith("--")][0] if stages else ""
    for words in reversed(stages[:-1]):
        words = [w for w in words if not w.startswith("--")]
        if len(words) == 3 and words[2].lower() == image.lower():
            image = words[0]
    return image.lower().startswith("quietrobot/")


def _words(args: str) -> Tuple[str, bool]:
    """A CMD's or ENTRYPOINT's command, and whether it is the shell form."""
    if args.startswith("["):
        with contextlib.suppress(ValueError):
            words = json.loads(args)
            if isinstance(words, list):
                return " ".join(shlex.quote(str(w)) for w in words), False
    return args, True


#: A text whose variables are known, or why it isn't one.
_Filled = Union[str, InvalidArgumentException]


def _filled(text: str, names: Dict[str, _Filled], where: str) -> _Filled:
    out, at = "", 0
    while (start := text.find("$", at)) >= 0:
        m = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)(?:(:?)-((?:[^{}]|\{[^{}]*\})*))?\})").match(text, start)
        if not m:
            return InvalidArgumentException(f"{where}: this way to use a variable isn't supported here. Write the value out")
        known = names.get(m[1] or m[2])
        if m[4] is not None and (known is None or (m[3] and not known)):
            known = _filled(m[4], names, where)
        if known is None:
            return InvalidArgumentException(f"{where}: ${m[1] or m[2]} has no value in the Dockerfile. Write it out, or give it one with ENV or ARG")
        if isinstance(known, InvalidArgumentException):
            return known
        out, at = out + text[at:start] + known, m.end()
    return out + text[at:]


def _known(value: _Filled) -> str:
    if isinstance(value, InvalidArgumentException):
        raise value
    return value


@dataclass
class _Stage:
    """What a stage of a Dockerfile leaves for the steps after it. A stage that starts from another begins with its."""

    entry: Tuple[str, bool] = ("", False)
    cmd: Tuple[str, bool] = ("", False)
    #: A new ENTRYPOINT drops the CMD of the stage before, not one of its own stage.
    own_cmd: bool = False
    workdir: "_Filled" = ""
    user: "_Filled" = ""
    names: Dict[str, "_Filled"] = field(default_factory=dict)
    #: The names ENV gave, which an ARG doesn't change.
    fixed: FrozenSet[str] = frozenset()

    def fill(self, name: str, text: str) -> "_Filled":
        """text with its variables filled in, or the error to raise if it turns out to matter."""
        return _filled(_bare(text), self.names, f"{name} {text}")

    def start(self) -> str:
        (entry, entry_shell), (cmd, cmd_shell) = self.entry, self.cmd
        if not entry or not cmd:
            return entry or cmd
        # As Docker: a shell-form ENTRYPOINT takes no arguments, and a shell-form CMD reaches it as sh -c.
        return entry if entry_shell else f"{entry} /bin/sh -c {shlex.quote(cmd)}" if cmd_shell else f"{entry} {cmd}"


def _bare(text: str) -> str:
    """A Dockerfile's word without its quotes."""
    return re.sub(r"\"((?:\\.|[^\"\\])*)\"|'([^']*)'|\\(.)", lambda m: next(re.sub(r"\\([\"\\$])", r"\1", g) if i == 0 else g for i, g in enumerate(m.groups()) if g is not None), text)


_PAIRS = re.compile(r"([A-Za-z_]\w*)(?:(=)((?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\\.|[^\s\"'\\])*))?")


def _last_stage(dockerfile: str) -> _Stage:
    #: The ARGs before the first FROM, which a stage has once it names them.
    given = _Stage()
    stage, stages = given, {}  # type: _Stage, Dict[str, _Stage]
    for name, args in _instructions(dockerfile):
        if name == "FROM":
            words = [_filled(w, given.names, name) for w in args.split() if not w.startswith("--")] or [""]
            before = stages.get(str(words[0]).lower())
            stage = replace(before, own_cmd=False, names=dict(before.names)) if before else _Stage()
            if len(words) == 3:
                stages[str(words[2]).lower()] = stage
        elif name == "ARG":
            for key, eq, value in _PAIRS.findall(args):
                if key not in stage.fixed:
                    if eq:
                        stage.names[key] = stage.fill(name, value)
                    elif key in given.names:
                        stage.names[key] = given.names[key]
        elif name == "ENV":
            pairs = [(k, v) for k, _, v in _PAIRS.findall(args)] if re.match(r"[^\s=]+=", args) else [tuple((args.split(None, 1) + [""])[:2])]
            # Each sees the values from before the line.
            stage.names.update({k: stage.fill(name, v) for k, v in pairs})
            stage.fixed = stage.fixed | {k for k, _ in pairs}
        elif name == "ENTRYPOINT":
            stage.entry = _words(args)
            if not stage.own_cmd:
                stage.cmd = ("", False)
        elif name == "CMD":
            stage.cmd, stage.own_cmd = _words(args), True
        elif name == "WORKDIR":
            to = stage.fill(name, args)
            if isinstance(to, str) and not to.startswith("/"):
                # From a folder that isn't known, this one isn't either.
                to = f"{stage.workdir}/{to}" if isinstance(stage.workdir, str) else stage.workdir
            stage.workdir = posixpath.normpath("/" + to.lstrip("/")) if isinstance(to, str) else to
        elif name == "USER":
            stage.user = stage.fill(name, args)
    return stage


class TemplateBase:
    """A template being described: start with a from_...() call, chain the steps, end with set_start_cmd()."""

    def __init__(self, file_context_path: Optional[PathLike] = None, file_ignore_patterns: Optional[Sequence[str]] = None):
        self._folder = os.path.abspath(os.fspath(file_context_path)) if file_context_path else _caller_folder()
        self._ignore = list(file_ignore_patterns or [])
        self._from = "FROM quietrobot/base"
        self._lines: List[str] = []
        self._sources: List[str] = []
        self._followed: List[str] = []
        #: A Dockerfile that copies takes from the whole folder.
        self._whole_folder = False
        self._sudo = False
        self._user = "user"
        self._workdir = "/home/user"
        #: Where the first step runs: a Dockerfile's own WORKDIR, or the home folder.
        self._first_workdir = "/home/user"
        self._names = {"PATH", "HOME"}
        self._start: Optional[Dict[str, Any]] = None

    # where it starts

    def _image(self, image: str) -> "TemplateBase":
        self._from = f"FROM {image}"
        return self

    def from_image(self, image: str, username: Optional[str] = None, password: Optional[str] = None) -> "TemplateBase":
        """Starts from any Linux image that has a shell: a public one, or a private one whose registry login you saved."""
        if username or password:
            raise InvalidArgumentException(_LOGIN_FIRST)
        if not image or re.search(r"\s", image):
            raise InvalidArgumentException("image must be an image's name, such as node:24")
        ours = _OURS.get(re.sub(r":latest$", "", image)) if image.startswith("e2bdev/") else None
        if image.startswith("e2bdev/") and not ours:
            raise InvalidArgumentException(f"{image} is E2B's own image. Start from the public image or the template of ours with the tools you need")
        return self._image(f"quietrobot/{ours}" if ours else image)

    def from_debian_image(self, variant: str = "stable") -> "TemplateBase":
        return self.from_image(f"debian:{variant}")

    def from_ubuntu_image(self, variant: str = "latest") -> "TemplateBase":
        return self.from_image(f"ubuntu:{variant}")

    def from_fedora_image(self, variant: str = "latest") -> "TemplateBase":
        return self.from_image(f"fedora:{variant}")

    def from_alpine_image(self, variant: str = "latest") -> "TemplateBase":
        return self.from_image(f"alpine:{variant}")

    def from_arch_image(self, variant: str = "latest") -> "TemplateBase":
        return self.from_image(f"archlinux:{variant}")

    def from_python_image(self, version: str = "3") -> "TemplateBase":
        return self.from_image(f"python:{version}")

    def from_node_image(self, variant: str = "lts") -> "TemplateBase":
        return self.from_image(f"node:{variant}")

    def from_bun_image(self, variant: str = "latest") -> "TemplateBase":
        return self.from_image(f"oven/bun:{variant}")

    def from_base_image(self) -> "TemplateBase":
        """Starts from quietrobot/base: Python, Node.js, git and build tools."""
        return self._image("quietrobot/base")

    def from_template(self, template: str) -> "TemplateBase":
        """Starts from one of our templates, by our name for it or E2B's."""
        if template in ("mcp-gateway", "devcontainer"):
            raise InvalidArgumentException(f"E2B's {template} template isn't here")
        # One of ours by name; the build says so when there is none.
        return self._image(f"quietrobot/{_OURS.get(template, template.replace('quietrobot/', '', 1))}")

    def from_aws_registry(self, *args: Any, **kwargs: Any) -> "TemplateBase":
        raise InvalidArgumentException(_LOGIN_FIRST)

    from_gcp_registry = from_aws_registry

    def from_dockerfile(self, dockerfile_content_or_path: str) -> "TemplateBase":
        """Starts with a Dockerfile, given as text or as a path. Its CMD or ENTRYPOINT becomes the start
        command, and the next steps run in its WORKDIR, as its USER. What it copies comes from the template's folder:
        with no .dockerignore there, .git and node_modules are left out."""
        text = dockerfile_content_or_path.lstrip("\ufeff")
        if "\n" not in text:
            path = os.path.join(self._folder, text)
            if os.path.isfile(path):
                with open(path, encoding="utf-8-sig") as f:
                    text = f.read()
            elif not text.lstrip().upper().startswith("FROM "):
                raise InvalidArgumentException(f"There is no Dockerfile at {path}")
        # E2B's base image, by the name it has here.
        self._from = re.sub(r"(?im)^(\s*FROM\s+(?:--\S+\s+)*)(e2bdev/[\w-]+)(?::latest)?(?=\s|$)", lambda m: m[1] + (f"quietrobot/{_OURS[m[2].lower()]}" if m[2].lower() in _OURS else m[2]), text.rstrip())
        for name, args in _instructions(text):
            if name in ("COPY", "ADD") and "--from=" not in args and "<<" not in args and not re.match(r"(?:--\S+\s+)*(https?|git|ssh)[:@]", args):
                self._whole_folder = True
        stage = _last_stage(text)
        workdir, user = _known(stage.workdir), _known(stage.user)
        if workdir:
            self._workdir = self._first_workdir = workdir
        if user:
            self._user = "root" if re.match(r"(root|0)(:|$)", user) else user
        start = stage.start()
        if start and start not in _SHELLS:
            self._start = {"cmd": start}
        return self

    # the steps

    def _run(self, cmd: str, user: Optional[str] = None) -> "TemplateBase":
        user = user or self._user
        self._sudo = self._sudo or bool(re.search(r"\bsudo\b", cmd))
        self._lines.append(f"USER {_account(user)}")
        home = {"root": "/root", "user": "/home/user", "sandbox": "/home/user"}.get(user, f"$(getent passwd {shlex.quote(user.split(':')[0])} | cut -d: -f6)")
        if self._sudo and _on_ours(self._from):
            # Our images' own sudo asks the sandbox's agent, which isn't there while building.
            cmd = 'sudo() { /usr/bin/sudo "$@"; }\n' + cmd
        # As a script of its own, so newlines and # in the command mean what they do in a shell. bash when there is one, as E2B.
        self._lines.append(f"RUN <<'QR_RUN'\nexport HOME={home}\nS=sh; command -v bash >/dev/null 2>&1 && S=bash\nexec $S -c {shlex.quote(cmd)}\nQR_RUN")
        return self

    def run_cmd(self, command: Union[str, Sequence[str]], user: Optional[str] = None) -> "TemplateBase":
        """Runs a command, or several joined with &&, while building."""
        return self._run(command if isinstance(command, str) else " && ".join(command), user)

    def copy(
        self, src: Union[PathLike, Sequence[PathLike]], dest: PathLike, force_upload: Optional[bool] = None, user: Optional[str] = None, mode: Optional[int] = None,
        resolve_symlinks: Optional[bool] = None, gzip: Optional[bool] = None,
    ) -> "TemplateBase":  # fmt: skip
        """Copies files or folders, by their path from the folder of the file that made the Template."""
        sources, into = _list(src), os.fspath(dest).replace(os.sep, "/")
        # Into a folder, which Docker tells from a file's new name by the / at its end.
        folder = bool(re.search(r"(^|/)\.?$", into)) or len(sources) > 1 or any(re.search(r"[*?[]", s) for s in sources)
        target = _real(posixpath.normpath(posixpath.join(self._workdir, into))).rstrip("/") + ("/" if folder else "")
        flags = f"--chown={_account(user or self._user)}" + (f" --chmod={mode:o}" if mode is not None else "")
        for source in sources:
            path = posixpath.normpath(source.replace(os.sep, "/"))
            if os.path.isabs(source) or path.split("/")[0] == "..":
                raise InvalidArgumentException(f"{source} is outside the template's folder. Give a path inside {self._folder}, or another folder as file_context_path")
            if "**" in path:
                raise InvalidArgumentException(f"{source}: ** isn't supported here. Copy the folder, and leave files out with file_ignore_patterns")
            self._sources.append(path)
            if resolve_symlinks:
                self._followed.append(path)
            self._lines.append(f"COPY {flags} {json.dumps([path, target])}")
        return self

    def copy_items(self, items: Sequence[Dict[str, Any]]) -> "TemplateBase":
        for item in items:
            self.copy(**{{"forceUpload": "force_upload", "resolveSymlinks": "resolve_symlinks"}.get(k, k): v for k, v in item.items()})
        return self

    def remove(self, path: Union[PathLike, Sequence[PathLike]], force: bool = False, recursive: bool = False, user: Optional[str] = None) -> "TemplateBase":
        return self._run(" ".join(["rm", *(["-r"] if recursive else []), *(["-f"] if force else []), *map(shlex.quote, _list(path))]), user)

    def rename(self, src: PathLike, dest: PathLike, force: bool = False, user: Optional[str] = None) -> "TemplateBase":
        return self._run(" ".join(["mv", *(["-f"] if force else []), *map(shlex.quote, _list([src, dest]))]), user)

    def make_dir(self, path: Union[PathLike, Sequence[PathLike]], mode: Optional[int] = None, user: Optional[str] = None) -> "TemplateBase":
        return self._run(" ".join(["mkdir", "-p", *([f"-m {mode:04o}"] if mode is not None else []), *map(shlex.quote, _list(path))]), user)

    def make_symlink(self, src: PathLike, dest: PathLike, user: Optional[str] = None, force: bool = False) -> "TemplateBase":
        return self._run(" ".join(["ln", "-s", *(["-f"] if force else []), *map(shlex.quote, _list([src, dest]))]), user)

    def set_workdir(self, workdir: PathLike) -> "TemplateBase":
        """The folder the next steps and the start command run in."""
        self._workdir = posixpath.normpath(posixpath.join(self._workdir, os.fspath(workdir)))
        self._enter()
        return self

    def _enter(self) -> None:
        path = shlex.quote(_real(self._workdir))
        # WORKDIR alone would make it root's. What is missing of the path becomes the user's, as E2B does.
        self._lines += [
            "USER 0:0",
            f"RUN d={path}; t=$d; while [ ! -d \"$(dirname \"$t\")\" ]; do t=$(dirname \"$t\"); done; [ -d \"$d\" ] || {{ mkdir -p \"$d\" && chown -R {_account(self._user)} \"$t\"; }}",
            f"WORKDIR {_real(self._workdir)}",
        ]

    def set_user(self, user: str) -> "TemplateBase":
        """Who the next steps run as. The start command runs as root after set_user("root"), and as `sandbox` after any
        other user, as commands in a sandbox do."""
        self._user = user
        return self

    def set_envs(self, envs: Dict[str, str]) -> "TemplateBase":
        """Variables for the next steps. Here they are set in the template's sandboxes too."""
        for name, value in envs.items():
            if "\n" in value or not re.fullmatch(r"[A-Za-z_]\w*", name):
                raise InvalidArgumentException(f"{name[:80]}: a variable has a name of letters, digits and _, and a value on one line")
            self._names.add(name)
            known = "|".join(sorted(self._names))
            text = re.sub(r"\\", r"\\\\", value).replace('"', '\\"')
            # $PATH and variables set before are filled in; any other $ is itself.
            text = re.sub(rf"\$(?!(?:{known})\b|\{{(?:{known})\}})", r"\\$", text)
            self._lines.append(f'ENV {name}="{text}"')
        return self

    def skip_cache(self) -> "TemplateBase":
        """Nothing to skip: every build here starts from nothing."""
        return self

    def pip_install(self, packages: Union[str, Sequence[str], None] = None, g: bool = True) -> "TemplateBase":
        return self._run(" ".join(["pip", "install", *([] if g else ["--user"]), *(_packages(packages) or ["."])]), "root" if g else None)

    def npm_install(self, packages: Union[str, Sequence[str], None] = None, g: Optional[bool] = False, dev: Optional[bool] = False) -> "TemplateBase":
        return self._run(" ".join(["npm", "install", *(["-g"] if g else []), *(["--save-dev"] if dev else []), *_packages(packages)]), "root" if g else None)

    def bun_install(self, packages: Union[str, Sequence[str], None] = None, g: Optional[bool] = False, dev: Optional[bool] = False) -> "TemplateBase":
        return self._run(" ".join(["bun", "install", *(["-g"] if g else []), *(["--dev"] if dev else []), *_packages(packages)]), "root" if g else None)

    def apt_install(self, packages: Union[str, Sequence[str]], no_install_recommends: bool = False, fix_missing: bool = False) -> "TemplateBase":
        options = ["--no-install-recommends"] * no_install_recommends + ["--fix-missing"] * fix_missing
        return self._run("apt-get update && DEBIAN_FRONTEND=noninteractive DEBCONF_NOWARNINGS=yes apt-get install -y " + " ".join([*options, *_packages(packages)]), "root")

    def git_clone(self, url: str, path: Optional[PathLike] = None, branch: Optional[str] = None, depth: Optional[int] = None, user: Optional[str] = None) -> "TemplateBase":
        args = ["git", "clone", shlex.quote(url), *(["--branch", shlex.quote(branch), "--single-branch"] if branch else []), *(["--depth", str(int(depth))] if depth else [])]
        return self._run(" ".join([*args, *([shlex.quote(os.fspath(path))] if path else [])]), user)

    def add_mcp_server(self, servers: Any) -> "TemplateBase":
        raise InvalidArgumentException("E2B's MCP gateway isn't here, so a template can't add servers to it")

    def beta_dev_container_prebuild(self, devcontainer_directory: Any) -> "TemplateBase":
        raise InvalidArgumentException("Dev containers aren't supported here. Build from the Dockerfile the dev container uses")

    beta_set_dev_container_start = beta_dev_container_prebuild

    def set_start_cmd(self, start_cmd: str, ready_cmd: Union[str, ReadyCmd, None] = None) -> "TemplateBase":
        """What every new sandbox runs, and what says it is ready. Here it starts with each sandbox, not once while
        building, so Sandbox.create() takes as long as it needs, up to 75 seconds."""
        self._start = {"cmd": start_cmd}
        return self.set_ready_cmd(ready_cmd) if ready_cmd else self

    def set_ready_cmd(self, ready_cmd: Union[str, ReadyCmd]) -> "TemplateBase":
        start = self._start or {"cmd": "true"}
        port = ready_cmd._port if isinstance(ready_cmd, ReadyCmd) else None
        check = {"port": port} if port else {"readyCmd": ready_cmd.get_cmd() if isinstance(ready_cmd, ReadyCmd) else ready_cmd}
        self._start = {"cmd": start["cmd"], **check, "timeoutSec": _MAX_WAIT_SEC}
        return self

    # what it comes to

    def _dockerfile(self) -> str:
        ours = _on_ours(self._from)
        first = [
            # The user and home E2B code expects, before anything runs as them.
            "set -e",
            "grep -q '^user:' /etc/passwd || echo 'user:x:1000:1000::/home/user:/bin/sh' >> /etc/passwd",
            "grep -q '^user:' /etc/group || echo 'user:x:1000:' >> /etc/group",
            "mkdir -p /home/sandbox",
            "if [ ! -L /home/user ]; then",
            "  if [ -d /home/user ]; then cp -a /home/user/. /home/sandbox/ && rm -rf /home/user; fi",
            "  ln -s sandbox /home/user",
            "fi",
            "chown -R 1000:1000 /home/sandbox",
        ]
        if not ours:
            first.append(_LOCAL.format("a+w"))
        if self._sudo:
            first += [
                "if [ ! -x /usr/bin/sudo ]; then",
                "  if command -v apt-get; then apt-get update && apt-get install -y --no-install-recommends sudo",
                "  elif command -v apk; then apk add --no-cache sudo",
                "  elif command -v pacman; then pacman -Sy --noconfirm sudo",
                "  else dnf install -y sudo; fi",
                "fi",
                "mkdir -p /etc/sudoers.d && echo '#1000 ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/qr-build",
            ]
        last = [] if ours else [_LOCAL.format("go-w")]
        if self._sudo:
            last.append("rm -f /etc/sudoers.d/qr-build")
        root = "USER 0:0\nRUN <<'QR_RUN'\n{}\nQR_RUN"
        steps = [self._from, root.format("\n".join(first)), f"WORKDIR {_real(self._first_workdir)}", *self._lines]
        if last:
            steps += ["WORKDIR /", root.format("\n".join(last))]
        return "\n".join(steps) + "\n"

    def _start_command(self) -> Optional[Dict[str, Any]]:
        if not self._start:
            return None
        cmd = self._start["cmd"]
        # Root goes through sudo in plain sight, so an approval rule on sudo sees it.
        return {**self._start, "cmd": f"{sudo()} sh -c {shlex.quote(cmd)}" if self._user == "root" else cmd, "cwd": self._workdir}

    def _files(self) -> Optional[bytes]:
        if not self._whole_folder and not self._sources:
            return None
        try:
            return pack(self._folder, [*(["."] if self._whole_folder else []), *self._sources], self._ignore, self._followed)
        except OSError as e:
            raise FileUploadException(str(e)) from e

    @staticmethod
    def to_dockerfile(template: "TemplateBase") -> str:
        """The Dockerfile that is built here."""
        return template._dockerfile()

    @staticmethod
    def to_json(template: "TemplateBase") -> str:
        """What is sent to be built, without the files."""
        return json.dumps({"dockerfile": template._dockerfile(), "start": template._start_command(), "copies": template._sources}, indent=2)


#: What the chained calls return, under E2B's names for it.
TemplateBuilder = TemplateFinal = TemplateClass = TemplateBase


# -- building ----------------------------------------------------------------


def _size(cpu_count: Optional[int], memory_mb: Optional[int]) -> Dict[str, Any]:
    if not cpu_count and not memory_mb:
        return {}
    for cpus, memory in _SIZES:
        if cpus >= (cpu_count or 0) and memory >= (memory_mb or 0):
            return {"cpus": cpus, "memoryMb": memory}
    raise InvalidArgumentException(f"No sandbox is that large. The largest here has {_SIZES[-1][0]} vCPUs and {_SIZES[-1][1]} MB")


class _Lines:
    """Turns a log that comes in pieces into whole lines."""

    def __init__(self, tell: Callable[[LogEntry], None]):
        self._tell, self._rest = tell, ""

    def feed(self, text: str) -> None:
        *lines, self._rest = (self._rest + text).split("\n")
        for line in lines:
            if line.strip():
                self._tell(_entry(line))

    def end(self) -> None:
        self.feed("\n")


def _entry(line: str, level: str = "info") -> LogEntry:
    return LogEntry(dt.datetime.now(dt.timezone.utc), level, line)


def _failed(e: SandboxesError) -> SandboxesError:
    """A build's own failure as E2B's BuildException. A wrong key, a limit and the like keep their own."""
    if isinstance(e, BuildException) or e.code not in ("build_failed", "build_timeout", "invalid_dockerfile"):
        return e
    return BuildException(e.message, e.status, e.code)


class Template(TemplateBase):
    """Describes and builds a template of your own.

        template = Template().from_node_image("24").apt_install("git").copy("app", "/home/user/app")
        Template.build(template, "my-app", cpu_count=2, memory_mb=4096)
        Sandbox.create("my-app")
    """

    @classmethod
    def build(
        cls, template: TemplateBase, name: Optional[str] = None, *, alias: Optional[str] = None, tags: Optional[Sequence[str]] = None, cpu_count: Optional[int] = None,
        memory_mb: Optional[int] = None, skip_cache: bool = False, on_build_logs: Optional[Callable[[LogEntry], None]] = None, api_key: Optional[str] = None,
        domain: Optional[str] = None, **_: Any,
    ) -> BuildInfo:  # fmt: skip
        """Builds the template and waits until it is ready, or raises BuildException. A template of this name is built
        again. The size is rounded up to one of ours; it is what a sandbox gets that names none."""
        tell = on_build_logs or (lambda entry: None)
        tell(LogEntryStart(dt.datetime.now(dt.timezone.utc), "Build started"))
        try:
            info = cls.build_in_background(template, name, alias=alias, tags=tags, cpu_count=cpu_count, memory_mb=memory_mb, on_build_logs=on_build_logs, api_key=api_key, domain=domain)
            lines = _Lines(tell)
            try:
                connect_client(api_key, domain).wait_for_template(info.template_id, on_log=lines.feed if on_build_logs else None)
            except SandboxesError as e:
                raise _failed(e) from e
            finally:
                lines.end()
            return info
        finally:
            tell(LogEntryEnd(dt.datetime.now(dt.timezone.utc), "Build finished"))

    @classmethod
    def build_in_background(
        cls, template: TemplateBase, name: Optional[str] = None, *, alias: Optional[str] = None, tags: Optional[Sequence[str]] = None, cpu_count: Optional[int] = None,
        memory_mb: Optional[int] = None, skip_cache: bool = False, on_build_logs: Optional[Callable[[LogEntry], None]] = None, api_key: Optional[str] = None,
        domain: Optional[str] = None, **_: Any,
    ) -> BuildInfo:  # fmt: skip
        """Starts the build and returns at once. get_build_status() says how it goes."""
        given = name or alias
        if not given:
            raise InvalidArgumentException("Name the template: Template.build(template, 'my-template')")
        if tags:
            raise InvalidArgumentException("Templates have no tags here. Give each version a name of its own, such as my-template-v2")
        tell = on_build_logs or (lambda entry: None)
        ours = own_template(given)
        size = _size(cpu_count, memory_mb)
        client = connect_client(api_key, domain)
        dockerfile, start = template._dockerfile(), template._start_command()
        packed = template._files()
        try:
            files = client.send_template_files(packed) if packed else None
            if packed:
                tell(_entry(f"Sent {len(packed) / 1024:.0f} KB of files"))
            try:
                made = client.create_template(ours, dockerfile, wait=False, files=files, start=start, cpus=size.get("cpus"), memory_mb=size.get("memoryMb"))
                build = made["latestBuild"]["id"]
                template_id = made["id"]
            except SandboxesError as e:
                if e.code != "conflict":
                    raise
                again = client.rebuild_template(ours, dockerfile, files=files or False, start=start or False)
                build, template_id = again["id"], again["templateId"]
                client.update_template(template_id, cpus=size.get("cpus"), memoryMb=size.get("memoryMb"))
        except SandboxesError as e:
            raise _failed(e) from e
        tell(_entry(f"Building {ours}"))
        return BuildInfo(template_id=template_id, build_id=build, name=ours, alias=ours)

    @classmethod
    def get_build_status(cls, build_info: BuildInfo, logs_offset: Optional[int] = None, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> TemplateBuildStatusResponse:
        build = connect_client(api_key, domain).template_build(build_info.build_id)
        entries = [_entry(line) for line in (build.get("log") or "").splitlines() if line.strip()][logs_offset or 0 :]
        reason = BuildStatusReason(build["error"], log_entries=entries[-20:]) if build.get("error") else None
        return TemplateBuildStatusResponse(build_info.build_id, build_info.template_id, TemplateBuildStatus(_STATUS.get(build["status"], "error")), entries, [str(e) for e in entries], reason)

    @classmethod
    def exists(cls, name: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> bool:
        """Whether you have a template of this name."""
        try:
            connect_client(api_key, domain).template(own_template(name))
            return True
        except SandboxesError as e:
            if e.status != 404:
                raise
            return False

    alias_exists = exists

    @classmethod
    def delete(cls, name: str, api_key: Optional[str] = None, domain: Optional[str] = None, **_: Any) -> None:
        """Deletes a template. Sandboxes that run from it keep running."""
        connect_client(api_key, domain).delete_template(own_template(name))
