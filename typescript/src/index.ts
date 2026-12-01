/**
 * Quiet Robot Sandboxes: TypeScript client.
 *
 *   const qr = new Sandboxes({ apiKey: process.env.QR_API_KEY });
 *   const sbx = await qr.create({ egress: { mode: "allowlist", allow: ["pypi.org"] } });
 *   const run = await sbx.exec("python3 -c 'print(42)'");
 *   await sbx.destroy();
 */

declare const process: { env: Record<string, string | undefined> } | undefined;

/** The hosted service. Change it with scripts/set-sdk-base-url.sh so both SDKs stay in step. */
export const DEFAULT_BASE_URL = "https://sandboxes.quietrobot.ai";

export type EgressMode = "deny" | "allowlist" | "open";

export interface SandboxInfo {
  id: string;
  name: string | null;
  status: "starting" | "running" | "paused" | "stopped" | "error";
  template: string;
  region: string | null;
  cpuClass: "standard" | "performance";
  /** Set when the sandbox runs on a reserved machine. */
  reservationId: string | null;
  /** When the sandbox was paused, if it is paused. */
  pausedAt: string | null;
  /** The snapshot this sandbox started from, if any. */
  fromSnapshotId: string | null;
  /** True when the sandbox was handed out from a pre-started VM instead of booting one. */
  warmStart: boolean;
  cpus: number;
  memoryMb: number;
  egress: { mode: EgressMode; allow: string[]; deny: string[]; maxMode: EgressMode };
  /** Names of the secrets this sandbox may use through the gateway. */
  secrets: string[];
  identity: { hosts: string[] };
  autoPauseSec: number | null;
  lastActiveAt: string | null;
  metadata: Record<string, string>;
  error: string | null;
  createdAt: string;
  startedAt: string | null;
  deadlineAt: string;
  endedAt: string | null;
  /** Only on create with run: the first command's execution, or why it couldn't run. */
  run?: Execution | { error: { code: string; message: string } };
}

export interface Execution {
  id: string;
  sandboxId: string;
  status: "pending_approval" | "running" | "completed" | "denied" | "failed";
  cmd: string;
  cwd: string | null;
  envKeys: string[];
  exitCode: number | null;
  stdout: string | null;
  stderr: string | null;
  durationMs: number | null;
  timedOut: boolean | null;
  requestedBy: { kind: string; id: string | null; label: string | null };
  approval: { reason: string; decidedBy: string | null; decidedAt: string | null; note: string | null } | null;
  createdAt: string;
  finishedAt: string | null;
}

export interface AuditEvent {
  seq: number;
  sandboxId: string | null;
  actorKind: string;
  actorLabel: string | null;
  action: string;
  detail: Record<string, unknown>;
  createdAt: string;
}

export interface Reservation {
  id: string;
  size: "2x4" | "4x8" | "8x16";
  name: string;
  cpus: number;
  memoryMb: number;
  region: string;
  term: "annual" | "monthly";
  priceMonthly: number;
  status: "active" | "cancelled";
  /** The sandbox running on this machine, if any. */
  inUseBy: string | null;
  createdAt: string;
  cancelledAt: string | null;
}

export interface SnapshotInfo {
  id: string;
  name: string | null;
  status: "creating" | "ready";
  sizeBytes: number;
  sourceSandboxId: string | null;
  createdAt: string;
}

export interface CreateOptions {
  name?: string;
  template?: string;
  /** standard = shared CPU (cheaper), performance = dedicated CPU (Team plan). */
  cpuClass?: "standard" | "performance";
  cpus?: 1 | 2 | 4 | 8 | 16;
  memoryMb?: number;
  timeoutSec?: number;
  /** Region code, e.g. "us-virginia" or "eu-frankfurt". Performance CPUs run in US and European regions only. */
  region?: string;
  /** Run on one of your reserved machines; size, CPU class and region come from it. */
  reservationId?: string;
  /** Start with the files from this snapshot. */
  snapshotId?: string;
  /** Set false to always boot a fresh VM rather than take a pre-started one. */
  pool?: boolean;
  /**
   * Network rules. allow and deny take domains (pypi.org, *.github.com), IP
   * addresses and CIDR ranges, with an optional port (db.example.com:5432).
   * maxMode is the widest mode the sandbox may be switched to later.
   */
  egress?: { mode?: EgressMode; allow?: string[]; deny?: string[]; maxMode?: EgressMode };
  env?: Record<string, string>;
  /**
   * Secrets (added with secrets.set) this sandbox may use without holding
   * them. Each arrives as an env var with a stand-in value; send calls to
   * `$QR_GATEWAY_URL/<host>/<path>` with the stand-in where the key goes.
   * Needs egress mode allowlist or open.
   */
  secrets?: string[];
  /** Hosts this sandbox may prove itself to with QR_IDENTITY_TOKEN (checked against /api/v1/identity/jwks.json). */
  identity?: { hosts: string[] };
  /** Pause after this many seconds (60 to 86400) with no calls. Any command or file call wakes it again. */
  autoPauseSec?: number;
  metadata?: Record<string, string>;
  /** A first command to run as soon as the sandbox is up, in the same request. Its result is in sandbox.info.run. */
  run?: { cmd: string; cwd?: string; env?: Record<string, string>; timeoutMs?: number };
}

