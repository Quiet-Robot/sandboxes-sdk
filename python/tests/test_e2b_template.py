"""E2B's template builder: the Dockerfile a chain of calls becomes, the files that go along, and the build it asks for."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import tarfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from quietrobot_sandboxes import cli, client
from quietrobot_sandboxes._pack import Ignore, pack

# How the layer runs something as root, the template's PATH kept.
ROOT = 'sudo -E PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"'
from quietrobot_sandboxes.e2b import (
    AsyncTemplate, BuildException, FileUploadException, InvalidArgumentException, LogEntryEnd, LogEntryStart, Sandbox, SandboxesError, Template, TemplateBuildStatus,
    default_build_logger, wait_for_port, wait_for_timeout, wait_for_url,
)  # fmt: skip


def names(packed: bytes) -> List[str]:
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        return tar.getnames()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for path in ("app/main.py", "app/sub/x.txt", "node_modules/left/index.js", ".git/HEAD", "a.txt", "b.txt", "keep/secret.env"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(path)
    return tmp_path


# -- the files ---------------------------------------------------------------


def test_a_folder_goes_without_git_and_node_modules(folder: Path):
    assert names(pack(folder)) == ["a.txt", "app", "app/main.py", "app/sub", "app/sub/x.txt", "b.txt", "keep", "keep/secret.env"]


def test_dockerignore_decides_what_is_left_out(folder: Path):
    (folder / ".dockerignore").write_text("# secrets\n**/*.env\nnode_modules\n.git\napp\n!app/main.py\n")
    assert names(pack(folder)) == [".dockerignore", "a.txt", "app/main.py", "b.txt", "keep"]


def test_only_what_is_copied_is_packed(folder: Path):
    assert names(pack(folder, ["*.txt", "app/sub"])) == ["a.txt", "b.txt", "app/sub", "app/sub/x.txt"]
    with pytest.raises(FileNotFoundError, match="No file matches"):
        pack(folder, ["gone"])
    with pytest.raises(FileNotFoundError, match="left out"):
        pack(folder, ["a.txt"], ignore=["*.txt"])


def test_links_stay_links_unless_followed(folder: Path):
    os.symlink("a.txt", folder / "link")
    for follow, kind in (((), tarfile.SYMTYPE), (("link",), tarfile.REGTYPE)):
        with tarfile.open(fileobj=io.BytesIO(pack(folder, ["link"], follow=follow))) as tar:
            assert tar.getmember("link").type == kind


def test_links_are_followed_in_the_whole_folder_too(folder: Path):
    (folder.parent / "shared").mkdir()
    (folder.parent / "shared" / "s.txt").write_text("s")
    os.symlink("../shared", folder / "shared")
    os.symlink("a.txt", folder / "link")
    assert "shared/s.txt" in names(Template(file_context_path=folder).copy(".", "/app", resolve_symlinks=True)._files())
    with tarfile.open(fileobj=io.BytesIO(Template(file_context_path=folder).copy(".", "/app").copy("shared", "/s", resolve_symlinks=True)._files())) as tar:
        assert (tar.getmember("shared").type, tar.getmember("link").type) == (tarfile.DIRTYPE, tarfile.SYMTYPE)


def test_ignore_patterns():
    ignore = Ignore(["*.log", "**/tmp", "build/*", "!build/keep", "/docs/"])
    assert [p for p in ("x.log", "a/x.log", "a/b/tmp/f", "build/x/y", "build/keep/z", "docs/a", "a/docs") if ignore(p)] == ["x.log", "a/b/tmp/f", "build/x/y", "docs/a"]


def test_ignore_lines_count_however_they_are_written(folder: Path):
    # As Windows editors save it, with a mark at the start.
    (folder / ".dockerignore").write_bytes("a.txt\r\nkeep//secret.env\r\napp/./sub\r\nnope/../b.txt\r\n".encode("utf-8-sig"))
    assert not {"a.txt", "b.txt", "keep/secret.env", "app/sub", "app/sub/x.txt"} & set(names(pack(folder)))


def test_a_folder_copied_by_name_goes_even_when_it_is_left_out_of_the_whole(folder: Path):
    packed = names(Template(file_context_path=folder).copy(".", "/app").copy("node_modules", "/app/node_modules")._files())
    assert "node_modules/left/index.js" in packed and ".git/HEAD" not in packed
    (folder / ".dockerignore").write_text("node_modules\n")
    with pytest.raises(FileUploadException, match="left out"):
        Template(file_context_path=folder).copy(".", "/app").copy("node_modules", "/app/node_modules")._files()


def test_a_link_round_in_a_circle_is_named(folder: Path):
    os.symlink(".", folder / "one")
    os.symlink(".", folder / "two")
    assert "one" in names(pack(folder))
    with pytest.raises(FileUploadException, match="one is a link to a folder it is in"):
        Template(file_context_path=folder).copy(".", "/app", resolve_symlinks=True)._files()


# -- the Dockerfile ----------------------------------------------------------


def lines(template: Any) -> List[str]:
    return Template.to_dockerfile(template).splitlines()


def test_where_a_template_starts():
    assert lines(Template())[0] == "FROM quietrobot/base"
    assert lines(Template().from_node_image("24"))[0] == "FROM node:24"
    assert lines(Template().from_image("e2bdev/base:latest"))[0] == "FROM quietrobot/base"
    assert lines(Template().from_template("code-interpreter-v1"))[0] == "FROM quietrobot/code-interpreter"
    assert lines(Template().from_template("claude"))[0] == "FROM quietrobot/coding-agent"
    for wrong in (lambda t: t.from_image("x", "me", "secret"), lambda t: t.from_aws_registry("x"), lambda t: t.from_template("mcp-gateway"), lambda t: t.add_mcp_server("exa")):
        with pytest.raises(InvalidArgumentException):
            wrong(Template())


def test_steps_run_as_the_e2b_user_in_its_home():
    text = Template.to_dockerfile(Template().from_node_image().run_cmd(["echo 'a'", "echo b"]).apt_install("git curl").npm_install(["pnpm", "typescript@>=5"], g=True))
    assert "USER 1000:1000\nRUN <<'QR_RUN'\nexport HOME=/home/user\n" in text
    assert """-c 'echo '"'"'a'"'"' && echo b'""" in text
    assert "USER 0:0\nRUN <<'QR_RUN'\nexport HOME=/root\n" in text and "apt-get install -y git curl'" in text
    assert """npm install -g pnpm '"'"'typescript@>=5'"'"''""" in text


