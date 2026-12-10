"""qr runners migrate: point a repository's GitHub Actions workflows at Quiet Robot runners.

Reads the workflow files as text and changes only the runs-on labels it knows, so comments,
quoting, indentation, key order and line endings stay exactly as they were. Nothing here calls
the API. Standard library only: the scanner reads the subset of YAML that workflows use for
jobs, runs-on and strategy.matrix, and reports anything it can't read instead of guessing.

    new_text, report = migrate_text(text)            # text in, (new text, report) out
    results = scan(Path("."), fallback=False)        # every workflow under .github/workflows
"""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

OURS = "quietrobot"
FALLBACK = "${{ vars.CI_RUNS_ON || 'quietrobot' }}"
BRANCH = "chore/quietrobot-runners"
PR_TITLE = "ci: run jobs on Quiet Robot runners"
SIZES = (1, 2, 4, 8, 16)

PINNED = "pinned to an older Ubuntu release"
EXPRESSION = "set by an expression"
GROUP = "runner group"
UNREAD = "written in a form this command does not read"
SELF_HOSTED = "self-hosted runners that are not ours"
UNKNOWN = "not a label this command knows"
SIZED_NOTE = "kept as a plain label: one variable can't carry several sizes"
MATRIX_NOTE = "kept as a plain label: a matrix entry"
LIST_NOTE = "kept as a plain label: one of several labels"

# What a job can ask for that a Quiet Robot runner (the github-runner image: Docker in a rootless jail,
# no KVM, no sudo unless the connection allows it, an allowlisted network) still can't give. Each row:
# a code, a pattern for one line of the job, and the sentence shown. Docker itself, services:, container:
# and Docker actions are not here: they run. Kept in step with docs/GITHUB-RUNNERS.md ("Docker in a job"
# and the image's left-out list).
_REGISTRY_HOSTS = r"(?:quay\.io|(?:[\w-]+\.)?gcr\.io|mcr\.microsoft\.com|public\.ecr\.aws|[\w.-]+\.dkr\.ecr\.[\w-]+\.amazonaws\.com|registry\.gitlab\.com|registry\.k8s\.io|[\w-]+\.pkg\.dev)"
WARNINGS: List[Tuple[str, "re.Pattern[str]", str]] = [
    ("kvm", re.compile(r"/dev/kvm|enable-kvm|reactivecircus/android-emulator-runner|\bqemu-system-|\bkvm-ok\b"),
     "needs KVM (hardware virtualization), which runners don't have"),
    ("privileged", re.compile(r"--privileged|--cap-add|--security-opt|--pid[= ]host|--ipc[= ]host|--userns[= ]host|--device[= ]"),
     "asks Docker for extra privileges; Docker on a runner runs without them"),
    ("emulation", re.compile(r"docker/setup-qemu-action|tonistiigi/binfmt|\bqemu-user-static|platforms:\s*.*linux/(?:arm|riscv|ppc|s390)|--platform[= ]linux/(?:arm|riscv|ppc|s390)"),
     "builds for another CPU through emulation, which needs privileges Docker on a runner doesn't have"),
    ("registry", re.compile(r"(?:image:|docker://|docker (?:pull|run|create)\b.*?|FROM\s+)\s*['\"]?" + _REGISTRY_HOSTS + r"/"),
     "pulls an image from a registry that is not on the default allowlist: add its host in the connection's egress settings"),
    ("service", re.compile(r"\b(?:sudo\s+)?(?:systemctl|service)\s+(?:start|restart|enable)\b|\bservice\s+\S+\s+(?:start|restart)\b"),
     "starts a system service; nothing runs as a service on a runner. Run it as a services: container"),
    ("not-installed", re.compile(r"android-actions/|swift-actions/|julia-actions/|haskell-actions/|conda-incubator/setup-miniconda|\bbrew\s+install\b|\bvcpkg\b|\bminikube\b|\bpodman\b|\bbuildah\b|\bskopeo\b|\bpacker\b|\bpulumi\b|\bansible(?:-playbook)?\b|\bbazel(?:isk)?\b|\bandroid\s+sdk\b|\bsdkmanager\b"),
     "uses something the runner image leaves out (see docs/RUNNER-IMAGE.md): the job has to install it itself"),
    ("sudo", re.compile(r"(?:^|[\s;&|(])sudo\s"),
     "uses sudo, which works only when the connection allows it (Runners page, Allow sudo)"),
]
Report = Dict[str, List[Dict[str, Any]]]

