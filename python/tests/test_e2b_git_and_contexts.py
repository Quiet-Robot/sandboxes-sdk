"""The E2B layer's git, code contexts and fork. Commands run in a real shell with a home folder of their own, so
these see what git and the kernel do."""

import asyncio
import base64
import http.server
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

from quietrobot_sandboxes import _e2b_git, client, e2b
from quietrobot_sandboxes.e2b import AsyncSandbox, Sandbox

USER, TOKEN = "octo@example", "s3cret/+ token"
AT = "2026-12-23T10:00:00.000Z"

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


class Shell:
    """An API whose commands run here."""

    def __init__(self, home: Path):
        self.home = home
        self.ran: List[Dict[str, Any]] = []
        self.printed: List[str] = []
        self.bodies: Dict[str, Any] = {}
        self.clone: Dict[str, Any] = {}

    def info(self, sandbox_id: str = "sbx_1") -> Dict[str, Any]:
        return {"id": sandbox_id, "status": "running", "template": "base", "createdAt": AT, "deadlineAt": AT, "cpus": 1, "memoryMb": 2048}

    def __call__(self, _client: Any, method: str, path: str, body: Any = None, **_: Any) -> Any:
        self.bodies[path] = body
        if path.endswith("/clone"):
            return dict(self.clone)
        if path.endswith("/exec"):
            self.ran.append(body)
            env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", **(body.get("env") or {})}
            p = subprocess.run(["bash", "-c", body["cmd"]], cwd=self.home, env=env, input=body.get("stdin") or "", capture_output=True, text=True, timeout=30)
            self.printed.append(p.stdout)
            self.last = {"id": f"ex_{uuid.uuid4().hex}", "status": "completed" if p.returncode == 0 else "failed", "exitCode": p.returncode, "stdout": p.stdout, "stderr": p.stderr}
            return dict(self.last, status="running") if body.get("background") else self.last
        if "/output" in path:
            return {"stdout": self.last["stdout"], "stderr": self.last["stderr"], "out": 1, "err": 1, "done": True, "exitCode": self.last["exitCode"]}
        if path.startswith("/executions/"):
            return self.last
        return self.info(path.split("/")[2] if path.count("/") > 1 else "sbx_1")

    def git(self, *args: str, cwd: str = ".") -> str:
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", *args], cwd=self.home / cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def shell(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Shell]:
    home = tmp_path / "home"
    home.mkdir()
    fake = Shell(home)
    monkeypatch.setenv("QR_API_KEY", "qr_live_x")
    monkeypatch.setattr(client.Sandboxes, "request", lambda self, *a, **k: fake(self, *a, **k))
    yield fake
    if list(home.glob(".qr/kernel*.py")):
        for name in ["", *(c["id"] for c in Sandbox().raw.code_contexts())]:
            kernel = next(home.glob(".qr/kernel*.py"))
            subprocess.run(["python3", str(kernel), "remove" if name else "restart", *([name] if name else [])], env={**os.environ, "HOME": str(home)}, check=False)


@pytest.fixture
def repo(shell: Shell) -> Any:
    sbx = Sandbox()
    sbx.git.init("repo", initial_branch="main")
    sbx.git.configure_user("Ada L", "ada@example.com")
    sbx.files_at = lambda name, text: (shell.home / "repo" / name).write_text(text)  # type: ignore[attr-defined]
    return sbx


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Any]:
    """A git server over http that wants USER and TOKEN, with one repository: /team/app.git."""
    root = tmp_path / "served"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(root / "team" / "app.git")], check=True)
    subprocess.run(["git", "-C", str(root / "team" / "app.git"), "config", "http.receivepack", "true"], check=True)
    want = "Basic " + base64.b64encode(f"{USER}:{TOKEN}".encode()).decode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self) -> None:
            if self.headers.get("Authorization") != want:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="git"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path, _, query = self.path.partition("?")
            env = {
                **os.environ,
                "GIT_PROJECT_ROOT": str(root),
                "GIT_HTTP_EXPORT_ALL": "1",
                "PATH_INFO": path,
                "QUERY_STRING": query,
                "REQUEST_METHOD": self.command,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
                "REMOTE_USER": "octo",
            }
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            out = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True).stdout
            head, _, rest = out.partition(b"\r\n\r\n")
            headers = dict(h.split(": ", 1) for h in head.decode().split("\r\n"))
            self.send_response(int(headers.pop("Status", "200").split()[0]))
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(rest)))
            self.end_headers()
            self.wfile.write(rest)

        do_GET = do_POST = answer

        def log_message(self, *_: Any) -> None:
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/team/app.git"
    httpd.shutdown()
    httpd.server_close()


