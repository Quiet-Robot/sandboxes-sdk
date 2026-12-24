/**
 * E2B-compatible mode. Switch with one line:
 *
 *   - import { Sandbox } from "e2b";
 *   + import { Sandbox } from "@quietrobot/sandboxes/e2b";
 *
 * The calls keep their names and shapes: Sandbox.create, connect, list, kill, pause, setTimeout, commands.run
 * (foreground and background), files, pty, getHost, runCode, createSnapshot, getMetrics, and the errors.
 * @e2b/code-interpreter and @e2b/desktop have entries of their own: "@quietrobot/sandboxes/e2b-code-interpreter" and
 * "/e2b-desktop". Reads QR_API_KEY. Every command still goes through your organization's policy, so one a rule holds
 * waits for a person's approval.
 *
 * Differences worth knowing:
 *   - Templates: E2B's `base`, `code-interpreter-v1` and `desktop` are ours of the same kind. Any other name is one
 *     of your own templates here, and one that doesn't exist throws TemplateNotFoundError.
 *   - Commands run as `sandbox`. user: "root" runs them with sudo.
 *     A script a command starts may call sudo itself, unless your approval rules would hold sudo.
 *   - getHost(port) exposes the port as a public preview URL the first time you ask for it. Use
 *     exposePort(port, "private") for a private one.
 *   - allowInternetAccess maps to egress; left out, your policy's default applies.
 *   - A process id is a string.
 *   - fork() makes at most 10 copies at a time. Code contexts are Python only.
 *   - git sends a user name and password outside the command, so your audit log doesn't have them.
 *   - Template() builds your own template from the same chain of calls. It becomes a Dockerfile, built from nothing
 *     each time, and its start command runs as each sandbox starts, not once while building.
 *   - downloadUrl and uploadUrl links need a card on file, and last a day unless you say, 7 days at most.
 *   - Not here: template tags, templates that start from one of your own or from a private registry, dev containers,
 *     volumes' own files and MCP.
 */

import {
  type Client as ClientType,
  type CommandResult,
  type ConnectionOpts,
  type Context,
  type EntryInfo,
  type FilesystemEvent,
  type ProcessInfo,
  type Result,
  type SandboxInfo,
  type SandboxListOpts,
  type SandboxMetrics,
  type SandboxNetworkUpdate,
  type SandboxOpts,
  type SnapshotInfo,
  type WriteInfo,
  Client,
  Execution,
  ExecutionError,
  InvalidArgumentError,
  NotFoundError,
  OutputMessage,
  SandboxError,
  SandboxNotFoundError,
  SandboxPaginator,
  SnapshotPaginator,
  WatchLines,
  asUser,
  cellExecution,
  commandResult,
  connectClient,
  contextId,
  contextLanguage,
  createOptions,
  egress,
  entry,
  entryFromStat,
  exitCodeOf,
  fileError,
  listFilters,
  nameOf,
  otherUser,
  ourErrors,
  pathFor,
  processInfo,
  q,
  sandboxInfo,
  sandboxMetrics,
  sandboxState,
  scriptCommand,
  scriptExecution,
  seconds,
  snapshotInfo,
  statCommand,
  translate,
  watchCommand,
} from "./e2b-types.js";
import { Git } from "./e2b-git.js";
import { CommandDeniedError, type Execution as OurExecution, Process, SandboxesError, Sandbox as QrSandbox, Terminal } from "./index.js";

export {
  ALL_TRAFFIC,
  AuthenticationError,
  CommandExitError,
  ConnectionConfig,
  Execution,
  // Its name here before 0.8.
  Execution as CodeExecution,
  ExecutionError,
  FileNotFoundError,
  FileType,
  FilesystemEventType,
  InvalidArgumentError,
  NotEnoughSpaceError,
  NotFoundError,
  OutputMessage,
  RateLimitError,
  Result,
  SandboxError,
  SandboxNotFoundError,
  SandboxNotRunningError,
  SandboxPaginator,
  SandboxUnreachableError,
  ServiceBusyError,
  SnapshotPaginator,
  TemplateError,
  TemplateNotFoundError,
  TimeoutError,
} from "./e2b-types.js";
export { Git, GitAuthError, GitUpstreamError } from "./e2b-git.js";
export type * from "./e2b-git.js";
export type {
  CommandResult,
  ConnectionOpts,
  Context,
  EntryInfo,
  FilesystemEvent,
  Logs,
  ProcessInfo,
  SandboxInfo,
  SandboxLifecycle,
  SandboxListOpts,
  SandboxMetrics,
  SandboxNetworkOpts,
  SandboxNetworkUpdate,
  SandboxOpts,
  SandboxState,
  SnapshotInfo,
  WriteInfo,
} from "./e2b-types.js";
export { CommandDeniedError, SandboxesError };
export * from "./e2b-template.js";

