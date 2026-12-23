"""sandbox.git, as E2B's: git commands with typed answers. Import its classes from quietrobot_sandboxes.e2b.

A user name and password are handed to git in the command's environment and answered only to the host they are for,
so they are never in the command, its audit log entry or the repository's settings."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from ._e2b_types import AuthenticationException, CommandExitException, CommandResult, InvalidArgumentException, SandboxException, _Row

__all__ = ["Git", "GitAuthException", "GitBranches", "GitFileStatus", "GitStatus", "GitUpstreamException"]


class GitAuthException(AuthenticationException):
    """The git server asked for a user name and password, or refused the ones it got."""

    _code = "git_auth"


class GitUpstreamException(SandboxException):
    """The branch follows no remote branch, so git doesn't know where to push or pull."""

    _code = "git_upstream"


@dataclass
class GitFileStatus(_Row):
    name: str
    #: conflict, renamed, copied, deleted, added, modified, typechange, untracked or unknown.
    status: str
    index_status: str
    working_tree_status: str
    staged: bool
    renamed_from: Optional[str] = None


@dataclass
class GitStatus(_Row):
    current_branch: Optional[str]
    upstream: Optional[str]
    ahead: int
    behind: int
    detached: bool
    file_status: List[GitFileStatus]

    def _count(self, status: str) -> int:
        return sum(f.status == status for f in self.file_status)

    @property
    def is_clean(self) -> bool:
        return not self.file_status

    @property
    def has_changes(self) -> bool:
        return bool(self.file_status)

    @property
    def has_staged(self) -> bool:
        return self.staged_count > 0

    @property
    def has_untracked(self) -> bool:
        return self.untracked_count > 0

    @property
    def has_conflicts(self) -> bool:
        return self.conflict_count > 0

    @property
    def total_count(self) -> int:
        return len(self.file_status)

    @property
    def staged_count(self) -> int:
        return sum(f.staged for f in self.file_status)

    @property
    def unstaged_count(self) -> int:
        return self.total_count - self.staged_count

    @property
    def untracked_count(self) -> int:
        return self._count("untracked")

    @property
    def conflict_count(self) -> int:
        return self._count("conflict")


@dataclass
class GitBranches(_Row):
    branches: List[str]
    current_branch: Optional[str]


# -- reading git's answers ---------------------------------------------------

_LABELS = (("U", "conflict"), ("R", "renamed"), ("C", "copied"), ("D", "deleted"), ("A", "added"), ("M", "modified"), ("T", "typechange"), ("?", "untracked"))
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
# Two status letters, the name, and for a rename the new name. Git quotes a name with a plain space in it, not one
# with another kind of space, such as U+3000.
_NAME = r'"(?:[^"\\]|\\.)*"|[^ ]+'
_CHANGE = re.compile(rf"(.)(.) ({_NAME})(?: -> ({_NAME}))?$")


def _name(text: str) -> str:
    if not text.startswith('"'):
        return text
    return re.sub(r"\\([0-7]{3}|.)", lambda m: chr(int(m[1], 8)) if len(m[1]) == 3 else _ESCAPES.get(m[1], m[1]), text[1:-1])


def _file(line: str) -> Optional[GitFileStatus]:
    m = _CHANGE.match(line)
    if not m:
        return None
    index, tree, name, new = m.groups()
    label = next((label for letter, label in _LABELS if letter in (index, tree)), "unknown")
    if index + tree in ("AA", "DD"):  # both sides added it, or both deleted it
        label = "conflict"
    return GitFileStatus(_name(new or name), label, index, tree, index not in " ?" and label != "conflict", _name(name) if new else None)


def git_status(output: str) -> GitStatus:
    """`git status --porcelain=1 -b` as a GitStatus."""
    head, _, rest = output.partition("\n")
    head, _, distance = head[3:].partition(" [")
    head = re.sub(r"^(No commits yet|Initial commit) on ", "", head)
    detached = head.startswith("HEAD (")
    branch, _, upstream = ("", "", "") if detached else head.partition("...")

    def count(word: str) -> int:
        m = re.search(rf"{word} (\d+)", distance)
        return int(m[1]) if m else 0

    files = [f for f in map(_file, rest.split("\n")) if f]
    return GitStatus(branch or None, upstream or None, count("ahead"), count("behind"), detached, files)


