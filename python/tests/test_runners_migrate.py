"""qr runners migrate: which runs-on labels change, which are reported and left alone, and that a
file is the same byte for byte apart from the labels. No API, no git and no gh are called.

    pip install -e python pytest && pytest python/tests
"""

import json
import shutil
import subprocess

import pytest

from quietrobot_sandboxes import migrate
from quietrobot_sandboxes.cli import main
from quietrobot_sandboxes.migrate import FALLBACK, classify, migrate_text

WORKFLOW = """\
# Comments stay.
name: CI
on:
  pull_request:
  push:
    branches: [main]   # runs-on: ubuntu-latest (a comment, not a job)
env:
  RUNS_ON_NOTE: "runs-on: ubuntu-latest"
jobs:
  plain:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: |
          echo "runs-on: ubuntu-latest"
  pinned-current:
    runs-on: ubuntu-24.04      # the LTS
  double:
    runs-on: "ubuntu-latest"
  single:
    runs-on: 'ubuntu-latest'
  inline-list:
    runs-on: [ubuntu-latest]
  inline-list-spaced:
    runs-on: [ "ubuntu-24.04" ]  # one label
  block-list:
    runs-on:
      - ubuntu-latest   # first
  four:
    runs-on: ubuntu-latest-4-cores
  eight:
    runs-on: ubuntu-24.04-8-cores
  sixteen:
    runs-on: 'ubuntu-latest-16-cores'
  two:
    runs-on: ubuntu-latest-2-cores
  thirty-two:
    runs-on: ubuntu-latest-32-cores
  old:
    runs-on: ubuntu-22.04
  older:
    runs-on: ubuntu-20.04
  mac:
    runs-on: macos-latest
  mac-pinned:
    runs-on: macos-14
  win:
    runs-on: windows-latest
  arm:
    runs-on: ubuntu-24.04-arm
  arm64:
    runs-on: ubuntu-latest-arm64-4-cores
  win-arm:
    runs-on: windows-11-arm
  self:
    runs-on: [self-hosted, linux]
  self-block:
    runs-on:
      - self-hosted
      - linux
      - x64
  ours-self:
    runs-on: [self-hosted, quietrobot]
  ours:
    runs-on: quietrobot-performance-8cpu
  ours-fallback:
    runs-on: ${{ vars.CI_RUNS_ON || 'quietrobot' }}
  expr:
    runs-on: ${{ inputs.runner }}
  expr-quoted:
    runs-on: "${{ github.event_name == 'push' && 'ubuntu-latest' || 'macos-latest' }}"
  group:
    runs-on:
      group: large-runners
      labels: ubuntu-latest
  group-inline:
    runs-on: { group: large-runners }
  labels-only:
    runs-on:
      labels: ubuntu-latest
  custom:
    runs-on: big-box
  reusable:
    uses: ./.github/workflows/build.yml
    with:
      runs-on: ubuntu-latest
  matrix-inline:
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, macos-latest, "windows-latest", ubuntu-22.04]
        node: [20, 22]
  matrix-block:
    strategy:
      matrix:
        os:
          - ubuntu-latest      # Linux
          - 'ubuntu-24.04'
          - macos-latest
        include:
          - os: ubuntu-latest-4-cores
            node: 22
          - node: 20
            os: windows-latest
    runs-on: ${{ matrix.os }}
  matrix-flush:
    runs-on: ${{ matrix.runner }}
    strategy:
      matrix:
        runner:
        - ubuntu-latest
        - ubuntu-24.04-arm
        os: [ubuntu-latest]
  matrix-braces:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix: { os: [ubuntu-latest, macos-latest], node: [20] }
  matrix-dynamic:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix: ${{ fromJSON(needs.plan.outputs.matrix) }}
  matrix-missing:
    runs-on: ${{ matrix.os }}
  folded:
    runs-on: >-
      ubuntu-latest
  anchored:
    runs-on: &runner ubuntu-latest
"""

