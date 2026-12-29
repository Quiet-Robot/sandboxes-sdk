// MCP tools for sandbox creation, batch management, inspection, commands, Python execution, files, ports, and snapshots.

import { type CodeRun, type Execution, type ExecutionPreview, type ListOptions, type Sandbox, type Sandboxes } from "@quietrobot/sandboxes";
import { z } from "zod";
import { type McpToolContext, clip, execView, json, sandboxView, text } from "./shared.js";

// What create_sandbox and create_sandboxes take, and the create options they make.
const createShape = {
  name: z.string().optional(),
  idempotencyKey: z
    .string()
    .max(255)
    .optional()
    .describe("A key you make up (a UUID is good) to make a retry safe: if the first call worked, the same key returns that answer instead of starting a second sandbox. Kept 24 hours. Use it when a call timed out and you are trying again"),
  template: z.string().optional().describe("base (default), or one of ours: minimal, code-interpreter, browser, desktop, coding-agent, t3-code, postgres, github-runner (Ubuntu 26.04), github-runner-full, browser-agent, docker (Docker Engine and Compose, already running), ubuntu (Ubuntu 24.04; the rest are Debian). coding-agent has Claude Code, Codex, T3 Code, git, GitHub CLI and a code editor; t3-code is coding-agent plus a browser screen for each agent. Or one of your own by name or id (see list_templates). go, mcp-toolbox, reverse-engineering, fullstack-js, rust, agent-frameworks and documents are archived: asking for one returns an error that names what to use instead"),
  cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional().describe("vCPUs; the plan sets the maximum"),
  memoryMb: z.number().int().optional().describe("Memory in MB, a multiple of 256 from 1024 (default 2048; less is raised to 1024)"),
  diskGb: z.union([z.literal(8), z.literal(16), z.literal(32)]).optional().describe("Disk in GB: 8 (default), 16 or 32. Ask for 16 or more for CI jobs, Docker images or big datasets (a CI runner has 14 GB free). Bigger disks can start a few seconds slower. Standard and performance only"),
  cpuClass: z.enum(["eco", "standard", "performance"]).optional().describe("eco (default; shared vCPUs, lowest price; \"standard\" is the old name for it) or performance (faster vCPUs); the plan decides which you can use"),
  timeoutSec: z
    .number()
    .int()
    .refine((n) => n === 0 || n >= 10, "0, or at least 10")
    .optional()
    .describe("Session length in seconds (default 1800). 0 is no time limit: it runs until destroyed or paused (plans with a card; Free allows up to an hour)"),
  region: z.string().optional().describe("Where it runs: na-east (the default: Quebec or Virginia, whichever has room), us-virginia, eu-frankfurt or us-sanjose (available on request). A single place you name is always where it runs"),
  egress: z.enum(["deny", "allowlist", "open"]).optional().describe("Network mode. Left out: your organization's default network from the Policies page"),
  fixedAddress: z.boolean().optional().describe("true: its connections leave from the organization's fixed outbound address, for a database or API that lets in only known addresses. Left out: the organization's default"),
  allow: z.array(z.string()).optional().describe("Domains, IPs or CIDR ranges to allow (allowlist mode). This is the whole list, in place of the default one, so name every site the work needs: package registries, github.com and, for Docker, registry-1.docker.io, auth.docker.io, production.cloudflare.docker.com, production.cloudfront.docker.com, docker-images-prod.6aa30f8b08e16409b46e0173d6de2f56.r2.cloudflarestorage.com and docker-images-prod.s3.dualstack.us-east-1.amazonaws.com. Leave it out to get the default sites"),
  snapshotId: z.string().optional().describe("Start with this snapshot's files, or its whole disk for a disk snapshot (dsk_...). For a disk snapshot leave out template and region, which follow from it; size, CPU class and disk are the source's unless given (disk no smaller), and env, secrets and network rules aren't carried over"),
  browserLogin: z
    .string()
    .optional()
    .describe("A saved login's name (see list_browser_logins): the Quiet Robot Agent Browser starts already signed in to its sites. Needs template browser-agent or browser. Each sandbox gets its own copy, so many can use one login at once"),
  browser: z
    .object({
      mode: z.enum(["chrome", "light"]).optional(),
      timezone: z.string().optional(),
      locale: z.string().optional(),
      screen: z.string().optional(),
      proxy: z.string().optional().describe("A browser proxy's name (see list_browser_proxies): the browser's traffic leaves through it. Free to use"),
      signed: z.boolean().optional().describe("Sign the browser's https requests with Quiet Robot's agent identity, so sites that check can tell it's a known agent"),
      rawCdp: z.boolean().optional().describe("Default true. false closes the browser's DevTools port, so it is driven only through browser_look and browser_act (password, card and code fields show as dots). Raw DevTools access can reveal passwords, secrets and card details on the page."),
    })
    .passthrough()
    .optional()
    .describe(
      'How the Quiet Robot Agent Browser presents itself. {"mode": "chrome"} runs it as a normal Chrome with the time zone, language and screen of the region its traffic leaves from (or the ones given), so it works on sites that turn away headless browsers. Needs template browser-agent or browser. browser-agent is chrome when this is left out; browser is light (fastest start) unless chrome is asked. CAPTCHAs are never solved automatically: ask a person to Take control in the live view',
    ),
  secrets: z.array(z.string()).optional().describe("Names of stored secrets the sandbox may use without holding them"),
  wallets: z
    .array(z.string())
    .max(10)
    .optional()
    .describe("Names of wallets (see list_wallets) programs in the sandbox may ask to sign a transaction, at $QR_WALLET_URL with no key. The private key never enters the sandbox; the wallet's rules decide what is signed, and anything over its limits waits for a person"),
  channels: z
    .array(z.string())
    .max(20)
    .optional()
    .describe("Channels programs in the sandbox may send to and read from at $QR_CHANNELS_URL with no key, or [\"*\"] for all. Use it to let sandboxes pass work and results to each other"),
  privateNetwork: z
    .object({ name: z.string(), host: z.string().optional(), ports: z.array(z.number().int()).max(20).optional() })
    .optional()
    .describe("Join a private network, so your sandboxes can connect to each other over TCP: {\"name\": \"shop\", \"host\": \"db\", \"ports\": [5432]} is reached by the others in \"shop\" at db.internal:5432. ports are the ones they may reach (default none, which still lets it call the others). Give a database and the app that uses it the same name"),
  secretBudgets: z
    .record(z.string(), z.object({ requests: z.number().int().min(1).optional() }).passthrough())
    .optional()
    .describe("Tighter request limits for this sandbox's secrets, by name, e.g. {\"OPENAI_KEY\": {\"requests\": 200}}. Can only lower a secret's own budget; calls past it are refused. There are no dollar limits"),
  keepMachineSec: z
    .number()
    .int()
    .min(0)
    .max(31_536_000)
    .optional()
    .describe("Persistent sandboxes: how long a pause keeps the whole machine (memory, running programs, everything on its disk), in seconds: 3600 to 31536000, or 0 until it is deleted. Left out: a day on a paid plan, an hour on Free. After that only its home folder is kept. Longer than the default counts its disk and memory toward paused storage. Change it later with keep_machine"),
  mode: z
    .enum(["ephemeral", "persistent"])
    .optional()
    .describe(
      "ephemeral: deleted when it stops, nothing stored, nothing billed when idle. persistent: files kept through pauses, the time limit and a lost host (a paid plan keeps it until you delete it). The same choice as ephemeral, in words; switch later with persist_sandbox and release_sandbox",
    ),
  ephemeral: z
    .boolean()
    .optional()
    .describe(
      "The older way to choose: true is mode ephemeral, a throwaway sandbox deleted when it stops or when this server exits. Use mode instead",
    ),
};