_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_KEY = re.compile(r"""(?:"([^"]+)"|'([^']+)'|([^\s:#'"&*!|>\[\]{}-][^:#]*?))\s*:(?=\s|$)""")
_MATRIX = re.compile(r"^\$\{\{\s*matrix\.([A-Za-z_][\w-]*)\s*\}\}$")
_CORES = re.compile(r"^ubuntu-(latest|\d\d\.\d\d)-(\d+)-cores$")
_ARM = re.compile(r"(^|[-_.])(arm|arm64|aarch64)($|[-_.])")


class MigrateError(Exception):
    """The command can't go on; the message says why and nothing was changed unless it says so."""


class Token(NamedTuple):
    """One label as written: where it is and what it says."""

    line: int
    start: int
    end: int
    value: str
    quote: str
    flow: bool


def classify(label: str) -> Tuple[str, str]:
    """What to do with one runs-on label: ("rewrite", new label), ("ours", "") or ("skip", why)."""
    low = label.strip().lower()
    if "${{" in low:
        return ("ours", "") if OURS in low else ("skip", EXPRESSION)
    if low.startswith(OURS):
        return ("ours", "")
    if "arm64" in low or _ARM.search(low):
        return ("skip", "Arm runners are not supported yet")
    if low.startswith("macos"):
        return ("skip", "macOS runners are not supported yet")
    if low.startswith("windows"):
        return ("skip", "Windows runners are not supported yet")
    if low == "self-hosted":
        return ("skip", SELF_HOSTED)
    if low in ("ubuntu-latest", "ubuntu-24.04"):
        return ("rewrite", OURS)
    m = _CORES.match(low)
    if m and m.group(1) in ("latest", "24.04"):
        n = int(m.group(2))
        if n in SIZES:
            return ("rewrite", f"{OURS}-performance-{n}cpu")
        return ("skip", f"no runner with {n} vCPUs")
    if re.match(r"^ubuntu-\d\d\.\d\d", low) and not low.startswith("ubuntu-24.04"):
        return ("skip", PINNED)
    return ("skip", UNKNOWN)


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def _blank(s: str) -> bool:
    t = s.strip()
    return not t or t.startswith("#")


def _key_at(s: str, pos: int) -> Optional[Tuple[str, int]]:
    """A mapping key starting at pos: its name and the column after its colon."""
    m = _KEY.match(s, pos)
    if not m:
        return None
    return (m.group(1) or m.group(2) or m.group(3)), m.end()


def _scalar(s: str, pos: int, line: int, flow: bool) -> Optional[Tuple[Token, int]]:
    """A quoted or plain scalar starting at or after pos, and the column after it."""
    while pos < len(s) and s[pos] == " ":
        pos += 1
    if pos >= len(s):
        return None
    c = s[pos]
    if c == '"':
        i = pos + 1
        while i < len(s) and s[i] != '"':
            i += 2 if s[i] == "\\" else 1
        if i >= len(s):
            return None
        return Token(line, pos, i + 1, s[pos + 1 : i], '"', flow), i + 1
    if c == "'":
        i = pos + 1
        while i < len(s):
            if s[i] == "'":
                if s[i + 1 : i + 2] == "'":
                    i += 2
                    continue
                break
            i += 1
        if i >= len(s):
            return None
        return Token(line, pos, i + 1, s[pos + 1 : i].replace("''", "'"), "'", flow), i + 1
    if c in "&*!|>%@`{}[],#-?" and not (c == "-" and s[pos + 1 : pos + 2] not in ("", " ")):
        return None
    end = len(s)
    expression = s.startswith("${{", pos)
    for i in range(pos, len(s)):
        if s[i] == "#" and s[i - 1] in " \t":
            end = i
            break
        if flow and s[i] in ",]}" and not expression:
            end = i
            break
    raw = s[pos:end].rstrip()
    if not raw:
        return None
    if not expression and (": " in raw or raw.endswith(":")):
        return None
    return Token(line, pos, pos + len(raw), raw, "", flow), pos + len(raw)