def test_sudo_works_while_building_and_leaves_no_rule_behind():
    text = Template.to_dockerfile(Template().from_ubuntu_image().run_cmd("sudo apt-get update"))
    assert "/etc/sudoers.d/qr-build" in text and text.rstrip().endswith("rm -f /etc/sudoers.d/qr-build\nQR_RUN")
    assert "sudoers" not in Template.to_dockerfile(Template().from_ubuntu_image().run_cmd("echo pseudosudoku"))
    assert "pacman -Sy --noconfirm sudo" in Template.to_dockerfile(Template().from_arch_image().run_cmd("sudo true"))
    assert "/usr/bin/sudo \"$@\"" in Template.to_dockerfile(Template().run_cmd("sudo true"))


def test_usr_local_is_writable_only_while_building():
    text = Template.to_dockerfile(Template().from_python_image())
    assert text.index("chmod a+w") < text.index("chmod go-w")
    assert "/usr/local" not in Template.to_dockerfile(Template())


def test_copies_land_where_e2b_puts_them():
    t = Template().set_workdir("/home/user/app").copy("a.txt", ".").copy("a.txt", "b.txt", mode=0o755).copy(["a", "b"], "/srv", user="root").copy_items([{"src": "x/", "dest": "/y/", "forceUpload": True}])
    copies = [line for line in lines(t) if line.startswith("COPY")]
    assert copies == [
        'COPY --chown=1000:1000 ["a.txt", "/home/sandbox/app/"]',
        'COPY --chown=1000:1000 --chmod=755 ["a.txt", "/home/sandbox/app/b.txt"]',
        'COPY --chown=0:0 ["a", "/srv/"]',
        'COPY --chown=0:0 ["b", "/srv/"]',
        'COPY --chown=1000:1000 ["x", "/y/"]',
    ]
    for outside in ("/etc/passwd", "../x", "a/../../x"):
        with pytest.raises(InvalidArgumentException, match="outside"):
            Template().copy(outside, "/x")


