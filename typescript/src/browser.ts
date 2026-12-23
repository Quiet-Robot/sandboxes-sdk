// @quietrobot/sandboxes/browser: use one sandbox from a web page, with a
// sandbox token your server made (sandbox.tokens.create). Never put an API key
// in a page. No imports, so any bundler or a plain <script type="module"> takes it.

const BASE = "https://api.quietrobot.ai";

/** What the API refused, or "network" when it couldn't be reached. `code` "token_ended": ask your server for a new token. */
export class BrowserSandboxError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
    this.name = "BrowserSandboxError";
  }
}

export interface BrowserSandboxOptions {
  sandboxId: string;
  /** A sandbox token (qr_sbt_…) from your server. */
  token: string;
  /** Default https://api.quietrobot.ai. */
  baseUrl?: string;
}

/** Why output stopped: it finished ("done"), you closed it ("closed"), or an error, such as a token that ended. */
export type OutputEnd = { reason: "done"; exitCode: number | null } | { reason: "closed" } | { reason: "error"; error: BrowserSandboxError };

export interface OutputHandlers {
  /** What the command printed, as it arrives. */
  onData: (text: string) => void;
  /** Called once, when no more will come. */
  onEnd?: (end: OutputEnd) => void;
}

export interface OpenTerminalOptions extends OutputHandlers {
  cols?: number;
  rows?: number;
  /** A program to run instead of a login shell. */
  cmd?: string;
  cwd?: string;
  /** Your organization's rules hold the terminal: it opens once a person approves it. */
  onWaiting?: (reason: string | null) => void;
}

export interface BrowserFileEntry {
  name: string;
  path: string;
  type: string;
  size: number;
  modified: string;
}

type Execution = { id: string; status: string; approval?: { reason: string | null } | null; stderr?: string | null };
type Chunk = { stdout: string; stderr: string; out: number; err: number; done: boolean; exitCode: number | null };
type Call = <T>(method: string, path: string, body?: unknown) => Promise<T>;

/** The error an answer carries. */
async function errorOf(res: Response): Promise<BrowserSandboxError> {
  const body = (await res.json().catch(() => null)) as { error?: { code: string; message: string } } | null;
  const { code, message } = body?.error ?? { code: "http_error", message: `HTTP ${res.status}` };
  return new BrowserSandboxError(res.status, code, message);
}

function requireRunning(e: Execution): void {
  if (e.status === "denied") throw new BrowserSandboxError(403, "denied", "A person denied the terminal");
  if (e.status !== "running") throw new BrowserSandboxError(409, "not_running", e.stderr || "The terminal didn't start");
}

const enc = encodeURIComponent;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const worthRetrying = (e: BrowserSandboxError) => e.code === "network" || e.status === 429 || e.status >= 500;

/** Asks again through a short outage: up to 5 times more, a little later each time. */
async function retrying<T>(ask: () => Promise<T>): Promise<T> {
  for (let failures = 1; ; failures++) {
    try {
      return await ask();
    } catch (e) {
      if (!worthRetrying(e as BrowserSandboxError) || failures > 5) throw e;
      await sleep(1000 * failures);
    }
  }
}

/** Reads a command's output from the start until it ends. */
class Output {
  private closed = false;

  constructor(private call: Call, readonly id: string, private on: OutputHandlers) {
    void this.read();
  }

  /** Stops reading. The command keeps running. */
  stop(): void {
    this.end({ reason: "closed" });
  }

  private end(e: OutputEnd): void {
    if (this.closed) return;
    this.closed = true;
    this.on.onEnd?.(e);
  }

  private async read(): Promise<void> {
    let at = { out: 0, err: 0 };
    while (!this.closed) {
      const asked = Date.now();
      const c = await this.next(at);
      if (!c) return;
      at = { out: c.out, err: c.err };
      this.show(c);
      // A paused sandbox answers at once with nothing new.
      const printed = c.stdout + c.stderr;
      if (!printed && Date.now() - asked < 1000) await sleep(1000);
    }
  }

  /** What was printed since `at`. Null once there is no more to read. */
  private async next(at: Pick<Chunk, "out" | "err">): Promise<Chunk | null> {
    try {
      return await retrying(async () => (this.closed ? null : this.call<Chunk>("GET", `/executions/${enc(this.id)}/output?out=${at.out}&err=${at.err}&wait=20000`)));
    } catch (e) {
      this.end({ reason: "error", error: e as BrowserSandboxError });
      return null;
    }
  }

  private show(c: Chunk): void {
    if (this.closed) return;
    if (c.stdout) this.on.onData(c.stdout);
    if (c.stderr) this.on.onData(c.stderr);
    if (c.done) this.end({ reason: "done", exitCode: c.exitCode });
  }
}

/** A terminal this page opened. */
export class BrowserTerminal {
  private pending = "";
  private sending = false;
  private output: Output;