# -- git ---------------------------------------------------------------------


def test_a_repository_from_nothing_to_a_commit(repo: Any, shell: Shell) -> None:
    git = repo.git
    assert git.status("repo").current_branch == "main"
    repo.files_at("a.txt", "one")
    repo.files_at('odd "é name".txt', "two")
    s = git.status("repo")
    assert [f.name for f in s.file_status] == ["a.txt", 'odd "é name".txt']
    assert (s.has_untracked, s.has_staged, s.is_clean, s.untracked_count) == (True, False, False, 2)
    git.add("repo", ["a.txt"])
    assert [(f.name, f.status, f.staged) for f in git.status("repo").file_status][0] == ("a.txt", "added", True)
    git.add("repo")
    git.commit("repo", "It's a \"first\" one; $HOME", author_name="Bo", author_email="bo@example.com")
    assert shell.git("log", "-1", "--format=%an <%ae>|%cn|%s", cwd="repo") == "Bo <bo@example.com>|Bo|It's a \"first\" one; $HOME"
    git.commit("repo", "empty", allow_empty=True)
    assert git.status("repo").is_clean

    shell.git("mv", "a.txt", "b c.txt", cwd="repo")
    f = git.status("repo").file_status[0]
    assert (f.status, f.name, f.renamed_from) == ("renamed", "b c.txt", "a.txt")
    git.reset("repo", mode="hard", target="HEAD~1")
    assert git.status("repo").is_clean
    repo.files_at("a.txt", "changed")
    f = git.status("repo").file_status[0]
    assert (f.status, f.index_status, f["working_tree_status"], f.staged) == ("modified", " ", "M", False)
    git.add("repo")
    git.restore("repo", ["a.txt"], staged=True)
    assert git.status("repo").unstaged_count == 1
    git.restore("repo", ["a.txt"])
    assert git.status("repo").is_clean


def test_branches_and_settings(repo: Any, shell: Shell) -> None:
    git = repo.git
    git.commit("repo", "one", allow_empty=True)
    git.create_branch("repo", "feature")
    b = git.branches("repo")
    assert (sorted(b.branches), b.current_branch) == (["feature", "main"], "feature")
    git.commit("repo", "two", allow_empty=True)
    git.checkout_branch("repo", "main")
    with pytest.raises(e2b.CommandExitException, match="not fully merged"):
        git.delete_branch("repo", "feature")
    git.delete_branch("repo", "feature", force=True)
    assert git.branches("repo").branches == ["main"]
    shell.git("checkout", "-q", "--detach", cwd="repo")
    s = git.status("repo")
    assert (s.detached, s.current_branch) == (True, None)
    b = git.branches("repo")
    assert (b.branches, b.current_branch) == (["main"], None)

    assert git.get_config("user.name") == "Ada L"
    git.set_config("user.name", "Local", scope="local", path="repo")
    assert (git.get_config("user.name", scope="local", path="repo"), git.get_config("nope.nope")) == ("Local", None)
    for bad in (lambda: git.set_config("a.b", "c", scope="local"), lambda: git.get_config("a.b", scope="world"), lambda: git.reset("repo", mode="soft --x"), lambda: git.restore("repo", [])):
        with pytest.raises(e2b.InvalidArgumentException):
            bad()