type Maybe<T> = T | Promise<T>;

/** The same sandbox, with every request held to the call's own limits. */
function within(sbx: QrSandbox, o: ConnectionOpts): QrSandbox {
  const client = clientOf(sbx);
  return (o.requestTimeoutMs || o.signal) && client instanceof Client ? new QrSandbox(client.within(o), sbx.info) : sbx;
}

const clientOf = (sbx: QrSandbox) => sbx["client"] as ClientType;

// -- commands -----------------------------------------------------------------

export interface CommandStartOpts {
  background?: boolean;
  cwd?: string;
  /** "root" (or another user of the sandbox) runs it with sudo. */
  user?: string;
  envs?: Record<string, string>;
  /** The program to run it with, and that one's arguments: ["/bin/sh", "-c"]. */
  shell?: readonly string[];
  onStdout?: (data: string) => Maybe<unknown>;
  onStderr?: (data: string) => Maybe<unknown>;
  /** Keep stdin open for sendStdin(). */
  stdin?: boolean;
  /** Default 60 s. 0 means no limit. A command that runs past it throws TimeoutError. */
  timeoutMs?: number;
  /** Accepted and not used: a command waits for its answer. */
  requestTimeoutMs?: number;
  /** Stops waiting for a foreground command, and stops the command. */
  signal?: AbortSignal;
}

export type CommandConnectOpts = Pick<CommandStartOpts, "onStdout" | "onStderr" | "timeoutMs" | "requestTimeoutMs">;

const text = (data: string | Uint8Array) => (typeof data === "string" ? data : new TextDecoder().decode(data));

/** false when it had already ended. */
async function kill(proc: Process): Promise<boolean> {
  try {
    await proc.kill("KILL");
    return true;
  } catch (e) {
    if (e instanceof SandboxesError && (e.status === 404 || e.status === 409)) return false;
    throw e;
  }
}

/** A running command: what commands.run({ background: true }) returns. */
export class CommandHandle {
  /** What was read so far. */
  stdout = "";
  stderr = "";
  private result?: Promise<OurExecution>;
  private left = false;

  constructor(
    private proc: Process,
    private opts: CommandStartOpts & { onPty?: (data: Uint8Array) => Maybe<unknown> } = {},
  ) {
    // E2B starts delivering output to the callbacks at once. wait() tells what went wrong, if anything did.
    if (opts.onStdout || opts.onStderr || opts.onPty) this.read().catch(() => {});
  }

  /** Pass it to commands.connect, kill or sendStdin. A string here. */
  get pid(): string {
    return this.proc.id;
  }

  /** undefined until the end was read. */
  get exitCode(): number | undefined {
    return this.proc.done ? (this.proc.exitCode ?? undefined) : undefined;
  }

  private read(): Promise<OurExecution> {
    return (this.result ??= (async () => {
      for await (const { stream, data } of this.proc) {
        if (stream === "stdout") {
          this.stdout += data;
          await this.opts.onStdout?.(data);
          await this.opts.onPty?.(new TextEncoder().encode(data));
        } else {
          this.stderr += data;
          await this.opts.onStderr?.(data);
        }
        if (this.left) throw new SandboxError("Stopped reading this command's output. Read it again with commands.connect(pid)");
      }
      // Everything was read above, so this only waits for how it ended.
      return { ...(await this.proc.wait()), stdout: this.stdout, stderr: this.stderr };
    })());
  }

  /** Waits for the end. Throws CommandExitError for a non-zero exit code. */
  async wait(): Promise<CommandResult> {
    return commandResult(await this.read(), this.opts.timeoutMs);
  }

  async sendStdin(data: string | Uint8Array): Promise<void> {
    await this.proc.sendStdin(text(data));
  }

  async closeStdin(): Promise<void> {
    await this.proc.closeStdin();
  }

  /** false when it had already ended. */
  kill(): Promise<boolean> {
    return kill(this.proc);
  }

  /** Stops reading output; the command keeps running. */
  async disconnect(): Promise<void> {
    this.left = true;
  }
}

/** What commands and pty share: a process by its id. */
class Processes {
  constructor(protected sbx: QrSandbox) {}

  /** false when there is none, or it had already ended. */
  async kill(pid: string, _opts?: ConnectionOpts): Promise<boolean> {
    try {
      return await kill(await this.sbx.process(pid));
    } catch (e) {
      if (e instanceof NotFoundError) return false;
      throw e;
    }
  }
}

