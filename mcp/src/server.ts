/**
 * The Quiet Robot Sandboxes MCP server: tools that let an agent start a
 * sandbox, run commands and Python in it, move files and share a web server.
 *
 * Everything goes through the organization's policy. A command a rule holds
 * comes back as "waiting for approval" with its execution id rather than
 * blocking the client; the agent can check it with get_command.
 *
 * Sandboxes are saved by default: kept when this server exits, paused at
 * their time limit and, on Free, deleted after 7 days unused (kept until deleted on a paid plan). Ephemeral ones this
 * server starts are destroyed when it exits, unless QR_MCP_KEEP=1.
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { type ActionRule, CommandDeniedError, type SpendEvent, type SpendRules, type Execution, type FlowDocument, type Run, Sandbox, Sandboxes, SandboxesError } from "@quietrobot/sandboxes";
import { z } from "zod";
import { DOCS_PRODUCTS, DOCS_SITE, INTENTS, matchIntents, searchDocs } from "./docs.js";

export const VERSION = "0.5.2";
const MAX = 30_000;

type Text = { content: { type: "text"; text: string }[]; isError?: boolean };
const yamlDoc = z.string().max(1_000_000).optional().describe("The flow as YAML text, in place of flow: the same keys. Quote text like 1.10 that would read as a number; no anchors or aliases");

const text = (t: string, isError = false): Text => ({ content: [{ type: "text", text: t }], ...(isError ? { isError } : {}) });
const json = (v: unknown): Text => text(JSON.stringify(v, null, 2));
const clip = (s: string | null | undefined) => {
  s ??= "";
  return s.length <= MAX ? s : `${s.slice(0, MAX / 2)}\n...[${s.length - MAX} characters cut]...\n${s.slice(-MAX / 2)}`;
};

function failure(e: unknown): Text {
  if (e instanceof CommandDeniedError) return text(`Denied: ${e.message}. Don't retry it; try another way or ask the user.`, true);
  if (e instanceof SandboxesError) return text(`Error ${e.status} ${e.code}: ${e.message || "no details"}`, true);
  // Never an empty message: a timeout or a dropped connection can throw one.
  const msg = e instanceof Error ? e.message || e.name : String(e);
  return text(`Error: ${msg || "something went wrong with no details; check list_sandboxes before trying again"}`, true);
}

/**
 * While a tool runs, a progress notification every few seconds (when the
 * client asked for progress), so a client that times out on silence waits for
 * a long install or a sandbox start.
 */
async function heartbeat<T>(extra: unknown, fn: () => Promise<T>): Promise<T> {
  const x = extra as { _meta?: { progressToken?: string | number }; sendNotification?: (n: unknown) => Promise<void> } | undefined;
  const token = x?._meta?.progressToken;
  if (token === undefined || !x?.sendNotification) return fn();
  let n = 0;
  const timer = setInterval(() => {
    n += 1;
    void x.sendNotification!({ method: "notifications/progress", params: { progressToken: token, progress: n, message: "Still working" } }).catch(() => {});
  }, 5000);
  try {
    return await fn();
  } finally {
    clearInterval(timer);
  }
}

/**
 * Adds how long this server spent on a tool call to the result's _meta, so a
 * client can tell our time apart from its own (approval prompts, model time).
 */
async function timed<T>(fn: () => Promise<T>): Promise<T> {
  const t0 = performance.now();
  const r = await fn();
  if (r && typeof r === "object") {
    const o = r as { _meta?: Record<string, unknown> };
    o._meta = { ...o._meta, "quietrobot/serverMs": Math.round(performance.now() - t0) };
  }
  return r;
}

function execView(e: Execution) {
  if (e.status === "pending_approval")
    return {
      status: e.status,
      executionId: e.id,
      reason: e.approval?.reason,
      note: "A person must approve this in the Quiet Robot dashboard. Check back with get_command; don't run it again.",
    };
  return { status: e.status, exitCode: e.exitCode, timedOut: e.timedOut || undefined, stdout: clip(e.stdout), stderr: clip(e.stderr), executionId: e.id };
}

/** What create_sandbox reports: the settings the sandbox actually got, not just the ones asked for. */
function sandboxView(i: Sandbox["info"]) {
  const x = i as Sandbox["info"] & { image?: { name: string | null; fingerprint: string | null } };
  return {
    id: i.id,
    status: i.status,
    template: i.template,
    region: i.region,
    cpuClass: i.cpuClass,
    cpus: i.cpus,
    memoryMb: i.memoryMb,
    ...(i.diskGb ? { diskGb: i.diskGb } : {}),
    egress: i.egress,
    ...(i.channels?.length ? { channels: i.channels } : {}),
    deadlineAt: i.deadlineAt,
    // Saved (kept until deleted on a paid plan, 7 days after its last use on Free) or ephemeral (deleted when it stops).
    keep: i.durable ? "saved" : "ephemeral",
    fromSnapshotId: i.fromSnapshotId ?? undefined,
    warmStart: i.warmStart,
    image: x.image?.fingerprint ? x.image : undefined,
  };
}

export interface ServerOptions {
  client?: Sandboxes;
  /** Keep sandboxes this server starts when it closes. Default: $QR_MCP_KEEP === "1". */
  keep?: boolean;
  /** Defaults for create_sandbox (and for the sandbox started when a tool needs one). */
  defaults?: Parameters<Sandboxes["create"]>[0];
  /**
   * Where the current sandbox is kept. Default: in this server's memory. A
   * hosted server that answers each request with a new instance keeps it per
   * client session instead.
   */
  current?: { get(): Promise<string | undefined>; set(id: string | undefined): Promise<void> };
}

