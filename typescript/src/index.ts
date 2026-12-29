/**
 * Quiet Robot Sandboxes: TypeScript client.
 *
 *   const qr = new Sandboxes({ apiKey: process.env.QR_API_KEY });
 *   const sbx = await qr.create({ egress: { mode: "allowlist", allow: ["pypi.org"] } });
 *   const run = await sbx.exec("python3 -c 'print(42)'");
 *   await sbx.destroy();
 */

import { KERNEL_B64 } from "./kernel.js";
import { pack } from "./pack.js";

declare const process: { env: Record<string, string | undefined> } | undefined;

/** The hosted service. Change it with scripts/set-sdk-base-url.sh so both SDKs stay in step. */
export const DEFAULT_BASE_URL = "https://api.quietrobot.ai";
/** This package's version, sent as the User-Agent (scripts/set-sdk-version.sh keeps it in step). */
export const SDK_VERSION = "0.13.0";
/** Browsers refuse a User-Agent from page code, so it is only sent from Node.js, Bun and Deno. */
const USER_AGENT: Record<string, string> =
  typeof (globalThis as { window?: unknown }).window === "undefined" ? { "User-Agent": `quietrobot-sandboxes-js/${SDK_VERSION}` } : {};

/** Where preview URLs live until an API answer says otherwise. */
export const DEFAULT_PREVIEW_DOMAIN = "quietrobot.dev";

/** The sandbox user's home folder. Relative paths (files and cwd) are relative to it. */
export const HOME = "/home/sandbox";

/** A cwd as the API needs it: absolute, with relative paths and ~ taken from the home folder. */
function homePath(p?: string): string | undefined {
  if (!p) return p;
  if (p === "~") return HOME;
  if (p.startsWith("~/")) return `${HOME}/${p.slice(2)}`;
  return p.startsWith("/") ? p : `${HOME}/${p}`;
}

export type EgressMode = "deny" | "allowlist" | "open";

/** Our templates. Any name you gave one of your own templates works too. */
export type OfficialTemplate =
  | "base" | "minimal" | "code-interpreter" | "browser" | "desktop" | "coding-agent" | "t3-code"
  | "postgres" | "github-runner" | "github-runner-full"
  | "browser-agent" | "docker" | "ubuntu";

/** A template you built from a Dockerfile (POST /templates). */
export interface TemplateInfo {
  id: string;
  name: string;
  description: string | null;
  /** ready once a build has finished; a template keeps its last good image while a rebuild runs. */
  status: "building" | "ready" | "failed";
  /** Which of our templates it's built on; null when it is built on another image. */
  base: OfficialTemplate | null;
  /** The image it is built on when that isn't one of ours. */
  image?: string | null;
  sizeBytes: number | null;
  /** What each new sandbox runs. */
  start?: TemplateStartInfo | null;
  /** The size of a sandbox that names none. */
  cpus?: number | null;
  memoryMb?: number | null;
  warnings?: string[];
  builds?: TemplateBuild[];
  [k: string]: unknown;
}

/** A command every new sandbox of a template runs. A create waits until something listens on port, or readyCmd exits 0. */
export interface TemplateStart {
  cmd: string;
  cwd?: string;
  env?: Record<string, string>;
  port?: number;
  readyCmd?: string;
  /** How long a create waits, up to 75 seconds. */
  timeoutSec?: number;
}

/** A template's start command as the API shows it: the names of its variables, never their values. */
export interface TemplateStartInfo {
  cmd: string;
  cwd: string | null;
  env: string[];
  port: number | null;
  readyCmd: string | null;
  timeoutSec: number | null;
}

/** The files a template's Dockerfile copies: a folder's path, a gzipped tar, or the id sendTemplateFiles() gave. */
export type TemplateFiles = string | Uint8Array;

/** A saved login to a private registry. Its password is never returned. */
export interface RegistryLogin {
  id: string;
  /** What it covers: a registry (ghcr.io) or part of one (ghcr.io/acme). */
  address: string;
  username: string;
  createdAt: string;
  updatedAt: string;
  /** When a build last used it. */
  lastUsedAt: string | null;
}

export interface TemplateBuild {
  id: string;
  templateId: string | null;
  status: "queued" | "building" | "sealing" | "ready" | "failed" | "cancelled";
  base: string | null;
  image?: string | null;
  error: string | null;
  sizeBytes: number | null;
  /** The end of the build output (templateBuild() only). */
  log?: string;
  createdAt: string;
  startedAt: string | null;
  endedAt: string | null;
}

/** One of our templates, with its default size and the helper that starts its long-running part. */
export interface OfficialTemplateInfo {
  name: OfficialTemplate;
  title?: string;
  [k: string]: unknown;
}

export interface DomainRecord {
  type: "CNAME" | "TXT" | "A";
  name: string;
  value: string;
}

/** Your own domain for a sandbox's shared port (sandboxes.domains). */
export interface DomainInfo {
  id: string;
  hostname: string;
  url: string;
  /** pending until its DNS record is found (domains.verify). */
  status: "pending" | "verified";
  sandboxId: string | null;
  port: number | null;
  /** The port's own setting; null when the port isn't shared now. */
  access: "private" | "public" | null;
  /** What to give people: for a private port, a link that signs the browser in. null while pending. */
  shareUrl: string | null;
  /** The record that proves the domain is yours: cname, or txt for a name that can't have a CNAME. */
  dns: { cname: DomainRecord[]; txt: DomainRecord[] };
  verifiedAt: string | null;
  checkedAt: string | null;
  /** Since when a verified domain's record is missing. After 7 days it goes back to pending. */
  failingSince: string | null;
  createdAt: string;
}

export interface BrowserProxyInfo {
  id: string;
  name: string;
  /** host:port, never the username or password. */
  host: string;
  country: string | null;
  uses: number;
  lastUsedAt: string | null;
  createdAt: string;
}

/** A sandbox's place in a private network (see CreateOptions.privateNetwork). */
export interface PrivateNetwork {
  name: string;
  /** The name it was given there, or null. */
  host: string | null;
  /** The ports the others may reach. */
  ports: number[];
  /** What the others connect to, like "db.internal". */
  address: string;
}

/** A private network and the sandboxes in it. */
export interface PrivateNetworkInfo {
  name: string;
  sandboxes: { id: string; name: string | null; status: string; host: string | null; address: string; ports: number[] }[];
}

export interface SandboxInfo {
  id: string;
  name: string | null;
  status: "starting" | "running" | "pausing" | "paused" | "archived" | "stopped" | "error";
  template: string;
  region: string | null;
  cpuClass: "standard" | "performance";
  /** Set when the sandbox runs on a reserved machine. */
  reservationId: string | null;
  /** When the sandbox was paused, if it is paused. */
  pausedAt: string | null;
  /** The snapshot this sandbox started from, if any. */
  fromSnapshotId: string | null;
  /** True when the sandbox was ready before you asked. */
  warmStart: boolean;
  cpus: number;
  memoryMb: number;
  /** Root disk in GB. */
  diskGb?: number;
  /** maxMode: the widest mode the rules can be switched to. locked: started with egress.lock, so it can never be widened. */
  egress: { mode: EgressMode; allow: string[]; deny: string[]; maxMode: EgressMode; locked?: boolean; /** Its traffic leaves from your fixed outbound address. */ fixedAddress?: boolean };
  /** Names of the secrets this sandbox may use through the gateway. */
  secrets: string[];
  /** Per-run limits this sandbox adds to its secrets' own budgets, if any. */
  secretBudgets?: Record<string, KeyLimit> | null;
  identity: { hosts: string[] };
  /** Channels it may use from inside, or ["*"] for all. */
  channels?: string[];
  /** The private network it is in, or null. */
  privateNetwork?: PrivateNetwork | null;
  /** Wallets it may ask to sign transactions from inside (see Wallets). */
  wallets?: string[];
  autoPauseSec: number | null;
  lastActiveAt: string | null;
  /**
   * Saved (the default): kept through pauses, the time limit and a lost host,
   * and, on a paid plan, kept until destroyed (Free: deleted 7 days after its last use). false: ephemeral,
   * deleted when it stops.
   */
  durable?: boolean;
  /** The same flag in words: "persistent" is durable, "ephemeral" is deleted when it stops. Switch with persist() and release(). */
  mode?: "ephemeral" | "persistent";
  /**
   * Saved sandboxes only: how long a pause keeps the whole machine (memory, running programs, everything on its disk)
   * before only its files are kept. Seconds; 0: until you delete it; null: your plan's default. Change it with keepMachine().
   */
  keepMachineSec?: number | null;
  /** Saved sandboxes only. machineUntil: while paused, when only its files are kept from. deletesAt: when it is deleted if nothing wakes it (ISO times). */
  storage?: { tier: "hot" | "warm" | "cold" | null; sizeBytes: number | null; archivedAt: string | null; machineUntil?: string | null; deletesAt?: string | null } | null;
  metadata: Record<string, string>;
  error: string | null;
  createdAt: string;
  startedAt: string | null;
  /** When the time limit stops it; years away when it has none (see noTimeLimit). */
  deadlineAt: string;
  /** True while it runs with no time limit (timeoutSec 0). */
  noTimeLimit?: boolean;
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
  /** Sites the sandbox's network rules refused while it ran, when that looks like what stopped it, and the step that lets them through. */
  network?: { blocked: { host: string; port: number }[]; help: string } | null;
  requestedBy: { kind: string; id: string | null; label: string | null };
  approval: { reason: string; decidedBy: string | null; decidedAt: string | null; note: string | null } | null;
  createdAt: string;
  finishedAt: string | null;
}

/** What a command that waits for approval would change, tried on a copy of its sandbox. `report` is null until `status` is "ready". */
export interface ExecutionPreview {
  id: string;
  executionId: string;
  sandboxId: string;
  status: "running" | "ready" | "failed";
  /** unclear: something could make the copy behave unlike the sandbox (`report.unclear` says what), so don't read it as safe. */
  verdict: "changes" | "no_changes" | "unclear" | null;
  /** One sentence, such as "Deletes 212 files, git history included." */
  headline: string | null;
  /** True when something ran in the sandbox since: preview it again. Null once the command isn't waiting. */
  outOfDate: boolean | null;
  report: {
    unclear: string[];
    /** Things worth a second look, such as git history going or a file that may hold a key. */
    notes: string[];
    command: { exitCode: number | null; timedOut: boolean; durationMs: number; stdout: string; stderr: string };
    files: {
      created: number;
      modified: number;
      deleted: number;
      bytesDeleted: number;
      /** Up to 300 changes; `cut` is true when there were more. `diff` has the changed lines of small text files. */
      items: {
        path: string;
        change: "created" | "modified" | "deleted";
        type: "file" | "folder" | "link" | "other";
        sizeBefore: number | null;
        sizeAfter: number | null;
        modeBefore?: string;
        modeAfter?: string;
        linesAdded?: number;
        linesRemoved?: number;
        diff?: string;
        diffCut?: boolean;
        /** On a folder made or deleted whole: how many files were in it. They aren't listed one by one. */
        files?: number;
        /** Its name says it may hold a key or a password, so its contents were left out. */
        hidden?: true;
      }[];
      cut: boolean;
    };
    folders: { path: string; created: number; modified: number; deleted: number }[];
    /** Programs it left running. */
    programs: string[];
    /** Sites it tried to reach. The copy has no network. */
    network: { host: string; port: number }[];
    usedRoot: boolean;
    /** Files of the sandbox that weren't on the copy. */
    notCopied: { count: number; examples: string[] };
  } | null;
  error: string | null;
  createdAt: string;
  finishedAt: string | null;
}

/** One read of a live command's output. */
export interface OutputChunk {
  stdout: string;
  stderr: string;
  /** Byte offsets the next read starts from. */
  out: number;
  err: number;
  /** Bytes that fell out of the sandbox's buffer before they were read. */
  missed: number;
  done: boolean;
  exitCode: number | null;
  timedOut: boolean;
}

/** Calls made with your own AI key and their likely cost. usd is estimated at list price; your provider's bill is the record. */
export type AiUse = { requests: number; failed: number; tokensIn: number; tokensOut: number; cacheRead: number; cacheWrite: number; usd: number };
/** GET /usage/ai-keys. source: playground, flow_draft, sandbox or kip. */
/** What `contactSupport` sends. */
export interface ContactSupport {
  /** What you need help with: what happened, what you expected, any ids. */
  message: string;
  /** A short title (default: the topic or the message's first line). */
  subject?: string;
  topic?: "Something isn't working" | "Billing" | "A region or higher limits" | "Account access" | "My account is frozen" | "Feature request" | "Other";
  /** The sandbox it's about, if any. */
  sandboxId?: string;
  /** The Agent Playground run it's about, if any. */
  runId?: string;
}

/** A support request. open: with us; waiting: we answered; closed: done (a reply opens it again). */
export interface SupportRequest {
  id: string;
  number: number;
  subject: string;
  status: "open" | "waiting" | "closed";
  createdAt: string;
  lastMessageAt: string;
}

/** One message on a support request. */
export interface SupportMessage {
  id: string;
  from: "you" | "Quiet Robot";
  authorName: string | null;
  body: string;
  /** File names of attachments sent by email. */
  attachments: string[];
  createdAt: string;
}

export type AiKeyUsage = {
  from: string;
  to: string;
  total: AiUse;
  keys: { key: string; keyRef: string; provider: string; total: AiUse; bySource: (AiUse & { source: string; label: string })[]; byModel: (AiUse & { model: string })[] }[];
  days: (AiUse & { day: string })[];
};

/** Which events of the audit log. */
export interface AuditFilter {
  /** One kind of event, such as "exec.run". */
  action?: string;
  /** From this time on. */
  from?: string | Date;
  /** Before this time. */
  to?: string | Date;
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
  /** manual: files. memory: a running sandbox with its memory and programs (startSnapshot). disk: a whole disk, without memory (create). */
  kind?: "manual" | "memory" | "disk" | "checkpoint" | "step";
  status: "creating" | "ready";
  sizeBytes: number;
  sourceSandboxId: string | null;
  createdAt: string;
  /** When a memory snapshot is deleted. null for the others, a disk snapshot too: they are kept until you delete them. */
  expiresAt?: string | null;
}

/** A message in a channel. */
export interface ChannelMessage {
  channel: string;
  /** Its number in the channel, from 1, in the order messages were sent. */
  seq: number;
  /** Any JSON value, as sent. */
  body: unknown;
  from: { kind: "sandbox" | "api_key" | "user" | "system"; id: string | null; label: string | null };
  createdAt: string;
  /** Set once it was taken (take()): who took it, and when a lease runs out. */
  takenBy?: string;
  takenAt?: string;
  leaseUntil?: string | null;
  doneAt?: string | null;
}

export interface ChannelInfo {
  name: string;
  /** The last message number handed out. */
  lastSeq: number;
  /** Messages kept (7 days, at most 10,000). */
  messages: number;
  /** Messages nobody has taken yet. */
  waiting: number;
  createdAt: string;
  lastMessageAt: string | null;
}

/** What a wallet may sign. Deny by default; amounts are wei (or a token's smallest unit) as decimal strings. */
export interface WalletRules {
  /** Chain ids it may sign for: 11155111 Sepolia, 8453 Base, 1 Ethereum. None: nothing is signed. */
  chains: number[];
  /** Contracts it may call. With `token`, ERC-20 transfer, approve and transferFrom are read and limited. */
  contracts?: { address: string; label?: string; token?: { symbol: string; decimals: number; perTx?: string; perDay?: string } }[];
  /** Addresses it may send to without asking. */
  recipients?: string[];
  /** Native coin signed at once, in wei; above it a person approves. */
  autoApprove?: { perTx: string; perDay: string };
  /** Native coin never signed, even with a person's approval. */
  hardMax?: { perTx?: string; perDay?: string };
  /** The most one transaction's fee may cost, in wei. Default 0.02 ETH. */
  maxFee?: string;
  /** What to do with a contract or recipient not listed. Default "hold". */
  unknown?: "hold" | "refuse";
}

export interface WalletInfo {
  name: string;
  /** Send funds here. The private key is never returned by any call. */
  address: string;
  source: "generated" | "imported";
  rules: WalletRules;
  createdAt: string;
  updatedAt: string;
  lastSignedAt: string | null;
}

export interface WalletRequestInfo {
  id: string;
  wallet?: string;
  sandboxId: string | null;
  status: "signed" | "held" | "approved" | "denied" | "expired" | "refused";
  summary: string;
  reasons: string[];
  chainId: number;
  to: string;
  valueWei: string;
  token?: string;
  tokenAmount?: string;
  txHash: string | null;
  decidedBy: string | null;
  decidedAt: string | null;
  createdAt: string;
  expiresAt: string;
}

/** A transaction to sign. Quantities are decimal strings, 0x hex strings or whole numbers. Send maxFeePerGas (EIP-1559) or gasPrice (legacy). */
export interface WalletTx {
  chainId: number | string;
  nonce: number | string;
  gas: number | string;
  to: string;
  value?: number | string;
  data?: string;
  maxFeePerGas?: number | string;
  maxPriorityFeePerGas?: number | string;
  gasPrice?: number | string;
}

/** What asking a wallet to sign comes back with. Only "signed" has rawTransaction, ready for eth_sendRawTransaction. */
export type SignResult =
  | { status: "signed"; requestId: string; from: string; hash: string; rawTransaction: string }
  | { status: "held"; requestId: string; summary: string; reasons: string[]; expiresAt: string }
  | { status: "refused"; requestId: string; reasons: string[] }
  | { status: "denied" | "expired"; requestId: string };

/**
 * Wallets whose private keys never leave Quiet Robot. Inside a sandbox started
 * with { wallets: ["NAME"] }, `Wallet.inSandbox()` asks for one transaction to
 * be signed at a time, with no key and no login. The wallet's rules sign it,
 * hold it until a person approves it on the dashboard, or refuse it. Only
 * transactions are signed, never raw messages or typed data.
 */
export class Wallet {
  private constructor(private base: string, private f: typeof fetch) {}

  static inSandbox(opts: { url?: string; fetch?: typeof fetch } = {}): Wallet {
    const env = typeof process !== "undefined" && process ? process.env : ({} as Record<string, string | undefined>);
    const base = (opts.url ?? env.QR_WALLET_URL ?? "").replace(/\/$/, "");
    if (!base) throw new Error("No QR_WALLET_URL: start this sandbox with { wallets: [\"<NAME>\"] } to use a wallet from inside it");
    return new Wallet(base, opts.fetch ?? fetch);
  }

  private async req<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await this.f(this.base + path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) {
      const j = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
      throw new SandboxesError(res.status, j?.error?.code ?? "http_error", j?.error?.message ?? `HTTP ${res.status}`);
    }
    return (await res.json()) as T;
  }

  /** The wallets this sandbox was started with, with their addresses and chains. */
  async list(): Promise<{ name: string; address: string; chains: number[] }[]> {
    return (await this.req<{ wallets: { name: string; address: string; chains: number[] }[] }>("GET", "/wallets")).wallets;
  }

  /** Asks the wallet to sign one transaction. Check `status`: only "signed" carries rawTransaction. */
  sign(name: string, tx: WalletTx): Promise<SignResult> {
    return this.req("POST", `/${enc(name)}/sign`, tx);
  }

  /** What became of a request that was held: still held, denied, expired, or signed once a person approved it. */
  request(requestId: string): Promise<SignResult> {
    return this.req("GET", `/requests/${enc(requestId)}`);
  }

  /** Signs, and when the transaction is held for a person, waits (up to timeoutMs, default 10 minutes) for the answer. */
  async signAndWait(name: string, tx: WalletTx, opts: { timeoutMs?: number; pollMs?: number } = {}): Promise<SignResult> {
    let r = await this.sign(name, tx);
    const until = Date.now() + (opts.timeoutMs ?? 600_000);
    while (r.status === "held" && Date.now() < until) {
      await new Promise((ok) => setTimeout(ok, opts.pollMs ?? 3000));
      r = await this.request(r.requestId);
    }
    return r;
  }
}

type ChannelRequest = <T>(method: string, path: string, body?: unknown) => Promise<T>;

/**
 * Channels: messages between your sandboxes, and between them and your own
 * code. Sending to a new name makes a channel. Every reader sees every
 * message (read); take() hands each message to one caller only, for work
 * queues. Outside a sandbox use `new Sandboxes().channels`; inside a sandbox
 * started with { channels: [...] } use `Channels.inSandbox()`, which needs no
 * key.
 */
export class Channels {
  /** @internal */
  constructor(private req: ChannelRequest) {}