export class Commands extends Processes {
  run(cmd: string, opts: CommandStartOpts & { background: true }): Promise<CommandHandle>;
  run(cmd: string, opts?: CommandStartOpts & { background?: false }): Promise<CommandResult>;
  run(cmd: string, opts?: CommandStartOpts): Promise<CommandHandle | CommandResult>;
  async run(cmd: string, opts: CommandStartOpts = {}): Promise<CommandHandle | CommandResult> {
    const { background, stdin, signal, timeoutMs = 60_000 } = opts;
    cmd = asUser(cmd, opts.user, opts.shell, opts.cwd);
    const cwd = otherUser(opts.user) ? undefined : opts.cwd;
    // Only a spawned command can run without a limit, or be stopped before its end.
    if (!background && !stdin && timeoutMs && !opts.onStdout && !opts.onStderr && !signal) {
      return commandResult(await this.sbx.exec(cmd, { cwd, env: opts.envs, timeoutMs, sudo: "auto" }), timeoutMs);
    }
    signal?.throwIfAborted();
    const p = await this.sbx.spawn(cmd, { cwd, env: opts.envs, timeoutMs, interactive: stdin, sudo: "auto" });
    const h = new CommandHandle(p, { ...opts, timeoutMs });
    if (background) return h;
    if (!signal) return h.wait();
    return new Promise((resolve, reject) => {
      const stop = () => {
        reject(signal.reason);
        void h.disconnect();
        h.kill().catch(() => {});
      };
      signal.addEventListener("abort", stop, { once: true });
      if (signal.aborted) stop();
      h.wait()
        .then(resolve, reject)
        .finally(() => signal.removeEventListener("abort", stop));
    });
  }

  /** A command started earlier, by its pid. */
  async connect(pid: string, opts: CommandConnectOpts = {}): Promise<CommandHandle> {
    return new CommandHandle(await this.sbx.process(pid), { onStdout: opts.onStdout, onStderr: opts.onStderr });
  }

  async sendStdin(pid: string, data: string | Uint8Array, _opts?: ConnectionOpts): Promise<void> {
    await (await this.sbx.process(pid)).sendStdin(text(data));
  }

  async closeStdin(pid: string, _opts?: ConnectionOpts): Promise<void> {
    await (await this.sbx.process(pid)).closeStdin();
  }

  /** The commands running now. */
  async list(_opts?: ConnectionOpts): Promise<ProcessInfo[]> {
    return (await this.sbx.executions()).filter((e) => e.status === "running").map(processInfo);
  }
}

export interface PtyCreateOpts {
  cols: number;
  rows: number;
  onData: (data: Uint8Array) => Maybe<unknown>;
  user?: string;
  envs?: Record<string, string>;
  cwd?: string;
  /** Accepted and not used: a terminal runs until it exits or you kill it. */
  timeoutMs?: number;
  requestTimeoutMs?: number;
}

/** Terminals: sandbox.pty. */
export class Pty extends Processes {
  /** Opens a shell. */
  async create(opts: PtyCreateOpts): Promise<CommandHandle> {
    const cmd = otherUser(opts.user) ? asUser("exec bash -l", opts.user, undefined, opts.cwd) : undefined;
    return new CommandHandle(await this.sbx.terminal({ cols: opts.cols, rows: opts.rows, cmd, cwd: cmd ? undefined : opts.cwd, env: opts.envs, sudo: "auto" }), { onPty: opts.onData });
  }

  async connect(pid: string, opts: Partial<Pick<PtyCreateOpts, "onData" | "timeoutMs" | "requestTimeoutMs">> = {}): Promise<CommandHandle> {
    return new CommandHandle(await this.sbx.process(pid), { onPty: opts.onData });
  }

  async sendInput(pid: string, data: Uint8Array | string, _opts?: ConnectionOpts): Promise<void> {
    await (await this.sbx.process(pid)).sendStdin(text(data));
  }

  async resize(pid: string, size: { cols: number; rows: number }, _opts?: ConnectionOpts): Promise<void> {
    const p = await this.sbx.process(pid);
    await new Terminal(p["client"], p.execution).resize(size.cols, size.rows);
  }
}

// -- files --------------------------------------------------------------------

export interface FilesystemRequestOpts extends ConnectionOpts {
  /** "root" (or another user of the sandbox) does it with sudo. */
  user?: string;
}

export interface WatchOpts extends FilesystemRequestOpts {
  recursive?: boolean;
  /** Default 60 s. 0 watches until stop(). */
  timeoutMs?: number;
  /** Called when the watching ends; with an error unless you stopped it. */
  onExit?: (err?: Error) => Maybe<unknown>;
}

export type FileData = string | ArrayBuffer | Uint8Array | Blob | ReadableStream;

/** What files.watchDir returns. */
export class WatchHandle {
  constructor(private end: () => Promise<void>) {}
  stop(): Promise<void> {
    return this.end();
  }
}

export class Filesystem {
  constructor(private sbx: QrSandbox) {}

