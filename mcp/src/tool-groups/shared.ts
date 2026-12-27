// Shared types, Zod parameter schemas, views, and runtime wrappers for MCP tools.

import { AsyncLocalStorage } from "node:async_hooks";
import { type McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { CommandDeniedError, type Execution, type Sandbox, type Sandboxes, SandboxesError } from "@quietrobot/sandboxes";
import { z } from "zod";

const MAX = 30_000;

/** The dashboard, for links a person opens. */
const BILLING_BASE = "https://www.quietrobot.ai/app";

export type Text = { content: { type: "text"; text: string }[]; isError?: boolean };
export const yamlDoc = z.string().max(1_000_000).optional().describe("The flow as YAML text, in place of flow: the same keys. Quote text like 1.10 that would read as a number; no anchors or aliases");

export const text = (t: string, isError = false): Text => ({ content: [{ type: "text", text: t }], ...(isError ? { isError } : {}) });
export const json = (v: unknown): Text => text(JSON.stringify(v, null, 2));
export const clip = (s: string | null | undefined) => {
  s ??= "";
  return s.length <= MAX ? s : `${s.slice(0, MAX / 2)}\n...[${s.length - MAX} characters cut]...\n${s.slice(-MAX / 2)}`;
};

/**
 * Billing page and a plain next step for the errors that mean "the plan, the card or the money is the problem". Only a
 * person can fix them, in the browser: no tool can start Pro, add a card or pay.
 */
export function billingHelp(code: string): string | null {
  const base = BILLING_BASE;
  const person = "Tell the person; they confirm any payment themselves in the browser. You can't pay, add a card or start a plan, so don't retry until they have.";
  switch (code) {
    case "usage_limit":
      return `Next step: this month's usage limit is reached. Someone who manages the organization can raise the monthly limit (${base}/dashboard/billing?tab=limits), add a card, or start Pro (${base}/dashboard/billing#pro). ${person}`;
    case "no_credit":
      return `Next step: the prepaid balance is used up. Add funds at ${base}/dashboard/billing?tab=payment#add-funds, or start Pro at ${base}/dashboard/billing#pro. ${person}`;
    case "card_required":
      return `Next step: this needs a card on file. Add one on the Billing page (${base}/dashboard/billing), or start Pro, which adds it (${base}/dashboard/billing#pro). ${person}`;
    case "plan_limit":
      return `Next step: the current plan doesn't allow this. Adding a card lifts the limits of an account without one (${base}/dashboard/billing); Pro lifts most others (${base}/dashboard/billing#pro). ${person}`;
    default:
      return null;
  }
}

export function failure(e: unknown): Text {
  if (e instanceof CommandDeniedError) return text(`Denied: ${e.message}. Don't retry it; try another way or ask the user.`, true);
  if (e instanceof SandboxesError) {
    const help = billingHelp(e.code);
    return text(`Error ${e.status} ${e.code}: ${e.message || "no details"}${help ? `\n${help}` : ""}`, true);
  }
  // Never an empty message: a timeout or a dropped connection can throw one.
  const msg = e instanceof Error ? e.message || e.name : String(e);
  return text(`Error: ${msg || "something went wrong with no details; check list_sandboxes before trying again"}`, true);
}

type ProgressExtra = {
  _meta?: { progressToken?: string | number };
  sendNotification?: (n: unknown) => Promise<void>;
};

/**
 * While a tool runs, a progress notification every few seconds (when the
 * client asked for progress), so a client that times out on silence waits for
 * a long install or a sandbox start.
 */
export async function heartbeat<T>(extra: unknown, fn: () => Promise<T>): Promise<T> {
  const x = extra as ProgressExtra | undefined;
  const token = x?._meta?.progressToken;
  if (token === undefined || !x?.sendNotification) return fn();
  let n = 0;
  const timer = setInterval(() => {
    n += 1;
    void x.sendNotification!({ method: "notifications/progress", params: { progressToken: token, progress: n, message: "Still working" } }).catch(() => {});
  }, 5000);
  try {
    return await fn();
  } finally {
    clearInterval(timer);
  }
}

/**
 * Adds how long this server spent on a tool call to the result's _meta, so a
 * client can tell our time apart from its own (approval prompts, model time).
 */
export async function timed<T>(fn: () => Promise<T>): Promise<T> {
  const t0 = performance.now();
  const r = await fn();
  if (r && typeof r === "object") {
    const o = r as { _meta?: Record<string, unknown> };
    o._meta = { ...o._meta, "quietrobot/serverMs": Math.round(performance.now() - t0) };
  }
  return r;
}

/** The sandbox a tool call started because it was given none; each call sees only its own. */
const startedInCall = new AsyncLocalStorage<{ id?: string }>();

export function noteStarted(id: string) {
  const call = startedInCall.getStore();
  if (call) call.id = id;
}

/**
 * Runs a tool call and, when it started a sandbox its answer doesn't name, adds a line with the id. Without it the
 * agent can neither use that sandbox again nor destroy it.
 */
export function namesNewSandbox<T>(fn: () => Promise<T>): Promise<T> {
  const call: { id?: string } = {};
  return startedInCall.run(call, async () => {
    const r = await fn();
    const { id } = call;
    const content = (r as { content?: { type: string; text?: string }[] } | undefined)?.content;
    if (!id || !content || content.some((c) => c.text?.includes(id))) return r;
    content.push({ type: "text", text: `Started a new sandbox for this call: ${id}. Pass it as sandboxId to keep using it, and destroy it when you're done.` });
    return r;
  });
}

export function execView(e: Execution) {
  if (e.status === "pending_approval")
    return {
      status: e.status,
      executionId: e.id,
      reason: e.approval?.reason,
      note: "A person must approve this in the Quiet Robot dashboard. Check back with get_command; don't run it again.",
    };
  return { status: e.status, exitCode: e.exitCode, timedOut: e.timedOut || undefined, stdout: clip(e.stdout), stderr: clip(e.stderr), ...(e.network ? { network: e.network } : {}), executionId: e.id };
}

/** What create_sandbox reports: the settings the sandbox actually got, not just the ones asked for. */
export function sandboxView(i: Sandbox["info"]) {
  const x = i as Sandbox["info"] & { image?: { name: string | null; fingerprint: string | null } };
  return {
    id: i.id,
    status: i.status,
    template: i.template,
    region: i.region,
    cpuClass: i.cpuClass,
    cpus: i.cpus,
    memoryMb: i.memoryMb,
    ...(i.diskGb ? { diskGb: i.diskGb } : {}),
    egress: i.egress,
    ...(i.channels?.length ? { channels: i.channels } : {}),
    ...(i.privateNetwork ? { privateNetwork: i.privateNetwork } : {}),
    deadlineAt: i.deadlineAt,
    // Saved (kept until deleted on a paid plan, 7 days after its last use on Free) or ephemeral (deleted when it stops).
    keep: i.durable ? "saved" : "ephemeral",
    fromSnapshotId: i.fromSnapshotId ?? undefined,
    warmStart: i.warmStart,
    image: x.image?.fingerprint ? x.image : undefined,
  };
}

export interface McpToolContext {
  server: McpServer;
  qr: () => Sandboxes;
  sandbox: (id?: string) => Promise<Sandbox>;
  load: () => Promise<string | undefined>;
  /** Returns the in-memory current sandbox ID synchronously without calling load(). */
  getCurrent: () => string | undefined;
  setCurrent: (id: string | undefined) => Promise<void>;
  started: Map<string, Sandbox>;
  known: Map<string, Sandbox>;
  defaults: NonNullable<Parameters<Sandboxes["create"]>[0]>;
  startedBy: () => Record<string, string>;
  sid: z.ZodOptional<z.ZodString>;
}