CHANGES = {
    "plain": ("ubuntu-latest", "quietrobot"),
    "pinned-current": ("ubuntu-24.04", "quietrobot"),
    "double": ("ubuntu-latest", "quietrobot"),
    "single": ("ubuntu-latest", "quietrobot"),
    "inline-list": ("ubuntu-latest", "quietrobot"),
    "inline-list-spaced": ("ubuntu-24.04", "quietrobot"),
    "block-list": ("ubuntu-latest", "quietrobot"),
    "four": ("ubuntu-latest-4-cores", "quietrobot-performance-4cpu"),
    "eight": ("ubuntu-24.04-8-cores", "quietrobot-performance-8cpu"),
    "sixteen": ("ubuntu-latest-16-cores", "quietrobot-performance-16cpu"),
    "two": ("ubuntu-latest-2-cores", "quietrobot-performance-2cpu"),
    "labels-only": ("ubuntu-latest", "quietrobot"),
}

MATRIX_CHANGES = [
    ("matrix-inline (matrix os)", "ubuntu-latest", "quietrobot"),
    ("matrix-block (matrix os)", "ubuntu-latest", "quietrobot"),
    ("matrix-block (matrix os)", "ubuntu-24.04", "quietrobot"),
    ("matrix-block (matrix os)", "ubuntu-latest-4-cores", "quietrobot-performance-4cpu"),
    ("matrix-flush (matrix runner)", "ubuntu-latest", "quietrobot"),
    ("matrix-braces (matrix os)", "ubuntu-latest", "quietrobot"),
]

UNTOUCHED = [
    ("thirty-two", "ubuntu-latest-32-cores", "no runner with 32 vCPUs"),
    ("old", "ubuntu-22.04", "pinned to an older Ubuntu release"),
    ("older", "ubuntu-20.04", "pinned to an older Ubuntu release"),
    ("mac", "macos-latest", "macOS runners are not supported yet"),
    ("mac-pinned", "macos-14", "macOS runners are not supported yet"),
    ("win", "windows-latest", "Windows runners are not supported yet"),
    ("arm", "ubuntu-24.04-arm", "Arm runners are not supported yet"),
    ("arm64", "ubuntu-latest-arm64-4-cores", "Arm runners are not supported yet"),
    ("win-arm", "windows-11-arm", "Arm runners are not supported yet"),
    ("self", "[self-hosted, linux]", "self-hosted runners that are not ours"),
    ("self-block", "[self-hosted, linux, x64]", "self-hosted runners that are not ours"),
    ("expr", "${{ inputs.runner }}", "set by an expression"),
    ("expr-quoted", "${{ github.event_name == 'push' && 'ubuntu-latest' || 'macos-latest' }}", "set by an expression"),
    ("group", "group", "runner group"),
    ("group-inline", "{ group: large-runners }", "runner group"),
    ("custom", "big-box", "not a label this command knows"),
    ("matrix-inline (matrix os)", "macos-latest", "macOS runners are not supported yet"),
    ("matrix-inline (matrix os)", "windows-latest", "Windows runners are not supported yet"),
    ("matrix-inline (matrix os)", "ubuntu-22.04", "pinned to an older Ubuntu release"),
    ("matrix-block (matrix os)", "macos-latest", "macOS runners are not supported yet"),
    ("matrix-block (matrix os)", "windows-latest", "Windows runners are not supported yet"),
    ("matrix-flush (matrix runner)", "ubuntu-24.04-arm", "Arm runners are not supported yet"),
    ("matrix-braces (matrix os)", "macos-latest", "macOS runners are not supported yet"),
    ("matrix-dynamic", "${{ matrix.os }}", "set by an expression (matrix.os is not a list this command can read)"),
    ("matrix-missing", "${{ matrix.os }}", "set by an expression (matrix.os is not a list this command can read)"),
    ("folded", ">-", "written in a form this command does not read"),
    ("anchored", "&runner ubuntu-latest", "written in a form this command does not read"),
]