def _flow_list(s: str, pos: int, line: int) -> Optional[Tuple[List[Token], int]]:
    """An inline list starting with [ at pos, all on one line: its items and the column after ]."""
    pos += 1
    items: List[Token] = []
    while True:
        while pos < len(s) and s[pos] == " ":
            pos += 1
        if pos >= len(s):
            return None
        if s[pos] == "]":
            return items, pos + 1
        got = _scalar(s, pos, line, True)
        if not got:
            return None
        items.append(got[0])
        pos = got[1]
        while pos < len(s) and s[pos] == " ":
            pos += 1
        if pos < len(s) and s[pos] == ",":
            pos += 1
        elif pos >= len(s) or s[pos] != "]":
            return None


def _next(lines: List[str], i: int, end: int) -> int:
    """The first line from i that holds something, or end."""
    while i < end and _blank(lines[i]):
        i += 1
    return i


def _block_end(lines: List[str], i: int, end: int) -> int:
    """Where the block under the key on line i stops: the next line indented no deeper."""
    ind = _indent(lines[i])
    k = i + 1
    while k < end:
        if not _blank(lines[k]) and _indent(lines[k]) <= ind:
            # A block list may sit at its key's own indentation.
            if not (_indent(lines[k]) == ind and lines[k].lstrip().startswith("-") and not lines[i].lstrip().startswith("-")):
                return k
        k += 1
    return end


def _read_value(lines: List[str], i: int, col: int, end: int) -> Tuple[str, List[Token], bool]:
    """The value of the key on line i, after its colon at col: ("labels", tokens, is a list),
    ("group", [], False) or ("unread", [], False)."""
    unread: Tuple[str, List[Token], bool] = ("unread", [], False)
    s = lines[i]
    rest = s[col:].strip()
    key_indent = _indent(s)
    if rest and not rest.startswith("#"):
        start = col + (len(s[col:]) - len(s[col:].lstrip(" ")))
        if rest.startswith("["):
            got = _flow_list(s, start, i)
            if got and _blank(s[got[1] :]):
                return ("labels", got[0], True)
            return unread
        if rest.startswith("{"):
            return ("group", [], False) if re.search(r"\bgroup\s*:", rest) else unread
        one = _scalar(s, start, i, False)
        if one and _blank(s[one[1] :]):
            return ("labels", [one[0]], False)
        return unread
    j = _next(lines, i + 1, end)
    if j >= end or _indent(lines[j]) < key_indent:
        return unread
    first = _indent(lines[j])
    body = lines[j].strip()
    if body == "-" or body.startswith("- "):
        items: List[Token] = []
        k = j
        while k < end:
            if _blank(lines[k]):
                k += 1
                continue
            ind = _indent(lines[k])
            item = lines[k].strip()
            if ind > first:
                return unread
            if ind < first or not item.startswith("-"):
                break
            got = _scalar(lines[k], ind + 1, k, False) if item.startswith("- ") else None
            if not got or not _blank(lines[k][got[1] :]):
                return unread
            items.append(got[0])
            k += 1
        return ("labels", items, True)
    if first <= key_indent:
        return unread
    labels: Optional[Tuple[int, int]] = None
    k = j
    while k < end:
        if _blank(lines[k]):
            k += 1
            continue
        ind = _indent(lines[k])
        if ind < first:
            break
        if ind == first:
            key = _key_at(lines[k], ind)
            if not key:
                return unread
            if key[0] == "group":
                return ("group", [], False)
            if key[0] == "labels":
                labels = (k, key[1])
        k += 1
    if labels:
        return _read_value(lines, labels[0], labels[1], k)
    return unread


