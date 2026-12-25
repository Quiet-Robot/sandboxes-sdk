---
name: sandboxes
description: Run commands, code and web servers in a Quiet Robot sandbox (a Linux microVM) instead of on the user's machine. Use when you need to run untrusted or unfamiliar code, install packages, try a risky change, run a long job, or need a clean Linux box, and the Quiet Robot Sandboxes tools (create_sandbox, run_command) or the qr command line are available.
license: Apache-2.0
metadata:
  homepage: https://quietrobot.ai/sandboxes
---

# Quiet Robot Sandboxes

A sandbox is a Linux microVM that starts in about half a second. Anything you run
there stays there: the user's machine, files and keys are never touched. The
user's organization has a policy that applies to every command, and some
commands wait for a person to approve them.

## Pick the way in

1. **MCP tools** (`create_sandbox`, `run_command`, ...): use them when they are
   in your tool list. Tools that take `sandboxId` use the current sandbox when
   you leave it out, and start one if there is none.
2. **`qr` command line**: when there are no MCP tools but you have a shell and
   `qr --help` works. It needs `QR_API_KEY` in the environment. Add `--json`
   for output you can parse.
3. Neither: tell the user how to connect it (one of these is enough):
   - Claude Code: `claude mcp add --transport http quietrobot-sandboxes https://api.quietrobot.ai/mcp`
   - Any MCP client: the server URL `https://api.quietrobot.ai/mcp` (it signs in with OAuth)
   - A shell: `pipx install quietrobot-sandboxes` and an API key from https://quietrobot.ai/app (API keys)

## The usual flow

| Step | MCP tool | `qr` |
| --- | --- | --- |
| Start one | `create_sandbox` (pick `template`, `egress`, `allow`) | `qr create --template base --egress allowlist --allow pypi.org` |
| Run a command | `run_command` | `qr exec <id> -- <command>` |
| Start a server or long job | `run_command` with `background: true`, then `get_command` | `qr exec --background <id> -- <command>`, then `qr logs -f <exe>` |
| Python with state kept between calls | `run_code` | `qr code <id>` |
| Files | `write_file`, `read_file`, `list_files` | `qr cp ./src <id>:app`, `qr cp <id>:out ./out` |
| Give a person a file | `share_file` | `qr file-link <id> report.pdf` |
| Share a web server | `expose_port` | `qr expose <id> 3000`, `qr link <id> 3000 --expires 1h` |
| Save a point to go back to | `snapshot_sandbox`, later `rewind_sandbox` | `qr snapshot <id>`, `qr rewind <id>` |
| Stop paying while you wait | `pause_sandbox`, `resume_sandbox` | `qr pause <id>`, `qr resume <id>` |
| What happened | `sandbox_report` | `qr report <id>` |
| Why something failed | `search_logs`, then `get_trace` | `qr search-logs --failed`, `qr trace <id>` |
| Done | `destroy_sandbox` | `qr rm <id>` |

The home folder is `/home/sandbox`; relative paths are inside it.

## Templates

Call `list_templates` (or `qr templates`) when unsure. Ours: `base` (default),
`minimal`, `code-interpreter` (Python data stack), `browser` (Chromium and
Playwright), `desktop` (a graphical desktop), `coding-agent`,
`postgres`, `github-runner`,
`browser-agent`, and `ubuntu` (Ubuntu 24.04 LTS, like `base`; `ubuntu:24.04` also
works). The rest are Debian. `go`, `mcp-toolbox`, `reverse-engineering`,
`fullstack-js`, `rust`, `agent-frameworks` and `documents` are
archived: asking for one returns an error that names what to use instead. The organization may have its own templates too;
`build_template` makes one from a Dockerfile and `check_template` says when it is ready.
Starting from the right template beats installing everything yourself.

## Network

Sandboxes reach only what their egress rules allow. Choose the narrowest
setting that works: `deny` for pure computation, `allowlist` with the hosts
you need (for example `pypi.org`, `files.pythonhosted.org`,
`registry.npmjs.org`, `github.com`) for installs and clones. If a download
fails with a connection error, the host is probably not allowed: say which
host, and start a new sandbox with it in `allow` rather than looking for a
way around the rule. The organization's policy sets a ceiling no sandbox can
go past.

## Approvals: never work around them

When a policy rule holds a command, the tool answers `pending_approval` with
an `executionId`. That means a person has been asked.

- Tell the user what is waiting and why you ran it.
- Carry on with work that doesn't depend on it, and check it later with
  `get_command` (or `qr logs <exe>`).
- Never run the same command again, reword it, split it up, or move it to
  another sandbox to get past the rule. A denied command is a final answer:
  report it and ask the user how to go on.

## Good habits

- One sandbox per task. Reuse it across steps instead of starting a new one
  each time; the current sandbox carries over between tool calls.
- Snapshot before something you may want to undo (a migration, a big
  refactor, an upgrade), then `rewind_sandbox` if it goes wrong.
- `run_command` waits 60 seconds by default (`timeoutSeconds` up to 3600).
  Run servers and long installs with `background: true` and poll
  `get_command`, so a call doesn't time out.
- Show the user what you ran and the exit code, not just a summary. Include
  the important lines of output when something fails.
- Pause a sandbox you will come back to; destroy it when the task is done.
  Sandboxes stop at their time limit (30 minutes by default) either way.
- Keep secrets out of commands and files. If a task needs a key, ask the user
  to store it as a secret in the dashboard and pass its name in `secrets`.