def changed_lines(old: str, new: str):
    """(line number, old line, new line) for every line that differs. The line count must match."""
    a, b = old.split("\n"), new.split("\n")
    assert len(a) == len(b)
    return [(n + 1, x, y) for n, (x, y) in enumerate(zip(a, b)) if x != y]


def test_every_case_is_changed_or_reported() -> None:
    new, report = migrate_text(WORKFLOW)
    got = [(c["job"], c["old"], c["new"]) for c in report["changes"]]
    assert sorted(got) == sorted([(job, old, to) for job, (old, to) in CHANGES.items()] + MATRIX_CHANGES)
    assert all("note" not in c for c in report["changes"])
    assert sorted((u["job"], u["runsOn"], u["reason"]) for u in report["untouched"]) == sorted(UNTOUCHED)
    # Never mentioned: reusable workflows, and jobs already on our runners.
    named = {c["job"] for c in report["changes"]} | {u["job"] for u in report["untouched"]}
    assert not named & {"reusable", "ours", "ours-self", "ours-fallback"}


def test_only_the_labels_change() -> None:
    new, report = migrate_text(WORKFLOW)
    diff = changed_lines(WORKFLOW, new)
    assert diff == [
        (11, "    runs-on: ubuntu-latest", "    runs-on: quietrobot"),
        (17, "    runs-on: ubuntu-24.04      # the LTS", "    runs-on: quietrobot      # the LTS"),
        (19, '    runs-on: "ubuntu-latest"', '    runs-on: "quietrobot"'),
        (21, "    runs-on: 'ubuntu-latest'", "    runs-on: 'quietrobot'"),
        (23, "    runs-on: [ubuntu-latest]", "    runs-on: [quietrobot]"),
        (25, '    runs-on: [ "ubuntu-24.04" ]  # one label', '    runs-on: [ "quietrobot" ]  # one label'),
        (28, "      - ubuntu-latest   # first", "      - quietrobot   # first"),
        (30, "    runs-on: ubuntu-latest-4-cores", "    runs-on: quietrobot-performance-4cpu"),
        (32, "    runs-on: ubuntu-24.04-8-cores", "    runs-on: quietrobot-performance-8cpu"),
        (34, "    runs-on: 'ubuntu-latest-16-cores'", "    runs-on: 'quietrobot-performance-16cpu'"),
        (36, "    runs-on: ubuntu-latest-2-cores", "    runs-on: quietrobot-performance-2cpu"),
        (80, "      labels: ubuntu-latest", "      labels: quietrobot"),
        (
            92,
            '        os: [ubuntu-latest, macos-latest, "windows-latest", ubuntu-22.04]',
            '        os: [quietrobot, macos-latest, "windows-latest", ubuntu-22.04]',
        ),
        (98, "          - ubuntu-latest      # Linux", "          - quietrobot      # Linux"),
        (99, "          - 'ubuntu-24.04'", "          - 'quietrobot'"),
        (102, "          - os: ubuntu-latest-4-cores", "          - os: quietrobot-performance-4cpu"),
        (112, "        - ubuntu-latest", "        - quietrobot"),
        (118, "      matrix: { os: [ubuntu-latest, macos-latest], node: [20] }", "      matrix: { os: [quietrobot, macos-latest], node: [20] }"),
    ]
    # Every changed line is one the report names, and the other way round.
    assert sorted({c["line"] for c in report["changes"]}) == [n for n, _, _ in diff]
    # The matrix key a job doesn't use (matrix-flush's os) is left alone.
    assert "        os: [ubuntu-latest]\n" in new


def test_running_twice_changes_nothing_more() -> None:
    for fallback in (False, True):
        once, _ = migrate_text(WORKFLOW, fallback)
        twice, report = migrate_text(once, fallback)
        assert twice == once and report["changes"] == []
        # Without the flag, a file that has the fallback is left as it is too.
        assert migrate_text(once, not fallback)[0] == once