def _shown(tokens: List[Token], is_list: bool) -> str:
    return "[" + ", ".join(t.value for t in tokens) + "]" if is_list else tokens[0].value


class _Pass:
    """One file's edits and report as they build up."""

    def __init__(self, lines: List[str], fallback: bool):
        self.lines = lines
        self.fallback = fallback
        self.edits: Dict[int, List[Tuple[int, int, str]]] = {}
        self.changes: List[Dict[str, Any]] = []
        self.untouched: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []
        self._ours = False

    def warn(self, name: str, start: int, end: int) -> None:
        """What this job's own lines ask for that a runner still can't give (WARNINGS)."""
        seen = set()
        for n in range(start, end):
            text = self.lines[n]
            if text.strip().startswith("#"):
                continue
            text = re.sub(r"\s#\s.*$", "", text)
            for code, pattern, message in WARNINGS:
                if pattern.search(text) and (code, n) not in seen:
                    seen.add((code, n))
                    self.warnings.append({"job": name, "line": n + 1, "code": code, "message": message})

    def skip(self, job: str, line: int, runs_on: str, reason: str) -> None:
        self.untouched.append({"job": job, "line": line + 1, "runsOn": runs_on, "reason": reason})

    def change(self, job: str, t: Token, new: str, with_fallback: bool, note: Optional[str] = None) -> None:
        shown = new
        if with_fallback:
            shown = FALLBACK
            raw = FALLBACK if not t.quote and not t.flow else f'"{FALLBACK}"'
        else:
            raw = f"{t.quote}{new}{t.quote}"
        self.edits.setdefault(t.line, []).append((t.start, t.end, raw))
        row: Dict[str, Any] = {"job": job, "line": t.line + 1, "old": t.value, "new": shown}
        if note:
            row["note"] = note
        self.changes.append(row)

    def job(self, name: str, start: int, end: int) -> None:
        before, self._ours = len(self.changes), False
        self._job(name, start, end)
        if len(self.changes) > before or self._ours:
            self.warn(name, start, end)

    def _job(self, name: str, start: int, end: int) -> None:
        lines = self.lines
        first = _next(lines, start + 1, end)
        if first >= end:
            return
        child = _indent(lines[first])
        runs_on: Optional[Tuple[int, int]] = None
        strategy: Optional[int] = None
        for k in range(first, end):
            if _blank(lines[k]) or _indent(lines[k]) != child:
                continue
            key = _key_at(lines[k], child)
            if not key:
                continue
            if key[0] == "runs-on" and runs_on is None:
                runs_on = (k, key[1])
            elif key[0] == "strategy" and strategy is None:
                strategy = k
        if runs_on is None:
            return  # a reusable workflow (uses:), or nothing to read
        at, col = runs_on
        written = lines[at][col:].strip()
        kind, tokens, is_list = _read_value(lines, at, col, _block_end(lines, at, end))
        if kind == "group":
            return self.skip(name, at, written or "group", GROUP)
        if kind == "unread" or not tokens:
            return self.skip(name, at, written, EXPRESSION if "${{" in written else UNREAD)
        if len(tokens) == 1:
            t = tokens[0]
            m = _MATRIX.match(t.value.strip())
            if m:
                return self.matrix(name, m.group(1), t, strategy, end)
            what, arg = classify(t.value)
            if what == "ours":
                self._ours = True
            if what == "skip":
                self.skip(name, t.line, _shown(tokens, is_list), arg)
            elif what == "rewrite":
                if arg == OURS:
                    self.change(name, t, arg, self.fallback)
                else:
                    self.change(name, t, arg, False, SIZED_NOTE if self.fallback else None)
            return
        kinds = [classify(t.value) for t in tokens]
        if any(k[0] == "ours" for k in kinds):
            self._ours = True
        if any(t.value.strip().lower() == "self-hosted" for t in tokens):
            if not any(k[0] == "ours" for k in kinds):
                self.skip(name, at, _shown(tokens, True), SELF_HOSTED)
            return
        refused = [k for k in kinds if k[0] == "skip"]
        if refused:
            return self.skip(name, at, _shown(tokens, True), refused[0][1])
        for t, (what, arg) in zip(tokens, kinds):
            if what == "rewrite":
                self.change(name, t, arg, False, (SIZED_NOTE if arg != OURS else LIST_NOTE) if self.fallback else None)

    def matrix(self, name: str, key: str, expr: Token, strategy: Optional[int], end: int) -> None:
        """runs-on: ${{ matrix.<key> }}: rewrite the literal entries of that matrix list."""
        label = f"{name} (matrix {key})"
        tokens = self._matrix_tokens(key, strategy, end)
        if not tokens:
            return self.skip(name, expr.line, expr.value, f"{EXPRESSION} (matrix.{key} is not a list this command can read)")
        for t in tokens:
            what, arg = classify(t.value)
            if what == "ours":
                self._ours = True
            if what == "skip":
                self.skip(label, t.line, t.value, arg)
            elif what == "rewrite":
                self.change(label, t, arg, False, (SIZED_NOTE if arg != OURS else MATRIX_NOTE) if self.fallback else None)

    def _matrix_tokens(self, key: str, strategy: Optional[int], end: int) -> List[Token]:
        lines = self.lines
        if strategy is None:
            return []
        s_end = _block_end(lines, strategy, end)
        s_first = _next(lines, strategy + 1, s_end)
        if s_first >= s_end:
            return []
        s_child = _indent(lines[s_first])
        for k in range(s_first, s_end):
            if _blank(lines[k]) or _indent(lines[k]) != s_child:
                continue
            found = _key_at(lines[k], s_child)
            if found and found[0] == "matrix":
                return self._matrix_block(key, k, found[1], _block_end(lines, k, s_end))
        return []

    def _matrix_block(self, key: str, at: int, col: int, end: int) -> List[Token]:
        lines = self.lines
        rest = lines[at][col:].strip()
        if rest.startswith("{"):
            m = re.search(r"[{,\s]" + re.escape(key) + r"\s*:\s*(?=\[)", lines[at][col:])
            got = _flow_list(lines[at], col + m.end(), at) if m else None
            return got[0] if got else []
        if rest and not rest.startswith("#"):
            return []
        first = _next(lines, at + 1, end)
        if first >= end:
            return []
        child = _indent(lines[first])
        tokens: List[Token] = []
        for k in range(first, end):
            if _blank(lines[k]) or _indent(lines[k]) != child:
                continue
            found = _key_at(lines[k], child)
            if not found:
                continue
            if found[0] == key:
                kind, got, is_list = _read_value(lines, k, found[1], _block_end(lines, k, end))
                if kind != "labels" or not is_list:
                    return []
                tokens.extend(got)
            elif found[0] == "include":
                # Entries with one key to a line ("- os: ubuntu-latest") or one entry to a line in braces.
                for n in range(k + 1, _block_end(lines, k, end)):
                    if _blank(lines[n]):
                        continue
                    braces = re.match(r"\s*-\s*\{(?:.*,)?\s*" + re.escape(key) + r"\s*:\s*", lines[n])
                    if braces:  # "- { os: ubuntu-latest, node: 22 }"
                        one = _scalar(lines[n], braces.end(), n, True)
                        if one:
                            tokens.append(one[0])
                        continue
                    m = re.match(r"\s*(?:-\s+)?", lines[n])
                    entry = _key_at(lines[n], m.end() if m else 0)
                    if entry and entry[0] == key:
                        one = _scalar(lines[n], entry[1], n, False)
                        if one and _blank(lines[n][one[1] :]):
                            tokens.append(one[0])
        return tokens


