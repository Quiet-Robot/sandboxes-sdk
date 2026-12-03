/** Chromium in Quiet Robot Sandboxes as a `BrowserProvider` for the e2e web engine. */
import type {
  BrowserDownloadContext,
  BrowserLease,
  BrowserProvider,
  BrowserProviderScope,
  BrowserReleaseContext,
  BrowserRequest,
} from "@e2e-dev/web";
import { Sandbox, Sandboxes, SandboxesError, type CreateOptions } from "@quietrobot/sandboxes";
import { ConfigurationError, rejectUnknownKeys } from "e2e/engine";
import { TEMPLATE_NAME } from "./dockerfile.js";

/** What `quietrobot()` takes: the lease scope, the e2e-specific settings, and the sandbox create options passed on as they are. */
export interface QuietRobotBrowserOptions {
  /** `worker` (default): one sandbox per worker slot for the run. `attempt`: a fresh sandbox per test attempt. */
  readonly scope?: BrowserProviderScope | undefined;
  /** The template to boot, `"e2e"` by default: build it once with `npx @quietrobot/e2e template`. */
  readonly template?: string | undefined;
  /**
   * The sandbox's outbound rules. The browser reaches only what they allow, so
   * an allowlist must name the app under test (and every host it loads from).
   * `"open"` needs the Pay as you go plan. Left out, your organization's default.
   */
  readonly egress?: CreateOptions["egress"];
  readonly cpuClass?: CreateOptions["cpuClass"];
  readonly cpus?: CreateOptions["cpus"];
  readonly memoryMb?: number | undefined;
  readonly region?: string | undefined;
  readonly reservationId?: string | undefined;
  /** Set false to always boot a fresh VM rather than take a pre-started one. */
  readonly pool?: boolean | undefined;
  /** How long a sandbox may live, in seconds: the backstop for a run that died before it released or swept. Default 3600. */
  readonly timeoutSec?: number | undefined;
  /** Environment for Chromium and qr-cdp (QR_CDP_ARGS adds Chromium flags, QR_CDP_WINDOW sets the window size). */
  readonly env?: Record<string, string> | undefined;
  /** Extra tags on every sandbox, beside the run, target, slot and attempt tags. */
  readonly metadata?: Record<string, string> | undefined;
  /** How long a lease may take from create to a browser that answers, in milliseconds. Default 120000. */
  readonly startTimeoutMs?: number | undefined;
  /** `sweep` also destroys this provider's sandboxes from any run older than this, in milliseconds. Default 2 hours; 0 turns it off. */
  readonly sweepAfterMs?: number | undefined;
}

const OPTION_KEYS = [
  "scope",
  "template",
  "egress",
  "cpuClass",
  "cpus",
  "memoryMb",
  "region",
  "reservationId",
  "pool",
  "timeoutSec",
  "env",
  "metadata",
  "startTimeoutMs",
  "sweepAfterMs",
] as const;

const API_KEY = "QR_API_KEY";
const BASE_URL = "QR_BASE_URL";
/** The gateway qr-cdp runs in front of Chromium's DevTools port. */
export const CDP_PORT = 9223;
/** Where each browser saves downloads on its own disk, read back through the sandbox's files API. */
export const DOWNLOADS_DIR = "/tmp/e2e-downloads";
/** The header a private preview link takes its token in. */
export const TOKEN_HEADER = "X-QR-Preview-Token";
/** The tag every sandbox this provider starts carries, so a sweep never touches anything else. */
export const PROVIDER_TAG = "e2e_provider";

const DEFAULT_TIMEOUT_SEC = 3600;
const DEFAULT_START_TIMEOUT_MS = 120_000;
const DEFAULT_SWEEP_AFTER_MS = 2 * 60 * 60_000;
const POLL_INTERVAL_MS = 500;
const PROBE_TIMEOUT_MS = 10_000;
const DESTROY_TIMEOUT_MS = 30_000;
const LIVE = new Set(["starting", "running", "pausing", "paused"]);