def test_fallback_writes_the_variable_for_default_size_jobs() -> None:
    new, report = migrate_text(WORKFLOW, fallback=True)
    lines = new.split("\n")
    assert lines[10] == f"    runs-on: {FALLBACK}"
    assert lines[16] == f"    runs-on: {FALLBACK}      # the LTS"
    # Quoted and inline forms are double-quoted, which YAML needs around the braces there.
    assert lines[18] == f'    runs-on: "{FALLBACK}"'
    assert lines[20] == f'    runs-on: "{FALLBACK}"'
    assert lines[22] == f'    runs-on: ["{FALLBACK}"]'
    assert lines[27] == f"      - {FALLBACK}   # first"
    by_job = {c["job"]: c for c in report["changes"] if "matrix" not in c["job"]}
    assert by_job["plain"]["new"] == FALLBACK and "note" not in by_job["plain"]
    # A sized label stays plain, and the report says why.
    assert lines[29] == "    runs-on: quietrobot-performance-4cpu"
    assert by_job["four"]["new"] == "quietrobot-performance-4cpu"
    assert by_job["four"]["note"] == "kept as a plain label: one variable can't carry several sizes"
    # So does a matrix entry.
    assert lines[97] == "          - quietrobot      # Linux"
    assert all(c.get("note") for c in report["changes"] if "matrix" in c["job"])


def test_crlf_files_keep_their_line_endings() -> None:
    old = WORKFLOW.replace("\n", "\r\n")
    new, report = migrate_text(old)
    assert new == migrate_text(WORKFLOW)[0].replace("\n", "\r\n")
    assert len(report["changes"]) == len(CHANGES) + len(MATRIX_CHANGES)
    # A last line with no newline stays that way.
    assert migrate_text("jobs:\n  a:\n    runs-on: ubuntu-latest")[0] == "jobs:\n  a:\n    runs-on: quietrobot"


def test_other_shapes() -> None:
    # Two-space, four-space and tab-free odd indentation; quoted keys; a list of plain labels.
    text = 'on: push\n"jobs":\n    "build":\n            "runs-on":   ubuntu-latest\n    test:\n        runs-on: [ubuntu-latest, big-disk]\n'
    new, report = migrate_text(text)
    assert new == 'on: push\n"jobs":\n    "build":\n            "runs-on":   quietrobot\n    test:\n        runs-on: [ubuntu-latest, big-disk]\n'
    assert report["untouched"] == [{"job": "test", "line": 6, "runsOn": "[ubuntu-latest, big-disk]", "reason": "not a label this command knows"}]
    # A matrix written as include entries in braces.
    text = "jobs:\n  b:\n    strategy:\n      matrix:\n        include:\n          - { os: ubuntu-latest, target: linux }\n          - { target: mac, os: macos-15 }\n    runs-on: ${{ matrix.os }}\n"
    new, report = migrate_text(text)
    assert changed_lines(text, new) == [(6, "          - { os: ubuntu-latest, target: linux }", "          - { os: quietrobot, target: linux }")]
    assert [(u["runsOn"], u["line"]) for u in report["untouched"]] == [("macos-15", 7)]
    # No jobs, an empty file, and text that isn't a workflow: nothing to do, no error.
    for odd in ("", "name: x\n", "jobs:\n", "- a\n- b\n", "jobs: {}\n", "\ufeffjobs:\n  a:\n    steps: []\n"):
        assert migrate_text(odd) == (odd, {"changes": [], "untouched": [], "warnings": []})
    # A runs-on under steps or with is not a job's runs-on.
    text = "jobs:\n  a:\n    uses: ./x.yml\n    with:\n      runs-on: ubuntu-latest\n"
    assert migrate_text(text)[0] == text