def migrate_text(text: str, fallback: bool = False) -> Tuple[str, Report]:
    """One workflow file's text in; the new text and a report out. Only runs-on labels (and the
    matrix lists they point at) change. The report has "changes" (job, line, old, new, and a
    note when --fallback couldn't apply) and "untouched" (job, line, runsOn, reason)."""
    parts = _LINE.findall(text)
    lines: List[str] = []
    eols: List[str] = []
    for p in parts:
        body = p.rstrip("\n")
        eol = p[len(body) :]
        if body.endswith("\r"):
            body, eol = body[:-1], "\r" + eol
        lines.append(body)
        eols.append(eol)
    run = _Pass(lines, fallback)
    total = len(lines)
    for i, s in enumerate(lines):
        if _blank(s) or _indent(s) != 0:
            continue
        key = _key_at(s, 0)
        if not key or key[0] != "jobs" or not _blank(s[key[1] :]):
            continue
        end = _block_end(lines, i, total)
        first = _next(lines, i + 1, end)
        if first >= end:
            break
        child = _indent(lines[first])
        k = first
        while k < end:
            if not _blank(lines[k]) and _indent(lines[k]) == child:
                job = _key_at(lines[k], child)
                if job and _blank(lines[k][job[1] :]):
                    stop = _block_end(lines, k, end)
                    run.job(job[0], k, stop)
                    k = stop
                    continue
            k += 1
        break
    for n, edits in run.edits.items():
        s = lines[n]
        for start, stop, raw in sorted(edits, reverse=True):
            s = s[:start] + raw + s[stop:]
        lines[n] = s
    return "".join(a + b for a, b in zip(lines, eols)), {"changes": run.changes, "untouched": run.untouched, "warnings": run.warnings}