  private async run(cmd: string, o: FilesystemRequestOpts): Promise<OurExecution> {
    const e = await within(this.sbx, o).exec(asUser(cmd, o.user));
    if (e.exitCode == null && exitCodeOf(e)) throw new SandboxError(e.stderr?.trim() || "The command did not finish");
    return e;
  }

  /** Runs it and throws what it said when it failed. */
  private async done(cmd: string, o: FilesystemRequestOpts): Promise<void> {
    const e = await this.run(cmd, o);
    if (e.exitCode) throw fileError(e.stderr, `exit code ${e.exitCode}`);
  }

  /**
   * A file of ours in between, for a path only another user can reach. Not in /tmp: even root can't write to someone
   * else's file there.
   */
  private async between<T>(use: (tmp: string) => Promise<T>): Promise<T> {
    const tmp = `/home/sandbox/.qr/${crypto.randomUUID()}`;
    try {
      return await use(tmp);
    } finally {
      await this.sbx.files.remove(tmp).catch(() => {});
    }
  }

  read(path: string, opts?: FilesystemRequestOpts & { format?: "text" }): Promise<string>;
  read(path: string, opts: FilesystemRequestOpts & { format: "bytes" }): Promise<Uint8Array>;
  read(path: string, opts: FilesystemRequestOpts & { format: "blob" }): Promise<Blob>;
  read(path: string, opts: FilesystemRequestOpts & { format: "stream" }): Promise<ReadableStream<Uint8Array>>;
  async read(path: string, opts: FilesystemRequestOpts & { format?: "text" | "bytes" | "blob" | "stream" } = {}): Promise<string | Uint8Array | Blob | ReadableStream<Uint8Array>> {
    const { files } = within(this.sbx, opts);
    const b = otherUser(opts.user)
      ? await this.between(async (tmp) => {
          await files.write(tmp, "");
          await this.done(`cat -- ${q(path)} > ${tmp}`, opts);
          return files.read(tmp);
        })
      : await files.read(path);
    if (opts.format === "bytes") return b;
    if (!opts.format || opts.format === "text") return new TextDecoder().decode(b);
    const blob = new Blob([b as Uint8Array<ArrayBuffer>]);
    return opts.format === "blob" ? blob : blob.stream();
  }

  /** Writes a file, making the folders it is in, or a list of them. */
  write(path: string, data: FileData, opts?: FilesystemRequestOpts): Promise<WriteInfo>;
  write(files: { path: string; data: FileData }[], opts?: FilesystemRequestOpts): Promise<WriteInfo[]>;
  async write(a: string | { path: string; data: FileData }[], b?: FileData | FilesystemRequestOpts, c?: FilesystemRequestOpts): Promise<WriteInfo | WriteInfo[]> {
    if (typeof a === "string") return this.writeOne(a, b as FileData, c);
    const out: WriteInfo[] = [];
    for (const f of a) out.push(await this.writeOne(f.path, f.data, b as FilesystemRequestOpts));
    return out;
  }

  writeFiles(files: { path: string; data: FileData }[], opts?: FilesystemRequestOpts): Promise<WriteInfo[]> {
    return this.write(files, opts);
  }

  private async writeOne(path: string, data: FileData, opts: FilesystemRequestOpts = {}): Promise<WriteInfo> {
    const { files } = within(this.sbx, opts);
    const body = data instanceof Blob || data instanceof ReadableStream ? new Uint8Array(await new Response(data).arrayBuffer()) : data;
    let r: { path: string; bytes: number };
    if (otherUser(opts.user)) {
      const full = pathFor(path, opts.user);
      r = await this.between(async (tmp) => {
        const { bytes } = await files.write(tmp, body);
        await this.done(`mkdir -p -- ${q(full.slice(0, full.lastIndexOf("/")) || "/")} && cat ${tmp} > ${q(full)}`, opts);
        return { path: full, bytes };
      });
    } else r = await files.write(path, body);
    return { name: nameOf(r.path), type: "file", path: r.path, size: r.bytes };
  }

  /** What is in a folder, and with depth in the folders inside it. */
  async list(path: string, opts: FilesystemRequestOpts & { depth?: number } = {}): Promise<EntryInfo[]> {
    const { depth = 1 } = opts;
    if (depth < 1) throw new InvalidArgumentError("depth should be at least one");
    const out: EntryInfo[] = [];
    for (const e of (await within(this.sbx, opts).files.list(path)).entries) {
      const found = entry(e);
      out.push(found);
      if (depth > 1 && found.type === "dir") out.push(...(await this.list(found.path, { ...opts, depth: depth - 1 })));
    }
    return out;
  }

  async exists(path: string, opts: FilesystemRequestOpts = {}): Promise<boolean> {
    return (await this.run(`test -e ${q(path)}`, opts)).exitCode === 0;
  }