def test_classify() -> None:
    assert classify("ubuntu-latest") == ("rewrite", "quietrobot")
    assert classify("Ubuntu-Latest") == ("rewrite", "quietrobot")
    assert classify("ubuntu-24.04-2-cores") == ("rewrite", "quietrobot-performance-2cpu")
    assert classify("ubuntu-22.04-4-cores")[1].startswith("pinned to an older Ubuntu")
    assert classify("quietrobot-4cpu") == ("ours", "")
    assert classify("self-hosted") == ("skip", "self-hosted runners that are not ours")
    assert classify("macos-15-xlarge")[0] == "skip" and classify("linux-arm64")[0] == "skip"


# The command, on files.


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("QR_API_KEY", raising=False)
    monkeypatch.setenv("QR_CONFIG_DIR", str(tmp_path / "config"))
    folder = tmp_path / "repo" / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "ci.yml").write_bytes(WORKFLOW.encode())
    (folder / "release.yaml").write_bytes(b"jobs:\r\n  ship:\r\n    runs-on: ubuntu-latest\r\n")
    (folder / "mac.yml").write_bytes(b"jobs:\n  app:\n    runs-on: macos-latest\n")
    (folder / "notes.txt").write_bytes(b"jobs:\n  a:\n    runs-on: ubuntu-latest\n")
    return tmp_path / "repo"


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_a_dry_run_writes_nothing_and_needs_no_key(repo, capsys):
    before = snapshot(repo)
    assert main(["runners", "migrate", str(repo)]) == 0
    out = capsys.readouterr().out
    assert snapshot(repo) == before
    assert ".github/workflows/ci.yml\n  plain: ubuntu-latest -> quietrobot\n" in out
    assert "  Not changed:\n" in out and "    mac: macos-latest (macOS runners are not supported yet)\n" in out
    assert ".github/workflows/mac.yml\n  Not changed:\n    app: macos-latest (macOS runners are not supported yet)\n" in out
    assert "19 runs-on labels in 2 files would change. Nothing was written" in out
    assert "notes.txt" not in out


