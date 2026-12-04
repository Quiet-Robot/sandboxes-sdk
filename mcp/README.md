# @quietrobot/sandboxes-mcp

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
| `create_sandbox` | Starts a sandbox (template, including your own, region, size, network rules, secrets, or from a snapshot) |
| `list_sandboxes` | Lists your sandboxes |
| `list_templates` | Lists the templates a sandbox can start from: ours (code-interpreter, browser, desktop, coding-agent, fullstack-js, go, rust, postgres) and your own |
| `run_command` | Runs a shell command and returns exit code and output; `background: true` starts a server or long job |
| `get_command` / `stop_command` | Reads a background command's new output, or stops it |
| `run_code` | Runs Python in a notebook-style kernel (variables persist; charts come back as images) |
| `read_file` / `write_file` / `list_files` | Files in the sandbox |
| `expose_port` | Returns a preview URL for a web server in the sandbox, optionally one that stops working after `expiresIn` ("1h", "24h", "7d") or at `expiresAt` |
| `snapshot_sandbox` / `rewind_sandbox` | Saves the sandbox, or puts its files back as a snapshot had them |
| `resize_sandbox` | More or fewer vCPUs or memory, running or paused: a copy at the new size replaces it |
| `pause_sandbox` / `resume_sandbox` | Freezes it (paused time isn't billed) and picks up again |
| `sandbox_report` | What happened in a sandbox, from its audit log: approvals, hosts reached and blocked, files, timeline |
| `destroy_sandbox` | Deletes it |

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

## In your own server

```ts
import { createServer } from "@quietrobot/sandboxes-mcp";
const server = createServer({ defaults: { region: "eu-frankfurt" } });
// connect it to any transport from @modelcontextprotocol/sdk
```

Licensed under Apache 2.0.