type CreateArgs = { [K in keyof typeof createShape]: z.infer<(typeof createShape)[K]> };

function egressFor(a: Pick<CreateArgs, "egress" | "allow" | "fixedAddress">, defaults: McpToolContext["defaults"]) {
  const rules = a.egress || a.allow ? { mode: a.egress ?? ("allowlist" as const), allow: a.allow } : defaults.egress;
  return a.fixedAddress === undefined ? rules : { ...rules, fixedAddress: a.fixedAddress };
}

function buildCreateOptions(defaults: McpToolContext["defaults"], a: CreateArgs) {
  return {
    ...defaults,
    name: a.name,
    ...(a.idempotencyKey ? { idempotencyKey: a.idempotencyKey } : {}),
    template: a.template,
    cpus: a.cpus,
    memoryMb: a.memoryMb,
    ...(a.diskGb ? { diskGb: a.diskGb } : {}),
    cpuClass: a.cpuClass,
    secrets: a.secrets,
    secretBudgets: a.secretBudgets,
    channels: a.channels,
    wallets: a.wallets,
    ...(a.privateNetwork ? { privateNetwork: a.privateNetwork } : {}),
    timeoutSec: a.timeoutSec ?? defaults.timeoutSec,
    region: a.region,
    snapshotId: a.snapshotId,
    ...(a.browserLogin ? { browserLogin: a.browserLogin } : {}),
    ...(a.browser ? { browser: a.browser } : {}),
    ...(a.ephemeral ? { ephemeral: true } : {}),
    ...(a.mode ? { mode: a.mode } : {}),
    ...(a.keepMachineSec !== undefined ? { keepMachineSec: a.keepMachineSec } : {}),
    egress: egressFor(a, defaults),
  };
}

