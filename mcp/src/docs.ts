// Docs search and goal matching for agents: the two tools `search_docs` and `intent`.
//
// search_docs asks the public docs search (GET /api/docs/search on the website), so the answer is
// always the live docs. intent takes a goal in plain words and answers with the tools, docs pages
// and example calls that reach it, from the catalog below plus a docs search for anything the
// catalog doesn't cover. Nothing here needs an API key or a sandbox.

export const DOCS_SITE = "https://www.quietrobot.ai";

export type DocsHit = { title: string; product: string; heading: string; url: string; markdown: string; snippet: string };
export type DocsAnswer = { query: string; count: number; results: DocsHit[]; didYouMean?: string };

export const DOCS_PRODUCTS = ["sandboxes", "runners", "playground", "kip", "sithu", "insights"] as const;

/** Searches the docs. Throws a plain Error when the site can't be reached. */
export async function searchDocs(query: string, opts: { product?: string; limit?: number; site?: string; fetch?: typeof fetch } = {}): Promise<DocsAnswer> {
  const u = new URL("/api/docs/search", opts.site ?? DOCS_SITE);
  u.searchParams.set("q", query);
  if (opts.product && opts.product !== "all") u.searchParams.set("product", opts.product);
  if (opts.limit) u.searchParams.set("limit", String(opts.limit));
  const r = await (opts.fetch ?? fetch)(u, { headers: { accept: "application/json", "user-agent": "quietrobot-mcp" }, signal: AbortSignal.timeout(10_000) });
  if (!r.ok) throw new Error(`docs search answered ${r.status}; the docs index is at ${DOCS_SITE}/docs/llms.txt`);
  return (await r.json()) as DocsAnswer;
}

export type Intent = {
  id: string;
  title: string;
  /** Words and phrases someone with this goal might use. */
  words: string[];
  /** MCP tool names, in the order to use them. */
  tools: string[];
  /** One line each: what to do. */
  steps: string[];
  /** An example call of the first tool. */
  example?: { tool: string; arguments: Record<string, unknown> };
  /** The same from the command line. */
  cli?: string;
  docs: string[];
};

const D = (p: string) => `${DOCS_SITE}/docs/${p}.md`;