def test_values_of_variables_are_kept_as_they_are():
    t = Template().set_envs({"A": 'say "hi" \\ $5 $HOME_X'}).set_envs({"B": "$PATH:/x ${A}"})
    assert 'ENV A="say \\"hi\\" \\\\ \\$5 \\$HOME_X"' in lines(t)
    assert 'ENV B="$PATH:/x ${A}"' in lines(t)
    with pytest.raises(InvalidArgumentException):
        Template().set_envs({"A": "1\nRUN x"})


def test_the_start_command_and_what_says_it_is_ready():
    t = Template().set_workdir("/home/user/app").set_start_cmd("npm run dev", wait_for_port(3000))
    assert t._start_command() == {"cmd": "npm run dev", "port": 3000, "timeoutSec": 75, "cwd": "/home/user/app"}
    t = Template().set_user("root").set_start_cmd("nginx", wait_for_url("http://localhost:80/x"))
    assert t._start_command()["cmd"] == f"{ROOT} sh -c nginx" and "localhost:80/x" in t._start_command()["readyCmd"]
    assert Template().set_ready_cmd(wait_for_timeout(2500))._start_command()["readyCmd"] == "sleep 2"
    assert Template()._start_command() is None


def test_a_dockerfile_brings_its_files_and_its_start_command(folder: Path):
    (folder / "Dockerfile").write_text('# syntax\nFROM node:24 AS build\nWORKDIR /src\nCMD ["x"]\nFROM e2bdev/base:latest\nWORKDIR /app\nWORKDIR web\nCOPY app \\\n  /app\nRUN <<EOF\nCMD no\nEOF\nENTRYPOINT ["node", "my server.js"]\nCMD ["--port", "80"]\n')
    t = Template(file_context_path=folder).from_dockerfile("Dockerfile")
    assert t._start_command() == {"cmd": "node 'my server.js' --port 80", "cwd": "/app/web"}
    assert "\nFROM quietrobot/base\n" in Template.to_dockerfile(t) and "chmod a+w" not in Template.to_dockerfile(t)
    assert "app/main.py" in names(t._files())
    assert Template().from_dockerfile("FROM ubuntu:24.04\nCMD [\"bash\"]")._start_command() is None
    assert Template(file_context_path=folder).from_dockerfile("FROM node:24\nCOPY --from=x /a /b\n")._files() is None
    with pytest.raises(InvalidArgumentException, match="no Dockerfile"):
        Template(file_context_path=folder).from_dockerfile("nope")


def test_steps_after_a_dockerfile_run_in_its_folder():
    text = Template.to_dockerfile(Template().from_dockerfile("FROM node:24\nWORKDIR /app\n").run_cmd("npm install").set_workdir("web").run_cmd("npm test"))
    after = text[text.index("QR_RUN\nWORKDIR ") :]
    assert [line for line in after.splitlines() if line.startswith("WORKDIR")] == ["WORKDIR /app", "WORKDIR /app/web", "WORKDIR /"]
    assert after.index("WORKDIR /app\n") < after.index("npm install") < after.index("WORKDIR /app/web") < after.index("npm test")
    assert "\nWORKDIR /home/sandbox\n" in Template.to_dockerfile(Template().from_dockerfile("FROM node:24\nRUN true\n"))


@pytest.mark.parametrize(
    "dockerfile, cmd, cwd",
    [
        ("ENV APP=/app\nWORKDIR $APP\nCMD [\"node\", \"s.js\"]", "node s.js", "/app"),
        ("ARG V=2\nENV A=\"/srv x\" B=/v$V\nWORKDIR ${B}/${NO:-sub}\nCMD run", "run", "/v2/sub"),
        ("ARG A=app\nARG B=/home/$A B=/srv/$A\nWORKDIR $B/${NO:-${A}}\nCMD run", "run", "/srv/app/app"),
        ("ENV A=/x\nARG A=/y\nWORKDIR $A\nCMD run", "run", "/x"),
        ("WORKDIR $GOPATH/src\nUSER $UID\nWORKDIR /app\nUSER node\nCMD run", "run", "/app"),
        ("WORKDIR $GOPATH/src\nCMD x\nFROM alpine\nWORKDIR /srv\nCMD [\"./app\"]", "./app", "/srv"),
        ("WORKDIR\t/app\nCMD\t[\"node\",\"s.js\"]", "node s.js", "/app"),
        ("ENTRYPOINT ./run.sh\nCMD [\"x\"]", "./run.sh", "/home/user"),
        ("CMD [\"x\"]\nENTRYPOINT [\"tini\", \"--\"]", "tini -- x", "/home/user"),
        ("ENTRYPOINT [\"tini\", \"--\"]\nCMD a && b", "tini -- /bin/sh -c 'a && b'", "/home/user"),
        ("WORKDIR /app\nUSER root\nCMD serve", f"{ROOT} sh -c serve", "/app"),
    ],
)
def test_what_a_dockerfile_starts_and_where(dockerfile: str, cmd: str, cwd: str):
    assert Template().from_dockerfile("FROM node:24\n" + dockerfile)._start_command() == {"cmd": cmd, "cwd": cwd}