  /** Made by BrowserSandbox.openTerminal. */
  constructor(private call: Call, readonly id: string, on: OutputHandlers) {
    this.output = new Output(call, id, on);
  }

  /** Sends keys. They arrive in the order written, batched while a call is on its way. */
  write(data: string): void {
    this.pending += data;
    void this.flush();
  }

  private async flush(): Promise<void> {
    if (this.sending) return;
    this.sending = true;
    // Keys typed in the same moment go together.
    await sleep(8);
    while (this.pending) {
      const data = this.pending.slice(0, 100_000);
      this.pending = this.pending.slice(data.length);
      // Not sent again when it fails: it may have arrived, and a command would run twice. onEnd says when the terminal is gone.
      await this.call("POST", `/executions/${enc(this.id)}/stdin`, { data }).catch(() => {});
    }
    this.sending = false;
  }

  /** Tells the shell the size on screen. */
  async resize(cols: number, rows: number): Promise<void> {
    await this.call("POST", `/executions/${enc(this.id)}/resize`, { cols, rows });
  }

  /** Ends the shell and what runs in it. */
  async close(): Promise<void> {
    this.output.stop();
    await this.call("POST", `/executions/${enc(this.id)}/kill`, { signal: "HUP" });
  }
}

/** One sandbox, used from a web page. What works depends on what the token allows. */
export class BrowserSandbox {
  readonly id: string;
  private readonly base: string;
  private readonly token: string;

  constructor(o: BrowserSandboxOptions) {
    if (!o.token.startsWith("qr_sbt_")) throw new Error("BrowserSandbox takes a sandbox token (qr_sbt_…) made by your server. Never put an API key in a web page.");
    this.id = o.sandboxId;
    this.token = o.token;
    this.base = (o.baseUrl ?? BASE).replace(/\/+$/, "") + "/api/v1";
  }

  private async send(method: string, path: string, body?: BodyInit, type?: string): Promise<Response> {
    let res: Response;
    try {
      // No cookies: the token is all the API reads.
      res = await fetch(this.base + path, { method, body, credentials: "omit", headers: { Authorization: `Bearer ${this.token}`, ...(type ? { "Content-Type": type } : {}) } });
    } catch (e) {
      throw new BrowserSandboxError(0, "network", e instanceof Error ? e.message : "The API couldn't be reached");
    }
    if (!res.ok) throw await errorOf(res);
    return res;
  }

  private call: Call = async <T>(method: string, path: string, body?: unknown) =>
    (await this.send(method, path, body === undefined ? undefined : JSON.stringify(body), body === undefined ? undefined : "application/json")).json() as Promise<T>;

  private path(rest: string): string {
    return `/sandboxes/${enc(this.id)}${rest}`;
  }

  /** Waits until a person has decided on a held terminal. */
  private async decided(asked: Execution): Promise<Execution> {
    let e = asked;
    while (e.status === "pending_approval") {
      await sleep(2000);
      const { id } = e;
      e = await retrying(() => this.call<Execution>("GET", `/executions/${enc(id)}`));
    }
    return e;
  }

  /** Opens a shell (the token allows "terminal"). onData gets what it prints. */
  async openTerminal(o: OpenTerminalOptions): Promise<BrowserTerminal> {
    const asked = await this.call<Execution>("POST", this.path("/terminal"), { cols: o.cols, rows: o.rows, cmd: o.cmd, cwd: o.cwd });
    if (asked.status === "pending_approval") o.onWaiting?.(asked.approval?.reason ?? null);
    const e = await this.decided(asked);
    requireRunning(e);
    const terminal = new BrowserTerminal(this.call, e.id, o);
    // One that was held opened at the usual size, not the one asked for.
    if (asked.status === "pending_approval" && o.cols && o.rows) await terminal.resize(o.cols, o.rows).catch(() => {});
    return terminal;
  }

  /** Follows a command your server started, from its first output (the token allows "output" and names it). Answers a function that stops. */
  followOutput(executionId: string, on: OutputHandlers): () => void {
    const o = new Output(this.call, executionId, on);
    return () => o.stop();
  }

  readonly files = {
    /** "files:read". */
    list: (path?: string): Promise<{ path: string; entries: BrowserFileEntry[] }> => this.call("GET", this.path(`/files/list${path ? `?path=${enc(path)}` : ""}`)),
    /** "files:read". */
    read: async (path: string): Promise<Blob> => (await this.send("GET", this.path(`/files?path=${enc(path)}`))).blob(),
    /** "files:read". */
    readText: async (path: string): Promise<string> => (await this.send("GET", this.path(`/files?path=${enc(path)}`))).text(),
    /** "files:write". */
    write: async (path: string, data: string | Blob | ArrayBuffer): Promise<void> => {
      await this.send("PUT", this.path(`/files?path=${enc(path)}`), data, "application/octet-stream");
    },
    /** "files:write". */
    delete: async (path: string): Promise<void> => {
      await this.send("DELETE", this.path(`/files?path=${enc(path)}`));
    },
  };
}