  /** One file or folder, with its owner and permissions. */
  async getInfo(path: string, opts: FilesystemRequestOpts = {}): Promise<EntryInfo> {
    return entryFromStat(path, await this.run(statCommand(path), opts));
  }

  /** Makes a folder and the ones it is in. false when it was there already. */
  async makeDir(path: string, opts: FilesystemRequestOpts = {}): Promise<boolean> {
    const e = await this.run(`[ ! -d ${q(path)} ] || exit 45; mkdir -p -- ${q(path)}`, opts);
    if (e.exitCode !== 0 && e.exitCode !== 45) throw fileError(e.stderr, `could not make ${path}`);
    return e.exitCode === 0;
  }

  /** Removes a file, or a folder with everything in it. */
  async remove(path: string, opts: FilesystemRequestOpts = {}): Promise<void> {
    if (otherUser(opts.user)) await this.done(`rm -rf -- ${q(path)}`, opts);
    else await within(this.sbx, opts).files.remove(path);
  }

  async rename(oldPath: string, newPath: string, opts: FilesystemRequestOpts = {}): Promise<EntryInfo> {
    await this.done(`mv -- ${q(oldPath)} ${q(newPath)}`, opts);
    return this.getInfo(newPath, opts);
  }

  /**
   * Calls onEvent for each change in a folder. It looks twice a second and needs Python in the sandbox. A rename is a
   * remove and a create.
   */
  async watchDir(path: string, onEvent: (event: FilesystemEvent) => Maybe<unknown>, opts: WatchOpts = {}): Promise<WatchHandle> {
    const proc = await this.sbx.spawn(asUser(watchCommand(path, !!opts.recursive), opts.user), { timeoutMs: opts.timeoutMs ?? 60_000 });
    const lines = new WatchLines();
    const early: FilesystemEvent[] = [];
    while (!lines.ready) {
      const c = await proc.read();
      early.push(...lines.feed(c.stdout));
      if (proc.done) throw fileError(c.stderr, "the folder could not be watched");
    }
    let stopped = false;
    const follow = async () => {
      for (const event of early) await onEvent(event);
      for await (const { stream, data } of proc) {
        if (stopped) return;
        if (stream === "stdout") for (const event of lines.feed(data)) await onEvent(event);
      }
      if (!stopped) commandResult(await proc.wait(), opts.timeoutMs ?? 60_000);
    };
    follow()
      .then(
        () => opts.onExit?.(),
        (e) => opts.onExit?.(stopped ? undefined : e),
      )
      .catch(() => {});
    return new WatchHandle(async () => {
      stopped = true;
      await kill(proc);
    });
  }
}

// -- the sandbox --------------------------------------------------------------

export type SandboxConnectOpts = ConnectionOpts & {
  /** The sandbox ends this long from now. Left out, its time stays as it is. */
  timeoutMs?: number;
};

export interface CreateCodeContextOpts {
  /** The folder it starts in. The home folder unless given. */
  cwd?: string;
  /** "python", the only one with contexts here. */
  language?: string;
  requestTimeoutMs?: number;
}

/** For downloadUrl and uploadUrl. */
export interface SandboxUrlOpts {
  /** Only the sandbox's own user, which E2B code calls "user". */
  user?: string;
  /** How many seconds the link works. */
  useSignatureExpiration?: number;
}

export interface SandboxForkOpts extends ConnectionOpts {
  /** 1 to 10. 1 unless given. */
  count?: number;
  /** The copies' life. */
  timeoutMs?: number;
}

export interface RunCodeOpts {
  /** One of createCodeContext()'s kernels, instead of the sandbox's own. */
  context?: Context | string;
  /** "python" unless given. "javascript", "typescript" and "bash" run as a script. */
  language?: string;
  onStdout?: (o: OutputMessage) => Maybe<unknown>;
  onStderr?: (o: OutputMessage) => Maybe<unknown>;
  onResult?: (r: Result) => Maybe<unknown>;
  onError?: (e: ExecutionError) => Maybe<unknown>;
  envs?: Record<string, string>;
  /** Default 300 s. 0 is the most there is: an hour. */
  timeoutMs?: number;
  requestTimeoutMs?: number;
}

type MetricsOpts = ConnectionOpts & { start?: Date; end?: Date };
type SnapshotListOpts = ConnectionOpts & { sandboxId?: string; limit?: number };

export class Sandbox {
  /** What create() starts when it is given no template. */
  protected static readonly defaultTemplate: string | undefined = undefined;

  readonly commands: Commands;
  readonly files: Filesystem;
  readonly pty: Pty;
  readonly git: Git;
  /** Our own Sandbox, for everything E2B's doesn't have. */
  readonly raw: QrSandbox;
  private exposed = new Map<number, Promise<unknown>>();