def test_a_password_reaches_the_server_and_nothing_else(repo: Any, shell: Shell, server: str) -> None:
    git = repo.git
    # A helper that would write down any password git learns.
    git.set_config("credential.helper", "store")
    git.commit("repo", "one", allow_empty=True)
    git.remote_add("repo", "origin", server)
    assert (git.remote_get("repo", "origin"), git.remote_get("repo", "other")) == (server, None)
    with pytest.raises(e2b.GitAuthException, match="needs a user name"):
        git.push("repo", "origin", "main")
    with pytest.raises(e2b.GitAuthException, match="refused"):
        git.push("repo", username=USER, password="wrong")
    git.push("repo", username=USER, password=TOKEN)
    s = git.status("repo")
    assert (s.upstream, s.ahead, s.behind) == ("origin/main", 0, 0)

    git.clone(server, "copy", branch="main", depth=1, username=USER, password=TOKEN)
    login = server.replace("//", "//octo%40example:s3cret%2F%2B%20token@")
    git.clone(login)
    assert shell.git("remote", "get-url", "origin", cwd="app") == server
    git.commit("app", "two", allow_empty=True)
    git.push("app", username=USER, password=TOKEN)
    git.pull("copy", username=USER, password=TOKEN)
    git.pull("repo", "origin", "main", username=USER, password=TOKEN)
    assert [shell.git("log", "-1", "--format=%s", cwd=d) for d in ("copy", "repo")] == ["two", "two"]
    git.commit("app", "three", allow_empty=True)
    assert git.status("app").ahead == 1

    assert not (shell.home / ".git-credentials").exists()
    assert not any("s3cret" in x["cmd"] or USER in x["cmd"] for x in shell.ran)
    assert not any("s3cret" in f.read_text(errors="replace") for f in shell.home.rglob("*") if f.is_file())


def test_a_password_that_is_meant_to_stay(repo: Any, shell: Shell, server: str) -> None:
    git = repo.git
    git.dangerously_authenticate(USER, TOKEN, host=server.split("/")[2], protocol="http")
    git.commit("repo", "one", allow_empty=True)
    git.remote_add("repo", "origin", server, fetch=True)
    git.push("repo", "origin", "main")
    (shell.home / ".git-credentials").unlink()

    git.clone(server, "kept", username=USER, password=TOKEN, dangerously_store_credentials=True)
    git.pull("kept")
    # The user name and password given win over the ones saved in the address.
    stale = server.replace("//", "//octo:old@")
    git.remote_add("kept", "origin", stale, overwrite=True)
    with pytest.raises(e2b.GitAuthException):
        git.pull("kept")
    git.pull("kept", username=USER, password=TOKEN)
    # What a command prints is kept too, so asking for the address leaves them out.
    assert shell.git("remote", "get-url", "origin", cwd="kept") == stale
    assert git.remote_get("kept", "origin") == server
    assert not any("s3cret" in x["cmd"] or ":old@" in x["cmd"] for x in shell.ran)
    assert not any("s3cret" in out or ":old@" in out for out in shell.printed)


def test_git_says_what_is_missing(repo: Any, server: str) -> None:
    git = repo.git
    git.commit("repo", "one", allow_empty=True)
    git.remote_add("repo", "origin", server)
    with pytest.raises(e2b.GitUpstreamException, match="set_upstream"):
        git.push("repo")
    git.init("public", bare=True)
    git.remote_add("repo", "origin", "../public", overwrite=True)
    with pytest.raises(e2b.GitUpstreamException, match="pull"):
        git.pull("repo")
    git.remote_add("repo", "second", server)
    for bad in (
        lambda: git.push("repo", password="x"),
        lambda: git.push("repo", username="a", password="b"),
        lambda: git.push("repo", "third", username="a", password="b"),
        lambda: git.clone("git@example.com:a/b.git", username="a", password="b"),
        lambda: git.clone(server, username="a\nhost=evil", password="b"),
    ):
        with pytest.raises(e2b.InvalidArgumentException):
            bad()


def test_a_login_goes_to_the_first_of_several_push_addresses(repo: Any, server: str, shell: Shell, tmp_path: Path) -> None:
    git = repo.git
    git.commit("repo", "one", allow_empty=True)
    git.remote_add("repo", "origin", server)
    second = tmp_path / "second.git"
    subprocess.run(["git", "init", "-q", "--bare", str(second)], check=True)
    for url in (server.replace("://", "://ada:old@"), str(second)):
        shell.git("config", "--add", "remote.origin.pushurl", url, cwd="repo")
    git.push("repo", branch="main", username=USER, password=TOKEN)
    one = shell.git("rev-parse", "main", cwd="repo")
    assert [shell.git("ls-remote", str(d), "refs/heads/main").split()[0] for d in (tmp_path / "served/team/app.git", second)] == [one, one]