def workflow_files(root: Path) -> List[Path]:
    """The workflow files of the repository at root, in name order."""
    folder = root / ".github" / "workflows"
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix in (".yml", ".yaml"))


def scan(root: Path, fallback: bool = False) -> List[Dict[str, Any]]:
    """Reads every workflow under root and works out the edits, writing nothing. Each result has
    file (relative to root), changes, untouched, and the new text under "text" when it differs."""
    results: List[Dict[str, Any]] = []
    for path in workflow_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            old = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            results.append({"file": rel, "changes": [], "untouched": [], "error": "not UTF-8 text; left as it is"})
            continue
        new, report = migrate_text(old, fallback)
        row: Dict[str, Any] = {"file": rel, **report}
        if new != old:
            row["text"] = new
        results.append(row)
    return results


def write(root: Path, results: List[Dict[str, Any]]) -> List[str]:
    """Writes the files scan() found edits for, byte for byte apart from the labels. Returns them."""
    done = []
    for r in results:
        if "text" in r:
            (root / r["file"]).write_bytes(r["text"].encode("utf-8"))
            done.append(r["file"])
    return done


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def _run(cmd: List[str], cwd: Path) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)


def check_pull_request(root: Path, run: Runner = _run) -> None:
    """Raises MigrateError unless --pr can go ahead: git and gh installed, root in a git
    repository, and nothing uncommitted. Changes nothing."""
    for tool in ("git", "gh"):
        if not shutil.which(tool):
            raise MigrateError(f"--pr needs the {tool} command, and it isn't installed. Nothing was changed. Use --write to edit the files and open the pull request yourself.")
    inside = run(["git", "rev-parse", "--is-inside-work-tree"], root)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise MigrateError(f"--pr needs a git repository, and {root} isn't one. Nothing was changed.")
    status = run(["git", "status", "--porcelain"], root)
    if status.returncode != 0:
        raise MigrateError(f"git status failed: {status.stderr.strip()}. Nothing was changed.")
    if status.stdout.strip():
        raise MigrateError("--pr needs a clean working tree, and there are uncommitted changes. Commit or stash them first. Nothing was changed.")


