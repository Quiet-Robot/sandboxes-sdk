/**
 * Sandbox tools for agent frameworks. Each framework has its own entry:
 *
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/vercel-ai";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/openai-agents";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/langchain";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/mastra";
 *   import { quietrobot } from "@quietrobot/sandboxes-ai/computesdk";
 *
 * The tools share one SandboxSession: a sandbox started on first use and
 * destroyed by session.close(). Every command goes through the
 * organization's policy; one a person denies comes back to the model as a
 * plain "Denied" answer rather than an exception.
 */
import { CommandDeniedError, type CreateOptions, Sandbox, Sandboxes, SandboxesError } from "@quietrobot/sandboxes";
import { z } from "zod";

const MAX = 20_000;
const clip = (s: string | null | undefined) => {
  s ??= "";
  return s.length <= MAX ? s : `${s.slice(0, MAX / 2)}\n...[${s.length - MAX} characters cut]...\n${s.slice(-MAX / 2)}`;
};

export interface SessionOptions {
  /** Use this sandbox instead of starting one (it is not destroyed by close()). */
  sandbox?: Sandbox;
  client?: Sandboxes;
  /** Settings for the sandbox started on first use: egress, secrets, timeoutSec, region... */
  create?: CreateOptions;
  /** Don't wait for a person when a rule holds a command: tell the model it's waiting. Default false (wait). */
  noWaitForApproval?: boolean;
}

/** One sandbox an agent works in, started on first use. */
export class SandboxSession {
  private s?: Promise<Sandbox>;
  private own: boolean;

  constructor(private opts: SessionOptions = {}) {
    this.own = !opts.sandbox;
    if (opts.sandbox) this.s = Promise.resolve(opts.sandbox);
  }

  sandbox(): Promise<Sandbox> {
    this.s ??= (this.opts.client ?? new Sandboxes()).create({ timeoutSec: 1800, ...this.opts.create });
    return this.s;
  }

  /** Destroys the sandbox this session started. */
  async close(): Promise<void> {
    if (this.s && this.own) await (await this.s).destroy().catch(() => {});
    this.s = undefined;
  }

  async [Symbol.asyncDispose]() {
    await this.close();
  }

  /** @internal */
  get waitForApproval() {
    return !this.opts.noWaitForApproval;
  }
}

export type FieldType = "string" | "number" | "boolean";
export interface Field {
  type: FieldType;
  description: string;
  optional?: boolean;
}

export interface ToolSpec {
  name: string;
  description: string;
  fields: Record<string, Field>;
  run: (session: SandboxSession, input: Record<string, any>) => Promise<string>;
}

async function guard(f: () => Promise<string>): Promise<string> {
  try {
    return await f();
  } catch (e) {
    if (e instanceof CommandDeniedError) return `Denied: ${e.message}. Don't retry it; try another way or ask the user.`;
    if (e instanceof SandboxesError) return `Error ${e.status} ${e.code}: ${e.message}`;
    throw e;
  }
}

const pending = (id: string) => `Waiting for a person to approve this command (execution ${id}). Don't run it again.`;

