# Quiet Robot Sandboxes for your agent

One install gives your coding agent Quiet Robot Sandboxes: Linux microVMs
where it can run commands and code, edit files and share web servers without
touching your machine. Your organization's policy applies to every command,
and a command a rule holds waits for a person to approve it.

Each package has two parts:

- **The MCP server** at `https://api.quietrobot.ai/mcp`. You sign in with your
  Quiet Robot account the first time (OAuth), so there is no key to copy. An
  owner or admin of the organization allows it once.
- **Four skills** that teach the agent to use it well:

| Skill | What it teaches |
| --- | --- |
| [`sandboxes`](skills/sandboxes/SKILL.md) | When to use a sandbox, the tools, network rules, and never working around an approval |
| [`test-in-sandbox`](skills/test-in-sandbox/SKILL.md) | Install, build and run a project's tests on a clean machine and report |
| [`preview-web-app`](skills/preview-web-app/SKILL.md) | Start an app, check it answers, share a private or expiring link |
| [`sandboxes-sdk`](skills/sandboxes-sdk/SKILL.md) | Write code with the TypeScript or Python SDK, or move from E2B |

No account yet? Sign up free at [quietrobot.ai/app](https://quietrobot.ai/app).

## Install

### Claude Code

```text
/plugin marketplace add Quiet-Robot/sandboxes-sdk
/plugin install quietrobot-sandboxes@quietrobot
```

Then run `/mcp`, pick `quietrobot-sandboxes` and sign in. From a shell, the
same is `claude plugin marketplace add Quiet-Robot/sandboxes-sdk` and
`claude plugin install quietrobot-sandboxes@quietrobot`.

### Cursor

[![Add to Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/en/install-mcp?name=quietrobot-sandboxes&config=eyJ1cmwiOiJodHRwczovL2FwaS5xdWlldHJvYm90LmFpL21jcCJ9)

The button adds the MCP server, and Cursor asks you to sign in. Add the
skills with `npx skills add Quiet-Robot/sandboxes-sdk` (below). This folder
is also a Cursor plugin (`.cursor-plugin/plugin.json`) for when it is listed
in Cursor's marketplace. By hand, add this to `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "quietrobot-sandboxes": { "url": "https://api.quietrobot.ai/mcp" }
  }
}
```

### Codex

```sh
codex plugin marketplace add Quiet-Robot/sandboxes-sdk
```

then run `codex`, open `/plugins`, install **Quiet Robot Sandboxes** and start
a new session. For the MCP server alone:

```sh
codex mcp add quietrobot-sandboxes --url https://api.quietrobot.ai/mcp
codex mcp login quietrobot-sandboxes
```

### VS Code (GitHub Copilot)

[![Install in VS Code](https://img.shields.io/badge/VS_Code-Install_Quiet_Robot_Sandboxes-0098FF?logo=visualstudiocode&logoColor=white)](https://vscode.dev/redirect/mcp/install?name=quietrobot-sandboxes&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Fapi.quietrobot.ai%2Fmcp%22%7D)

or from a shell: `code --add-mcp '{"name":"quietrobot-sandboxes","type":"http","url":"https://api.quietrobot.ai/mcp"}'`

### Gemini CLI

```sh
gemini extensions install https://github.com/Quiet-Robot/sandboxes-sdk
```

### Windsurf

Add to `~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "quietrobot-sandboxes": { "serverUrl": "https://api.quietrobot.ai/mcp" }
  }
}
```

### Claude (web, Desktop, mobile) and ChatGPT

- **Claude**: Settings → Connectors → Add custom connector →
  `https://api.quietrobot.ai/mcp`.
- **ChatGPT**: Settings → Apps & Connectors → Advanced → Developer mode, then
  Create, URL `https://api.quietrobot.ai/mcp`, authentication OAuth.

### Skills only, for any agent

The skills follow the open [Agent Skills](https://agentskills.io) format, so
any agent that reads `SKILL.md` files can use them. With the
[`skills`](https://github.com/vercel-labs/skills) installer:

```sh
npx skills add Quiet-Robot/sandboxes-sdk
```

or copy the folders in [`skills/`](skills/) into your agent's skills folder
(for example `~/.claude/skills/` or `.agents/skills/`). Without the MCP
server, the skills use the `qr` command line (`pipx install
quietrobot-sandboxes`) with `QR_API_KEY` set.

## With an API key instead of signing in

For scripts, CI and clients without OAuth, send a key from
[quietrobot.ai/app](https://quietrobot.ai/app) → API keys as a header:

```sh
claude mcp add --transport http quietrobot-sandboxes https://api.quietrobot.ai/mcp --header "Authorization: Bearer $QR_API_KEY"
```

```toml
# ~/.codex/config.toml
[mcp_servers.quietrobot-sandboxes]
url = "https://api.quietrobot.ai/mcp"
bearer_token_env_var = "QR_API_KEY"
```

or run the server locally with `npx -y @quietrobot/sandboxes-mcp` (see
[`mcp/`](../mcp/README.md)). It starts and stops sandboxes the same way; the
difference is that it destroys the sandboxes it started when your client
exits.

## Try it

Ask your agent:

- "Run this repo's tests in a clean sandbox and tell me what fails."
- "Start this app in a sandbox and give me a private preview link that expires in an hour."
- "Try this install script in a sandbox before I run it here."

## Layout

| File | Read by |
| --- | --- |
| `.claude-plugin/plugin.json`, `.mcp.json` | Claude Code |
| `.cursor-plugin/plugin.json`, `.mcp.json` | Cursor |
| `.codex-plugin/plugin.json`, `.mcp.json` | Codex |
| `skills/*/SKILL.md` | All three, and any Agent Skills reader |
| `../.claude-plugin/marketplace.json`, `../.cursor-plugin/marketplace.json`, `../.agents/plugins/marketplace.json` | The marketplaces that point at this folder |
| `../gemini-extension.json` | Gemini CLI |

`scripts/check-agent-packages.mjs` checks that they agree. Licensed under
Apache 2.0.
