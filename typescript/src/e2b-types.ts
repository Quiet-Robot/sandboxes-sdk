/**
 * What the E2B-compatible layer is built from: errors with E2B's names, its options as ours, and our answers in its
 * shapes. Import them from "@quietrobot/sandboxes/e2b".
 */

import {
  CommandDeniedError,
  type CodeRun,
  type CreateOptions,
  type EgressMode,
  type Execution as OurExecution,
  Sandboxes,
  SandboxesError,
  type SandboxInfo as OurSandboxInfo,
  type SnapshotInfo as OurSnapshotInfo,
} from "./index.js";

export const ALL_TRAFFIC = "0.0.0.0/0";

// -- errors -------------------------------------------------------------------

/** The API error an E2B-named one was made from. */
type Source = { status: number; code: string; retryAfter?: number };
type Kind = [name: string, status: number, code: string];

/** The base of the errors a sandbox call throws. A SandboxesError underneath, with its status, code and message. */
export class SandboxError extends SandboxesError {
  constructor(message = "", from?: Source, kind: Kind = ["SandboxError", 0, "sandbox_error"]) {
    super(from?.status || kind[1], from?.code ?? kind[2], message, from?.retryAfter);
    this.name = kind[0];
  }

  get statusCode(): number | undefined {
    return this.status || undefined;
  }

  /** A denied command is one too, under our own name for it: E2B has no approvals. */
  static [Symbol.hasInstance](e: unknown): boolean {
    return Function.prototype[Symbol.hasInstance].call(this, e) || (this === SandboxError && e instanceof CommandDeniedError);
  }
}

/** A command, a cell or a request ran past its time limit. */
export class TimeoutError extends SandboxError {
  constructor(message: string, from?: Source, kind: Kind = ["TimeoutError", 408, "timeout"]) {
    super(message, from, kind);
  }
}

export class InvalidArgumentError extends SandboxError {
  constructor(message: string, from?: Source) {
    super(message, from, ["InvalidArgumentError", 400, "invalid_request"]);
  }
}

export class NotEnoughSpaceError extends SandboxError {
  constructor(message: string, from?: Source) {
    super(message, from, ["NotEnoughSpaceError", 507, "no_space"]);
  }
}

export class NotFoundError extends SandboxError {
  constructor(message: string, from?: Source, kind: Kind = ["NotFoundError", 404, "not_found"]) {
    super(message, from, kind);
  }
}

export class FileNotFoundError extends NotFoundError {
  constructor(message: string, from?: Source) {
    super(message, from, ["FileNotFoundError", 404, "not_found"]);
  }
}

export class SandboxNotFoundError extends NotFoundError {
  constructor(message: string, from?: Source) {
    super(message, from, ["SandboxNotFoundError", 404, "not_found"]);
  }
}

/** The sandbox was stopped, paused or reached its time limit. */
export class SandboxNotRunningError extends TimeoutError {
  constructor(message: string, from?: Source) {
    super(message, from, ["SandboxNotRunningError", 409, "not_running"]);
  }
}

export class SandboxUnreachableError extends TimeoutError {
  constructor(message: string, from?: Source) {
    super(message, from, ["SandboxUnreachableError", 502, "unreachable"]);
  }
}

export class TemplateError extends SandboxError {
  constructor(message: string, from?: Source, kind: Kind = ["TemplateError", 0, "template_error"]) {
    super(message, from, kind);
  }
}

export class TemplateNotFoundError extends TemplateError {
  constructor(message: string, from?: Source) {
    super(message, from, ["TemplateNotFoundError", 404, "template_not_found"]);
  }
}

export class RateLimitError extends SandboxError {
  constructor(message: string, from?: Source) {
    super(message, from, ["RateLimitError", 429, "rate_limited"]);
  }
}

/** The API key is missing or wrong. Like E2B's, not a SandboxError. */
export class AuthenticationError extends SandboxesError {
  constructor(message: string, from?: Source) {
    super(from?.status ?? 401, from?.code ?? "unauthorized", message);
    this.name = "AuthenticationError";
  }
}