function normalizeDestroyFilter(a: { ids?: string[]; metadata?: Record<string, string> }) {
  const ids = a.ids?.length ? a.ids : undefined;
  const hasMetadata = a.metadata !== undefined && Object.keys(a.metadata).length > 0;
  const metadata = hasMetadata ? a.metadata : undefined;
  if (!ids && !metadata) return null;
  return { ids, metadata };
}

async function pollStoppedExecution(c: Sandboxes, executionId: string): Promise<Execution> {
  const id = encodeURIComponent(executionId);
  let e = await c.request<Execution>("POST", `/executions/${id}/kill`, { signal: "TERM" });
  for (let i = 0; i < 10 && e.status === "running"; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    e = await c.execution(executionId);
  }
  return e;
}

function collectRunCodeTextParts(r: CodeRun): string[] {
  const parts: string[] = [];
  if (r.stdout) parts.push(clip(r.stdout));
  if (r.stderr) parts.push(`[stderr]\n${clip(r.stderr)}`);
  for (const x of r.results) if (!pngOf(x)) parts.push(`[result]\n${clip(x.text)}`);
  if (r.error) parts.push(`[error]\n${clip(r.error.traceback || `${r.error.name}: ${r.error.value}`)}`);
  return parts;
}

type Content = { type: "text"; text: string } | { type: "image"; data: string; mimeType: string };

/** A result's image. An older kernel in the sandbox may send something else than a string. */
const pngOf = (x: CodeRun["results"][number]) => (typeof x.png === "string" ? x.png : undefined);

/** Base64 characters of images one answer carries. Assistants refuse bigger ones, and the answer is held in memory whole. */
const IMAGES_MAX = 4_000_000;

/** A cell's figures as images. What goes over IMAGES_MAX is saved in the sandbox, and a line says where. */
async function imageContent(s: Sandbox, r: CodeRun): Promise<Content[]> {
  const out: Content[] = [];
  let left = IMAGES_MAX;
  for (const [i, png] of r.results.flatMap((x) => pngOf(x) ?? []).entries()) {
    if (png.length <= left) {
      left -= png.length;
      out.push({ type: "image", data: png, mimeType: "image/png" });
      continue;
    }
    const bytes = Buffer.from(png, "base64");
    const saved = await s.files.write(`figure-${r.execution.id}-${i + 1}.png`, bytes).then((f) => `It is saved at ${f.path}.`, () => "It could not be saved in the sandbox.");
    out.push({ type: "text", text: `[image ${i + 1}: ${(bytes.length / 1e6).toFixed(1)} MB, too large to show here. ${saved} Draw it at a lower dpi to see it.]` });
  }
  return out;
}

async function formatRunCodeResult(s: Sandbox, r: CodeRun) {
  if (r.execution.status === "pending_approval") return json({ sandboxId: s.id, ...execView(r.execution) });
  const content: Content[] = [{ type: "text", text: collectRunCodeTextParts(r).join("\n") || "(no output)" }, ...(await imageContent(s, r))];
  return { content, ...(r.error ? { isError: true } : {}) };
}

function trackSandboxes(ctx: McpToolContext, sandboxes: Sandbox[]) {
  for (const s of sandboxes) {
    ctx.known.set(s.id, s);
    if (!s.info.durable) ctx.started.set(s.id, s);
  }
}

async function untrackDestroyedSandboxes(ctx: McpToolContext, ids: string[]) {
  for (const id of ids) {
    ctx.started.delete(id);
    ctx.known.delete(id);
    if (ctx.getCurrent() === id) await ctx.setCurrent(undefined);
  }
}

const copyTimeoutSec = z
  .number()
  .int()
  .refine((n) => n === 0 || n >= 10, "0, or at least 10")
  .optional()
  .describe("Each copy's time limit from now, in seconds; 0 is no time limit (plans with a card)");