export interface SecretInfo {
  name: string;
  /** The only hosts the value may be sent to. */
  hosts: string[];
  createdAt: string;
  updatedAt: string;
  lastUsedAt: string | null;
}

export interface ExecOptions {
  cwd?: string;
  env?: Record<string, string>;
  timeoutMs?: number;
  /** Wait for a person when a policy rule holds the command. Default true. */
  waitForApproval?: boolean;
  /** How long to wait for that person. Default 30 minutes. */
  approvalTimeoutMs?: number;
  onPending?: (e: Execution) => void;
}

export class SandboxesError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
    this.name = "SandboxesError";
  }
}

/** Thrown by exec() when a person denies the command. */
export class CommandDeniedError extends SandboxesError {
  constructor(public execution: Execution) {
    super(403, "denied", `Command denied by ${execution.approval?.decidedBy ?? "an approver"}${execution.approval?.note ? `: ${execution.approval.note}` : ""}`);
    this.name = "CommandDeniedError";
  }
}

export interface ClientOptions {
  apiKey?: string;
  baseUrl?: string;
  fetch?: typeof fetch;
}

export class Sandboxes {
  private apiKey: string;
  private base: string;
  private f: typeof fetch;

  constructor(opts: ClientOptions = {}) {
    const env = typeof process !== "undefined" && process ? process.env : ({} as Record<string, string | undefined>);
    this.apiKey = opts.apiKey ?? env.QR_API_KEY ?? "";
    if (!this.apiKey) throw new Error("Pass apiKey or set QR_API_KEY");
    this.base = (opts.baseUrl ?? env.QR_BASE_URL ?? DEFAULT_BASE_URL).replace(/\/$/, "") + "/api/v1";
    this.f = opts.fetch ?? fetch;
  }

  /** @internal */
  async request<T>(method: string, path: string, body?: unknown, raw = false): Promise<T> {
    const isBytes = body instanceof Uint8Array || body instanceof ArrayBuffer || typeof body === "string";
    const res = await this.f(this.base + path, {
      method,
      headers: {
        Authorization: `Bearer ${this.apiKey}`,
        ...(body !== undefined && !isBytes ? { "Content-Type": "application/json" } : {}),
      },
      body: body === undefined ? undefined : isBytes ? (body as BodyInit) : JSON.stringify(body),
    });
    if (!res.ok) {
      const j = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
      throw new SandboxesError(res.status, j?.error?.code ?? "http_error", j?.error?.message ?? `HTTP ${res.status}`);
    }
    return (raw ? new Uint8Array(await res.arrayBuffer()) : await res.json()) as T;
  }

  /**
   * Keys and tokens a sandbox can use without holding them. Values are
   * write-only: list() shows names and hosts, never values.
   */
  readonly secrets = {
    list: async (): Promise<SecretInfo[]> => (await this.request<{ secrets: SecretInfo[] }>("GET", "/secrets")).secrets,
    /** Adds a secret, or replaces the value and hosts of one with the same name. */
    set: (name: string, value: string, hosts: string[]): Promise<SecretInfo> => this.request<SecretInfo>("POST", "/secrets", { name, value, hosts }),
    delete: (name: string): Promise<SecretInfo> => this.request<SecretInfo>("DELETE", `/secrets/${encodeURIComponent(name)}`),
  };

  async create(opts: CreateOptions = {}): Promise<Sandbox> {
    return new Sandbox(this, await this.request<SandboxInfo>("POST", "/sandboxes", opts));
  }

  async get(id: string): Promise<Sandbox> {
    return new Sandbox(this, await this.request<SandboxInfo>("GET", `/sandboxes/${id}`));
  }

  async list(status?: SandboxInfo["status"]): Promise<SandboxInfo[]> {
    const r = await this.request<{ sandboxes: SandboxInfo[] }>("GET", `/sandboxes${status ? `?status=${status}` : ""}`);
    return r.sandboxes;
  }

  async snapshots(): Promise<SnapshotInfo[]> {
    return (await this.request<{ snapshots: SnapshotInfo[] }>("GET", "/snapshots")).snapshots;
  }

  async deleteSnapshot(id: string): Promise<SnapshotInfo> {
    return this.request<SnapshotInfo>("DELETE", `/snapshots/${id}`);
  }

  async reservations(): Promise<Reservation[]> {
    return (await this.request<{ reservations: Reservation[] }>("GET", "/reservations")).reservations;
  }

  async execution(id: string): Promise<Execution> {
    return this.request<Execution>("GET", `/executions/${id}`);
  }