def test_the_current_folder_is_the_default(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    assert main(["runners", "migrate", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["wrote"] is False and report["changed"] == 19 and report["pullRequest"] is None
    assert [f["file"] for f in report["files"]] == [".github/workflows/ci.yml", ".github/workflows/mac.yml", ".github/workflows/release.yaml"]
    assert report["files"][2]["changes"] == [{"job": "ship", "line": 3, "old": "ubuntu-latest", "new": "quietrobot"}]
    assert "text" not in report["files"][0]


def test_write_changes_only_the_expected_lines(repo, capsys):
    before = snapshot(repo)
    assert main(["runners", "migrate", str(repo), "--write"]) == 0
    assert "Changed 19 runs-on labels in 2 files." in capsys.readouterr().out
    after = snapshot(repo)
    assert after[".github/workflows/ci.yml"].decode() == migrate_text(WORKFLOW)[0]
    assert len(changed_lines(WORKFLOW, after[".github/workflows/ci.yml"].decode())) == 18
    assert after[".github/workflows/release.yaml"] == b"jobs:\r\n  ship:\r\n    runs-on: quietrobot\r\n"
    assert after[".github/workflows/mac.yml"] == before[".github/workflows/mac.yml"]
    assert after[".github/workflows/notes.txt"] == before[".github/workflows/notes.txt"]
    # A second run finds nothing left to do and writes nothing.
    assert main(["runners", "migrate", str(repo), "--write", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["changed"] == 0 and report["wrote"] is False
    assert snapshot(repo) == after


def test_write_with_fallback(repo, capsys):
    assert main(["runners", "migrate", str(repo), "--write", "--fallback"]) == 0
    out = capsys.readouterr().out
    assert f"  plain: ubuntu-latest -> {FALLBACK}\n" in out
    assert "  four: ubuntu-latest-4-cores -> quietrobot-performance-4cpu (kept as a plain label: one variable can't carry several sizes)\n" in out
    assert (repo / ".github/workflows/release.yaml").read_bytes() == f"jobs:\r\n  ship:\r\n    runs-on: {FALLBACK}\r\n".encode()


def test_a_folder_without_workflows(tmp_path, capsys):
    assert main(["runners", "migrate", str(tmp_path)]) == 0
    assert "No workflow files in" in capsys.readouterr().out
    assert main(["runners", "migrate", str(tmp_path / "missing")]) == 2
    assert "isn't a folder" in capsys.readouterr().err


# --pr, with git and gh stood in for.


def no_subprocess(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError(f"ran {a}")

    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.mark.parametrize("missing", ["gh", "git"])
def test_pr_refuses_without_gh_or_git(repo, monkeypatch, capsys, missing):
    before = snapshot(repo)
    monkeypatch.setattr(shutil, "which", lambda tool: None if tool == missing else f"/usr/bin/{tool}")
    no_subprocess(monkeypatch)
    assert main(["runners", "migrate", str(repo), "--pr"]) == 1
    captured = capsys.readouterr()
    assert f"--pr needs the {missing} command" in captured.err and "Nothing was changed" in captured.err
    assert captured.out == ""
    assert snapshot(repo) == before


class Git:
    """Stands in for git and gh: answers from a table and records what was run."""

    def __init__(self, monkeypatch, inside=True, dirty="", fail=None):
        self.ran = []
        self.inside, self.dirty, self.fail = inside, dirty, fail
        monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
        monkeypatch.setattr(subprocess, "run", self.run)

    def run(self, cmd, cwd=None, **_):
        self.ran.append(cmd)
        done = lambda code, out="", err="": subprocess.CompletedProcess(cmd, code, out, err)  # noqa: E731
        if cmd[:2] == ["git", "rev-parse"]:
            return done(0, "true\n") if self.inside else done(128, "", "fatal: not a git repository")
        if cmd[:2] == ["git", "status"]:
            return done(0, self.dirty)
        if self.fail and cmd[: len(self.fail)] == self.fail:
            return done(1, "", "refused")
        if cmd[0] == "gh":
            return done(0, "https://github.com/acme/app/pull/7\n")
        return done(0)


def test_pr_refuses_outside_a_repository_or_with_uncommitted_changes(repo, monkeypatch, capsys):
    before = snapshot(repo)
    git = Git(monkeypatch, inside=False)
    assert main(["runners", "migrate", str(repo), "--pr"]) == 1
    assert "needs a git repository" in capsys.readouterr().err
    assert git.ran == [["git", "rev-parse", "--is-inside-work-tree"]]
    git = Git(monkeypatch, dirty=" M README.md\n")
    assert main(["runners", "migrate", str(repo), "--pr"]) == 1
    assert "uncommitted changes" in capsys.readouterr().err
    assert [c[:2] for c in git.ran] == [["git", "rev-parse"], ["git", "status"]]
    assert snapshot(repo) == before


def test_pr_branches_commits_and_opens_the_pull_request(repo, monkeypatch, capsys):
    git = Git(monkeypatch)
    assert main(["runners", "migrate", str(repo), "--pr"]) == 0
    assert "Pull request: https://github.com/acme/app/pull/7" in capsys.readouterr().out
    assert (repo / ".github/workflows/ci.yml").read_text() == migrate_text(WORKFLOW)[0]
    steps = git.ran[2:]
    assert steps[0] == ["git", "checkout", "-b", "chore/quietrobot-runners"]
    assert steps[1] == ["git", "add", "--", ".github/workflows/ci.yml", ".github/workflows/release.yaml"]
    assert steps[2] == ["git", "commit", "-m", "ci: run jobs on Quiet Robot runners"]
    assert steps[3] == ["git", "push", "-u", "origin", "chore/quietrobot-runners"]
    assert steps[4][:3] == ["gh", "pr", "create"] and len(steps) == 5
    body = steps[4][steps[4].index("--body") + 1]
    assert "- plain: `ubuntu-latest` to `quietrobot`" in body and "macOS runners are not supported yet" in body


def test_pr_with_nothing_to_change_does_not_branch(repo, monkeypatch, capsys):
    main(["runners", "migrate", str(repo), "--write"])
    capsys.readouterr()
    git = Git(monkeypatch)
    assert main(["runners", "migrate", str(repo), "--pr"]) == 0
    assert "Nothing to change." in capsys.readouterr().out
    assert [c[:2] for c in git.ran] == [["git", "rev-parse"], ["git", "status"]]


def test_pr_when_the_branch_exists_changes_nothing(repo, monkeypatch, capsys):
    before = snapshot(repo)
    Git(monkeypatch, fail=["git", "checkout"])
    assert main(["runners", "migrate", str(repo), "--pr"]) == 1
    err = capsys.readouterr().err
    assert "git checkout -b failed: refused. Nothing was changed." in err
    assert snapshot(repo) == before


def test_pull_request_body_lists_both() -> None:
    _, report = migrate_text("jobs:\n  a:\n    runs-on: ubuntu-latest\n  b:\n    runs-on: macos-latest\n")
    body = migrate.pull_request_body([{"file": ".github/workflows/ci.yml", **report}])
    assert body.splitlines()[0] == "Moves these jobs to Quiet Robot runners (`runs-on: quietrobot`)."
    assert "- a: `ubuntu-latest` to `quietrobot`" in body
    assert "- `.github/workflows/ci.yml` b: `macos-latest` (macOS runners are not supported yet)" in body


WORKFLOW_WITH_LIMITS = """\
jobs:
  test:
    runs-on: ubuntu-latest
    services:
      db:
        image: postgres:16
    container: node:22
    steps:
      - uses: actions/checkout@v4
      - uses: ruby/setup-ruby@v1
      - run: sudo apt-get install -y foo
      - run: docker run --privileged quay.io/foo/bar   # sudo in a comment is not read
      - run: sudo systemctl start mysql
      - uses: reactivecircus/android-emulator-runner@v2
  hosted:
    runs-on: macos-latest
    steps:
      - run: sudo echo hi
  already:
    runs-on: quietrobot
    steps:
      - run: ls /dev/kvm
"""


def codes(report, job):
    return sorted((w["line"], w["code"]) for w in report["warnings"] if w["job"] == job)


def test_warns_about_what_a_moved_job_still_asks_for() -> None:
    _, report = migrate_text(WORKFLOW_WITH_LIMITS)
    assert codes(report, "test") == [
        (11, "sudo"),
        (12, "privileged"),
        (12, "registry"),
        (13, "service"),
        (13, "sudo"),
        (14, "kvm"),
    ]
    assert all(w["message"] for w in report["warnings"])


def test_docker_services_and_containers_are_not_warned_about() -> None:
    _, report = migrate_text("jobs:\n  a:\n    runs-on: ubuntu-latest\n    container: node:22\n    services:\n      db:\n        image: postgres:16\n    steps:\n      - run: docker compose up -d\n      - uses: docker/build-push-action@v6\n      - uses: ruby/setup-ruby@v1\n")
    assert report["warnings"] == []


def test_a_job_that_stays_on_githubs_runner_gets_no_warning() -> None:
    _, report = migrate_text(WORKFLOW_WITH_LIMITS)
    assert codes(report, "hosted") == []


def test_a_job_already_on_our_label_is_still_checked() -> None:
    _, report = migrate_text(WORKFLOW_WITH_LIMITS)
    assert codes(report, "already") == [(22, "kvm")]


def test_warnings_reach_the_text_the_json_and_the_pull_request(repo, capsys) -> None:
    (repo / ".github" / "workflows" / "limits.yml").write_text(WORKFLOW_WITH_LIMITS)
    assert main(["runners", "migrate", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "May not run on a Quiet Robot runner:" in out
    assert "test line 12: asks Docker for extra privileges" in out
    assert main(["runners", "migrate", str(repo), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["warnings"] >= 6
    results = migrate.scan(repo)
    body = migrate.pull_request_body(results)
    assert "Still may not run on a Quiet Robot runner" in body and "line 11: uses sudo" in body
