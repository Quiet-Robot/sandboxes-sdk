"""Claude's agent toolset (bash, read, write, edit, glob, grep), run in a Quiet Robot sandbox.

Same names and inputs as the `agent_toolset_20260401` tools a Claude Managed
Agent calls, so the agent needs no change. Each call goes through the Quiet
Robot API: your organization's approval rules hold commands for a person, the
sandbox's network rules apply, and every command and file lands in the audit
log. Nothing runs on the machine the worker runs on.
"""

from __future__ import annotations

import base64
import re
import shlex
import uuid
from typing import Any, Callable, List, Optional, TypeVar

import anyio.to_thread
from anthropic.lib.tools import BetaAsyncFunctionTool, ToolError, beta_async_tool
from anthropic.types.beta import (
    BetaManagedAgentsAgentToolset20260401BashInput as BashInput,
    BetaManagedAgentsAgentToolset20260401EditInput as EditInput,
    BetaManagedAgentsAgentToolset20260401GlobInput as GlobInput,
    BetaManagedAgentsAgentToolset20260401GrepInput as GrepInput,
    BetaManagedAgentsAgentToolset20260401ReadInput as ReadInput,
    BetaManagedAgentsAgentToolset20260401WriteInput as WriteInput,
)
from quietrobot_sandboxes import CommandDeniedError, SandboxesError

from ._session import APPROVALS_URL, HOME, STOPPED, RunStopped, SessionSandbox, log

T = TypeVar("T")

# The limits of Anthropic's own implementations, so the agent sees the same tools.
BASH_TIMEOUT_MS = 295_000
BASH_OUTPUT_LIMIT = 30_000
READ_LIMIT = 110_000
EDIT_LIMIT = 256 * 1024
GREP_OUTPUT_LIMIT = 100 * 1024
GLOB_RESULT_LIMIT = 200
IMAGE_B64_LIMIT = 5 * 1024 * 1024
PDF_LIMIT = 20 * 1024 * 1024

REFUSED = "A person or a rule refused this command, so it didn't run. Don't work around it: try another way, or stop and say what you need."
NO_DECISION = "Nobody decided on this command in time, so it didn't run. Try another way, or stop and say what you need."

_MEDIA = {
    "image/png": rb"\x89PNG\r\n\x1a\n",
    "image/jpeg": rb"\xff\xd8\xff",
    "image/gif": rb"GIF8[79]a",
    "image/webp": rb"(?s)RIFF.{4}WEBP",
    "application/pdf": rb"%PDF-",
}
_MEDIA_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf")

# Fixed commands: what the agent asked for travels in environment variables, never in the command text.
GLOB_CMD = (
    'cd -- "$CLAUDE_ROOT" && shopt -s globstar nullglob dotglob && IFS= && found=($CLAUDE_GLOB) && '
    'if [ ${#found[@]} -eq 0 ]; then echo "no matches"; else ls -1td -- "${found[@]/#/$PWD/}" | head -n '
    f"{GLOB_RESULT_LIMIT}; fi"
)
GREP_CMD = (
    'if command -v rg >/dev/null 2>&1; then rg --no-config -n --no-heading -e "$CLAUDE_PATTERN" -- "$CLAUDE_PATH"; '
    'else grep -rnE -e "$CLAUDE_PATTERN" -- "$CLAUDE_PATH"; fi'
)


def in_bash(command: str) -> str:
    """The command, run by bash rather than the sandbox's /bin/sh.

    It stays verbatim in the text the API gets, inside a quoted heredoc, so a
    person approving it reads it as written and the organization's approval
    rules match it as written.
    """
    tag = f"CLAUDE_{uuid.uuid4().hex[:12]}"
    return f"exec bash -c \"$(cat <<'{tag}'\n{command}\n{tag}\n)\""


# A command that is only a `cd` moves where later commands run, as in a shell that stays open.
_LONE_CD = re.compile(r"^\s*cd(\s+[^;&|<>()$`\\\n*?{}]+)?\s*$")


def _clip(s: str, limit: int) -> str:
    if len(s) <= limit:
        return s
    half = limit // 2
    return f"{s[:half]}\n...[{len(s) - limit} characters cut]...\n{s[-half:]}"


async def _in_thread(fn: Callable[[], T]) -> T:
    """Runs a blocking Quiet Robot call off the event loop the worker's heartbeat shares."""
    return await anyio.to_thread.run_sync(fn, abandon_on_cancel=True)