  /** Use Sandbox.create() or Sandbox.connect(). */
  constructor(sbx: QrSandbox) {
    this.raw = sbx;
    this.commands = new Commands(sbx);
    this.files = new Filesystem(sbx);
    this.pty = new Pty(sbx);
    this.git = new Git(this.commands);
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
    const o = (typeof a === "string" ? b : a) ?? {};
    const body = createOptions((typeof a === "string" ? a : o.template) ?? this.defaultTemplate, o);
    const client = connectClient(o);
    const { info } = await client.within(o).create(body);
    const sbx = new this(new QrSandbox(client, info)) as InstanceType<S>;
    await sbx.started(o);
    return sbx;
  }

  /** What a new sandbox needs before create() returns it. */
  protected async started(_opts: SandboxOpts): Promise<void> {}

  /** Same as create(), under E2B's older name. autoPause is how ours work unless lifecycle says otherwise. */
  static async betaCreate<S extends typeof Sandbox>(this: S, a?: string | (SandboxOpts & { autoPause?: boolean }), b?: SandboxOpts & { autoPause?: boolean }): Promise<InstanceType<S>> {
    return typeof a === "string" ? this.create(a, b) : this.create(a);
  }

  private static async open<S extends typeof Sandbox>(this: S, sandboxId: string, opts: ConnectionOpts = {}): Promise<InstanceType<S>> {
    const client = connectClient(opts);
    return new this(new QrSandbox(client, (await client.within(opts).get(sandboxId)).info)) as InstanceType<S>;
  }

  /** The sandbox, running: a paused one is resumed. Throws SandboxNotFoundError for one that ended. */
  static async connect<S extends typeof Sandbox>(this: S, sandboxId: string, opts: SandboxConnectOpts = {}): Promise<InstanceType<S>> {
    return (await this.open(sandboxId, opts)).connect(opts);
  }

  /** Same as connect(), under E2B's older name. */
  static async resume<S extends typeof Sandbox>(this: S, sandboxId: string, opts: SandboxConnectOpts = {}): Promise<InstanceType<S>> {
    return this.connect(sandboxId, opts);
  }

  async connect(opts: SandboxConnectOpts = {}): Promise<this> {
    const { status } = await this.raw.refresh();
    if (status === "stopped" || status === "error") throw new SandboxNotFoundError(`Sandbox ${this.sandboxId} was not found: it is ${status === "stopped" ? "stopped" : "in an error state"}`);
    if (status !== "running" && status !== "starting") await this.raw.resume();
    if (opts.timeoutMs !== undefined) await this.setTimeout(opts.timeoutMs);
    return this;
  }

  /** The running and paused sandboxes, newest first. Read it page by page, or await it for all of them. */
  static list(opts: SandboxListOpts = {}): SandboxPaginator {
    return new SandboxPaginator(async () => {
      const client = connectClient(opts).within(opts);
      return (await client.list(listFilters(opts.query))).map((s) => sandboxInfo(s, client.previewDomain));
    }, opts.limit);
  }

  static async kill(sandboxId: string, opts: ConnectionOpts = {}): Promise<boolean> {
    try {
      return await (await this.open(sandboxId, opts)).kill();
    } catch (e) {
      if (e instanceof SandboxNotFoundError) return false;
      throw e;
    }
  }

  /** Ends the sandbox. false when there is none. */
  async kill(_opts?: ConnectionOpts): Promise<boolean> {
    try {
      await this.raw.destroy();
      return true;
    } catch (e) {
      if (e instanceof SandboxNotFoundError) return false;
      throw e;
    }
  }

  static async setTimeout(sandboxId: string, timeoutMs: number, opts: ConnectionOpts = {}): Promise<void> {
    await (await this.open(sandboxId, opts)).setTimeout(timeoutMs);
  }

  /** The sandbox ends this many milliseconds from now. */
  async setTimeout(timeoutMs: number, _opts?: ConnectionOpts): Promise<void> {
    await this.raw.setTimeout(seconds(timeoutMs));
  }

  static async getInfo(sandboxId: string, opts: ConnectionOpts = {}): Promise<SandboxInfo> {
    return (await this.open(sandboxId, opts)).getInfo();
  }

  /** Its template, times, size and state. */
  async getInfo(_opts?: ConnectionOpts): Promise<SandboxInfo> {
    return sandboxInfo(await this.raw.refresh(), this.sandboxDomain);
  }

  async isRunning(_opts?: ConnectionOpts): Promise<boolean> {
    return (await this.raw.refresh()).status === "running";
  }

  static async getMetrics(sandboxId: string, opts: MetricsOpts = {}): Promise<SandboxMetrics[]> {
    return (await this.open(sandboxId, opts)).getMetrics(opts);
  }