const messageOf = (cause: unknown) => (cause instanceof Error ? cause.message : String(cause));

/** A non-empty variable from the run's environment, trimmed, or `undefined`. */
function envValue(env: Readonly<Record<string, string | undefined>>, name: string): string | undefined {
  const value = env[name]?.trim();
  return value === undefined || value === "" ? undefined : value;
}

/** A fetch that gives up with `signal`, for the SDK client one call uses. */
const fetchWith =
  (signal: AbortSignal): typeof fetch =>
  (input, init) =>
    fetch(input, { ...init, signal: init?.signal ? AbortSignal.any([init.signal, signal]) : signal });

/**
 * An SDK client for the run's key, bounded by `signal`. The key and base URL
 * come from the run's environment, never from `process.env`.
 */
function clientFor(env: Readonly<Record<string, string | undefined>>, signal: AbortSignal): Sandboxes {
  const apiKey = envValue(env, API_KEY);
  if (apiKey === undefined) throw new Error(`${API_KEY} is not set. Create a key at https://quietrobot.ai/app/dashboard/keys`);
  const baseUrl = envValue(env, BASE_URL);
  return new Sandboxes({ apiKey, ...(baseUrl === undefined ? {} : { baseUrl }), fetch: fetchWith(signal) });
}

/** Waits `ms`, or less when `signal` ends. */
const pause = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
    function done() {
      clearTimeout(t);
      signal.removeEventListener("abort", done);
      resolve();
    }
  });

/** Calls `probe` until it resolves, and resolves to its value; when `signal` ends first, fails with `what` and the last probe's error. */
async function poll<T>(what: string, signal: AbortSignal, probe: (signal: AbortSignal) => Promise<T>): Promise<T> {
  let last = "no answer";
  for (;;) {
    if (signal.aborted) throw new Error(`${what}: ${last}`, { cause: signal.reason });
    try {
      return await probe(AbortSignal.any([signal, AbortSignal.timeout(PROBE_TIMEOUT_MS)]));
    } catch (cause) {
      if (!signal.aborted) last = messageOf(cause);
    }
    await pause(POLL_INTERVAL_MS, signal);
  }
}

function positiveInt(label: string, value: unknown, fallback: number, allowZero = false): number {
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0 || (value === 0 && !allowZero)) {
    throw new ConfigurationError("INVALID_CONFIG", `quietrobot(): ${label} must be a ${allowZero ? "non-negative" : "positive"} integer`);
  }
  return value;
}

/** The tags a run's sandboxes carry. */
function leaseMetadata(request: BrowserRequest, extra: Record<string, string> | undefined): Record<string, string> {
  return {
    ...extra,
    [PROVIDER_TAG]: "quietrobot",
    e2e_run: request.runId,
    e2e_target: request.targetName,
    e2e_slot: String(request.slot),
    ...(request.attemptId === undefined ? {} : { e2e_attempt: request.attemptId }),
  };
}

/** Destroys a sandbox; one the service no longer has counts as gone. Resolves to whether it was still there. */
async function destroy(client: Sandboxes, id: string): Promise<boolean> {
  try {
    const sbx = await client.get(id);
    if (!LIVE.has(sbx.info.status)) return false;
    await sbx.destroy();
    return true;
  } catch (cause) {
    if (cause instanceof SandboxesError && cause.status === 404) return false;
    throw cause;
  }
}

/**
 * Quiet Robot Sandboxes browsers for `web({ browser: quietrobot() })`: one
 * sandbox with headless Chromium per worker slot, or per attempt with
 * `scope: 'attempt'`, created when the engine asks and destroyed when it
 * gives the lease back. The browser is reached through the sandbox's private
 * preview link for port 9223, so the lease carries a `wss://` endpoint and no
 * secret: the link's token goes on the CDP handshake through `cdpHeaders`.
 * Every sandbox is tagged with the run, target, slot and attempt.
 * `QR_API_KEY` (and optionally `QR_BASE_URL`) come from the run's environment.
 */