/** No room right now; try again shortly. Like E2B's, not a SandboxError. */
export class ServiceBusyError extends SandboxesError {
  constructor(message: string, from?: Source) {
    super(from?.status ?? 503, from?.code ?? "busy", message, from?.retryAfter);
    this.name = "ServiceBusyError";
  }
}

const OURS = [SandboxError, AuthenticationError, ServiceBusyError, CommandDeniedError];

/** One of our API errors as the E2B error a caller would look for. Anything else is given back as it came. */
export function translate(e: unknown): unknown {
  if (!(e instanceof SandboxesError) || OURS.some((c) => e instanceof c)) return e;
  const text = e.message;
  if (e.status === 401) return new AuthenticationError(text, e);
  if (e.status === 404) {
    if (e.code === "file_error" || e.code === "agent_error") return new FileNotFoundError(text, e);
    return e.code === "not_found" ? new SandboxNotFoundError(text, e) : new NotFoundError(text, e);
  }
  if (e.code === "not_running") return new SandboxNotRunningError(text, e);
  if (e.status === 429) return new RateLimitError(text, e);
  if (e.status === 503) return new ServiceBusyError(text, e);
  if (e.status === 408) return new TimeoutError(text, e);
  if (/no space left/i.test(text)) return new NotEnoughSpaceError(text, e);
  if (e.status === 400 && text.startsWith("Unknown template")) {
    return new TemplateNotFoundError(`${text}. E2B's own templates and the ones you built there aren't here: build yours at https://quietrobot.ai/docs/sandboxes/templates`, e);
  }
  return e.status === 400 ? new InvalidArgumentError(text, e) : new SandboxError(text, e);
}

// -- the client ---------------------------------------------------------------

export interface ConnectionOpts {
  /** Defaults to $QR_API_KEY. An E2B key is passed over for it. */
  apiKey?: string;
  /** Our API address; defaults to $QR_BASE_URL or the hosted service. */
  domain?: string;
  /** For starting a sandbox, connecting to one and file calls. */
  requestTimeoutMs?: number;
  /** Ends the call early. */
  signal?: AbortSignal;
}

type Limits = Pick<ConnectionOpts, "requestTimeoutMs" | "signal">;

/** Our client, throwing E2B's errors. */
export class Client extends Sandboxes {
  private limits?: Limits;

  /** The same client, with every request held to these limits. */
  within(limits: Limits): Client {
    const c: Client = Object.create(this);
    c.limits = limits;
    return c;
  }

  /** @internal */
  override requestSignal(): AbortSignal | undefined {
    const { requestTimeoutMs: ms, signal } = this.limits ?? {};
    const all = [ms ? AbortSignal.timeout(ms) : undefined, signal].filter((s) => s !== undefined);
    return all.length > 1 ? AbortSignal.any(all) : all[0];
  }

  /** @internal */
  override async request<T>(...args: Parameters<Sandboxes["request"]>): Promise<T> {
    try {
      return await super.request<T>(...args);
    } catch (e) {
      if (!(e instanceof SandboxesError) && (e as Error)?.name === "TimeoutError") {
        throw new TimeoutError("Request timed out. The 'requestTimeoutMs' option can be used to increase this timeout");
      }
      throw translate(e);
    }
  }

  /** @internal */
  override async settle(...args: Parameters<Sandboxes["settle"]>): Promise<OurExecution> {
    try {
      return await super.settle(...args);
    } catch (e) {
      throw translate(e);
    }
  }
}

/**
 * A client from E2B's options. An E2B key or address is passed over for ours, so an app that still sets E2B_API_KEY
 * and passes it along works once QR_API_KEY is set.
 */