def test_a_file_both_sides_added_is_a_conflict(repo: Any, shell: Shell) -> None:
    git = repo.git
    git.commit("repo", "one", allow_empty=True)
    for branch in ("theirs", "ours"):
        git.checkout_branch("repo", "main")
        git.create_branch("repo", branch)
        (shell.home / "repo" / "config.json").write_text(branch)
        git.add("repo")
        git.commit("repo", branch)
    with pytest.raises(subprocess.CalledProcessError):
        shell.git("merge", "theirs", cwd="repo")
    s = git.status("repo")
    assert [(f.index_status + f.working_tree_status, f.status, f.staged) for f in s.file_status] == [("AA", "conflict", False)]
    assert (s.has_conflicts, s.conflict_count, s.has_staged) == (True, 1, False)
    assert _e2b_git.git_status("## main\nDD old.txt\n").has_conflicts


@pytest.mark.parametrize("space", ["\u3000", "\u00a0", "\u2028", "\x85"])
def test_a_name_with_another_kind_of_space_is_a_change(repo: Any, shell: Shell, space: str) -> None:
    (shell.home / "repo" / f"a{space}b.txt").write_text("one")
    s = repo.git.status("repo")
    assert ([f.name for f in s.file_status], s.is_clean) == ([f"a{space}b.txt"], False)


def test_a_folder_that_cannot_be_written_is_not_a_login(repo: Any) -> None:
    said = lambda stderr: _e2b_git._explain(e2b.CommandExitException(stderr, "", 128), "clone", False)  # noqa: E731
    assert not isinstance(said("fatal: could not create work tree dir '/opt/app': Permission denied"), e2b.GitAuthException)
    for stderr in ("git@github.com: Permission denied (publickey).", "Permission denied, please try again."):
        assert isinstance(said(stderr), e2b.GitAuthException)


def test_git_takes_the_options_of_a_command(repo: Any, shell: Shell) -> None:
    with pytest.raises(e2b.CommandExitException):
        repo.git.status("missing", envs={"A": "1"}, cwd=str(shell.home), timeout=5)
    sent = shell.ran[-1]
    assert (sent["env"], sent["cwd"], sent["timeoutMs"]) == ({"GIT_TERMINAL_PROMPT": "0", "A": "1"}, str(shell.home), 5000)


# -- code contexts -----------------------------------------------------------


def test_contexts_keep_their_own_variables(shell: Shell) -> None:
    (shell.home / "data").mkdir()
    sbx = Sandbox()
    a, b = sbx.create_code_context(cwd=str(shell.home / "data")), sbx.create_code_context(language="python")
    assert (a.cwd, a.language, a.id != b.id) == (str(shell.home / "data"), "python", True)
    sbx.run_code("x = 1", context=a)
    assert sbx.run_code("import os; os.getcwd()", context=a).text == repr(str(shell.home / "data"))
    sbx.run_code("x = 2", context=b.id)
    sbx.run_code("x = 3")
    assert [sbx.run_code("x", context=c).text for c in (a, b, None)] == ["1", "2", "3"]
    assert [c.id for c in sbx.list_code_contexts()] == [a.id, b.id]
    # By a name of one's own, which its first cell makes.
    sbx.raw.run_code("x = 4", context="mine")
    assert sbx.raw.run_code("x", context="mine")["results"][0]["text"] == "4"
    with pytest.raises(client.SandboxesError, match="letters, digits"):
        sbx.raw.run_code("x", context="a; id")
    assert sbx.raw.create_code_context("mine")["id"] == "mine"  # the same again
    with pytest.raises(Exception, match="already a context mine in another folder"):
        sbx.raw.create_code_context("mine", cwd="data")
    sbx.restart_code_context(a)
    assert sbx.run_code("x", context=a).error.name == "NameError"
    sbx.remove_code_context(a)
    for gone in (lambda: sbx.run_code("1", context=a), lambda: sbx.remove_code_context(a), lambda: sbx.restart_code_context(a.id)):
        with pytest.raises(e2b.NotFoundException, match="no context"):
            gone()
    for bad in (lambda: sbx.create_code_context(language="r"), lambda: sbx.run_code("1", language="python", context=b), lambda: sbx.create_code_context(cwd="/no/such/folder")):
        with pytest.raises(e2b.InvalidArgumentException):
            bad()