  /**
   * Channels from inside a sandbox started with `channels`, through
   * $QR_CHANNELS_URL: no API key, and only this sandbox can use it.
   */
  static inSandbox(opts: { url?: string; fetch?: typeof fetch } = {}): Channels {
    const env = typeof process !== "undefined" && process ? process.env : ({} as Record<string, string | undefined>);
    const base = (opts.url ?? env.QR_CHANNELS_URL ?? "").replace(/\/$/, "");
    if (!base) throw new Error("No QR_CHANNELS_URL: start this sandbox with { channels: [\"<name>\"] } to use channels from inside it");
    const f = opts.fetch ?? fetch;
    return new Channels(async <T,>(method: string, path: string, body?: unknown) => {
      const res = await f(base + path, {
        method,
        headers: body === undefined ? {} : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!res.ok) {
        const j = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
        throw new SandboxesError(res.status, j?.error?.code ?? "http_error", j?.error?.message ?? `HTTP ${res.status}`);
      }
      return (await res.json()) as T;
    });
  }

  /** The channels you can use (inside a sandbox: the ones it was started with). */
  async list(): Promise<ChannelInfo[]> {
    return (await this.req<{ channels: ChannelInfo[] }>("GET", "/")).channels;
  }

  get(name: string): Promise<ChannelInfo> {
    return this.req("GET", `/${enc(name)}`);
  }

  /** Sends any JSON value (64 KB at most). Readers waiting on the channel get it at once. */
  send(name: string, body: unknown): Promise<ChannelMessage> {
    return this.req("POST", `/${enc(name)}/messages`, { body });
  }

  /**
   * Messages after `after` (0 = the oldest kept, "latest" = only new ones),
   * oldest first. `wait` (seconds, up to 25) waits for one when there are none
   * yet. Pass `next` back as `after` to carry on.
   */
  read(name: string, opts: { after?: number | "latest"; limit?: number; wait?: number } = {}): Promise<{ channel: string; messages: ChannelMessage[]; next: number }> {
    return this.req("GET", `/${enc(name)}/messages${query(opts)}`);
  }

  /** Waits for and yields every new message, in order, until `signal` aborts. */
  async *listen(name: string, opts: { after?: number | "latest"; signal?: AbortSignal } = {}): AsyncGenerator<ChannelMessage> {
    let after: number | "latest" = opts.after ?? "latest";
    while (!opts.signal?.aborted) {
      const r = await this.read(name, { after, wait: 25 });
      for (const m of r.messages) yield m;
      after = r.next;
    }
  }

  /**
   * Takes the oldest message nobody has (a work queue: one taker per
   * message), or null when none came within `wait` seconds. With leaseSec it
   * is offered again unless you ack() it in time.
   */
  async take(name: string, opts: { leaseSec?: number; wait?: number } = {}): Promise<ChannelMessage | null> {
    return (await this.req<{ message: ChannelMessage | null }>("POST", `/${enc(name)}/take`, opts)).message;
  }

  /** Marks a message you took with a lease as done. */
  ack(name: string, seq: number): Promise<ChannelMessage> {
    return this.req("POST", `/${enc(name)}/messages/${seq}/ack`);
  }
}

/** A saved login for the Quiet Robot Agent Browser. */
export interface BrowserLoginInfo {
  id: string;
  name: string;
  /** The websites it is for. */
  sites: string[];
  /** Someone has signed in and saved it. */
  signedIn: boolean;
  sizeBytes: number;
  savedAt: string | null;
  savedBy: string | null;
  lastUsedAt: string | null;
  /** Sandboxes started with it. */
  uses: number;
  /** What the vault can type (sandbox.fillLogin); never the values. */
  vault: { username: string | null; hasPassword: boolean; hasTwoStep: boolean; setAt: string | null; fills: number };
  createdAt: string;
}

export interface VolumeInfo {
  id: string;
  name: string;
  /** exclusive: one sandbox at a time. shared: a live folder many sandboxes mount at once. */
  mode?: "exclusive" | "shared";
  /** Shared volumes only: peer (default: a write survives the loss of a machine) or local (faster, but the last few seconds of writes can be lost if the machine fails). */
  durability?: "peer" | "local";
  sizeBytes: number | null;
  createdAt: string;
  [k: string]: unknown;
}

/** What rewind() did. */
export interface RewindResult {
  sandbox: SandboxInfo;
  /** With saveCurrent: the files as they were just before, to rewind back to. */
  savedSnapshot: SnapshotInfo | null;
  /** Template services (such as Postgres) stopped for the rewind and started again. */
  restarted?: string[];
  /** A service that didn't start again, and the command that starts it. */
  warnings?: string[];
}

export interface PortInfo {
  port: number;
  access: "private" | "public";
  /** The address's name, e.g. "meeting-meter-k7qm2x". */
  name?: string | null;
  /** The preview URL, e.g. https://meeting-meter-k7qm2x.quietrobot.dev. A private one needs shareUrl or the token (header X-QR-Preview-Token). */
  url: string;
  /** The link to give people. Private: a short link (https://s.quietrobot.dev/...) that signs a browser in and lands on url. Public: url. Null once the port has expired. */
  shareUrl?: string | null;
  token?: string | null;
  /** When the port stops answering (ISO 8601), or null for never. */
  expiresAt?: string | null;
  /** Past expiresAt: every request to the port is refused. */
  expired?: boolean;
}

/** When a shared port or link stops working: a duration ("30m", "1h", "24h", "7d", "2w", or seconds) or a time. */
export type Expiry = { expiresIn: string | number } | { expiresAt: string | Date };

/** One port to share. Leave expiresIn and expiresAt out to keep the port's current expiry (none for a new port); expiresAt: null lifts it. */
export interface PortSpec {
  port: number;
  access?: "private" | "public";
  /** Words for the address, such as "meeting-meter" (a short random tail is added). Left out: the port keeps its address. */
  name?: string;
  expiresIn?: string | number;
  expiresAt?: string | Date | null;
}

/** expose() options: the words of the address, and when it stops answering. */
export interface ExposeOptions {
  name?: string;
  expiresIn?: string | number;
  expiresAt?: string | Date | null;
}

export type FileAccess = "read" | "write";

/** For files.link(). */
export type FileLinkOptions = Partial<Expiry> & {
  /** read (the default) downloads the file, write uploads it. */
  access?: FileAccess;
};

/** A signed link to one file, from files.link(). */
export interface FileLink {
  url: string;
  path: string;
  access: FileAccess;
  expiresAt: string;
}

/** One of a private port's short links, from ports.links(). */
export interface PortLinkInfo {
  code: string;
  shareUrl: string;
  /** The port's own link (its shareUrl); revoking it gives the port a new one. */
  standing: boolean;
  expiresAt: string | null;
  expired: boolean;
  createdAt: string;
}

/** A private link to one port, from ports.link(). */
export interface PortLink {
  port: number;
  /** The link's code, for ports.revokeLink(). */
  code: string;
  url: string;
  shareUrl: string;
  token: string;
  /** When the link stops working: the time asked for, or the port's own expiry if sooner. */
  expiresAt: string | null;
}

/** What a sandbox token lets a web page do. "output" reads the commands named in executions. */
export type SandboxTokenAllow = "terminal" | "output" | "files:read" | "files:write";

export interface CreateTokenOptions {
  allow: SandboxTokenAllow[];
  /** The sites whose pages may use it, such as "https://app.example.com". */
  origins: string[];
  /** With "output": the commands whose output it may read, by execution id. */
  executions?: string[];
  name?: string;
  /** "15m" (the default) to "24h", or seconds. */
  expiresIn?: string | number;
  expiresAt?: string | Date;
}

/** How sandbox.ssh.create lets someone in. */
export interface CreateSshOptions {
  /** One line of a .pub file. Then `ssh <sandbox id>@…` works for whoever holds its private key. Left out: a token, which is the SSH user name. */
  publicKey?: string;
  name?: string;
  /** "1h" unless you say. At most 24h, or 30d with a publicKey. */
  expiresIn?: string | number;
  expiresAt?: string | Date;
}

/** A way into a sandbox over SSH (sandbox.ssh). */
export interface SshAccess {
  id: string;
  sandboxId: string;
  name: string | null;
  type: "token" | "public_key";
  /** The public key's, as ssh-keygen -l shows it. */
  fingerprint: string | null;
  status: "active" | "expired" | "revoked";
  /** What to run on your computer. Null in a list for one with a token, since the command holds it. */
  command: string | null;
  createdBy: string | null;
  expiresAt: string;
  createdAt: string;
  lastUsedAt: string | null;
}

/** An SSH access just made. `token` is shown this once, and is null with a public key. */
export type CreatedSshAccess = SshAccess & { command: string; token: string | null; user: string; host: string; port: number };

/** A token one web page uses one sandbox with (sandbox.tokens). */
export interface SandboxTokenInfo {
  id: string;
  sandboxId: string;
  name: string | null;
  allow: SandboxTokenAllow[];
  origins: string[];
  executions: string[];
  status: "active" | "expired" | "revoked";
  /** The API key that made it. It stops with that key. */
  keyId: string;
  expiresAt: string;
  createdAt: string;
  lastUsedAt: string | null;
}

const isoTime = (t: string | Date | null | undefined) => (t instanceof Date ? t.toISOString() : t);

/** What logs.search() looks for. */
export interface LogSearch {
  /** One sandbox, by id or name. Every sandbox when left out. */
  sandboxId?: string;
  /** Words in a command, what it printed, or a host it connected to, matched as written in any case. */
  q?: string;
  /** "activity" (the default) is everything but allowed connections. */
  kind?: "activity" | "commands" | "network" | "all";
  /** Only what failed: commands that exited with an error, sandbox errors, blocked connections. */
  failed?: boolean;
  /** The last 24 hours when left out. */
  from?: string | Date;
  to?: string | Date;
  /** The `next` of the answer before, for older entries. */
  before?: number;
  /** 1 to 200, 50 when left out. */
  limit?: number;
  /** How much of each command's output to answer with, 0 to 16000 characters, 2000 when left out. */
  outputChars?: number;
}

/** One thing that happened in a sandbox. Secrets we recognize are hidden. */
export interface LogEntry {
  id: number;
  at: string;
  action: string;
  text: string;
  failed: boolean;
  actor: string | null;
  sandbox: { id: string; name: string | null };
  /** On a command that ended. */
  command?: {
    executionId: string;
    cmd: string;
    exitCode: number | null;
    timedOut: boolean;
    durationMs: number | null;
    stdout: string;
    stderr: string;
    outputCut: boolean;
    outputDeletedAt: string | null;
  };
}

/** What to search with `logs.searchAll()`. */
export interface LogSearchAll extends Omit<LogSearch, "sandboxId" | "before"> {
  /** "all" when left out. `kind` says what to look at in sandboxes. */
  source?: "all" | "sandboxes" | "runs" | "jobs";
  /** The `next` of the answer before, with the same words and filters. */
  before?: string;
}

/** Something that ran: what happened in a sandbox, a step or the end of a Playground run, or a finished GitHub job. */
export interface LogItem {
  source: "sandbox" | "run" | "job";
  id: string;
  at: string;
  text: string;
  failed: boolean;
  status: string | null;
  durationMs: number | null;
  sandbox: { id: string; name: string | null } | null;
  /** The run it was part of; `step` is null for the run itself. */
  run: { id: string; name: string; step: string | null } | null;
  job: { id: string; repo: string; workflow: string | null; name: string | null; githubUrl: string | null } | null;
  command?: LogEntry["command"];
  /** What a step said, or why a run failed. */
  output?: { text: string; cut: boolean };
  /** Lines of a job's log that hold the words. */
  log?: { count: number; matches: { step: string; text: string; error: boolean; before: string[]; after: string[] }[]; truncated: boolean };
}

export interface LogSearchAllAnswer {
  items: LogItem[];
  /** Pass as `before` for older ones; null when there are none. */
  next: string | null;
  from: string;
  /** Sources that took too long and aren't in this answer: search them alone, or a shorter time. */
  leftOut: ("sandboxes" | "runs" | "jobs")[];
  /** Whether any runner connection saves its jobs' logs, and how many GitHub wouldn't let us read. Null when job logs weren't searched. */
  jobLogs: { saving: boolean; noPermission: number } | null;
}

/** A Playground run that needs a look. */
export interface RunAlert {
  id: string;
  runId: string;
  runName: string;
  flowId: string | null;
  kind: "stalled" | "failures" | "spend" | "budget" | "limit";
  text: string;
  link: { label: string; href: string } | null;
  state: "open" | "muted" | "cleared";
  /** Null while muted: for the rest of the run. */
  mutedUntil: string | null;
  createdAt: string;
  clearedAt: string | null;
}

/** When a run raises an alert. Null turns a rule off. */
export interface AlertRules {
  /** Minutes with no step, command, output or AI call: 15 to 720, 30 unless changed. */
  stalledMinutes: number | null;
  /** How many times in a row one step fails: 2 to 20, 3 unless changed. */
  failures: number | null;
  /** How many times its flow's usual cost a run has spent: 2 to 20, 3 unless changed. */
  spendTimes: number | null;
}

/** What can reach Slack. problem: a run is stuck, keeps failing or costs far more than usual. paused: at a limit. answer: an agent waits for an answer or help. finished: a run of 10 minutes or more ended. */
export type AlertEvent = "problem" | "paused" | "answer" | "finished";

export interface AlertSettings extends AlertRules {
  emailStarter: boolean;
  emailAdmins: boolean;
  /** Limits of their own for some flows, by flow id. */
  flows: Record<string, Partial<AlertRules>>;
  /** The Slack channel alerts go to, on Pro and up, or null. */
  slack: { events: AlertEvent[]; lastSentAt: string | null; lastError: string | null } | null;
}

/** Slack takes the address of an incoming webhook, which gets a test message first, or null to stop it. */
export type AlertSettingsChange = Partial<Omit<AlertSettings, "slack">> & { slack?: { url?: string; events?: AlertEvent[] } | null };

/** One sandbox or Playground run laid out in time. */
export interface Trace {
  id: string;
  kind: "sandbox" | "run";
  name: string;
  /** Its trace id in the OpenTelemetry tool you send to; null for a run, whose sandboxes are a trace each. */
  traceId: string | null;
  startedAt: string;
  endedAt: string | null;
  spans: {
    id: string;
    parentId: string | null;
    /** span: something a program inside the sandbox timed itself, other than a model or tool call. */
    kind: "sandbox" | "step" | "command" | "ai" | "tool" | "wait" | "approval" | "span";
    name: string;
    cmd?: string;
    sandboxId: string | null;
    startedAt: string;
    endedAt: string | null;
    status: string;
    failed: boolean;
    exitCode?: number | null;
    executionId?: string;
    /** On a run's step: what its sandbox time cost. */
    costUsd?: number;
    /** On a step or a model call: what the AI provider charges for it, on your own key. */
    aiCostUsd?: number;
    ai?: { model: string | null; tokensIn: number; tokensOut: number; cachedIn?: number };
    /** On a step, its message; on a model call, the start of its reply. */
    text?: string;
    /** Only on what a program inside the sandbox sent with OpenTelemetry: what it said about it, secrets we recognize hidden. */
    attributes?: Record<string, string | number | boolean>;
  }[];
  events: { at: string; action: string; text: string; failed: boolean; sandboxId: string }[];
  /** True when the oldest commands or events were left out. */
  cut: boolean;
  /** Pass as `before` for what came before this; null when nothing did. */
  next: string | null;
  /** Only on a run. Waiting is time with nothing running; waitingForPersonMs is the part of it spent on approvals. */
  run?: { status: string; workingMs: number; waitingMs: number; waitingForPersonMs: number; costUsd: number; aiCostUsd: number; error: string | null };
}

/** Where the organization's sandbox activity is sent, and how much was sent this month. */
export interface TelemetryExportStatus {
  /** null when no address is set. Header values are never returned. */
  export: {
    endpoint: string;
    headerNames: string[];
    signals: ("traces" | "logs" | "metrics")[];
    includeOutput: boolean;
    enabled: boolean;
    lastSentAt: string | null;
    failingSince: string | null;
    lastError: string | null;
    refusedRecords: number;
    createdAt: string;
    updatedAt: string;
  } | null;
  usage: { month: string; sentBytes: number; searchedBytes: number; allowanceBytes: number; stopped: boolean };
  /** False when your plan doesn't send activity: what you saved is kept, and nothing is sent. Pro and up send it. */
  available: boolean;
}

export interface WebhookInfo {
  id: string;
  url: string;
  description: string | null;
  events: string[];
  enabled?: boolean;
  /** Only in the answer to create and rotateSecret. */
  secret?: string;
  createdAt: string;
  [k: string]: unknown;
}

export interface CodeResult {
  /** repr() of the value. */
  text: string;
  html?: string;
  /** Base64 PNG: a figure, or a value with _repr_png_. */
  png?: string;
  /** Base64 JPEG, for a value with _repr_jpeg_. */
  jpeg?: string;
  svg?: string;
  markdown?: string;
  latex?: string;
  json?: unknown;
  /** This is the value of the cell's last expression. The others were shown with display() or are figures. */
  main?: boolean;
}

export interface CodeRun {
  stdout: string;
  stderr: string;
  /** What display() was given, the cell's last expression (main), then any matplotlib figures. */
  results: CodeResult[];
  error: { name: string; value: string; traceback: string } | null;
  /** The command the cell ran as. */
  execution: Execution;
}

/** The Idempotency-Key header for a call, when the caller gave a key. */
const idemHeader = (key?: string): Record<string, string> | undefined => (key ? { "Idempotency-Key": key } : undefined);

/** Which sandboxes list() answers. */
export interface ListOptions {
  status?: SandboxInfo["status"] | SandboxInfo["status"][];
  /** Only the ones that have every pair. */
  metadata?: Record<string, string>;
  /** Default 100, at most 500. */
  limit?: number;
}

export interface CreateOptions {
  /**
   * A key you make up (a UUID is good) so a retry after a timeout is safe: if the first call succeeded, a retry
   * with the same key gets that answer back instead of starting a second sandbox. Kept 24 hours.
   * Not sent in the request body.
   */
  idempotencyKey?: string;
  name?: string;
  /** One of ours ("base" by default, or "code-interpreter", "browser", ...) or the name of one you built. */
  template?: OfficialTemplate | (string & {});
  /** eco = shared CPU (cheaper; "standard" is the old name), performance = faster CPU (Pay as you go with a card). */
  cpuClass?: "eco" | "standard" | "performance";
  /** Defaults to 1 (Performance: 2). */
  cpus?: 1 | 2 | 4 | 8 | 16;
  /** Memory in MB, a multiple of 256 from 1024 (256 to 768 is raised to 1024). Defaults to 2048 (Performance: 4096 for 2 vCPU). */
  memoryMb?: number;
  /**
   * Root disk in GB: 8 (the default), 16 or 32, up to what your plan allows. Pick 16 or 32 for CI jobs,
   * Docker images or big datasets. A bigger disk always boots a fresh VM, so it starts slower.
   */
  diskGb?: 8 | 16 | 32;
  /** Session length in seconds, at least 10. 0 is no time limit: it runs until you destroy or pause it (Pay as you go with a card; Free allows up to an hour, no card up to 24 hours). */
  timeoutSec?: number;
  /**
   * Where it runs. "na-east" (the default): Quebec or Virginia, whichever has room. "us-virginia",
   * "eu-frankfurt" or "us-sanjose": always there, also after a wake, a fork or a resize. "us-sanjose" is available on
   * request: ask support@quietrobot.ai. The sandbox's `region` says where it runs.
   */
  region?: string;
  /** Run on one of your reserved machines; size, CPU class and region come from it. */
  reservationId?: string;
  /**
   * Start with the files from this snapshot, or, for a disk snapshot (dsk_...), with its whole disk. Then
   * leave out template and region, which follow from it. Size, CPU class and disk are the source's unless you
   * give others (a disk no smaller). Env, secrets and network rules aren't carried over: give them again.
   */
  snapshotId?: string;
  /** Set false to start a fresh sandbox rather than one that was ready. */
  pool?: boolean;
  /**
   * Sandboxes are saved by default: the files are kept through pauses, the
   * time limit and a lost host, and on a paid plan the sandbox is kept until you
   * delete it (Free: deleted 7 days after its last use; a snapshot keeps files longer). A saved sandbox's name
   * also works as its id. true insists on it (an error if it can't be saved);
   * false is the same as ephemeral: true.
   */
  durable?: boolean;
  /** Delete the sandbox and its files when it stops or reaches its time limit, for throwaway runs. */
  ephemeral?: boolean;
  /**
   * "persistent" or "ephemeral": the same choice as durable and ephemeral, in words. Sending it with a durable or
   * ephemeral that disagrees is an error. Left out: as before (persistent when it can be).
   */
  mode?: "ephemeral" | "persistent";
  /** Saved only: when the name is taken, "error" (default) or "return" that sandbox. */
  ifExists?: "error" | "return";
  /**
   * Network rules. allow and deny take domains (pypi.org, *.github.com), IP
   * addresses and CIDR ranges, with an optional port (db.example.com:5432).
   * Anything left out (mode, allow, deny, lock) comes from your organization's
   * default network, set on the dashboard's Policies page (open internet for new
   * organizations). By default the rules can later be widened with
   * setEgress to anything your plan allows; lock: true fixes them to what
   * these rules need so they never can be (copies keep the lock). maxMode
   * sets a narrower ceiling instead. Send lock or maxMode, not both.
   * fixedAddress: true sends its TCP connections out from your organization's
   * fixed outbound address, so a service that knows it can let them in.
   */
  egress?: { mode?: EgressMode; allow?: string[]; deny?: string[]; maxMode?: EgressMode; lock?: boolean; fixedAddress?: boolean };
  env?: Record<string, string>;
  /**
   * Secrets (added with secrets.set) this sandbox may use without holding
   * them. Each arrives as an env var with a stand-in value; send calls to
   * `$QR_GATEWAY_URL/<host>/<path>` with the stand-in where the key goes.
   * Needs egress mode allowlist or open.
   */
  secrets?: string[];
  /**
   * Tighter per-run limits for this sandbox's secrets, by name, e.g.
   * { OPENAI_KEY: { requests: 200, usd: 2 } }. They can only lower a key's own
   * budget, never raise it.
   */
  secretBudgets?: Record<string, KeyLimit>;
  /** Hosts this sandbox may prove itself to with QR_IDENTITY_TOKEN (checked against /api/v1/identity/jwks.json). */
  identity?: { hosts: string[] };
  /** Channels this sandbox may send to and read from with Channels.inSandbox() (or $QR_CHANNELS_URL), or ["*"] for all. */
  channels?: string[];
  /** Wallets (by name) the sandbox may ask to sign transactions at $QR_WALLET_URL; the key never enters it. Make them on the dashboard's Wallets page. */
  wallets?: string[];
  /**
   * Joins a private network: your other sandboxes in the network `name` reach this one at <host>.internal on the
   * `ports` it lists, and it reaches theirs. TCP only. No ports: it can call the others, and none can call it.
   * Without a host it is reached at its id, with a dash for the underscore.
   */
  privateNetwork?: { name: string; host?: string | null; ports?: number[] };
  /** Pause after this many seconds (60 to 86400) with no calls. Any command or file call wakes it again. */
  autoPauseSec?: number;
  /**
   * Saved sandboxes only: how long a pause keeps the whole machine (memory, running programs, everything on its disk),
   * so it wakes exactly where it was. 3600 (an hour) to 31536000 (a year) seconds, or 0 until you delete it. Left out: a
   * day on a paid plan, an hour on Free, which can't have more. After that its home folder is kept.
   */
  keepMachineSec?: number;
  metadata?: Record<string, string>;
  /** Folders kept between sandboxes: a volume id or name, and a folder in /home/sandbox. */
  volumes?: { id?: string; name?: string; path: string }[];
  /**
   * A saved login, by name or id: the Quiet Robot Agent Browser starts already
   * signed in to its sites. Needs template "browser-agent" or "browser". Any
   * number of sandboxes can use one login at once; each gets its own copy.
   */
  browserLogin?: string;
  /**
   * How the Quiet Robot Agent Browser presents itself. { mode: "chrome" } runs
   * it as a person's Chrome, with the time zone, languages and screen of the
   * region its traffic leaves from unless given. Needs template "browser-agent" or "browser".
   * Left out, "browser-agent" starts as Chrome and "browser" light; { mode: "light" } starts fastest.
   * signed: true signs its https requests with Quiet Robot's agent identity
   * (Web Bot Auth), so sites that check can tell it's a known agent.
   */
  browser?: { mode?: "chrome" | "light"; timezone?: string; locale?: string; screen?: string; proxy?: string; signed?: boolean; /** Default true. false closes the DevTools port: drive the browser with browserLook and browserAct. Raw DevTools access can reveal passwords, secrets and card details on the page. */ rawCdp?: boolean };
  /** A first command to run as soon as the sandbox is up, in the same request. Its result is in sandbox.info.run. */
  run?: { cmd: string; cwd?: string; env?: Record<string, string>; timeoutMs?: number; background?: boolean };
}

/**
 * A call a key may make. methods: GET, HEAD, POST, PUT, PATCH, DELETE or "*".
 * paths: `*` matches one path part, `**` any number, e.g. "/v1/models/*" or "/v1/**".
 */
export interface KeyRule {
  methods: string[];
  paths: string[];
}

/** A request count. */
export interface KeyLimit {
  requests?: number;
  /** @deprecated Dollar limits were removed: the API refuses this. Use requests. */
  usd?: number;
}

/**
 * How much a key may be used. perRun covers one sandbox, or one whole
 * Playground run; perMonth covers a calendar month (UTC). Owners and admins
 * are told at 80%; at 100% the key's calls are refused.
 */
export interface KeyBudget {
  perRun?: KeyLimit;
  perMonth?: KeyLimit;
  /** @deprecated Dollar limits were removed: the API refuses this. */
  usdPerRequest?: number;
}

/** Spending rules for a card service's key (Privacy.com today). Amounts are cents (5000 is $50). */
export interface SpendRules {
  provider: "privacy";
  /** A card or charge at or under this needs no approval. */
  autoUnder?: number;
  /** Anything over this is refused, never asked. In between, a person is asked. */
  blockOver?: number;
  /** What happens at a merchant not in knownMerchants: ask a person or block. */
  newMerchants?: "ask" | "block";
  knownMerchants?: string[];
  /** Card types the agent may make. Default SINGLE_USE and MERCHANT_LOCKED. */
  cardTypes?: string[];
  /** Whether handing out a card's number waits for a person. Default true. */
  askToReveal?: boolean;
}

/** One thing an agent might do with a card, for `spend.test`. Or give `call` instead, a call to Privacy's API. */
export type SpendEvent =
  | { kind: "card.create"; amountCents: number | null; cardType: string | null }
  | { kind: "card.raise"; amountCents: number | null }
  | { kind: "card.open" }
  | { kind: "card.reveal" }
  | { kind: "charge"; amountCents: number; merchant: string | null };

export interface SpendDecision {
  action: "allow" | "ask" | "block";
  reason: string;
}

/** A card action or charge waiting for a person. Only a person signed in to the dashboard can decide it. */
export interface SpendHold {
  id: string;
  kind: "card.create" | "card.raise" | "card.open" | "card.reveal" | "charge";
  summary: string;
  reason: string | null;
  /** The secret's name. */
  key: string | null;
  status: "pending" | "approved" | "denied" | "used" | "expired";
  sandboxId: string | null;
  createdAt: string;
  expiresAt: string;
  decidedBy: string | null;
  decidedAt: string | null;
  note: string | null;
}
export interface SecretInfo {
  name: string;
  /** The only hosts the value may be sent to. */
  hosts: string[];
  /** The only calls the key may make; null means any call to its hosts. */
  rules: KeyRule[] | null;
  budget: KeyBudget | null;
  /** This month's use, when the key has a monthly budget. */
  usedThisMonth?: { requests: number; usd: number };
  createdAt: string;
  updatedAt: string;
  lastUsedAt: string | null;
  /** When the value was last replaced (rolled), or null. */
  rolledAt?: string | null;
  /** Set when the key's service refused it (for example a 401), until a test or roll passes. */
  failing?: { since: string; status: number | null } | null;
}

/** What a key's service said when it was tested. tested is false for services that can't be checked automatically. */
export interface SecretTest {
  tested: boolean;
  ok?: boolean;
  status?: number | null;
  service?: string;
  message?: string;
}

export interface SecretOptions {
  /** The only calls the key may make. Once set, any other call is refused. null clears them. */
  rules?: KeyRule[] | null;
  /** Request limits for each run and each month. null clears it. */
  budget?: KeyBudget | null;
  /** Spending rules for a card service's key (host api.privacy.com). An API key can only tighten them. null clears them. */
  spend?: SpendRules | null;
}

export interface ApprovalOptions {
  /** Wait for a person when a policy rule holds the command. Default true. */
  waitForApproval?: boolean;
  /** How long to wait for that person. Default 30 minutes. */
  approvalTimeoutMs?: number;
  onPending?: (e: Execution) => void;
}

export interface ExecOptions extends ApprovalOptions {
  /** A key you make up so a retry after a timeout gets the first answer back instead of running the command twice. Ignored when output streams. */
  idempotencyKey?: string;
  cwd?: string;
  env?: Record<string, string>;
  /** Default 60 s. Up to 5 minutes for a plain run, up to an hour when output streams. */
  timeoutMs?: number;
  /** Sent to the command's stdin, which is then closed. */
  stdin?: string;
  /** Called with output as it arrives. Either one makes exec() stream. */
  onStdout?: (data: string) => void;
  onStderr?: (data: string) => void;
  /**
   * "auto": what the command starts may use sudo although the command itself doesn't say so, such as an install script
   * that calls sudo. When an approval rule would hold `sudo <command>`, it runs without root instead of waiting.
   * "keep": the same, and what the command leaves running goes on using sudo after it ends, also in a session of its
   * own, until that program ends or the sandbox stops. For a coding agent, a terminal server or a setup script.
   */
  sudo?: "auto" | "keep";
}

export interface PreviewCommandOptions {
  cwd?: string;
  env?: Record<string, string>;
  /** The command's own limit once it is approved. On the copy it gets at most 2 minutes. */
  timeoutMs?: number;
  stdin?: string;
  /** How long to wait for the preview. Default 3 minutes. */
  waitMs?: number;
}

export interface SpawnOptions extends ApprovalOptions {
  cwd?: string;
  env?: Record<string, string>;
  /** 0 or left out: runs until it ends or the sandbox stops. */
  timeoutMs?: number;
  /** Written to stdin when it starts. */
  stdin?: string;
  /** Keep stdin open for sendStdin(). An API key's interactive command needs approval when the organization has any approval rule. */
  interactive?: boolean;
  /** See ExecOptions.sudo. */
  sudo?: "auto" | "keep";
}

export interface TerminalOptions extends ApprovalOptions {
  cols?: number;
  rows?: number;
  /** Defaults to a login bash (or sh). */
  cmd?: string;
  cwd?: string;
  env?: Record<string, string>;
  /** See ExecOptions.sudo: here, for what is typed into the terminal. */
  sudo?: "auto" | "keep";
}

// -- loops and graphs ---------------------------------------------------------

/**
 * What a step does. run: a shell command. code: a script. model: asks a model
 * with your own key. agent: Claude works toward a goal with tools in the
 * sandbox. branch: a yes or no check that picks the pass or fail edge, or with
 * cmd and choices a Switch. approval: waits for a person. wait: pauses, up to 7
 * days. team: steps working side by side in one sandbox. fanout: the same
 * command in many new sandboxes (Many sandboxes), or one for each item in a
 * list. fork: copies the sandbox into lanes. judge: keeps the best lane. merge:
 * waits for every branch into it, then goes on once. http: an HTTP request from
 * the sandbox. notify: emails the organization. end: finishes the run, with a
 * result.
 */
export type GraphNodeKind = "run" | "code" | "model" | "agent" | "branch" | "approval" | "wait" | "team" | "fanout" | "fork" | "judge" | "merge" | "http" | "notify" | "flow" | "end";

/** A step of a graph. */
export interface GraphNode {
  id: string;
  /** "run" when left out. */
  kind?: GraphNodeKind;
  label?: string;
  /**
   * run: the command (exit 0 passes). branch: the check as a command, like "test -s findings.txt" (or use question):
   * exit 0 follows pass, 1 follows fail, anything else is an error. fanout: the command each sandbox runs.
   * Commands and scripts may use {{steps.<id>.output}}, {{steps.<id>.status}}, {{steps.<id>.choice}},
   * {{run.loop}} and {{trigger}}: each becomes an environment variable ($QR_STEP_<ID>_OUTPUT, $QR_LOOP,
   * $QR_TRIGGER), so a step's output never runs as code. Not needed in an external run.
   */
  cmd?: string;
  /**
   * branch: the condition in plain words, like "the tests passed" or "the
   * summary mentions pricing", up to 500 characters. With from, it is answered
   * by that earlier step's result (no AI, free); otherwise Claude answers Yes
   * or No with key, from what the earlier steps did. Yes follows pass.
   */
  question?: string;
  /** branch with question: the earlier step whose result answers it. */
  from?: string;
  /** branch with from: "pass" (the default) when Yes means that step passed, "fail" when it means it failed. */
  want?: "pass" | "fail";
  cwd?: string;
  /** run: files written before the command, path to text. */
  files?: Record<string, string>;
  /** From 1 s, up to 24 hours for run, code, branch and agent (each command), and up to 10 minutes for the others. The run's own time limit still ends it. */
  timeoutMs?: number;
  /** The lane it runs in ("A", "B", ...) after a fork; the main sandbox otherwise. */
  sandbox?: string;
  /** false skips the checkpoint saved after it passes (branch, approval and wait save none by default). */
  checkpoint?: boolean;
  /** code: the script, and what runs it ("python" when left out). Exit 0 passes. */
  code?: string;
  lang?: "python" | "node" | "bash";
  /** approval (Ask a person): what the person is asked, up to 300 characters. Approve follows pass, Deny follows fail. */
  ask?: string;
  /**
   * approval: how the person answers. "approve" (the default): Approve or Deny, and their note is the step's output.
   * "edit": they see `draft`, may change it, then approve; what they approve is the output.
   * "answer": their words are the output; with `choices`, each answer follows its own `choice:<label>` arrow.
   * Deny always follows fail.
   */
  reply?: "approve" | "edit" | "answer";
  /** approval with reply "edit": the text the person edits, up to 8,000 characters, with references like {{steps.<id>.output}}. */
  draft?: string;
  /** wait: how long to pause, 1 to 604800 seconds (7 days). It waits on the server, and doesn't count toward timeSec. */
  seconds?: number;
  /** wait: instead of seconds, a date and time with its zone, like "2026-12-24T09:00:00-05:00". One already past goes straight on. */
  until?: string;
  /**
   * model: what to ask. {{steps.<id>.output}}, {{steps.<id>.status}},
   * {{steps.<id>.choice}}, {{file:path}} and {{run.loop}} are
   * filled in when the step runs.
   */
  prompt?: string;
  /** model: who answers: "anthropic" (the default). */
  provider?: "anthropic";
  /** model: the model id, and the saved secret that holds its key. List the secret in the graph's secrets. */
  model?: string;
  key?: string;
  /** model: where the reply is written in the sandbox. */
  /**
   * Flow values this step sets when it passes, {name: text} (up to 10, each up to 4,000 characters), with
   * references like {{steps.<id>.output}} filled in. Names must be in graph.values. Not on end (Output) steps.
   */
  set?: Record<string, string>;
  out?: string;
  /** model, output "text": a regular expression the reply must match to pass. */
  expect?: string;
  maxTokens?: number;
  /** model: "text" (the default), "json" (must parse and hold schema's keys) or "decision" (picks one of choices). */
  output?: "text" | "json" | "decision";
  schema?: string[];
  /**
   * model, output "decision": 2 to 6 labels. The run follows the edge whose when is "choice:<label>".
   * branch with cmd (a Switch): the command's last line, in any case, picks the label. No AI is asked.
   */
  choices?: string[];
  /** Hint for the simulator: how often each choice is picked, in the order of choices. */
  choiceOdds?: number[];
  /** agent: what it should get done. Takes the same {{references}} as a prompt. */
  goal?: string;
  /**
   * flow ("Use another flow"): a saved flow's id (flw_...) run as this one step, in this run's sandbox,
   * under its limits and rules. Its Output's result is this step's output. A flow can't use itself; nesting stops at 3 deep.
   */
  flow?: string;
  /** flow: the saved version to run (the newest when left out). */
  version?: number;
  /** flow: what the other flow reads as {{trigger}}. Takes {{references}}. */
  input?: string;
  /**
   * agent: the tools it may use, by Claude Code's names (Bash, Read, Write, Edit, Grep, Glob and TodoWrite by default). Read, Grep and Glob only read. Opt in to AskUser (asks a person and waits for their answer), WebFetch, WebSearch, Browser (needs the Agent Browser template) and Notify (emails the organization's owners and admins); the web ones run inside the sandbox, so its network rules apply.
   * The old names "shell" (Bash) and "files" (the other five) are still taken. Every command goes through your Policies.
   */
  tools?: ("Bash" | "Read" | "Write" | "Edit" | "Grep" | "Glob" | "TodoWrite" | "AskUser" | "WebFetch" | "WebSearch" | "Browser" | "Notify" | "shell" | "files")[];
  /**
   * agent: what waits for a person, as in Claude Code. "ask": every Bash command, Write and Edit.
   * "acceptEdits": only Bash commands. "auto" (the default): nothing beyond your Policies and the flow's.
   */
  permissionMode?: "ask" | "acceptEdits" | "auto";
  /**
   * agent: ids from the flow's `apps` it may use. Their tools join its own as mcp__<app>__<tool>.
   * Each call is made by Quiet Robot with the app's saved key, which never enters the sandbox.
   */
  apps?: string[];
  /**
   * agent: of its `apps`, the ones it may only look in: it gets only the tools the app marks read-only
   * there (Gmail: gmail_find_emails and gmail_read_email). Each must also be in `apps`.
   */
  appsReadOnly?: string[];
  /**
   * agent: up to 4 helper agents it hands a self-contained piece of work to with its Task tool. Each works in the
   * same sandbox under the same rules and approvals, one task at a time; its report comes back as the Task result.
   * What helpers spend counts toward this step's maxUsd.
   */
  subagents?: Subagent[];
  /** agent: names from the flow's `skills` it may load with its Skill tool. */
  skills?: string[];
  /** agent: the most model calls (12 by default, at most 1,000) and the most model spend in dollars (0.50 by default) before it fails. flow: maxUsd caps what the step may spend (up to 5). */
  maxTurns?: number;
  maxUsd?: number;
  /** agent: a shell check that must exit 0 for the step to pass, like "pytest -q". */
  done?: string;
  /** agent: the check in plain words instead of done, like "the README explains how to install it". Claude answers it from the agent's report; a No goes back to the agent. */
  doneIf?: string;
  /** Hint for the simulator: about how many turns the agent takes (6 by default). */
  estTurns?: number;
  /** team: 2 to 6 agent, run or code steps working at once in the team's sandbox; all must pass, or any one. */
  members?: string[];
  need?: "all" | "any";
  /** "none" cuts the sandbox's network while this step runs and puts it back after. */
  network?: "none" | "inherit";
  /** With network "none": also stop every program already running in the sandbox when the network goes off. */
  strict?: boolean;
  /** true: a person approves this step before it runs. On an agent this is permissionMode "ask". */
  approve?: boolean;
  /** run, code, model and agent: when the step fails, try it again up to this many times (1 to 5) before following its fail edge. A refused command is never retried. */
  retries?: number;
  /** With retries: seconds before trying again (10 by default), doubling each time, at most 600. */
  retryDelaySec?: number;
  /** run and code: never start the step again on its own. Left out, a step whose sandbox is lost while it runs goes again in a new one, so it can do part of its work twice. Not with retries. */
  runOnce?: boolean;
  /** Any step two or more arrows reach: true waits until every branch leading here has finished, then runs once ("Wait for all of them" in the builder, the same as a merge step). */
  waitForAll?: boolean;
  /** Claude model and agent steps: another Claude model that answers when model is busy (429), down (5xx), not found or slow, at its own prices. "none" turns the flow's backupModel off here. */
  backupModel?: string;
  /** fork: the lanes to make, 2 to 10 names like ["A", "B", "C"], one copy of the sandbox each. */
  lanes?: string[];
  /** fanout: how many sandboxes (2 to 100), each with QR_INDEX and QR_COUNT set. With items: the most items it takes (10 by default). */
  count?: number;
  /**
   * fanout: a file in the main sandbox listing the items, as a JSON list or one item a line. One sandbox runs for
   * each, with QR_ITEM set to it (JSON for an object or a list) and .qr/item.json holding it. An empty list passes.
   */
  items?: string;
  /** fanout: the most sandboxes at once. Left out: as many as the plan has room for. */
  parallel?: number;
  /** fanout: the template each sandbox starts from; the flow's when left out. */
  template?: string;
  /** fanout: the size of each sandbox; a part left out takes the flow's. */
  size?: RunSize;
  /** fork: "new" starts each lane as a new sandbox instead of a copy of the main one. */
  lanesFrom?: "copy" | "new";
  /** fork with lanesFrom "new": the template of a lane, by lane name; the flow's when left out. */
  laneTemplates?: Record<string, string>;
  /** fork with lanesFrom "new": the size of a lane, by lane name; a part left out takes the flow's. */
  laneSizes?: Record<string, RunSize>;
  /** fanout: up to 5 files each sandbox hands back, to fanout/<id>/<n>/ in the main sandbox. */
  collect?: string[];
  /** http: the address. It may use the same {{references}} as a command. */
  url?: string;
  /** http: GET (the default), POST, PUT, PATCH or DELETE. */
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** http: up to 20 headers. */
  headers?: Record<string, string>;
  /** http: the request body (not on GET). */
  body?: string;
  /** http with key: the header the key goes in. Left out: Authorization: Bearer. The sandbox only holds a stand-in. */
  keyHeader?: string;
  /** notify: the email's text ({{references}} filled in). */
  message?: string;
  /** notify: the email's subject; the step's label when left out. */
  title?: string;
  /** notify: "admins" (the default) or "everyone" in the organization, confirmed emails only, at most 25. */
  to?: "admins" | "everyone";
  /** end: what the run hands back as its result, up to 4,000 characters ({{references}} filled in). */
  result?: string;
  /** end: "failed" ends the run as failed with result as its error (and starts its error flow). */
  status?: "done" | "failed";
  /** judge: the key read from each lane's last JSON line, and which value wins. */
  metric?: string;
  best?: "min" | "max";
  /** Hints for the simulator only. */
  estSec?: number;
  passRate?: number;
  [k: string]: unknown;
}

/**
 * An edge, taken when the step passes ("pass", the default), fails ("fail"),
 * either way ("always"), or when a decision picked a label ("choice:<label>").
 */
export interface GraphEdge {
  from: string;
  to: string;
  when?: "pass" | "fail" | "always" | `choice:${string}`;
}

/** A flow's own rules, on top of the organization's, which always apply. */
export interface FlowPolicy {
  /** The network for every sandbox in the run. lock keeps anything in the run from widening it. */
  network?: { mode: "deny" | "allowlist" | "open"; allow?: string[]; lock?: boolean };
  /** Commands held for a person: up to 20 regular expressions (case-insensitive), each with why. */
  hold?: { pattern: string; description?: string }[];
  /** Action rules (paid plans): if-then rules for what the flow's AI agents may do, worked out by code before each tool call. See `ActionRule`. */
  rules?: ActionRule[];
}

/** A test in an action rule: a tool or app name, a test on one argument (exactly one comparison key), or all/any/not of tests. */
export type ActionRuleTest =
  | { all: ActionRuleTest[] }
  | { any: ActionRuleTest[] }
  | { not: ActionRuleTest }
  | { tool: string | string[] }
  | { app: string | string[] }
  | { arg: string; is?: string | number | boolean; in?: (string | number | boolean)[]; contains?: string; startsWith?: string; endsWith?: string; matches?: string; over?: number; under?: number; atLeast?: number; atMost?: number; present?: boolean };

/** One tool call written out, for a rule's examples and for `flows.testRules`. */
export interface ActionRuleCall {
  /** A built-in tool (Bash, Write, WebFetch...) or an app's own tool name. */
  tool: string;
  /** The app connection's id, for an app's tool. */
  app?: string;
  args?: Record<string, unknown>;
}

/**
 * An action rule: worked out by code before an agent's tool call, so the same
 * call gets the same answer whatever the model was told. ask holds the call
 * for a person, block refuses it, allow lifts only the step's own ask
 * permission mode (the organization's approval rules still apply). A value a
 * rule can't read holds the call for a person.
 */
export interface ActionRule {
  description: string;
  if: ActionRuleTest;
  then: "allow" | "ask" | "block";
  /** Agent step ids it covers; every agent step when left out. */
  steps?: string[];
  /** Calls it must match and must not; checked when the flow is checked. */
  examples?: { match?: ActionRuleCall[]; notMatch?: ActionRuleCall[] };
}

/** What `flows.testRules` answers: what the rules would do with one call. */
export interface ActionRuleTestResult {
  decision: "allow" | "ask" | "block" | "none";
  rule?: { index: number | null; description: string; says: string | null };
  slow?: boolean;
  why: string;
}

/** One field of a flow's setup form (`Graph.setup`). */
export interface GraphSetupField {
  /** Lowercase letters, digits and `_`, unique in the form. */
  id: string;
  label: string;
  kind: "text" | "textarea" | "number";
  /** A key of `Graph.files`. */
  file: string;
  /** text and number: the line's name in the file, as in `Company name: Acme`. */
  line?: string;
  /** textarea: the heading its text goes under (to the next `## `). Left out: the file's own text, apart from its `#` comment lines and the lines other fields own. */
  section?: string;
  required?: boolean;
  /** textarea: fewest words. number: smallest. */
  min?: number;
  /** number: largest. */
  max?: number;
  help?: string;
  placeholder?: string;
}

/** The form a person fills in before a flow's first run. */
export interface GraphSetup {
  fields: GraphSetupField[];
}

/**
 * The run's sandboxes beside the template. The size, region and env go to
 * every sandbox the run makes; volumes, snapshotId and keep to the main one.
 * Left out: Eco, 1 vCPU and 2 GB. A size sent with one run wins for
 * that run. Sizes are within your plan's.
 */
export interface GraphSandbox extends RunSize {
  /** "na-east" (the default: Quebec or Virginia), "us-virginia", "eu-frankfurt" or "us-sanjose" (available on request). */
  region?: string;
  /** Plain environment variables (up to 50, none starting with QR_). A key or password is a saved secret, never env. */
  env?: Record<string, string>;
  /** Folders kept between runs, put into the main sandbox. */
  volumes?: { id?: string; name?: string; path?: string }[];
  /** Start the main sandbox with the files of this snapshot. */
  snapshotId?: string;
  /** true: the main sandbox stays after the run ends, paused, with its files. Left out: it is deleted about ten minutes after the run ends. */
  keep?: boolean;
}

/**
 * One of a flow's named sandboxes (graph.sandboxes.<name>): a sandbox of its
 * own in the same run, with its own template and settings. A step runs in it
 * with sandbox: "<name>".
 */
export interface NamedSandbox extends GraphSandbox {
  /** The template it starts from. Left out: the flow's. */
  template?: string;
  /** "step" (default): starts with the first step that runs in it. "run": starts with the run. */
  start?: "step" | "run";
  /** A program kept running in the background; with port, the run waits until ready (a path, "/" by default) answers. */
  service?: { cmd: string; port?: number; ready?: string };
  /** Up to 5 ports the run's other sandboxes reach at QR_<NAME>_URL with the token in QR_<NAME>_TOKEN (header X-QR-Preview-Token). Sets start to "run". */
  ports?: number[];
  /** Where the editor draws its frame. */
  x?: number;
  y?: number;
}

/** A helper agent on an agent step (GraphNode.subagents). */
export interface Subagent {
  /** What the lead calls it by: lowercase letters, digits and -, like "researcher". */
  name: string;
  /** When the lead should use it, in a sentence. */
  description: string;
  /** How it works: its own instructions, before the task the lead hands it. Takes {{references}}. */
  instructions: string;
  /** Its tools (the lead's without AskUser and Notify by default) and model (the lead's by default). */
  tools?: string[];
  model?: string;
  /** Its turns (8 by default) and spend in dollars (0.25 by default) per task; never more than the lead has left. */
  maxTurns?: number;
  maxUsd?: number;
  /** Skills it may load (names from the flow's `skills`). */
  skills?: string[];
}

/** A reusable skill the flow's agents may load (Graph.skills). */
export interface Skill {
  /** Lowercase letters, digits and -, like "release-notes". */
  name: string;
  /** When to use it: an agent sees only this until it loads the skill. */
  description: string;
  /** What the agent reads when it loads the skill, like a SKILL.md. */
  instructions: string;
  /** Files that come with it (path to text, up to 64 KB in all), written to .skills/<name>/ when it is loaded. */
  files?: Record<string, string>;
}

export interface Graph {
  name?: string;
  /** The sandbox template the run starts from ("base" by default). */
  template?: string;
  /**
   * Flow values: named text the whole flow shares, {name: starting text} (up to 20; names are 1 to 32 lowercase
   * letters, digits and _, starting with a letter). Steps set them with `set` and read them as {{values.<name>}}.
   */
  values?: Record<string, string>;
  /** The size, region, variables, volumes and snapshot of the run's sandboxes, and whether the main one is kept. */
  sandbox?: GraphSandbox;
  /** Up to 10 more sandboxes in the same run, by name, each with its own settings. */
  sandboxes?: Record<string, NamedSandbox>;
  start: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** The step whose checkpoint the main sandbox is rewound to when a guard stops the run. */
  rewindTo?: string;
  /** Saved secrets the run's sandboxes may use (a model step's key goes here). */
  secrets?: string[];
  /** Reusable skills the flow's agents may load with their Skill tool. */
  skills?: Skill[];
  policy?: FlowPolicy;
  /** Instructions for every agent and model step in the flow, like a CLAUDE.md (up to 10,000 characters). */
  instructions?: string;
  /** The backup model of every Claude model and agent step that names none (a step's backupModel). */
  backupModel?: string;
  /** false: agents don't read CLAUDE.md, .claude/CLAUDE.md and AGENTS.md from the sandbox (they do by default). */
  projectInstructions?: boolean;
  /** A saved flow's agents keep memory between runs (flows.memory); changes wait for a person unless autoApprove. */
  memory?: boolean;
  /**
   * Another saved flow's id (flw_...): it starts when a run of this one fails
   * or a limit stops it, with {failedRun: {id, name, status, error, step,
   * url, ...}} as {{trigger}}. A run an error flow started never starts another.
   */
  errorFlow?: string;
  /** The flow's input files, path (relative to the home folder) to text: written into the run's sandbox before the first step. At most 20 files and 256 KB in all. */
  files?: Record<string, string>;
  /** The form a person fills in before the first run: each field is one line (or one heading's text) of a file in `files`. The dashboard shows it with the flow's keys and Gmail connection. */
  setup?: GraphSetup;
  /** Outside apps the flow's agents may use (up to 10): remote MCP servers called with a saved key. Each key must be in `secrets`. */
  apps?: FlowApp[];
  [k: string]: unknown;
}

/** An outside app a flow's agents may use: a remote MCP server (https), reached by Quiet Robot with a saved key. */
export interface FlowApp {
  /** Short id agent steps name, like "zapier" or "github": lowercase letters, digits and _. */
  id: string;
  /** What people see, like "Zapier". */
  name?: string;
  /** The app's MCP server address, like "https://mcp.zapier.com/api/v1/connect". Not used for kind "gmail". */
  url?: string;
  /** "gmail": Quiet Robot's own Gmail app (tools gmail_find_emails, gmail_read_email, gmail_create_draft, gmail_send_email). `key` is then the saved app password and `account` the Gmail address; its allowed hosts must include imap.gmail.com and smtp.gmail.com. */
  kind?: "gmail";
  /** The Gmail address, for kind "gmail". */
  account?: string;
  /** The saved secret sent as Authorization: Bearer <value>. Its allowed hosts must include the app's host. */
  key?: string;
  /** Send the key as it is in this header (like "X-Api-Key") instead of Authorization: Bearer. */
  header?: string;
  /** Only these of the app's tools (default all, up to 40). */
  tools?: string[];
  /** "reads" (default): read-only tools go ahead, changes follow the agent's permissionMode. "always": every call waits for a person. "never": nothing waits beyond your Policies. */
  approve?: "reads" | "always" | "never";
}

/**
 * The flow JSON: the same document the playground's JSON editor shows,
 * flows.export() returns and flows.create() takes. "$schema" points editors at
 * the schema (flows.schema()); the API ignores it.
 */
export interface FlowDocument {
  $schema?: string;
  name?: string;
  graph: Graph;
  guards?: Partial<Guards>;
  /** Where the canvas draws each step, step id to {x, y}. Laid out when left out. */
  layout?: Record<string, { x: number; y: number }>;
}

/** One reason a flow wouldn't run. path is a JSON pointer into the flow JSON, like "/graph/nodes/2/cmd". */
export interface FlowProblem {
  message: string;
  /** invalid_flow, plan_limit, missing_secret, secret_host, model_steps_off or agent_steps_off. */
  code: string;
  step?: string;
  path?: string;
}

/** A flow's memory (flows.memory): notes its agents keep between runs. */
export interface FlowMemory {
  flowId: string;
  /** graph.memory: agents start with it and may propose changes. */
  on: boolean;
  content: string;
  /** Agents' proposals are saved at once, without a person. */
  autoApprove: boolean;
  /** Proposed changes waiting for a person. */
  pending: number;
  updatedBy: string | null;
  updatedAt: string;
}

/** A change to a flow's memory: an agent's proposal or a person's edit. */
export interface FlowMemoryChange {
  id: string;
  status: "pending" | "approved" | "rejected";
  proposedBy: "agent" | "person";
  reason: string | null;
  runId: string | null;
  step: string | null;
  before: string;
  after: string;
  diff: { op: " " | "+" | "-"; text: string }[];
  added: number;
  removed: number;
  decidedBy: string | null;
  decidedAt: string | null;
  createdAt: string;
}

/** A flow drafted from plain words (flows.draft). */
export interface DraftedFlow {
  name: string;
  /** One plain sentence per step, in order. */
  summary: string[];
  graph: Graph;
  guards: Guards;
  /** The saved key it drafted with, and that its AI steps use. */
  key: string;
  /** About what the draft cost on your key, at list prices. */
  costUsd: number;
  /** With save: true, the new flow's id. */
  flowId?: string;
}

/** The answer to flows.validate: whether the flow would run, and why not. */
export interface FlowValidation {
  valid: boolean;
  problems: FlowProblem[];
  /** Not wrong enough to refuse, but likely a mistake: a step nothing reaches, an arrow that can never be taken. */
  warnings?: { step: string; message: string; code: string }[];
  /** The most sandboxes the flow runs at once, and what your organization runs at once (Free runs 3). */
  sandboxes: { atOnce: number | null; limit: number; plan: "free" | "paid" };
  /** Step id to what your Policies will likely do there (hold it for a person, or no network). */
  policy: Record<string, string>;
  steps?: number;
  guards?: Guards;
  size?: RunSize;
}

/** Limits the server checks between steps. Defaults 5 loops, 3600 s, $2; at most 50, 3600 s, $5. */
export interface Guards {
  maxLoops?: number;
  /** Seconds the run spends working. Waiting for people and Wait steps don't count. */
  timeSec?: number;
  budgetUsd?: number;
  /** The most the run may spend in one day (UTC), in dollars; null takes a saved daily limit off. At it the run pauses until the next day. */
  dayUsd?: number | null;
  /** At a limit the run pauses until someone continues it (the default; runs.continue), or stops for good. */
  atLimit?: "pause" | "stop";
  /** The most the run may wait for people (approvals, questions) in all: 60 s to 7 days, 1 day by default. Its sandboxes are paused while it waits. */
  waitSec?: number;
}

/** The size of the run's sandboxes; the plan's default (1 vCPU / 2 GB Eco) when left out. */
export interface RunSize {
  cpuClass?: "eco" | "standard" | "performance";
  cpus?: 1 | 2 | 4 | 8 | 16;
  memoryMb?: number;
}

/** A recipe's level. */
export type RecipeLevel = "everyday" | "advanced";

/** A recipe: a ready-made flow to start from. */
export interface Recipe {
  id: string;
  name?: string;
  /** Its shape in a few words, like "a loop". */
  shape?: string;
  description?: string;
  category?: "Coding" | "Data" | "Evals" | "Safety" | "Research" | "Customers" | "Office" | (string & {});
  /** "everyday" for office work that needs no code, "advanced" for engineers. */
  level?: RecipeLevel;
  /** True when it needs a Claude key saved on the Secrets page. */
  needsKey?: boolean;
  icon?: string;
  /** Sandboxes it runs at once: the main one and its biggest fork's lanes. */
  sandboxes?: number;
  /** True when it runs more sandboxes at once than Free allows. */
  paidPlan?: boolean;
  /**
   * Pages that open the recipe in a person's Playground builder as a flow of
   * their own, signing in first if needed. Hand one to a person; they are not
   * API calls.
   */
  links?: RecipeLinks;
  graph: Graph;
  guards: Guards;
  [k: string]: unknown;
}

/** What an agent uses, worked out from its graph (agents.list(), agents.library()). */
export interface AgentUses {
  /** How many agent steps it has. */
  agents: number;
  /** The flow's skills, by name. */
  skills: string[];
  /** Its agents' helper agents, by name. */
  helpers: string[];
  /** The outside apps its agents may use. */
  apps: string[];
  /** Where it waits for a person: Ask a person steps, agents in ask mode and the flow's hold rules. */
  approvals: number;
  /** Memory between runs is on (graph.memory). */
  memory: boolean;
}

/** An agent: a saved flow with at least one agent step (agents.list()). Open, run and change it as a flow. */
export interface Agent extends AgentUses {
  /** The flow's id. */
  id: string;
  name: string;
  recipe: string | null;
  /** Its main agent's goal on one line. */
  purpose: string;
  runnable: boolean;
  problem: string | null;
  /** Memory changes waiting for a person (0 when memory is off). A signed-in person approves them in the flow's Memory panel. */
  memoryWaiting: number;
  lastRun: { id: string; status: string; createdAt: string } | null;
  createdAt: string;
  updatedAt: string;
}

/** A ready-made agent in the Library (agents.library()). graph and guards come with agents.libraryAgent(id). */
export interface LibraryAgent extends AgentUses {
  id: string;
  name: string;
  /** What it does, in one plain line. */
  purpose: string;
  category: string;
  level: "everyday" | "advanced";
  /** The recipe it is, when it is one: agents.use() saves the flow from it. */
  recipe: string | null;
  /** It asks Claude, so the organization needs its ANTHROPIC_API_KEY secret. */
  needsKey: boolean;
  graph?: Graph;
  guards?: Guards;
}

export interface RecipeLinks {
  /** Opens it. */
  open?: string;
  /** Opens it and shows the forecast. */
  simulate?: string;
  /** Opens it and asks before it runs, with the likely cost and any missing key. */
  run?: string;
}

/** A schedule for a flow trigger. Times are UTC; weekday 0 is Sunday. Every 15 minutes at most. */
export type TriggerSchedule =
  | { every: "minutes"; minutes: number }
  | { every: "hour"; minute?: number }
  | { every: "day"; hour: number; minute?: number }
  | { every: "week"; weekday: number; hour: number; minute?: number };

/** A form trigger's page: 1 to 20 questions. Answers reach the run as {"form", "fields"}. */
export interface FlowForm {
  title: string;
  description?: string;
  fields: { name: string; label?: string; type?: "text" | "textarea" | "email" | "number" | "select"; required?: boolean; options?: string[] }[];
  /** Shown after a good send. */
  thanks?: string;
  /** Runs it may start an hour, 1 to 60 (default 20). */
  perHour?: number;
}

/** An email trigger: only these senders (addresses or @domains), only subjects holding this text. */
export interface FlowEmailTrigger {
  from?: string[];
  subject?: string;
  perHour?: number;
}

/** A Slack trigger: only this channel id (like C0123ABCD), only messages holding this text. */
export interface FlowSlackTrigger {
  channel?: string;
  keyword?: string;
  perHour?: number;
}

/** What starts a flow on its own: a webhook, a schedule, GitHub events, a form, an email or a Slack message. */
export interface FlowTrigger {
  id: string;
  flowId: string;
  kind: "webhook" | "schedule" | "github" | "form" | "email" | "slack";
  enabled: boolean;
  /** schedule: the schedule, with description in words ("Daily at 09:00 UTC"). */
  schedule: (Partial<TriggerSchedule> & { description?: string }) | null;
  nextFireAt: string | null;
  /** github: push, pull_request, release. */
  events?: string[];
  /** github: owner/name, or null for any repository that sends events. */
  repo?: string | null;
  /** webhook, github and slack: where to send; form: the page to share. */
  url: string | null;
  form?: FlowForm;
  email?: FlowEmailTrigger;
  /** email: the address that starts the flow. */
  address?: string | null;
  slack?: FlowSlackTrigger;
  lastFiredAt: string | null;
  lastRunId: string | null;
  /** Why the last fire didn't start a run. */
  lastError: string | null;
  createdAt: string;
}

export interface TriggerOptions {
  enabled?: boolean;
  schedule?: TriggerSchedule;
  events?: ("push" | "pull_request" | "release")[];
  repo?: string | null;
  form?: FlowForm;
  email?: FlowEmailTrigger;
  slack?: FlowSlackTrigger;
  /** slack: your Slack app's signing secret (Basic Information). Kept encrypted, never shown again. */
  signingSecret?: string;
}

/** A GitHub Actions runner pool: each queued job whose runs-on asks for quietrobot gets a fresh sandbox. */
export interface GitHubRunnerPool {
  id: string;
  name: string;
  scope: "repo" | "org" | "app";
  /** app: made by installing the Quiet Robot GitHub App from the dashboard. */
  source?: "token" | "app";
  owner: string;
  repo: string | null;
  installationId?: number | null;
  /** Which repositories run jobs: "all", or a list of owner/name. */
  repositories?: "all" | string[];
  /** Jobs from pull requests out of forks of a public repository: block (default) gives them no runner. */
  forkPullRequests?: "block" | "allow";
  labels: string[];
  /** Labels a workflow can put in runs-on. */
  runsOn: string[];
  template: string;
  cpuClass: string;
  cpus: number;
  region: string | null;
  egress: { mode: string; allow?: string[] };
  allowSudo: boolean;
  maxRunners: number;
  jobTimeoutSec: number;
  /** Fresh runners kept registered and waiting for each of the 2 and 4 vCPU sizes, so a job starts at once. 0 keeps none. */
  standbyRunners?: number;
  /** Read-only: true when your plan (Pro) includes one paused standby runner for your most recently active private repository, woken when a job is queued. Not billed while it waits. */
  pausedStandby?: boolean;
  enabled: boolean;
  /** A token pool's webhook: paste into GitHub's webhook settings. Null for an app pool. */
  webhookUrl: string | null;
  /** Shown when the pool is made and when the secret is rotated. */
  webhookSecret?: string;
  /** get(): the latest jobs. */
  jobs?: Record<string, unknown>[];
  [k: string]: unknown;
}

export interface GitHubRunnerOptions {
  /** owner/name. Give repository or organization. */
  repository?: string;
  organization?: string;
  /** A GitHub token (fine-grained is best) with Administration or Self-hosted runners: Read and write. */
  token?: string;
  /** Extra labels a job may ask for besides quietrobot. */
  labels?: string[];
  /** github-runner (default, Ubuntu 26.04), github-runner-full (Ubuntu 24.04), or your own template built FROM one of them. */
  template?: string;
  cpuClass?: "eco" | "standard" | "performance";
  cpus?: 1 | 2 | 4 | 8 | 16;
  region?: string | null;
  egress?: { mode: "allowlist" | "open"; allow?: string[] };
  /** Root for job steps. Only a signed-in person can turn it on. */
  allowSudo?: boolean;
  /** Keep a copy of each finished job's GitHub log, so searchLogs() can find words in it. Off by default; turning it off deletes the copies. */
  saveLogs?: boolean;
  maxRunners?: number;
  jobTimeoutSec?: number;
  /** 0 to 2 fresh runners kept registered and waiting per size (2 and 4 vCPUs) in your most recently active private repository. Each takes one job and is replaced. Needs a paid plan with a card; up to 2 per size. You pay for a standby by the second at the runner price while it waits ($0.002 a minute for 2 vCPUs, $0.004 for 4); off by default. */
  standbyRunners?: number;
  enabled?: boolean;
  name?: string;
  /** An app pool only: "all" the app can see, or a list of owner/name. */
  repositories?: "all" | string[];
  /** "allow" only from a signed-in person; allowed fork jobs never get sudo or open internet. */
  forkPullRequests?: "block" | "allow";
}

/** A finished job whose saved log holds the words you searched for, from githubRunners.searchLogs(). */
export interface GitHubRunnerLogHit {
  job: { id: string; repo: string; workflow: string | null; name: string | null; conclusion: string | null; endedAt: string; headSha: string | null; githubUrl: string | null };
  /** Lines that hold the words. `matches` has the first of them. */
  count: number;
  matches: { step: string; text: string; error: boolean; before: string[]; after: string[] }[];
  /** The log was longer than we keep: its start wasn't searched. */
  truncated: boolean;
}

export interface GitHubRunnerLogSearch {
  jobs: GitHubRunnerLogHit[];
  /** Pass as `before` for older jobs; null when there are none. */
  next: string | null;
  from: string;
  /** Whether any connection saves its jobs' logs. */
  saving: boolean;
  /** Jobs whose log couldn't be read, because the connection may not read Actions on GitHub. */
  noPermission: number;
}

/** One GitHub Actions job that ran (or was meant to run) on Sandboxes, with what it cost. */
export interface GitHubRunnerJob {
  id: string;
  githubJobId: number;
  repo: string;
  workflow: string | null;
  jobName: string | null;
  cpuClass: string;
  cpus: number;
  memoryMb: number | null;
  /** What the job's label names and its runner didn't get, because the plan allows less; null when it got all of it. */
  reduced?: { message: string; parts: { what: "cpus" | "cpuClass" | "memoryMb" | "diskGb" | "image"; asked: number | string; got: number | string }[] } | null;
  /** queued, starting, waiting, running, done, failed, cancelled, or skipped (a pull request from a fork). */
  status: string;
  conclusion: string | null;
  sandboxId: string | null;
  error: string | null;
  createdAt: string;
  /** Seconds from queued to running. */
  waitSec: number | null;
  /** Sandbox seconds billed. */
  billedSec: number | null;
  /** At list price for the size. */
  costUsd: number | null;
  /** A GitHub-hosted Linux runner with the same core count, run time rounded up to the minute. */
  githubUsd: number | null;
  savedUsd: number | null;
  [k: string]: unknown;
}

/** How often a cache had what a job asked for. */
export interface GitHubRunnerCacheRate {
  hits: number;
  misses: number;
  /** From 0 to 1; null while nothing was asked for. */
  hitRate: number | null;
}

/** What a runner connection's Actions cache holds, and how often it helps. */
export interface GitHubRunnerCache {
  /** False while the cache is off: jobs use GitHub's own cache. */
  enabled: boolean;
  /** What one repository may hold before the least recently used entries go. */
  limitBytes: number;
  /** What the organization may hold across all repositories. */
  orgLimitBytes: number;
  /** An entry nobody restored for this many days is removed. */
  unusedDays: number;
  totalBytes: number;
  /** The last `days` days. `docker`: jobs that started from their saved Docker builder. `actions`: `actions/cache` and the setup actions. */
  use?: {
    days: number;
    docker: GitHubRunnerCacheRate;
    actions: GitHubRunnerCacheRate;
    repositories: { repository: string; docker: GitHubRunnerCacheRate; actions: GitHubRunnerCacheRate }[];
  };
  repositories: { repository: string; sizeBytes: number; entries: number; lastUsedAt: string }[];
  entries: { id: number; repository: string; scope: string; key: string; version: string; sizeBytes: number; createdAt: string | null; lastUsedAt: string }[];
}

/** Runner totals over the last days. */
export interface GitHubRunnerSummary {
  days: number;
  running: number;
  jobs: number;
  done: number;
  failed: number;
  minutes: number;
  costUsd: number;
  /** What GitHub's own runners would have charged for the same finished jobs. */
  githubUsd: number;
  savedUsd: number;
  savedPct: number | null;
  medianStartSec: number | null;
}

/** The organization's rules, read-only: owners and admins change them on the dashboard's Policies page. */
export interface OrgPolicy {
  defaults: {
    egressMode: string;
    egressAllow: string[];
    egressDeny: string[];
    egressLock: boolean;
    /** New sandboxes leave from your fixed outbound address (fixedAddress()). */
    fixedAddress?: boolean;
    timeoutSec: number;
    maxConcurrent: number;
    spendCapUsd: number | null;
  };
  approvalRules: { id: string; pattern: string; description: string; enabled: boolean }[];
  checkpointRisky?: boolean;
  /** Commands a rule holds are previewed on a copy by themselves. Only where Agent Preview is offered. */
  previewHeld?: boolean;
  [k: string]: unknown;
}

/** The old name for Recipe. */
export type GraphTemplate = Recipe;

/** What the simulator expects a run to do and cost, from 2,000 seeded trials. */
export interface Forecast {
  trials: number;
  costUsd: { p50: number; p90: number; max: number; mean: number };
  seconds: { p50: number; p90: number };
  loops: { mean: number; p90: number };
  outcomes: { done: number; failed: number; guard: number };
  guardHits: { loops: number; time: number; budget: number };
  maxSandboxes: number;
  worstCaseUsd: number;
  worstCaseWhy: string;
  estimates: Record<string, { sec: number; passRate: number; source: string }>;
  hourlyUsd: number;
  /** Model steps' cost per run at list prices, billed to your own key. Left out when there are none. */
  modelCostUsd?: { p50: number; p90: number };
  /** By step id: why the policy will likely touch it. Left out when none. */
  policy?: Record<string, string>;
  [k: string]: unknown;
}

/** The answer to graphs.simulate: the name of the graph and the settings it played, and the forecast. */
export interface Simulation {
  /** The graph's name. */
  graph: string;
  /** The recipe it played, if any. template is its old name. */
  recipe: string | null;
  template: string | null;
  guards: Guards;
  size: RunSize;
  forecast: Forecast;
  [k: string]: unknown;
}

export type RunStatus = "queued" | "running" | "paused" | "done" | "failed" | "stopped" | "cancelled";
export type RunStepStatus = "running" | "waiting" | "ok" | "fail" | "stopped" | "skipped";

export interface RunStep {
  id: string;
  seq: number;
  node: string;
  label: string | null;
  status: RunStepStatus;
  sandboxId: string | null;
  executionId: string | null;
  snapshotId: string | null;
  message: string | null;
  output: string | null;
  costUsd: number | null;
  /** Model steps: tokens sent and back, and the call's cost at list prices. */
  tokensIn?: number | null;
  tokensOut?: number | null;
  modelCostUsd?: number | null;
  /** Decisions: the label it picked. */
  choice?: string | null;
  /** Only when a backup model answered for the step's own model: which, instead of which, and why. Its cost is at the backup's prices. */
  backup?: { model: string; from: string; why: string };
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
  [k: string]: unknown;
}

/** One thing a run did, from GET /runs/:id/activity. */
export interface RunActivityEvent {
  n: number;
  kind: "run.started" | "step.started" | "step.finished" | "agent.turn" | "tool.call" | "check" | "approval.waiting" | "run.finished";
  at: string | null;
  step: string | null;
  stepLabel: string | null;
  tone: "ok" | "fail" | "wait" | "info";
  /** One readable line. */
  title: string;
  /** The command's last output, the model's words or the reason. */
  detail: string | null;
  tool?: string;
  durationMs?: number | null;
  costUsd?: number | null;
  tokensIn?: number;
  tokensOut?: number;
}

/** Everything a run did, in time order. */
export interface RunActivity {
  runId: string;
  status: string;
  summary: { events: number; steps: number; turns: number; toolCalls: number; failed: number; waiting: number };
  events: RunActivityEvent[];
  /** Why part of the log is missing (a run older than your plan's run history). */
  note: string | null;
}

/** What a finished run gave back. Text files keep their first 24 KB (cut: true when longer); text is null for a binary file or one past the first 8. */
export interface RunResults {
  /** The last step's output. */
  output: { step: string; label: string | null; text: string } | null;
  /** The files the run's steps wrote or changed in its main sandbox, newest first (at most 20; dot folders, package folders and the flow's own files are left out). */
  files: { path: string; bytes: number; modified: string; text: string | null; cut: boolean; saved?: boolean; url?: string | null }[];
  moreFiles: number;
  /** Why there are no files, when there are none. */
  note: string | null;
  /** The run's lasting result link: the files it kept, at https://<name>.quietrobot.dev/, opening at entry (an HTML page) when it wrote one. Anyone with the link can open it. */
  link?: { url: string; entry: string | null; files: number; bytes: number; zipUrl: string } | null;
  keptFiles?: number;
  keptNote?: string | null;
  /** localhost addresses a step printed: they only worked inside the run's sandbox. */
  localLinks?: string[];
  /** The flow's graph.serve, which runs.preview uses. */
  serve?: { command: string; port: number } | null;
}

/** A live preview: a sandbox from the run's last checkpoint running the app, and a private link to its port that expires. */
export interface RunPreview {
  sandboxId: string;
  executionId: string | null;
  command: string;
  port: number;
  url: string;
  expiresAt: string | null;
}

/** Why a run is paused (status paused): the limit it is at, or progress when an agent or a loop kept repeating itself. */
export interface RunPause {
  kind: "budget" | "time" | "loops" | "daily" | "progress";
  why: string;
  detail: string | null;
  at: string;
  /** The run is stopped then if nobody continues it. */
  keptUntil: string;
}

/** A sandbox a run lost, and the one made in its place. */
export interface RecoveredSandbox {
  /** main, or the lane's or named sandbox's name. */
  sandbox: string;
  lost: string;
  now: string;
  /** The checkpoint the new one started from; null when it started new, with the flow's input files. */
  snapshotId: string | null;
  at: string;
  why: string;
  /** The steps it interrupted. */
  steps: string[];
}

export interface Run {
  id: string;
  name: string;
  /** The recipe it ran, if any. template is its old name. */
  recipe: string | null;
  template: string | null;
  /** The saved flow it ran and which of its versions, if any. */
  flowId: string | null;
  flowVersion: number | null;
  mode: "managed" | "external";
  status: RunStatus;
  guards: Guards;
  size?: RunSize;
  loops: number;
  costUsd: number;
  /** Model steps' cost at list prices, billed to your own key and counted toward budgetUsd. */
  modelCostUsd?: number;
  /** Seconds the run worked; waitedSec, the seconds it waited for people (not counted in elapsedSec). */
  elapsedSec: number;
  waitedSec?: number;
  stopReason: string | null;
  error: string | null;
  /** What its Output step handed back (Output's result), once the run has ended there. */
  result?: string | null;
  /** The flow values (graph.values) as its steps have set them; null for a flow without any, or once the run is trimmed. */
  values?: Record<string, string> | null;
  /** A rerun from a step (runs.rerun): the run and step it started from, and the checkpoint its main sandbox started with. */
  rerunOf?: { runId: string; stepId: string; node: string; label: string; snapshotId: string | null } | null;
  /** Why it is paused; null unless status is paused. runs.continue lets it go on. */
  paused?: RunPause | null;
  /** Its pauses that are over, oldest first (the newest 20). */
  pauses?: { kind: RunPause["kind"]; why: string; at: string; until: string; by: string }[];
  /** The sandboxes the run lost and replaced on the way, oldest first (the newest 50). */
  recovered?: RecoveredSandbox[];
  sandboxes: Record<string, string>;
  graph: Graph;
  forecast: Forecast | null;
  /** In get() and wait(); a list may leave them out. */
  steps?: RunStep[];
  /** Once the run has ended: its last output and the files it wrote. null while it runs. */
  results?: RunResults | null;
  metadata?: Record<string, string>;
  /** Kept in full past the plan's run history (runs.pin). */
  pinned?: boolean;
  /** When the run's step outputs were removed for age; its status, cost and timing stay. */
  trimmedAt?: string | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  [k: string]: unknown;
}

/**
 * What to play, just one of: a graph you give, a recipe by id, or a saved
 * flow by id. template is the old name for recipe and still works.
 */
export type GraphSource =
  | { graph: Graph; recipe?: undefined; flow?: undefined; template?: undefined }
  | { recipe: string; graph?: undefined; flow?: undefined; template?: undefined }
  | { flow: string; graph?: undefined; recipe?: undefined; template?: undefined }
  | { template: string; graph?: undefined; recipe?: undefined; flow?: undefined };

export type SimulateOptions = GraphSource & { guards?: Guards; size?: RunSize };

export type CreateRunOptions = GraphSource & {
  guards?: Guards;
  size?: RunSize;
  /** "external": you play the graph yourself and report its steps with runs.reportStep. */
  mode?: "managed" | "external";
  metadata?: Record<string, string>;
};

/** Where the builder draws each step, by step id. */
export type FlowLayout = Record<string, { x: number; y: number }>;

/** A flow in a list: without its graph. */
export interface FlowSummary {
  id: string;
  name: string;
  /** The recipe it was made from, if any. */
  recipe: string | null;
  /** How many steps it has. */
  steps: number;
  /** false for a draft that can't run yet; problem says why. */
  runnable: boolean;
  problem: string | null;
  createdAt: string;
  updatedAt: string;
  [k: string]: unknown;
}

/** A saved flow: a graph with its guards and the layout the builder draws. */
export interface Flow {
  id: string;
  name: string;
  graph: Graph;
  guards: Guards;
  layout: FlowLayout;
  /** The recipe it was made from, if any. */
  recipe: string | null;
  /** false for a draft that can't run yet; problem says why. */
  runnable: boolean;
  problem: string | null;
  createdAt: string;
  updatedAt: string;
  [k: string]: unknown;
}

/** A graph (with guards, layout and a name if you like), a recipe id, or nothing for a blank flow. */
export type CreateFlowOptions =
  | { graph?: Graph; guards?: Partial<Guards>; layout?: FlowLayout; name?: string; recipe?: undefined; $schema?: string }
  | { recipe: string; name?: string; graph?: undefined; guards?: undefined; layout?: undefined };

export interface UpdateFlowOptions {
  name?: string;
  graph?: Graph;
  guards?: Partial<Guards>;
  layout?: FlowLayout;
}

/** A version in a flow's history. */
export interface FlowVersionSummary {
  version: number;
  createdAt: string;
  createdBy: string | null;
  note: string | null;
  steps: number;
  [k: string]: unknown;
}

/** One version in full. */
export interface FlowVersion extends FlowVersionSummary {
  name: string;
  graph: Graph;
  guards: Guards;
  layout: FlowLayout;
}

export interface RunFlowOptions {
  /** The flow's own guards when left out. */
  guards?: Partial<Guards>;
  size?: RunSize;
  metadata?: Record<string, string>;
}

/** One step of an external run, as you report it. */
export interface StepReport {
  node: string;
  status: RunStepStatus;
  label?: string;
  sandboxId?: string;
  snapshotId?: string;
  message?: string;
  startedAt?: string | Date;
  finishedAt?: string | Date;
}

/** The answer to a step report. When stop is true a guard was reached: stop the loop. */
export interface StepAnswer {
  step: RunStep;
  stop: boolean;
  reason: string | null;
}

export interface WaitOptions {
  /** Default 30 minutes. Throws SandboxesError run_timeout after it. */
  timeoutMs?: number;
  /** Called for each step when it first shows up and each time its status changes. */
  onStep?: (step: RunStep, run: Run) => void;
}

/** A run is over in these states. */
export const RUN_FINISHED: readonly RunStatus[] = ["done", "failed", "stopped", "cancelled"];
/** Nothing more happens until someone continues it. */
const RUN_AT_REST: readonly RunStatus[] = [...RUN_FINISHED, "paused"];

/** A sandbox createMany didn't start, with the error a single create would have answered. */
export interface BatchFailure {
  code: string;
  message: string;
}

export interface CreateManyResult {
  /** The ones started, in order. */
  sandboxes: Sandbox[];
  /** One per sandbox not started. sandboxes.length + failed.length is the count asked for. */
  failed: BatchFailure[];
}

export interface DestroyOptions {
  /**
   * Changes in a sandbox's volumes are saved before it goes, and the destroy is refused when they can't be
   * (files_unreadable, volume_save_failed). true: destroy it without them; each volume keeps its last saved copy.
   */
  discardVolumeChanges?: boolean;
}

export interface DestroyManyOptions {
  /** 1 to 200 sandbox ids or saved sandbox names. */
  ids?: string[];
  /** 1 to 32 keys: a sandbox matches when its metadata has every key with this value. */
  metadata?: Record<string, string>;
  /**
   * Changes in a sandbox's volumes are saved before it goes, and the destroy is refused when they can't be
   * (files_unreadable, volume_save_failed). true: destroy it without them; each volume keeps its last saved copy.
   */
  discardVolumeChanges?: boolean;
}

export interface DestroyFailure {
  id: string;
  code: string;
  message: string;
}

export interface DestroyManyResult {
  /** Ids now stopped, including ones that already were. */
  destroyed: string[];
  /** Ids or names sent that aren't your sandboxes (or, with metadata, don't match it). */
  notFound: string[];
  failed: DestroyFailure[];
  /** metadata alone: more sandboxes match than this call took. Call again. */
  more: boolean;
}

export class SandboxesError extends Error {
  /**
   * Seconds to wait before trying again, from the Retry-After header. Set on
   * 429 rate_limited, for example when a createMany batch doesn't fit in the
   * per-minute create limit.
   */
  public retryAfter?: number;
  constructor(public status: number, public code: string, message: string, retryAfter?: number) {
    super(message);
    this.name = "SandboxesError";
    if (retryAfter !== undefined) this.retryAfter = retryAfter;
  }
}

/** Thrown when a person denies the command. */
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

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const enc = encodeURIComponent;

/**
 * A file larger than this is written in parts this size. The proxy in front of the API holds a request
 * body of 10 MB or more for about three seconds before passing it on; a part stays well under that.
 */
const FILE_PART_BYTES = 8 * 1024 * 1024;

/** Whether a template's newest build is done; throws when it failed. The template's own status stays "ready" on its older image while a rebuild runs. */
function newestBuildReady(t: TemplateInfo): boolean {
  const build = t.builds?.[0];
  const status = build?.status ?? t.status;
  if (status === "failed" || status === "cancelled") throw new SandboxesError(422, "build_failed", build?.error ?? `Template ${t.name} failed to build`);
  return status === "ready" && t.status === "ready";
}

/** What a build log gained since it was last read. The API keeps only a long log's end, so its start may be gone. */
function logAdded(before: string, now: string): string {
  if (now.startsWith(before)) return now.slice(before.length);
  const end = before.slice(-500);
  const at = now.lastIndexOf(end);
  return at < 0 ? now : now.slice(at + end.length);
}

const iso = (t?: string | Date) => (t instanceof Date ? t.toISOString() : t);
const times = (o: AuditFilter) => ({ from: iso(o.from), to: iso(o.to) });

function query(params: Record<string, unknown>): string {
  const q = new URLSearchParams(
    Object.entries(params)
      .filter(([, v]) => v !== undefined && v !== null)
      .map(([k, v]) => [k, String(v)]),
  ).toString();
  return q ? `?${q}` : "";
}

function isLoopbackHost(host: string): boolean {
  return ["localhost", "127.0.0.1", "[::1]"].includes(host) || host.endsWith(".localhost");
}

function plainHttpAllowed(u: URL, allowInsecure: boolean): boolean {
  if (u.protocol !== "http:") return false;
  return allowInsecure || isLoopbackHost(u.hostname.toLowerCase());
}

/** Refuses a plain-http API address unless it is this computer (or QR_ALLOW_INSECURE_HTTP=1), so the key never crosses a network in clear. */
function checkBaseUrl(raw: string, allowInsecure: boolean): void {
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    throw new Error(`The API address ${JSON.stringify(raw)} is not a web address.`);
  }
  if (u.protocol === "https:") return;
  if (plainHttpAllowed(u, allowInsecure)) return;
  throw new Error(
    `The API address ${JSON.stringify(raw)} must start with https:// (http:// is allowed only for localhost). Set QR_ALLOW_INSECURE_HTTP=1 to send your key over plain http on a network you trust.`,
  );
}

