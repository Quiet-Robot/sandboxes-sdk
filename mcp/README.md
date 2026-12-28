# @quietrobot/sandboxes-mcp

[![mcptry](https://mcptry.com/badge/ai.quietrobot/sandboxes)](https://mcptry.com/servers/ai.quietrobot/sandboxes)

An MCP server that lets Claude Code, Cursor, Claude Desktop, VS Code or any
MCP client create and use Quiet Robot sandboxes: governed Linux microVMs where
the agent can run commands and code, edit files and start web servers without
touching your machine. Every command goes through your organization's policy,
and one a rule holds waits for a person to approve it.

## The quickest way: the hosted server

We run this server at `https://api.quietrobot.ai/mcp`. You sign in with your
Quiet Robot account the first time, so there's nothing to install and no key
to copy. [plugin/](https://github.com/Quiet-Robot/sandboxes-sdk/tree/main/plugin) has one-step installs for Claude Code,
Cursor, Codex, VS Code, Gemini CLI, Windsurf, Claude and ChatGPT, with skills
that teach the agent to use it well:

```text
/plugin marketplace add Quiet-Robot/sandboxes-sdk
/plugin install quietrobot-sandboxes@quietrobot
```

[![Add to Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/en/install-mcp?name=quietrobot-sandboxes&config=eyJ1cmwiOiJodHRwczovL2FwaS5xdWlldHJvYm90LmFpL21jcCJ9)
[![Install in VS Code](https://img.shields.io/badge/VS_Code-Install-0098FF?logo=visualstudiocode&logoColor=white)](https://vscode.dev/redirect/mcp/install?name=quietrobot-sandboxes&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Fapi.quietrobot.ai%2Fmcp%22%7D)

```sh
codex mcp add quietrobot-sandboxes --url https://api.quietrobot.ai/mcp && codex mcp login quietrobot-sandboxes
```

The hosted server never destroys sandboxes when a client disconnects; they
stop at their time limit (30 minutes by default).

## Run it yourself

Run this package locally when you'd rather use an API key, keep the server on
your machine, or embed it. Get an API key at
[quietrobot.ai/app](https://quietrobot.ai/app) → API keys.

**Claude Code**

```sh
claude mcp add quietrobot-sandboxes --env QR_API_KEY=qr_live_... -- npx -y @quietrobot/sandboxes-mcp
```

**Cursor** (`~/.cursor/mcp.json`), **Claude Desktop** (`claude_desktop_config.json`)
and most other clients take the same block:

```json
{
  "mcpServers": {
    "quietrobot-sandboxes": {
      "command": "npx",
      "args": ["-y", "@quietrobot/sandboxes-mcp"],
      "env": { "QR_API_KEY": "qr_live_..." }
    }
  }
}
```

**VS Code** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "quietrobot-sandboxes": {
      "command": "npx",
      "args": ["-y", "@quietrobot/sandboxes-mcp"],
      "env": { "QR_API_KEY": "${input:qr-key}" }
    }
  },
  "inputs": [{ "id": "qr-key", "type": "promptString", "description": "Quiet Robot API key", "password": true }]
}
```

Then ask your agent something like "start a sandbox, clone this repo into it
and run the tests".

## Tools

| Tool | What it does |
| --- | --- |
| `create_sandbox` | Starts a sandbox (template, including your own, region, size, CPU class, network rules, secrets, channels, or from a snapshot). Answers with what it got: template, CPU class, size, image, whether it came from the warm pool, and its deadline |
| `create_sandboxes` | Starts up to 100 alike sandboxes in one call, with `create_sandbox`'s options and `metadata` to label them; answers the ones started and a `failed` entry for each that wasn't. Doesn't change the current sandbox. Can take up to three minutes |
| `list_sandboxes` | Lists your running and paused sandboxes, newest first (`status: "all"` or `"stopped"` for the rest), as `{ sandboxes, shown, total }` |
| `list_templates` | Lists the templates a sandbox can start from: ours (code-interpreter, browser, desktop, coding-agent, postgres, github-runner, github-runner-full, browser-agent, ubuntu, base, minimal) and your own |
| `build_template` / `check_template` | Builds your own template from a Dockerfile (on one of ours, any public Linux image, or a private one from a registry you saved a login for), with a start command and a size if you like; says when it is ready, or why it failed |
| `run_command` | Runs a shell command and returns exit code and output; `background: true` starts a server or long job |
| `get_command` / `stop_command` | Reads a background command's new output, or stops it and everything it started; `stop_command` waits up to 10 s and returns the final exit code, or `stopping` if it hasn't ended yet |
| `preview_command` | Tries a command on a copy of the sandbox and reports which files it created, changed and deleted there. The command itself waits for a person. On Pro |
| `run_code` | Runs Python in a notebook-style kernel (variables persist; charts come back as images; `timeoutSeconds` stops a long cell and keeps the variables; `context` names a separate kernel). Each cell is one command in the audit log, and a cell that raises counts as failed |
| `read_file` / `write_file` / `list_files` | Files in the sandbox |
| `share_file` | A link that downloads (or uploads) one file with no account, until it expires |
| `open_t3_code` | Opens T3 Code (Claude Code and Codex in a browser tab) in a t3-code or coding-agent sandbox and returns a private link that is already paired. The pairing works once, within an hour. Treat the link as a secret. Approvals work as for `open_editor` |
| `open_screens` | Opens a page with every agent's screen in a t3-code sandbox and returns a private link. A person can watch the agents' browsers and take one over. Approvals work as for `open_editor` |
| `try_ways` / `check_try` / `finish_try` | Tries one task several ways: copies the project in a t3-code or coding-agent sandbox into 2 to 5 new sandboxes with an agent in each, shows what each one made (its site, its changes, its cost), then keeps one and deletes the copies |
| `open_editor` | Opens the sandbox's code editor (files, terminals, Run, a live preview) and returns a private link, so the person you work for can watch and step in. Answers `pending_approval` first when commands need approval; call again with `executionId` once approved |
| `expose_port` | Returns a preview URL for a web server in the sandbox, optionally one that stops working after `expiresIn` ("1h", "24h", "7d") or at `expiresAt` |
| `snapshot_sandbox` / `rewind_sandbox` | Saves the sandbox's files (`disk: true`: its whole disk, system packages included, to start sandboxes of any size from; `disk_snapshots_unavailable` until that is on for your organization), or puts the files back as a snapshot had them |
| `list_snapshots` / `delete_snapshot` | Lists your saved snapshots (they outlive their sandbox), or deletes one you no longer need |
| `resize_sandbox` | More or fewer vCPUs or memory, running or paused: a copy at the new size replaces it |
| `start_snapshot` | Up to 100 running copies from a snapshot saved with `memory` (memory, programs, files), also after the original is gone |
| `clone_sandbox` | Up to 10 running copies of a sandbox as it is this instant (memory, programs, files), to try several approaches from the same state |
| `pause_sandbox` / `resume_sandbox` | Freezes it (paused time isn't billed) and picks up again |
| `keep_machine` | How long a pause keeps a persistent sandbox's whole machine (memory, running programs, everything on its disk) before only its files: up to a year, or until you delete it |
| `sandbox_report` | What happened in a sandbox, from its audit log: approvals, hosts reached and blocked, files, timeline |
| `search_logs` | Searches what happened in every sandbox: words in a command or its output, one sandbox, a time, or only what failed. With `source`, Playground runs and GitHub jobs too. Secrets we recognize are hidden |
| `get_trace` | One sandbox or Playground run laid out in time: its commands, how long each took, which failed, and blocked connections. For a run, also its AI calls, tool calls, waits and cost. With traces from your agents on, also the AI and tool calls inside a command |
| `list_alerts` | Playground runs that need a look: stuck, failing again and again, or costing far more than usual |
| `mute_alert` | Mute an alert for a while or for the rest of its run, or unmute it |
| `alert_settings` | Read or change when a run raises an alert, who is emailed and what goes to Slack |
| `storage_report` | What the organization stores, item by item with size and monthly cost, plus this month's storage bill |
| `get_policy` | The organization's rules, read-only: defaults for new sandboxes, approval rules, Undo checkpoints, the outbound check |
| `github_runners_report` | GitHub Actions jobs on Sandboxes: connections, 30-day jobs, minutes, cost, GitHub-hosted price for the same jobs and the saving, and the latest jobs |
| `github_runners_job` | One runner job: status, why it failed, steps with times, size, cost; with `log` GitHub's own log split into steps |
| `github_runners_search_logs` | Finds words in the logs of finished runner jobs across every repository, with the step and the lines around each match. For connections that save their logs |
| `github_runners_rerun` | Re-runs a finished job on GitHub (needs the app's Actions: Read and write) |
| `github_runners_cache` | What a runner connection's Actions cache holds and how often it helps: size per repository, newest entries, limits, hit rates |
| `github_runners_cache_purge` | Clears one repository's runner cache (destructive) |
| `github_runners_recorded_hosts` | The hosts a runner connection recorded per repository and whether block allows each |
| `github_runners_keep_recorded_hosts` | Keeps or un-keeps recorded hosts, so block allows them on a restricted connection |
| `ai_key_usage` | What your own Claude and OpenAI keys were used for (Playground, flow drafting, sandboxes, hosted Kip): calls, tokens and estimated cost by key, use, model and day |
| `contact_support` | Asks a person at Quiet Robot for help (account, billing, something not working); we answer by email |
| `support_requests` | Your support requests, or one with its conversation, our answers included |
| `reply_to_support` | Adds to a support request; a closed one opens again |
| `destroy_sandbox` | Deletes it |
| `destroy_sandboxes` | Deletes many: up to 200 by id, or the ones not yet stopped whose metadata matches (`more: true` means call again). Never all: ids or metadata is required |
| `list_channels` | Your channels: message queues sandboxes use to pass work and results to each other |
| `send_message` / `read_messages` | Sends a message (text or JSON, up to 64 KB) to a channel, or reads its messages after a number, waiting up to 25 s for one |
| `take_message` | Takes the next message nobody has (a work queue), with an optional lease; `ackSeq` acks one |
| `list_recipes` | Agent Playground recipes: ready-made flows to start from (everyday or advanced), with their default guards and links that open each in a person's Playground |
| `list_agents` | Your flows with an agent step: what each one does, what it uses (memory, approvals, skills, helpers, apps), its last run and the memory changes waiting for a person |
| `list_agent_library` | The Library: ready-made agents to copy, some of them recipes; with `id`, one with its graph and guards |
| `list_flows` / `get_flow` | Your saved Playground flows; one as flow JSON (`{name, graph, guards, layout}`), the same document the Playground's JSON editor shows |
| `draft_flow` | Drafts a flow from plain words with the organization's saved Claude key, checked like any other; returns a sentence per step and, with `save`, the new flow's id |
| `validate_flow` | Checks flow JSON, a saved flow or a recipe without running it: the same checks as a run, your plan's sandboxes at once, and the steps your Policies will likely hold. Each problem points at its step and field |
| `check_app` | Opens an app connection (a remote MCP server for an agent step) with a saved key, the way a run would, and lists the tools an agent gets |
| `save_flow` | Saves flow JSON as a new flow or over one, or a new flow from a recipe or a Library agent (`agent`) |
| `run_flow` / `get_run` / `continue_run` / `cancel_run` | Runs a saved flow on real sandboxes (at its limits, loops, time or spend, it pauses), follows it step by step, continues it with a higher limit, or stops it |
| `get_run_file` | Reads a file a finished run kept |
| `get_run_activity` | Everything a run did, in order: steps, agent turns, commands, files, checks, holds for a person |
| `rerun_from_step` | Rerun a finished run from one of its steps: the earlier steps don't run again (their checkpoint and results carry over) |
| `run_link` / `open_run_preview` | A shareable result link for a run's files, or starts what a run built and shares its port for an hour |
| `pin_run` | Keeps a run's step outputs past your plan's run history (or unpins it) |

That's 57 tools. Every result carries `_meta["quietrobot/serverMs"]`, the time
the server spent on the call, so you can tell it apart from time your client
spends (approval prompts, the model thinking).

A command a policy rule holds doesn't block the agent: the tool answers that
it is waiting for approval, with its execution id, and `get_command` shows the
result once a person decides.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `QR_API_KEY` | | Required |
| `QR_BASE_URL` | `https://api.quietrobot.ai` | |
| `QR_MCP_TIMEOUT_SEC` | `1800` | Lifetime of sandboxes the server starts, in seconds |
| `QR_MCP_KEEP` | | `1` keeps the sandboxes it started when the client exits; by default they are destroyed |

## When it doesn't start

- **nvm, fnm, asdf or Volta:** many clients start servers without your shell's
  setup, so `npx` isn't on their PATH and the client reports "No such file or
  directory" (OS error 2). Give the full path to `npx` (run `which npx` to find
  it) as the command, and the folder it's in as `PATH` in the server's
  environment. In Codex's `~/.codex/config.toml`:

  ```toml
  [mcp_servers.quietrobot-sandboxes]
  command = "/home/you/.nvm/versions/node/v24.11.0/bin/npx"
  args = ["-y", "@quietrobot/sandboxes-mcp"]
  env = { PATH = "/home/you/.nvm/versions/node/v24.11.0/bin:/usr/bin:/bin" }
  env_vars = ["QR_API_KEY"]
  startup_timeout_sec = 60
  ```

- **Preview links fail from scripts your agent runs:** Codex and some other
  clients run shell commands in their own sandbox with no network, so a
  `curl` or Python request to a `*.quietrobot.dev` link fails on DNS before it
  reaches us. Open the link in your browser, or allow network access for that
  command.

## Clean-up

Sandboxes are saved by default: when the client closes, they are kept, so the
next session can pick up where the last one stopped. A saved sandbox pauses at
its time limit and is kept until you delete it on a paid plan (on Free, deleted after 7 days with no
use); take a snapshot to keep its files longer. Ask for `ephemeral` for a throwaway sandbox.

When the client closes the server (it ends its stdin, or sends SIGINT or
SIGTERM), the server destroys the ephemeral sandboxes it started, unless
`QR_MCP_KEEP=1`. That takes a few seconds once the client lets go;
some clients keep the server open for a while after you quit them. If the
server is killed outright (SIGKILL, a crash, a closed laptop), its sandboxes
stop at their time limit instead (`QR_MCP_TIMEOUT_SEC`, 30 minutes by
default). Sandboxes it starts are labelled `startedBy: mcp`, with the client's
name in `mcpClient`, in their metadata.

## In your own server

```ts
import { createServer } from "@quietrobot/sandboxes-mcp";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

const { server, cleanup } = createServer({ defaults: { region: "eu-frankfurt" } });
await server.connect(new StdioServerTransport()); // or any other transport
// cleanup() destroys the ephemeral sandboxes this server started
process.on("SIGINT", async () => { await cleanup(); process.exit(0); });
```

Licensed under Apache 2.0.