# -- fork --------------------------------------------------------------------


def test_fork_is_a_copy_with_its_memory(shell: Shell) -> None:
    shell.clone = {"sandboxes": [shell.info("sbx_2")], "errors": [{"code": "busy", "message": "No room"}]}
    copy, failed = Sandbox().fork(count=2, timeout=600)
    assert shell.bodies["/sandboxes/sbx_1/clone"] == {"count": 2, "name": None, "timeoutSec": 600}
    assert isinstance(copy, Sandbox) and copy.sandbox_id == "sbx_2" and copy.git
    assert isinstance(failed, e2b.ServiceBusyException)
    Sandbox.fork("sbx_9")
    assert shell.bodies["/sandboxes/sbx_9/clone"]["count"] == 1
    with pytest.raises(e2b.InvalidArgumentException, match="1 to 10"):
        Sandbox.fork("sbx_9", count=20)


# -- to await ----------------------------------------------------------------


def test_the_async_sandbox_has_them_too(shell: Shell) -> None:
    async def go() -> None:
        sbx = await AsyncSandbox.create()
        await sbx.git.init("repo", initial_branch="dev")
        assert (await sbx.git.status("repo")).current_branch == "dev"
        c = await sbx.create_code_context()
        await sbx.run_code("y = 5", context=c)
        assert (await sbx.run_code("y", context=c)).text == "5"
        assert [x.id for x in await sbx.list_code_contexts()] == [c.id]
        await sbx.restart_code_context(c)
        await sbx.remove_code_context(c)
        shell.clone = {"sandboxes": [shell.info("sbx_2")]}
        for forks in (await sbx.fork(), await AsyncSandbox.fork("sbx_1", count=1)):
            assert isinstance(forks[0], AsyncSandbox) and forks[0].sandbox_id == "sbx_2"

    asyncio.run(go())
    assert {n for n in dir(e2b.Git) if n[0] != "_"} == {n for n in dir(e2b.AsyncGit) if n[0] != "_"}


@pytest.mark.parametrize(
    "call",
    [
        lambda g: g.push("repo", branch="--mirror"),
        lambda g: g.push("repo", remote="--all"),
        lambda g: g.pull("repo", branch="--upload-pack=touch x"),
        lambda g: g.pull("repo", remote="--all"),
        lambda g: g.create_branch("repo", "--detach"),
        lambda g: g.checkout_branch("repo", "--force"),
        lambda g: g.delete_branch("repo", "--all"),
        lambda g: g.reset("repo", target="--hard"),
        lambda g: g.remote_add("repo", "--mirror=push", "https://example.com/a.git"),
        lambda g: g.remote_add("repo", "origin", "--fetch"),
        lambda g: g.remote_get("repo", "--all"),
        lambda g: g.init("--bare"),
        lambda g: g.set_config("--unset", "user.name"),
        lambda g: g.get_config("--list"),
    ],
)
def test_a_name_that_git_would_read_as_an_option_is_refused(shell: Shell, call: Any) -> None:
    git = Sandbox.create().git
    before = len(shell.ran)
    with pytest.raises(e2b.InvalidArgumentException, match="can't start with a dash"):
        call(git)
    assert len(shell.ran) == before


@pytest.mark.parametrize("branch", [":main", "main:other", "+main"])
def test_push_and_pull_take_one_branch(shell: Shell, branch: str) -> None:
    git = Sandbox.create().git
    before = len(shell.ran)
    for call in (git.push, git.pull):
        with pytest.raises(e2b.InvalidArgumentException, match="one branch's name"):
            call("repo", branch=branch)
    assert len(shell.ran) == before