/** What an AG-UI client needs to reach a flow or a run. */
export interface AgUiEndpoint {
  url: string;
  headers: Record<string, string>;
}

/** One way to try the task: a direction, and who tries it. */
export interface TryWayInput {
  /** What makes this way different, such as "Bold and dark, with large type". Up to 1,000 characters. */
  direction: string;
  /** claude-code (the default) or codex. */
  agent?: "claude-code" | "codex";
  /** One of the agent's models. Left out: the agent's cheapest. */
  model?: string;
}

export interface TryInput {
  /** What every agent is asked to do. Up to 8,000 characters. */
  task: string;
  /** 2 to 5 ways, each a direction or a TryWayInput. */
  ways: (string | TryWayInput)[];
  /** The project's folder, inside the home folder. Needed only when the sandbox has several projects. */
  folder?: string;
  /** When an agent is stopped: 5 to 60, 30 when left out. */
  maxMinutes?: number;
  /** A key you make up so a retry after a timeout gets the first answer back instead of starting the copies twice. */
  idempotencyKey?: string;
}

/** How one way is doing. */
export interface TryWay {
  way: number;
  direction: string;
  agent: string;
  agentName: string;
  model: string;
  /** waiting: its command needs a person's approval first. */
  status: "waiting" | "working" | "done" | "stopped" | "failed";
  sandboxId: string | null;
  executionId: string | null;
  /** What it changed. added and removed are null for a file that isn't text. */
  files: { path: string; added: number | null; removed: number | null }[];
  /** Changed files beyond those listed. */
  moreFiles: number;
  /** The agent's last words. */
  said: string;
  /** The changes line by line, when asked for with { diff: true }. */
  diff?: string;
  diffCut?: boolean;
  /** A private link to its running site, when it has one. */
  siteUrl: string | null;
  /** Whether its sandbox is running now. Opening the site wakes it. */
  awake: boolean;
  error: string | null;
  /** Its sandbox time so far. What the agent's model costs is on your own key. */
  costUsd: number;
  startedAt: string;
  finishedAt: string | null;
  deleted: boolean;
}