def _governed(name: str, box: SessionSandbox, what: str, fn: Callable[[], T]) -> Callable[[], T]:
    """fn, with the answers Quiet Robot can give turned into tool errors the agent can read,
    and its outcome on the run's log."""

    def call() -> T:
        outcome = "failed"
        started = box.calls
        try:
            result = fn()
            outcome = "ok"
            return result
        except RunStopped as stop:
            outcome = "stopped"
            raise ToolError(STOPPED.format(reason=stop)) from stop
        except CommandDeniedError as e:
            outcome = "denied"
            raise ToolError(REFUSED) from e
        except SandboxesError as e:
            if e.code == "approval_timeout":
                outcome = "no reply"
                raise ToolError(NO_DECISION) from e
            if e.status == 404 and name in ("read", "edit"):
                raise ToolError(f"{name}: no such file") from e
            raise ToolError(f"{name}: {e.message}") from e
        finally:
            if outcome != "stopped" and box.calls > started:  # a call that never reached the sandbox isn't logged
                box.finish_call(outcome, what)

    return call


def _run(box: SessionSandbox, what: str, cmd: str, *, cwd: Optional[str] = None, env: Optional[dict] = None, timeout_ms: int = 60_000) -> dict:
    """Runs one command, telling the Playground run while a person decides on it."""
    sbx = box.start_call(what)
    held = []

    def pending(e: dict) -> None:
        held.append(True)
        log.info("session %s: held for approval at %s: %s", box.session_id, APPROVALS_URL, what)
        box.report("waiting", f"Waiting for a person to approve: {what}")

    e = sbx.exec(cmd, cwd=cwd, env=env, timeout_ms=timeout_ms, on_pending=pending)
    if held:
        box.report("running", what)
    return e


def _output(e: dict, limit: int) -> str:
    out = e.get("stdout") or ""
    err = e.get("stderr") or ""
    if err:
        out = f"{out}\n{err}" if out else err
    return _clip(out, limit)


def bash_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(command: str, timeout_ms: Optional[int]) -> str:
        limit = min(timeout_ms or BASH_TIMEOUT_MS, BASH_TIMEOUT_MS) if (timeout_ms or 0) > 0 else BASH_TIMEOUT_MS
        e = _run(box, f"bash: {command}", in_bash(command), cwd=box.cwd, timeout_ms=limit)
        out = _output(e, BASH_OUTPUT_LIMIT)
        code = e.get("exitCode")
        if code == 0:
            lone = _LONE_CD.match(command)
            if lone:
                target = (lone.group(1) or "~").strip()
                box.cwd = box.path(shlex.split(target)[0] if target else "~", box.cwd)
            return out
        if code is None:
            raise ToolError(f"{out or '(no output)'}\n[the command ended without an exit code: {e.get('status')}]")
        raise ToolError(f"{out or '(no output)'}\n[exit code {code}]")

    @beta_async_tool(name="bash", input_schema=BashInput)
    async def bash(command: Optional[str] = None, restart: Optional[bool] = None, timeout_ms: Optional[int] = None) -> str:
        """Run a bash command in the Quiet Robot sandbox."""
        if restart:
            box.cwd = HOME
            if not command:
                return "bash session restarted"
        if not command:
            raise ToolError("bash: command is required")
        return await _in_thread(_governed("bash", box, f"bash: {command}", lambda: run(command, timeout_ms)))

    return bash


def _media_type(path: str, data: bytes) -> Optional[str]:
    if not path.lower().endswith(_MEDIA_EXTENSIONS):
        return None
    return next((m for m, sig in _MEDIA.items() if re.match(sig, data[:12])), None)