function registerStartSnapshotTool(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "start_snapshot",
    {
      title: "Start copies of a memory snapshot",
      description:
        "Starts up to 100 running sandboxes from a snapshot saved with memory (snapshot_sandbox with memory true). Each carries on from the moment of the save, with its memory, running programs, env and files, its own id and no open ports. Works after the original sandbox is gone. Each copy is billed as a sandbox, so start only as many as the task needs.",
      inputSchema: {
        snapshotId: z.string(),
        count: z.number().int().min(1).max(100).optional().describe("How many copies (default 1)"),
        name: z.string().optional().describe("Copies are named <name>-1, <name>-2, ..."),
        timeoutSec: copyTimeoutSec,
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      const r = await qr().startSnapshot(a.snapshotId, { count: a.count, name: a.name, timeoutSec: a.timeoutSec });
      trackSandboxes(ctx, r.sandboxes);
      return json({ snapshotId: a.snapshotId, ids: r.sandboxes.map((c) => c.id), errors: r.errors, totalMs: r.totalMs });
    },
  );
}

function registerCloneSandboxTool(ctx: McpToolContext) {
  const { server, load, sandbox, sid } = ctx;
  server.registerTool(
    "clone_sandbox",
    {
      title: "Clone a running sandbox",
      description:
        "Starts up to 10 running copies of a sandbox with everything in it right now: memory, running programs, env and files. Each copy has the same size, template and network rules, its own id and no open ports. The original keeps running. Use it to try several approaches from the same state at once.",
      inputSchema: {
        sandboxId: sid,
        count: z.number().int().min(1).max(10).optional().describe("How many copies (default 1)"),
        name: z.string().optional().describe("Copies are named <name>-1, <name>-2, ..."),
        timeoutSec: copyTimeoutSec,
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const s = await sandbox(a.sandboxId);
      const r = await s.clone({ count: a.count, name: a.name, timeoutSec: a.timeoutSec });
      trackSandboxes(ctx, r.sandboxes);
      return json({ sourceId: s.id, ids: r.sandboxes.map((c) => c.id), errors: r.errors, freezeMs: r.freezeMs });
    },
  );
}

function registerSandboxInspectionTools(ctx: McpToolContext) {
  const { server, load, sandbox } = ctx;
  server.registerTool(
    "check_sandbox",
    {
      title: "Check a sandbox's health",
      description:
        "Runs a running sandbox's health check now: its clock is right, its workdir can be written, and how much disk and memory is left. ok is false only when a hard check failed. Forks and resumes already run it before handing a sandbox over.",
      inputSchema: { sandboxId: z.string().optional().describe("Defaults to the current sandbox") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      return json(await (await sandbox(a.sandboxId)).check());
    },
  );

  server.registerTool(
    "sandbox_report",
    {
      title: "Report on a sandbox",
      description: "What happened in a sandbox, from its audit log: counts, every approval and who decided it, hosts reached and blocked, files changed, and the timeline.",
      inputSchema: { sandboxId: z.string().optional().describe("Defaults to the current sandbox") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      return json(await (await sandbox(a.sandboxId)).report());
    },
  );
}

function registerCreateAndListTools(ctx: McpToolContext) {
  const { server, qr, defaults, started, known, load, setCurrent, startedBy } = ctx;
  server.registerTool(
    "create_sandbox",
    {
      title: "Start a sandbox",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description: "Starts a new sandbox and makes it the current one. Returns its id and settings.",
      inputSchema: createShape,
    },
    async (a) => {
      const s = await qr().create({ ...buildCreateOptions(defaults, a), metadata: startedBy() });
      if (!s.info.durable) started.set(s.id, s);
      known.set(s.id, s);
      await setCurrent(s.id);
      return json(sandboxView(s.info));
    },
  );

  server.registerTool(
    "list_sandboxes",
    {
      title: "List sandboxes",
      description: "Lists the organization's sandboxes, newest first: the ones that haven't ended, unless you ask for another status. more: true means others match; raise limit or narrow by metadata.",
      inputSchema: {
        status: z.enum(["running", "paused", "stopped", "all"]).optional().describe("Default: every one not stopped"),
        metadata: z.record(z.string(), z.string()).optional().describe('Only sandboxes with every one of these labels, e.g. {"batch": "tests-42"}'),
        limit: z.number().int().min(1).max(100).optional().describe("Default 20"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const limit = a.limit ?? 20;
      const status: ListOptions["status"] = a.status === "all" ? undefined : (a.status ?? ["starting", "running", "pausing", "paused", "archived"]);
      // One more than asked for says whether there are others.
      const rows = await qr().list({ status, metadata: a.metadata, limit: limit + 1 });
      const cur = await load();
      return json({
        sandboxes: rows.slice(0, limit).map((s) => ({ id: s.id, name: s.name, status: s.status, region: s.region, createdAt: s.createdAt, current: s.id === cur || undefined })),
        more: rows.length > limit,
      });
    },
  );
}

function registerCreateSandboxesTool(ctx: McpToolContext) {
  const { server, qr, defaults, startedBy } = ctx;
  server.registerTool(
    "create_sandboxes",
    {
      title: "Start many sandboxes",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Starts count alike sandboxes (1 to 100) in one call, for work spread over many machines. Takes create_sandbox's options; with a name they are <name>-1, <name>-2, ... " +
        "Doesn't change the current sandbox: pass each id as sandboxId. Partial success is normal: failed has one entry per sandbox that didn't start (limit_reached, capacity, name_taken, start_failed, or batch_timeout: start the rest in another call). " +
        "The call counts as count creates against the per-minute create limit and is refused whole (rate_limited) when they don't fit. It can take up to three minutes. " +
        "Give them metadata (such as {\"batch\": \"tests-42\"}) to destroy them together later with destroy_sandboxes.",
      inputSchema: {
        count: z.number().int().min(1).max(100).describe("How many sandboxes, 1 to 100"),
        ...createShape,
        metadata: z
          .record(z.string(), z.string())
          .optional()
          .describe("Labels on every sandbox, kept with startedBy: mcp. destroy_sandboxes with the same metadata destroys them all"),
      },
    },
    async (a) => {
      // A batch takes no first command, even one set in this server's defaults.
      const { run: _run, ...opts } = buildCreateOptions(defaults, a);
      const r = await qr().createMany(a.count, { ...opts, metadata: { ...a.metadata, ...startedBy() } });
      trackSandboxes(ctx, r.sandboxes);
      return json({
        started: r.sandboxes.length,
        sandboxes: r.sandboxes.map((s) => ({ id: s.id, name: s.info.name ?? undefined, status: s.info.status, region: s.info.region })),
        failed: r.failed,
      });
    },
  );
}

function registerDestroySandboxesTool(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "destroy_sandboxes",
    {
      title: "Destroy many sandboxes",
      annotations: { readOnlyHint: false, destructiveHint: true },
      description:
        "Destroys many sandboxes in one call, each as destroy_sandbox does: stopped, billing ended, files gone unless snapshotted. Give ids (up to 200), metadata (every key and value must match), or both (only the ids that match). " +
        "metadata alone takes the organization's sandboxes not yet stopped, up to 200 a call; more: true means others match, so call again. Never destroys everything: one of ids or metadata is required. " +
        "Other people's sandboxes in the organization can match metadata too: use labels you set, such as the ones given to create_sandboxes.",
      inputSchema: {
        ids: z.array(z.string()).min(1).max(200).optional().describe("Sandbox ids (sbx_...) or saved sandbox names"),
        metadata: z.record(z.string(), z.string()).optional().describe("Destroy the sandboxes whose metadata has every key with this value, like {\"batch\": \"tests-42\"}"),
      },
    },
    async (a) => {
      const filter = normalizeDestroyFilter(a);
      if (!filter) return text("Give ids, metadata or both. This never destroys every sandbox.", true);
      const r = await qr().destroyMany(filter);
      await untrackDestroyedSandboxes(ctx, r.destroyed);
      return json({ ...r, note: r.more ? "More sandboxes match; call again with the same metadata." : undefined });
    },
  );
}

function registerRunCommandTool(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "run_command",
    {
      title: "Run a shell command",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Runs a shell command in the sandbox and returns exit code, stdout and stderr, and network when the sandbox's rules blocked a site it tried: which site, and how to allow it. The shell is bash (sh in a sandbox made from an older image or one without bash). Use background: true for servers and other long-running programs; read them later with get_command.",
      inputSchema: {
        sandboxId: sid,
        command: z.string(),
        cwd: z.string().optional(),
        timeoutSeconds: z.number().int().min(1).max(3600).optional().describe("Default 60; over 300 streams the output"),
        background: z.boolean().optional().describe("Start it and return at once with an executionId"),
        sudo: z.enum(["auto", "keep"]).optional().describe("\"auto\" lets what the command starts use sudo although the command itself doesn't say so, such as an install script that calls it. Runs without root when an approval rule would hold sudo. \"keep\" also lets what the command leaves running, such as a server or an agent, go on using sudo after it ends"),
        stdin: z.string().optional().describe("Text sent to the command's stdin"),
        idempotencyKey: z.string().max(255).optional().describe("A key you make up so a retry after a timeout returns the first answer instead of running the command again (not for background commands). Kept 24 hours"),
      },
    },
    async (a) => {
      const s = await sandbox(a.sandboxId);
      if (a.background) {
        const p = await s.spawn(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : 0, waitForApproval: false, sudo: a.sudo });
        return json({ sandboxId: s.id, ...execView(p.execution), note: p.execution.status === "running" ? "Running in the background. Read its output with get_command." : undefined });
      }
      const e = await s.exec(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : undefined, waitForApproval: false, sudo: a.sudo, idempotencyKey: a.idempotencyKey });
      return json({ sandboxId: s.id, ...execView(e) });
    },
  );
}

/** A preview short enough for an agent to read: what changed first, no more than 40 files, small diffs only. */
export function previewView(p: ExecutionPreview) {
  const { report: r, ...rest } = p;
  if (!r) return rest;
  let left = 12_000;
  const items = r.files.items.slice(0, 40).map(({ diff, ...i }) => {
    if (!diff || diff.length > left) return i;
    left -= diff.length;
    return { ...i, diff };
  });
  return { ...rest, report: { ...r, command: { ...r.command, stdout: clip(r.command.stdout), stderr: clip(r.command.stderr) }, files: { ...r.files, items, cut: r.files.cut || r.files.items.length > items.length } } };
}

function registerPreviewCommandTool(ctx: McpToolContext) {
  const { server, qr, sandbox, sid } = ctx;
  server.registerTool(
    "preview_command",
    {
      title: "Preview what a command would change",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "Tries a shell command on a copy of the sandbox and reports which files it created, changed and deleted there, then leaves the command waiting for a person to approve it. The sandbox itself isn't touched. Use it before something hard to take back, such as deleting folders, rewriting git history or running a migration on local files. Pass executionId instead of command to preview a command that is already waiting. The copy has no network and no saved keys, so a command that needs either comes back as unclear, which never means safe. On the Pro plan.",
      inputSchema: {
        sandboxId: sid,
        command: z.string().optional(),
        cwd: z.string().optional(),
        stdin: z.string().optional().describe("Text sent to the command's stdin"),
        executionId: z.string().optional().describe("A command that is waiting for approval, or one this tool answered as still running"),
        again: z.boolean().optional().describe("With executionId: try it again, for example when outOfDate is true"),
      },
    },
    async (a) => {
      if (Boolean(a.command) === Boolean(a.executionId)) throw new Error("Pass a command, or the executionId of one that is waiting");
      const waitMs = 50_000;
      if (a.command) {
        const s = await sandbox(a.sandboxId);
        const { execution, preview } = await s.previewCommand(a.command, { cwd: a.cwd, stdin: a.stdin, waitMs });
        return json({ sandboxId: s.id, ...execView(execution), preview: preview && previewView(preview), ...(preview?.status === "running" || !preview ? { next: "The preview is still running. Call preview_command with this executionId to read it." } : {}) });
      }
      const has = a.again ? null : await qr().executionPreview(a.executionId!).catch((e: { code?: string }) => {
        if (e.code === "no_preview") return null;
        throw e;
      });
      const preview = has ? await qr().previewDone(has, waitMs) : await qr().previewExecution(a.executionId!, { waitMs });
      return json(previewView(preview));
    },
  );
}

function registerGetAndStopCommandTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "get_command",
    {
      title: "Check a command",
      description: "The status and output of a command: one started in the background, or one waiting for approval.",
      inputSchema: {
        executionId: z.string(),
        waitSeconds: z.number().int().min(0).max(25).optional().describe("For a running command: wait up to this long for new output"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const e = await qr().execution(a.executionId);
      if (e.status === "running" && e.cmd) {
        const r = await qr().request<{ stdout: string; stderr: string; done: boolean; exitCode: number | null }>(
          "GET",
          `/executions/${encodeURIComponent(e.id)}/output?out=0&err=0&wait=${(a.waitSeconds ?? 0) * 1000}`,
        );
        // What its network rules blocked is on the finished record, which is written just after the output says done.
        let last = e;
        for (let i = 0; r.done && i < 10 && last.status === "running"; i++) {
          if (i) await new Promise((ok) => setTimeout(ok, 300));
          last = await qr().execution(e.id);
        }
        const { network } = last;
        return json({ status: r.done ? "completed" : "running", exitCode: r.exitCode, stdout: clip(r.stdout), stderr: clip(r.stderr), ...(network ? { network } : {}), executionId: e.id });
      }
      return json(execView(e));
    },
  );

  server.registerTool(
    "stop_command",
    {
      title: "Stop a command",
      description:
        "Stops a background command and everything it started (SIGTERM to its process group). Waits up to 10 seconds for it to end and returns its final state; status stopping means it hasn't ended yet, so check again with get_command.",
      inputSchema: { executionId: z.string() },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => {
      const e = await pollStoppedExecution(qr(), a.executionId);
      if (e.status === "running")
        return json({ status: "stopping", signal: "TERM", executionId: e.id, note: "Signal sent; it hasn't ended yet. Check with get_command." });
      return json({ ...execView(e), signal: "TERM" });
    },
  );
}

function registerRunCodeTool(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "run_code",
    {
      title: "Run Python",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Runs Python in a notebook-style kernel in the sandbox. Variables, imports and loaded data persist between calls. Lines that start with ! run in the shell (!pip install pandas), and await works outside a function. Returns printed output, the last expression's value and any error. Figures from matplotlib come back as images; more than about 3 MB of them are saved in the sandbox instead, and the answer says where. A cell past its time limit is stopped and its variables stay. For shell commands use run_command.",
      inputSchema: {
        sandboxId: sid,
        code: z.string(),
        timeoutSeconds: z.number().int().min(1).max(3600).optional().describe("Default 300"),
        context: z.string().regex(/^[\w-]{1,64}$/).optional().describe("A name you choose for a separate kernel, so two pieces of work don't share variables. The first call with a name starts it."),
      },
    },
    async (a) => {
      const s = await sandbox(a.sandboxId);
      const r = await s.runCode(a.code, { waitForApproval: false, context: a.context, ...(a.timeoutSeconds ? { timeoutMs: a.timeoutSeconds * 1000 } : {}) });
      return formatRunCodeResult(s, r);
    },
  );
}

function registerFileTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "read_file",
    { title: "Read a file", description: "Reads a text file from the sandbox.", inputSchema: { sandboxId: sid, path: z.string() }, annotations: { readOnlyHint: true } },
    async (a) => text(clip(await (await sandbox(a.sandboxId)).files.readText(a.path))),
  );

  server.registerTool(
    "write_file",
    { title: "Write a file", description: "Creates or replaces a text file in the sandbox.", inputSchema: { sandboxId: sid, path: z.string(), content: z.string() }, annotations: { readOnlyHint: false, destructiveHint: true } },
    async (a) => {
      const r = await (await sandbox(a.sandboxId)).files.write(a.path, a.content);
      return text(`Wrote ${r.bytes} bytes to ${r.path}`);
    },
  );

  server.registerTool(
    "list_files",
    { title: "List a folder", description: "Lists a folder in the sandbox (the home folder by default).", inputSchema: { sandboxId: sid, path: z.string().optional() }, annotations: { readOnlyHint: true } },
    async (a) => {
      const r = await (await sandbox(a.sandboxId)).files.list(a.path);
      return text(r.entries.map((e) => `${e.type}\t${e.size}\t${e.path}`).join("\n") || "(empty)");
    },
  );

  server.registerTool(
    "share_file",
    {
      title: "Share a file by link",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Makes a link that downloads one file from the sandbox in any browser, with no account or key. Give it to the person you work for when they need a file you made. upload: true makes a link that uploads to that path instead (PUT the bytes, or POST a form). Anyone who has the link can use it until it expires, so share only files meant to leave the sandbox.",
      inputSchema: {
        sandboxId: sid,
        path: z.string().min(1).max(1024),
        upload: z.boolean().optional(),
        expiresIn: z.union([z.string(), z.number().int().positive()]).optional().describe('How long the link works: "30m", "24h", "7d" (7 days at most) or seconds. Default: 1h'),
      },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).files.link(a.path, { access: a.upload ? "write" : "read", ...(a.expiresIn === undefined ? {} : { expiresIn: a.expiresIn }) })),
  );
}

function registerWorkspaceTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "open_editor",
    {
      title: "Open the code editor",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Opens a code editor for the sandbox in the browser: its files, an editor, terminals, a Run button and a preview of the app. Give the url to the person you work for so they can watch the files change as you work and step in. The link signs a browser in and includes a terminal, so give it only to that person. If the answer is pending_approval, a person must approve it first; then call again with executionId.",
      inputSchema: { sandboxId: sid, executionId: z.string().optional().describe("The approved start's execution id, from an earlier pending_approval answer") },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).openEditor(a.executionId ? { executionId: a.executionId } : {})),
  );

  server.registerTool(
    "open_t3_code",
    {
      title: "Open T3 Code",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Opens T3 Code for a t3-code or coding-agent sandbox in the browser: Claude Code and Codex in one tab, on the sandbox's files. Give the url to the person you work for. The link signs a browser in and pairs it. The pairing works once, within an hour; call again for another. It lifts the sandbox's time limit as far as the plan allows, so an agent isn't cut off, and pauses the sandbox after 15 minutes with no agent working and nobody there. T3 Code includes a terminal, so treat the link as a secret and give it only to that person. If the answer is pending_approval, a person must approve it first; then call again with executionId.",
      inputSchema: { sandboxId: sid, executionId: z.string().optional().describe("The approved start's execution id, from an earlier pending_approval answer") },
    },
    async (a) => {
      return json(await (await sandbox(a.sandboxId)).openT3Code(a.executionId ? { executionId: a.executionId } : {}));
    },
  );

  server.registerTool(
    "open_screens",
    {
      title: "Open the agents' screens",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Opens a page with every agent's screen in a t3-code sandbox: the browser each agent there works in, live. Give the url to the person you work for so they can watch, and take one over when an agent needs them, such as to sign in to a site. The link signs a browser in and lets them use those browsers, so give it only to that person. If the answer is pending_approval, a person must approve it first; then call again with executionId.",
      inputSchema: { sandboxId: sid, executionId: z.string().optional().describe("The approved start's execution id, from an earlier pending_approval answer") },
    },
    async (a) => {
      return json(await (await sandbox(a.sandboxId)).openScreens(a.executionId ? { executionId: a.executionId } : {}));
    },
  );

  server.registerTool(
    "expose_port",
    {
      title: "Share a web server",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Gives a port a readable preview address (https://<name>-<6 characters>.quietrobot.dev). Private (default): give people shareUrl, a short link that signs a browser in and lands on the clean address. Public: anyone with the URL. Set name to pick the words of the address, and expiresIn or expiresAt to have it stop answering then. Start the server first, bound to 0.0.0.0. A visit wakes a paused sandbox.",
      inputSchema: {
        sandboxId: sid,
        port: z.number().int().min(1).max(65535),
        public: z.boolean().optional(),
        name: z.string().max(100).optional().describe('Words for the address, such as "meeting-meter". Default: the address the port has, or the sandbox\'s name'),
        expiresIn: z
          .union([z.string(), z.number().int().positive()])
          .optional()
          .describe('How long the URL works: "30m", "1h", "24h", "7d" (a minute to a year) or seconds. Default: no expiry, or the expiry the port already had'),
        expiresAt: z.string().nullable().optional().describe("When the URL stops working, as an ISO time; null lifts an expiry. Use expiresIn or expiresAt, not both"),
      },
    },
    async (a) => {
      if (a.expiresIn !== undefined && a.expiresAt !== undefined) return text("Error: give expiresIn or expiresAt, not both", true);
      const p = await (await sandbox(a.sandboxId)).ports.expose(a.port, a.public ? "public" : "private", { expiresIn: a.expiresIn, expiresAt: a.expiresAt, name: a.name });
      // A private port's shareUrl is the link to give people; url alone asks them to sign in.
      return json({ shareUrl: p.shareUrl ?? undefined, url: p.url, access: p.access, expiresAt: p.expiresAt ?? undefined });
    },
  );

  server.registerTool(
    "snapshot_sandbox",
    { title: "Save a snapshot", description: "Saves a copy of the sandbox's files. Start new sandboxes from it, or rewind to it. With memory true, saves its memory and running programs too: start running copies of that with start_snapshot. With disk true, saves the whole disk instead (system packages, /opt, every folder; no memory): start sandboxes of any size from it with create_sandbox's snapshotId, but it can't be rewound to. Files holding keys are copied too. Kept until deleted, on the one machine that saved it, so not a backup; at most 20 per organization; not for a sandbox with volumes. disk answers disk_snapshots_unavailable until disk snapshots are on for your organization. Give memory or disk, not both.", inputSchema: { sandboxId: sid, name: z.string().optional(), memory: z.boolean().optional(), disk: z.boolean().optional().describe("Save the whole disk, not only the files") }, annotations: { readOnlyHint: false, destructiveHint: false } },
    async (a) => json(await (await sandbox(a.sandboxId)).snapshot(a.name, { ...(a.memory ? { memory: true } : {}), ...(a.disk ? { disk: true } : {}) })),
  );
}

export function registerSandboxCoreTools(ctx: McpToolContext) {
  registerCloneSandboxTool(ctx);
  registerStartSnapshotTool(ctx);
  registerSandboxInspectionTools(ctx);
  registerCreateAndListTools(ctx);
  registerCreateSandboxesTool(ctx);
  registerDestroySandboxesTool(ctx);
  registerRunCommandTool(ctx);
  registerPreviewCommandTool(ctx);
  registerGetAndStopCommandTools(ctx);
  registerRunCodeTool(ctx);
  registerFileTools(ctx);
  registerWorkspaceTools(ctx);
}