export const INTENTS: Intent[] = [
  {
    id: "run-code",
    title: "Run code or a command in a safe computer",
    words: ["run code", "execute", "python", "script", "shell", "command", "try", "test code", "isolated", "safe computer", "install package", "pip", "npm", "untrusted", "javascript", "node", "notebook", "background", "long job", "stream output"],
    tools: ["run_code", "run_command", "get_command", "read_file", "write_file", "share_file"],
    steps: ["run_code for Python (variables persist between calls); run_command for shell. Both start a sandbox if there is none.", "write_file and read_file move files in and out; share_file gives a person a download link.", "For a long job, run_command with background: true returns an executionId at once; get_command reads its output as it grows.", "A command a policy rule holds comes back pending_approval: check it with get_command, never retry it."],
    example: { tool: "run_command", arguments: { command: "python3 --version" } },
    cli: "qr run -- python3 --version",
    docs: [D("sandboxes/quickstart"), D("sandboxes/commands-and-files")],
  },
  {
    id: "repo-tests",
    title: "Clone a repository, run its tests, show its app",
    words: ["clone", "git", "repo", "repository", "my project", "run tests", "run its tests", "test suite", "install dependencies", "pull request", "codebase"],
    tools: ["create_sandbox", "run_command", "get_command", "expose_port", "snapshot_sandbox"],
    steps: [
      "create_sandbox with template coding-agent (git, the GitHub CLI and an editor). Keep its id: every later call takes it as sandboxId.",
      "run_command: git clone https://github.com/OWNER/REPO app. For a private repository, store a GitHub token as a secret and name it in create_sandbox's secrets, never in the command.",
      "run_command with cwd app: install, then test (npm ci && npm test, or pip install -r requirements.txt && pytest). Set timeoutSeconds for a slow one: the default is 60.",
      "To show the app: run_command with background: true, the server bound to 0.0.0.0, then expose_port with its port. Give the person shareUrl.",
      "snapshot_sandbox after the install, so the next sandbox starts with it done.",
    ],
    example: { tool: "run_command", arguments: { sandboxId: "sbx_...", command: "git clone https://github.com/OWNER/REPO app && cd app && npm ci && npm test", timeoutSeconds: 600 } },
    cli: "qr run --template coding-agent -- 'git clone https://github.com/OWNER/REPO app && cd app && npm ci && npm test'",
    docs: [D("sandboxes/commands-and-files"), D("sandboxes/templates"), D("sandboxes/secrets"), D("sandboxes/snapshots")],
  },
  {
    id: "create-sandbox",
    title: "Start a sandbox (choose size, template, network)",
    words: ["create sandbox", "start sandbox", "new sandbox", "launch", "spin up", "size", "cpu", "memory", "template", "region", "disk", "gpu", "browser", "desktop"],
    tools: ["list_templates", "create_sandbox"],
    steps: ["list_templates shows the ready-made ones (code-interpreter, browser, desktop, docker, ubuntu, ...).", "create_sandbox takes template, cpus, memoryMb, diskGb, region, egress rules, secrets and timeoutSec."],
    example: { tool: "create_sandbox", arguments: { template: "code-interpreter" } },
    cli: "qr create --template code-interpreter",
    docs: [D("sandboxes/sizes-and-regions"), D("sandboxes/templates"), D("sandboxes/lifecycle")],
  },
  {
    id: "docker",
    title: "Run Docker or Docker Compose in a sandbox",
    words: ["docker", "docker compose", "compose", "container", "containers", "docker image", "postgres"],
    tools: ["create_sandbox", "write_file", "run_command", "expose_port"],
    steps: ["create_sandbox with template docker: Docker Engine and Compose are already running. diskGb 16 gives room for images.", "Put the project in with write_file or git clone, then run_command: docker compose up -d --build.", "docker compose ps and docker compose logs show how it went; expose_port shares a published port."],
    example: { tool: "create_sandbox", arguments: { template: "docker", diskGb: 16 } },
    cli: "qr create --template docker --disk-gb 16",
    docs: [D("sandboxes/examples/docker-compose-postgres"), D("sandboxes/templates")],
  },
  {
    id: "custom-template",
    title: "Start sandboxes from your own image",
    words: ["custom image", "custom template", "dockerfile", "own image", "own template", "preinstalled", "build a template", "base image", "private image", "private registry", "registry login"],
    tools: ["build_template", "check_template", "snapshot_sandbox", "create_sandbox"],
    steps: ["Quickest: install what you need in a sandbox, snapshot_sandbox, then create_sandbox with that snapshotId. That keeps the home folder; with disk true it keeps the whole disk, system packages included, once disk snapshots are on for your organization.", "From a Dockerfile: build_template takes its text, check_template says when it is ready, then create_sandbox takes its name as template.", "A private image: a person saves the registry's login once, on the dashboard (Templates, Registry logins) or with qr registries add ADDRESS --username NAME. Then build_template can name the image.", "When the Dockerfile copies files from a folder: qr template-build NAME Dockerfile --files FOLDER on the command line."],
    example: { tool: "create_sandbox", arguments: { snapshotId: "snp_..." } },
    docs: [D("sandboxes/templates"), D("sandboxes/snapshots")],
  },
  {
    id: "switch",
    title: "Move from E2B",
    words: ["e2b", "switch from", "migrate", "migration", "move from"],
    tools: ["create_sandbox", "run_code", "run_command"],
    steps: ["The switching guide has the import to change, what behaves differently, and both SDKs side by side."],
    docs: [D("sandboxes/switch-from-e2b"), D("sandboxes/integrations")],
  },
  {
    id: "pause-save",
    title: "Pause, resume, save or end a sandbox",
    words: ["pause", "resume", "stop paying", "idle", "keep files", "save", "delete", "destroy", "timeout", "auto pause", "cost while idle"],
    tools: ["pause_sandbox", "resume_sandbox", "destroy_sandbox", "list_sandboxes"],
    steps: ["Paused time isn't billed for CPU or memory; resume picks up where it stopped.", "create_sandbox's autoPauseSec pauses it by itself when idle.", "destroy_sandbox deletes it."],
    example: { tool: "pause_sandbox", arguments: { sandboxId: "sbx_..." } },
    cli: "qr pause sbx_...",
    docs: [D("sandboxes/pause-and-resume"), D("sandboxes/lifecycle")],
  },
  {
    id: "ephemeral-persistent",
    title: "Ephemeral or persistent: choose, and switch a running sandbox",
    words: ["ephemeral", "persistent", "persist", "release", "throwaway", "keep files", "durable", "saved", "burst", "long lived", "switch", "mode"],
    tools: ["create_sandbox", "persist_sandbox", "release_sandbox", "keep_machine", "check_sandbox"],
    steps: ["create_sandbox's mode is ephemeral (deleted when it stops, nothing stored) or persistent (files kept through pauses, the time limit and a lost host).", "persist_sandbox switches a running ephemeral sandbox to persistent in place: same id, no restart. release_sandbox goes the other way and needs confirm: true because it deletes the stored copy.", "A paused persistent sandbox keeps its whole machine (memory, running programs, everything on its disk) for a day on a paid plan, an hour on Free, then its home folder. keep_machine, or create_sandbox's keepMachineSec, changes how long on a paid plan: up to a year, or 0 until it is deleted."],
    example: { tool: "persist_sandbox", arguments: { sandboxId: "sbx_...", name: "my-agent" } },
    cli: "qr persist sbx_... --name my-agent",
    docs: [D("sandboxes/ephemeral-and-persistent"), D("sandboxes/lifecycle")],
  },
  {
    id: "snapshot-rewind",
    title: "Undo, checkpoint, or copy a sandbox's files",
    words: ["snapshot", "checkpoint", "undo", "rewind", "restore", "roll back", "backup", "copy sandbox", "clone", "fork", "volume", "persist files"],
    tools: ["snapshot_sandbox", "rewind_sandbox", "list_snapshots", "create_volume", "list_volumes"],
    steps: ["snapshot_sandbox saves files; rewind_sandbox puts them back; a snapshot outlives its sandbox and can start a new one (create_sandbox snapshotId).", "snapshot_sandbox with disk true saves the whole disk, system packages and /opt included, to start sandboxes of any size from. It answers disk_snapshots_unavailable until that is on for your organization.", "create_volume keeps a folder between sandboxes."],
    example: { tool: "snapshot_sandbox", arguments: { sandboxId: "sbx_..." } },
    cli: "qr fork sbx_...",
    docs: [D("sandboxes/snapshots"), D("sandboxes/pause-and-resume")],
  },
  {
    id: "web-preview",
    title: "Show a web app running in a sandbox",
    words: ["preview", "web server", "dev server", "expose port", "share link", "url", "public link", "localhost", "show the app", "demo link"],
    tools: ["run_command", "expose_port", "open_editor", "open_t3_code", "open_screens"],
    steps: ["Start the server with run_command and background: true, bound to 0.0.0.0.", "expose_port gives it an address, private or public, with an optional expiry such as 1h.", "open_editor opens the code editor. In a t3-code or coding-agent sandbox, open_t3_code opens Claude Code and Codex in one tab. In a t3-code sandbox, open_screens shows every agent's screen."],
    example: { tool: "expose_port", arguments: { sandboxId: "sbx_...", port: 3000, expiresIn: "1h" } },
    cli: "qr expose sbx_... 3000 --expires 1h",
    docs: [D("sandboxes/commands-and-files"), D("sandboxes/code-editor")],
  },
  {
    id: "several-ways",
    title: "Try a project several ways and keep the best",
    words: ["several ways", "variations", "alternatives", "options", "compare", "best of", "different designs", "side by side", "parallel agents", "try it", "a/b"],
    tools: ["try_ways", "check_try", "finish_try"],
    steps: ["try_ways copies the project into a new sandbox for each way and starts an agent in each. It needs a coding-agent sandbox and a model key saved in Secrets.", "check_try says how each is doing, with a link to its running site and what it changed.", "finish_try with action keep brings the chosen way into the project, after a snapshot, and deletes the copies."],
    example: { tool: "try_ways", arguments: { sandboxId: "sbx_...", task: "Redesign the home page", ways: [{ direction: "Bold and dark" }, { direction: "Light and quiet" }] } },
    cli: 'qr try start sbx_... "Redesign the home page" --way "Bold and dark" --way "Light and quiet"',
    docs: [D("sandboxes/several-ways")],
  },
  {
    id: "network",
    title: "Control what a sandbox can reach on the internet",
    words: ["network", "internet", "firewall", "allowlist", "block domain", "outbound", "egress", "lock down", "offline", "restrict"],
    tools: ["create_sandbox", "check_sandbox"],
    steps: ["create_sandbox's egress (deny, allowlist or open) and allow list set it, with domain, IP and CIDR rules; rules can change while it runs and a sandbox can be locked.", "allow is the whole list, in place of the default one: name every site the work needs. A command stopped by the rules answers with network: the site that was blocked and how to allow it.", "Organization defaults are on the Rules page in the dashboard."],
    example: { tool: "create_sandbox", arguments: { egress: "allowlist", allow: ["api.github.com", "pypi.org"] } },
    cli: "qr create --allow api.github.com",
    docs: [D("sandboxes/network")],
  },
  {
    id: "approvals",
    title: "Make risky commands wait for a person",
    words: ["approval", "approve", "human in the loop", "permission", "risky command", "rule", "policy", "deny", "audit", "what did the agent do", "audit log"],
    tools: ["test_action_rules", "get_command", "sandbox_report"],
    steps: ["Approval rules hold a command until a person approves it by email or in the dashboard; run_command answers pending_approval with an executionId.", "get_command reads the result later. sandbox_report is a plain summary of what an agent did; the audit log has every command."],
    example: { tool: "sandbox_report", arguments: { sandboxId: "sbx_..." } },
    docs: [D("sandboxes/approvals"), D("sandboxes/audit")],
  },
  {
    id: "secrets-keys",
    title: "Let an agent use an API key without holding it",
    words: ["secret", "api key", "credential", "token", "password", "login", "key budget", "spend limit", "never see the key", "gateway"],
    tools: ["create_sandbox", "list_browser_logins", "fill_login", "ai_key_usage"],
    steps: ["Keys stay outside the sandbox: create_sandbox's secrets let it call a service while the key is added on the way out, with its own budget.", "Saved logins are typed into a page by fill_login without the agent seeing them.", "ai_key_usage shows what a Claude or OpenAI key paid for."],
    docs: [D("sandboxes/secrets"), D("sandboxes/saved-logins"), D("sandboxes/connect-claude")],
  },
  {
    id: "browser",
    title: "Use a real browser (logins, scraping, forms)",
    words: ["browser", "website", "scrape", "login to", "captcha", "click", "web automation", "playwright", "chrome", "agent browser"],
    tools: ["list_browser_logins", "list_browser_proxies", "create_sandbox", "fill_login", "ask_for_help", "check_help"],
    steps: ["Start create_sandbox with template browser-agent (or browser); pick a saved login and proxy.", "When the page asks for a person (a CAPTCHA), call ask_for_help and then check_help; never get around it."],
    example: { tool: "create_sandbox", arguments: { template: "browser-agent" } },
    docs: [D("sandboxes/templates"), D("sandboxes/saved-logins")],
  },
  {
    id: "github-runners",
    title: "Run GitHub Actions jobs on Quiet Robot",
    words: ["github actions", "ci", "runner", "runs-on", "continuous integration", "ci cost", "ci failed", "ci job", "rerun job", "on every push", "kvm", "android emulator"],
    tools: ["github_runners_setup", "github_runners_report", "github_runners_job", "github_runners_search_logs", "github_runners_rerun", "github_runners_cache", "github_runners_cache_purge", "github_runners_recorded_hosts", "github_runners_keep_recorded_hosts"],
    steps: ["github_runners_setup says the next step (install the app, repositories, credit, workflow change) and gives agent instructions.", "The workflow change is one line: runs-on: quietrobot (or quietrobot-ultra, the fastest: 4 vCPU, 16 GB, a 64 GB disk, $0.010 a minute). When no Ultra machine is free, that job runs on Performance with a 16 GB disk, or 32 GB with the label quietrobot-ultra-disk32gb.", "A job that needs /dev/kvm (the Android emulator, QEMU or another virtual machine) uses quietrobot-kvm, or -2cpu, -4cpu or -8cpu, at the price of Performance; it waits when no such machine is free. The Android emulator needs actions/setup-java and android-actions/setup-android first. sudo can make TAP devices, bridges and NAT rules there; libvirt doesn't work. A virtual machine's own connections need open internet: egress mode open, baseline off (for the pool and in the repository's .github/quietrobot.yml) and no domain on the organization's always-block list.", "github_runners_report shows cost and savings; github_runners_job shows why one job failed; github_runners_search_logs finds an error across all of them."],
    example: { tool: "github_runners_setup", arguments: {} },
    cli: "qr runners setup",
    docs: [D("sandboxes/github-runners"), D("sandboxes/move-github-actions")],
  },
  {
    id: "playground-build",
    title: "Build an agent or workflow in the Agent Playground",
    words: ["flow", "workflow", "agent flow", "playground", "build an agent", "automation", "pipeline of steps", "loop until", "team of agents", "describe", "schedule", "trigger"],
    tools: ["list_recipes", "draft_flow", "validate_flow", "save_flow", "get_flow", "list_flows", "list_agent_library"],
    steps: ["list_recipes shows starter flows; draft_flow turns a plain description into a flow.", "validate_flow checks a flow without saving; save_flow stores it; get_flow reads it.", "Then run_flow."],
    example: { tool: "draft_flow", arguments: { description: "Every morning, summarize the open pull requests and email me" } },
    cli: "qr flows draft \"...\"",
    docs: [D("playground/quickstart"), D("playground/blocks"), D("playground/describe"), D("playground/mcp")],
  },
  {
    id: "playground-run",
    title: "Run a flow and follow, fix or replay it",
    words: ["run flow", "run a flow", "start a run", "run status", "run failed", "rerun", "replay", "run paused", "continue run", "cancel run", "results", "output", "run link"],
    tools: ["run_flow", "get_run", "get_run_activity", "get_run_file", "rerun_from_step", "continue_run", "cancel_run", "pin_run", "run_link", "open_run_preview"],
    steps: ["run_flow starts it; get_run shows steps and results; get_run_activity is the live log.", "rerun_from_step restarts at a step after a fix; run_link makes a shareable result link; pin_run keeps a run in full.", "A run at a limit is paused: continue_run lets it go on with a higher limit, once the person agrees."],
    example: { tool: "run_flow", arguments: { flowId: "flw_..." } },
    docs: [D("playground/runs"), D("playground/results")],
  },
  {
    id: "channels",
    title: "Pass work between sandboxes",
    words: ["channel", "message", "queue", "worker", "pool of workers", "hand out work", "communicate", "between sandboxes", "multi agent", "swarm", "parallel"],
    tools: ["send_message", "read_messages", "take_message", "list_channels", "create_sandbox"],
    steps: ["create_sandbox's channels names the ones a sandbox may use from inside.", "send_message puts work on a channel; take_message hands one job to one worker (finish it with ackSeq); read_messages reads in order."],
    example: { tool: "send_message", arguments: { channel: "jobs", body: { task: "..." } } },
    docs: [D("sandboxes/channels"), D("playground/tutorials/many-sandboxes")],
  },
  {
    id: "cost-usage",
    title: "See what you are spending or storing",
    words: ["cost", "bill", "billing", "spend", "price", "usage", "storage", "how much", "invoice", "plan", "limit", "free tier", "credits"],
    tools: ["storage_report", "github_runners_report", "ai_key_usage", "list_sandboxes"],
    steps: ["storage_report lists everything stored with its monthly cost.", "Plans, rates and limits are in the docs; billing and the spend limit are in the dashboard."],
    example: { tool: "storage_report", arguments: {} },
    docs: [D("sandboxes/plans-and-limits")],
  },
  {
    id: "debug-health",
    title: "Check a sandbox or an app is healthy",
    words: ["health", "debug", "not working", "broken", "stuck", "slow", "disk full", "out of memory", "check", "diagnose", "error"],
    tools: ["check_sandbox", "check_app", "get_command", "sandbox_report", "list_sandboxes"],
    steps: ["check_sandbox reports its clock, writable files, disk and memory left.", "check_app checks a published app. get_command and sandbox_report show what ran."],
    example: { tool: "check_sandbox", arguments: { sandboxId: "sbx_..." } },
    docs: [D("sandboxes/errors")],
  },
  {
    id: "logs",
    title: "Find why something failed in the logs",
    words: ["logs", "log", "search logs", "why did it fail", "failed", "trace", "timeline", "exit code", "what happened", "debug", "output", "opentelemetry"],
    tools: ["search_logs", "get_trace", "get_command", "list_alerts", "mute_alert", "alert_settings"],
    steps: ["search_logs with failed: true lists what went wrong, with the end of each command's output. source: all adds Playground runs and GitHub jobs.", "get_trace lays out the sandbox or run it happened in, in time order. get_command has a command's whole output.", "list_alerts has the Playground runs that are stuck, keep failing or cost far more than usual."],
    example: { tool: "search_logs", arguments: { failed: true } },
    cli: "qr search-logs --failed",
    docs: [D("sandboxes/logs")],
  },
  {
    id: "get-help",
    title: "Ask a person at Quiet Robot",
    words: ["support", "help", "contact", "human", "bug report", "billing problem", "talk to someone", "issue with account"],
    tools: ["contact_support", "support_requests", "reply_to_support"],
    steps: ["contact_support sends the question (no secrets in it); the answer comes by email, and support_requests and reply_to_support follow it up."],
    example: { tool: "contact_support", arguments: { subject: "...", message: "..." } },
    docs: [D("sandboxes/mcp")],
  },
  {
    id: "resize",
    title: "Give a sandbox more or less CPU and memory",
    words: ["resize", "more memory", "more cpu", "bigger", "smaller", "out of memory", "scale up", "faster"],
    tools: ["resize_sandbox"],
    steps: ["resize_sandbox changes vCPUs and memory and keeps the files and the shared ports' addresses. Start servers again after it."],
    example: { tool: "resize_sandbox", arguments: { sandboxId: "sbx_...", cpus: 4, memoryMb: 8192 } },
    cli: "qr resize sbx_... --cpus 4",
    docs: [D("sandboxes/sizes-and-regions")],
  },
];