def read_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(file_path: str, view_range: Optional[List[int]]) -> Any:
        if view_range and len(view_range) != 2:
            raise ToolError("read: view_range must be [start_line, end_line]")
        sbx = box.start_call(f"read: {file_path}")
        data = sbx.files.read(box.path(file_path))
        media = _media_type(file_path, data)
        if media:
            if view_range:
                raise ToolError("read: view_range is not supported for image/PDF files")
            b64 = base64.standard_b64encode(data).decode("ascii")
            if media == "application/pdf":
                if len(data) > PDF_LIMIT:
                    raise ToolError(f"read: {file_path} is {len(data)} bytes, exceeds {PDF_LIMIT}-byte limit for PDF files.")
                return [{"type": "document", "source": {"type": "base64", "media_type": media, "data": b64}}]
            if len(b64) > IMAGE_B64_LIMIT:
                raise ToolError(f"read: {file_path} is too large for an image ({len(data)} bytes).")
            return [{"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}}]
        if len(data) > READ_LIMIT and not view_range:
            raise ToolError(
                f"read: {file_path} is {len(data)} bytes, exceeds {READ_LIMIT}-byte limit. "
                "Use the view_range parameter to read specific line ranges, e.g. view_range: [1, 500]."
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ToolError(f"read: {file_path}: not valid UTF-8 text (binary files are only supported for image/PDF extensions)") from e
        if not view_range:
            return text
        start, end = view_range
        lines = text.split("\n")
        part = "\n".join(lines[max(0, start - 1) : end if end > 0 else len(lines)])
        if len(part) > READ_LIMIT:
            raise ToolError(f"read: lines {start} to {end} of {file_path} exceed {READ_LIMIT} bytes. Read fewer lines.")
        return part

    @beta_async_tool(name="read", input_schema=ReadInput)
    async def read(file_path: str, view_range: Optional[List[int]] = None) -> Any:
        """Read a file in the Quiet Robot sandbox."""
        return await _in_thread(_governed("read", box, f"read: {file_path}", lambda: run(file_path, view_range)))

    return read


def write_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(file_path: str, content: str) -> str:
        sbx = box.start_call(f"write: {file_path}")
        sbx.files.write(box.path(file_path), content)
        return f"wrote {len(content.encode('utf-8'))} bytes to {file_path}"

    @beta_async_tool(name="write", input_schema=WriteInput)
    async def write(file_path: str, content: str) -> str:
        """Write a file in the Quiet Robot sandbox, creating parent folders as needed."""
        return await _in_thread(_governed("write", box, f"write: {file_path}", lambda: run(file_path, content)))

    return write


def edit_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(file_path: str, old_string: str, new_string: str, replace_all: Optional[bool]) -> str:
        sbx = box.start_call(f"edit: {file_path}")
        path = box.path(file_path)
        data = sbx.files.read(path)
        if len(data) > EDIT_LIMIT:
            raise ToolError(f"edit: {file_path} is {len(data)} bytes, exceeds {EDIT_LIMIT}-byte limit.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ToolError(f"edit: {file_path}: not valid UTF-8 text (cannot edit binary files)") from e
        count = text.count(old_string) if old_string else 0
        if count == 0:
            raise ToolError(f"edit: old_string not found in {file_path}")
        if count > 1 and not replace_all:
            raise ToolError(f"edit: old_string appears {count} times in {file_path} (must be unique)")
        updated = text.replace(old_string, new_string) if replace_all else text.replace(old_string, new_string, 1)
        if len(updated.encode("utf-8")) > EDIT_LIMIT:
            raise ToolError(f"edit: the result would be over the {EDIT_LIMIT}-byte limit.")
        sbx.files.write(path, updated)
        return f"edited {file_path} ({count if replace_all else 1} replacement(s))"

    @beta_async_tool(name="edit", input_schema=EditInput)
    async def edit(file_path: str, old_string: str, new_string: str, replace_all: Optional[bool] = None) -> str:
        """Replace text in a file in the Quiet Robot sandbox by exact string match."""
        return await _in_thread(_governed("edit", box, f"edit: {file_path}", lambda: run(file_path, old_string, new_string, replace_all)))

    return edit


def glob_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(pattern: str, path: Optional[str]) -> str:
        root = box.path(path)
        e = _run(box, f"glob: {pattern}", in_bash(GLOB_CMD), env={"CLAUDE_ROOT": root, "CLAUDE_GLOB": pattern})
        if e.get("exitCode") != 0:
            raise ToolError(f"glob: {_output(e, 2_000) or 'failed'}")
        return (e.get("stdout") or "").strip() or "no matches"

    @beta_async_tool(name="glob", input_schema=GlobInput)
    async def glob(pattern: str, path: Optional[str] = None) -> str:
        """List files matching a glob pattern in the Quiet Robot sandbox, newest first."""
        return await _in_thread(_governed("glob", box, f"glob: {pattern}", lambda: run(pattern, path)))

    return glob


def grep_tool(box: SessionSandbox) -> BetaAsyncFunctionTool[Any]:
    def run(pattern: str, path: Optional[str]) -> str:
        e = _run(box, f"grep: {pattern}", GREP_CMD, env={"CLAUDE_PATTERN": pattern, "CLAUDE_PATH": box.path(path)})
        code = e.get("exitCode")
        if code == 1:
            return "no matches"
        if code != 0:
            raise ToolError(f"grep: {_output(e, 2_000) or 'failed'}")
        out = e.get("stdout") or ""
        if len(out) > GREP_OUTPUT_LIMIT:
            out = out[:GREP_OUTPUT_LIMIT] + f"\n[output truncated at {GREP_OUTPUT_LIMIT} bytes]"
        return out

    @beta_async_tool(name="grep", input_schema=GrepInput)
    async def grep(pattern: str, path: Optional[str] = None) -> str:
        """Search file contents in the Quiet Robot sandbox for a regular expression."""
        return await _in_thread(_governed("grep", box, f"grep: {pattern}", lambda: run(pattern, path)))

    return grep


def quietrobot_toolset(box: SessionSandbox) -> List[BetaAsyncFunctionTool[Any]]:
    """The six agent toolset tools, bound to one session's sandbox.

    When the worker is done with the session's work it closes every tool, which
    finishes the Playground run and pauses the sandbox (once, whichever tools ran).
    """
    tools = [bash_tool(box), read_tool(box), write_tool(box), edit_tool(box), glob_tool(box), grep_tool(box)]

    async def aclose() -> None:
        await anyio.to_thread.run_sync(box.close)

    for tool in tools:
        tool.aclose = aclose  # type: ignore[attr-defined]
    return tools
