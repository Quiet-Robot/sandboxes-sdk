/**
 * E2B-compatible mode. Switch with one line:
 *
 *   - import { Sandbox } from "e2b";                      // or "@e2b/code-interpreter"
 *   + import { Sandbox } from "@quietrobot/sandboxes/e2b";
 *
 * The common calls keep their names and shapes: Sandbox.create, connect, kill,
 * commands.run (foreground and background, onStdout/onStderr), files.read /
 * write / list / remove / exists / makeDir, getHost, setTimeout, runCode,
 * pause. Reads QR_API_KEY. Every command still goes through your
 * organization's policy, so one a rule holds waits for a person's approval.
 *
 * Differences worth knowing:
 *   - Templates are ours (base, minimal) or a snapshot id; E2B template names
 *     fall back to base.
 *   - getHost(port) exposes the port as a public preview URL the first time
 *     you ask for it. Use exposePort(port, "private") for a private one.
 *   - allowInternetAccess maps to egress; left out, your policy's default applies.
 */

import {
  CommandDeniedError,
  type CodeResult,
  type CreateOptions,
  type Execution,
  Process,
  Sandboxes,
  SandboxesError,
  Sandbox as QrSandbox,
  type SandboxInfo,
} from "./index.js";

export { CommandDeniedError, SandboxesError };

export interface ConnectionOpts {
  apiKey?: string;
  /** Our API address; defaults to $QR_BASE_URL or the hosted service. */
  domain?: string;
  requestTimeoutMs?: number;
}

export interface SandboxOpts extends ConnectionOpts {
  template?: string;
  metadata?: Record<string, string>;
  envs?: Record<string, string>;
  /** Sandbox lifetime. Default 5 minutes, like E2B. */
  timeoutMs?: number;
  cpuCount?: 1 | 2 | 4 | 8 | 16;
  memoryMB?: number;
  /** true: egress open. false: no network. Left out: your policy's default. */
  allowInternetAccess?: boolean;
  /** Anything else our create() takes: region, egress, secrets, durable, volumes... */
  quietrobot?: CreateOptions;
}

export interface CommandResult {
  exitCode: number;
  error?: string;
  stdout: string;
  stderr: string;
}

export class CommandExitError extends SandboxesError implements CommandResult {
  constructor(private result: CommandResult) {
    const why = result.error ?? `Command exited with code ${result.exitCode}`;
    super(0, "command_exit", result.stderr && !why.includes(result.stderr) ? `${why}\n${result.stderr}` : why);
    this.name = "CommandExitError";
  }
  get exitCode() {
    return this.result.exitCode;
  }
  get error() {
    return this.result.error;
  }
  get stdout() {
    return this.result.stdout;
  }
  get stderr() {
    return this.result.stderr;
  }
}

export class TimeoutError extends SandboxesError {
  constructor(message: string) {
    super(408, "timeout", message);
    this.name = "TimeoutError";
  }
}

export interface CommandStartOpts {
  background?: boolean;
  cwd?: string;
  /** Ignored: commands run as the sandbox user. */
  user?: string;
  envs?: Record<string, string>;
  onStdout?: (data: string) => void | Promise<void>;
  onStderr?: (data: string) => void | Promise<void>;
  /** Keep stdin open for sendStdin(). */
  stdin?: boolean;
  /** Default 60 s. 0 means no limit. */
  timeoutMs?: number;
}

function toResult(e: Execution): CommandResult {
  const exitCode = e.exitCode ?? (e.status === "completed" ? 0 : 1);
  const error = e.status === "failed" || e.timedOut ? (e.timedOut ? "Command timed out" : e.stderr || "Command failed") : undefined;
  return { exitCode, error, stdout: e.stdout ?? "", stderr: e.stderr ?? "" };
}

function check(r: CommandResult): CommandResult {
  if (r.exitCode !== 0) throw new CommandExitError(r);
  return r;
}

/** A background command: what commands.run({ background: true }) returns. */
export class CommandHandle {
  stdout = "";
  stderr = "";
  private result?: Promise<CommandResult>;

  constructor(
    private proc: Process,
    private opts: CommandStartOpts,
  ) {}

  /** Our execution id. E2B calls it pid; pass it to commands.connect / kill. */
  get pid(): string {
    return this.proc.id;
  }

  get exitCode(): number | undefined {
    return this.proc.done ? (this.proc.exitCode ?? undefined) : undefined;
  }