_AUTH = ("authentication failed", "terminal prompts disabled", "could not read username", "could not read password", "invalid username or password", "access denied", "permission denied (", "permission denied, please", "not authorized", "returned error: 401", "returned error: 403")  # fmt: skip
_UPSTREAM = ("no upstream", "no tracking information", "set the remote as upstream", "specify which branch you want to merge with")
_NO_UPSTREAM = {
    "push": "The branch has no upstream. Give push() a remote and a branch: set_upstream=True, the default, remembers them.",
    "pull": "The branch has no upstream. Give pull() a remote and a branch, or push once with set_upstream=True.",
}


def _explain(e: CommandExitException, action: str, asked: bool) -> Exception:
    said = f"{e.stderr}\n{e.stdout}".lower()
    if any(s in said for s in _AUTH):
        why = "refused the user name and password it was given" if asked else "needs a user name and a password or token"
        return GitAuthException(f"git {action}: the server {why}.\n{e.stderr}")
    if action in _NO_UPSTREAM and any(s in said for s in _UPSTREAM):
        return GitUpstreamException(_NO_UPSTREAM[action])
    return e


# -- commands ----------------------------------------------------------------

# What git asks for a user name and password. It reads them from the environment.
_ASK = '!f() { test "$1" = get && printf "username=%s\\npassword=%s\\n" "$QR_GIT_USER" "$QR_GIT_PASSWORD"; }; f'


class _Raw(str):
    """Part of a command that is already safe to put in it."""


def _git(*args: Any, path: Optional[str] = None) -> str:
    return " ".join(["git", *(["-C", shlex.quote(path)] if path else []), *(a if isinstance(a, _Raw) else shlex.quote(str(a)) for a in args)])


#: Takes the user name and password out of a web address, in the sandbox: your audit log keeps what a command prints.
_NO_LOGIN = "sed -E 's#^([Hh][Tt][Tt][Pp][Ss]?://)[^/?]*@#\\1#'"
#: The same for the lines of `git remote -v`, where the @ stays to say that there was one.
_NO_LOGINS = "sed -E 's#^([^[:space:]]+[[:space:]]+[Hh][Tt][Tt][Pp][Ss]?://)[^/?[:space:]]*@#\\1@#'"


def _name_of(what: str, value: str) -> str:
    """A name for git's command line. Git would read one that starts with a dash as an option."""
    if value.startswith("-"):
        raise InvalidArgumentException(f"A {what} can't start with a dash: {value}")
    return value


def _one_branch(branch: str) -> str:
    """A branch to push or pull. Git would read "a:b" as another branch there, ":a" as delete a, and "+a" as force."""
    if ":" in branch or branch.startswith("+"):
        raise InvalidArgumentException(f"Give one branch's name, with no : in it and no + in front: {branch}")
    return _name_of("branch", branch)


def _split(url: str) -> Tuple[str, str, str]:
    """An address without its user name and password, and those two."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or "@" not in u.netloc:
        return url, "", ""
    login, _, host = u.netloc.rpartition("@")
    user, _, password = login.partition(":")
    return urlunsplit(u._replace(netloc=host)), unquote(user), unquote(password)


def _login(url: str, username: Optional[str], password: Optional[str]) -> Tuple[List[Any], Dict[str, str]]:
    """The git options and environment that answer with this user name and password, to this address's host only."""
    if password and not username:
        raise InvalidArgumentException("A password or token needs a username too")
    if not username:
        return [], {}
    if any(c in f"{username}{password or ''}" for c in "\r\n\0"):
        raise InvalidArgumentException("A username or password can't have a line break in it")
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise InvalidArgumentException("A username and password work with an http(s) address only")
    helper = f"credential.{u.scheme}://{u.netloc}.helper"
    # The empty one drops the helpers set before, so none of them saves what this one answers.
    return ["-c", f"{helper}=", "-c", f"{helper}={_ASK}"], {"QR_GIT_USER": username, "QR_GIT_PASSWORD": password or ""}