/** One task, tried several ways, each in its own copy of the project. */
export interface TryInfo {
  id: string;
  sandboxId: string;
  folder: string;
  task: string;
  maxMinutes: number;
  /** open: compare and decide. split: closed with its sandboxes left running on their own. */
  status: "starting" | "open" | "keeping" | "kept" | "closed" | "split";
  keptWay: number | null;
  /** The project as it was before a way was kept. */
  snapshotId: string | null;
  /** Files that weren't copied, such as .env, because they may hold keys. */
  leftOut: string[];
  costUsd: number;
  createdAt: string;
  closedAt: string | null;
  ways: TryWay[];
}

/** Where a kept way went, and the snapshot that undoes it. */
export interface TryKept {
  folder: string;
  snapshotId: string | null;
  try: TryInfo;
}

const tryGoing = (t: TryInfo) => t.status === "starting" || t.ways.some((w) => w.status === "working");

/** Try it several ways: an agent tries one task in each of several copies of a project, and you keep the best. */
export class Tries {
  constructor(private readonly client: Sandboxes) {}

  /** Copies the project and starts an agent on each way. Answers once every agent has started, which can take a minute. */
  async start(sandboxId: string, input: TryInput): Promise<TryInfo> {
    const { idempotencyKey, ...body } = input;
    const r = await this.client.request<{ try: TryInfo }>("POST", `/sandboxes/${enc(sandboxId)}/tries`, body, false, undefined, idemHeader(idempotencyKey));
    return r.try;
  }

  /** A sandbox's tries, the newest first. */
  async list(sandboxId: string): Promise<TryInfo[]> {
    return (await this.client.request<{ tries: TryInfo[] }>("GET", `/sandboxes/${enc(sandboxId)}/tries`)).tries;
  }

  /** How each way is doing. { diff: true } adds the changes line by line. */
  async get(id: string, opts: { diff?: boolean } = {}): Promise<TryInfo> {
    return (await this.client.request<{ try: TryInfo }>("GET", `/tries/${enc(id)}${opts.diff ? "?diff=true" : ""}`)).try;
  }

  /** Waits until no agent is working. One that waits for a person's approval doesn't hold it up. */
  async wait(id: string, opts: { timeoutMs?: number; pollMs?: number } = {}): Promise<TryInfo> {
    const until = Date.now() + (opts.timeoutMs ?? 75 * 60_000);
    for (;;) {
      const t = await this.get(id);
      if (!tryGoing(t)) return t;
      if (Date.now() > until) throw new SandboxesError(408, "try_timeout", `Try ${id} is still going`);
      await sleep(opts.pollMs ?? 10_000);
    }
  }

  /** Stops one way's agent, or all of them. What they changed so far stays to compare. */
  async stop(id: string, way?: number): Promise<TryInfo> {
    return (await this.client.request<{ try: TryInfo }>("POST", `/tries/${enc(id)}/stop`, { way })).try;
  }

  /**
   * Brings one way's changes into the project, after a snapshot of it, and deletes the copies. When the project has
   * changed in the same places nothing is kept and it throws `project_changed`; { beside: true } puts the way in a
   * folder of its own next to the project instead.
   */
  async keep(id: string, way: number, opts: { beside?: boolean } = {}): Promise<TryKept> {
    return this.client.request<TryKept>("POST", `/tries/${enc(id)}/keep`, { way, ...opts });
  }

  /** Ends it with nothing kept. The copies are deleted, or with { keepSandboxes: true } left as sandboxes of their own. */
  async close(id: string, opts: { keepSandboxes?: boolean } = {}): Promise<TryInfo> {
    return (await this.client.request<{ try: TryInfo }>("DELETE", `/tries/${enc(id)}${opts.keepSandboxes ? "?keepSandboxes=true" : ""}`)).try;
  }
}

export class Sandboxes {
  private apiKey: string;
  private base: string;
  private f: typeof fetch;
  /** @internal */
  previewDomain = DEFAULT_PREVIEW_DOMAIN;

  constructor(opts: ClientOptions = {}) {
    const env = typeof process !== "undefined" && process ? process.env : ({} as Record<string, string | undefined>);
    this.apiKey = opts.apiKey ?? env.QR_API_KEY ?? "";
    if (!this.apiKey) throw new Error("No API key. Set QR_API_KEY (or pass apiKey). Create a key at https://quietrobot.ai/app/dashboard/keys");
    const root = (opts.baseUrl ?? env.QR_BASE_URL ?? DEFAULT_BASE_URL).replace(/\/$/, "");
    // A caller that supplies its own fetch owns the transport, so only the built-in one is held to this.
    checkBaseUrl(root, env.QR_ALLOW_INSECURE_HTTP === "1" || opts.fetch !== undefined);
    this.base = root + "/api/v1";
    this.f = opts.fetch ?? fetch;
  }

  private agUi(path: string): AgUiEndpoint {
    return { url: this.base + path, headers: { Authorization: `Bearer ${this.apiKey}` } };
  }

  /** @internal Ends a request early. The E2B layer's time limits use it. */
  requestSignal(): AbortSignal | undefined {
    return undefined;
  }