  /** Waits for the end. Throws CommandExitError on a non-zero exit, like E2B. */
  wait(): Promise<CommandResult> {
    this.result ??= this.proc
      .wait({
        onStdout: (d) => {
          this.stdout += d;
          void this.opts.onStdout?.(d);
        },
        onStderr: (d) => {
          this.stderr += d;
          void this.opts.onStderr?.(d);
        },
      })
      .then(toResult);
    return this.result.then(check);
  }

  async sendStdin(data: string): Promise<void> {
    await this.proc.sendStdin(data);
  }

  async kill(): Promise<boolean> {
    await this.proc.kill("KILL");
    return true;
  }

  /** Stop reading output; the command keeps running. */
  async disconnect(): Promise<void> {}
}

class Commands {
  constructor(private sbx: QrSandbox) {}

  run(cmd: string, opts: CommandStartOpts & { background: true }): Promise<CommandHandle>;
  run(cmd: string, opts?: CommandStartOpts & { background?: false }): Promise<CommandResult>;
  run(cmd: string, opts?: CommandStartOpts): Promise<CommandHandle | CommandResult>;
  async run(cmd: string, opts: CommandStartOpts = {}): Promise<CommandHandle | CommandResult> {
    // Only a spawned command can run without a limit.
    if (opts.background || opts.stdin || opts.timeoutMs === 0) {
      const p = await this.sbx.spawn(cmd, { cwd: opts.cwd, env: opts.envs, timeoutMs: opts.timeoutMs ?? (opts.background ? 0 : 60_000), interactive: opts.stdin });
      const h = new CommandHandle(p, opts);
      if (opts.background) {
        // E2B starts delivering output to the callbacks at once.
        if (opts.onStdout || opts.onStderr) void h.wait().catch(() => {});
        return h;
      }
      return h.wait();
    }
    const e = await this.sbx.exec(cmd, {
      cwd: opts.cwd,
      env: opts.envs,
      timeoutMs: opts.timeoutMs ?? 60_000,
      onStdout: opts.onStdout ? (d) => void opts.onStdout!(d) : undefined,
      onStderr: opts.onStderr ? (d) => void opts.onStderr!(d) : undefined,
    });
    return check(toResult(e));
  }

  /** Reattach to a background command by its pid (our execution id). */
  async connect(pid: string, opts: Pick<CommandStartOpts, "onStdout" | "onStderr"> = {}): Promise<CommandHandle> {
    const h = new CommandHandle(await this.sbx.process(pid), opts);
    if (opts.onStdout || opts.onStderr) void h.wait().catch(() => {});
    return h;
  }

  async kill(pid: string): Promise<boolean> {
    await (await this.sbx.process(pid)).kill("KILL");
    return true;
  }

  async sendStdin(pid: string, data: string): Promise<void> {
    await (await this.sbx.process(pid)).sendStdin(data);
  }

  /** Commands this sandbox has run, newest first. */
  async list(): Promise<{ pid: string; cmd: string; status: string }[]> {
    return (await this.sbx.executions()).map((e) => ({ pid: e.id, cmd: e.cmd, status: e.status }));
  }
}

export interface EntryInfo {
  name: string;
  type: "file" | "dir";
  path: string;
  size: number;
  modifiedTime?: Date;
}

const q = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;

class Filesystem {
  constructor(private sbx: QrSandbox) {}

  read(path: string, opts?: { format?: "text" }): Promise<string>;
  read(path: string, opts: { format: "bytes" }): Promise<Uint8Array>;
  read(path: string, opts: { format: "blob" }): Promise<Blob>;
  async read(path: string, opts: { format?: "text" | "bytes" | "blob" } = {}): Promise<string | Uint8Array | Blob> {
    const b = await this.sbx.files.read(path);
    if (opts.format === "bytes") return b;
    if (opts.format === "blob") return new Blob([b as Uint8Array<ArrayBuffer>]);
    return new TextDecoder().decode(b);
  }

  write(path: string, data: string | ArrayBuffer | Uint8Array | Blob): Promise<EntryInfo>;
  write(files: { path: string; data: string | ArrayBuffer | Uint8Array | Blob }[]): Promise<EntryInfo[]>;
  async write(
    a: string | { path: string; data: string | ArrayBuffer | Uint8Array | Blob }[],
    data?: string | ArrayBuffer | Uint8Array | Blob,
  ): Promise<EntryInfo | EntryInfo[]> {
    const one = async (path: string, d: string | ArrayBuffer | Uint8Array | Blob): Promise<EntryInfo> => {
      const body = d instanceof Blob ? new Uint8Array(await d.arrayBuffer()) : d;
      const r = await this.sbx.files.write(path, body);
      return { name: r.path.split("/").pop() ?? r.path, type: "file", path: r.path, size: r.bytes };
    };
    if (typeof a === "string") return one(a, data!);
    const out: EntryInfo[] = [];
    for (const f of a) out.push(await one(f.path, f.data));
    return out;
  }