def test_a_stage_begins_with_what_the_one_before_it_set():
    t = Template().from_dockerfile("ARG D=/app\nFROM node:24 AS Base\nARG D\nWORKDIR $D\nUSER node:node\nCMD one\nFROM base\nWORKDIR web\n")
    assert t._start_command() == {"cmd": "one", "cwd": "/app/web"}
    text = Template.to_dockerfile(t.run_cmd("npm ci").copy("a.txt", "."))
    assert "\nUSER node:node\nRUN" in text and "getent passwd node |" in text
    assert 'COPY --chown=node:node ["a.txt", "/app/web/"]' in text
    assert Template().from_dockerfile("FROM node:24 AS a\nCMD one\nFROM a\nENTRYPOINT [\"two\"]")._start_command() == {"cmd": "two", "cwd": "/home/user"}
    assert Template().from_dockerfile("FROM node:24\nUSER 0:0\n").run_cmd("apt-get update")._user == "root"
    for unknown in ("WORKDIR $WHERE", "WORKDIR $WHERE\nWORKDIR web", "ENV A=/x\nENV A=$WHERE/y\nWORKDIR $A", "USER $WHERE"):
        with pytest.raises(InvalidArgumentException, match=r"\$WHERE has no value"):
            Template().from_dockerfile(f"FROM node:24\n{unknown}\n")
    with pytest.raises(InvalidArgumentException, match="isn't supported"):
        Template().from_dockerfile("FROM node:24\nARG D=1\nWORKDIR /a${D:+/on}\n")
    assert lines(Template().from_dockerfile("\ufeffFROM e2bdev/base\nRUN true"))[0] == "FROM quietrobot/base"


def test_paths_start_at_the_file_that_made_the_template():
    assert Template()._folder == str(Path(__file__).parent)


# -- building ----------------------------------------------------------------


class Api:
    """Stands in for the template routes."""

    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.exists = False
        self.fails = ""

    def __call__(self, _client: Any, method: str, path: str, body: Any = None, **kw: Any) -> Any:
        self.calls.append((method, path, body))
        build = {"id": "tbl_1", "templateId": "tpl_1", "status": "failed" if self.fails else "ready", "error": self.fails or None, "log": "one\ntwo\n"}
        if path == "/template-files":
            return {"id": "tfl_1"}
        if (method, path) == ("POST", "/templates"):
            if self.exists:
                raise SandboxesError(409, "conflict", "You have a template named x")
            return {"id": "tpl_1", "name": body["name"], "status": "building", "latestBuild": build}
        if path.endswith("/builds"):
            return {"build": build}
        if path.startswith("/template-builds/"):
            return build
        if path == "/templates/gone":
            raise SandboxesError(404, "not_found", "No such template")
        if (method, path) == ("GET", "/templates/x") and not self.exists and not any(p == "/templates" for _, p, _ in self.calls):
            raise SandboxesError(404, "not_found", "No such template")
        if path == "/sandboxes":
            return {"id": "sbx_1", "status": "running", "template": body["template"]}
        return {"id": "tpl_1", "name": "x", "status": build["status"], "error": build["error"], "latestBuild": build, "builds": [build]}

    def body(self, method: str, path: str) -> Dict[str, Any]:
        return next(b for m, p, b in self.calls if (m, p) == (method, path))


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    fake = Api()
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setattr(client.Sandboxes, "request", lambda self, *a, **k: fake(self, *a, **k))
    return fake