  /** @internal */
  async request<T>(method: string, path: string, body?: unknown, raw = false, contentType?: string, headers?: Record<string, string>): Promise<T> {
    const isBytes = body instanceof Uint8Array || body instanceof ArrayBuffer || typeof body === "string";
    const res = await this.f(this.base + path, {
      method,
      headers: {
        Authorization: `Bearer ${this.apiKey}`,
        ...USER_AGENT,
        ...headers,
        ...(contentType ? { "Content-Type": contentType } : body !== undefined && !isBytes ? { "Content-Type": "application/json" } : {}),
      },
      body: body === undefined ? undefined : isBytes ? (body as BodyInit) : JSON.stringify(body),
      signal: this.requestSignal(),
    });
    if (!res.ok) {
      const j = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
      const retry = res.headers?.get?.("retry-after");
      throw new SandboxesError(
        res.status,
        j?.error?.code ?? "http_error",
        j?.error?.message ?? `HTTP ${res.status}`,
        retry && /^\d+$/.test(retry) ? Number(retry) : undefined,
      );
    }
    return (raw ? new Uint8Array(await res.arrayBuffer()) : await res.json()) as T;
  }

  /**
   * Keys and tokens a sandbox can use without holding them. Values are
   * write-only: list() shows names and hosts, never values.
   */
  /** Spending rules for card keys (Privacy.com): try them, and see what is waiting for a person. */
  readonly spend = {
    /**
     * Tries the rules on one thing without saving or sending anything: an event
     * ({kind: "card.create", amountCents: 2500, cardType: "SINGLE_USE"}) or a call to
     * Privacy's API ({method: "POST", path: "/v1/cards", body: {...}}). Works on every plan.
     */
    test: (opts: { rules: SpendRules; event?: SpendEvent; call?: { method: string; path: string; body?: unknown } }): Promise<SpendDecision> =>
      this.request<SpendDecision>("POST", "/spend/test", opts),
    /** Card actions and charges that are waiting for a person (or were, with status). Deciding is for people, on the Approvals page. */
    holds: async (status?: SpendHold["status"]): Promise<SpendHold[]> =>
      (await this.request<{ holds: SpendHold[] }>("GET", `/spend-holds${status ? `?status=${status}` : ""}`)).holds,
  };

  /** Logins to private registries, for templates that start from an image which isn't public. */
  readonly registries = {
    list: async (): Promise<RegistryLogin[]> => (await this.request<{ registries: RegistryLogin[] }>("GET", "/registries")).registries,
    /**
     * Saves a login once the registry has accepted it. address is a registry
     * (ghcr.io) or part of one (ghcr.io/acme); the longest match is used. For
     * Amazon ECR, username is an access key id and password its secret key.
     * With an API key, only adds: an owner or admin replaces and deletes logins
     * on the dashboard.
     */
    add: (login: { address: string; username: string; password: string }): Promise<RegistryLogin> =>
      this.request<RegistryLogin>("POST", "/registries", login),
    /** Deletes a login. Owners and admins only: an API key can't. */
    delete: (id: string): Promise<RegistryLogin> => this.request<RegistryLogin>("DELETE", `/registries/${enc(id)}`),
  };

  readonly secrets = {
    list: async (): Promise<SecretInfo[]> => (await this.request<{ secrets: SecretInfo[] }>("GET", "/secrets")).secrets,
    /**
     * Adds a secret, or replaces the value and hosts of one with the same name.
     * Rules and budget are kept when left out.
     */
    set: (name: string, value: string, hosts: string[], opts: SecretOptions = {}): Promise<SecretInfo> =>
      this.request<SecretInfo>("POST", "/secrets", { name, value, hosts, ...opts }),
    /** Changes a secret's hosts, call rules or budget without sending the value again. */
    update: (name: string, changes: SecretOptions & { hosts?: string[] }): Promise<SecretInfo> =>
      this.request<SecretInfo>("PATCH", `/secrets/${enc(name)}`, changes),
    /**
     * Replaces a secret's value (rolls the key). Allowed hosts, rules and budget
     * are kept unless hosts is given. Where the service can be checked
     * (Anthropic, OpenAI) the new value is tested first; if it's refused the
     * old value stays and this throws SandboxesError with code "key_rejected".
     * Running sandboxes use the new value on their next call.
     */
    roll: (name: string, value: string, opts: { hosts?: string[] } = {}): Promise<SecretInfo> =>
      this.request<SecretInfo>("PATCH", `/secrets/${enc(name)}`, { value, ...opts }),
    /**
     * Checks a key with its service. Without value, tests the saved one (a
     * refusal marks it failing, a pass clears that). With value, tests that
     * candidate without saving it or changing anything.
     */
    test: (name: string, value?: string): Promise<SecretTest> =>
      this.request<SecretTest>("POST", `/secrets/${enc(name)}/test`, value === undefined ? {} : { value }),
    delete: (name: string): Promise<SecretInfo> => this.request<SecretInfo>("DELETE", `/secrets/${enc(name)}`),
  };