export function quietrobot(options: QuietRobotBrowserOptions = {}): BrowserProvider {
  rejectUnknownKeys("quietrobot()", options, OPTION_KEYS);
  const {
    scope,
    template = TEMPLATE_NAME,
    metadata,
    startTimeoutMs: startOpt,
    sweepAfterMs: sweepOpt,
    timeoutSec: timeoutOpt,
    ...create
  } = options;
  if (typeof template !== "string" || template.trim() === "") {
    throw new ConfigurationError("INVALID_CONFIG", "quietrobot(): template must be a non-empty template name");
  }
  if (scope !== undefined && scope !== "worker" && scope !== "attempt") {
    throw new ConfigurationError("INVALID_CONFIG", "quietrobot(): scope must be 'worker' or 'attempt'");
  }
  const startTimeoutMs = positiveInt("startTimeoutMs", startOpt, DEFAULT_START_TIMEOUT_MS);
  const sweepAfterMs = positiveInt("sweepAfterMs", sweepOpt, DEFAULT_SWEEP_AFTER_MS, true);
  const timeoutSec = positiveInt("timeoutSec", timeoutOpt, DEFAULT_TIMEOUT_SEC);

  /** Preview tokens by sandbox id, for `cdpHeaders` in the process that acquired the lease. */
  const tokens = new Map<string, string>();

  /** Starts Chromium in `sbx`, opens its preview link, and resolves to the lease once the browser answers through it. */
  async function ready(sbx: Sandbox, signal: AbortSignal): Promise<BrowserLease> {
    const run = sbx.info.run;
    if (run && "error" in run) throw new Error(`qr-cdp start didn't run: ${run.error.message}`);
    await poll("Chromium didn't start in the sandbox", signal, async () => {
      const e = await sbx.exec("qr-cdp status", { timeoutMs: PROBE_TIMEOUT_MS, waitForApproval: false });
      if (e.status === "pending_approval") throw new Error("qr-cdp status is waiting for approval: an approval rule holds it");
      if (e.exitCode !== 0) throw new Error((e.stderr || e.stdout || `exit ${e.exitCode}`).trim());
    });
    const port = await sbx.ports.expose(CDP_PORT, "private");
    if (!port.token) throw new Error(`port ${CDP_PORT} came back without a preview token`);
    const host = new URL(port.url).host;
    tokens.set(sbx.id, port.token);
    const path = await poll("Chromium didn't answer through the preview link", signal, async (attempt) => {
      const res = await fetch(`https://${host}/json/version`, { headers: { [TOKEN_HEADER]: port.token! }, signal: attempt });
      if (!res.ok) throw new Error(`HTTP ${res.status} from /json/version`);
      const body = (await res.json()) as { webSocketDebuggerUrl?: unknown };
      const ws = typeof body.webSocketDebuggerUrl === "string" && URL.canParse(body.webSocketDebuggerUrl) ? new URL(body.webSocketDebuggerUrl).pathname : "";
      if (!ws.startsWith("/devtools/browser/")) throw new Error("no browser WebSocket endpoint in /json/version");
      return ws;
    });
    return { id: sbx.id, cdpEndpoint: `wss://${host}${path}` };
  }

  /** Why Chromium never answered, from qr-cdp's logs, bounded on its own clock. */
  async function withLogs(env: BrowserRequest["env"], id: string, cause: unknown): Promise<Error> {
    const read = await clientFor(env, AbortSignal.timeout(15_000))
      .get(id)
      .then((sbx) => sbx.exec("tail -n 15 /tmp/qr-cdp/chromium.log /tmp/qr-cdp/gateway.log 2>/dev/null || true", { timeoutMs: 10_000, waitForApproval: false }))
      .then((e) => (e.stdout ?? "").trim(), () => "");
    return read === "" ? (cause instanceof Error ? cause : new Error(messageOf(cause))) : new Error(`${messageOf(cause)}; qr-cdp logs:\n${read}`, { cause });
  }

  return {
    name: "quietrobot",
    ...(scope === undefined ? {} : { scope }),

    async acquire(request) {
      request.signal.throwIfAborted();
      const signal = AbortSignal.any([request.signal, AbortSignal.timeout(startTimeoutMs)]);
      // The create itself isn't cut short by an interrupt: a sandbox the API
      // made after the request was dropped would have no id to destroy here.
      const created = await clientFor(request.env, AbortSignal.timeout(startTimeoutMs)).create({
        ...create,
        template,
        timeoutSec,
        metadata: leaseMetadata(request, metadata),
        run: { cmd: "qr-cdp start", background: true },
      });
      const sbx = new Sandbox(clientFor(request.env, signal), created.info);
      try {
        // Never the preview URL with its token: a run's log is often public CI output.
        request.log(`browser sandbox ${sbx.id}`);
        signal.throwIfAborted();
        return await ready(sbx, signal).catch(async (cause) => {
          throw request.signal.aborted ? cause : await withLogs(request.env, sbx.id, cause);
        });
      } catch (cause) {
        tokens.delete(sbx.id);
        try {
          await destroy(clientFor(request.env, AbortSignal.timeout(DESTROY_TIMEOUT_MS)), sbx.id);
        } catch (cleanup) {
          throw new AggregateError(
            [cause, cleanup],
            `Quiet Robot lease failed: ${messageOf(cause)}; destroying sandbox ${sbx.id} also failed, so it ends after timeoutSec: ${messageOf(cleanup)}`,
            { cause: cleanup },
          );
        }
        throw cause;
      }
    },

    async release(lease, context) {
      try {
        await destroy(clientFor(context.env, context.signal), lease.id);
      } finally {
        tokens.delete(lease.id);
      }
    },

    async cdpHeaders(lease, context) {
      let token = tokens.get(lease.id);
      if (token === undefined) {
        // A worker process: the runner acquired the lease, so ask the API for the link's token.
        const sbx = await clientFor(context.env, context.signal).get(lease.id);
        token = (await sbx.ports.list()).find((p) => p.port === CDP_PORT)?.token ?? undefined;
        if (!token) throw new Error(`sandbox ${lease.id} has no private preview link for port ${CDP_PORT}`);
        tokens.set(lease.id, token);
      }
      return { [TOKEN_HEADER]: token };
    },

    async sweep(context: BrowserReleaseContext) {
      const client = clientFor(context.env, context.signal);
      const now = Date.now();
      const open = (await client.list()).filter((s) => {
        const tags = s.metadata ?? {};
        if (tags[PROVIDER_TAG] !== "quietrobot" || !LIVE.has(s.status)) return false;
        if (tags.e2e_run === context.runId && tags.e2e_target === context.targetName) return true;
        return sweepAfterMs > 0 && now - Date.parse(s.createdAt) > sweepAfterMs;
      });
      const settled = await Promise.allSettled(open.map((s) => destroy(client, s.id)));
      const destroyed: string[] = [];
      const failed: string[] = [];
      settled.forEach((r, i) => {
        const id = open[i].id;
        tokens.delete(id);
        if (r.status === "rejected") failed.push(`${id} (${messageOf(r.reason)})`);
        else if (r.value) destroyed.push(id);
      });
      if (failed.length > 0) {
        throw new Error(
          `destroyed ${destroyed.length === 0 ? "none" : destroyed.join(", ")}; could not destroy ${failed.join(", ")}, so they end after timeoutSec`,
        );
      }
      return destroyed;
    },

    downloads: {
      dir: DOWNLOADS_DIR,
      async read(lease: BrowserLease, file: string, context: BrowserDownloadContext) {
        if (!file.startsWith(`${DOWNLOADS_DIR}/`)) throw new Error(`${file} isn't in ${DOWNLOADS_DIR}`);
        const sbx = await clientFor(context.env, context.signal).get(lease.id);
        return sbx.files.read(file);
      },
    },
  };
}