  async list(path: string): Promise<EntryInfo[]> {
    const r = await this.sbx.files.list(path);
    return r.entries.map((e) => ({
      name: e.name,
      type: e.type === "dir" || e.type === "directory" ? "dir" : "file",
      path: e.path,
      size: e.size,
      modifiedTime: e.modified ? new Date(e.modified) : undefined,
    }));
  }

  async exists(path: string): Promise<boolean> {
    return (await this.sbx.exec(`test -e ${q(path)}`)).exitCode === 0;
  }

  async makeDir(path: string): Promise<boolean> {
    const existed = await this.exists(path);
    if (!existed) await this.sbx.exec(`mkdir -p ${q(path)}`);
    return !existed;
  }

  async remove(path: string): Promise<void> {
    await this.sbx.files.remove(path);
  }

  async rename(oldPath: string, newPath: string): Promise<EntryInfo> {
    const e = await this.sbx.exec(`mv ${q(oldPath)} ${q(newPath)}`);
    if (e.exitCode !== 0) throw new SandboxesError(400, "rename_failed", e.stderr || "rename failed");
    return { name: newPath.split("/").pop() ?? newPath, type: "file", path: newPath, size: 0 };
  }
}

/** runCode()'s answer, shaped like @e2b/code-interpreter's Execution. */
export class CodeExecution {
  constructor(
    public results: (CodeResult & { isMainResult: boolean })[],
    public logs: { stdout: string[]; stderr: string[] },
    public error?: { name: string; value: string; traceback: string },
  ) {}
  /** The main result's text, if any. */
  get text(): string | undefined {
    return this.results.find((r) => r.isMainResult)?.text;
  }
}

function makeClient(o: ConnectionOpts = {}) {
  return new Sandboxes({ apiKey: o.apiKey, baseUrl: o.domain });
}

function createBody(template: string | undefined, o: SandboxOpts): CreateOptions {
  const t = template ?? o.template;
  const ours: CreateOptions = {
    timeoutSec: Math.max(10, Math.round((o.timeoutMs ?? 300_000) / 1000)),
    env: o.envs,
    metadata: o.metadata,
    cpus: o.cpuCount,
    memoryMb: o.memoryMB,
    ...(o.allowInternetAccess === true ? { egress: { mode: "open" as const } } : o.allowInternetAccess === false ? { egress: { mode: "deny" as const } } : {}),
  };
  if (t?.startsWith("snap_")) ours.snapshotId = t;
  else if (t === "minimal" || t === "base") ours.template = t;
  return { ...ours, ...o.quietrobot };
}

export class Sandbox {
  readonly commands: Commands;
  readonly files: Filesystem;
  /** For E2B code that reads sandbox.pty: our terminals are on sandbox.raw.terminal(). */
  readonly raw: QrSandbox;
  private exposed = new Map<number, Promise<unknown>>();

  /** Use Sandbox.create() or Sandbox.connect(). */
  constructor(sbx: QrSandbox) {
    this.raw = sbx;
    this.commands = new Commands(sbx);
    this.files = new Filesystem(sbx);
  }

  get sandboxId(): string {
    return this.raw.id;
  }

  /** Our domain for preview URLs. */
  get sandboxDomain(): string {
    return this.raw.host(0).split(".").slice(1).join(".");
  }

  static async create<S extends typeof Sandbox>(this: S, opts?: SandboxOpts): Promise<InstanceType<S>>;
  static async create<S extends typeof Sandbox>(this: S, template: string, opts?: SandboxOpts): Promise<InstanceType<S>>;
  static async create<S extends typeof Sandbox>(this: S, a?: string | SandboxOpts, b?: SandboxOpts): Promise<InstanceType<S>> {
    const template = typeof a === "string" ? a : undefined;
    const o = (typeof a === "string" ? b : a) ?? {};
    const sbx = await makeClient(o).create(createBody(template, o));
    return new this(sbx) as InstanceType<S>;
  }

