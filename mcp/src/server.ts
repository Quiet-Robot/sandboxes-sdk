/**
 * The Quiet Robot Sandboxes MCP server: tools that let an agent start a
 * sandbox, run commands and Python in it, move files and share a web server.
 *
 * Everything goes through the organization's policy. A command a rule holds
 * comes back as "waiting for approval" with its execution id rather than
 * blocking the client; the agent can check it with get_command.
 *
 * Sandboxes this server starts are destroyed when it exits, unless
 * QR_MCP_KEEP=1 or they were made durable.
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { CommandDeniedError, type Execution, Sandbox, Sandboxes, SandboxesError } from "@quietrobot/sandboxes";
import { z } from "zod";

export const VERSION = "0.2.1";
const MAX = 30_000;

type Text = { content: { type: "text"; text: string }[]; isError?: boolean };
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

  async function sandbox(id?: string): Promise<Sandbox> {
    const want = id ?? (await load());
    if (!want) {
      const s = await qr().create({ ...defaults, metadata: { startedBy: "mcp" } });
      started.set(s.id, s);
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
    register(name, config as never, ((a: unknown, extra: unknown) => heartbeat(extra, () => cb(a, extra))) as never)) as never;

  const sid = z.string().optional().describe("Sandbox id (sbx_...). Left out: the current sandbox, or a new one.");

  server.registerTool(
    "list_templates",
    {
      title: "List templates",
      description: "Lists the templates a sandbox can start from: ours (code-interpreter, browser, desktop, coding-agent, fullstack-js, go, rust, postgres, base, minimal) and the organization's own. Pass a name as create_sandbox's template.",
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

  server.registerTool(
    "create_sandbox",
    {
      title: "Start a sandbox",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description: "Starts a new sandbox and makes it the current one. Returns its id and settings.",
      inputSchema: {
        name: z.string().optional(),
        template: z.string().optional().describe("base (default), or one of ours: minimal, code-interpreter, browser, desktop, coding-agent, fullstack-js, go, rust, postgres. Or one of your own by name or id (see list_templates)"),
        cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional().describe("vCPUs; the plan sets the maximum"),
        memoryMb: z.number().int().optional().describe("Memory in MB, a multiple of 256"),
        timeoutSec: z.number().int().min(10).optional().describe("Session length in seconds"),
        region: z.string().optional().describe("Region code, e.g. us-virginia or eu-frankfurt"),
        egress: z.enum(["deny", "allowlist", "open"]).optional().describe("Network mode"),
        allow: z.array(z.string()).optional().describe("Domains, IPs or CIDR ranges to allow (allowlist mode)"),
        snapshotId: z.string().optional().describe("Start with this snapshot's files"),
        secrets: z.array(z.string()).optional().describe("Names of stored secrets the sandbox may use without holding them"),
        durable: z.boolean().optional().describe("Keep its files through pauses and the time limit; not destroyed when this server exits"),
      },
    },
    async (a) => {
      try {
        const s = await qr().create({
          ...defaults,
          name: a.name,
          template: a.template,
          cpus: a.cpus,
          memoryMb: a.memoryMb,
          secrets: a.secrets,
          timeoutSec: a.timeoutSec ?? defaults.timeoutSec,
          region: a.region,
          snapshotId: a.snapshotId,
          durable: a.durable,
          egress: a.egress || a.allow ? { mode: a.egress ?? "allowlist", allow: a.allow } : defaults.egress,
          metadata: { startedBy: "mcp" },
        });
        if (!a.durable) started.set(s.id, s);
        known.set(s.id, s);
        await setCurrent(s.id);
        const i = s.info;
        return json({ id: i.id, status: i.status, region: i.region, cpus: i.cpus, memoryMb: i.memoryMb, egress: i.egress, deadlineAt: i.deadlineAt });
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
      },
    },
    async (a) => {
      try {
        const s = await sandbox(a.sandboxId);
        if (a.background) {
          const p = await s.spawn(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : 0, waitForApproval: false });
          return json({ sandboxId: s.id, ...execView(p.execution), note: p.execution.status === "running" ? "Running in the background. Read its output with get_command." : undefined });
        }
        const e = await s.exec(a.command, { cwd: a.cwd, stdin: a.stdin, timeoutMs: a.timeoutSeconds ? a.timeoutSeconds * 1000 : undefined, waitForApproval: false });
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
    { title: "Stop a command", description: "Stops a background command.", inputSchema: { executionId: z.string() }, annotations: { readOnlyHint: false, destructiveHint: true } },
    async (a) => {
      try {
        const e = await qr().request<Execution>("POST", `/executions/${encodeURIComponent(a.executionId)}/kill`, { signal: "TERM" });
        return json(execView(e));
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
    "resize_sandbox",
    {
      title: "Resize a sandbox",
      description:
        "Gives a sandbox more or fewer vCPUs or memory, running or paused. It is copied at the new size and the original destroyed: the copy has a new id and the same files, but running processes stop. The copy becomes the current sandbox.",
      inputSchema: {
        sandboxId: sid,
        cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional(),
        memoryMb: z.number().int().optional(),
        cpuClass: z.enum(["standard", "performance"]).optional(),
      },
      annotations: { destructiveHint: true },
    },
    async (a) => {
      try {
        if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
        const s = await sandbox(a.sandboxId);
        const copy = await s.resize({ cpus: a.cpus, memoryMb: a.memoryMb, cpuClass: a.cpuClass });
        const wasOurs = started.delete(s.id);
        known.delete(s.id);
        if (wasOurs) started.set(copy.id, copy);
        known.set(copy.id, copy);
        await setCurrent(copy.id);
        return json({ previousId: s.id, id: copy.id, status: copy.info.status, cpus: copy.info.cpus, memoryMb: copy.info.memoryMb, cpuClass: copy.info.cpuClass });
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
        return json({ status: r.sandbox.status, savedSnapshot: r.savedSnapshot?.id, restarted: r.restarted, warnings: r.warnings });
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

  async function cleanup() {
    if (keep) return;
    await Promise.all([...started.values()].map((s) => s.destroy().catch(() => {})));
    started.clear();
  }

  return { server, cleanup };
}