  /** CPU, memory and disk over time. */
  async getMetrics({ start, end }: MetricsOpts = {}): Promise<SandboxMetrics[]> {
    const rows = sandboxMetrics(await this.raw.metrics(start ? 168 : undefined), this.raw.info.diskGb);
    return rows.filter((m) => (!start || m.timestamp >= start) && (!end || m.timestamp <= end));
  }

  static async pause(sandboxId: string, opts: ConnectionOpts = {}): Promise<boolean> {
    return (await this.open(sandboxId, opts)).pause();
  }

  /** Pauses it, keeping memory, files and processes. false when it was paused already. Resume with connect(). */
  async pause(_opts?: ConnectionOpts): Promise<boolean> {
    if (sandboxState((await this.raw.refresh()).status) === "paused") return false;
    await this.raw.pause();
    return true;
  }

  static betaPause(sandboxId: string, opts: ConnectionOpts = {}): Promise<boolean> {
    return this.pause(sandboxId, opts);
  }

  /** Same as pause(), under E2B's older name. */
  betaPause(): Promise<boolean> {
    return this.pause();
  }

  static async fork<S extends typeof Sandbox>(this: S, sandboxId: string, opts: SandboxForkOpts = {}): Promise<(InstanceType<S> | Error)[]> {
    return (await this.open(sandboxId, opts)).fork(opts);
  }

  /**
   * Running copies of it with its memory, programs and files, while it goes on. One entry for each: a Sandbox, or
   * the error that says why that copy didn't start.
   */
  async fork({ count = 1, timeoutMs }: SandboxForkOpts = {}): Promise<(this | Error)[]> {
    if (!Number.isInteger(count) || count < 1 || count > 10) throw new InvalidArgumentError("fork makes 1 to 10 copies at a time");
    const r = await this.raw.clone({ count, timeoutSec: timeoutMs === undefined ? undefined : seconds(timeoutMs) });
    const status: Record<string, number> = { busy: 503, rate_limited: 429 };
    const copy = this.constructor as new (sbx: QrSandbox) => this;
    return [...r.sandboxes.map((s) => new copy(s)), ...r.errors.map((e) => translate(new SandboxesError(status[e.code] ?? 500, e.code, e.message)) as Error)];
  }

  static async createSnapshot(sandboxId: string, opts: ConnectionOpts & { name?: string } = {}): Promise<SnapshotInfo> {
    return (await this.open(sandboxId, opts)).createSnapshot(opts);
  }

  /** Saves the files as they are now. Sandbox.create(snapshot.snapshotId) starts from them. */
  async createSnapshot(opts: ConnectionOpts & { name?: string } = {}): Promise<SnapshotInfo> {
    return snapshotInfo(await this.raw.snapshot(opts.name));
  }

  static listSnapshots(opts: SnapshotListOpts = {}): SnapshotPaginator {
    return snapshots(() => connectClient(opts).within(opts), opts);
  }

  /** This sandbox's snapshots. */
  listSnapshots(opts: Omit<SnapshotListOpts, "sandboxId"> = {}): SnapshotPaginator {
    return snapshots(() => clientOf(this.raw), { ...opts, sandboxId: this.sandboxId });
  }

  /** false when there is none. */
  static async deleteSnapshot(snapshotId: string, opts: ConnectionOpts = {}): Promise<boolean> {
    try {
      await connectClient(opts).within(opts).deleteSnapshot(snapshotId);
      return true;
    } catch (e) {
      if (e instanceof NotFoundError) return false;
      throw e;
    }
  }

  static async updateNetwork(sandboxId: string, network: SandboxNetworkUpdate, opts: ConnectionOpts = {}): Promise<void> {
    await (await this.open(sandboxId, opts)).updateNetwork(network);
  }

  /** Changes which hosts it can reach: allowOut, denyOut and allowInternetAccess. */
  async updateNetwork(network: SandboxNetworkUpdate, _opts?: ConnectionOpts): Promise<void> {
    const { mode, allow = [], deny = [] } = egress(undefined, network) ?? { mode: "open" as const };
    await this.raw.setEgress({ mode, allow, deny });
  }

  /**
   * The preview host for a port, like E2B's: `${port}-${id}.quietrobot.dev`.
   * The first call exposes the port publicly (it is live within a moment); await exposePort() to be sure, or to make
   * it private. A port that is already shared stays as it is, private ones too.
   */
  getHost(port: number): string {
    this.share(port).catch(() => {});
    return this.raw.host(port);
  }

  /** @internal Exposes the port publicly, unless it is shared already: this or another program may have made it private. */
  share(port: number): Promise<unknown> {
    let shared = this.exposed.get(port);
    if (!shared) {
      shared = this.raw.ports.list().then((ports) => ports.find((p) => p.port === port && !p.expired) ?? this.raw.ports.expose(port, "public"));
      this.remember(port, shared);
    }
    return shared;
  }