  async audit(opts: { before?: number; limit?: number; action?: string } = {}): Promise<AuditEvent[]> {
    const q = new URLSearchParams(Object.entries(opts).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]));
    return (await this.request<{ events: AuditEvent[] }>("GET", `/audit?${q}`)).events;
  }
}

export class Sandbox {
  constructor(private client: Sandboxes, public info: SandboxInfo) {}

  get id() {
    return this.info.id;
  }

  async refresh() {
    this.info = await this.client.request<SandboxInfo>("GET", `/sandboxes/${this.id}`);
    return this.info;
  }

  /**
   * Runs a shell command. If a policy rule holds it for approval, waits until a
   * person decides (unless waitForApproval is false). Throws CommandDeniedError
   * if they deny it.
   */
  async exec(cmd: string, opts: ExecOptions = {}): Promise<Execution> {
    let e = await this.client.request<Execution>("POST", `/sandboxes/${this.id}/exec`, {
      cmd,
      cwd: opts.cwd,
      env: opts.env,
      timeoutMs: opts.timeoutMs,
    });
    // "running" means the API answered before a long command finished; always wait for it.
    if (e.status === "pending_approval" ? opts.waitForApproval === false : e.status !== "running") return e;
    if (e.status === "pending_approval") opts.onPending?.(e);
    const until = Date.now() + (opts.approvalTimeoutMs ?? 30 * 60_000);
    let delay = 1000;
    while (e.status === "pending_approval" || e.status === "running") {
      if (Date.now() > until) throw new SandboxesError(408, "approval_timeout", `No decision on ${e.id} in time`);
      await new Promise((r) => setTimeout(r, delay));
      delay = Math.min(delay * 1.5, 5000);
      e = await this.client.execution(e.id);
    }
    if (e.status === "denied") throw new CommandDeniedError(e);
    return e;
  }

  readonly files = {
    read: (path: string) =>
      this.client.request<Uint8Array>("GET", `/sandboxes/${this.id}/files?path=${encodeURIComponent(path)}`, undefined, true),
    readText: async (path: string) => new TextDecoder().decode(await this.files.read(path)),
    write: (path: string, data: string | Uint8Array | ArrayBuffer) =>
      this.client.request<{ path: string; bytes: number }>("PUT", `/sandboxes/${this.id}/files?path=${encodeURIComponent(path)}`, data),
    remove: (path: string) =>
      this.client.request<{ path: string }>("DELETE", `/sandboxes/${this.id}/files?path=${encodeURIComponent(path)}`),
    list: (path?: string) =>
      this.client.request<{ path: string; entries: { name: string; path: string; type: string; size: number; modified: string }[] }>(
        "GET",
        `/sandboxes/${this.id}/files/list${path ? `?path=${encodeURIComponent(path)}` : ""}`,
      ),
  };

  /**
   * Freezes the sandbox. Memory, files and running processes are kept, and
   * paused time isn't billed. If memory can't be restored on resume, the
   * sandbox restarts with its files kept. Fails with 409 paused_storage_full
   * when the organization's paused sandboxes already hold the disk its plan
   * allows (10 GB on Free, 50 GB on Team).
   */
  async pause() {
    this.info = await this.client.request<SandboxInfo>("POST", `/sandboxes/${this.id}/pause`);
    return this.info;
  }

  /**
   * Saves a copy of the sandbox's files (its home folder, including packages
   * installed there). The sandbox keeps running. Start new sandboxes from it
   * with create({ snapshotId }).
   */
  async snapshot(name?: string): Promise<SnapshotInfo> {
    return this.client.request<SnapshotInfo>("POST", `/sandboxes/${this.id}/snapshots`, { name });
  }

  /** Resumes a paused sandbox with the session time it had left. */
  async resume() {
    this.info = await this.client.request<SandboxInfo>("POST", `/sandboxes/${this.id}/resume`);
    return this.info;
  }

  /** Changes the network rules while the sandbox runs. Fields left out keep their value. */
  async setEgress(egress: { mode?: EgressMode; allow?: string[]; deny?: string[] }) {
    this.info = await this.client.request<SandboxInfo>("PUT", `/sandboxes/${this.id}/egress`, egress);
    return this.info;
  }

  /** Resets the deadline to now + timeoutSec. */
  async setTimeout(timeoutSec: number) {
    this.info = await this.client.request<SandboxInfo>("POST", `/sandboxes/${this.id}/timeout`, { timeoutSec });
    return this.info;
  }

  async executions(): Promise<Execution[]> {
    return (await this.client.request<{ executions: Execution[] }>("GET", `/sandboxes/${this.id}/executions`)).executions;
  }

  async audit(): Promise<AuditEvent[]> {
    return (await this.client.request<{ events: AuditEvent[] }>("GET", `/sandboxes/${this.id}/audit`)).events;
  }

  async destroy() {
    this.info = await this.client.request<SandboxInfo>("DELETE", `/sandboxes/${this.id}`);
    return this.info;
  }
}