def _with_login(url: str, username: str, password: str) -> str:
    u = urlsplit(url)
    return urlunsplit(u._replace(netloc=f"{quote(username, safe='')}:{quote(password, safe='')}@{u.netloc}"))


def _scope(scope: Optional[str], path: Optional[str]) -> Tuple[str, Optional[str]]:
    name = (scope or "global").strip().lower()
    if name not in ("global", "local", "system"):
        raise InvalidArgumentException("scope is global, local or system")
    if name == "local" and not path:
        raise InvalidArgumentException("scope local needs the repository's path")
    return f"--{name}", path if name == "local" else None


class Git:
    """Git in the sandbox: sandbox.git. E2B is dropping its own; commands.run("git ...") does the same.

    Every method also takes envs, user, cwd and timeout in seconds, as commands.run does. clone, push and pull have
    no time limit unless you give one."""

    def __init__(self, commands: Any):
        self._commands = commands

    def _run(self, cmd: str, envs: Optional[Dict[str, str]] = None, timeout: Optional[float] = 60, request_timeout: Optional[float] = None, **opts: Any) -> CommandResult:
        return self._commands.run(cmd, envs={"GIT_TERMINAL_PROMPT": "0", **(envs or {})}, timeout=timeout, **opts)

    def _remote(self, action: str, cmd: str, asked: bool, envs: Dict[str, str], opts: Dict[str, Any]) -> CommandResult:
        """A command that talks to a git server."""
        try:
            return self._run(cmd, **{"timeout": None, **opts, "envs": {**(opts.get("envs") or {}), **envs}})
        except CommandExitException as e:
            raise _explain(e, action, asked) from e

    def clone(
        self,
        url: str,
        path: Optional[str] = None,
        branch: Optional[str] = None,
        depth: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        *,
        dangerously_store_credentials: bool = False,
        **opts: Any,
    ) -> CommandResult:
        """Clones a repository. dangerously_store_credentials leaves the user name and password in its settings,
        where anything in the sandbox can read them."""
        clean, user, word = _split(url)
        username, password = username or user, password or word
        login, envs = _login(clean, username, password)
        args = [*login, "clone", *(["--branch", branch, "--single-branch"] if branch else []), *(["--depth", depth] if depth else []), "--", clean]
        cmd = _git(*args, *([path] if path else []))
        if dangerously_store_credentials and envs:
            folder = path or re.sub(r"\.git$", "", clean.rstrip("/").rpartition("/")[2])
            envs["QR_GIT_URL"] = _with_login(clean, username, password or "")
            cmd += " && " + _git("remote", "set-url", "origin", _Raw('"$QR_GIT_URL"'), path=folder)
        return self._remote("clone", cmd, bool(envs), envs, opts)

    def init(self, path: str, bare: bool = False, initial_branch: Optional[str] = None, **opts: Any) -> CommandResult:
        return self._run(_git("init", *(["--initial-branch", initial_branch] if initial_branch else []), *(["--bare"] if bare else []), _name_of("path", path)), **opts)

    def remote_add(self, path: str, name: str, url: str, fetch: bool = False, overwrite: bool = False, **opts: Any) -> CommandResult:
        """Adds a remote. overwrite changes the address of one that is there already."""
        if not name or not url:
            raise InvalidArgumentException("remote_add needs a name and an address")
        _name_of("remote", name), _name_of("remote's address", url)
        envs = {"QR_GIT_URL": url}
        at = _Raw('"$QR_GIT_URL"') if _split(url)[0] != url else url
        cmd = _git("remote", "add", name, at, path=path)
        if overwrite:
            cmd = f"{{ {_git('remote', 'get-url', name, path=path)} >/dev/null 2>&1 && {_git('remote', 'set-url', name, at, path=path)} || {cmd}; }}"
        if fetch:
            cmd += " && " + _git("fetch", name, path=path)
        return self._remote("fetch", cmd, at != url, envs if at != url else {}, opts if fetch else {"timeout": 60, **opts})

    def remote_get(self, path: str, name: str, **opts: Any) -> Optional[str]:
        """A remote's address, without a user name and password saved in an http(s) one, or None when there is no such remote."""
        if not name:
            raise InvalidArgumentException("remote_get needs the remote's name")
        return self._run(_git("remote", "get-url", _name_of("remote", name), path=path) + f" | {_NO_LOGIN}", **opts).stdout.strip() or None

    def status(self, path: str, **opts: Any) -> GitStatus:
        return git_status(self._run(_git("-c", "core.quotePath=false", "status", "--porcelain=1", "-b", path=path), **opts).stdout)

    def branches(self, path: str, **opts: Any) -> GitBranches:
        rows = [r.split("\t") for r in self._run(_git("for-each-ref", "--format=%(refname:lstrip=2)\t%(HEAD)", "refs/heads", path=path), **opts).stdout.split("\n") if r]
        return GitBranches([r[0] for r in rows], next((r[0] for r in rows if r[-1] == "*"), None))

    def create_branch(self, path: str, branch: str, **opts: Any) -> CommandResult:
        """Makes a branch and switches to it."""
        return self._run(_git("checkout", "-b", _name_of("branch", branch), path=path), **opts)

    def checkout_branch(self, path: str, branch: str, **opts: Any) -> CommandResult:
        return self._run(_git("checkout", _name_of("branch", branch), path=path), **opts)

    def delete_branch(self, path: str, branch: str, force: bool = False, **opts: Any) -> CommandResult:
        return self._run(_git("branch", "-D" if force else "-d", _name_of("branch", branch), path=path), **opts)

    def add(self, path: str, files: Optional[Sequence[str]] = None, all: bool = True, **opts: Any) -> CommandResult:
        """Stages these files, or everything."""
        return self._run(_git("add", *(["--", *files] if files else ["-A" if all else "."]), path=path), **opts)

    def commit(
        self, path: str, message: str, author_name: Optional[str] = None, author_email: Optional[str] = None, allow_empty: bool = False, **opts: Any
    ) -> CommandResult:
        who = [a for k, v in (("name", author_name), ("email", author_email)) if v for a in ("-c", f"user.{k}={v}")]
        return self._run(_git(*who, "commit", "-m", message, *(["--allow-empty"] if allow_empty else []), path=path), **opts)

    def reset(self, path: str, mode: Optional[str] = None, target: Optional[str] = None, paths: Optional[Sequence[str]] = None, **opts: Any) -> CommandResult:
        if mode and mode not in ("soft", "mixed", "hard", "merge", "keep"):
            raise InvalidArgumentException("mode is soft, mixed, hard, merge or keep")
        return self._run(_git("reset", *([f"--{mode}"] if mode else []), *([_name_of("target", target)] if target else []), *(["--", *paths] if paths else []), path=path), **opts)

    def restore(
        self, path: str, paths: Sequence[str], staged: Optional[bool] = None, worktree: Optional[bool] = None, source: Optional[str] = None, **opts: Any
    ) -> CommandResult:
        """Undoes changes to files, or with staged=True unstages them."""
        if worktree is None:
            worktree = not staged
        if not paths or not (staged or worktree):
            raise InvalidArgumentException("restore needs at least one path, and staged or worktree")
        what = [f for f, on in (("--worktree", worktree), ("--staged", staged)) if on]
        return self._run(_git("restore", *what, *(["--source", source] if source else []), "--", *paths, path=path), **opts)

    def push(
        self,
        path: str,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        set_upstream: bool = True,
        username: Optional[str] = None,
        password: Optional[str] = None,
        **opts: Any,
    ) -> CommandResult:
        """Pushes the branch, or the current one. With a remote, set_upstream makes the branch follow it from then on."""
        _name_of("remote", remote or ""), _one_branch(branch or "")
        first, login, envs, only = self._to_remote("push", path, remote, username, password, opts)
        remote = remote or only or ("origin" if branch else None)
        keep = set_upstream and bool(remote)
        # Git won't guess the name a new branch gets there: HEAD is its own.
        branch = branch or ("HEAD" if keep else None)
        args = ["push", *(["--set-upstream"] if keep else []), *([remote] if remote else []), *([branch] if branch else [])]
        return self._remote("push", first + _git(*login, *args, path=path), bool(username), envs, opts)

    def pull(
        self, path: str, remote: Optional[str] = None, branch: Optional[str] = None, username: Optional[str] = None, password: Optional[str] = None, **opts: Any
    ) -> CommandResult:
        _name_of("remote", remote or ""), _one_branch(branch or "")
        first, login, envs, only = self._to_remote("fetch", path, remote, username, password, opts)
        args = ["pull", *([remote or only or "origin"] if remote or branch else []), *([branch] if branch else [])]
        return self._remote("pull", first + _git(*login, *args, path=path), bool(username), envs, opts)

    def _to_remote(
        self, way: str, path: str, remote: Optional[str], username: Optional[str], password: Optional[str], opts: Dict[str, Any]
    ) -> Tuple[str, List[Any], Dict[str, str], Optional[str]]:
        """What to run before a push or pull and what to add to it, so the remote gets this user name and password, and
        the remote's name."""
        if not username and not password:
            return "", [], {}, None
        listed = f'all="$({_git("remote", "-v", path=path)})" && printf "%s\\n" "$all" | {_NO_LOGINS}'
        rows = [r.split() for r in self._run(listed, **opts).stdout.splitlines()]
        found: Dict[str, str] = {}
        for r in rows:
            if len(r) > 2 and r[2] == f"({way})" and remote in (None, r[0]):
                found.setdefault(r[0], r[1])  # the first of several, as get-url below gives it
        if len(found) != 1:
            raise InvalidArgumentException(f"There is no remote {remote}" if remote else f"Name the remote: this repository has {len(found)}")
        name, url = next(iter(found.items()))
        clean = _split(url)[0]
        login, envs = _login(clean, username, password)
        first = ""
        if clean != url:
            # One saved in the address would be used before ours. The sandbox reads it, so no command or output has it.
            saved = _git("remote", "get-url", *(["--push"] if way == "push" else []), name, path=path)
            # Read before, not inside the push: a rule that holds `git ... push` has to know it for one.
            first = f'QR_GIT_SAVED="$({saved})" && '
            login += ["-c", _Raw(shlex.quote(f"url.{clean}.insteadOf=") + '"$QR_GIT_SAVED"')]
        return first, login, envs, name

    def set_config(self, key: str, value: str, scope: str = "global", path: Optional[str] = None, **opts: Any) -> CommandResult:
        """scope: global, system, or local with the repository's path."""
        if not key:
            raise InvalidArgumentException("set_config needs a key")
        where, repo = _scope(scope, path)
        return self._run(_git("config", where, _name_of("key", key), value, path=repo), **opts)

    def get_config(self, key: str, scope: str = "global", path: Optional[str] = None, **opts: Any) -> Optional[str]:
        """The value, or None when it isn't set."""
        if not key:
            raise InvalidArgumentException("get_config needs a key")
        where, repo = _scope(scope, path)
        return self._run(_git("config", where, "--get", _name_of("key", key), path=repo) + " || true", **opts).stdout.strip() or None

    def dangerously_authenticate(self, username: str, password: str, host: str = "github.com", protocol: str = "https", **opts: Any) -> CommandResult:
        """Saves a user name and password for every git command in the sandbox. They are kept in plain text in
        ~/.git-credentials: use a short-lived token, or give clone, push and pull theirs instead."""
        if not username or not password:
            raise InvalidArgumentException("dangerously_authenticate needs a username and a password")
        _, envs = _login(f"{protocol}://{host}", username, password)
        save = _git("config", "--global", "credential.helper", "store")
        told = "printf 'protocol=%s\\nhost=%s\\nusername=%s\\npassword=%s\\n\\n'"
        cmd = f'{save} && {told} {shlex.quote(protocol)} {shlex.quote(host)} "$QR_GIT_USER" "$QR_GIT_PASSWORD" | git credential approve'
        return self._run(cmd, **{**opts, "envs": {**(opts.get("envs") or {}), **envs}})

    def configure_user(self, name: str, email: str, scope: str = "global", path: Optional[str] = None, **opts: Any) -> CommandResult:
        """The name and email commits are made with."""
        if not name or not email:
            raise InvalidArgumentException("configure_user needs a name and an email")
        where, repo = _scope(scope, path)
        return self._run(f"{_git('config', where, 'user.name', name, path=repo)} && {_git('config', where, 'user.email', email, path=repo)}", **opts)