def test_build_sends_the_files_and_tells_the_log(api: Api, folder: Path):
    told: List[Any] = []
    template = Template(file_context_path=folder).copy("a.txt", "/x").set_start_cmd("serve")
    info = Template.build(template, "My_App:v2", cpu_count=2, memory_mb=2048, on_build_logs=told.append, api_key="e2b_old")
    assert (info.name, info.alias, info.template_id, info.build_id) == ("my-app-v2", "my-app-v2", "tpl_1", "tbl_1")
    body = api.body("POST", "/templates")
    assert (body["name"], body["files"], body["cpus"], body["memoryMb"], body["start"]["cmd"]) == ("my-app-v2", "tfl_1", 2, 4096, "serve")
    assert names(api.body("POST", "/template-files")) == ["a.txt"]
    assert isinstance(told[0], LogEntryStart) and isinstance(told[-1], LogEntryEnd)
    assert [e.message for e in told[-3:-1]] == ["one", "two"]


def test_a_name_that_is_taken_is_built_again(api: Api):
    api.exists = True
    Template.build(Template(), alias="x", cpu_count=1)
    assert api.body("POST", "/templates/x/builds").keys() == {"dockerfile", "files", "start"}
    assert api.body("POST", "/templates/x/builds")["start"] is None
    assert api.body("PATCH", "/templates/tpl_1") == {"cpus": 1, "memoryMb": 2048}
    api.calls.clear()
    Template.build(Template(), "x")
    assert api.body("PATCH", "/templates/tpl_1") == {"cpus": None, "memoryMb": None}, "the size it had is cleared"


@pytest.mark.parametrize("name", ["my--app", "app-", "tpl_1"])
def test_a_name_that_is_allowed_here_is_sent_as_it_is(api: Api, name: str):
    Sandbox.create(name)
    assert api.body("POST", "/sandboxes")["template"] == name
    Template.exists(name)
    Template.delete(name)
    assert [c[:2] for c in api.calls[-2:]] == [("GET", f"/templates/{name}"), ("DELETE", f"/templates/{name}")]


def test_no_files_and_no_start_command_reach_the_api_as_null(monkeypatch: pytest.MonkeyPatch):
    sent: List[Any] = []

    def send(_client: Any, _method: str, _path: str, data: bytes, *_: Any) -> Any:
        sent.append(json.loads(data))
        return 200, {}, b'{"build": {"id": "tbl_1"}}'

    monkeypatch.setattr(client.Sandboxes, "_send", send)
    client.Sandboxes(api_key="qr_test").rebuild_template("x", "FROM node:24", files=False, start=False)
    assert sent == [{"dockerfile": "FROM node:24", "files": None, "start": None}]


def test_what_a_failed_build_raises(api: Api, folder: Path):
    api.fails = "npm install: exit code 1"
    with pytest.raises(BuildException, match="exit code 1"):
        Template.build(Template(), "x")
    with pytest.raises(FileUploadException, match="No file matches"):
        Template.build(Template(file_context_path=folder).copy("gone", "/x"), "x")
    for wrong in ({"cpu_count": 64}, {"tags": ["v1"]}):
        with pytest.raises(InvalidArgumentException):
            Template.build(Template(), "x", **wrong)


def test_status_and_exists(api: Api):
    info = Template.build_in_background(Template(), "x")
    status = Template.get_build_status(info, logs_offset=1)
    assert status.status == TemplateBuildStatus.READY and [e.message for e in status.log_entries] == ["two"]
    assert Template.exists("x") and not Template.alias_exists("gone")


def test_a_sandbox_starts_by_the_name_that_was_built(api: Api):
    for name, sent in (("My_App", "my-app"), ("code-interpreter-v1", "code-interpreter"), ("ubuntu:24.04", "ubuntu:24.04"), ("ubuntu-24.04", "ubuntu-24.04"), ("team/app:latest", "app"), ("tpl_Ab", "tpl_Ab")):
        api.calls.clear()
        Sandbox.create(name)
        assert api.body("POST", "/sandboxes")["template"] == sent


def test_async_build(api: Api):
    told: List[str] = []

    async def log(entry: Any) -> None:
        told.append(entry.message)

    async def go() -> None:
        assert (await AsyncTemplate.build(AsyncTemplate().from_node_image(), "x", on_build_logs=log)).template_id == "tpl_1"
        assert await AsyncTemplate.exists("x")

    asyncio.run(go())
    assert told[-3:] == ["one", "two", "Build finished"]


def test_the_default_logger_prints_lines(api: Api, capsys: pytest.CaptureFixture[str]):
    Template.build(Template(), "x", on_build_logs=default_build_logger())
    assert "INFO  one" in capsys.readouterr().out


# -- qr template-build --------------------------------------------------------