  /** Wallets whose private keys never leave Quiet Robot (see Wallet for use from inside a sandbox). */
  readonly wallets = {
    list: async (): Promise<WalletInfo[]> => (await this.request<{ wallets: WalletInfo[] }>("GET", "/wallets")).wallets,
    get: (name: string): Promise<WalletInfo> => this.request<WalletInfo>("GET", `/wallets/${enc(name)}`),
    /**
     * Makes a wallet whose key is generated on Quiet Robot's servers and never shown. Only an
     * owner or admin signed in to the dashboard can (an API key gets 403). It signs nothing until rules are set.
     */
    create: (name: string, opts: { rules?: WalletRules; privateKey?: string } = {}): Promise<WalletInfo> =>
      this.request<WalletInfo>("POST", "/wallets", { name, ...opts }),
    /** Replaces the wallet's rules (a person signed in to the dashboard only). */
    setRules: (name: string, rules: WalletRules): Promise<WalletInfo> => this.request<WalletInfo>("PATCH", `/wallets/${enc(name)}`, { rules }),
    delete: (name: string): Promise<WalletInfo> => this.request<WalletInfo>("DELETE", `/wallets/${enc(name)}`),
    /** What sandboxes asked wallets to sign, newest first. status: "held" for those waiting for a person. */
    requests: async (opts: { status?: WalletRequestInfo["status"]; wallet?: string; limit?: number } = {}): Promise<WalletRequestInfo[]> => {
      const q = new URLSearchParams(Object.entries(opts).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]));
      return (await this.request<{ requests: WalletRequestInfo[] }>("GET", `/wallet-requests${q.size ? `?${q}` : ""}`)).requests;
    },
    request: (id: string): Promise<WalletRequestInfo> => this.request<WalletRequestInfo>("GET", `/wallet-requests/${enc(id)}`),
  };

  /**
   * Commands a rule is holding until a person decides. Any key can list them;
   * only a person signed in to the dashboard can approve or deny, so a key
   * inside a sandbox can never let its own command through.
   */
  readonly approvals = {
    list: async (): Promise<Execution[]> => (await this.request<{ approvals: Execution[] }>("GET", "/approvals")).approvals,
  };

  /** Try one project several ways, each in its own copy, and keep the best. */
  readonly tries = new Tries(this);

  /** Messages between your sandboxes and your code. Inside a sandbox, use Channels.inSandbox() instead. */
  readonly channels: Channels & { delete(name: string): Promise<{ deleted: boolean }> } = Object.assign(
    new Channels(<T,>(method: string, path: string, body?: unknown) => this.request<T>(method, `/channels${path === "/" ? "" : path}`, body)),
    { delete: (name: string) => this.request<{ deleted: boolean }>("DELETE", `/channels/${enc(name)}`) },
  );

  /** Folders kept between sandboxes. Attach one with create({ volumes: [{ name, path }] }). */
  readonly volumes = {
    list: async (): Promise<VolumeInfo[]> => (await this.request<{ volumes: VolumeInfo[] }>("GET", "/volumes")).volumes,
    /** mode "shared" is a live folder many sandboxes mount at once (refused while not offered). durability (shared only): "peer" (default) or "local". */
    create: (name: string, opts: { mode?: "exclusive" | "shared"; durability?: "peer" | "local" } = {}): Promise<VolumeInfo> =>
      this.request<VolumeInfo>("POST", "/volumes", { name, ...opts }),
    get: (id: string): Promise<VolumeInfo> => this.request<VolumeInfo>("GET", `/volumes/${enc(id)}`),
    delete: (id: string): Promise<VolumeInfo> => this.request<VolumeInfo>("DELETE", `/volumes/${enc(id)}`),
  };

  /**
   * Saved logins for the Quiet Robot Agent Browser. A person signs in once
   * (startSignIn, then save), and sandboxes created with { browserLogin } start
   * signed in. The cookies and site storage are never returned.
   */
  /**
   * Your own domains for shared ports, such as demo.example.com:
   *
   *   const d = await qr.domains.add("demo.example.com", { sandboxId: sandbox.id, port: 3000 });
   *   // set d.dns.cname where you manage the domain's DNS, then:
   *   const { status, problem } = await qr.domains.verify("demo.example.com");
   */
  readonly domains = {
    list: async (opts: { sandboxId?: string } = {}): Promise<DomainInfo[]> => (await this.request<{ domains: DomainInfo[] }>("GET", `/domains${query(opts)}`)).domains,
    /** The port must be shared first (sandbox.ports.expose). Without a target, point it later. */
    add: (hostname: string, target: { sandboxId?: string; port?: number } = {}): Promise<DomainInfo> => this.request<DomainInfo>("POST", "/domains", { hostname, ...target }),
    /** By name or id. */
    get: (domain: string): Promise<DomainInfo> => this.request<DomainInfo>("GET", `/domains/${enc(domain)}`),
    /** Reads the DNS now. While it stays pending, problem says what is missing. */
    verify: (domain: string): Promise<DomainInfo & { problem: string | null }> => this.request("POST", `/domains/${enc(domain)}/verify`),
    /** Moves it to another sandbox or port at once, with no DNS change. null for both: it opens nothing. */
    point: (domain: string, target: { sandboxId?: string | null; port?: number | null }): Promise<DomainInfo> => this.request<DomainInfo>("PATCH", `/domains/${enc(domain)}`, target),
    remove: (domain: string): Promise<{ id: string; hostname: string; removed: boolean }> => this.request("DELETE", `/domains/${enc(domain)}`),
  };

  /**
   * Browser proxies: ways out for the Quiet Robot Agent Browser's traffic
   * (create with browser: { proxy: name }). Addresses are never returned.
   */
  readonly browserProxies = {
    list: async (): Promise<BrowserProxyInfo[]> => (await this.request<{ proxies: BrowserProxyInfo[] }>("GET", "/browser-proxies")).proxies,
    /** Adds one, or replaces the one with that name. url: http://user:pass@host:port. country: like "de". */
    put: (name: string, url: string, opts: { country?: string | null } = {}): Promise<BrowserProxyInfo> =>
      this.request<BrowserProxyInfo>("POST", "/browser-proxies", { name, url, ...opts }),
    get: (id: string): Promise<BrowserProxyInfo> => this.request<BrowserProxyInfo>("GET", `/browser-proxies/${enc(id)}`),
    delete: (id: string): Promise<BrowserProxyInfo> => this.request<BrowserProxyInfo>("DELETE", `/browser-proxies/${enc(id)}`),
  };

  /**
   * Your own CAPTCHA-solving account: which service, whether it is on, and the per-sandbox limit. Off unless an
   * owner or admin turns it on, signed in to the dashboard (CAPTCHA solving). The key is never returned.
   */
  readonly captchaSolver = {
    get: (): Promise<CaptchaSolverInfo> => this.request<CaptchaSolverInfo>("GET", "/captcha-solver"),
  };

  /**
   * Purchases browser agents asked to make, across the organization (a person
   * approves them on the Approvals page). sandbox.requestPurchase makes one.
   */
  readonly browserPurchases = {
    list: async (status?: BrowserPurchase["status"]): Promise<BrowserPurchase[]> =>
      (await this.request<{ data: BrowserPurchase[] }>("GET", `/browser-purchases${query({ status })}`)).data,
  };

  readonly browserLogins = {
    list: async (): Promise<BrowserLoginInfo[]> => (await this.request<{ logins: BrowserLoginInfo[] }>("GET", "/browser-logins")).logins,
    create: (name: string, sites: string[]): Promise<BrowserLoginInfo> => this.request<BrowserLoginInfo>("POST", "/browser-logins", { name, sites }),
    get: (id: string): Promise<BrowserLoginInfo> => this.request<BrowserLoginInfo>("GET", `/browser-logins/${enc(id)}`),
    update: (id: string, opts: { sites: string[] }): Promise<BrowserLoginInfo> => this.request<BrowserLoginInfo>("PATCH", `/browser-logins/${enc(id)}`, opts),
    delete: (id: string): Promise<BrowserLoginInfo> => this.request<BrowserLoginInfo>("DELETE", `/browser-logins/${enc(id)}`),
    /** Starts a 30-minute browser sandbox open at the site (or url). Sign in from its live view, then call save with its id. */
    startSignIn: (id: string, opts: { url?: string } = {}): Promise<SandboxInfo> => this.request<SandboxInfo>("POST", `/browser-logins/${enc(id)}/sign-in`, opts),
    /** Saves what a running sandbox's browser is signed in to, replacing the saved copy. */
    save: (id: string, sandboxId: string): Promise<BrowserLoginInfo> => this.request<BrowserLoginInfo>("POST", `/browser-logins/${enc(id)}/save`, { sandboxId }),
    /**
     * Sets the vault the browser types from (sandbox.fillLogin): username,
     * password, two-step setup key. Each optional; null clears one. Write-only.
     */
    setCredentials: (id: string, creds: { username?: string | null; password?: string | null; totpSecret?: string | null }): Promise<BrowserLoginInfo> =>
      this.request("PUT", `/browser-logins/${enc(id)}/credentials`, creds),
    clearCredentials: (id: string): Promise<BrowserLoginInfo> => this.request("DELETE", `/browser-logins/${enc(id)}/credentials`),
  };

  /** Playground runs that need a look: stuck, failing again and again, or costing far more than usual. An alert never stops a run. */
  readonly alerts = {
    /** Newest first; the open ones unless `state` says otherwise. */
    list: (opts: { state?: "open" | "muted" | "cleared"; run?: string; limit?: number } = {}): Promise<{ alerts: RunAlert[] }> => this.request("GET", `/alerts${query(opts)}`),
    /** For some minutes, or for the rest of its run when left out. */
    mute: (id: string, opts: { minutes?: number } = {}): Promise<RunAlert> => this.request("POST", `/alerts/${enc(id)}/mute`, opts),
    unmute: (id: string): Promise<RunAlert> => this.request("DELETE", `/alerts/${enc(id)}/mute`),
    settings: (): Promise<AlertSettings> => this.request("GET", "/alerts/settings"),
    /** Changes the fields given and keeps the rest. `flows` is replaced whole. The checks are on Pro and up. */
    updateSettings: (changes: AlertSettingsChange): Promise<AlertSettings> => this.request("PATCH", "/alerts/settings", changes),
  };

  /** Lifecycle events sent to your own URLs, signed the Standard Webhooks way. Check them with verifyWebhook(). */
  readonly webhooks = {
    list: (): Promise<{ webhooks: WebhookInfo[]; events: string[] }> => this.request("GET", "/webhooks"),
    /** The answer carries the signing secret, shown this once. events defaults to sandbox.*, approval.*, volume.save_failed and run.* (flow runs started, finished, failed, stopped, cancelled or waiting for a person). */
    create: (opts: { url: string; events?: string[]; description?: string }): Promise<WebhookInfo> => this.request("POST", "/webhooks", opts),
    get: (id: string): Promise<WebhookInfo> => this.request("GET", `/webhooks/${enc(id)}`),
    update: (id: string, opts: { url?: string; events?: string[]; description?: string; enabled?: boolean }): Promise<WebhookInfo> =>
      this.request("PATCH", `/webhooks/${enc(id)}`, opts),
    delete: (id: string): Promise<WebhookInfo> => this.request("DELETE", `/webhooks/${enc(id)}`),
    test: (id: string): Promise<unknown> => this.request("POST", `/webhooks/${enc(id)}/test`),
    rotateSecret: (id: string): Promise<WebhookInfo> => this.request("POST", `/webhooks/${enc(id)}/rotate-secret`),
    deliveries: (id: string): Promise<unknown> => this.request("GET", `/webhooks/${enc(id)}/deliveries`),
    redeliver: (id: string, deliveryId: string): Promise<unknown> =>
      this.request("POST", `/webhooks/${enc(id)}/deliveries/${enc(deliveryId)}/redeliver`),
  };

  /** What happened in your sandboxes. A "Logs only" API key can call these and nothing else. */
  readonly logs = {
    /** Searches every sandbox, newest first. Pass `next` back as `before` for older entries; it is null when there are none. */
    search: (opts: LogSearch = {}): Promise<{ entries: LogEntry[]; next: number | null; from: string }> =>
      this.request("GET", `/logs${query({ ...opts, from: isoTime(opts.from), to: isoTime(opts.to) })}`),
    /** Searches sandboxes, Playground runs and GitHub jobs at once, newest first. Pass `next` back as `before` for older ones. */
    searchAll: (opts: LogSearchAll = {}): Promise<LogSearchAllAnswer> =>
      this.request("GET", `/logs/all${query({ ...opts, from: isoTime(opts.from), to: isoTime(opts.to) })}`),
    /** One sandbox (id or name) or one Playground run (run_...) laid out in time: its commands, their results and what went wrong. Pass `next` back as `before` for what came earlier. */
    trace: (id: string, opts: { before?: string | Date } = {}): Promise<Trace> => this.request("GET", `/traces/${enc(id)}${query({ before: isoTime(opts.before) })}`),
  };

  /** Sandbox activity sent to your OpenTelemetry tool. An owner or admin sets the address in the dashboard, under OpenTelemetry; a key can read it and test it. */
  readonly telemetryExport = {
    get: (): Promise<TelemetryExportStatus> => this.request("GET", "/telemetry-export"),
    /** Sends one test record of each signal that is on, and says what the tool answered to each. */
    test: (): Promise<{ ok: boolean; results: { signal: string; ok: boolean; status: number | null; error: string | null }[] }> =>
      this.request("POST", "/telemetry-export/test"),
  };

  /** Loops and graphs: what a graph will do and cost before it runs. */
  readonly graphs = {
    /** The recipes under their old name. Use recipes.list(). */
    templates: async (): Promise<GraphTemplate[]> => (await this.request<{ templates: GraphTemplate[] }>("GET", "/graph-templates")).templates,
    /**
     * Plays a graph, a recipe or a saved flow 2,000 times (seeded) without
     * starting anything. The answer's forecast says what it will cost, how
     * long it takes, how many loops it makes and which guard stops it.
     */
    simulate: (opts: SimulateOptions): Promise<Simulation> => this.request<Simulation>("POST", "/graphs/simulate", opts),
  };

  /** Recipes: ready-made flows to start from, by category, each with its default guards. */
  readonly recipes = {
    /** Every recipe, or one level: list({ level: "everyday" }). */
    list: async (opts: { level?: RecipeLevel } = {}): Promise<Recipe[]> =>
      (await this.request<{ recipes: Recipe[] }>("GET", opts.level ? `/recipes?level=${enc(opts.level)}` : "/recipes")).recipes,
    get: (id: string): Promise<Recipe> => this.request<Recipe>("GET", `/recipes/${enc(id)}`),
  };

  /**
   * Agents: your flows with an agent step, and the Library of ready-made
   * agents to copy. An agent is a flow: open, run and change it with flows.
   */
  readonly agents = {
    /** Your flows with an agent step, newest change first: what each uses, its last run and the memory changes waiting. */
    list: async (): Promise<Agent[]> => (await this.request<{ agents: Agent[] }>("GET", "/agents")).agents,
    /** The Library's ready-made agents, without their graphs. */
    library: async (): Promise<LibraryAgent[]> => (await this.request<{ agents: LibraryAgent[] }>("GET", "/agents/library")).agents,
    /** One Library agent, with its graph and guards. */
    libraryAgent: (id: string): Promise<LibraryAgent> => this.request<LibraryAgent>("GET", `/agents/library/${enc(id)}`),
    /** Copies a Library agent into your flows (from its recipe when it is one, so the flow keeps the recipe's id) and returns the new flow. */
    use: async (id: string, opts: { name?: string } = {}): Promise<Flow> => {
      const a = await this.request<LibraryAgent>("GET", `/agents/library/${enc(id)}`);
      const name = opts.name ?? a.name;
      return this.request<Flow>("POST", "/flows", a.recipe ? { recipe: a.recipe, name } : { name, graph: a.graph, guards: a.guards });
    },
  };

  /**
   * Flows: graphs saved from the playground's builder or sent here, with
   * their guards, layout and versions. A flow may be a draft that doesn't run
   * yet; its problem says why.
   */
  readonly flows = {
    /** Your flows, newest change first, without their graphs. */
    list: async (): Promise<FlowSummary[]> => (await this.request<{ flows: FlowSummary[] }>("GET", "/flows")).flows,
    get: (id: string): Promise<Flow> => this.request<Flow>("GET", `/flows/${enc(id)}`),
    /** Saves a new flow from a graph, from a recipe ({ recipe: id }), or blank. Recorded as version 1. */
    create: (opts: CreateFlowOptions = {}): Promise<Flow> => this.request<Flow>("POST", "/flows", opts),
    /** Saves the flow. Fields left out keep their value. This doesn't record a version: saveVersion and a run of a changed flow do. */
    update: (id: string, opts: UpdateFlowOptions): Promise<Flow> => this.request<Flow>("PUT", `/flows/${enc(id)}`, opts),
    /** Deletes the flow and its versions. Its runs stay. */
    delete: (id: string): Promise<{ id: string; deleted: boolean }> => this.request("DELETE", `/flows/${enc(id)}`),
    /**
     * Checks a flow without saving or running it: a flow JSON, { flow: id } or
     * { recipe: id }. The same checks as a save and a run, your plan's
     * sandboxes at once, and the steps your Policies will likely hold.
     * valid is false, with problems, when it wouldn't run; nothing throws for that.
     * Merge steps that wait on each other in a circle are a problem (none could
     * ever start); a loop with no way to finish is one of the warnings.
     */
    validate: (opts: FlowDocument | { flow: string; size?: RunSize } | { recipe: string; guards?: Partial<Guards>; size?: RunSize }): Promise<FlowValidation> =>
      this.request<FlowValidation>("POST", "/flows/validate", opts),
    /**
     * Tries a flow's action rules on one tool call without saving or running
     * anything: what they would do with it (allow, ask, block, or none when no
     * rule has a say). Works on every plan; saving and running a flow with
     * rules is for paid plans. `step` limits it to the rules that cover that agent step.
     */
    testRules: (opts: { rules: ActionRule[]; call: ActionRuleCall; step?: string }): Promise<ActionRuleTestResult> =>
      this.request<ActionRuleTestResult>("POST", "/flows/rules/test", opts),
    /**
     * Opens an app connection (a remote MCP server) the way a run would, with
     * a saved secret's name as its key, and lists the tools an agent would
     * get. Nothing is saved. ok is false, with problem, when it can't be opened.
     */
    checkApp: (app: { url?: string; key?: string; header?: string; name?: string; kind?: "gmail"; account?: string }): Promise<{ ok: boolean; app: string; tools: { name: string; tool: string; description: string; readOnly: boolean }[]; notes: string[]; problem: string | null }> =>
      this.request("POST", "/flows/apps/check", { app }),
    /**
     * Drafts a flow from plain words, like "Every morning, summarize the news
     * about our competitors and ask me before posting it". Claude drafts it with
     * your own saved Claude key (ANTHROPIC_API_KEY first, or name one in key),
     * and it is checked like any flow. save: true also saves it (flowId).
     */
    draft: (opts: { description: string; key?: string; save?: boolean }): Promise<DraftedFlow> => this.request<DraftedFlow>("POST", "/flows/draft", opts),
    /** The flow JSON, without ids or timestamps. Pass it to create() to make a copy, here or in another organization. */
    export: (id: string): Promise<FlowDocument> => this.request<FlowDocument>("GET", `/flows/${enc(id)}/export`),
    /**
     * Flows as YAML: the same document as the flow JSON, for flows kept in
     * YAML files. The API reads YAML strictly (YAML 1.2, so `no` stays text;
     * quote text like 1.10 that would read as a number; no anchors or
     * aliases) into the same JSON, so every check and answer is the same.
     */
    yaml: {
      /** The flow as YAML text. Its first line points YAML editors at the flow schema. */
      export: async (id: string): Promise<string> => new TextDecoder().decode(await this.request<Uint8Array>("GET", `/flows/${enc(id)}/export?format=yaml`, undefined, true)),
      /** Like validate() with a flow, from YAML text. */
      validate: (text: string): Promise<FlowValidation> => this.request<FlowValidation>("POST", "/flows/validate", text, false, "application/yaml"),
      /** Like create(), from YAML text: a new flow. */
      create: (text: string): Promise<Flow> => this.request<Flow>("POST", "/flows", text, false, "application/yaml"),
      /** Like update(), from YAML text: fields left out keep their value. */
      update: (id: string, text: string): Promise<Flow> => this.request<Flow>("PUT", `/flows/${enc(id)}`, text, false, "application/yaml"),
    },
    /** The flow JSON's schema (JSON Schema 2020-12), for editors. */
    schema: (): Promise<Record<string, unknown>> => this.request<Record<string, unknown>>("GET", "/flows/schema"),
    /** The flow's versions, newest first. The newest 50 are kept. */
    versions: async (id: string): Promise<FlowVersionSummary[]> =>
      (await this.request<{ versions: FlowVersionSummary[] }>("GET", `/flows/${enc(id)}/versions`)).versions,
    /** One version in full: its graph, guards and layout. */
    version: (id: string, version: number): Promise<FlowVersion> =>
      this.request<FlowVersion>("GET", `/flows/${enc(id)}/versions/${enc(String(version))}`),
    /** Saves the flow as it is now as a new version, with a note of up to 200 characters. Returns its number. */
    saveVersion: async (id: string, opts: { note?: string } = {}): Promise<number> =>
      (await this.request<{ version: number }>("POST", `/flows/${enc(id)}/versions`, opts)).version,
    /** Puts a version back: the flow's graph, guards and layout become that version's (the name stays), recorded as a new version. */
    restore: (id: string, version: number): Promise<Flow> => this.request<Flow>("POST", `/flows/${enc(id)}/restore`, { version }),
    /** Runs the flow, like runs.create({ flow: id }). The run's flowVersion says which version it ran. */
    run: (id: string, opts: RunFlowOptions = {}): Promise<Run> => this.request<Run>("POST", `/flows/${enc(id)}/runs`, opts),
    /**
     * The flow as an AG-UI agent (https://docs.ag-ui.com): where an AG-UI client sends its runs, and the headers it
     * sends. In your server: new HttpAgent(qr.flows.agUi(id)) with @ag-ui/client. The headers hold your API key, so
     * never pass them to a web page.
     */
    agUi: (id: string): AgUiEndpoint => this.agUi(`/flows/${enc(id)}/ag-ui`),
    /** The flow's runs, newest first (limit up to 100). */
    runs: async (id: string, opts: { limit?: number } = {}): Promise<Run[]> =>
      (await this.request<{ runs: Run[] }>("GET", `/flows/${enc(id)}/runs${query({ limit: opts.limit })}`)).runs,
    /** The flow's triggers: what starts it on its own. */
    triggers: async (id: string): Promise<FlowTrigger[]> =>
      (await this.request<{ triggers: FlowTrigger[] }>("GET", `/flows/${enc(id)}/triggers`)).triggers,
    /**
     * Adds a trigger, up to 10 a flow: a webhook, a schedule, GitHub events,
     * a form, an email address or a Slack message.
     * secret is in this answer only: the webhook's token (send it in
     * X-QR-Token), or the secret for GitHub's webhook form. Triggers need Pay
     * as you go with a card; otherwise 402 card_required.
     */
    addTrigger: (id: string, opts: TriggerOptions & { kind: FlowTrigger["kind"] }): Promise<{ trigger: FlowTrigger; secret?: string }> =>
      this.request("POST", `/flows/${enc(id)}/triggers`, opts),
    /** Turns a trigger on or off, or changes its schedule, events or repository. */
    updateTrigger: (id: string, triggerId: string, opts: TriggerOptions): Promise<FlowTrigger> =>
      this.request<FlowTrigger>("PATCH", `/flows/${enc(id)}/triggers/${enc(triggerId)}`, opts),
    deleteTrigger: (id: string, triggerId: string): Promise<{ id: string; deleted: boolean }> =>
      this.request("DELETE", `/flows/${enc(id)}/triggers/${enc(triggerId)}`),
    /** The flow's memory: notes its agents keep between runs (on when graph.memory is true), and how many proposed changes wait for a person. */
    memory: (id: string): Promise<FlowMemory> => this.request<FlowMemory>("GET", `/flows/${enc(id)}/memory`),
    /** Writes the memory yourself (saved at once, kept in its history), or turns autoApprove on or off (on needs a signed-in person who may approve). */
    updateMemory: (id: string, opts: { content?: string; autoApprove?: boolean }): Promise<FlowMemory> => this.request<FlowMemory>("PUT", `/flows/${enc(id)}/memory`, opts),
    /** Changes to the memory, newest first: agents' proposals and people's edits, each with its diff. */
    memoryChanges: async (id: string, opts: { status?: "pending" | "approved" | "rejected" } = {}): Promise<FlowMemoryChange[]> =>
      (await this.request<{ changes: FlowMemoryChange[] }>("GET", `/flows/${enc(id)}/memory-changes${query({ status: opts.status })}`)).changes,
    /** Approves or rejects a waiting change. Only a person signed in to the dashboard may (an API key gets 403). force saves over memory that changed since. */
    decideMemoryChange: (id: string, changeId: string, opts: { decision: "approve" | "reject"; force?: boolean }): Promise<{ change: FlowMemoryChange; memory: FlowMemory }> =>
      this.request("POST", `/flows/${enc(id)}/memory-changes/${enc(changeId)}`, opts),
    /** What a run of the flow will do and cost, like graphs.simulate({ flow: id }). */
    simulate: (id: string, opts: { guards?: Guards; size?: RunSize } = {}): Promise<Simulation> =>
      this.request<Simulation>("POST", "/graphs/simulate", { flow: id, ...opts }),
  };

  /**
   * GitHub Actions runner pools: each queued job in the repository or
   * organization whose runs-on asks for quietrobot (or quietrobot-4cpu,
   * quietrobot-performance-8cpu, quietrobot-ultra, ...) gets a fresh sandbox for that one job,
   * destroyed when the job ends and billed by the second.
   */
  readonly githubRunners = {
    list: async (): Promise<GitHubRunnerPool[]> => (await this.request<{ pools: GitHubRunnerPool[] }>("GET", "/github-runners")).pools,
    /** The pool and its latest jobs. */
    get: (id: string, opts: { limit?: number } = {}): Promise<GitHubRunnerPool> =>
      this.request<GitHubRunnerPool>("GET", `/github-runners/${enc(id)}${query({ limit: opts.limit })}`),
    /** Adds a pool. Paste webhookUrl and webhookSecret into the GitHub webhook form. */
    create: (opts: GitHubRunnerOptions & { token: string }): Promise<GitHubRunnerPool> => this.request<GitHubRunnerPool>("POST", "/github-runners", opts),
    update: (id: string, opts: GitHubRunnerOptions): Promise<GitHubRunnerPool> => this.request<GitHubRunnerPool>("PATCH", `/github-runners/${enc(id)}`, opts),
    /** Removes the pool; its running runners are stopped. */
    delete: (id: string): Promise<{ id: string; deleted: boolean }> => this.request("DELETE", `/github-runners/${enc(id)}`),
    /** A new webhook secret: the old one stops working at once. */
    rotateSecret: (id: string): Promise<GitHubRunnerPool> => this.request<GitHubRunnerPool>("POST", `/github-runners/${enc(id)}/rotate-secret`),
    /**
     * Jobs across every pool, newest first, each with its cost and GitHub's price for the same. `q` finds words in the names of
     * the job, its workflow and its repository, `failed` keeps only jobs that failed, `before` (the last job's id) goes further back.
     */
    jobs: async (opts: { limit?: number; pool?: string; repo?: string; status?: string; q?: string; failed?: boolean; before?: string } = {}): Promise<GitHubRunnerJob[]> =>
      (await this.request<{ jobs: GitHubRunnerJob[] }>("GET", `/github-runners/jobs${query(opts)}`)).jobs,
    /** One job in full: steps with their times, timings, size, peak use, cost and why it failed. `id` is the job's id from jobs(). */
    job: async (id: string): Promise<{ job: GitHubRunnerJob; connection: { id: string; name: string } | null }> => this.request("GET", `/github-runners/jobs/${enc(id)}`),
    /** GitHub's log of a job: the last 400,000 characters, and with `sections` split into the set-up, each step and the clean-up. */
    jobLog: (id: string, opts: { sections?: boolean } = {}): Promise<{ truncated: boolean; text?: string; sections?: { name: string; failed: boolean; lines: { t: string; k?: string }[] }[] }> =>
      this.request("GET", `/github-runners/jobs/${enc(id)}/logs${query({ sections: opts.sections ? "1" : undefined })}`),
    /**
     * Finds words in the logs of finished jobs across every repository, newest first. The last 7 days unless `from`
     * says otherwise. Searches connections with `saveLogs` on: update(id, { saveLogs: true }).
     */
    searchLogs: (
      q: string,
      opts: { repo?: string; workflow?: string; job?: string; failed?: boolean; from?: string | Date; to?: string | Date; before?: string; limit?: number; matches?: number } = {},
    ): Promise<GitHubRunnerLogSearch> => {
      const time = (t?: string | Date) => (t instanceof Date ? t.toISOString() : t);
      return this.request("GET", `/github-runners/logs${query({ q, ...opts, failed: opts.failed ? "true" : undefined, from: time(opts.from), to: time(opts.to) })}`);
    },
    /** Re-runs a finished job on GitHub, like its Re-run button (`debug` turns on GitHub's debug logging). Needs the app's Actions: Read and write; otherwise a 409 github_permission says what to approve. */
    rerunJob: (id: string, opts: { debug?: boolean } = {}): Promise<{ ok: boolean; runUrl: string }> => this.request("POST", `/github-runners/jobs/${enc(id)}/rerun`, { debug: opts.debug === true }),
    /** The last `days` (default 30) of jobs: count, minutes, cost, GitHub's price, the saving and the median wait to start. */
    summary: (opts: { days?: number } = {}): Promise<GitHubRunnerSummary> => this.request<GitHubRunnerSummary>("GET", `/github-runners/summary${query(opts)}`),
    /** The guided setup as data: checklist and next step, machines with prices, the credit check for `size` (like `eco-2`), the runs-on label, the workflow change and agent instructions. */
    setup: (opts: { size?: string } = {}): Promise<Record<string, unknown>> => this.request("GET", `/github-runners/setup${query(opts)}`),
    /** The GitHub App: whether it's offered, the browser link that installs it, and the connected installations. */
    app: (): Promise<{ available: boolean; installUrl: string | null; installations: Record<string, unknown>[] }> => this.request("GET", "/github-runners/app"),
    /** An app pool's repositories and which ones run jobs. Change them with update(id, { repositories }). */
    repos: (id: string): Promise<{ all: boolean; more: boolean; repos: { fullName: string; private: boolean; archived: boolean; chosen: boolean }[] }> =>
      this.request("GET", `/github-runners/${enc(id)}/repos`),
    /** What the connection's Actions cache holds (actions/cache, setup-node cache:, Buildx type=gha): size per repository, the newest entries, the limits and how often jobs found what they asked for (`use`). */
    cache: (id: string, opts: { repository?: string; limit?: number } = {}): Promise<GitHubRunnerCache> =>
      this.request<GitHubRunnerCache>("GET", `/github-runners/${enc(id)}/cache${query({ repository: opts.repository, limit: opts.limit })}`),
    /** Removes every cache of one repository (owner/name). The next job starts without one. */
    purgeCache: (id: string, repository: string): Promise<{ repository: string; deleted: number; freedBytes: number }> =>
      this.request("DELETE", `/github-runners/${enc(id)}/cache${query({ repository })}`),
    /** Audit, then block: the hosts each repository's jobs were seen to reach. `status` is allowed, approved or needs_review (block refuses it on a restricted connection until kept). */
    recordedHosts: (id: string, opts: { repository?: string } = {}): Promise<Record<string, unknown>> => this.request("GET", `/github-runners/${enc(id)}/baselines${query({ repository: opts.repository })}`),
    /** Keeps (approved: true, the default) or un-keeps recorded hosts of one repository, so block allows them. A host must already be recorded. */
    keepRecordedHosts: (id: string, repository: string, hosts: string[], opts: { approved?: boolean } = {}): Promise<{ repository: string; rules: string[]; approved: boolean }> =>
      this.request("POST", `/github-runners/${enc(id)}/baselines`, { repository, rules: hosts, approved: opts.approved ?? true }),
  };

  /**
   * Runs play a graph on real sandboxes and stop themselves at a guard
   * (loops, time, spend), checked on the server. An external run is one you
   * play yourself (LangGraph and the like) and report with reportStep.
   */
  readonly runs = {
    /** Starts a run of a graph, of a recipe ({ recipe: id }) or of a saved flow ({ flow: id }). */
    create: (opts: CreateRunOptions): Promise<Run> => this.request<Run>("POST", "/runs", opts),
    /** Recent runs, newest first (limit up to 100). */
    list: async (opts: { limit?: number } = {}): Promise<Run[]> =>
      (await this.request<{ runs: Run[] }>("GET", `/runs${query({ limit: opts.limit })}`)).runs,
    /** The run with its steps. */
    get: (id: string): Promise<Run> => this.request<Run>("GET", `/runs/${enc(id)}`),
    /** Everything the run did, in time order: steps, agent turns, commands, files, checks and holds for a person. Filter by kind, tone or step. */
    activity: (id: string, opts: { kind?: RunActivityEvent["kind"][]; tone?: RunActivityEvent["tone"]; step?: string } = {}): Promise<RunActivity> =>
      this.request<RunActivity>("GET", `/runs/${enc(id)}/activity${query({ kind: opts.kind?.join(","), tone: opts.tone, step: opts.step })}`),
    /** A run that already started, as an AG-UI stream: like flows.agUi, and following it changes nothing. */
    agUi: (id: string): AgUiEndpoint => this.agUi(`/runs/${enc(id)}/ag-ui`),
    /** Stops a run; its sandboxes are deleted as usual. */
    cancel: (id: string): Promise<Run> => this.request<Run>("POST", `/runs/${enc(id)}/cancel`),
    /**
     * A paused run goes on where it was. guards raises the limit it is at (400 still_at_limit when it isn't raised
     * enough; limits left out stay), note tells the agents at work something.
     */
    continue: (id: string, opts: { guards?: Guards; note?: string } = {}): Promise<Run> => this.request<Run>("POST", `/runs/${enc(id)}/continue`, opts),
    /** Keeps a finished run's step outputs past your plan's run history. */
    pin: (id: string): Promise<Run> => this.request<Run>("POST", `/runs/${enc(id)}/pin`),
    /** Lets a pinned run's outputs be removed with your other old runs. */
    unpin: (id: string): Promise<Run> => this.request<Run>("DELETE", `/runs/${enc(id)}/pin`),
    /** Makes a new result link for the files a finished run kept (the old address stops working). */
    link: (id: string): Promise<{ url: string | null; entry: string | null }> => this.request("POST", `/runs/${enc(id)}/page`),
    /** Turns a run's result link off at once. */
    unlink: (id: string): Promise<{ url: string | null; entry: string | null }> => this.request("DELETE", `/runs/${enc(id)}/page`),
    /**
     * Reruns a finished run from one of its steps, as a new run: the steps before it don't run again (the main
     * sandbox starts from the checkpoint the last of them saved, kept 24 hours) and their results are carried
     * over. step: a step's id from runs.get (steps[].id), or a step's id in the flow. version "latest" plays the
     * saved flow as it is now. warnings says what the new run won't have.
     */
    rerun: (id: string, opts: { step: string; version?: "run" | "latest"; guards?: Partial<Guards> }): Promise<Run & { warnings: string[]; checkpointOf: { stepId: string; node: string; label: string } | null }> =>
      this.request("POST", `/runs/${enc(id)}/rerun`, opts),
    /** Starts what a finished run built from its last checkpoint and shares its port for an hour. Left out: the flow's graph.serve, else a guess from its files. */
    preview: (id: string, opts: { command?: string; port?: number } = {}): Promise<RunPreview> => this.request<RunPreview>("POST", `/runs/${enc(id)}/preview`, opts),
    /** Polls the run every second until it is done, failed, stopped, cancelled or paused at a limit, and returns it. */
    wait: async (id: string, opts: WaitOptions = {}): Promise<Run> => {
      const deadline = Date.now() + (opts.timeoutMs ?? 30 * 60_000);
      const seen = new Map<string, string>();
      for (;;) {
        const run = await this.runs.get(id);
        for (const step of run.steps ?? []) {
          if (seen.get(step.id) === step.status) continue;
          seen.set(step.id, step.status);
          opts.onStep?.(step, run);
        }
        if (RUN_AT_REST.includes(run.status)) return run;
        if (Date.now() > deadline) throw new SandboxesError(408, "run_timeout", `Run ${id} is still ${run.status}`);
        await sleep(1000);
      }
    },
    /** External runs: ends the run as done or failed (with the error). */
    finish: (id: string, opts: { status: "done" | "failed"; error?: string }): Promise<Run> =>
      this.request<Run>("POST", `/runs/${enc(id)}/finish`, opts),
    /** External runs: reports one step. When the answer says stop, a guard was reached; stop the loop. */
    reportStep: (id: string, step: StepReport): Promise<StepAnswer> =>
      this.request<StepAnswer>("POST", `/runs/${enc(id)}/steps`, {
        ...step,
        startedAt: isoTime(step.startedAt),
        finishedAt: isoTime(step.finishedAt),
      }),
  };

  async create(opts: CreateOptions = {}): Promise<Sandbox> {
    const { idempotencyKey, ...body } = opts;
    return new Sandbox(this, await this.request<SandboxInfo>("POST", "/sandboxes", body, false, undefined, idemHeader(idempotencyKey)));
  }

  /** A sandbox by id, or by name for a saved one. */
  async get(id: string): Promise<Sandbox> {
    return new Sandbox(this, await this.request<SandboxInfo>("GET", `/sandboxes/${enc(id)}`));
  }

  /** Same as get(): attach to a sandbox started elsewhere. */
  connect(id: string): Promise<Sandbox> {
    return this.get(id);
  }

  /**
   * Your organization's sandboxes, newest first, stopped ones included. Give a status, or
   * { status, metadata, limit }: any of several statuses, every metadata pair, at most limit (100 unless given, up to 500).
   */
  async list(filter: SandboxInfo["status"] | ListOptions = {}): Promise<SandboxInfo[]> {
    const { status, metadata, limit } = typeof filter === "string" ? ({ status: filter } as ListOptions) : filter;
    const pairs = Object.entries(metadata ?? {}).map(([k, v]) => `metadata=${encodeURIComponent(`${k}=${v}`)}`);
    const q = [query({ status: Array.isArray(status) ? status.join(",") : status, limit }).slice(1), ...pairs].filter(Boolean).join("&");
    return (await this.request<{ sandboxes: SandboxInfo[] }>("GET", `/sandboxes${q ? `?${q}` : ""}`)).sandboxes;
  }

  /**
   * Starts count sandboxes (1 to 100) in one call, each made from opts exactly
   * as create() makes one; run isn't taken. With count over 1, a name is
   * numbered: <name>-1, <name>-2, ... Partial success is normal: the result
   * has the ones started, in order, and in failed one entry per sandbox that
   * wasn't (codes such as limit_reached, capacity, name_taken, start_failed, or
   * batch_timeout when the call ran out of time: start the rest in another
   * call). When none started, throws the first failure as SandboxesError.
   *
   * The call counts as count creates against the per-minute create limit, all
   * or none: when it doesn't fit, it throws SandboxesError 429 rate_limited
   * with retryAfter and nothing starts. It can take up to about three minutes.
   */
  async createMany(count: number, opts: Omit<CreateOptions, "run"> = {}): Promise<CreateManyResult> {
    if (opts && (opts as CreateOptions).run !== undefined) throw new Error("createMany: run isn't taken; start the sandboxes, then run the command in each");
    const { idempotencyKey, ...sandbox } = opts as CreateOptions;
    const r = await this.request<{ sandboxes: SandboxInfo[]; failed?: BatchFailure[] }>("POST", "/sandboxes/batch", { count, sandbox }, false, undefined, idemHeader(idempotencyKey));
    return { sandboxes: r.sandboxes.map((s) => new Sandbox(this, s)), failed: r.failed ?? [] };
  }

  /**
   * Destroys many sandboxes in one call, each as sandbox.destroy() does. Give
   * ids (1 to 200 sandbox ids or saved sandbox names), metadata (every key and
   * value must match), or both (only the ids whose metadata matches). ids
   * alone takes sandboxes in any status; metadata alone takes your sandboxes
   * that aren't stopped yet, at most 200 a call, and more is true when others
   * match: call again, or use destroyMatching(). One already stopped counts as
   * destroyed. Neither, or an empty list or object, throws before anything is
   * sent: this never destroys everything.
   */
  async destroyMany(opts: DestroyManyOptions): Promise<DestroyManyResult> {
    const ids = opts?.ids;
    const metadata = opts?.metadata;
    if (ids !== undefined && !ids.length) throw new Error("destroyMany: ids is empty. An empty list never means all");
    if (metadata !== undefined && !Object.keys(metadata).length) throw new Error("destroyMany: metadata is empty. An empty match never means all");
    if (!ids && !metadata) throw new Error("destroyMany: give ids, metadata or both");
    const r = await this.request<DestroyManyResult>("POST", "/sandboxes/destroy", { ...(ids ? { ids } : {}), ...(metadata ? { metadata } : {}), ...(opts.discardVolumeChanges ? { discardVolumeChanges: true } : {}) });
    return { destroyed: r.destroyed ?? [], notFound: r.notFound ?? [], failed: r.failed ?? [], more: !!r.more };
  }

  /**
   * Destroys every sandbox not yet stopped whose metadata has each key and
   * value given, calling destroyMany({ metadata }) again while more match.
   * Stops early, with more still true, when a call destroys none (each one it
   * took failed). metadata must have at least one key.
   */
  async destroyMatching(metadata: Record<string, string>, opts: DestroyOptions = {}): Promise<DestroyManyResult> {
    const out: DestroyManyResult = { destroyed: [], notFound: [], failed: [], more: false };
    const failed = new Map<string, DestroyFailure>();
    for (;;) {
      const r = await this.destroyMany({ metadata, ...opts });
      out.destroyed.push(...r.destroyed);
      out.notFound.push(...r.notFound);
      for (const f of r.failed) failed.set(f.id, f);
      for (const id of r.destroyed) failed.delete(id);
      out.more = r.more;
      if (!r.more || !r.destroyed.length) break;
    }
    out.failed = [...failed.values()];
    return out;
  }

  async snapshots(): Promise<SnapshotInfo[]> {
    return (await this.request<{ snapshots: SnapshotInfo[] }>("GET", "/snapshots")).snapshots;
  }

  async deleteSnapshot(id: string): Promise<SnapshotInfo> {
    return this.request<SnapshotInfo>("DELETE", `/snapshots/${enc(id)}`);
  }

  /**
   * Starts up to 100 running sandboxes from a memory snapshot
   * (sbx.snapshot(name, { memory: true })). Each carries on from the moment of
   * the save, with its memory, running programs, env and files, its own id and
   * no ports. Copies that didn't start are in errors. A few start at a time,
   * so a large count can take minutes; idempotencyKey makes a retry safe.
   */
  async startSnapshot(id: string, opts: { count?: number; name?: string; timeoutSec?: number; idempotencyKey?: string } = {}): Promise<{ sandboxes: Sandbox[]; errors: { code: string; message: string }[]; totalMs?: number }> {
    const { idempotencyKey, ...body } = opts;
    const r = await this.request<{ sandboxes: SandboxInfo[]; errors?: { code: string; message: string }[]; totalMs?: number }>("POST", `/snapshots/${enc(id)}/start`, body, false, undefined, idemHeader(idempotencyKey));
    return { ...r, sandboxes: r.sandboxes.map((s) => new Sandbox(this, s)), errors: r.errors ?? [] };
  }

  async reservations(): Promise<Reservation[]> {
    return (await this.request<{ reservations: Reservation[] }>("GET", "/reservations")).reservations;
  }

  async execution(id: string): Promise<Execution> {
    return this.request<Execution>("GET", `/executions/${enc(id)}`);
  }

  /** Your templates, and ours that can start now. */
  async templates(): Promise<{ templates: TemplateInfo[]; official: OfficialTemplateInfo[] }> {
    return this.request("GET", "/templates");
  }

  /** One of your templates by id or name, with its recent builds. */
  async template(idOrName: string): Promise<TemplateInfo> {
    return this.request<TemplateInfo>("GET", `/templates/${enc(idOrName)}`);
  }

  /**
   * Builds your own template from a Dockerfile that starts FROM one of ours
   * (quietrobot/base, quietrobot/browser, ...) or any public Linux image
   * (node:24), or a private image a saved login covers (registries.add). image
   * alone, without a dockerfile, makes a template of that image as it is. files is the folder COPY and ADD take from, start is what every
   * new sandbox runs, and cpus and memoryMb are the size of a sandbox that
   * names none. Builds are billed at Eco rates. wait: true (the default) waits
   * until the build is ready or fails, and onLog gets the build's output as it
   * comes.
   */
  async createTemplate(opts: { name: string; dockerfile?: string; image?: string; files?: TemplateFiles; start?: TemplateStart; cpus?: number; memoryMb?: number; description?: string; warmPool?: number; wait?: boolean; timeoutMs?: number; onLog?: (text: string) => void }): Promise<TemplateInfo> {
    const { wait = true, timeoutMs, onLog, files, ...body } = opts;
    const t = await this.request<TemplateInfo>("POST", "/templates", { ...body, files: files === undefined ? undefined : await this.sendTemplateFiles(files) });
    return wait ? this.waitForTemplate(t.id, timeoutMs, onLog) : t;
  }

  /**
   * Sends the folder a template's Dockerfile copies from, and returns its id
   * for createTemplate and rebuildTemplate, which also take the folder itself.
   * Its .dockerignore is followed; without one, .git and node_modules stay out.
   * Bytes are sent as they are: a gzipped tar, at most 100 MB.
   */
  async sendTemplateFiles(files: TemplateFiles): Promise<string> {
    if (typeof files === "string" && files.startsWith("tfl_")) return files;
    const packed = typeof files === "string" ? await pack(files) : files;
    return (await this.request<{ id: string }>("POST", "/template-files", packed, false, "application/gzip")).id;
  }

  /** Builds a template again. What you leave out is the last build's; files or start as null means none. */
  async rebuildTemplate(idOrName: string, changes: string | { dockerfile?: string; image?: string; files?: TemplateFiles | null; start?: TemplateStart | null } = {}): Promise<TemplateBuild> {
    const { files, ...body } = typeof changes === "string" ? { dockerfile: changes, files: undefined } : changes;
    // The API answers { build, warnings }.
    const r = await this.request<{ build?: TemplateBuild } & Partial<TemplateBuild>>("POST", `/templates/${enc(idOrName)}/builds`, { ...body, files: files ? await this.sendTemplateFiles(files) : files });
    return (r.build ?? r) as TemplateBuild;
  }

  /** Changes a template without a build. null takes start or the size away. */
  async updateTemplate(idOrName: string, changes: { description?: string | null; warmPool?: number; start?: TemplateStart | null; cpus?: number | null; memoryMb?: number | null }): Promise<TemplateInfo> {
    return this.request<TemplateInfo>("PATCH", `/templates/${enc(idOrName)}`, changes);
  }

  async deleteTemplate(idOrName: string): Promise<TemplateInfo> {
    return this.request<TemplateInfo>("DELETE", `/templates/${enc(idOrName)}`);
  }

  /** A build and the end of its log. */
  async templateBuild(id: string): Promise<TemplateBuild> {
    return this.request<TemplateBuild>("GET", `/template-builds/${enc(id)}`);
  }

  /** Gives onLog what the template's newest build printed since `seen`; returns the log as it is now. */
  private async followBuildLog(t: TemplateInfo, seen: string, onLog?: (text: string) => void): Promise<string> {
    const latest = t.builds?.[0]?.id;
    if (!onLog || !latest) return seen;
    const now = (await this.templateBuild(latest)).log || seen;
    const more = logAdded(seen, now);
    if (more) onLog(more);
    return now;
  }

  /** Waits for a template's newest build: returns the template when it is ready, throws with the build's error when it failed or was cancelled, also when an older build's image still works. onLog gets the build's output as it comes. Default 30 minutes. */
  async waitForTemplate(idOrName: string, timeoutMs = 30 * 60_000, onLog?: (text: string) => void): Promise<TemplateInfo> {
    const deadline = Date.now() + timeoutMs;
    let delay = 2000;
    let log = "";
    for (;;) {
      const t = await this.template(idOrName);
      log = await this.followBuildLog(t, log, onLog);
      if (newestBuildReady(t)) return t;
      if (Date.now() > deadline) throw new SandboxesError(408, "build_timeout", `Template ${t.name} is still building`);
      await sleep(delay);
      delay = Math.min(delay * 1.5, 5_000);
    }
  }

  /** The newest preview of a command that waits for approval. Throws a 404 (`no_preview`) when it has none. */
  async executionPreview(executionId: string): Promise<ExecutionPreview> {
    return (await this.request<{ preview: ExecutionPreview }>("GET", `/executions/${enc(executionId)}/preview`)).preview;
  }

  /**
   * Tries a command that waits for approval on a copy of its sandbox and says what it changed there. The sandbox
   * isn't touched and the command keeps waiting. Waits for the result up to `waitMs` (default 3 minutes, 0 to return
   * at once), then answers with it still "running". On Pro.
   */
  async previewExecution(executionId: string, opts: { waitMs?: number } = {}): Promise<ExecutionPreview> {
    const { preview } = await this.request<{ preview: ExecutionPreview }>("POST", `/executions/${enc(executionId)}/preview`);
    return this.previewDone(preview, opts.waitMs ?? 180_000);
  }

  /** @internal A held command's preview starts just after the answer, so the first reads may find none. */
  async previewStarted(executionId: string): Promise<ExecutionPreview | null> {
    for (let tries = 0; tries < 10; tries++) {
      if (tries) await sleep(500);
      try {
        return await this.executionPreview(executionId);
      } catch (e) {
        if (!(e instanceof SandboxesError) || e.code !== "no_preview") throw e;
      }
    }
    return null;
  }

  /** @internal Reads a preview until it ends or the time is up. */
  async previewDone(p: ExecutionPreview, waitMs: number): Promise<ExecutionPreview> {
    const until = Date.now() + waitMs;
    while (p.status === "running" && Date.now() < until) {
      await sleep(Math.min(2_000, Math.max(0, until - Date.now())));
      p = await this.executionPreview(p.executionId);
    }
    return p;
  }

  /**
   * Undoes a command: puts the sandbox's files back as they were just before
   * it ran. Works for commands that were held for approval or ran with sudo,
   * which save the files first (a setting on the dashboard's Policy page);
   * others answer 409. The current files are saved as a snapshot first.
   */
  async undo(executionId: string): Promise<{ sandbox: SandboxInfo; savedSnapshot: SnapshotInfo | null }> {
    return this.request("POST", `/executions/${enc(executionId)}/undo`);
  }

  /** This month's usage and limits, or the last `days` days. */
  async usage(days?: number): Promise<Record<string, unknown>> {
    return this.request("GET", `/usage${query({ days })}`);
  }

  /**
   * What your own AI keys (Claude, OpenAI) were used for: every call Quiet Robot
   * made or passed on with one (Playground steps, flow drafting, sandboxes,
   * hosted Kip), by key, where it was used, model and day, with tokens (cache
   * reads and writes too) and the cost estimated at list price. `days`: 1 to
   * 400 (default 30); `key`: one key by its secret name.
   */
  async aiKeyUsage(opts: { days?: number; key?: string } = {}): Promise<AiKeyUsage> {
    return this.request("GET", `/usage/ai-keys${query({ days: opts.days, key: opts.key })}`);
  }

  /**
   * Asks a person at Quiet Robot for help with the account, billing or something
   * that isn't working. Opens a support request; the answer comes by email to the
   * key's owner and shows in `supportRequests()`. Don't put secrets in the message.
   */
  async contactSupport(req: ContactSupport): Promise<SupportRequest & { message: string }> {
    return this.request("POST", "/support", req);
  }

  /** The organization's support requests, newest activity first. */
  async supportRequests(): Promise<SupportRequest[]> {
    return (await this.request<{ data: SupportRequest[] }>("GET", "/support")).data;
  }

  /** One support request and its conversation, our answers included. */
  async supportRequest(id: string): Promise<SupportRequest & { messages: SupportMessage[] }> {
    return this.request("GET", `/support/${encodeURIComponent(id)}`);
  }

  /** Adds to a support request, for example details we asked for. A closed request opens again. */
  async replyToSupport(id: string, message: string): Promise<SupportMessage> {
    return this.request("POST", `/support/${encodeURIComponent(id)}/messages`, { message });
  }

  /** Everything the organization stores, item by item, with its monthly cost and this month's storage bill. */
  async storage(): Promise<Record<string, unknown>> {
    return this.request("GET", "/storage");
  }

  /** Your private networks, each with the sandboxes in it. */
  async privateNetworks(): Promise<PrivateNetworkInfo[]> {
    return (await this.request<{ networks: PrivateNetworkInfo[] }>("GET", "/private-networks")).networks;
  }

  /**
   * Your fixed outbound address: the one IPv4 address your sandboxes can leave from, for a database or an API that lets
   * in only addresses it knows. null when your organization has none. Turn it on for a sandbox with
   * egress.fixedAddress, at its start or with setEgress.
   */
  async fixedAddress(): Promise<{ fixedAddress: { ip: string; createdAt: string } | null; usedByDefault: boolean }> {
    return this.request("GET", "/fixed-address");
  }

  /**
   * Your organization's rules, read-only: the defaults new sandboxes get, the
   * approval rules that hold commands, Undo checkpoints and the outbound
   * check. Owners and admins change them on the dashboard's Policies page, so
   * an API key can't loosen them.
   */
  async policy(): Promise<OrgPolicy> {
    return this.request<OrgPolicy>("GET", "/policy");
  }

  /** Your outbound check's address, or null when there is none. Set on the dashboard's Policies page. */
  async outboundCheck(): Promise<{ url: string | null }> {
    return this.request("GET", "/outbound-check");
  }

  /** The audit log, newest first: up to 1000 events at a time, 100 when left out. Every one at once: `exportAudit()`. */
  async audit(opts: AuditFilter & { before?: number; limit?: number } = {}): Promise<AuditEvent[]> {
    return (await this.request<{ events: AuditEvent[] }>("GET", `/audit${query({ ...opts, ...times(opts) })}`)).events;
  }

  /** Every event of the audit log that matches, newest first, however many there are. `sandboxId` takes an id or a name. */
  async exportAudit(opts: AuditFilter & { sandboxId?: string } = {}): Promise<AuditEvent[]> {
    return (await this.request<{ events: AuditEvent[] }>("GET", `/audit/export${query({ ...opts, ...times(opts) })}`)).events;
  }

  /** @internal Waits while a command is held for approval (and, for a plain run, until it finishes). */
  async settle(e: Execution, opts: ApprovalOptions, until: "approved" | "finished"): Promise<Execution> {
    if (e.status === "pending_approval") {
      if (opts.waitForApproval === false) return e;
      opts.onPending?.(e);
    }
    const deadline = Date.now() + (opts.approvalTimeoutMs ?? 30 * 60_000);
    let delay = 1000;
    while (e.status === "pending_approval" || (until === "finished" && e.status === "running")) {
      if (Date.now() > deadline) throw new SandboxesError(408, "approval_timeout", `No decision on ${e.id} in time`);
      await sleep(delay);
      delay = Math.min(delay * 1.5, 5000);
      e = await this.execution(e.id);
    }
    if (e.status === "denied") throw new CommandDeniedError(e);
    return e;
  }
}