export const TOOLS: ToolSpec[] = [
  {
    name: "run_command",
    description: "Run a shell command in the sandbox (a Linux microVM; home is /home/sandbox) and get its exit code, stdout and stderr.",
    fields: {
      command: { type: "string", description: "The shell command" },
      cwd: { type: "string", description: "Working directory", optional: true },
      timeoutSeconds: { type: "number", description: "Time limit in seconds (default 60, up to 3600)", optional: true },
    },
    run: (session, i) =>
      guard(async () => {
        const s = await session.sandbox();
        const e = await s.exec(i.command, { cwd: i.cwd ?? undefined, timeoutMs: i.timeoutSeconds ? i.timeoutSeconds * 1000 : undefined, waitForApproval: session.waitForApproval });
        if (e.status === "pending_approval") return pending(e.id);
        return JSON.stringify({ exitCode: e.exitCode, timedOut: e.timedOut || undefined, stdout: clip(e.stdout), stderr: clip(e.stderr) });
      }),
  },
  {
    name: "run_code",
    description: "Run Python in a notebook-style kernel in the sandbox. Variables persist between calls. Returns printed output, the last expression's value and any error.",
    fields: { code: { type: "string", description: "Python code" } },
    run: (session, i) =>
      guard(async () => {
        const s = await session.sandbox();
        const r = await s.runCode(i.code, { waitForApproval: session.waitForApproval });
        if (r.execution.status === "pending_approval") return pending(r.execution.id);
        const shown = r.results.filter((x) => !x.png || x.main);
        const value = shown.find((x) => x.main) ?? shown[0];
        const displayed = shown.filter((x) => x !== value).map((x) => x.text); // what display() was given
        const figures = r.results.filter((x) => x.png).length;
        return JSON.stringify({
          stdout: clip(r.stdout),
          stderr: r.stderr ? clip(r.stderr) : undefined,
          result: value ? clip(value.text) : undefined,
          displayed: displayed.length ? clip(displayed.join("\n")) : undefined,
          figures: figures || undefined,
          error: r.error ? clip(r.error.traceback || `${r.error.name}: ${r.error.value}`) : undefined,
        });
      }),
  },
  {
    name: "read_file",
    description: "Read a text file from the sandbox.",
    fields: { path: { type: "string", description: "File path; relative paths are in /home/sandbox" } },
    run: (session, i) => guard(async () => clip(await (await session.sandbox()).files.readText(i.path))),
  },
  {
    name: "write_file",
    description: "Create or replace a text file in the sandbox.",
    fields: { path: { type: "string", description: "File path" }, content: { type: "string", description: "The file's text" } },
    run: (session, i) =>
      guard(async () => {
        const r = await (await session.sandbox()).files.write(i.path, i.content);
        return `Wrote ${r.bytes} bytes to ${r.path}`;
      }),
  },
  {
    name: "list_files",
    description: "List a folder in the sandbox.",
    fields: { path: { type: "string", description: "Folder; the home folder if left out", optional: true } },
    run: (session, i) =>
      guard(async () => {
        const r = await (await session.sandbox()).files.list(i.path ?? undefined);
        return r.entries.map((e) => `${e.type}\t${e.size}\t${e.path}`).join("\n") || "(empty)";
      }),
  },
  {
    name: "expose_port",
    description: "Give a web server running in the sandbox (bound to 0.0.0.0) a URL. Private URLs need a token; shareUrl signs a browser in. Public ones are open to anyone.",
    fields: {
      port: { type: "number", description: "The port" },
      public: { type: "boolean", description: "Anyone with the URL may open it", optional: true },
    },
    run: (session, i) =>
      guard(async () => {
        const p = await (await session.sandbox()).ports.expose(i.port, i.public ? "public" : "private");
        return JSON.stringify({ url: p.url, shareUrl: p.shareUrl ?? undefined });
      }),
  },
];

export type ToolName = "run_command" | "run_code" | "read_file" | "write_file" | "list_files" | "expose_port";

/**
 * The zod object for a tool's input. strict: every field required, optional
 * ones as nullable (what OpenAI's strict function calling wants).
 */
export function schemaFor(spec: ToolSpec, strict = false) {
  const shape: Record<string, z.ZodTypeAny> = {};
  for (const [k, f] of Object.entries(spec.fields)) {
    let t: z.ZodTypeAny = f.type === "string" ? z.string() : f.type === "number" ? z.number() : z.boolean();
    t = t.describe(f.description);
    if (f.optional) t = strict ? t.nullable() : t.optional();
    shape[k] = t;
  }
  return z.object(shape);
}

export function pick(names?: ToolName[]): ToolSpec[] {
  return names ? TOOLS.filter((t) => names.includes(t.name as ToolName)) : TOOLS;
}

export { Sandbox, Sandboxes };
