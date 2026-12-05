import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** A stand-in for the Sandboxes API: what the provider asked for, and the sandboxes it holds. */
const service = vi.hoisted(() => {
  type Box = {
    id: string;
    status: string;
    metadata: Record<string, string>;
    createdAt: string;
    ports: { port: number; access: string; url: string; token: string | null }[];
    files: Record<string, Uint8Array>;
  };
  return {
    boxes: new Map<string, Box>(),
    creates: [] as Record<string, unknown>[],
    clients: [] as { apiKey?: string; baseUrl?: string }[],
    execs: [] as { id: string; cmd: string }[],
    destroyed: [] as string[],
    statusAfter: 2,
    exposeFails: false,
    next: 0,
    reset() {
      this.boxes.clear();
      this.creates.length = 0;
      this.clients.length = 0;
      this.execs.length = 0;
      this.destroyed.length = 0;
      this.statusAfter = 2;
      this.exposeFails = false;
      this.next = 0;
    },
  };
});

vi.mock("@quietrobot/sandboxes", () => {
  class SandboxesError extends Error {
    constructor(public status: number, public code: string, message: string) {
      super(message);
    }
  }
  const missing = (id: string) => new SandboxesError(404, "not_found", `No sandbox ${id}`);
  class Sandbox {
    constructor(public client: unknown, public info: { id: string; status: string; run?: unknown }) {}
    get id() {
      return this.info.id;
    }
    private box() {
      const b = service.boxes.get(this.id);
      if (!b) throw missing(this.id);
      return b;
    }
    async exec(cmd: string) {
      service.execs.push({ id: this.id, cmd });
      if (cmd === "qr-cdp status") {
        const n = service.execs.filter((e) => e.id === this.id && e.cmd === cmd).length;
        return n >= service.statusAfter
          ? { status: "completed", exitCode: 0, stdout: "{}", stderr: "" }
          : { status: "completed", exitCode: 1, stdout: "", stderr: "Chromium isn't running. Run qr-cdp start." };
      }
      if (cmd.startsWith("tail")) return { status: "completed", exitCode: 0, stdout: "chromium: boom", stderr: "" };
      return { status: "completed", exitCode: 0, stdout: "", stderr: "" };
    }
    readonly ports = {
      list: async () => this.box().ports,
      expose: async (port: number, access: string) => {
        if (service.exposeFails) throw new SandboxesError(500, "http_error", "ports broke");
        const p = { port, access, url: `https://${port}-${this.id.replace(/_/g, "-")}.quietrobot.dev`, token: access === "private" ? `tok-${this.id}` : null };
        this.box().ports.push(p);
        return p;
      },
    };
    readonly files = {
      read: async (path: string) => {
        const f = this.box().files[path];
        if (!f) throw new SandboxesError(404, "not_found", "no file");
        return f;
      },
    };
    async destroy() {
      this.box().status = "stopped";
      service.destroyed.push(this.id);
      return this.info;
    }
  }
  class Sandboxes {
    constructor(opts: { apiKey?: string; baseUrl?: string }) {
      service.clients.push({ apiKey: opts.apiKey, baseUrl: opts.baseUrl });
    }
    async create(opts: Record<string, unknown>) {
      service.creates.push(opts);
      const id = `sbx_${++service.next}`;
      service.boxes.set(id, {
        id,
        status: "running",
        metadata: opts.metadata as Record<string, string>,
        createdAt: new Date().toISOString(),
        ports: [],
        files: {},
      });
      return new Sandbox(this, { id, status: "running", run: { id: "ex_1", status: "running" } });
    }
    async get(id: string) {
      const b = service.boxes.get(id);
      if (!b) throw missing(id);
      return new Sandbox(this, { id, status: b.status });
    }
    async list() {
      return [...service.boxes.values()].map((b) => ({ id: b.id, status: b.status, metadata: b.metadata, createdAt: b.createdAt }));
    }
  }
  return { Sandbox, Sandboxes, SandboxesError };
});

const { quietrobot, TOKEN_HEADER } = await import("../src/index.js");
type Provider = ReturnType<typeof quietrobot>;
type Request = Parameters<Provider["acquire"]>[0];