/**
 * Checks a webhook request's signature (Standard Webhooks: the webhook-id,
 * webhook-timestamp and webhook-signature headers) and returns its parsed
 * body. Throws if the signature is wrong or the timestamp is more than five
 * minutes away. Pass the raw body text, before any JSON parsing.
 */
export async function verifyWebhook(
  secret: string,
  headers: Record<string, string | string[] | undefined> | Headers,
  body: string,
  toleranceSec = 300,
): Promise<{ type: string; data: Record<string, unknown>; [k: string]: unknown }> {
  const h = (n: string) => {
    const v = headers instanceof Headers ? headers.get(n) : headers[n];
    return Array.isArray(v) ? v[0] : (v ?? undefined);
  };
  const id = h("webhook-id");
  const ts = h("webhook-timestamp");
  const sigs = h("webhook-signature");
  if (!id || !ts || !sigs) throw new SandboxesError(400, "bad_signature", "Missing webhook headers");
  if (Math.abs(Date.now() / 1000 - Number(ts)) > toleranceSec) throw new SandboxesError(400, "bad_signature", "Webhook timestamp is too far from now");
  const raw = atob(secret.replace(/^whsec_/, ""));
  const key = await crypto.subtle.importKey("raw", Uint8Array.from(raw, (c) => c.charCodeAt(0)), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${id}.${ts}.${body}`)));
  const expected = btoa(String.fromCharCode(...mac));
  const ok = sigs.split(" ").some((s) => {
    const [v, sig] = s.split(",");
    if (v !== "v1" || !sig || sig.length !== expected.length) return false;
    let diff = 0;
    for (let i = 0; i < sig.length; i++) diff |= sig.charCodeAt(i) ^ expected.charCodeAt(i);
    return diff === 0;
  });
  if (!ok) throw new SandboxesError(400, "bad_signature", "Webhook signature does not match");
  return JSON.parse(body);
}

/**
 * A command started with spawn() or terminal(): running in the background,
 * output read as it arrives.
 */
export class Process implements AsyncIterable<{ stream: "stdout" | "stderr"; data: string }> {
  private out = 0;
  private err = 0;
  /** Bytes lost because they weren't read before the sandbox's buffer filled. */
  missed = 0;
  done = false;
  exitCode: number | null = null;

  constructor(protected client: Sandboxes, public execution: Execution) {}

  get id() {
    return this.execution.id;
  }

  /** The next output, waiting up to waitMs (max 25 s) for some to arrive. */
  async read(waitMs = 25_000): Promise<OutputChunk> {
    const c = await this.client.request<OutputChunk>("GET", `/executions/${enc(this.id)}/output${query({ out: this.out, err: this.err, wait: waitMs })}`);
    this.out = c.out;
    this.err = c.err;
    this.missed += c.missed;
    if (c.done) {
      this.done = true;
      this.exitCode = c.exitCode;
    }
    return c;
  }

  async *[Symbol.asyncIterator]() {
    while (!this.done) {
      const t = Date.now();
      const c = await this.read();
      if (c.stdout) yield { stream: "stdout" as const, data: c.stdout };
      if (c.stderr) yield { stream: "stderr" as const, data: c.stderr };
      // A paused sandbox answers at once with nothing new; don't spin.
      if (!c.stdout && !c.stderr && !c.done && Date.now() - t < 1000) await sleep(1000);
    }
  }

  /** Waits for the end, passing output along as it arrives. stdout and stderr hold everything read. */
  async wait(opts: { onStdout?: (d: string) => void; onStderr?: (d: string) => void } = {}): Promise<Execution> {
    let stdout = "";
    let stderr = "";
    for await (const { stream, data } of this) {
      if (stream === "stdout") {
        stdout += data;
        opts.onStdout?.(data);
      } else {
        stderr += data;
        opts.onStderr?.(data);
      }
    }
    let e = await this.client.execution(this.id);
    // The row is finished by whoever reads the end first; give it a moment.
    for (let i = 0; i < 10 && e.status === "running"; i++) {
      await sleep(300);
      e = await this.client.execution(this.id);
    }
    this.execution = { ...e, stdout, stderr, exitCode: e.exitCode ?? this.exitCode };
    return this.execution;
  }

  /** Sends input. close ends stdin (a terminal gets ^D). */
  async sendStdin(data: string, close = false): Promise<void> {
    await this.client.request("POST", `/executions/${enc(this.id)}/stdin`, { data, close });
  }

  async closeStdin(): Promise<void> {
    await this.sendStdin("", true);
  }

  /** Stops it and what it started. */
  async kill(signal: "TERM" | "KILL" | "INT" | "HUP" | "QUIT" | "USR1" | "USR2" = "TERM"): Promise<Execution> {
    this.execution = await this.client.request<Execution>("POST", `/executions/${enc(this.id)}/kill`, { signal });
    return this.execution;
  }
}

/** An interactive shell on a pseudo-terminal. Write with sendStdin(), read with read() or for-await. */
export class Terminal extends Process {
  async resize(cols: number, rows: number): Promise<void> {
    await this.client.request("POST", `/executions/${enc(this.id)}/resize`, { cols, rows });
  }
}

const KERNEL = "~/.qr/kernel5.py";
const NO_KERNEL = "QR_NO_KERNEL";

/** A context's name, safe to put in a command. */
function contextName(name: string): string {
  if (/^[\w-]{1,64}$/.test(name)) return name;
  throw new SandboxesError(400, "invalid_request", "A context's name is 1 to 64 letters, digits, dashes or underscores");
}

export interface RunCodeOptions extends ExecOptions {
  /**
   * Run it in a kernel of its own, by a name you choose, so two notebooks in one sandbox don't share variables.
   * The first cell makes it; createCodeContext() also picks its folder.
   */
  context?: string;
}

/** A Python kernel of its own, for runCode's context option. */
export interface CodeContext {
  id: string;
  /** The folder it started in. */
  cwd: string;
}

/** The code editor's link (Sandbox.openEditor). */
export type EditorLink =
  | { status: "ready"; url: string; port: number }
  | { status: "pending_approval"; executionId: string; reason: string | null };

/** T3 Code's link (Sandbox.openT3Code): the pairing works once, within an hour. Treat the link as a secret. */
export type T3CodeLink = EditorLink;

/** A browser agent's request for a person (sandbox.askForHelp). */
export type BrowserHelp = {
  id: string;
  sandboxId: string;
  reason: "captcha" | "sign_in" | "code" | "other";
  message: string | null;
  url: string | null;
  status: "open" | "done" | "cancelled" | "expired";
  requestedBy: string;
  finishedBy: string | null;
  note: string | null;
  createdAt: string;
  finishedAt: string | null;
  expiresAt: string | null;
  created?: boolean;
};

/** What a browser agent said it was about to buy (sandbox.requestPurchase). */
export type BrowserPurchase = {
  id: string;
  sandboxId: string;
  merchant: string | null;
  host: string;
  url: string;
  items: { name: string; quantity: number; priceCents: number | null }[];
  totalCents: number;
  currency: string;
  note: string | null;
  hasScreenshot: boolean;
  /** approved: go ahead and pay. pending: a person decides. blocked, denied, cancelled, expired: don't buy. completed: the receipt is in. */
  status: "pending" | "approved" | "denied" | "expired" | "completed" | "blocked" | "cancelled";
  reason: string;
  requestedBy: string;
  decidedBy: string | null;
  decidedAt: string | null;
  decisionNote: string | null;
  receipt: { orderId: string | null; totalCents: number; currency: string; last4: string | null; confirmationUrl: string | null; note: string | null } | null;
  /** Set when the receipt was more than what was approved. */
  mismatch: string | null;
  createdAt: string;
  completedAt: string | null;
  expiresAt: string | null;
};

/** What a sandbox's browser may buy (sandbox.browserBudget). */
export type BrowserIdentity = {
  sandboxId: string;
  configured: boolean;
  presents: { mode: "light" | "chrome"; timezone: string; locale: string; screen: string; signed: boolean } | null;
  leaves: { via: "region" | "residential" | "your_proxy"; region: string | null; country: string | null };
  expected: { timezone: string; locale: string } | null;
  consistent: boolean;
  notes: string[];
};

/** Your own CAPTCHA-solving account's settings (client.captchaSolver). Changed on the dashboard; the key is never returned. */
export type CaptchaSolverInfo = {
  configured: boolean;
  provider: "capsolver" | "2captcha" | null;
  keyHint: string | null;
  enabled: boolean;
  maxPerSession: number;
  acceptedAt: string | null;
  termsVersion: string;
  terms: string[];
};

/** One CAPTCHA solve asked for with your own key (sandbox.solveCaptcha). The token comes once. */
export type CaptchaSolve = {
  id: string;
  sandboxId: string;
  kind: "recaptcha_v2" | "hcaptcha" | "turnstile";
  host: string;
  status: "pending" | "solved" | "failed" | "expired";
  reason: string | null;
  createdAt: string;
  finishedAt: string | null;
  token?: string;
};

export type BrowserBudget = {
  sandboxId: string;
  set: boolean;
  limitCents: number | null;
  autoUnderCents: number | null;
  merchants: string[];
  otherMerchants: "ask" | "block";
  spentCents: number;
  remainingCents: number | null;
};

type CellAnswer = Omit<CodeRun, "execution">;

/** The JSON line the kernel ends a cell's output with. null when there is none: it was stopped, or never started. */
function kernelLine(stdout: string): CellAnswer | { file: string } | null {
  try {
    const line = JSON.parse(stdout.trim().split("\n").pop() ?? "");
    return typeof line === "object" ? line : null;
  } catch {
    return null;
  }
}

export class Sandbox {

  constructor(private client: Sandboxes, public info: SandboxInfo) {}

  get id() {
    return this.info.id;
  }

  private path(p = "") {
    return `/sandboxes/${enc(this.id)}${p}`;
  }

  async refresh() {
    this.info = await this.client.request<SandboxInfo>("GET", this.path());
    return this.info;
  }

  /**
   * Runs a shell command and waits for it. If a policy rule holds it for
   * approval, waits until a person decides (unless waitForApproval is false).
   * Throws CommandDeniedError if they deny it. With onStdout or onStderr, or a
   * timeout over 5 minutes, output streams back while it runs.
   */
  async exec(cmd: string, opts: ExecOptions = {}): Promise<Execution> {
    if (opts.onStdout || opts.onStderr || (opts.timeoutMs ?? 0) > 300_000) {
      const p = await this.spawn(cmd, { ...opts, timeoutMs: opts.timeoutMs ?? 60_000 });
      if (p.execution.status !== "running") return p.execution;
      return p.wait(opts);
    }
    let e: Execution;
    try {
      e = await this.client.request<Execution>(
        "POST",
        this.path("/exec"),
        {
          cmd,
          cwd: homePath(opts.cwd),
          env: opts.env,
          timeoutMs: opts.timeoutMs,
          stdin: opts.stdin,
          sudo: opts.sudo,
        },
        false,
        undefined,
        idemHeader(opts.idempotencyKey),
      );
    } catch (err) {
      // A retry with the same key: the server keeps no command output, only the execution's id, so read the result from it.
      const id = err instanceof SandboxesError && err.code === "idempotency_replay_not_stored" ? /\/executions\/([\w-]+)/.exec(err.message)?.[1] : undefined;
      if (!id) throw err;
      e = await this.client.execution(id);
    }
    // "running" means the API answered before a long command finished; always wait for it.
    return this.client.settle(e, opts, "finished");
  }

  /**
   * Asks for a command without running it here: it is tried on a copy of the sandbox, the preview says what it changed
   * there, and the command waits for a person whatever your rules say. Read the outcome later with
   * `client.execution(execution.id)`. The copy has no network and none of the saved keys. On Pro.
   */
  async previewCommand(cmd: string, opts: PreviewCommandOptions = {}): Promise<{ execution: Execution; preview: ExecutionPreview | null }> {
    const execution = await this.client.request<Execution>("POST", this.path("/exec"), {
      cmd,
      cwd: homePath(opts.cwd),
      env: opts.env,
      timeoutMs: opts.timeoutMs,
      stdin: opts.stdin,
      preview: true,
    });
    const preview = await this.client.previewStarted(execution.id);
    return { execution, preview: preview && (await this.client.previewDone(preview, opts.waitMs ?? 180_000)) };
  }

  /**
   * Starts a command in the background and returns at once. Read its output
   * with for-await, read() or wait(); write to it with sendStdin() when
   * started with interactive: true.
   */
  async spawn(cmd: string, opts: SpawnOptions = {}): Promise<Process> {
    let e = await this.client.request<Execution>("POST", this.path("/exec"), {
      cmd,
      cwd: homePath(opts.cwd),
      env: opts.env,
      timeoutMs: opts.timeoutMs,
      stdin: opts.stdin,
      interactive: opts.interactive,
      sudo: opts.sudo,
      background: true,
    });
    e = await this.client.settle(e, opts, "approved");
    return new Process(this.client, e);
  }

  /** Opens an interactive shell on a pseudo-terminal. */
  async terminal(opts: TerminalOptions = {}): Promise<Terminal> {
    let e = await this.client.request<Execution>("POST", this.path("/terminal"), {
      cols: opts.cols ?? 100,
      rows: opts.rows ?? 30,
      cmd: opts.cmd,
      cwd: homePath(opts.cwd),
      env: opts.env,
      sudo: opts.sudo,
    });
    e = await this.client.settle(e, opts, "approved");
    return new Terminal(this.client, e);
  }

  /** A command started earlier with spawn() or terminal(), by its execution id. */
  async process(executionId: string): Promise<Process> {
    return new Process(this.client, await this.client.execution(executionId));
  }

  /**
   * Runs Python in a kernel that keeps its variables between calls, like a
   * notebook. The code is part of the command, so policy rules and the audit
   * log see every cell. Returns printed output, the last expression's value
   * and any matplotlib figures as PNG. A cell that runs past timeoutMs is
   * stopped and its error is a TimeoutError; variables set before it are kept.
   */
  async runCode(code: string, { context, ...opts }: RunCodeOptions = {}): Promise<CodeRun> {
    let tag = "QR_CELL";
    while (code.includes(tag)) tag += "_";
    const cell = `[ -f ${KERNEL} ] || { echo ${NO_KERNEL}; exit 0; }; python3 ${KERNEL} run${context === undefined ? "" : ` ${contextName(context)}`} <<'${tag}'\n${code}\n${tag}`;
    // One command per cell: the cell runs straight away, and the kernel file
    // is copied in only when the sandbox doesn't have it yet. A cell that
    // raises exits 1, so the audit log counts it as failed.
    // With an idempotencyKey the cell may run twice (a first run that finds no kernel, then the real one): each run
    // gets its own key, or the second would replay the first's "no kernel" answer. The kernel copy needs none.
    let e = await this.exec(cell, { timeoutMs: 300_000, ...opts });
    if (e.status === "completed" && (e.stdout ?? "").trim() === NO_KERNEL) {
      await this.copyKernel({ waitForApproval: opts.waitForApproval, approvalTimeoutMs: opts.approvalTimeoutMs, onPending: opts.onPending });
      e = await this.exec(cell, { timeoutMs: 300_000, ...opts, idempotencyKey: opts.idempotencyKey ? `${opts.idempotencyKey.slice(0, 240)}:cell-2` : undefined });
    }
    return { ...(await this.cellAnswer(e, opts.timeoutMs ?? 300_000, !!opts.idempotencyKey)), execution: e };
  }

  /** What the kernel answered in a cell's command, or an error that says why it didn't. */
  private async cellAnswer(e: Execution, timeoutMs: number, keepFile: boolean): Promise<CellAnswer> {
    const stdout = e.stdout ?? "", stderr = e.stderr ?? "";
    const line = kernelLine(stdout);
    if (line) return "file" in line ? this.longAnswer(line.file, keepFile) : line;
    const error = e.timedOut
      ? {
          name: "TimeoutError",
          value: `The cell ran past its ${timeoutMs / 1000} s limit and was stopped. Variables set before it are kept, unless the code could not be interrupted. Give a longer timeoutMs, or run long work with spawn().`,
        }
      : { name: "KernelError", value: (stderr || stdout || e.status).trim() };
    return { stdout, stderr, results: [], error: { ...error, traceback: stderr } };
  }

  /**
   * An answer over 64 KB (a chart, a long print) is in a file, removed once read. A retry with the same
   * idempotencyKey gets the same path, so that one is kept; the kernel removes it after ten minutes.
   */
  private async longAnswer(path: string, keepFile: boolean): Promise<CellAnswer> {
    const answer: CellAnswer = JSON.parse(await this.files.readText(path));
    if (!keepFile) await this.files.remove(path).catch(() => {});
    return answer;
  }

  private async copyKernel(approval: ApprovalOptions = {}): Promise<void> {
    await this.exec(`mkdir -p ~/.qr && echo '${KERNEL_B64}' | base64 -d > ${KERNEL}.tmp && mv ${KERNEL}.tmp ${KERNEL}`, approval);
  }

  private async kernel(args: string): Promise<string> {
    const cmd = `[ -f ${KERNEL} ] || { echo ${NO_KERNEL}; exit 0; }; python3 ${KERNEL} ${args}`;
    let e = await this.exec(cmd);
    if ((e.stdout ?? "").trim() === NO_KERNEL) {
      await this.copyKernel();
      e = await this.exec(cmd);
    }
    if (e.exitCode) {
      const why = (e.stderr || e.stdout || e.status).trim();
      const missing = why.includes("There is no context");
      throw new SandboxesError(missing ? 404 : 400, missing ? "context_not_found" : "invalid_request", why);
    }
    return e.stdout ?? "";
  }

  /**
   * A Python kernel of its own for runCode's context option, starting in the folder cwd (default: the home folder).
   * Without a name, its id is made up. Each one takes memory until removed.
   */
  async createCodeContext(opts: { name?: string; cwd?: string } = {}): Promise<CodeContext> {
    const name = opts.name === undefined ? `ctx_${globalThis.crypto.randomUUID().replaceAll("-", "").slice(0, 16)}` : contextName(opts.name);
    return JSON.parse(await this.kernel(`create ${name}${opts.cwd ? ` '${opts.cwd.replaceAll("'", `'\\''`)}'` : ""}`));
  }

  /** The contexts made so far, oldest first. The sandbox's own kernel isn't one of them. */
  async codeContexts(): Promise<CodeContext[]> {
    return JSON.parse(await this.kernel("list"));
  }

  /** Ends a context's kernel and what its cells started. */
  async removeCodeContext(context: string): Promise<void> {
    await this.kernel(`remove ${contextName(context)}`);
  }

  /** Starts a fresh kernel for runCode(), or for one context: variables are cleared, and a cell still running is ended. */
  async restartCode(context?: string): Promise<void> {
    if (context === undefined) await this.exec(`[ ! -f ${KERNEL} ] || python3 ${KERNEL} restart`);
    else await this.kernel(`restart ${contextName(context)}`);
  }

  readonly files = {
    read: (path: string) => this.client.request<Uint8Array>("GET", this.path(`/files${query({ path })}`), undefined, true),
    readText: async (path: string) => new TextDecoder().decode(await this.files.read(path)),
    /**
     * Writes a file. One over 8 MiB is sent in parts of that size, one after the other, so no part waits
     * at the proxy in front of the API; a sandbox whose image is from before parts gets it whole.
     */
    write: async (path: string, data: string | Uint8Array | ArrayBuffer): Promise<{ path: string; bytes: number }> => {
      const whole = () => this.client.request<{ path: string; bytes: number }>("PUT", this.path(`/files${query({ path })}`), data);
      // A character is three bytes at most, so a short string is never encoded just to be measured.
      if (typeof data === "string" ? data.length * 3 <= FILE_PART_BYTES : data.byteLength <= FILE_PART_BYTES) return whole();
      const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data instanceof Uint8Array ? data : new Uint8Array(data);
      if (bytes.byteLength <= FILE_PART_BYTES) return whole();
      let at: { path: string } = { path };
      try {
        // Each part ends the file where it ends, so they go in order and the last one leaves the file whole.
        for (let start = 0; start < bytes.byteLength; start += FILE_PART_BYTES)
          at = await this.client.request<{ path: string }>("PUT", this.path(`/files${query({ path, offset: start })}`), bytes.subarray(start, start + FILE_PART_BYTES));
      } catch (e) {
        if (e instanceof SandboxesError && e.code === "offset_unsupported") return whole();
        throw e;
      }
      return { path: at.path, bytes: bytes.byteLength };
    },
    remove: (path: string) => this.client.request<{ path: string }>("DELETE", this.path(`/files${query({ path })}`)),
    list: (path?: string) =>
      this.client.request<{ path: string; entries: { name: string; path: string; type: string; size: number; modified: string }[] }>(
        "GET",
        this.path(`/files/list${query({ path })}`),
      ),
    /**
     * A signed link that downloads one file with no API key. access "write" makes one that uploads it: PUT the bytes
     * to its url, or POST a form with a file field (a path ending in "/" keeps the form's file name). It works for an
     * hour unless you say otherwise, 7 days at most. Anyone who has the link can use it. Needs a card on file.
     */
    link: (path: string, opts?: FileLinkOptions): Promise<FileLink> => {
      const o = opts as { access?: FileAccess; expiresIn?: string | number; expiresAt?: string | Date } | undefined;
      return this.client.request<FileLink>("POST", this.path("/files/links"), { path, access: o?.access, expiresIn: o?.expiresIn, expiresAt: isoTime(o?.expiresAt) });
    },
  };

  /**
   * Preview URLs for web servers in the sandbox: https://<port>-<id>.quietrobot.dev.
   * Each port gets a readable address, https://<name>.quietrobot.dev. Private ports open with
   * their short share link (https://s.quietrobot.dev/...) or the token; public ones are open to anyone.
   * A port or a link can expire; nothing does unless you say so.
   */
  readonly ports = {
    list: async (): Promise<PortInfo[]> => {
      const r = await this.client.request<{ domain?: string; ports: PortInfo[] }>("GET", this.path("/ports"));
      if (r.domain) this.client.previewDomain = r.domain;
      return r.ports;
    },
    /** Replaces the exposed ports. rotate: true revokes every private link shared before. */
    set: async (ports: PortSpec[], opts: { rotate?: boolean } = {}): Promise<PortInfo[]> => {
      const r = await this.client.request<{ domain?: string; ports: PortInfo[] }>("PUT", this.path("/ports"), {
        ports: ports.map((p) => ({ port: p.port, access: p.access ?? "private", name: p.name, expiresIn: p.expiresIn, expiresAt: isoTime(p.expiresAt) })),
        rotate: opts.rotate,
      });
      if (r.domain) this.client.previewDomain = r.domain;
      return r.ports;
    },
    /**
     * Exposes one port (keeping the others and their expiry) and returns its URL.
     * opts: name ("meeting-meter") picks the words of its address; expiresIn or expiresAt, when it stops answering.
     */
    expose: async (port: number, access: "private" | "public" = "private", opts?: Expiry | ExposeOptions): Promise<PortInfo> => {
      const cur = (await this.ports.list()).filter((p) => p.port !== port).map((p) => ({ port: p.port, access: p.access }));
      const next = await this.ports.set([...cur, { port, access, ...(opts as ExposeOptions | undefined) }]);
      return next.find((p) => p.port === port)!;
    },
    /** Stops exposing one port. */
    close: async (port: number): Promise<PortInfo[]> => {
      const cur = (await this.ports.list()).filter((p) => p.port !== port).map((p) => ({ port: p.port, access: p.access }));
      return this.ports.set(cur);
    },
    /** A private port's short links: its standing one (its shareUrl) and any made with link(). */
    links: async (port: number): Promise<PortLinkInfo[]> =>
      (await this.client.request<{ port: number; links: PortLinkInfo[] }>("GET", this.path(`/ports/${port}/links`))).links,
    /** Revokes one short link at once, also for browsers it already signed in. */
    revokeLink: (port: number, code: string): Promise<{ revoked: string }> =>
      this.client.request<{ revoked: string }>("DELETE", this.path(`/ports/${port}/links/${enc(code)}`)),
    /** A private short link to one port that stops working at its own time (never later than the port's). revokeLink or rotate revokes it. */
    link: (port: number, expiry?: Expiry): Promise<PortLink> => {
      const e = expiry as { expiresIn?: string | number; expiresAt?: string | Date } | undefined;
      return this.client.request<PortLink>("POST", this.path(`/ports/${port}/links`), { expiresIn: e?.expiresIn, expiresAt: isoTime(e?.expiresAt) });
    },
  };

  /**
   * Tokens that let a web page use this one sandbox, without your API key. Give
   * one to @quietrobot/sandboxes/browser in the page. "terminal" is full use of the
   * sandbox, so give each of your users a sandbox of their own.
   */
  readonly tokens = {
    /** The answer's `token` is shown this once. */
    create: (opts: CreateTokenOptions): Promise<SandboxTokenInfo & { token: string }> =>
      this.client.request<SandboxTokenInfo & { token: string }>("POST", this.path("/tokens"), { ...opts, expiresAt: isoTime(opts.expiresAt) }),
    list: async (): Promise<SandboxTokenInfo[]> => (await this.client.request<{ tokens: SandboxTokenInfo[] }>("GET", this.path("/tokens"))).tokens,
    /** Moves a working token's end, 15 minutes from now unless you say. The page keeps the token it has. */
    extend: (tokenId: string, expiry?: { expiresIn?: string | number; expiresAt?: string | Date }): Promise<SandboxTokenInfo> =>
      this.client.request<SandboxTokenInfo>("PATCH", this.path(`/tokens/${enc(tokenId)}`), { expiresIn: expiry?.expiresIn, expiresAt: isoTime(expiry?.expiresAt) }),
    /** Ends it at once and closes the terminals it opened. */
    revoke: (tokenId: string): Promise<SandboxTokenInfo> => this.client.request<SandboxTokenInfo>("DELETE", this.path(`/tokens/${enc(tokenId)}`)),
  };

  /**
   * SSH into this sandbox: a terminal, scp, sftp, rsync, port forwarding and editors that connect over SSH. What runs is
   * held to the same approval rules and limits as exec, and shows in the audit log.
   */
  readonly ssh = {
    /** `command` in the answer is what to run. Needs a card on file. */
    create: (opts: CreateSshOptions = {}): Promise<CreatedSshAccess> =>
      this.client.request<CreatedSshAccess>("POST", this.path("/ssh"), { ...opts, expiresAt: isoTime(opts.expiresAt) }),
    list: async (): Promise<SshAccess[]> => (await this.client.request<{ access: SshAccess[] }>("GET", this.path("/ssh"))).access,
    /** Ends it at once: its connections are cut and what they started stops. */
    revoke: (accessId: string): Promise<SshAccess> => this.client.request<SshAccess>("DELETE", this.path(`/ssh/${enc(accessId)}`)),
  };

  /** The preview host for a port (no scheme), whether or not it is exposed yet. */
  host(port: number): string {
    return `${port}-${this.id.replace(/_/g, "-")}.${this.client.previewDomain}`;
  }

  /**
   * Freezes the sandbox. Memory, files and running processes are kept, and
   * paused time isn't billed. Fails with 409 paused_storage_full when the
   * organization's paused sandboxes already hold the disk its plan allows.
   */
  async pause() {
    this.info = await this.client.request<SandboxInfo>("POST", this.path("/pause"));
    return this.info;
  }

  /**
   * Makes a running ephemeral sandbox persistent, in place: same id, same VM, no restart. Its home folder is saved
   * first. Pass a name to give it one (a persistent sandbox's name also works as its id).
   * Fails with 409 not_running, name_taken or already_persistent, or 403 plan_limit.
   */
  async persist(opts: { name?: string } = {}) {
    this.info = await this.client.request<SandboxInfo>("POST", this.path("/persist"), opts.name ? { name: opts.name } : {});
    return this.info;
  }

  /**
   * Sets how long a pause keeps this persistent sandbox's whole machine: 3600 (an hour) to 31536000 (a year) seconds, 0
   * until you delete it, or null for your plan's default. Works in any state and counts from the pause. A longer time than
   * the default counts the disk space it uses and its memory toward your paused storage.
   * Fails with 403 plan_limit, or 409 not_persistent, paused_storage_full or machine_time_set (resume it, then pause again).
   */
  async keepMachine(keepMachineSec: number | null): Promise<SandboxInfo> {
    this.info = await this.client.request<SandboxInfo>("PUT", this.path("/keep-machine"), { keepMachineSec });
    return this.info;
  }

  /**
   * Makes a running persistent sandbox ephemeral, in place. Its stored copy is deleted and a stop deletes its files,
   * so confirm: true is required. Fails with 400 confirm_required, or 409 not_running or volume_in_use.
   */
  async release(opts: { confirm: boolean }) {
    this.info = await this.client.request<SandboxInfo>("POST", this.path("/release"), { confirm: opts.confirm });
    return this.info;
  }

  /** Resumes a paused sandbox with the session time it had left. */
  async resume() {
    this.info = await this.client.request<SandboxInfo>("POST", this.path("/resume"));
    return this.info;
  }

  /**
   * Opens the code editor in this sandbox: files, an editor, terminals, Run and
   * a preview of the app, in a browser tab. Answers { status: "ready", url }:
   * a private link that signs a browser in (it opens a terminal, so give it only
   * to people who may use the sandbox). When the organization holds commands for
   * approval, an API key gets { status: "pending_approval", executionId } first;
   * once a person approves it, call again with that executionId.
   */
  /**
   * Types a Privacy card (by its token, with a saved key that has spending rules) into the checkout page
   * open in this sandbox's browser. Your code never receives the number: only which fields were filled and
   * the card's last four. The key's rules decide first (a held fill throws 409 approval_required).
   */
  async fillCard(secret: string, card: string, opts: { sites?: string[]; submit?: boolean } = {}): Promise<{ filled: string[]; host: string | null; last4: string; submitted: boolean }> {
    return this.client.request("POST", this.path("/browser-fill-card"), { secret, card, ...opts });
  }

  /**
   * The Agent Browser's open page as text, for an agent to read: one numbered
   * line for each thing it can act on (`[12] button "Save"`), headings, text, and
   * a `*` on what is new since the last look. Password, card and code fields show
   * only dots, never their value. maxChars sets the size (default 3000; a long
   * page keeps its top 80% and last 20%, or what is on the screen once scrolled).
   * screenshot: true adds a JPEG (base64) of what is on the screen, with those
   * fields blacked out; null, with screenshotError, when none could be taken.
   */
  async browserLook(opts: { maxChars?: number; all?: boolean; screenshot?: boolean } = {}): Promise<{ snapshot: string; screenshot?: { data: string; mimeType: "image/jpeg"; width: number; height: number } | null; screenshotError?: string }> {
    return this.client.request("POST", this.path("/browser-look"), opts);
  }

  /**
   * One action on the Agent Browser's open page: go, back, click, type, press,
   * select, scroll, wait and the ones below. Targets are the numbers from browserLook.
   * dialog answers an alert, confirm or prompt box, which stops the page until then. Answers a
   * one-line result and the new snapshot. Typing into a password, card or code
   * field is refused (refused: true): use fillLogin and fillCard, which never show
   * the value. This is the safe way to drive the browser: raw DevTools access
   * (connecting Playwright or Puppeteer to the browser's DevTools port) can
   * reveal passwords, secrets and card details on the page.
   */
  async browserAct(
    action: { action: "go"; url: string } | { action: "back" } | { action: "click"; id: number } | { action: "type"; id: number; text: string } | { action: "press"; key: string } | { action: "select"; id: number; option: string } | { action: "scroll"; direction: "up" | "down" } | { action: "wait"; ms: number } | { action: "upload"; id: number; path: string } | { action: "save" } | { action: "hover" | "double_click" | "right_click"; id: number } | { action: "drag"; id: number; to: number } | { action: "dialog"; accept: boolean; text?: string },
  ): Promise<{ result: string; refused: boolean; snapshot: string }> {
    return this.client.request("POST", this.path("/browser-act"), action);
  }

  /**
   * Types a saved login's username, password and current two-step code into
   * this sandbox's Quiet Robot Agent Browser, on an https page of the login's
   * sites only (409 wrong_site otherwise). Your code never receives the values.
   * submit (default true) presses Enter after the last field.
   */
  async fillLogin(login: string, opts: { submit?: boolean } = {}): Promise<{ login: string; filled: string[]; host: string | null; submitted: boolean }> {
    return this.client.request("POST", this.path("/browser-fill"), { login, ...opts });
  }

  /**
   * Asks a person for help with this sandbox's browser: a CAPTCHA, a sign-in
   * step or anything only a person should do. The people who get approval
   * emails are told; one takes control in the live view, hands back and
   * presses Done. Waits for that (up to waitMs, default 30 minutes) and
   * returns the request: status "done" means carry on; "cancelled" or
   * "expired" means nobody helped. waitMs: 0 returns at once.
   */
  async askForHelp(opts: { reason?: "captcha" | "sign_in" | "code" | "other"; message?: string; url?: string; waitMs?: number } = {}): Promise<BrowserHelp> {
    const { waitMs = 30 * 60_000, ...body } = opts;
    let h = await this.client.request<BrowserHelp>("POST", this.path("/browser-help"), body);
    const until = Date.now() + waitMs;
    while (h.status === "open" && Date.now() < until) {
      const wait = Math.max(1, Math.min(55, Math.ceil((until - Date.now()) / 1000)));
      h = await this.client.request<BrowserHelp>("GET", this.path(`/browser-help/${enc(h.id)}${query({ wait })}`));
    }
    return h;
  }

  /** A help request by id; waitS (up to 55) holds while it's open. */
  async help(id: string, waitS = 0): Promise<BrowserHelp> {
    return this.client.request<BrowserHelp>("GET", this.path(`/browser-help/${enc(id)}${query({ wait: waitS || undefined })}`));
  }

  /** Finishes a help request: the agent got past the page itself (cancel: true), or a person did it. */
  async finishHelp(id: string, opts: { cancel?: boolean; note?: string } = {}): Promise<BrowserHelp> {
    return this.client.request<BrowserHelp>("POST", this.path(`/browser-help/${enc(id)}/done`), opts);
  }

  /**
   * Before the browser agent presses Pay, say what it is buying. The sandbox's
   * budget answers: status "approved" (check out), "pending" (a person decides
   * on the Approvals page, who sees the cart and the screenshot) or "blocked".
   * Waits for a person (up to waitMs, default 30 minutes; 0 returns at once) and
   * returns the purchase: only status "approved" means pay. Never include a card
   * number. After checkout, call purchaseReceipt.
   */
  async requestPurchase(opts: {
    url: string;
    items: { name: string; quantity?: number; priceCents?: number }[];
    totalCents: number;
    currency?: string;
    merchant?: string;
    note?: string;
    /** A base64 PNG, JPEG or WebP of the checkout page (up to about 500 KB). */
    screenshot?: string;
    waitMs?: number;
  }): Promise<BrowserPurchase> {
    const { waitMs = 30 * 60_000, ...body } = opts;
    let p = await this.client.request<BrowserPurchase>("POST", this.path("/browser-purchase"), body);
    const until = Date.now() + waitMs;
    while (p.status === "pending" && Date.now() < until) {
      const wait = Math.max(1, Math.min(55, Math.ceil((until - Date.now()) / 1000)));
      p = await this.client.request<BrowserPurchase>("GET", this.path(`/browser-purchase/${enc(p.id)}${query({ wait })}`));
    }
    return p;
  }

  /** A purchase by id; waitS (up to 55) holds while a person decides. */
  async purchase(id: string, waitS = 0): Promise<BrowserPurchase> {
    return this.client.request<BrowserPurchase>("GET", this.path(`/browser-purchase/${enc(id)}${query({ wait: waitS || undefined })}`));
  }

  /** After checkout: the order number, what was charged and the card's last four digits. A total over what was approved is flagged. */
  async purchaseReceipt(id: string, receipt: { totalCents: number; currency?: string; orderId?: string; last4?: string; confirmationUrl?: string; note?: string }): Promise<BrowserPurchase> {
    return this.client.request<BrowserPurchase>("POST", this.path(`/browser-purchase/${enc(id)}/receipt`), receipt);
  }

  /** The agent decided not to buy: cancels a pending or approved purchase. */
  async cancelPurchase(id: string): Promise<BrowserPurchase> {
    return this.client.request<BrowserPurchase>("POST", this.path(`/browser-purchase/${enc(id)}/cancel`), {});
  }

  /** This sandbox's purchases, newest first. */
  async purchases(status?: BrowserPurchase["status"]): Promise<BrowserPurchase[]> {
    return (await this.client.request<{ data: BrowserPurchase[] }>("GET", this.path(`/browser-purchase${query({ status })}`))).data;
  }

  /**
   * Asks your own CAPTCHA-solving account to solve one CAPTCHA the browser can't pass, and waits for the answer.
   * Off unless an owner or admin turned it on; refused on sign-in and payment pages and for a signed browser, and each
   * sandbox has a limit. The token is given once: put it in the page's response field. If it is off or refused, ask a
   * person with askForHelp instead.
   */
  async solveCaptcha(input: { kind: "recaptcha_v2" | "hcaptcha" | "turnstile"; siteKey: string; url: string }, opts: { waitMs?: number } = {}): Promise<CaptchaSolve> {
    let s = await this.client.request<CaptchaSolve>("POST", this.path("/browser-captcha"), input);
    const until = Date.now() + (opts.waitMs ?? 3 * 60_000);
    while (s.status === "pending" && Date.now() < until) {
      const wait = Math.max(1, Math.min(55, Math.ceil((until - Date.now()) / 1000)));
      s = await this.client.request<CaptchaSolve>("GET", this.path(`/browser-captcha/${enc(s.id)}${query({ wait })}`));
    }
    return s;
  }

  /** What the browser presents (time zone, language, screen) against where its traffic leaves, and what disagrees. */
  async browserIdentity(): Promise<BrowserIdentity> {
    return this.client.request<BrowserIdentity>("GET", this.path("/browser-identity"));
  }

  /** What this sandbox's browser may buy and has spent. */
  async browserBudget(): Promise<BrowserBudget> {
    return this.client.request<BrowserBudget>("GET", this.path("/browser-budget"));
  }

  /**
   * Sets the budget: a limit for the whole session, an amount that needs no approval,
   * and the sites it may buy from (otherMerchants: "ask" or "block" for any other).
   * With no budget every purchase asks a person. A key can only tighten a budget.
   */
  async setBrowserBudget(budget: { limitCents?: number | null; autoUnderCents?: number | null; merchants?: string[]; otherMerchants?: "ask" | "block" }): Promise<BrowserBudget> {
    return this.client.request<BrowserBudget>("PUT", this.path("/browser-budget"), budget);
  }

  async openEditor(opts: { executionId?: string } = {}): Promise<EditorLink> {
    return this.client.request<EditorLink>("POST", this.path("/editor"), opts);
  }

  /**
   * Opens T3 Code in a t3-code or coding-agent sandbox: Claude Code and Codex in a browser tab.
   * Answers { status: "ready", url }: a private link that signs a browser in and pairs
   * it with T3 Code. The pairing works once, within an hour; call again for another.
   * The sandbox gets time to work: its time limit goes as far as the plan allows, and it pauses after 15 minutes
   * with no agent working and nobody there. Call setTimeout afterwards to limit it yourself. T3 Code
   * includes a terminal, so treat the link as a secret and give it only to people who may use the sandbox. Approvals work as for
   * openEditor: { status: "pending_approval", executionId } first, then call again with it.
   */
  async openT3Code(opts: { executionId?: string } = {}): Promise<T3CodeLink> {
    return this.client.request<T3CodeLink>("POST", this.path("/t3-code"), opts);
  }

  /**
   * Opens the page with every agent's screen, in a t3-code sandbox. Answers { status: "ready", url }: a
   * private link that signs a browser in. From the page a person can watch the agents' browsers and take one over, so
   * give the link only to people who may use the sandbox. Approvals work as for openEditor.
   */
  async openScreens(opts: { executionId?: string } = {}): Promise<EditorLink> {
    return this.client.request<EditorLink>("POST", this.path("/screens"), opts);
  }

  /**
   * Saves a copy of the sandbox's files (its home folder, including packages
   * installed there). The sandbox keeps running. Start new sandboxes from it
   * with create({ snapshotId }).
   *
   * memory: true saves the running sandbox whole, its memory and programs too.
   * Start copies of it with qr.startSnapshot(id), within 7 days and also after
   * this sandbox is gone. Not yet for sandboxes with secrets, channels,
   * wallets or volumes.
   *
   * disk: true saves the whole disk instead: system packages, /opt and every
   * folder, without memory. Start new sandboxes from it, at any size, with
   * create({ snapshotId }). It is kept until you delete it, at most 20 per
   * organization, on the one machine that saved it, so it isn't a backup. Files
   * holding keys are copied too. A sandbox with volumes answers 409 disk_snapshot_unavailable,
   * and every sandbox 400 disk_snapshots_unavailable until disk snapshots are on
   * for your organization.
   * Give memory or disk, not both.
   */
  async snapshot(name?: string, opts: { memory?: boolean; disk?: boolean } = {}): Promise<SnapshotInfo> {
    return this.client.request<SnapshotInfo>("POST", this.path("/snapshots"), { name, ...opts });
  }

  /**
   * Copies this sandbox's files as they are now (or uses snapshotId) and starts up to 10 copies of it.
   * snapshot is the one you named with snapshotId, and null without it: there is nothing to delete.
   * cpuClass, cpus and memoryMb give the copies a different size: this is how a
   * sandbox is resized (fork, then destroy the original). egress replaces the
   * network rules, for example wider than a locked original allows.
   * One started from a disk snapshot is refused (409): save its disk with
   * snapshot(name, { disk: true }) and create from that.
   */
  async fork(
    opts: {
      count?: number;
      snapshotId?: string;
      name?: string;
      env?: Record<string, string>;
      timeoutSec?: number;
      cpuClass?: CreateOptions["cpuClass"];
      cpus?: CreateOptions["cpus"];
      memoryMb?: number;
      diskGb?: CreateOptions["diskGb"];
      egress?: CreateOptions["egress"];
      /** A key you make up so a retry after a timeout gets the first answer back, not more copies. */
      idempotencyKey?: string;
    } = {},
  ): Promise<{ snapshot: SnapshotInfo | null; sandboxes: Sandbox[]; errors: unknown[] }> {
    const { idempotencyKey, ...forkBody } = opts;
    const r = await this.client.request<{ snapshot: SnapshotInfo | null; sandboxes: SandboxInfo[]; errors: unknown[] }>("POST", this.path("/fork"), forkBody, false, undefined, idemHeader(idempotencyKey));
    return { snapshot: r.snapshot, sandboxes: r.sandboxes.map((s) => new Sandbox(this.client, s)), errors: r.errors ?? [] };
  }

  /**
   * Starts up to 10 running copies of this sandbox with everything in it at
   * this instant: memory, running programs, env and files. Each copy has the
   * source's size, template, network rules and metadata, its own id and no
   * ports. The source keeps running; it is held paused only while it is
   * copied (freezeMs). Copies are named <name>-1, <name>-2, ...
   */
  async clone(opts: { count?: number; name?: string; timeoutSec?: number } = {}): Promise<{ sandboxes: Sandbox[]; errors: { code: string; message: string }[]; freezeMs?: number; totalMs?: number }> {
    const r = await this.client.request<{ sandboxes: SandboxInfo[]; errors?: { code: string; message: string }[]; freezeMs?: number; totalMs?: number }>("POST", this.path("/clone"), opts);
    return { ...r, sandboxes: r.sandboxes.map((s) => new Sandbox(this.client, s)), errors: r.errors ?? [] };
  }

  /**
   * Gives this sandbox a new size. A running or paused sandbox can't change size in
   * place, so this copies it (fork with the new size), destroys the original and
   * returns the copy: a new id, the same files, name and rules, and the shared ports with
   * their addresses, short links and domains. Processes and memory aren't carried over, so
   * start a port's server again; `qr_token` links end with the original.
   * A paused original gives a paused copy. A command still running
   * refuses it (409 busy) unless stopRunning, which stops a streamed one first.
   * One started from a disk snapshot is refused (409): save its disk with
   * snapshot(name, { disk: true }) and create one from that at the size you want.
   */
  async resize(size: { cpuClass?: CreateOptions["cpuClass"]; cpus?: CreateOptions["cpus"]; memoryMb?: number; diskGb?: CreateOptions["diskGb"]; stopRunning?: boolean }): Promise<Sandbox> {
    if (!size.cpuClass && !size.cpus && !size.memoryMb && !size.diskGb) throw new Error("resize: give cpuClass, cpus, memoryMb or diskGb");
    // The server resizes in one call and keeps the time left and durability.
    // Older servers answer 404: copy it from here as before.
    try {
      const r = await this.client.request<{ previousId: string; sandbox: SandboxInfo }>("POST", this.path("/resize"), size);
      return new Sandbox(this.client, r.sandbox);
    } catch (e) {
      if (!(e instanceof SandboxesError && e.status === 404 && e.code === "http_error")) throw e;
    }
    const wasPaused = (await this.refresh()).status === "paused";
    const fork = () => this.fork({ name: this.info.name ?? undefined, cpuClass: size.cpuClass, cpus: size.cpus, memoryMb: size.memoryMb, diskGb: size.diskGb });
    let copy: Sandbox | undefined;
    try {
      // A copy that fails to boot is tried once more before giving up.
      copy = (await fork().catch((e) => (e instanceof SandboxesError && e.code === "start_failed" ? fork() : Promise.reject(e)))).sandboxes[0];
    } catch (e) {
      // The failed copy is left in status error; the sandbox being resized is untouched.
      const why = e instanceof SandboxesError ? `${e.code}: ${e.message}` : e instanceof Error ? e.message : String(e);
      throw new SandboxesError(
        e instanceof SandboxesError ? e.status : 502,
        "resize_failed",
        `The resized copy couldn't be started (${why}). ${this.id} is unchanged and still ${(await this.refresh().catch(() => this.info)).status}; try the resize again.`,
      );
    }
    if (!copy) throw new SandboxesError(502, "resize_failed", `The resized copy couldn't be started. ${this.id} is unchanged; try the resize again.`);
    await this.destroy();
    if (wasPaused) await copy.pause();
    return copy;
  }

  /** Puts the files back as they were in a snapshot (the latest one by default). saveCurrent keeps a snapshot of now first. */
  async rewind(opts: { snapshotId?: string; saveCurrent?: boolean } = {}): Promise<RewindResult> {
    const r = await this.client.request<RewindResult>("POST", this.path("/rewind"), opts);
    this.info = r.sandbox;
    return r;
  }

  /**
   * Changes the network rules while the sandbox runs. Fields left out keep their value.
   * Can widen up to the sandbox's maxMode; past it (a locked sandbox), 409 egress_too_wide: fork it with the new egress.
   */
  async setEgress(egress: { mode?: EgressMode; allow?: string[]; deny?: string[]; fixedAddress?: boolean }) {
    this.info = await this.client.request<SandboxInfo>("PUT", this.path("/egress"), egress);
    return this.info;
  }

  /**
   * Changes its private network, its name there or the ports it opens; fields left out keep their value. null takes it
   * out for good. A sandbox started without a private network can't join one (409 not_supported).
   */
  async setPrivateNetwork(network: { name?: string; host?: string | null; ports?: number[] } | null): Promise<SandboxInfo> {
    this.info = network
      ? await this.client.request<SandboxInfo>("PUT", this.path("/private-network"), network)
      : await this.client.request<SandboxInfo>("DELETE", this.path("/private-network"));
    return this.info;
  }

  /**
   * Caps what this sandbox may spend, in dollars (null for none). An API key
   * may only lower the cap; raising or removing it needs a person in the dashboard.
   */
  async setSpendCap(capUsd: number | null): Promise<SandboxInfo> {
    this.info = await this.client.request<SandboxInfo>("PUT", this.path("/spend-cap"), { capUsd });
    return this.info;
  }

  /** What the agent did: counts, every approval and who decided it, hosts reached and blocked, files and the timeline. Written from the audit log, no AI model. */
  async report(): Promise<Record<string, unknown>> {
    return this.client.request("GET", this.path("/report"));
  }

  /** The same report as a PDF file. */
  async reportPdf(): Promise<Uint8Array> {
    return this.client.request<Uint8Array>("GET", this.path(`/report${query({ format: "pdf" })}`), undefined, true);
  }

  /** The sandbox's image and the exact package versions in it. */
  async image(): Promise<Record<string, unknown>> {
    return this.client.request("GET", this.path("/image"));
  }

  /** Resets the deadline to now + timeoutSec. 0 removes the time limit, on a plan that allows it. */
  async setTimeout(timeoutSec: number) {
    this.info = await this.client.request<SandboxInfo>("POST", this.path("/timeout"), { timeoutSec });
    return this.info;
  }

  /**
   * The health check, run now on a running sandbox: its clock is right, its
   * workdir can be written, and how much disk and memory is left. `ok` is
   * false only when a hard check failed. Forks and resumes already run it
   * before handing a sandbox over.
   */
  async check(): Promise<SandboxCheck> {
    return this.client.request("GET", this.path("/check"));
  }

  /** CPU, memory, disk, runtime, storage and egress, with readings over the last `hours` (default 24, up to 168, or 720 on Pro and up). */
  async metrics(hours?: number): Promise<Record<string, unknown>> {
    return this.client.request("GET", this.path(`/metrics${query({ hours })}`));
  }

  /** Saves the attached volumes now (they're also saved on pause, stop and near the deadline). */
  async syncVolumes(): Promise<VolumeInfo[]> {
    return (await this.client.request<{ volumes: VolumeInfo[] }>("POST", this.path("/volumes/sync"))).volumes;
  }

  async executions(): Promise<Execution[]> {
    return (await this.client.request<{ executions: Execution[] }>("GET", this.path("/executions"))).executions;
  }

  /** This sandbox's audit log, newest first: up to 1000 events at a time, 100 when left out. Every one at once: `qr.exportAudit({ sandboxId })`. */
  async audit(opts: AuditFilter & { before?: number; limit?: number } = {}): Promise<AuditEvent[]> {
    return (await this.client.request<{ events: AuditEvent[] }>("GET", this.path(`/audit${query({ ...opts, ...times(opts) })}`))).events;
  }

  /**
   * Stops the sandbox and ends its billing. Answers once it is stopped; its
   * microVM is removed a few seconds after. Many at once: qr.destroyMany().
   * Its volumes are saved first. When they can't be, it isn't destroyed (files_unreadable, volume_save_failed):
   * { discardVolumeChanges: true } destroys it without the unsaved changes.
   */
  async destroy(opts: DestroyOptions = {}) {
    this.info = await this.client.request<SandboxInfo>("DELETE", this.path(opts.discardVolumeChanges ? "?discardVolumeChanges=true" : ""));
    return this.info;
  }
}