def test_the_cli_sends_files_a_start_command_and_a_size(api: Api, folder: Path):
    (folder / "Dockerfile").write_text("FROM node:24\nCOPY a.txt /\nCMD [\"node\", \"a.js\"]\n")
    args = ["template-build", "x", str(folder / "Dockerfile")]
    assert cli.main([*args, "--files", str(folder), "--start", "npm start", "--port", "3000", "--cpus", "2", "--no-wait"]) == 0
    body = api.body("POST", "/templates")
    assert (body["dockerfile"][:12], body["files"], body["start"], body["cpus"]) == ("FROM node:24", "tfl_1", {"cmd": "npm start", "port": 3000}, 2)
    api.calls.clear()
    assert cli.main([*args, "--e2b"]) == 0
    body = api.body("POST", "/templates")
    assert "ln -s sandbox /home/user" in body["dockerfile"] and body["start"] == {"cmd": "node a.js", "cwd": "/home/user"}
    assert "a.txt" in names(api.body("POST", "/template-files"))
    with pytest.raises(SystemExit, match="go with --start"):
        cli.main([*args, "--port", "3000"])


def test_the_cli_keeps_what_is_not_given_when_it_builds_again(api: Api, folder: Path):
    (folder / "Dockerfile").write_text("FROM node:24\n")
    api.exists = True
    assert cli.main(["template-build", "x", str(folder / "Dockerfile"), "--cpus", "2", "--memory", "4096"]) == 0
    assert api.body("POST", "/templates/x/builds") == {"dockerfile": "FROM node:24\n"}
    assert api.body("PATCH", "/templates/x") == {"cpus": 2, "memoryMb": 4096}
    sent = [(c[0], c[1]) for c in api.calls]
    assert sent.index(("PATCH", "/templates/x")) < sent.index(("POST", "/templates/x/builds")), "a refused size never starts a build"
    api.calls.clear()
    with pytest.raises(SystemExit, match="--memory goes with --cpus"):
        cli.main(["template-build", "x", str(folder / "Dockerfile"), "--memory", "4096"])
    assert not api.calls
    # --e2b says it all: what its Dockerfile no longer has is cleared.
    assert cli.main(["template-build", "x", str(folder / "Dockerfile"), "--e2b"]) == 0
    body = api.body("POST", "/templates/x/builds")
    assert (body["files"], body["start"]) == (None, None)


def test_the_steps_that_are_one_command():
    t = Template().from_python_image()
    t.pip_install().pip_install(["flask", "click"], g=False).bun_install("tsx", g=True).bun_install("vite", dev=True)
    t.git_clone("https://x.dev/a.git", "/srv/a", branch="main", depth=1).git_clone("https://x.dev/b.git", user="root")
    t.make_dir(["/a", "/b"], mode=0o755).make_symlink("/a", "/c", force=True).remove("/a", recursive=True, force=True).rename("/b", "/d", force=True, user="root")
    steps = re.findall(r"USER (\S+)\nRUN <<'QR_RUN'\nexport HOME=\S+\n.*\nexec \$S -c '(.*)'\nQR_RUN", Template.to_dockerfile(t))
    assert steps == [
        ("0:0", "pip install ."),
        ("1000:1000", "pip install --user flask click"),
        ("0:0", "bun install -g tsx"),
        ("1000:1000", "bun install --dev vite"),
        ("1000:1000", "git clone https://x.dev/a.git --branch main --single-branch --depth 1 /srv/a"),
        ("0:0", "git clone https://x.dev/b.git"),
        ("1000:1000", "mkdir -p -m 0755 /a /b"),
        ("1000:1000", "ln -s -f /a /c"),
        ("1000:1000", "rm -r -f /a"),
        ("0:0", "mv -f /b /d"),
    ]


def test_an_error_that_is_not_the_builds_keeps_its_own(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("QR_API_KEY", "qr_test")
    for status, code in ((401, "unauthorized"), (403, "plan_limit")):

        def refuse(*_: Any, **__: Any) -> Any:
            raise SandboxesError(status, code, code)

        monkeypatch.setattr(client.Sandboxes, "request", refuse)
        for call in (lambda: Template.exists("x"), lambda: Template.build(Template(), "x")):
            with pytest.raises(SandboxesError) as e:
                call()
            assert (e.value.code, isinstance(e.value, BuildException)) == (code, False)