  /** Keeps what a port was last shared as, until that fails. */
  private remember(port: number, shared: Promise<unknown>) {
    this.exposed.set(port, shared);
    shared.catch(() => {
      if (this.exposed.get(port) === shared) this.exposed.delete(port);
    });
  }

  /**
   * A link that downloads the file with no API key. useSignatureExpiration is in seconds, 7 days at most. E2B's lasts
   * as long as the sandbox when you leave it out; ours lasts a day.
   */
  downloadUrl(path: string, opts: SandboxUrlOpts = {}): Promise<string> {
    return this.fileUrl(path, "read", opts);
  }

  /**
   * A link that uploads the file with no API key: POST it as multipart/form-data, or PUT its bytes. With no path, a
   * form's file goes in the home folder under its own name. It lasts as downloadUrl's does.
   */
  uploadUrl(path = "./", opts: SandboxUrlOpts = {}): Promise<string> {
    return this.fileUrl(path, "write", opts);
  }

  private async fileUrl(path: string, access: "read" | "write", { user, useSignatureExpiration: seconds = 86_400 }: SandboxUrlOpts): Promise<string> {
    if (otherUser(user)) throw new InvalidArgumentError(`A file link reads and writes as the sandbox's own user, not as ${user}`);
    // A duration can't be under a minute, but a time can.
    const expiry = seconds >= 60 ? { expiresIn: Math.floor(seconds) } : { expiresAt: new Date(Date.now() + seconds * 1000) };
    return (await ourErrors(this.raw.files.link(path, { access, ...expiry }))).url;
  }

  /** Exposes a port and returns its full URL. Private URLs need the token or the share link. */
  async exposePort(port: number, access: "public" | "private" = "public") {
    // A getHost() before this may still be sharing the port publicly, and must not have the last word.
    const before = this.exposed.get(port) ?? Promise.resolve();
    const p = before.catch(() => {}).then(() => this.raw.ports.expose(port, access));
    this.remember(port, p);
    return p;
  }

  /**
   * A Python kernel of its own, starting in the folder cwd: cells run with runCode's context option share variables
   * with each other only.
   */
  async createCodeContext(opts: CreateCodeContextOpts = {}): Promise<Context> {
    contextLanguage(opts.language);
    return { ...(await ourErrors(this.raw.createCodeContext({ cwd: opts.cwd }))), language: "python" };
  }

  async listCodeContexts(): Promise<Context[]> {
    return (await ourErrors(this.raw.codeContexts())).map((c) => ({ ...c, language: "python" }));
  }

  /** Clears a context's variables and ends a cell still running in it. */
  async restartCodeContext(context: Context | string): Promise<void> {
    await ourErrors(this.raw.restartCode(contextId(context)));
  }

  /** Ends a context and what its cells started. */
  async removeCodeContext(context: Context | string): Promise<void> {
    await ourErrors(this.raw.removeCodeContext(contextId(context)));
  }

  /**
   * Runs Python in a kernel that keeps variables between calls, like a notebook.
   *
   * language "javascript", "typescript" or "bash" runs the code as a script instead: nothing is kept between calls,
   * and only what it prints comes back. A cell that runs past timeoutMs throws TimeoutError. The callbacks are called
   * once the cell has ended.
   */
  async runCode(code: string, opts: RunCodeOpts = {}): Promise<Execution> {
    if (opts.context && opts.language) throw new InvalidArgumentError("Give runCode a context or a language, not both");
    const context = opts.context && contextId(opts.context);
    const timeoutMs = opts.timeoutMs === undefined ? 300_000 : opts.timeoutMs || 3_600_000;
    const script = scriptCommand(opts.language);
    const x = script
      ? scriptExecution(await this.raw.exec(script, { stdin: code, env: opts.envs, timeoutMs, sudo: "auto" }), timeoutMs)
      : cellExecution(await ourErrors(this.raw.runCode(code, { env: opts.envs, timeoutMs, context })), timeoutMs);
    for (const line of x.logs.stdout) await opts.onStdout?.(new OutputMessage(line));
    for (const line of x.logs.stderr) await opts.onStderr?.(new OutputMessage(line, undefined, true));
    for (const r of x.results) await opts.onResult?.(r);
    if (x.error) await opts.onError?.(x.error);
    return x;
  }
}

function snapshots(client: () => ClientType, opts: SnapshotListOpts): SnapshotPaginator {
  return new SnapshotPaginator(async () => {
    const rows = await client().snapshots();
    // One with memory can't be given to Sandbox.create, which starts from files.
    return rows.filter((s) => s.kind !== "memory" && (!opts.sandboxId || s.sourceSandboxId === opts.sandboxId)).map(snapshotInfo);
  }, opts.limit);
}

export default Sandbox;
