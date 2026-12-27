# Quiet Robot Sandboxes SDKs

[![mcptry](https://mcptry.com/badge/ai.quietrobot/sandboxes)](https://mcptry.com/servers/ai.quietrobot/sandboxes)

Official clients and tools for [Quiet Robot Sandboxes](https://quietrobot.ai/sandboxes):
governed sandboxes for AI agents. Each sandbox is its own microVM that
starts in about half a second. Your policy decides what a sandbox may run and
reach, and commands your rules hold wait for a person to approve them.

**New here? [QUICKSTART.md](QUICKSTART.md) gets you to a running sandbox in 5 minutes.**

**Using a coding agent?** Give it sandboxes in one step: `/plugin marketplace add Quiet-Robot/sandboxes-sdk`
in Claude Code, `codex plugin marketplace add Quiet-Robot/sandboxes-sdk` in Codex, or
[Add to Cursor](https://cursor.com/en/install-mcp?name=quietrobot-sandboxes&config=eyJ1cmwiOiJodHRwczovL2FwaS5xdWlldHJvYm90LmFpL21jcCJ9).
Every other tool is in [plugin/](plugin/README.md).

| | Install | Docs |
| --- | --- | --- |
| TypeScript / JavaScript SDK | `npm install @quietrobot/sandboxes` | [typescript/](typescript/README.md) |
| Python SDK | `pip install quietrobot-sandboxes` | [python/](python/README.md) |
| `qr` command line | `curl -fsSL https://quietrobot.ai/install.sh \| sh` (Linux, macOS), `irm https://quietrobot.ai/install.ps1 \| iex` (Windows), `npm install -g @quietrobot/cli`, or `pipx install quietrobot-sandboxes` | [python/](python/README.md#command-line) |
| Plugin and skills for Claude Code, Cursor, Codex, VS Code, Gemini CLI and more (hosted MCP server, sign in once) | `/plugin marketplace add Quiet-Robot/sandboxes-sdk` | [plugin/](plugin/README.md) |
| MCP server (Claude Code, Cursor, Claude Desktop, any MCP client) | `https://api.quietrobot.ai/mcp`, or locally `npx -y @quietrobot/sandboxes-mcp` | [mcp/](mcp/README.md) |
| Agent framework tools (Vercel AI SDK, OpenAI Agents SDK, LangChain, Mastra, ComputeSDK) | `npm install @quietrobot/sandboxes-ai` | [ai/](ai/README.md) |
| LangGraph: a sandbox per node, approvals as graph interrupts, rewind on retry | `pip install langgraph-quietrobot` | [langgraph/](langgraph/README.md) |
| Claude Managed Agents: the agent's tools run in a sandbox per session, each task a live Playground run | `pip install managed-agents-quietrobot` | [managed-agents/](managed-agents/README.md) |
| n8n: run code, commands, browser tasks and Playground flows from workflows; a trigger on Quiet Robot events | Community node `n8n-nodes-quietrobot` | [n8n/](n8n/README.md) |
| Browsers for the e2e testing framework | build from `e2e/` in this repository | [e2e/](e2e/README.md) |
| GitHub Action | `uses: Quiet-Robot/sandboxes-sdk/action@v0` | [action/](action/README.md) |
| GitHub Actions runners | `runs-on: quietrobot` | [runners/](runners/README.md) |
| Starter templates: coding agent, browser agent, data notebook | copy a folder | [templates/](templates/) |

You need an API key: sign in at [quietrobot.ai/app](https://quietrobot.ai/app),
open **API keys**, then

```sh
export QR_API_KEY=qr_live_...
```

Everything here reads `QR_API_KEY`, and `QR_BASE_URL` if you need to point it
somewhere other than `https://api.quietrobot.ai`. The address must be `https://`
(plain `http://` is accepted for `localhost`; set `QR_ALLOW_INSECURE_HTTP=1` to
use it on a network you trust). The full API is described at
`https://api.quietrobot.ai/api/v1/openapi.json`.

## What the SDKs do

- **Commands**: run and wait, stream output as it arrives, run in the
  background and read the output later, write to stdin, kill.
- **Terminals**: an interactive shell on a pseudo-terminal (`qr shell sbx_123`).
- **SSH**: `qr ssh sbx_123`, or `ssh`, `scp`, `rsync`, port forwarding and
  your editor with `ssh.create` (needs a card on file).
- **Code**: a notebook-style Python kernel; variables persist between calls,
  and charts come back as PNG.
- **Files**: read, write, list, remove; `qr cp` copies whole folders. A signed link downloads or uploads one file with no key (`files.link`, `qr file-link`; needs a card on file).
- **Preview URLs**: expose a port and get `https://<port>-<id>.quietrobot.dev`,
  private (a token or a share link) or public.
- **State**: pause and resume (memory and running processes kept, paused time
  not billed), snapshots, fork into copies, rewind to a snapshot.
- **Governance**: per-sandbox network rules, secrets that never enter the
  sandbox (with call rules and budgets per key), approvals, and an audit log of every command.
- **Volumes, metrics and webhooks** (signed, with `verifyWebhook()` /
  `verify_webhook()` to check them).

## Coming from E2B

Change one import. The E2B-style API is a layer over the same client, so the
policy, approvals and audit log apply to it too.

```ts
// import { Sandbox } from "e2b";
import { Sandbox } from "@quietrobot/sandboxes/e2b";

const sbx = await Sandbox.create();
const r = await sbx.commands.run("echo hi");
const cell = await sbx.runCode("1 + 1");
await sbx.files.write("notes.txt", "hello");
console.log(`https://${sbx.getHost(3000)}`);
await sbx.kill();
```

```python
# from e2b import Sandbox
from quietrobot_sandboxes.e2b import Sandbox

with Sandbox() as sbx:
    print(sbx.commands.run("echo hi").stdout)
    print(sbx.run_code("1 + 1").text)
```

Set `QR_API_KEY` instead of `E2B_API_KEY`. The other imports to change:

| E2B package | Ours |
| --- | --- |
| `@e2b/code-interpreter` | `@quietrobot/sandboxes/e2b-code-interpreter` |
| `@e2b/desktop` | `@quietrobot/sandboxes/e2b-desktop` |
| `e2b_code_interpreter` | `quietrobot_sandboxes.e2b_code_interpreter` |
| `e2b_desktop` | `quietrobot_sandboxes.e2b_desktop` |

They differ in what a sandbox starts from when you name no template: `base`, `code-interpreter` (NumPy, pandas and
Matplotlib) or `desktop`. Python's `AsyncSandbox` is in the first two.

Covered: sandboxes (create, connect, list, pause, snapshots, metrics, network and time limits), `commands`, `pty`,
`files` with `watchDir`, `getHost`, `runCode` in Python, JavaScript, TypeScript and bash, and E2B's error classes.
`Template` builds your own templates from the same chain of calls, copied files and start command included.
A template name we don't have is a `TemplateNotFoundError` (`TemplateNotFoundException` in Python), not `base`.

Also `createCodeContext`, `fork` (up to 10 copies at a time) and `sandbox.git`, which gives git a password without
putting it in the command, so your audit log doesn't have it. `downloadUrl` and `uploadUrl` make signed links to a
file, for a day unless you say how long.

Not covered: template tags, templates that start from one of your own or from a private registry, dev containers,
a Dockerfile whose last `WORKDIR` or `USER` has a variable that only its base image sets, the MCP gateway and volumes by E2B's names. `sbx.raw` is the native sandbox behind an
E2B-shaped one, for those and for everything else we have. The full guide:
[Switch from E2B](https://quietrobot.ai/docs/sandboxes/switch-from-e2b).

## Repository layout

| Path | What |
| --- | --- |
| `typescript/` | The `@quietrobot/sandboxes` package (and its `/e2b` entry) |
| `install/` | `install.sh` and `install.ps1`, the one-command installers quietrobot.ai serves |
| `cli-npm/` | `@quietrobot/cli`: `qr` from npm (fetches the release binary on first run) |
| `python/` | The `quietrobot-sandboxes` package, its `e2b` and `integrations` modules, and the `qr` command line |
| `mcp/` | The `@quietrobot/sandboxes-mcp` server |
| `plugin/` | The plugin for Claude Code, Cursor and Codex: the hosted MCP server and four agent skills |
| `.claude-plugin/`, `.cursor-plugin/`, `.agents/plugins/`, `gemini-extension.json` | Marketplace and extension files that point at `plugin/`, so the repository installs in one step |
| `ai/` | The `@quietrobot/sandboxes-ai` framework tools |
| `e2e/` | The `@quietrobot/e2e` browser provider for e2e, and the `e2e` template it boots |
| `action/` | The GitHub Action |
| `runners/` | Run GitHub Actions jobs on Sandboxes: setup guide and an example workflow |
| `templates/` | Starter projects |
| `tests/` | Live tests against the real service (they need a key and create sandboxes) |
| `scripts/` | Version, default address, kernel and release checks |
| `.github/workflows/` | `check.yml` (every pull request) and `release.yml` (tags) |

## Contributing

Bug reports and pull requests are welcome. Before opening a pull request, run
the same checks as `.github/workflows/check.yml`:

```sh
scripts/check-sdk-release.sh
scripts/sync-kernel.sh --check
node scripts/check-agent-packages.mjs
npm install && npm run build      # the TypeScript SDK, the MCP server and the adapters
python -m build python --outdir dist-py && python -m twine check --strict dist-py/*
```

## License

Apache 2.0. See [LICENSE](LICENSE).