export function connectClient(o: ConnectionOpts = {}): Client {
  const env = typeof process !== "undefined" && process ? process.env : ({} as Record<string, string | undefined>);
  let { apiKey, domain } = o;
  // An address given with an E2B key is where that key belongs, such as a self-hosted E2B: ours never goes there.
  if (apiKey?.startsWith("e2b_")) domain = undefined;
  if (!apiKey || apiKey.startsWith("e2b_")) {
    const given = apiKey;
    apiKey = env.QR_API_KEY || (env.E2B_API_KEY?.startsWith("qr_") ? env.E2B_API_KEY : undefined);
    if (given && !apiKey) throw new AuthenticationError("That is an E2B key. Set QR_API_KEY, or pass a Quiet Robot key: https://quietrobot.ai/app/dashboard/keys");
  }
  if (domain && /(^|\.)e2b\.(dev|app)$/.test(domain.replace(/^.*:\/\//, "").replace(/[/:].*$/, ""))) domain = undefined;
  try {
    return new Client({ apiKey, baseUrl: !domain || domain.includes("://") ? domain || undefined : `https://${domain}` });
  } catch (e) {
    throw (e as Error).message.includes("API key") ? new AuthenticationError((e as Error).message) : e;
  }
}

// -- options ------------------------------------------------------------------

export interface SandboxNetworkUpdate {
  /** Hosts, addresses or ranges it may reach. */
  allowOut?: string | string[];
  denyOut?: string | string[];
  allowInternetAccess?: boolean;
}

export interface SandboxNetworkOpts extends SandboxNetworkUpdate {
  /** Only true, as it is unless you ask otherwise. For a port that isn't public, use exposePort(port, "private"). */
  allowPublicTraffic?: boolean;
}

export interface SandboxLifecycle {
  /** "pause" (as ours do unless asked) keeps the sandbox when its time is up; "kill" deletes it. */
  onTimeout?: "pause" | "kill" | { action: "pause" | "kill" };
  autoResume?: boolean;
}

export interface SandboxOpts extends ConnectionOpts {
  template?: string;
  metadata?: Record<string, string>;
  envs?: Record<string, string>;
  /** Sandbox lifetime. Default 5 minutes, like E2B. */
  timeoutMs?: number;
  cpuCount?: number;
  memoryMB?: number;
  /** true: egress open. false: no network. Left out: your policy's default. */
  allowInternetAccess?: boolean;
  network?: SandboxNetworkOpts;
  lifecycle?: SandboxLifecycle;
  /** Volumes by the folder they go in: { "/home/sandbox/data": "my-volume" }. */
  volumeMounts?: Record<string, string | { name: string }>;
  idempotencyKey?: string;
  /** Accepted and not used: a sandbox is always reached with your key. */
  secure?: boolean;
  /** Anything else our create() takes: region, egress, secrets, durable, volumes... */
  quietrobot?: CreateOptions;
}

/** E2B's own template names, and the one of ours that has the same tools. */
const TEMPLATES: Record<string, string> = { "code-interpreter-v1": "code-interpreter", "code-interpreter-beta": "code-interpreter", "ubuntu:24.04": "ubuntu:24.04", "ubuntu-24.04": "ubuntu-24.04" };

/**
 * The name one of your own templates has here for the name E2B knew it by: lowercase letters, digits and dashes.
 * my_template:v2 is my-template-v2. A name that is allowed here stays as it is, such as my--app.
 */
export function ownTemplate(name: string): string {
  if (/^(tpl_.*|[a-z][a-z0-9-]{1,47})$/.test(name)) return name;
  // E2B's names can start with the team's, and end with the default tag.
  const own = name.split("/").pop()!.replace(/:(latest|default)$/, "");
  return own.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

export function egress(allowInternetAccess: boolean | undefined, network: SandboxNetworkUpdate = {}): { mode: EgressMode; allow?: string[]; deny?: string[] } | undefined {
  const { allowOut, denyOut, allowInternetAccess: also, allowPublicTraffic, ...other } = network as SandboxNetworkOpts;
  if (allowPublicTraffic === false) throw new InvalidArgumentError('network.allowPublicTraffic can\'t be false here. Share each port with exposePort(port, "private"): getHost() makes a port public');
  const hosts = (key: string, value: unknown): string[] => {
    if (typeof value === "function") throw new InvalidArgumentError(`network.${key} takes a list of hosts here, not a function`);
    return typeof value === "string" ? [value] : [...((value as string[]) ?? [])];
  };
  const unknown = Object.entries(other).find(([, v]) => v);
  if (unknown) throw new InvalidArgumentError(`network.${unknown[0]} isn't supported here. See https://quietrobot.ai/docs/sandboxes/network`);
  let internet = also ?? allowInternetAccess;
  let allow = hosts("allowOut", allowOut);
  const denied = hosts("denyOut", denyOut);
  const deny = denied.filter((d) => d !== ALL_TRAFFIC);
  let closed = deny.length !== denied.length || internet === false;
  if (allow.includes(ALL_TRAFFIC)) {
    allow = [];
    closed = false;
    internet = true;
  }
  // With E2B an allow list only opens what a deny list closed, so an allow list alone leaves the rest open.
  if (closed) return allow.length ? { mode: "allowlist", allow } : { mode: "deny" };
  if (deny.length) return { mode: "open", deny };
  return internet || allow.length ? { mode: "open" } : undefined;
}

/** Sandbox.create's options as our create() takes them. */
export function createOptions(template: string | undefined, o: SandboxOpts): CreateOptions {
  for (const name of ["mcp", "iam"]) if ((o as Record<string, unknown>)[name]) throw new InvalidArgumentError(`${name} isn't supported here`);
  const ours: CreateOptions = {
    timeoutSec: seconds(o.timeoutMs ?? 300_000),
    env: o.envs,
    metadata: o.metadata,
    egress: egress(o.allowInternetAccess, o.network),
    cpus: o.cpuCount as CreateOptions["cpus"],
    memoryMb: o.memoryMB,
    idempotencyKey: o.idempotencyKey,
  };
  if (template && /^(sna?p|dsk)_/.test(template)) ours.snapshotId = template;
  else if (template) ours.template = TEMPLATES[template] ?? ownTemplate(template);
  if (o.volumeMounts) ours.volumes = Object.entries(o.volumeMounts).map(([path, v]) => ({ name: typeof v === "string" ? v : v.name, path }));
  const end = o.lifecycle?.onTimeout;
  if ((typeof end === "object" ? end.action : end) === "kill") ours.ephemeral = true;
  return { ...ours, ...o.quietrobot };
}

/** A sandbox's life in our unit, at least the 10 seconds the API takes. */
export const seconds = (ms: number) => Math.max(10, Math.round(ms / 1000));

export const q = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;

/** Whether files and commands for this user need sudo. Ours is `sandbox`, which E2B code calls `user`. */
export const otherUser = (user?: string): user is string => !!user && user !== "user" && user !== "sandbox";

/** A path as that user means it: a relative one is in their home folder. */
export function pathFor(path: string, user?: string): string {
  if (path.startsWith("/")) return path;
  const home = user === "root" ? "/root" : otherUser(user) ? `/home/${user}` : "/home/sandbox";
  return path ? `${home}/${path}` : home;
}

/**
 * What runs a command as root, or as another user, with the environment the sandbox has. sudo starts PATH afresh, even with -E, so the
 * template's own is put back, for tools in a folder of their own. The system's folders stay first: a program that
 * `sandbox` left in one of the others can't stand in for one of theirs.
 */
export const sudo = (user = "root") => `sudo -E ${user === "root" ? "" : `-u ${q(user)} `}PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"`;

/**
 * The command as it has to run for that user. Root goes through sudo in plain sight, so an approval rule on sudo sees
 * it. It changes folder after sudo: `sandbox` can't enter /root.
 */
export function asUser(cmd: string, user?: string, shell?: readonly string[], cwd = ""): string {
  if (shell !== undefined) {
    if (!Array.isArray(shell) || !shell[0]) throw new InvalidArgumentError('shell is a list: the program and its arguments, such as ["/bin/sh", "-c"]');
    cmd = [...shell, cmd].map(q).join(" ");
  }
  if (!otherUser(user)) return cmd;
  if (cwd || user === "root") cmd = `cd -- ${q(pathFor(cwd, user))} || exit; ${cmd}`;
  return `${sudo(user)} bash -c ${q(cmd)}`;
}

// -- commands -----------------------------------------------------------------

export interface CommandResult {
  exitCode: number;
  error?: string;
  stdout: string;
  stderr: string;
}

/** Thrown when a command exits with a non-zero code. */
export class CommandExitError extends SandboxError implements CommandResult {
  constructor(private result: CommandResult) {
    const why = result.error ?? `Command exited with code ${result.exitCode}`;
    super(result.stderr && !why.includes(result.stderr) ? `${why}\n${result.stderr}` : why, undefined, ["CommandExitError", 0, "command_exit"]);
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

/** A command that never finished (the sandbox stopped answering) has no exit code, and didn't work. */
export const exitCodeOf = (e: OurExecution): number => e.exitCode ?? (e.status === "completed" ? 0 : 1);

/** A finished execution as a CommandResult. Throws when it failed or ran out of time. */
export function commandResult(e: OurExecution, limitMs?: number): CommandResult {
  const stdout = e.stdout ?? "";
  const stderr = e.stderr ?? "";
  if (e.timedOut) {
    const late = new TimeoutError(`The command ran past its time limit${limitMs ? ` of ${limitMs / 1000} s` : ""} and was stopped. Pass a longer 'timeoutMs', or 0 for none`);
    throw Object.assign(late, { stdout, stderr });
  }
  const r: CommandResult = { exitCode: exitCodeOf(e), error: e.status === "failed" ? stderr || "Command failed" : undefined, stdout, stderr };
  if (r.exitCode !== 0) throw new CommandExitError(r);
  return r;
}

export interface ProcessInfo {
  pid: string;
  cmd: string;
  status: string;
  args: string[];
  envs: Record<string, string>;
  cwd?: string;
}

export const processInfo = (e: OurExecution): ProcessInfo => ({ pid: e.id, cmd: e.cmd, status: e.status, args: [], envs: {}, cwd: e.cwd ?? undefined });

// -- files --------------------------------------------------------------------

// Not enums, so that a plain "dir" compares and type-checks too.
export const FileType = { FILE: "file", DIR: "dir", SYMLINK: "symlink" } as const;
export type FileType = (typeof FileType)[keyof typeof FileType];

export const FilesystemEventType = { CHMOD: "chmod", CREATE: "create", REMOVE: "remove", RENAME: "rename", WRITE: "write" } as const;
export type FilesystemEventType = (typeof FilesystemEventType)[keyof typeof FilesystemEventType];

export interface WriteInfo {
  name: string;
  type: FileType;
  path: string;
  size: number;
}

/** A file or folder. mode, permissions, owner and group come with files.getInfo(), not with list(). */
export interface EntryInfo extends WriteInfo {
  modifiedTime?: Date;
  mode?: number;
  permissions?: string;
  owner?: string;
  group?: string;
  symlinkTarget?: string;
}

export interface FilesystemEvent {
  name: string;
  type: FilesystemEventType;
}

export const nameOf = (path: string) => path.replace(/\/+$/, "").split("/").pop() ?? path;

export function entry(e: { name: string; type: string; path: string; size: number; modified?: string | null }): EntryInfo {
  return {
    name: e.name,
    type: e.type === "dir" || e.type === "directory" ? "dir" : e.type === "symlink" ? "symlink" : "file",
    path: e.path,
    size: e.size,
    modifiedTime: e.modified ? new Date(e.modified) : undefined,
  };
}

/** Prints one entry's fields, each on its own line, for entryFromStat. */
export function statCommand(path: string): string {
  const p = q(path);
  return `test -e ${p} -o -L ${p} || exit 44; realpath -ms -- ${p}; stat -c "%a\n%A\n%U\n%G\n%Y\n%s\n%F" -- ${p}; readlink -- ${p} || true`;
}

export function entryFromStat(path: string, e: OurExecution): EntryInfo {
  if (e.exitCode === 44) throw new FileNotFoundError(`${path}: no such file or directory`);
  const out = (e.stdout ?? "").split("\n");
  if (e.exitCode !== 0 || out.length < 8) throw new SandboxError(e.stderr || `could not read ${path}`);
  const [full, mode, permissions, owner, group, modified, size, kind, target] = out;
  return {
    name: nameOf(full),
    type: kind === "directory" ? "dir" : kind === "symbolic link" ? "symlink" : "file",
    path: full,
    size: Number(size),
    modifiedTime: new Date(Number(modified) * 1000),
    mode: parseInt(mode, 8),
    permissions,
    owner,
    group,
    symlinkTarget: kind === "symbolic link" && target ? target : undefined,
  };
}

/**
 * Runs in the sandbox and prints a line for each change under a folder. It compares two looks half a second apart, so
 * a file made and removed in between isn't told, and a rename is a remove and a create. The Python SDK has the same.
 */
const WATCHER = `
import json, os, sys, time
root, deep = sys.argv[1], sys.argv[2] == "1"
def look():
    seen, todo = {}, [""]
    while todo:
        at = todo.pop()
        try: found = list(os.scandir(os.path.join(root, at)))
        except OSError: continue
        for f in found:
            name = os.path.join(at, f.name)
            try: s = f.stat(follow_symlinks=False)
            except OSError: continue
            seen[name] = (s.st_ino, s.st_mode, None if f.is_dir(follow_symlinks=False) else (s.st_mtime_ns, s.st_size))
            if deep and f.is_dir(follow_symlinks=False): todo.append(name)
    return seen
try: os.listdir(root)
except OSError as e: sys.exit(f"{root}: {e.strerror}")
was = look()
print("ready", flush=True)
while True:
    time.sleep(0.5)
    now = look()
    for n in was.keys() - now.keys(): print(json.dumps(["remove", n]))
    for n, s in now.items():
        w = was.get(n)
        if w is None or w[0] != s[0]: print(json.dumps(["create", n]))
        if (w is None and s[2] and s[2][1]) or (w and w[2] != s[2]): print(json.dumps(["write", n]))
        if w and w[0] == s[0] and w[1] != s[1]: print(json.dumps(["chmod", n]))
    sys.stdout.flush()
    was = now
`;

export const watchCommand = (path: string, recursive: boolean) => `exec python3 -c ${q(WATCHER)} ${q(path)} ${recursive ? 1 : 0}`;

/** A failed file command as an error. */
export function fileError(stderr: string | null | undefined, otherwise: string): SandboxError {
  const why = stderr?.trim() || otherwise;
  return why.includes("No such file") ? new FileNotFoundError(why) : new SandboxError(why);
}

/** Turns the watcher's output, which comes in pieces, into events. */
export class WatchLines {
  ready = false;
  private rest = "";

  feed(text: string): FilesystemEvent[] {
    const lines = (this.rest + text).split("\n");
    this.rest = lines.pop()!;
    const out: FilesystemEvent[] = [];
    for (const line of lines) {
      if (line === "ready") this.ready = true;
      else if (line) {
        const [type, name] = JSON.parse(line) as [FilesystemEventType, string];
        out.push({ name, type });
      }
    }
    return out;
  }
}

// -- sandboxes ----------------------------------------------------------------

/** Any other of our states, such as "stopped", is that word. */
export type SandboxState = "running" | "paused" | (string & {});

/** Ours that E2B calls paused: a call or connect() wakes them. */
const PAUSED: OurSandboxInfo["status"][] = ["pausing", "paused", "archived"];

export const sandboxState = (status: OurSandboxInfo["status"]): SandboxState => (PAUSED.includes(status) ? "paused" : status);

export interface SandboxInfo {
  sandboxId: string;
  templateId: string;
  name?: string;
  metadata: Record<string, string>;
  startedAt: Date;
  endAt: Date;
  state: SandboxState;
  cpuCount: number;
  memoryMB: number;
  sandboxDomain?: string;
}

export function sandboxInfo(s: OurSandboxInfo, domain?: string): SandboxInfo {
  return {
    sandboxId: s.id,
    templateId: s.template,
    name: s.name ?? undefined,
    metadata: s.metadata ?? {},
    startedAt: new Date(s.startedAt ?? s.createdAt),
    endAt: new Date(s.deadlineAt),
    state: sandboxState(s.status),
    cpuCount: s.cpus,
    memoryMB: s.memoryMb,
    sandboxDomain: domain,
  };
}

export interface SandboxListOpts extends ConnectionOpts {
  query?: { metadata?: Record<string, string>; state?: SandboxState[] };
  /** How many a page holds. */
  limit?: number;
}

/** Sandbox.list's options as our list() takes them. Like E2B, running and paused ones unless asked. */
export function listFilters(query: SandboxListOpts["query"] = {}) {
  const wanted = query.state?.length ? query.state : ["running", "paused"];
  return { status: wanted.flatMap((s) => (s === "paused" ? PAUSED : [s as OurSandboxInfo["status"]])), metadata: query.metadata, limit: 500 };
}

type Pages<T> = { readonly hasNext: boolean; nextItems(): Promise<T[]> };

/** What a list call returns: read it page by page as E2B's, or await it for all of them as an array. */
export class Paginator<T> implements Pages<T>, PromiseLike<T[] & Pages<T>> {
  private rows?: Promise<T[]>;
  private at = 0;
  hasNext = true;
  nextToken?: string;

  constructor(
    private load: () => Promise<T[]>,
    private limit?: number,
  ) {}

  private all(): Promise<T[]> {
    return (this.rows ??= this.load());
  }

  async nextItems(): Promise<T[]> {
    if (!this.hasNext) throw new SandboxError("No more items to fetch");
    const rows = await this.all();
    const page = rows.slice(this.at, this.limit ? this.at + this.limit : undefined);
    this.at += page.length;
    this.hasNext = this.at < rows.length;
    return page;
  }

  // The array pages too: E2B's list() isn't a promise, but code often awaits it before it calls nextItems().
  then<A = T[] & Pages<T>, B = never>(ok?: ((rows: T[] & Pages<T>) => A | PromiseLike<A>) | null, no?: ((e: unknown) => B | PromiseLike<B>) | null): Promise<A | B> {
    const paged = async () =>
      Object.defineProperties([...(await this.all())], {
        hasNext: { get: () => this.hasNext },
        nextItems: { value: () => this.nextItems() },
      }) as T[] & Pages<T>;
    return paged().then(ok, no);
  }
}

export class SandboxPaginator extends Paginator<SandboxInfo> {}

export interface SandboxMetrics {
  timestamp: Date;
  cpuCount: number;
  cpuUsedPct: number;
  memUsed: number;
  memTotal: number;
  diskUsed: number;
  diskTotal: number;
}

export function sandboxMetrics(m: Record<string, unknown>, diskGb = 8): SandboxMetrics[] {
  const { cpus, memoryMb, samples } = m as { cpus: number; memoryMb: number; samples?: { at: string; cpuPct?: number; memoryMb?: number; diskMb?: number }[] };
  const mb = 1024 * 1024;
  return (samples ?? []).map((x) => ({
    timestamp: new Date(x.at),
    cpuCount: cpus,
    cpuUsedPct: x.cpuPct ?? 0,
    memUsed: (x.memoryMb ?? 0) * mb,
    memTotal: memoryMb * mb,
    diskUsed: (x.diskMb ?? 0) * mb,
    diskTotal: diskGb * 1024 * mb,
  }));
}

export interface SnapshotInfo {
  snapshotId: string;
  names: string[];
}

export const snapshotInfo = (s: OurSnapshotInfo): SnapshotInfo => ({ snapshotId: s.id, names: s.name ? [s.name] : [] });

export class SnapshotPaginator extends Paginator<SnapshotInfo> {}

// -- runCode ------------------------------------------------------------------

/** A printed line. */
export class OutputMessage {
  constructor(
    readonly line: string,
    /** When it was handed to you, in nanoseconds since 1970. */
    readonly timestamp: number = Date.now() * 1e6,
    readonly error: boolean = false,
  ) {}
  toString(): string {
    return this.line;
  }
}

export class ExecutionError {
  constructor(
    public name: string,
    public value: string,
    public traceback: string,
  ) {}
}

const FORMATS = ["text", "html", "markdown", "svg", "png", "jpeg", "pdf", "latex", "json", "javascript", "data", "chart"] as const;

/** A value a cell showed: the last expression (isMainResult), a display() or a figure. */
export class Result {
  readonly text?: string;
  readonly html?: string;
  readonly markdown?: string;
  readonly svg?: string;
  /** Base64, as jpeg is. */
  readonly png?: string;
  readonly jpeg?: string;
  readonly pdf?: string;
  readonly latex?: string;
  readonly json?: any;
  readonly javascript?: string;
  readonly data?: Record<string, unknown>;
  readonly chart?: any;
  readonly extra?: any;

  constructor(
    readonly raw: Record<string, any>,
    readonly isMainResult: boolean,
  ) {
    for (const f of FORMATS) if (raw[f] !== undefined) (this as Record<string, unknown>)[f] = raw[f];
  }

  formats(): string[] {
    return FORMATS.filter((f) => this[f] !== undefined);
  }

  toJSON(): Record<string, any> {
    return Object.fromEntries(this.formats().map((f) => [f, this[f as keyof Result]]));
  }
}

export interface Logs {
  stdout: string[];
  stderr: string[];
}

/** runCode()'s answer. */
export class Execution {
  constructor(
    public results: Result[] = [],
    public logs: Logs = { stdout: [], stderr: [] },
    public error?: ExecutionError,
    public executionCount?: number,
  ) {}
  /** The value of the cell's last expression. */
  get text(): string | undefined {
    return this.results.find((r) => r.isMainResult)?.text;
  }
  toJSON() {
    return { results: this.results, logs: this.logs, error: this.error };
  }
}

/** The languages runCode() takes besides Python, and the command that runs a file of it from stdin. */
const SCRIPTS: Record<string, string> = {
  bash: "bash -s",
  sh: "bash -s",
  javascript: "node -",
  js: "node -",
  typescript: "node --input-type=module-typescript -",
  ts: "node --input-type=module-typescript -",
};

/** undefined for Python, which goes to the kernel. */
export function scriptCommand(language = "python"): string | undefined {
  const name = language.toLowerCase();
  if (["python", "python3", "py"].includes(name)) return undefined;
  if (!Object.hasOwn(SCRIPTS, name)) throw new InvalidArgumentError(`runCode runs Python, JavaScript, TypeScript and Bash here, not ${language}`);
  return SCRIPTS[name];
}

const lines = (s: string | null) => (s ? s.split(/(?<=\n)/) : []);

const lateCell = (limitMs: number) =>
  new TimeoutError(`The cell ran past its time limit of ${limitMs / 1000} s and was stopped. Variables set before it are kept. Pass a longer 'timeoutMs'`);

export function scriptExecution(e: OurExecution, limitMs: number): Execution {
  if (e.timedOut) throw lateCell(limitMs);
  const err = e.stderr ?? "";
  const last = err.trim().split("\n").pop() || `exit code ${exitCodeOf(e)}`;
  return new Execution([], { stdout: lines(e.stdout), stderr: lines(err) }, exitCodeOf(e) ? new ExecutionError("Error", last, err) : undefined);
}

/** Our runCode answer as an Execution. Throws when the cell ran out of time. */
export function cellExecution(r: CodeRun, limitMs: number): Execution {
  if (r.error?.name === "ContextNotFound") throw new NotFoundError(r.error.value);
  if (r.error?.name === "TimeoutError" && r.execution?.timedOut) throw lateCell(limitMs);
  const results = r.results.map(({ main, ...x }) => new Result(x, !!main));
  return new Execution(results, { stdout: lines(r.stdout), stderr: lines(r.stderr) }, r.error ? new ExecutionError(r.error.name, r.error.value, r.error.traceback) : undefined);
}

/** A Python kernel of its own: what createCodeContext returns, for runCode's context option. */
export interface Context {
  id: string;
  language: string;
  /** The folder it started in. */
  cwd: string;
}

export function contextLanguage(language = "python"): void {
  if (!["python", "python3", "py"].includes(language.toLowerCase())) {
    throw new InvalidArgumentError(`Only Python has contexts here. runCode(code, { language: "${language}" }) runs ${language} as a script`);
  }
}

export const contextId = (context: Context | string): string => (typeof context === "string" ? context : context.id);

/** For the errors our own Sandbox throws without asking the API, which Client doesn't see. */
export async function ourErrors<T>(call: Promise<T>): Promise<T> {
  try {
    return await call;
  } catch (e) {
    throw translate(e);
  }
}

/** Here so that a library that names itself to E2B's SDK can keep doing so. It changes nothing. */
export class ConnectionConfig {
  static setIntegration(_integration?: string): void {}
}