/** A sandbox's health check (Sandbox.check). */
export type SandboxCheck = {
  ok: boolean;
  checks: { name: string; ok: boolean; hard: boolean; detail: string }[];
  /** How long the check took inside the sandbox, in ms. */
  ms?: number;
  /** When it ran (ISO time). */
  at: string;
  /** The sandbox's image is too old for the check: nothing was checked. */
  skipped?: boolean;
};

/** One section of the docs that matched a search. */
export interface DocsHit {
  title: string;
  product: string;
  heading: string;
  url: string;
  /** The page as Markdown: read it whole. */
  markdown: string;
  snippet: string;
}

/**
 * Searches the Quiet Robot docs; needs no API key. `product` is sandboxes, runners, playground,
 * kip, sithu or insights. The index of every page is https://www.quietrobot.ai/docs/llms.txt.
 */
export async function searchDocs(
  query: string,
  opts: { product?: string; limit?: number; site?: string; fetch?: typeof fetch } = {},
): Promise<{ query: string; count: number; results: DocsHit[]; didYouMean?: string }> {
  const u = new URL("/api/docs/search", opts.site ?? "https://www.quietrobot.ai");
  u.searchParams.set("q", query);
  if (opts.product && opts.product !== "all") u.searchParams.set("product", opts.product);
  if (opts.limit) u.searchParams.set("limit", String(opts.limit));
  const r = await (opts.fetch ?? fetch)(u, { headers: { accept: "application/json" } });
  if (!r.ok) throw new Error(`docs search answered ${r.status}`);
  return (await r.json()) as { query: string; count: number; results: DocsHit[]; didYouMean?: string };
}

export * from "./humanize.js";