export function createServer(opts: ServerOptions = {}) {
  let client = opts.client;
  const qr = () => (client ??= new Sandboxes());
  const keep = opts.keep ?? process.env.QR_MCP_KEEP === "1";
  const started = new Map<string, Sandbox>();
  const known = new Map<string, Sandbox>();
  let current: string | undefined;
  let loaded = !opts.current;
  const store = opts.current;
  async function load() {
    if (!loaded) {
      current = await store!.get();
      loaded = true;
    }
    return current;
  }
  async function setCurrent(id: string | undefined) {
    current = id;
    loaded = true;
    await store?.set(id);
  }

  const defaults = { timeoutSec: Number(process.env.QR_MCP_TIMEOUT_SEC) || 1800, ...opts.defaults };

  /** Labels each sandbox this server starts: "mcp", and the client's name and version when it gave them. */
  function startedBy(): Record<string, string> {
    const c = server.server.getClientVersion();
    return c?.name ? { startedBy: "mcp", mcpClient: `${c.name}${c.version ? ` ${c.version}` : ""}`.slice(0, 100) } : { startedBy: "mcp" };
  }

  async function sandbox(id?: string): Promise<Sandbox> {
    const want = id ?? (await load());
    if (!want) {
      const s = await qr().create({ ...defaults, metadata: startedBy() });
      if (!s.info.durable) started.set(s.id, s);
      known.set(s.id, s);
      await setCurrent(s.id);
      return s;
    }
    let s = known.get(want);
    if (!s) {
      s = await qr().get(want);
      known.set(s.id, s);
    }
    if (s.id !== current) await setCurrent(s.id);
    return s;
  }

  const server = new McpServer(
    { name: "quietrobot-sandboxes", version: VERSION },
    {
      instructions:
        "Quiet Robot Sandboxes: Linux microVMs for running code, governed by the organization's policy. " +
        "Tools that take sandboxId use the current sandbox when it is left out, and start one if there is none. " +
        "The home folder is /home/sandbox; relative paths are inside it. " +
        "Network access follows the sandbox's egress rules. A command a policy rule holds waits for a person: " +
        "it comes back as pending_approval with an executionId; check it later with get_command and never retry it to get around the rule.",
    },
  );

  // Every tool runs inside heartbeat().
  const register = server.registerTool.bind(server);
  (server as { registerTool: unknown }).registerTool = ((name: string, config: unknown, cb: (...args: unknown[]) => Promise<unknown>) =>
    register(name, config as never, ((a: unknown, extra: unknown) => timed(() => heartbeat(extra, () => cb(a, extra)))) as never)) as never;

  const sid = z.string().optional().describe("Sandbox id (sbx_...). Left out: the current sandbox, or a new one.");

  server.registerTool(
    "list_templates",
    {
      title: "List templates",
      description: "Lists the templates a sandbox can start from: ours (code-interpreter, browser, desktop, coding-agent, fullstack-js, go, rust, postgres, github-runner, github-runner-slim, github-runner-full, agent-frameworks, documents, browser-agent, mcp-toolbox, reverse-engineering, docker, ubuntu, base, minimal) and the organization's own. Pass a name as create_sandbox's template.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        const r = await qr().templates();
        return json({
          official: r.official,
          yours: r.templates.map((t) => ({ name: t.name, status: t.status, base: t.base, description: t.description })),
        });
      } catch (e) {
        return failure(e);
      }
    },
  );

  // Channels: messages between sandboxes, and between them and the agent.
  const channel = z.string().regex(/^[a-z0-9][a-z0-9._-]{0,62}$/).describe("Channel name: lowercase letters, digits, dots, dashes or underscores, like jobs or results");
  server.registerTool(
    "list_wallets",
    {
      title: "List wallets",
      description: "The organization's wallets: each has an address people can fund and rules that decide what it signs. The private key is never shown to anyone. Sandboxes started with `wallets` ask the vault to sign a transaction from inside (at $QR_WALLET_URL, no key); anything over the wallet's limits waits for a person. Wallets are made and their rules set on the dashboard's Wallets page by an owner or admin.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().wallets.list());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "wallet_requests",
    {
      title: "Wallet signing requests",
      description: "What sandboxes asked wallets to sign, newest first, with each one's outcome: signed, held for a person's approval, denied or refused, and why. Approving or denying is for a person on the dashboard, never an agent.",
      inputSchema: {
        status: z.enum(["signed", "held", "approved", "denied", "refused", "expired"]).optional().describe("Only requests in this state; held are the ones waiting for a person"),
        wallet: z.string().optional().describe("Only this wallet's requests"),
        limit: z.number().int().min(1).max(200).optional(),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().wallets.requests({ status: a.status as never, wallet: a.wallet, limit: a.limit }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_channels",
    {
      title: "List channels",
      description: "The organization's channels: message queues sandboxes started with `channels` use from inside (at $QR_CHANNELS_URL, no key) to pass work and results to each other. Shows each one's last message number and how many wait to be taken.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().channels.list());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "send_message",
    {
      title: "Send a message to a channel",
      description: "Sends a message (text or any JSON, up to 64 KB) to a channel; sending to a new name makes it. Sandboxes reading or taking from the channel get it at once.",
      inputSchema: { channel, body: z.unknown().describe("The message: a string, number, list or object") },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      try {
        return json(await qr().channels.send(a.channel, a.body ?? null));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "read_messages",
    {
      title: "Read a channel's messages",
      description: "Messages in a channel after a message number, oldest first. Every reader sees every message. Pass the answer's next as after to carry on; wait (seconds, up to 25) waits for one when there are none yet.",
      inputSchema: {
        channel,
        after: z.number().int().min(0).optional().describe("Return messages after this number (default 0: the oldest kept)"),
        limit: z.number().int().min(1).max(100).optional(),
        wait: z.number().int().min(0).max(25).optional(),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().channels.read(a.channel, { after: a.after, limit: a.limit, wait: a.wait }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "take_message",
    {
      title: "Take the next message from a channel",
      description: "Takes the oldest message nobody has taken, so only you get it (a work queue). With leaseSec it goes back to the queue unless acked in time: call again with ackSeq set to its number. Returns null when none came within wait seconds.",
      inputSchema: {
        channel,
        leaseSec: z.number().int().min(5).max(3600).optional(),
        wait: z.number().int().min(0).max(25).optional(),
        ackSeq: z.number().int().min(1).optional().describe("Instead of taking: ack this message number, one you took with a lease"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      try {
        if (a.ackSeq !== undefined) return json(await qr().channels.ack(a.channel, a.ackSeq));
        return json(await qr().channels.take(a.channel, { leaseSec: a.leaseSec, wait: a.wait }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "github_runners_report",
    {
      title: "Report on GitHub Actions runners",
      description:
        "GitHub Actions jobs that ran on Sandboxes (runs-on: quietrobot): the connected GitHub accounts and repositories, the last days' job count, minutes, cost, what GitHub's own runners would have charged for the same jobs, the saving, the median wait to start, and the latest jobs with their status and cost.",
      inputSchema: {
        days: z.number().int().min(1).max(90).optional().describe("How many days back for the totals (default 30)"),
        limit: z.number().int().min(1).max(200).optional().describe("How many recent jobs (default 20)"),
        repo: z.string().optional().describe("Only jobs of one repository, owner/name"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const c = qr();
        const [summary, jobs, connections] = await Promise.all([
          c.githubRunners.summary({ days: a.days }),
          c.githubRunners.jobs({ limit: a.limit ?? 20, repo: a.repo }),
          c.githubRunners.list(),
        ]);
        return json({ summary, connections, jobs });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "github_runners_job",
    {
      title: "See one GitHub Actions runner job",
      description:
        "One job that ran on Sandboxes: status and why it failed, the timeline of its wait, its steps with their times, the runner's size and peak use, what it cost against GitHub's price, and, with log true, GitHub's own log of the job split into steps (the last 400,000 characters). Get the job id from github_runners_report.",
      inputSchema: {
        job: z.string().describe("The job's id (the id in github_runners_report's jobs, not GitHub's job number)"),
        log: z.boolean().optional().describe("Also read GitHub's log of the job, split into the set-up, each step and the clean-up"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const c = qr();
        const [job, log] = await Promise.all([c.githubRunners.job(a.job), a.log ? c.githubRunners.jobLog(a.job, { sections: true }) : Promise.resolve(undefined)]);
        return json({ ...job, ...(log ? { log } : {}) });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "github_runners_rerun",
    {
      title: "Re-run a GitHub Actions job",
      description:
        "Re-runs a finished job on GitHub, like its Re-run button: the job and the jobs that need it run again on new runners, and show up in github_runners_report. Fails with github_permission until the GitHub account's owner has approved the Quiet Robot app's Actions: Read and write permission.",
      inputSchema: {
        job: z.string().describe("The job's id from github_runners_report"),
        debug: z.boolean().optional().describe("Turn on GitHub's debug logging for the new run"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      try {
        return json(await qr().githubRunners.rerunJob(a.job, { debug: a.debug }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "github_runners_cache",
    {
      title: "See what the runners' Actions cache holds",
      description:
        "What the Actions cache of a GitHub runner connection holds (actions/cache, setup-node cache:, Buildx type=gha on runs-on: quietrobot jobs): bytes and entries per repository, the newest entries, the per-repository and per-organization limits and how many days an unused entry is kept. Get the connection id from github_runners_report.",
      inputSchema: {
        connection: z.string().describe("The runner connection's id"),
        repo: z.string().optional().describe("Only one repository, owner/name"),
        limit: z.number().int().min(1).max(500).optional().describe("How many entries (default 100)"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().githubRunners.cache(a.connection, { repository: a.repo, limit: a.limit }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "github_runners_cache_purge",
    {
      title: "Clear one repository's runner cache",
      description: "Removes every Actions cache of one repository on a runner connection, uploads in progress included. The next job of that repository starts without a cache and builds a new one. Cannot be undone.",
      inputSchema: {
        connection: z.string().describe("The runner connection's id"),
        repo: z.string().describe("The repository, owner/name"),
      },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => {
      try {
        return json(await qr().githubRunners.purgeCache(a.connection, a.repo));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "ai_key_usage",
    {
      title: "Report on your own AI keys",
      description:
        "What the organization's own Claude and OpenAI keys were used for: every call made or passed on with one (Agent Playground steps, flow drafting, sandboxes, hosted Kip), by key, where it was used, model and day, with tokens (cache reads and writes too) and the cost estimated at list price. The provider bills the key, not Quiet Robot.",
      inputSchema: {
        days: z.number().int().min(1).max(400).optional().describe("How many days back, today included (default 30)"),
        key: z.string().optional().describe("One key, by its secret name"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().aiKeyUsage({ days: a.days, key: a.key }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "contact_support",
    {
      title: "Contact Quiet Robot support",
      description:
        "Asks a person at Quiet Robot for help with the account, billing or something on the platform that isn't working (not for a browser CAPTCHA: use ask_for_help). Opens a support request; the answer comes by email to the key's owner, usually within one business day, and shows in support_requests. Say what happened, what was expected, and any sandbox or run id. Don't put secrets in the message.",
      inputSchema: {
        message: z.string().min(2).max(10_000).describe("What you need help with"),
        subject: z.string().max(200).optional().describe("A short title (default: the topic or the message's first line)"),
        topic: z.enum(["Something isn't working", "Billing", "Account access", "Feature request", "Other"]).optional(),
        sandboxId: z.string().optional().describe("The sandbox it's about, if any"),
        runId: z.string().optional().describe("The Playground run it's about, if any"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        return json(await qr().request("POST", "/support", { ...a, via: "mcp" }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "support_requests",
    {
      title: "Check support requests",
      description:
        "Without an id: the organization's support requests, newest activity first, with status (open: with us; waiting: we answered; closed). With an id: that request and its conversation, our answers included.",
      inputSchema: { id: z.string().optional().describe("A request id from contact_support or the list") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(a.id ? await qr().supportRequest(a.id) : await qr().supportRequests());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "reply_to_support",
    {
      title: "Reply on a support request",
      description: "Adds to a support request, for example the details we asked for. A closed request opens again.",
      inputSchema: { id: z.string().describe("The request's id"), message: z.string().min(1).max(10_000) },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        return json(await qr().request("POST", `/support/${encodeURIComponent(a.id)}/messages`, { message: a.message, via: "mcp" }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "storage_report",
    {
      title: "Report on stored data",
      description: "What the organization stores (saved sandboxes, snapshots, volumes, templates, Playground runs), item by item with size and monthly cost, plus this month's storage bill and the free allowance.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().storage());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_policy",
    {
      title: "Read the organization's rules",
      description:
        "The organization's rules, read-only: the network, time limit and spend cap new sandboxes get, the approval rules that hold commands for a person, Undo checkpoints, and the outbound check. Owners and admins change them on the dashboard's Policies page; an API key can't.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().policy());
      } catch (e) {
        return failure(e);
      }
    },
  );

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
        timeoutSec: z
          .number()
          .int()
          .refine((n) => n === 0 || n >= 10, "0, or at least 10")
          .optional()
          .describe("Each copy's time limit from now, in seconds; 0 is no time limit (plans with a card)"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        const s = await sandbox(a.sandboxId);
        const r = await s.clone({ count: a.count, name: a.name, timeoutSec: a.timeoutSec });
        for (const c of r.sandboxes) {
          known.set(c.id, c);
          if (!c.info.durable) started.set(c.id, c);
        }
        return json({ sourceId: s.id, ids: r.sandboxes.map((c) => c.id), errors: r.errors, freezeMs: r.freezeMs });
      } catch (e) {
        return failure(e);
      }
    },
  );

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
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        return json(await (await sandbox(a.sandboxId)).check());
      } catch (e) {
        return failure(e);
      }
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
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        return json(await (await sandbox(a.sandboxId)).report());
      } catch (e) {
        return failure(e);
      }
    },
  );

  // What create_sandbox and create_sandboxes take, and the create options they make.
  const createShape = {
    name: z.string().optional(),
    idempotencyKey: z
      .string()
      .max(255)
      .optional()
      .describe("A key you make up (a UUID is good) to make a retry safe: if the first call worked, the same key returns that answer instead of starting a second sandbox. Kept 24 hours. Use it when a call timed out and you are trying again"),
    template: z.string().optional().describe("base (default), or one of ours: minimal, code-interpreter, browser, desktop, coding-agent, fullstack-js, go, rust, postgres, github-runner, github-runner-slim, github-runner-full, agent-frameworks, documents, browser-agent, mcp-toolbox, reverse-engineering, docker (Docker Engine and Compose, already running), ubuntu (Ubuntu 24.04; the rest are Debian). Or one of your own by name or id (see list_templates). reverse-engineering (REA and Ghidra, to take apart a program safely) starts with only the AI providers' APIs allowed unless you pass egress"),
    cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional().describe("vCPUs; the plan sets the maximum"),
    memoryMb: z.number().int().optional().describe("Memory in MB, a multiple of 256 from 1024 (default 2048; less is raised to 1024)"),
    diskGb: z.union([z.literal(8), z.literal(16), z.literal(32)]).optional().describe("Disk in GB: 8 (default), 16 or 32. Ask for 16 or more for CI jobs, Docker images or big datasets (a CI runner has 14 GB free). Bigger disks need a card on file and don't start from a warm spare, so they take a few seconds longer. Standard and performance only"),
    cpuClass: z.enum(["eco", "standard", "performance"]).optional().describe("eco (default; shared vCPUs, lowest price; \"standard\" is the old name for it) or performance (faster vCPUs, needs a card on file); the plan decides which you can use"),
    timeoutSec: z
      .number()
      .int()
      .refine((n) => n === 0 || n >= 10, "0, or at least 10")
      .optional()
      .describe("Session length in seconds (default 1800). 0 is no time limit: it runs until destroyed or paused (plans with a card; Free allows up to an hour)"),
    region: z.string().optional().describe("Region code, e.g. us-virginia or eu-frankfurt"),
    egress: z.enum(["deny", "allowlist", "open"]).optional().describe("Network mode. Left out: your organization's default network from the Policies page"),
    allow: z.array(z.string()).optional().describe("Domains, IPs or CIDR ranges to allow (allowlist mode)"),
    snapshotId: z.string().optional().describe("Start with this snapshot's files"),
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
    secretBudgets: z
      .record(z.string(), z.object({ requests: z.number().int().min(1).optional(), usd: z.number().min(0.01).optional() }))
      .optional()
      .describe("Tighter limits for this sandbox's secrets, by name, e.g. {\"OPENAI_KEY\": {\"requests\": 200, \"usd\": 2}}. Can only lower a secret's own budget; calls past it are refused"),
    ephemeral: z
      .boolean()
      .optional()
      .describe(
        "Sandboxes are saved by default: files kept through pauses and the time limit, kept until you delete the sandbox on a paid plan, deleted after 7 days unused on Free (a snapshot keeps them longer). true = a throwaway sandbox, deleted when it stops or when this server exits",
      ),
  };
  type CreateArgs = { [K in keyof typeof createShape]: z.infer<(typeof createShape)[K]> };
  const createOptions = (a: CreateArgs) => ({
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
    timeoutSec: a.timeoutSec ?? defaults.timeoutSec,
    region: a.region,
    snapshotId: a.snapshotId,
    ...(a.browserLogin ? { browserLogin: a.browserLogin } : {}),
    ...(a.browser ? { browser: a.browser } : {}),
    ...(a.ephemeral ? { ephemeral: true } : {}),
    egress: a.egress || a.allow ? { mode: a.egress ?? "allowlist", allow: a.allow } : defaults.egress,
  });

  server.registerTool(
    "create_sandbox",
    {
      title: "Start a sandbox",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description: "Starts a new sandbox and makes it the current one. Returns its id and settings.",
      inputSchema: createShape,
    },
    async (a) => {
      try {
        const s = await qr().create({ ...createOptions(a), metadata: startedBy() });
        if (!s.info.durable) started.set(s.id, s);
        known.set(s.id, s);
        await setCurrent(s.id);
        const i = s.info;
        return json(sandboxView(i));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_sandboxes",
    {
      title: "List sandboxes",
      description: "Lists the organization's sandboxes, newest first: running and paused ones unless you ask for another status. Up to 20 by default.",
      inputSchema: {
        status: z.enum(["running", "paused", "stopped", "all"]).optional().describe("Default: running and paused"),
        limit: z.number().int().min(1).max(100).optional().describe("Default 20"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const limit = a.limit ?? 20;
        const rows = a.status && a.status !== "all" ? await qr().list(a.status) : await qr().list();
        const live = a.status ? rows : rows.filter((s) => s.status !== "stopped" && s.status !== "error");
        const cur = await load();
        return json({
          sandboxes: live.slice(0, limit).map((s) => ({ id: s.id, name: s.name, status: s.status, region: s.region, createdAt: s.createdAt, current: s.id === cur || undefined })),
          shown: Math.min(limit, live.length),
          total: live.length,
          note: live.length > limit ? `${live.length - limit} more; raise limit to see them` : undefined,
        });
      } catch (e) {
        return failure(e);
      }
    },
  );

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
      try {
        // A batch takes no first command, even one set in this server's defaults.
        const { run: _run, ...opts } = createOptions(a);
        const r = await qr().createMany(a.count, { ...opts, metadata: { ...a.metadata, ...startedBy() } });
        for (const s of r.sandboxes) {
          if (!s.info.durable) started.set(s.id, s);
          known.set(s.id, s);
        }
        return json({
          started: r.sandboxes.length,
          sandboxes: r.sandboxes.map((s) => ({ id: s.id, name: s.info.name ?? undefined, status: s.info.status, region: s.info.region })),
          failed: r.failed,
        });
      } catch (e) {
        return failure(e);
      }
    },
  );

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
      try {
        if (!a.ids?.length && !(a.metadata && Object.keys(a.metadata).length))
          return text("Give ids, metadata or both. This never destroys every sandbox.", true);
        const r = await qr().destroyMany({ ids: a.ids?.length ? a.ids : undefined, metadata: a.metadata && Object.keys(a.metadata).length ? a.metadata : undefined });
        for (const id of r.destroyed) {
          started.delete(id);
          known.delete(id);
          if (current === id) await setCurrent(undefined);
        }
        return json({ ...r, note: r.more ? "More sandboxes match; call again with the same metadata." : undefined });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "run_command",
    {
      title: "Run a shell command",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Runs a shell command in the sandbox and returns exit code, stdout and stderr. Use background: true for servers and other long-running programs; read them later with get_command.",
      inputSchema: {
        sandboxId: sid,
        command: z.string(),
        cwd: z.string().optional(),
        timeoutSeconds: z.number().int().min(1).max(3600).optional().describe("Default 60; over 300 streams the output"),
        background: z.boolean().optional().describe("Start it and return at once with an executionId"),
        stdin: z.string().optional().describe("Text sent to the command's stdin"),
        idempotencyKey: z.string().max(255).optional().describe("A key you make up so a retry after a timeout returns the first answer instead of running the command again (not for background commands). Kept 24 hours"),
      },
    },
    async (a) => {
      try {
        const s = await sandbox(a.sandboxId);
        if (a.background) {
          const p = await s.spawn(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : 0, waitForApproval: false });
          return json({ sandboxId: s.id, ...execView(p.execution), note: p.execution.status === "running" ? "Running in the background. Read its output with get_command." : undefined });
        }
        const e = await s.exec(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : undefined, waitForApproval: false, idempotencyKey: a.idempotencyKey });
        return json({ sandboxId: s.id, ...execView(e) });
      } catch (e) {
        return failure(e);
      }
    },
  );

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
      try {
        const e = await qr().execution(a.executionId);
        if (e.status === "running" && e.cmd) {
          const r = await qr().request<{ stdout: string; stderr: string; done: boolean; exitCode: number | null }>(
            "GET",
            `/executions/${encodeURIComponent(e.id)}/output?out=0&err=0&wait=${(a.waitSeconds ?? 0) * 1000}`,
          );
          return json({ status: r.done ? "completed" : "running", exitCode: r.exitCode, stdout: clip(r.stdout), stderr: clip(r.stderr), executionId: e.id });
        }
        return json(execView(e));
      } catch (e) {
        return failure(e);
      }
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
      try {
        const id = encodeURIComponent(a.executionId);
        let e = await qr().request<Execution>("POST", `/executions/${id}/kill`, { signal: "TERM" });
        for (let i = 0; i < 10 && e.status === "running"; i++) {
          await new Promise((r) => setTimeout(r, 1000));
          e = await qr().execution(a.executionId);
        }
        if (e.status === "running")
          return json({ status: "stopping", signal: "TERM", executionId: e.id, note: "Signal sent; it hasn't ended yet. Check with get_command." });
        return json({ ...execView(e), signal: "TERM" });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "run_code",
    {
      title: "Run Python",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Runs Python in a notebook-style kernel in the sandbox. Variables, imports and loaded data persist between calls. Returns printed output, the last expression's value and any error. Figures from matplotlib come back as images.",
      inputSchema: { sandboxId: sid, code: z.string() },
    },
    async (a) => {
      try {
        const s = await sandbox(a.sandboxId);
        const r = await s.runCode(a.code, { waitForApproval: false });
        if (r.execution.status === "pending_approval") return json({ sandboxId: s.id, ...execView(r.execution) });
        const content: ({ type: "text"; text: string } | { type: "image"; data: string; mimeType: string })[] = [];
        const parts: string[] = [];
        if (r.stdout) parts.push(clip(r.stdout));
        if (r.stderr) parts.push(`[stderr]\n${clip(r.stderr)}`);
        for (const x of r.results) if (!x.png) parts.push(`[result]\n${clip(x.text)}`);
        if (r.error) parts.push(`[error]\n${clip(r.error.traceback || `${r.error.name}: ${r.error.value}`)}`);
        content.push({ type: "text", text: parts.join("\n") || "(no output)" });
        for (const x of r.results) if (x.png) content.push({ type: "image", data: x.png, mimeType: "image/png" });
        return { content, ...(r.error ? { isError: true } : {}) };
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "read_file",
    { title: "Read a file", description: "Reads a text file from the sandbox.", inputSchema: { sandboxId: sid, path: z.string() }, annotations: { readOnlyHint: true } },
    async (a) => {
      try {
        return text(clip(await (await sandbox(a.sandboxId)).files.readText(a.path)));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "write_file",
    { title: "Write a file", description: "Creates or replaces a text file in the sandbox.", inputSchema: { sandboxId: sid, path: z.string(), content: z.string() }, annotations: { readOnlyHint: false, destructiveHint: true } },
    async (a) => {
      try {
        const r = await (await sandbox(a.sandboxId)).files.write(a.path, a.content);
        return text(`Wrote ${r.bytes} bytes to ${r.path}`);
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_files",
    { title: "List a folder", description: "Lists a folder in the sandbox (the home folder by default).", inputSchema: { sandboxId: sid, path: z.string().optional() }, annotations: { readOnlyHint: true } },
    async (a) => {
      try {
        const r = await (await sandbox(a.sandboxId)).files.list(a.path);
        return text(r.entries.map((e) => `${e.type}\t${e.size}\t${e.path}`).join("\n") || "(empty)");
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "open_editor",
    {
      title: "Open the code editor",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Opens a code editor for the sandbox in the browser: its files, an editor, terminals, a Run button and a preview of the app. Give the url to the person you work for so they can watch the files change as you work and step in. The link signs a browser in and includes a terminal, so give it only to that person. If the answer is pending_approval, a person must approve it first; then call again with executionId.",
      inputSchema: { sandboxId: sid, executionId: z.string().optional().describe("The approved start's execution id, from an earlier pending_approval answer") },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).openEditor(a.executionId ? { executionId: a.executionId } : {}));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "expose_port",
    {
      title: "Share a web server",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Gives a port a readable preview address (https://<name>-<6 characters>.quietrobot.dev). Private (default): give people shareUrl, a short link that signs a browser in and lands on the clean address. Public: anyone with the URL. Set name to pick the words of the address, and expiresIn or expiresAt to have it stop answering then. Start the server first, bound to 0.0.0.0.",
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
      try {
        if (a.expiresIn !== undefined && a.expiresAt !== undefined) return text("Error: give expiresIn or expiresAt, not both", true);
        const p = await (await sandbox(a.sandboxId)).ports.expose(a.port, a.public ? "public" : "private", { expiresIn: a.expiresIn, expiresAt: a.expiresAt, name: a.name });
        // A private port's shareUrl is the link to give people; url alone asks them to sign in.
        return json({ shareUrl: p.shareUrl ?? undefined, url: p.url, access: p.access, expiresAt: p.expiresAt ?? undefined });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "snapshot_sandbox",
    { title: "Save a snapshot", description: "Saves a copy of the sandbox's files. Start new sandboxes from it, or rewind to it.", inputSchema: { sandboxId: sid, name: z.string().optional() }, annotations: { readOnlyHint: false, destructiveHint: false } },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).snapshot(a.name));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "fill_login",
    {
      title: "Sign in with a saved login",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Types a saved login's username, password and current two-step code into the sandbox's Quiet Robot Agent Browser and presses Enter, so you can sign in without ever seeing them. Open the site's sign-in page first: it types only into an https page of the login's own sites (wrong_site otherwise). Sites that ask for the username, the password and the code on separate pages need one call per page. list_browser_logins shows which logins have a password or two-step code saved.",
      inputSchema: {
        sandboxId: sid,
        login: z.string().describe("The saved login's name"),
        submit: z.boolean().optional().describe("Press Enter after the last field (default true)"),
      },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).fillLogin(a.login, a.submit === undefined ? {} : { submit: a.submit }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "fill_card",
    {
      title: "Type a card into the checkout page",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Types a Privacy card's number, expiry and security code into the checkout page open in the sandbox's Quiet Robot Agent Browser, so you can pay without ever seeing the number. The saved Privacy key's spending rules decide first: a small card goes, a bigger one waits for a person (approval_required: send the same call again after they approve), an unlimited or too large one is refused. It types only into an https page (sites narrows it to given hosts) and shows the fields as dots. Open the payment step first (no_card_fields otherwise).",
      inputSchema: {
        sandboxId: sid,
        secret: z.string().describe("The saved Privacy key's name"),
        card: z.string().describe("The card's token"),
        sites: z.array(z.string()).optional().describe("Only type into a page on one of these hosts"),
        submit: z.boolean().optional().describe("Press Enter after the last field (default false)"),
      },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).fillCard(a.secret, a.card, { ...(a.sites ? { sites: a.sites } : {}), ...(a.submit === undefined ? {} : { submit: a.submit }) }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "browser_look",
    {
      title: "Read the browser's page",
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: true },
      description:
        "Reads the page open in the sandbox's Quiet Robot Agent Browser as text: one numbered line for each thing you can act on (`[12] button \"Save\"`), headings, text, and a `*` on what is new since your last look. Password, card and code fields show only dots. Use the numbers with browser_act. Safer and cheaper than raw DevTools access, which can reveal passwords, secrets and card details.",
      inputSchema: {
        sandboxId: sid,
        maxChars: z.number().int().min(200).max(200000).optional().describe("Size of the snapshot (default 3000)"),
        all: z.boolean().optional().describe("Mark nothing as new"),
      },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).browserLook({ ...(a.maxChars ? { maxChars: a.maxChars } : {}), ...(a.all ? { all: true } : {}) }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "browser_act",
    {
      title: "Act on the browser's page",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Does one thing on the page open in the sandbox's Quiet Robot Agent Browser, then answers a one-line result (navigated, page changed, no change) and the new page, so you rarely need browser_look in between. Actions: go (url), back, click (id), type (id, text), press (key), select (id, option), scroll (direction), wait (ms). ids are the numbers from browser_look. Typing into a password, card or code field is refused: use fill_login and fill_card, which never show you the value.",
      inputSchema: {
        sandboxId: sid,
        action: z.enum(["go", "back", "click", "type", "press", "select", "scroll", "wait"]),
        url: z.string().optional().describe("For go: an http or https address"),
        id: z.number().int().optional().describe("For click, type and select: the number in front of a line of the page"),
        text: z.string().optional().describe("For type"),
        key: z.enum(["Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space", "PageDown", "PageUp", "Home", "End"]).optional().describe("For press"),
        option: z.string().optional().describe("For select: the option's text or value"),
        direction: z.enum(["up", "down"]).optional().describe("For scroll"),
        ms: z.number().int().min(0).max(30000).optional().describe("For wait"),
      },
    },
    async (a) => {
      try {
        const { sandboxId: _s, ...body } = a;
        // The API checks every field of the chosen action; the SDK type is for callers.
        return json(await (await sandbox(a.sandboxId)).browserAct(body as never));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "ask_for_help",
    {
      title: "Ask a person for help with the browser",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "When the sandbox's Quiet Robot Agent Browser meets a CAPTCHA, a sign-in step or anything else only a person should do, ask for help instead of trying to get around it. The people who get approval emails are told; one opens the live view, takes control, does it, hands back and presses Done. Returns the request at once (status open); then call check_help with its id to wait. Asking again while one is open returns the open one. A request nobody answers expires after 30 minutes.",
      inputSchema: {
        sandboxId: sid,
        reason: z.enum(["captcha", "sign_in", "code", "other"]).optional().describe("What it's stuck on (default captcha)"),
        message: z.string().max(500).optional().describe("A short note for the person"),
        url: z.string().optional().describe("The page it's stuck on (the email shows only its host)"),
      },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).askForHelp({ reason: a.reason, message: a.message, url: a.url, waitMs: 0 }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "check_help",
    {
      title: "Wait for a person's help",
      annotations: { readOnlyHint: true },
      description:
        "Waits up to 55 seconds for a person to finish a help request from ask_for_help, and returns it. status done: carry on (the page is past the check; read their note). open: call again. cancelled or expired: nobody helped, so stop or try another way.",
      inputSchema: { sandboxId: sid, helpId: z.string().describe("The id ask_for_help returned"), waitSeconds: z.number().int().min(0).max(55).optional().describe("Default 55") },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).help(a.helpId, a.waitSeconds ?? 55));
      } catch (e) {
        return failure(e);
      }
    },
  );

  const itemsSchema = z
    .array(z.object({ name: z.string().max(200), quantity: z.number().int().min(1).optional(), priceCents: z.number().int().min(0).optional() }))
    .min(1)
    .max(50)
    .describe("What is in the cart");

  server.registerTool(
    "request_purchase",
    {
      title: "Ask before buying something",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "Call this at a checkout BEFORE pressing Pay, with the cart and the total. The sandbox's budget answers at once: status approved (you may pay), pending (a person is deciding on the Approvals page, where they see the cart and your screenshot: call check_purchase to wait) or blocked (over the limit or a site you may not buy from: don't buy). With no budget set, every purchase asks. Only pay when status is approved, and pay no more than totalCents. Never put a card number anywhere in the request: it is refused. After paying, call purchase_receipt.",
      inputSchema: {
        sandboxId: sid,
        url: z.string().describe("The checkout page"),
        items: itemsSchema,
        totalCents: z.number().int().min(0).describe("The total you are about to pay, in cents (1999 is $19.99)"),
        currency: z.string().length(3).optional().describe("Default USD"),
        merchant: z.string().max(100).optional(),
        note: z.string().max(500).optional().describe("Why you are buying this"),
        screenshot: z.string().optional().describe("A base64 PNG, JPEG or WebP of the checkout page, up to about 500 KB"),
      },
    },
    async (a) => {
      try {
        const { sandboxId, ...rest } = a;
        return json(await (await sandbox(sandboxId)).requestPurchase({ ...rest, waitMs: 0 }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "check_purchase",
    {
      title: "Wait for a person to decide a purchase",
      annotations: { readOnlyHint: true },
      description:
        "Waits up to 55 seconds for a person to approve or deny a purchase from request_purchase, and returns it. status approved: you may pay (within an hour, no more than totalCents). pending: call again. denied, blocked, cancelled or expired: don't buy.",
      inputSchema: { sandboxId: sid, purchaseId: z.string().describe("The id request_purchase returned"), waitSeconds: z.number().int().min(0).max(55).optional().describe("Default 55") },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).purchase(a.purchaseId, a.waitSeconds ?? 55));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "purchase_receipt",
    {
      title: "Record what was bought",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "After checkout, record the order number, the total actually charged and the last four digits of the card (nothing more: never the number). Only an approved purchase takes a receipt, once. A total over what was approved is flagged and a person is emailed. If you decided not to buy after all, pass cancel true instead.",
      inputSchema: {
        sandboxId: sid,
        purchaseId: z.string(),
        totalCents: z.number().int().min(0).optional().describe("What was charged, in cents (required unless cancel)"),
        currency: z.string().length(3).optional(),
        orderId: z.string().max(120).optional(),
        last4: z.string().regex(/^\d{4}$/).optional(),
        confirmationUrl: z.string().optional(),
        note: z.string().max(500).optional(),
        cancel: z.boolean().optional().describe("Cancel the purchase instead of recording a receipt"),
      },
    },
    async (a) => {
      try {
        const sbx = await sandbox(a.sandboxId);
        if (a.cancel) return json(await sbx.cancelPurchase(a.purchaseId));
        if (a.totalCents === undefined) return failure(new Error("totalCents is what was charged, in cents"));
        const { sandboxId: _s, purchaseId, cancel: _c, ...receipt } = a;
        return json(await sbx.purchaseReceipt(purchaseId, { ...receipt, totalCents: a.totalCents }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "browser_budget",
    {
      title: "See or tighten what the browser may buy",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "Shows what this sandbox's browser may buy and what it has spent. Pass any of limitCents, autoUnderCents, merchants or otherMerchants to set it: a key can only tighten a budget (a lower limit, a lower no-approval amount, fewer sites), so an agent can't raise its own. People loosen it on the dashboard.",
      inputSchema: {
        sandboxId: sid,
        limitCents: z.number().int().min(0).nullable().optional().describe("The most the session may spend in all"),
        autoUnderCents: z.number().int().min(0).nullable().optional().describe("Purchases at or under this need no approval"),
        merchants: z.array(z.string()).max(100).optional().describe("Sites it may buy from, such as shop.example.com"),
        otherMerchants: z.enum(["ask", "block"]).optional().describe("What any other site gets"),
      },
    },
    async (a) => {
      try {
        const { sandboxId, ...b } = a;
        const sbx = await sandbox(sandboxId);
        return json(Object.keys(b).length ? await sbx.setBrowserBudget(b) : await sbx.browserBudget());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "solve_captcha",
    {
      title: "Solve a CAPTCHA with your own solving account",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Asks the organization's own CAPTCHA-solving account (CapSolver or 2Captcha, set by an owner or admin on the dashboard) to solve one CAPTCHA the browser can't pass, and waits for the answer. The token comes once: put it in the page's response field. It is off unless an owner or admin turned it on, is refused on sign-in and payment pages and for a browser signed with Quiet Robot's agent identity, and each sandbox has a limit. When it is off or refused, use ask_for_help so a person does it.",
      inputSchema: {
        sandboxId: sid,
        kind: z.enum(["recaptcha_v2", "hcaptcha", "turnstile"]).describe("The kind of CAPTCHA"),
        siteKey: z.string().describe("The page's public site key"),
        url: z.string().describe("The address of the page that shows the CAPTCHA"),
      },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).solveCaptcha({ kind: a.kind, siteKey: a.siteKey, url: a.url }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "browser_identity",
    {
      title: "Check the browser's identity is consistent",
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
      description:
        "Shows what the sandbox's browser presents (time zone, language, screen, mode) against where its traffic leaves, and whatever disagrees. Sites compare these, so a browser that says Berlin and arrives from Quebec reads as a script. Read only.",
      inputSchema: { sandboxId: sid },
    },
    async (a) => {
      try {
        return json(await (await sandbox(a.sandboxId)).browserIdentity());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_browser_logins",
    {
      title: "List saved logins",
      description:
        "Lists the organization's saved logins for the Quiet Robot Agent Browser: websites a person has signed in to once. Pass a name as create_sandbox's browserLogin (with template browser-agent) and the browser starts signed in. People add and replace logins on the dashboard's Saved logins page; an agent can't read the passwords or cookies.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        const rows = await qr().browserLogins.list();
        return json({
          logins: rows.map((l) => ({ name: l.name, sites: l.sites, signedIn: l.signedIn, canFill: !!(l.vault?.hasPassword || l.vault?.hasTwoStep), savedAt: l.savedAt, lastUsedAt: l.lastUsedAt })),
          note: rows.some((l) => !l.signedIn) ? "Logins with signedIn false have never been saved: a person needs to sign in on the Saved logins page first" : undefined,
        });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_browser_proxies",
    {
      title: "List browser proxies",
      description:
        "Lists the organization's browser proxies: ways out for the Quiet Robot Agent Browser's traffic, like the team's own proxy or one in another country. Pass a name as create_sandbox's browser.proxy. People add them on the dashboard's Browser proxies page; their addresses and passwords are never shown.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        const rows = await qr().browserProxies.list();
        return json({ proxies: rows.map((p) => ({ name: p.name, country: p.country, lastUsedAt: p.lastUsedAt })) });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_volumes",
    {
      title: "List volumes",
      description:
        "Lists the organization's volumes: folders kept between sandboxes. mode exclusive is saved as an archive and held by one sandbox at a time; mode shared is a live folder many sandboxes mount at once (when offered). Attach one with create_sandbox's volumes.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        const vols = await qr().volumes.list();
        return json({ volumes: vols, total: vols.length });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "create_volume",
    {
      title: "Make a volume",
      description:
        "Makes an empty volume. mode exclusive (default) is held by one sandbox at a time. mode shared is a live folder many sandboxes mount at once; refused while shared volumes aren't offered. durability (shared only): peer (default, a write is on a second machine before fsync returns) or local (faster, lost with its host until the bucket copy catches up).",
      inputSchema: {
        name: z.string().describe("1 to 63 letters, digits, dots, dashes or underscores"),
        mode: z.enum(["exclusive", "shared"]).optional(),
        durability: z.enum(["peer", "local"]).optional().describe("Shared volumes only"),
      },
    },
    async (a) => {
      try {
        return json(await qr().volumes.create(a.name, { mode: a.mode, durability: a.durability }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_snapshots",
    {
      title: "List snapshots",
      description:
        "Lists the organization's saved snapshots, newest first, with their size and the sandbox each came from. Snapshots outlive their sandbox, so clean up the ones you no longer need with delete_snapshot.",
      inputSchema: {
        sandboxId: z.string().optional().describe("Only snapshots taken from this sandbox"),
        limit: z.number().int().min(1).max(100).optional().describe("Default 20"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const all = await qr().snapshots();
        const rows = a.sandboxId ? all.filter((x) => x.sourceSandboxId === a.sandboxId) : all;
        const limit = a.limit ?? 20;
        return json({
          snapshots: rows.slice(0, limit).map((x) => ({ id: x.id, name: x.name, status: x.status, sizeBytes: x.sizeBytes, sourceSandboxId: x.sourceSandboxId, createdAt: x.createdAt })),
          shown: Math.min(limit, rows.length),
          total: rows.length,
          note: rows.length > limit ? `${rows.length - limit} more; raise limit to see them` : undefined,
        });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "delete_snapshot",
    {
      title: "Delete a snapshot",
      description: "Deletes a saved snapshot for good. Sandboxes already started from it keep their files. Only delete snapshots you made or were asked to remove.",
      inputSchema: { snapshotId: z.string() },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => {
      try {
        const r = await qr().deleteSnapshot(a.snapshotId);
        return json({ deleted: true, id: r.id ?? a.snapshotId });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "resize_sandbox",
    {
      title: "Resize a sandbox",
      description:
        "Gives a sandbox more or fewer vCPUs, memory or disk, running or paused. It is copied at the new size and the original destroyed: the copy has a new id and the same files, but running processes stop. The copy becomes the current sandbox.",
      inputSchema: {
        sandboxId: sid,
        cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional(),
        memoryMb: z.number().int().optional(),
        diskGb: z.union([z.literal(8), z.literal(16), z.literal(32)]).optional().describe("Disk in GB: 8, 16 or 32"),
        cpuClass: z.enum(["eco", "standard", "performance"]).optional(),
      },
      annotations: { destructiveHint: true },
    },
    async (a) => {
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        const s = await sandbox(a.sandboxId);
        const copy = await s.resize({ cpus: a.cpus, memoryMb: a.memoryMb, cpuClass: a.cpuClass, ...(a.diskGb ? { diskGb: a.diskGb } : {}) });
        const wasOurs = started.delete(s.id);
        known.delete(s.id);
        if (wasOurs) started.set(copy.id, copy);
        known.set(copy.id, copy);
        await setCurrent(copy.id);
        return json({ previousId: s.id, id: copy.id, status: copy.info.status, cpus: copy.info.cpus, memoryMb: copy.info.memoryMb, diskGb: copy.info.diskGb, cpuClass: copy.info.cpuClass });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "rewind_sandbox",
    {
      title: "Rewind to a snapshot",
      annotations: { readOnlyHint: false, destructiveHint: true },
      description:
        "Puts the sandbox's files back as they were in a snapshot (the latest by default). Useful to undo a failed attempt. Running programs keep running, except template services such as Postgres, which are stopped for the rewind and started again.",
      inputSchema: { sandboxId: sid, snapshotId: z.string().optional(), saveCurrent: z.boolean().optional() },
    },
    async (a) => {
      try {
        const r = await (await sandbox(a.sandboxId)).rewind({ snapshotId: a.snapshotId, saveCurrent: a.saveCurrent });
        return json({ sandboxId: r.sandbox.id, snapshotId: a.snapshotId ?? "latest", status: r.sandbox.status, savedSnapshot: r.savedSnapshot?.id, restarted: r.restarted, warnings: r.warnings });
      } catch (e) {
        return failure(e);
      }
    },
  );

  for (const [name, title, act] of [
    ["pause_sandbox", "Pause a sandbox", "Freezes the sandbox (memory, files and processes kept); paused time isn't billed."],
    ["resume_sandbox", "Resume a sandbox", "Resumes a paused sandbox."],
    ["destroy_sandbox", "Destroy a sandbox", "Stops the sandbox and deletes it. Its files are gone unless snapshotted."],
  ] as const) {
    server.registerTool(name, { title, description: act, inputSchema: { sandboxId: sid }, annotations: name === "destroy_sandbox" ? { readOnlyHint: false, destructiveHint: true } : { readOnlyHint: false, destructiveHint: false } }, async (a) => {
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        const s = await sandbox(a.sandboxId);
        const info = name === "pause_sandbox" ? await s.pause() : name === "resume_sandbox" ? await s.resume() : await s.destroy();
        if (name === "destroy_sandbox") {
          started.delete(s.id);
          known.delete(s.id);
          if (current === s.id) await setCurrent(undefined);
        }
        return json({ id: info.id, status: info.status });
      } catch (e) {
        return failure(e);
      }
    });
  }

  // -- Agent Playground: flows and runs ----------------------------------------
  //
  // A flow is steps that run in sandboxes, the arrows between them and the
  // guards that stop a run. The flow JSON is the same document the
  // playground's JSON editor shows: {name, graph, guards, layout?}. Runs check
  // the plan's sandboxes at once and the organization's Policies on the server.

  const flowDoc = z
    .object({
      name: z.string().optional(),
      graph: z.record(z.string(), z.unknown()).describe("{start, nodes: [{id, kind, ...}], edges: [{from, to, when?}], template?, secrets?, policy?, files?, instructions?} (files: the flow's input files, path to text, written into the sandbox before the first step)"),
      guards: z.object({ maxLoops: z.number().int().optional(), timeSec: z.number().int().optional(), budgetUsd: z.number().optional(), waitSec: z.number().int().optional() }).optional(),
      layout: z.record(z.string(), z.object({ x: z.number(), y: z.number() })).optional(),
    })
    .passthrough();
  const flowHelp =
    "Step kinds: run {cmd}, code {code, lang: python|node|bash}, model {prompt, output: text|json|decision, choices?}, agent {goal, done?, maxTurns?, maxUsd?, tools?: Bash|Read|Write|Edit|Grep|Glob|TodoWrite by default; opt in to AskUser|WebFetch|WebSearch|Browser|Notify, permissionMode?: auto|acceptEdits|ask, apps?: ids from graph.apps (outside apps: remote MCP servers called with a saved key), appsReadOnly?: of those apps, the ones it may only look in (read-only tools only; one connection per account)}, " +
    "branch {question: the condition in plain words, like \"the tests passed\" (add from: <step id> to answer it by that step's result, no AI; otherwise Claude answers Yes or No with key), or cmd: a check whose exit code picks the pass or fail arrow; cmd with choices (2-6) is a Switch: its last line picks the arrow choice:<label>}, " +
    "agent doneIf: a plain-words check instead of done; retries (1-5) and retryDelaySec on run, code, model and agent steps; backupModel on Claude model and agent steps (or graph.backupModel for all): another Claude model that answers when the step's model is busy, down, not found or slow, at its own prices (none turns the flow's off for a step; get_run's steps[].backup says when it answered); graph.instructions: a brief for every agent and model step, like a CLAUDE.md; approval (Ask a person) {ask, reply?: approve (default) | edit (draft: text the person changes, may use references) | answer (choices?: buttons, each its own choice:<label> arrow); what they approved or answered is the output}, wait {seconds (up to 604800) or until: an ISO date}, team {members}, fanout {count or items: a file listing items, cmd (QR_INDEX/QR_ITEM), template?, parallel?, collect?}, fork {lanes}, judge {metric, best: min|max}, merge {} (waits for every branch into it, then runs once; new flows set waitForAll: true on the joining step instead), any step: waitForAll: true (runs once, after every branch with an arrow into it has finished), http {url, method?, headers?, body?, key?, keyHeader?, out?}, notify {message, title?, to?: admins|everyone}, end {result?, status?: done|failed} (reaching an end finishes the run). Commands, scripts, http, notify and end may use {{steps.<id>.output|status|choice}}, {{run.loop}}, {{trigger}} (in commands they become env vars like $QR_STEP_<ID>_OUTPUT). " +
    "graph.values {<name>: starting text} (up to 20): flow values any step sets with set {<name>: text, references filled in} when it passes and any step reads as {{values.<name>}} ($QR_VALUE_<NAME> in a command). " +
    "flow {flow: a saved flow's id, version?, input?: what it reads as {{trigger}}, maxUsd?} (Use another flow: runs it as one step in this run's sandbox; its Output's result is this step's output; a flow can't use itself, nesting stops at 3 deep), " +
    "agent subagents?: [{name, description, instructions, tools?, model?, maxTurns?, maxUsd?, skills?}] (helpers it hands work to with its Task tool, same sandbox, one at a time; their spend counts toward its maxUsd), agent skills?: names from graph.skills: [{name, description, instructions, files?}] (it loads one with its Skill tool; files land in .skills/<name>/), " +
    "Arrows: {from, to, when: pass (default) | fail | always | choice:<label>}; an arrow back to an earlier step makes a loop. " +
    "graph.sandbox {cpuClass?: eco|performance, cpus?, memoryMb?, region?, env?: plain variables (never keys), volumes?: [{name, path}] kept between runs, snapshotId?, keep?: true to leave the main sandbox paused with its files after the run instead of deleting it}: the size, region and env of every sandbox the run makes (volumes, snapshotId and keep go to the main one); left out, Standard with 1 vCPU and 2 GB. A fanout may set size {cpuClass, cpus, memoryMb} for each new sandbox; a fork with lanesFrom: new may set laneTemplates {<lane>: template} and laneSizes {<lane>: {cpus, memoryMb}}. Sizes are within the plan's. " +
    "graph.sandboxes {<Name>: {template?, cpuClass?, cpus?, memoryMb?, region?, env?, volumes?, snapshotId?, keep?, start?: step|run, service?: {cmd, port?, ready?}, ports?: [port]}}: up to 10 more named sandboxes in the same run, each with its own size and settings; a step works in one with sandbox: <Name>, and steps in different sandboxes run side by side. A sandbox with ports starts with the run, and the other sandboxes' commands get QR_<NAME>_URL and QR_<NAME>_TOKEN (send it as the X-QR-Preview-Token header) to reach it. " +
    "Guards: maxLoops (1-50), timeSec (10-3600, working time only), budgetUsd (0.01-5), waitSec (60-604800, time waiting for people). Model and agent steps need their key's secret name in graph.secrets. " +
    "The full JSON Schema is at GET /api/v1/flows/schema.";

  const runView = (r: Run) => ({
    id: r.id,
    name: r.name,
    status: r.status,
    flowId: r.flowId,
    flowVersion: r.flowVersion,
    loops: r.loops,
    costUsd: r.costUsd,
    elapsedSec: r.elapsedSec,
    // Time spent waiting for people, not counted in elapsedSec.
    waitedSec: r.waitedSec || undefined,
    // What its Output step handed back.
    result: r.result ?? undefined,
    values: r.values ?? undefined,
    stopReason: r.stopReason,
    error: r.error,
    guards: r.guards,
    steps: (r.steps ?? []).map((st) => ({ node: st.node, label: st.label, status: st.status, message: st.message, choice: st.choice ?? undefined, output: st.output ? clip(st.output).slice(-2000) : undefined })),
    // Once it has ended: its last output and the files it wrote, each file's text cut to 4,000 characters (get_run_file has more).
    results: r.results
      ? { ...r.results, output: r.results.output ? { ...r.results.output, text: clip(r.results.output.text).slice(-2000) } : null, files: r.results.files.map((f) => ({ ...f, text: f.text === null ? null : clip(f.text).slice(0, 4000), cut: f.cut || (f.text?.length ?? 0) > 4000 })) }
      : undefined,
  });

  server.registerTool(
    "list_agents",
    {
      title: "List Playground agents",
      description:
        "The organization's agents: its saved Agent Playground flows with at least one agent step, newest change first. " +
        "Each has its purpose (its main agent's goal), the skills, helper agents and apps it uses, how many places it waits for a person, " +
        "whether memory is on, how many memory changes wait for a person (send the person to the flow's Memory panel; get_flow_memory shows them), and its last run. " +
        "An agent is a flow: read it with get_flow, change it with save_flow, run it with run_flow.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().agents.list());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_agent_library",
    {
      title: "List the Agents Library",
      description:
        "Ready-made agents to copy into the organization's flows, each with its purpose and what it uses (memory, skills, helper agents, apps, approvals). " +
        "Copy one with save_flow's agent; one with a recipe can also be saved as that recipe. Give id for one agent with its graph and guards.",
      inputSchema: { id: z.string().optional().describe("One Library agent's id, for its graph and guards") },
      annotations: { readOnlyHint: true },
    },
    async ({ id }) => {
      try {
        const c = qr();
        return json(id ? await c.agents.libraryAgent(id) : await c.agents.library());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_recipes",
    {
      title: "List Playground recipes",
      description: "Ready-made Agent Playground flows to start from, with their level (everyday: office work with no code; advanced: agents, evals and safety), whether they need a Claude key, their default guards, and links that open each one in a person's Playground builder (open, simulate, run; give these to the person). Save one with save_flow's recipe.",
      inputSchema: { level: z.enum(["everyday", "advanced"]).optional().describe("Only recipes of this level") },
      annotations: { readOnlyHint: true },
    },
    async ({ level }) => {
      try {
        return json((await qr().recipes.list({ level })).map((r) => ({ id: r.id, name: r.name, level: r.level, category: r.category, needsKey: r.needsKey, description: r.description, guards: r.guards, links: r.links })));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_flows",
    {
      title: "List Playground flows",
      description: "The organization's saved Agent Playground flows, newest change first: id, name, steps, and whether each can run (problem says why not).",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      try {
        return json(await qr().flows.list());
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_flow",
    {
      title: "Get a Playground flow",
      description: "A saved flow as flow JSON ({name, graph, guards, layout}), the same document the playground's JSON editor shows. Change it and pass it to save_flow. format yaml gives the same document as YAML, for a person who keeps flows in YAML files (save_flow and validate_flow take it back as yaml).",
      inputSchema: { flowId: z.string().describe("The flow's id (flw_...)"), format: z.enum(["json", "yaml"]).optional().describe("json (default) or yaml") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        if (a.format === "yaml") return text(await qr().flows.yaml.export(a.flowId));
        return json({ id: a.flowId, ...(await qr().flows.export(a.flowId)) });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_flow_memory",
    {
      title: "Read a Playground flow's memory",
      description:
        "A saved flow's memory: notes its agents keep between runs, like an AGENTS.md that grows (on when graph.memory is true). " +
        "Returns the memory, whether agents' updates are approved on their own, and the changes waiting for a person, each with its line diff (+ added, - removed). " +
        "Approving or rejecting a change is the person's: send them to the flow's Memory panel in the dashboard.",
      inputSchema: { flowId: z.string().describe("The flow's id (flw_...)") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const c = qr();
        const [memory, waiting] = await Promise.all([c.flows.memory(a.flowId), c.flows.memoryChanges(a.flowId, { status: "pending" })]);
        return json({ ...memory, waiting: waiting.map((w: { id: string; step: string | null; reason: string | null; runId: string | null; createdAt: string; diff: { op: string; text: string }[] }) => ({ id: w.id, step: w.step, reason: w.reason, runId: w.runId, createdAt: w.createdAt, diff: w.diff.filter((l) => l.op !== " ").map((l) => `${l.op} ${l.text}`).join("\n") })) });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "draft_flow",
    {
      title: "Draft a Playground flow from plain words",
      description:
        "Turns a plain-language request (\"every morning, summarize the news about our competitors and ask me before posting it\") into a flow, checked like any other. " +
        "Claude drafts it with the organization's own saved Claude key; it costs a few cents on that key. Returns the flow JSON, a one-line summary per step, and with save: true the new flow's id. " +
        "Show the person the summary, then change the flow with save_flow or run it with run_flow.",
      inputSchema: {
        description: z.string().min(8).max(2000).describe("What the flow should do, in plain words"),
        key: z.string().optional().describe("The saved secret to draft with (default: ANTHROPIC_API_KEY, else another Claude key)"),
        save: z.boolean().optional().describe("Also save it as a new flow"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        return json(await qr().flows.draft({ description: a.description, key: a.key, save: a.save }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "validate_flow",
    {
      title: "Check a Playground flow",
      description:
        "Checks a flow without saving or running it: the same checks as a run, the plan's sandboxes at once (Free runs 3), model keys, and which steps the organization's Policies will likely hold for a person. " +
        "Give flow (flow JSON), yaml (the same document as YAML text), flowId or recipe. Each problem says where it is (a step and a JSON path). " +
        "It refuses Merge steps that wait on each other in a circle (none could ever start) and names the arrows to remove; warnings include a loop with no way to finish. " +
        flowHelp,
      inputSchema: { flow: flowDoc.optional(), yaml: yamlDoc, flowId: z.string().optional(), recipe: z.string().optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const given = [a.flow, a.yaml, a.flowId, a.recipe].filter((x) => x !== undefined).length;
        if (given !== 1) return text("Give one of flow, yaml, flowId or recipe.", true);
        const v = a.yaml !== undefined ? await qr().flows.yaml.validate(a.yaml) : a.flow ? await qr().flows.validate(a.flow as unknown as FlowDocument) : a.flowId ? await qr().flows.validate({ flow: a.flowId }) : await qr().flows.validate({ recipe: a.recipe! });
        return json(v);
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "test_action_rules",
    {
      title: "Try a Playground flow's action rules",
      description:
        "Action rules are a flow's own if-then rules for what its AI agents may do, worked out by code before each tool call (so the same call always gets the same answer, whatever the model was told): ask holds the call for a person, block refuses it, allow lifts only the step's own ask mode (the organization's approval rules still apply). They live in graph.policy.rules, on paid plans. " +
        "This tries them on one call without saving or running anything, and works on every plan: give rules (the list), and call {tool, app?, args?}, like {tool: \"create_refund\", app: \"stripe\", args: {amount: 750}}. It answers allow, ask, block or none (no rule has a say), with the rule that decided. " +
        "A rule is {description, if, then: allow|ask|block, steps?: [agent step ids], examples?: {match?: [call], notMatch?: [call]}} (the examples are checked, and a rule that comes out differently is refused). A test is {tool: name or names}, {app: name or names}, {arg: path, <one of> is|in|contains|startsWith|endsWith|matches|over|under|atLeast|atMost|present: value} or {all: [tests]}, {any: [tests]}, {not: test}. arg paths use dots (lines.0.amount) and * for every item of a list. A value a rule can't read (an amount of \"call me\") holds the call for a person. Built-in tools: Bash {command}, Write {file_path, content}, Edit, Grep, Glob, WebFetch {url}, WebSearch, Browser, Notify; an app's tool is its own name with app set to the connection's id.",
      inputSchema: {
        rules: z.array(z.record(z.string(), z.unknown())).max(50).describe("The rules, as graph.policy.rules"),
        call: z.object({ tool: z.string(), app: z.string().optional(), args: z.record(z.string(), z.unknown()).optional() }).describe("The tool call to try"),
        step: z.string().optional().describe("An agent step's id: only the rules that cover it"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().flows.testRules({ rules: a.rules as unknown as ActionRule[], call: a.call, ...(a.step ? { step: a.step } : {}) }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "test_spend_rules",
    {
      title: "Try spending rules for a card key",
      description:
        "A saved key for a card service (Privacy.com) can carry spending rules, worked out by code so the same call always gets the same answer: a card or charge at or under autoUnder is allowed, over blockOver is refused, anything between waits for a person; a new merchant is asked about or blocked (newMerchants); turning a card back on and handing out a card's number wait for a person. Amounts are cents (5000 is $50). " +
        "This tries the rules on one thing without saving or sending anything, on every plan. Give rules {provider: \"privacy\", autoUnder?, blockOver?, newMerchants?: ask|block, knownMerchants?, cardTypes?, askToReveal?} and either event ({kind: card.create, amountCents, cardType} | {kind: card.raise, amountCents} | {kind: card.open} | {kind: card.reveal} | {kind: charge, amountCents, merchant}) or call ({method, path, body}: a call to api.privacy.com as the agent would make it, like POST /v1/cards {type: SINGLE_USE, spend_limit: 2500}). It answers allow, ask or block, with why. " +
        "An agent can't change these rules or approve a hold: owners and admins set them on the Secrets page and decide holds on the Approvals page.",
      inputSchema: {
        rules: z.record(z.string(), z.unknown()).describe("The spending rules, as a secret's spend"),
        event: z.record(z.string(), z.unknown()).optional().describe("One card action or charge"),
        call: z.object({ method: z.string(), path: z.string(), body: z.unknown().optional() }).optional().describe("Or a call to Privacy's API"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json(await qr().spend.test({ rules: a.rules as unknown as SpendRules, ...(a.event ? { event: a.event as unknown as SpendEvent } : {}), ...(a.call ? { call: a.call } : {}) }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "list_spend_holds",
    {
      title: "See card actions waiting for a person",
      description:
        "Lists the card actions and charges that the spending rules held for a person: making a card, raising a limit, turning a card back on, reading a card's number, or a charge at a new merchant. status: pending (default), approved, denied, used or expired. A held call is not sent. When a person approves it on the Approvals page, send the same call again within an hour and it goes through once. Only a person signed in to the dashboard can approve or deny, never an API key or an agent.",
      inputSchema: { status: z.enum(["pending", "approved", "denied", "used", "expired"]).optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        return json({ holds: await qr().spend.holds(a.status ?? "pending") });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "check_app",
    {
      title: "Check an app connection",
      description:
        "Opens a remote MCP server (an app connection for a Playground agent step, like Zapier, GitHub, Linear or Stripe) the way a run would, with a saved secret from the organization's Secrets as its key, and lists the tools an agent would get as mcp__<app id>__<tool>. Nothing is saved. " +
        "For Gmail send kind gmail, the Gmail address as account and the saved app password's name as key: it signs in for real and lists gmail_find_emails, gmail_read_email, gmail_create_draft and gmail_send_email. " +
        "Then add it to the flow's graph.apps and name its id in an agent step's apps. The secret must list the server's host under its allowed hosts (Gmail: imap.gmail.com and smtp.gmail.com).",
      inputSchema: {
        url: z.string().optional().describe("The MCP server's https address (not used for kind gmail)"),
        kind: z.enum(["gmail"]).optional().describe("gmail: Quiet Robot's own Gmail app, signed in with an app password"),
        account: z.string().optional().describe("kind gmail: the Gmail address"),
        key: z.string().optional().describe("A saved secret's name (not its value)"),
        header: z.string().optional().describe("Send the key in this header as it is, like X-API-Key (default Authorization: Bearer)"),
      },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => {
      try {
        return json(await qr().flows.checkApp({ url: a.url, key: a.key, header: a.header, kind: a.kind, account: a.account }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "save_flow",
    {
      title: "Save a Playground flow",
      description:
        "Saves flow JSON (flow, or yaml for the same document as YAML text) as a new flow, or over flowId (fields left out keep their value), or a new flow from a recipe or from a Library agent (list_agent_library). A flow may be saved as a draft that can't run yet: problem says why. " +
        "Run validate_flow first to see problems with their place. " +
        flowHelp,
      inputSchema: {
        flow: flowDoc.optional().describe("The flow JSON"),
        yaml: yamlDoc,
        flowId: z.string().optional().describe("Save over this flow instead of making a new one"),
        recipe: z.string().optional().describe("A recipe id (list_recipes), for a new flow"),
        agent: z.string().optional().describe("A Library agent's id (list_agent_library), for a new flow: a copy of it"),
        name: z.string().optional(),
      },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      try {
        const c = qr();
        if (a.recipe && (a.flow || a.yaml || a.flowId)) return text("Give a recipe for a new flow, or flow JSON: not both.", true);
        if (a.agent && (a.recipe || a.flow || a.yaml || a.flowId)) return text("Give a Library agent for a new flow on its own: not with a recipe or flow JSON.", true);
        if (a.agent) {
          const f = await c.agents.use(a.agent, { name: a.name });
          return json({ id: f.id, name: f.name, recipe: f.recipe ?? null, runnable: f.runnable, problem: f.problem, steps: f.graph.nodes.length, updatedAt: f.updatedAt });
        }
        if (a.flow && a.yaml !== undefined) return text("Give flow or yaml: not both.", true);
        if (a.yaml !== undefined) {
          let f = a.flowId ? await c.flows.yaml.update(a.flowId, a.yaml) : await c.flows.yaml.create(a.yaml);
          if (a.name) f = await c.flows.update(f.id, { name: a.name });
          return json({ id: f.id, name: f.name, runnable: f.runnable, problem: f.problem, steps: f.graph.nodes.length, updatedAt: f.updatedAt });
        }
        const doc = a.flow as unknown as FlowDocument | undefined;
        const f = a.recipe
          ? await c.flows.create({ recipe: a.recipe, name: a.name })
          : a.flowId
            ? await c.flows.update(a.flowId, { name: a.name ?? doc?.name, graph: doc?.graph, guards: doc?.guards, layout: doc?.layout })
            : doc
              ? await c.flows.create({ name: a.name ?? doc.name, graph: doc.graph, guards: doc.guards, layout: doc.layout })
              : null;
        if (!f) return text("Give flow JSON, a flowId with flow JSON, or a recipe.", true);
        return json({ id: f.id, name: f.name, runnable: f.runnable, problem: f.problem, steps: f.graph.nodes.length, updatedAt: f.updatedAt });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "run_flow",
    {
      title: "Run a Playground flow",
      description:
        "Runs a saved flow on real sandboxes. It stops itself at a guard (loops, time, spend), checked on the server; guards left out are the flow's. " +
        "Refused when the flow needs more sandboxes at once than the plan runs. A step the Policies hold waits for a person in the dashboard: never try to get around it. " +
        "Waits up to waitSec (default 60, at most 300) and returns the run; if it is still going, check it with get_run.",
      inputSchema: {
        flowId: z.string(),
        guards: z.object({ maxLoops: z.number().int().optional(), timeSec: z.number().int().optional(), budgetUsd: z.number().optional(), waitSec: z.number().int().optional() }).optional(),
        waitSec: z.number().int().min(0).max(300).optional(),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        const c = qr();
        const r = await c.flows.run(a.flowId, { guards: a.guards, metadata: startedBy() });
        const wait = (a.waitSec ?? 60) * 1000;
        if (!wait) return json(runView(r));
        try {
          return json(runView(await c.runs.wait(r.id, { timeoutMs: wait })));
        } catch (e) {
          if (e instanceof SandboxesError && e.code === "run_timeout") return json({ ...runView(await c.runs.get(r.id)), note: "Still going: check it with get_run." });
          throw e;
        }
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_run",
    {
      title: "Get a Playground run",
      description: "A run's status, loops, cost and each step (a step waiting for a person shows status waiting). Once it ends, results has its output, the files it wrote and its lasting result link (results.link.url): give that link to the person, never a localhost address. Give waitSec to wait up to that long (at most 300) for it to finish.",
      inputSchema: { runId: z.string(), waitSec: z.number().int().min(0).max(300).optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const c = qr();
        if (!a.waitSec) return json(runView(await c.runs.get(a.runId)));
        try {
          return json(runView(await c.runs.wait(a.runId, { timeoutMs: a.waitSec * 1000 })));
        } catch (e) {
          if (e instanceof SandboxesError && e.code === "run_timeout") return json({ ...runView(await c.runs.get(a.runId)), note: "Still going." });
          throw e;
        }
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_run_activity",
    {
      title: "Get everything a Playground run did",
      description:
        "The run's activity log, oldest first: each step starting and finishing, each turn an agent took, each command it ran, file it wrote or read, check it ran, and each time something waited for a person. " +
        "Read it to see why a run failed or what an agent actually did. Filter with kind (tool.call, check, agent.turn, step.finished, approval.waiting, ...), tone (fail shows only what went wrong) or step. A live run's log grows: ask again.",
      inputSchema: {
        runId: z.string(),
        tone: z.enum(["ok", "fail", "wait", "info"]).optional().describe("fail: only what went wrong. wait: only what waited for a person"),
        kind: z.array(z.enum(["run.started", "step.started", "step.finished", "agent.turn", "tool.call", "check", "approval.waiting", "run.finished"])).optional(),
        step: z.string().optional().describe("Only this step's id"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const r = await qr().runs.activity(a.runId, { tone: a.tone, kind: a.kind, step: a.step });
        return json({ ...r, events: r.events.map((e) => ({ ...e, detail: e.detail ? clip(e.detail).slice(-500) : null })) });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "get_run_file",
    {
      title: "Read a file a Playground run wrote",
      description:
        "The text of one file a finished run wrote or changed (get_run lists them under results.files, cut to 4,000 characters): up to the first 24 KB the run kept. " +
        "A binary file, or one past the first 8, has no text kept: start a sandbox from the step's checkpoint to get it.",
      inputSchema: { runId: z.string(), path: z.string().describe("The path as results.files lists it") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      try {
        const r = await qr().runs.get(a.runId);
        if (!r.results) return text("The run hasn't ended yet: its files are kept when it ends.", true);
        const f = r.results.files.find((x) => x.path === a.path.replace(/^\.\//, ""));
        if (!f) return text(`No file ${a.path} in this run's results. It wrote: ${r.results.files.map((x) => x.path).join(", ") || "nothing"}.`, true);
        if (f.text === null) return text(`${f.path} (${f.bytes} bytes) has no text kept: it is binary, or past the first 8 files.`, true);
        return text(f.cut ? `${f.text}\n\n[the first ${f.text.length} characters of ${f.bytes} bytes]` : f.text);
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "run_link",
    {
      title: "Turn a run's result link on or off",
      description:
        "A finished run keeps the files it wrote and serves them at a lasting result link (get_run: results.link.url, opening at results.link.entry, an HTML page, when there is one; all files as a zip at results.link.zipUrl). Anyone with the link can open it. " +
        "on: false turns the link off at once; on: true makes a new address. The link lasts as long as the run keeps its outputs: pin_run keeps it for good.",
      inputSchema: { runId: z.string(), on: z.boolean().describe("true: a new link. false: turn it off.") },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    async (a) => {
      try {
        return json(a.on ? await qr().runs.link(a.runId) : await qr().runs.unlink(a.runId));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "open_run_preview",
    {
      title: "Open a live preview of what a run built",
      description:
        "For a web app that has to run (a server, not a page): starts a new sandbox from the run's last checkpoint, runs command in the background and shares port with a private link that expires in an hour (url). " +
        "Left out: the flow's graph.serve, else a guess from the files it wrote. A page that needs no server is already on the run's result link (get_run: results.link). The sandbox is billed while it runs.",
      inputSchema: { runId: z.string(), command: z.string().max(500).optional().describe("Starts the app, e.g. python3 app/server.py"), port: z.number().int().min(1024).max(65535).optional() },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      try {
        return json(await qr().runs.preview(a.runId, { ...(a.command ? { command: a.command } : {}), ...(a.port ? { port: a.port } : {}) }));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "rerun_from_step",
    {
      title: "Rerun a finished Playground run from one of its steps",
      description:
        "Starts a NEW run at step, without running the steps before it again: the main sandbox starts from the checkpoint the last of them saved (kept 24 hours after a run ends), and their results are carried over, so {{steps.<id>.output}} and Decide steps read what the old run left. " +
        "Use it after a step failed and you fixed what it needed (a key, a file, the flow): pass version: latest to play the saved flow as it is now. step: a step's id from get_run (steps[].id), or a step's id in the flow. " +
        "The new run has its own budget and counts toward the plan's runs at once and per day. warnings says what it won't have. Refused for a step inside a lane, a team or a named sandbox, and when no checkpoint can stand in for the earlier steps.",
      inputSchema: {
        runId: z.string(),
        step: z.string().describe("A step row id (steps[].id) or a step id in the flow"),
        version: z.enum(["run", "latest"]).optional().describe("run (default): the graph the run played. latest: the saved flow now"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async (a) => {
      try {
        const r = await qr().runs.rerun(a.runId, { step: a.step, ...(a.version ? { version: a.version } : {}) });
        return json({ ...runView(r), warnings: r.warnings, checkpointOf: r.checkpointOf });
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "cancel_run",
    {
      title: "Cancel a Playground run",
      description: "Stops a run. Its sandboxes are deleted as usual.",
      inputSchema: { runId: z.string() },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => {
      try {
        return json(runView(await qr().runs.cancel(a.runId)));
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "pin_run",
    {
      title: "Pin or unpin a Playground run",
      description:
        "A finished run keeps its step outputs and agent conversations for your plan's run history (7 days on Free, 30 on Pay as you go), then only its status, cost and timing. A flow's newest 10 runs are always kept. Pin a run to keep it in full; pinned: false unpins.",
      inputSchema: { runId: z.string(), pinned: z.boolean().optional().describe("false unpins. Default true.") },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    async (a) => {
      try {
        const r = a.pinned === false ? await qr().runs.unpin(a.runId) : await qr().runs.pin(a.runId);
        return json({ ...runView(r), pinned: r.pinned ?? a.pinned !== false, trimmedAt: r.trimmedAt ?? null });
      } catch (e) {
        return failure(e);
      }
    },
  );

  // Docs for the agent itself: search them, or say a goal and get the way to it. No sandbox needed.
  server.registerTool(
    "search_docs",
    {
      title: "Search the Quiet Robot docs",
      description:
        "Searches the developer docs (Sandboxes, GitHub runners, Agent Playground, Kip, Sithu) and the guides, and returns the best sections with their text and a link to each page's Markdown. " +
        `Use it before guessing at an option, an endpoint or a limit. Every page is also at its address plus .md; the index is ${DOCS_SITE}/docs/llms.txt.`,
      inputSchema: {
        query: z.string().min(2).max(300).describe("What you want to know, in plain words, like 'pause a sandbox when idle'"),
        product: z.enum(["all", ...DOCS_PRODUCTS]).optional().describe("Narrow to one product (default all)"),
        limit: z.number().int().min(1).max(20).optional().describe("How many sections (default 6)"),
      },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => {
      try {
        const r = await searchDocs(a.query, { product: a.product, limit: a.limit ?? 6 });
        if (!r.results.length) return json({ query: a.query, results: [], ...(r.didYouMean ? { didYouMean: r.didYouMean } : {}), hint: `Nothing matched. Try other words, or read the index: ${DOCS_SITE}/docs/llms.txt` });
        return json(r);
      } catch (e) {
        return failure(e);
      }
    },
  );

  server.registerTool(
    "intent",
    {
      title: "Say your goal, get the way to it",
      description:
        "Tell it what you are trying to do, in plain words ('run my tests on every push', 'keep an agent from touching the internet', 'what did the agent do'). " +
        "It answers with the tools to call and in what order, an example call, the matching qr command and the docs pages to read, plus the best docs sections for anything the catalog doesn't cover. " +
        "Use it first when you are not sure which tool fits.",
      inputSchema: { goal: z.string().min(3).max(500).describe("The goal in your own words") },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => {
      const ways = matchIntents(a.goal).map((i) => ({ goal: i.title, tools: i.tools, steps: i.steps, example: i.example, cli: i.cli, docs: i.docs }));
      let docs: unknown = undefined;
      try {
        const r = await searchDocs(a.goal, { limit: ways.length ? 3 : 6 });
        docs = r.results.map((h) => ({ title: h.title, section: h.heading, markdown: h.markdown, snippet: h.snippet }));
      } catch {
        // The docs site being unreachable never hides the catalog's answer.
      }
      if (!ways.length && !docs) return text(`No match for that goal here. Browse the tools (${INTENTS.length} common goals are covered) or read ${DOCS_SITE}/docs/llms.txt.`, true);
      return json({ goal: a.goal, ways, ...(docs ? { docs } : {}), note: ways.length ? "Tools run under your organization's policy; a held command waits for a person." : "No catalog match; these are the best docs sections." });
    },
  );

  async function cleanup() {
    if (keep) return;
    await Promise.all([...started.values()].map((s) => s.destroy().catch(() => {})));
    started.clear();
  }

  return { server, cleanup };
}