  static async connect<S extends typeof Sandbox>(this: S, sandboxId: string, opts: ConnectionOpts = {}): Promise<InstanceType<S>> {
    const sbx = await makeClient(opts).get(sandboxId);
    if (sbx.info.status === "paused") await sbx.resume();
    return new this(sbx) as InstanceType<S>;
  }

  static async kill(sandboxId: string, opts: ConnectionOpts = {}): Promise<boolean> {
    try {
      await (await makeClient(opts).get(sandboxId)).destroy();
      return true;
    } catch (e) {
      if (e instanceof SandboxesError && e.status === 404) return false;
      throw e;
    }
  }

  static async setTimeout(sandboxId: string, timeoutMs: number, opts: ConnectionOpts = {}): Promise<void> {
    await (await makeClient(opts).get(sandboxId)).setTimeout(Math.round(timeoutMs / 1000));
  }

  static async list(opts: ConnectionOpts = {}): Promise<{ sandboxId: string; templateId: string; name?: string; metadata: Record<string, string>; startedAt: Date; endAt: Date; state: string }[]> {
    const rows = await makeClient(opts).list();
    return rows.map((s: SandboxInfo) => ({
      sandboxId: s.id,
      templateId: s.template,
      name: s.name ?? undefined,
      metadata: s.metadata,
      startedAt: new Date(s.startedAt ?? s.createdAt),
      endAt: new Date(s.deadlineAt),
      state: s.status,
    }));
  }

  /**
   * The preview host for a port, like E2B's: `${port}-${id}.quietrobot.dev`.
   * The first call exposes the port publicly (it is live within a moment);
   * await exposePort() to be sure, or to make it private.
   */
  getHost(port: number): string {
    if (!this.exposed.has(port)) this.exposed.set(port, this.raw.ports.expose(port, "public").catch(() => this.exposed.delete(port)));
    return this.raw.host(port);
  }

  /** Exposes a port and returns its full URL. Private URLs need the token or the share link. */
  async exposePort(port: number, access: "public" | "private" = "public") {
    const p = this.raw.ports.expose(port, access);
    this.exposed.set(port, p);
    return p;
  }

  async setTimeout(timeoutMs: number): Promise<void> {
    await this.raw.setTimeout(Math.max(10, Math.round(timeoutMs / 1000)));
  }

  async isRunning(): Promise<boolean> {
    return (await this.raw.refresh()).status === "running";
  }

  async getInfo() {
    const s = await this.raw.refresh();
    return { sandboxId: s.id, templateId: s.template, name: s.name ?? undefined, metadata: s.metadata, startedAt: new Date(s.startedAt ?? s.createdAt), endAt: new Date(s.deadlineAt), state: s.status };
  }

  /** Pauses (memory, files and processes kept). Resume with Sandbox.connect(id). */
  async pause(): Promise<boolean> {
    await this.raw.pause();
    return true;
  }

  /** Same as pause(), under E2B's older name. */
  betaPause(): Promise<boolean> {
    return this.pause();
  }

  async kill(): Promise<boolean> {
    await this.raw.destroy();
    return true;
  }

  /**
   * Runs Python in a kernel that keeps variables between calls, like
   * @e2b/code-interpreter. Only Python is supported.
   */
  async runCode(
    code: string,
    opts: { language?: string; onStdout?: (o: { line: string }) => void; onStderr?: (o: { line: string }) => void; onResult?: (r: CodeResult) => void; onError?: (e: { name: string; value: string; traceback: string }) => void; envs?: Record<string, string>; timeoutMs?: number } = {},
  ): Promise<CodeExecution> {
    if (opts.language && !/^py(thon)?3?$/i.test(opts.language)) throw new SandboxesError(400, "unsupported_language", `runCode supports Python only, not ${opts.language}`);
    const r = await this.raw.runCode(code, { env: opts.envs, timeoutMs: opts.timeoutMs });
    const lines = (s: string) => (s ? s.split(/(?<=\n)/) : []);
    const stdout = lines(r.stdout);
    const stderr = lines(r.stderr);
    stdout.forEach((line) => opts.onStdout?.({ line }));
    stderr.forEach((line) => opts.onStderr?.({ line }));
    const results = r.results.map((x, i) => ({ ...x, isMainResult: i === 0 && x.text !== "<Figure>" }));
    results.forEach((x) => opts.onResult?.(x));
    if (r.error) opts.onError?.(r.error);
    return new CodeExecution(results, { stdout, stderr }, r.error ?? undefined);
  }
}

export default Sandbox;