const env = { QR_API_KEY: "qr_test_key" };
const lines: string[] = [];
const request = (over: Partial<Request> = {}): Request => ({
  runId: "run-1",
  targetName: "web",
  slot: 0,
  slots: 1,
  env,
  signal: new AbortController().signal,
  log: (l: string) => lines.push(l),
  ...over,
});
const releaseContext = (over = {}) => ({ runId: "run-1", targetName: "web", env, signal: new AbortController().signal, log: () => {}, ...over });

const fetches: { url: string; headers: Record<string, string> }[] = [];
beforeEach(() => {
  service.reset();
  lines.length = 0;
  fetches.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: { headers: Record<string, string> }) => {
      fetches.push({ url, headers: init.headers });
      const host = new URL(url).host;
      return new Response(JSON.stringify({ Browser: "Chrome/159", webSocketDebuggerUrl: `wss://${host}/devtools/browser/abc-123` }), {
        headers: { "content-type": "application/json" },
      });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("quietrobot()", () => {
  it("leases Chromium in an e2e sandbox and hands back a wss endpoint with no secret in it", async () => {
    const provider = quietrobot({ egress: { mode: "allowlist", allow: ["example.com"] }, cpus: 2, metadata: { team: "qa" } });
    const lease = await provider.acquire(request({ slot: 1, slots: 2, attemptId: "att-9" }));

    expect(service.creates).toHaveLength(1);
    expect(service.creates[0]).toMatchObject({
      template: "e2e",
      cpus: 2,
      timeoutSec: 3600,
      egress: { mode: "allowlist", allow: ["example.com"] },
      run: { cmd: "qr-cdp start", background: true },
      metadata: { team: "qa", e2e_provider: "quietrobot", e2e_run: "run-1", e2e_target: "web", e2e_slot: "1", e2e_attempt: "att-9" },
    });
    expect(service.execs.filter((e) => e.cmd === "qr-cdp status")).toHaveLength(2);
    expect(service.boxes.get("sbx_1")!.ports).toEqual([expect.objectContaining({ port: 9223, access: "private" })]);
    expect(fetches[0]).toEqual({ url: "https://9223-sbx-1.quietrobot.dev/json/version", headers: { [TOKEN_HEADER]: "tok-sbx_1" } });

    expect(lease).toEqual({ id: "sbx_1", cdpEndpoint: "wss://9223-sbx-1.quietrobot.dev/devtools/browser/abc-123" });
    expect(JSON.stringify(lease)).not.toContain("tok-");
    expect(lines).toEqual(["browser sandbox sbx_1"]);
  });

  it("reads the key and base URL from the run's environment, never process.env", async () => {
    process.env.QR_API_KEY = "from_process_env";
    try {
      await expect(quietrobot().acquire(request({ env: {} }))).rejects.toThrow("QR_API_KEY is not set");
      await quietrobot().acquire(request({ env: { QR_API_KEY: " run_key ", QR_BASE_URL: "https://staging.example" } }));
      expect(service.clients.every((c) => c.apiKey === "run_key" && c.baseUrl === "https://staging.example")).toBe(true);
    } finally {
      delete process.env.QR_API_KEY;
    }
  });

  it("destroys the sandbox and says why when Chromium never starts", async () => {
    service.statusAfter = Infinity;
    const err = await quietrobot({ startTimeoutMs: 1500 }).acquire(request()).catch((e) => e);
    expect(err.message).toContain("Chromium didn't start in the sandbox");
    expect(err.message).toContain("Chromium isn't running");
    expect(err.message).toContain("chromium: boom");
    expect(service.destroyed).toEqual(["sbx_1"]);
  });

  it("destroys the sandbox when the preview link can't be opened", async () => {
    service.exposeFails = true;
    await expect(quietrobot().acquire(request())).rejects.toThrow("ports broke");
    expect(service.destroyed).toEqual(["sbx_1"]);
  });

  it("puts the preview token on the CDP handshake, looked up through the API in a worker", async () => {
    const runner = quietrobot();
    const lease = await runner.acquire(request());
    expect(await runner.cdpHeaders!(lease, request())).toEqual({ [TOKEN_HEADER]: "tok-sbx_1" });

    // A worker process gets the lease as JSON and a provider of its own.
    const worker = quietrobot();
    const clientsBefore = service.clients.length;
    expect(await worker.cdpHeaders!(JSON.parse(JSON.stringify(lease)), request())).toEqual({ [TOKEN_HEADER]: "tok-sbx_1" });
    expect(service.clients.length).toBeGreaterThan(clientsBefore);
  });

  it("releases by destroying the sandbox, and a sandbox already gone is fine", async () => {
    const provider = quietrobot();
    const lease = await provider.acquire(request());
    await provider.release(lease, releaseContext());
    expect(service.destroyed).toEqual(["sbx_1"]);
    await provider.release(lease, releaseContext());
    await provider.release({ id: "sbx_404", cdpEndpoint: "wss://x" }, releaseContext());
    expect(service.destroyed).toEqual(["sbx_1"]);
  });

  it("sweeps this run's sandboxes and old ones it started, and nothing else", async () => {
    const provider = quietrobot();
    const tag = (id: string, metadata: Record<string, string>, ageMs = 0, status = "running") =>
      service.boxes.set(id, { id, status, metadata, createdAt: new Date(Date.now() - ageMs).toISOString(), ports: [], files: {} });
    const ours = { e2e_provider: "quietrobot", e2e_target: "web" };
    tag("sbx_same_run", { ...ours, e2e_run: "run-1" });
    tag("sbx_other_target", { ...ours, e2e_run: "run-1", e2e_target: "mobile" });
    tag("sbx_other_run_new", { ...ours, e2e_run: "run-2" });
    tag("sbx_other_run_old", { ...ours, e2e_run: "run-0" }, 3 * 60 * 60_000);
    tag("sbx_old_not_ours", { e2e_run: "run-0" }, 3 * 60 * 60_000);
    tag("sbx_same_run_gone", { ...ours, e2e_run: "run-1" }, 0, "stopped");
    expect([...(await provider.sweep!(releaseContext()))].sort()).toEqual(["sbx_other_run_old", "sbx_same_run"]);

    service.destroyed.length = 0;
    tag("sbx_old_again", { ...ours, e2e_run: "run-0" }, 3 * 60 * 60_000);
    expect(await quietrobot({ sweepAfterMs: 0 }).sweep!(releaseContext())).toEqual([]);
  });

  it("reads downloads from the sandbox's download folder only", async () => {
    const provider = quietrobot();
    const lease = await provider.acquire(request());
    service.boxes.get("sbx_1")!.files["/tmp/e2e-downloads/report.csv"] = new TextEncoder().encode("a,b");
    const ctx = { ...releaseContext(), suggestedFilename: "report.csv" };
    expect(provider.downloads!.dir).toBe("/tmp/e2e-downloads");
    expect(new TextDecoder().decode(await provider.downloads!.read(lease, "/tmp/e2e-downloads/report.csv", ctx))).toBe("a,b");
    await expect(provider.downloads!.read(lease, "/home/sandbox/.ssh/id_rsa", ctx)).rejects.toThrow("isn't in /tmp/e2e-downloads");
  });

  it("keeps the scope and checks its options", () => {
    expect(quietrobot().scope).toBeUndefined();
    expect(quietrobot({ scope: "attempt" }).scope).toBe("attempt");
    expect(quietrobot().name).toBe("quietrobot");
    expect(() => quietrobot({ bogus: true } as never)).toThrow(/bogus/);
    expect(() => quietrobot({ template: " " })).toThrow("template must be a non-empty template name");
    expect(() => quietrobot({ startTimeoutMs: -1 })).toThrow("startTimeoutMs");
    expect(() => quietrobot({ scope: "run" as never })).toThrow("scope");
  });

  it("boots another template when asked", async () => {
    await quietrobot({ template: "my-e2e" }).acquire(request());
    expect(service.creates[0].template).toBe("my-e2e");
  });

  it("gives back a sandbox that arrives after the run was interrupted", async () => {
    const ac = new AbortController();
    const provider = quietrobot();
    const pending = provider.acquire(request({ signal: ac.signal }));
    ac.abort(new Error("interrupted"));
    await expect(pending).rejects.toThrow();
    expect(service.destroyed).toEqual(["sbx_1"]);
  });
});