def pull_request_body(results: List[Dict[str, Any]]) -> str:
    out = ["Moves these jobs to Quiet Robot runners (`runs-on: quietrobot`).", ""]
    for r in results:
        if r["changes"]:
            out.append(f"`{r['file']}`")
            out.extend(f"- {c['job']}: `{c['old']}` to `{c['new']}`" for c in r["changes"])
            out.append("")
    warned = [(r["file"], w) for r in results for w in r.get("warnings", [])]
    if warned:
        out.append("Still may not run on a Quiet Robot runner (check these jobs after merging):")
        out.extend(f"- `{f}` {w['job']}, line {w['line']}: {w['message']}" for f, w in warned)
        out.append("")
    left = [(r["file"], u) for r in results for u in r["untouched"]]
    if left:
        out.append("Not changed:")
        out.extend(f"- `{f}` {u['job']}: `{u['runsOn']}` ({u['reason']})" for f, u in left)
        out.append("")
    return "\n".join(out)


def open_pull_request(root: Path, results: List[Dict[str, Any]], run: Runner = _run) -> str:
    """Branch, write, commit, push and open the pull request with the user's own git and gh.
    Call check_pull_request first. Returns the pull request's address."""

    def step(cmd: List[str], changed: bool) -> str:
        r = run(cmd, root)
        if r.returncode != 0:
            where = f" The edits are on the branch {BRANCH}." if changed else " Nothing was changed."
            raise MigrateError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout).strip()}.{where}")
        return r.stdout.strip()

    step(["git", "checkout", "-b", BRANCH], False)
    files = write(root, results)
    step(["git", "add", "--", *files], True)
    step(["git", "commit", "-m", PR_TITLE], True)
    step(["git", "push", "-u", "origin", BRANCH], True)
    out = step(["gh", "pr", "create", "--title", PR_TITLE, "--body", pull_request_body(results), "--head", BRANCH], True)
    return out.splitlines()[-1] if out else ""


def summary(root: Path, results: List[Dict[str, Any]], wrote: bool, pull_request: Optional[str] = None) -> Dict[str, Any]:
    """The --json report: no file text, only what changed and what didn't."""
    files = [{k: v for k, v in r.items() if k != "text"} for r in results]
    return {
        "path": str(root),
        "wrote": wrote,
        "pullRequest": pull_request,
        "changed": sum(len(r["changes"]) for r in results),
        "untouched": sum(len(r["untouched"]) for r in results),
        "warnings": sum(len(r.get("warnings", [])) for r in results),
        "files": files,
    }


def render(report: Dict[str, Any]) -> str:
    """The report as text: per file and job, old -> new, then the jobs left alone and why."""
    if not report["files"]:
        return f"No workflow files in {Path(report['path']) / '.github' / 'workflows'}."
    out: List[str] = []
    for f in report["files"]:
        if not (f["changes"] or f["untouched"] or f.get("warnings") or f.get("error")):
            continue
        out.append(f["file"])
        if f.get("error"):
            out.append(f"  {f['error']}")
        for c in f["changes"]:
            note = f" ({c['note']})" if c.get("note") else ""
            out.append(f"  {c['job']}: {c['old']} -> {c['new']}{note}")
        if f.get("warnings"):
            out.append("  May not run on a Quiet Robot runner:")
            out.extend(f"    {w['job']} line {w['line']}: {w['message']}" for w in f["warnings"])
        if f["untouched"]:
            out.append("  Not changed:")
            out.extend(f"    {u['job']}: {u['runsOn']} ({u['reason']})" for u in f["untouched"])
    n = report["changed"]
    files = sum(1 for f in report["files"] if f["changes"])
    if not n:
        out.append("Nothing to change.")
    elif report.get("pullRequest"):
        out.append(f"Changed {n} runs-on label{'s' if n != 1 else ''} in {files} file{'s' if files != 1 else ''}. Pull request: {report['pullRequest']}")
    elif report["wrote"]:
        out.append(f"Changed {n} runs-on label{'s' if n != 1 else ''} in {files} file{'s' if files != 1 else ''}.")
    else:
        out.append(
            f"{n} runs-on label{'s' if n != 1 else ''} in {files} file{'s' if files != 1 else ''} would change. Nothing was written: "
            "run again with --write to edit the files, or --pr to open a pull request."
        )
    return "\n".join(out)
