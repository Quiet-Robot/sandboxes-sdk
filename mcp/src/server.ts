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
import { type Sandbox, Sandboxes } from "@quietrobot/sandboxes";
import { z } from "zod";
import { type McpToolContext, failure, heartbeat, namesNewSandbox, noteStarted, timed } from "./tool-groups/shared.js";
import { registerOrgAndRunnerTools } from "./tool-groups/org-and-runners.js";
import { registerSandboxCoreTools } from "./tool-groups/sandbox-core.js";
import { registerTryTools } from "./tool-groups/tries.js";
import { registerLogTools } from "./tool-groups/logs.js";
import { registerBrowserAndLifecycleTools } from "./tool-groups/browser-and-lifecycle.js";
import { registerPlaygroundFlowTools } from "./tool-groups/playground-flows.js";
import { registerPlaygroundRunAndDocsTools } from "./tool-groups/playground-runs-and-docs.js";

export const VERSION = "0.13.0";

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

function buildMcpServer() {
  return new McpServer(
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
}

async function invokeTool(cb: (...args: unknown[]) => Promise<unknown>, a: unknown, extra: unknown) {
  try {
    return await cb(a, extra);
  } catch (e) {
    return failure(e);
  }
}

/** Patches server.registerTool so every tool runs inside timed() + heartbeat() + failure(). Must run before any registrar. */
function wrapToolExecution(server: McpServer) {
  const register = server.registerTool.bind(server);
  (server as { registerTool: unknown }).registerTool = ((name: string, config: unknown, cb: (...args: unknown[]) => Promise<unknown>) =>
    register(name, config as never, ((a: unknown, extra: unknown) => timed(() => heartbeat(extra, () => namesNewSandbox(() => invokeTool(cb, a, extra))))) as never)) as never;
}

function createSessionState(opts: ServerOptions, server: McpServer) {
  let client = opts.client;
  const qr = () => (client ??= new Sandboxes());
  const started = new Map<string, Sandbox>();
  const known = new Map<string, Sandbox>();
  let current: string | undefined;
  let loaded = !opts.current;
  const store = opts.current;
  const defaults = { timeoutSec: Number(process.env.QR_MCP_TIMEOUT_SEC) || 1800, ...opts.defaults };

  const load = async () => {
    if (!loaded) {
      current = await store!.get();
      loaded = true;
    }
    return current;
  };
  const setCurrent = async (id: string | undefined) => {
    current = id;
    loaded = true;
    await store?.set(id);
  };

  /** Labels each sandbox this server starts: "mcp", and the client's name and version when it gave them. */
  const startedBy = (): Record<string, string> => {
    const c = server.server.getClientVersion();
    return c?.name ? { startedBy: "mcp", mcpClient: `${c.name}${c.version ? ` ${c.version}` : ""}`.slice(0, 100) } : { startedBy: "mcp" };
  };

  const sandbox = async (id?: string): Promise<Sandbox> => {
    const want = id ?? (await load());
    if (!want) {
      const s = await qr().create({ ...defaults, metadata: startedBy() });
      noteStarted(s.id);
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
  };

  return { qr, started, known, defaults, load, getCurrent: () => current, setCurrent, startedBy, sandbox };
}

export function createServer(opts: ServerOptions = {}) {
  const keep = opts.keep ?? process.env.QR_MCP_KEEP === "1";
  const server = buildMcpServer();
  wrapToolExecution(server);

  const session = createSessionState(opts, server);
  const ctx: McpToolContext = {
    server,
    ...session,
    sid: z.string().optional().describe("Sandbox id (sbx_...). Left out: the current sandbox, or a new one."),
  };

  registerOrgAndRunnerTools(ctx);
  registerSandboxCoreTools(ctx);
  registerTryTools(ctx);
  registerLogTools(ctx);
  registerBrowserAndLifecycleTools(ctx);
  registerPlaygroundFlowTools(ctx);
  registerPlaygroundRunAndDocsTools(ctx);

  async function cleanup() {
    if (keep) return;
    // One made persistent since it started is kept, and so is one that can't be read: its time limit ends it.
    await Promise.all([...session.started.values()].map(async (s) => {
      try {
        if (!(await s.refresh()).durable) await s.destroy();
      } catch {}
    }));
    session.started.clear();
  }

  return { server, cleanup };
}