const norm = (s: string) => s.normalize("NFD").replace(/\p{M}+/gu, "").toLowerCase();
const words = (s: string) => norm(s).match(/[\p{L}\p{N}]+/gu) ?? [];
const stem = (w: string) => (w.length > 4 ? w.replace(/(ing|ed|es|s)$/, "") : w);

/** The catalog entries that fit a goal, best first (at most `limit`); none when nothing fits. */
export function matchIntents(goal: string, limit = 3): Intent[] {
  const g = norm(goal);
  const gw = new Set(words(goal).map(stem));
  const scored = INTENTS.map((it) => {
    let score = 0;
    // A word that is only part of a phrase counts once, however many phrases have it ("run" is in most of them).
    const parts = new Set<string>();
    for (const phrase of [...it.words, it.title]) {
      const p = norm(phrase);
      if (p.includes(" ") ? g.includes(p) : false) score += 4;
      const pw = words(phrase).map(stem);
      const hits = pw.filter((w) => gw.has(w));
      if (pw.length === 1) score += hits.length * 2;
      else if (hits.length === pw.length) score += 3;
      else for (const w of hits) if (w.length > 2) parts.add(w);
    }
    return { it, score: score + parts.size * 0.5 };
  })
    .filter((x) => x.score >= 2)
    .sort((a, b) => b.score - a.score);
  return scored.slice(0, limit).map((x) => x.it);
}
