// MCP tools for Agent Playground run execution/inspection/control and docs search.

import { type Sandboxes, SandboxesError } from "@quietrobot/sandboxes";
import { z } from "zod";
import { DOCS_PRODUCTS, DOCS_SITE, INTENTS, matchIntents, searchDocs } from "../docs.js";
import { runView } from "./playground-flows.js";
import { type McpToolContext, clip, json, text } from "./shared.js";

async function waitForRunResult(c: Sandboxes, runId: string, timeoutMs: number, timeoutNote: string) {
  try {
    return json(runView(await c.runs.wait(runId, { timeoutMs })));
  } catch (e) {
    if (e instanceof SandboxesError && e.code === "run_timeout") return json({ ...runView(await c.runs.get(runId)), note: timeoutNote });
    throw e;
  }
}

function registerRunFlowTool(ctx: McpToolContext) {
  const { server, qr, startedBy } = ctx;
  server.registerTool(
    "run_flow",
    {
      title: "Run a Playground flow",
      description:
        "Runs a saved flow on real sandboxes. At a guard (loops, time, spend), checked on the server, it pauses with its work kept (status paused; paused says why) until a person has it continued, or stops when the flow's atLimit is stop; guards left out are the flow's. " +
        "Refused when the flow needs more sandboxes at once than the plan runs. A step the Policies hold waits for a person in the dashboard: never try to get around it. " +
        "Waits up to waitSec (default 60, at most 300) and returns the run; if it is still going, check it with get_run.",
      inputSchema: {
        flowId: z.string(),
        guards: z.object({ maxLoops: z.number().int().optional(), timeSec: z.number().int().optional(), budgetUsd: z.number().optional(), waitSec: z.number().int().optional(), dayUsd: z.number().nullable().optional(), atLimit: z.enum(["pause", "stop"]).optional() }).optional(),
        waitSec: z.number().int().min(0).max(300).optional(),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      const c = qr();
      const r = await c.flows.run(a.flowId, { guards: a.guards, metadata: startedBy() });
      const wait = (a.waitSec ?? 60) * 1000;
      if (!wait) return json(runView(r));
      return waitForRunResult(c, r.id, wait, "Still going: check it with get_run.");
    },
  );
}

function registerGetRunTool(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "get_run",
    {
      title: "Get a Playground run",
      description: "A run's status, loops, cost and each step (a step waiting for a person shows status waiting; a run at a limit has status paused, and paused says why). Once it ends, results has its output, the files it wrote and its lasting result link (results.link.url): give that link to the person, never a localhost address. Give waitSec to wait up to that long (at most 300) for it to finish.",
      inputSchema: { runId: z.string(), waitSec: z.number().int().min(0).max(300).optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const c = qr();
      if (!a.waitSec) return json(runView(await c.runs.get(a.runId)));
      return waitForRunResult(c, a.runId, a.waitSec * 1000, "Still going.");
    },
  );
}

function registerGetRunActivityTool(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "get_run_activity",
    {
      title: "Get everything a Playground run did",
      description:
        "The run's activity log, oldest first: each step starting and finishing, each turn an agent took, each command it ran, file it wrote or read, check it ran, and each time something waited for a person. " +
        "Read it to see why a run failed or what an agent actually did. Filter with kind (tool.call, check, agent.turn, step.finished, approval.waiting, ...), tone (fail shows only what went wrong) or step. A live run's log grows: ask again.",
      inputSchema: {
        runId: z.string(),
        tone: z.enum(["ok", "fail", "wait", "info"]).optional().describe("fail: only what went wrong. wait: only what waited for a person"),
        kind: z.array(z.enum(["run.started", "step.started", "step.finished", "agent.turn", "tool.call", "check", "approval.waiting", "run.finished"])).optional(),
        step: z.string().optional().describe("Only this step's id"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const r = await qr().runs.activity(a.runId, { tone: a.tone, kind: a.kind, step: a.step });
      return json({ ...r, events: r.events.map((e) => ({ ...e, detail: e.detail ? clip(e.detail).slice(-500) : null })) });
    },
  );
}

function registerGetRunFileTool(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "get_run_file",
    {
      title: "Read a file a Playground run wrote",
      description:
        "The text of one file a finished run wrote or changed (get_run lists them under results.files, cut to 4,000 characters): up to the first 24 KB the run kept. " +
        "A binary file, or one past the first 8, has no text kept: start a sandbox from the step's checkpoint to get it.",
      inputSchema: { runId: z.string(), path: z.string().describe("The path as results.files lists it") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const r = await qr().runs.get(a.runId);
      if (!r.results) return text("The run hasn't ended yet: its files are kept when it ends.", true);
      const f = r.results.files.find((x) => x.path === a.path.replace(/^\.\//, ""));
      if (!f) return text(`No file ${a.path} in this run's results. It wrote: ${r.results.files.map((x) => x.path).join(", ") || "nothing"}.`, true);
      if (f.text === null) return text(`${f.path} (${f.bytes} bytes) has no text kept: it is binary, or past the first 8 files.`, true);
      return text(f.cut ? `${f.text}\n\n[the first ${f.text.length} characters of ${f.bytes} bytes]` : f.text);
    },
  );
}

function registerRunControlTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "run_link",
    {
      title: "Turn a run's result link on or off",
      description:
        "A finished run keeps the files it wrote and serves them at a lasting result link (get_run: results.link.url, opening at results.link.entry, an HTML page, when there is one; all files as a zip at results.link.zipUrl). Anyone with the link can open it. " +
        "on: false turns the link off at once; on: true makes a new address. The link lasts as long as the run keeps its outputs: pin_run keeps it for good.",
      inputSchema: { runId: z.string(), on: z.boolean().describe("true: a new link. false: turn it off.") },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    },
    async (a) => json(a.on ? await qr().runs.link(a.runId) : await qr().runs.unlink(a.runId)),
  );

  server.registerTool(
    "open_run_preview",
    {
      title: "Open a live preview of what a run built",
      description:
        "For a web app that has to run (a server, not a page): starts a new sandbox from the run's last checkpoint, runs command in the background and shares port with a private link that expires in an hour (url). " +
        "Left out: the flow's graph.serve, else a guess from the files it wrote. A page that needs no server is already on the run's result link (get_run: results.link). The sandbox is billed while it runs.",
      inputSchema: { runId: z.string(), command: z.string().max(500).optional().describe("Starts the app, e.g. python3 app/server.py"), port: z.number().int().min(1024).max(65535).optional() },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => json(await qr().runs.preview(a.runId, { ...(a.command ? { command: a.command } : {}), ...(a.port ? { port: a.port } : {}) })),
  );

  server.registerTool(
    "rerun_from_step",
    {
      title: "Rerun a finished Playground run from one of its steps",
      description:
        "Starts a NEW run at step, without running the steps before it again: the main sandbox starts from the checkpoint the last of them saved (kept 24 hours after a run ends), and their results are carried over, so {{steps.<id>.output}} and Decide steps read what the old run left. " +
        "Use it after a step failed and you fixed what it needed (a key, a file, the flow): pass version: latest to play the saved flow as it is now. step: a step's id from get_run (steps[].id), or a step's id in the flow. " +
        "The new run has its own budget and counts toward the plan's runs at once and per day. warnings says what it won't have. Refused for a step inside a lane, a team or a named sandbox, and when no checkpoint can stand in for the earlier steps.",
      inputSchema: {
        runId: z.string(),
        step: z.string().describe("A step row id (steps[].id) or a step id in the flow"),
        version: z.enum(["run", "latest"]).optional().describe("run (default): the graph the run played. latest: the saved flow now"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    async (a) => {
      const r = await qr().runs.rerun(a.runId, { step: a.step, ...(a.version ? { version: a.version } : {}) });
      return json({ ...runView(r), warnings: r.warnings, checkpointOf: r.checkpointOf });
    },
  );
}

function registerRunFinalizeTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "continue_run",
    {
      title: "Continue a paused Playground run",
      description:
        "Lets a run that paused at a limit (get_run's paused says which) go on where it was. Raise the limit it is at with guards: budgetUsd, timeSec and maxLoops are for the whole run, not added to what it had. " +
        "It spends more money: only do it when the person asked, with the amount they agreed to. note tells the agents at work something, such as what to try instead when it paused for no progress.",
      inputSchema: {
        runId: z.string(),
        guards: z.object({ maxLoops: z.number().int().optional(), timeSec: z.number().int().optional(), budgetUsd: z.number().optional(), dayUsd: z.number().nullable().optional() }).optional(),
        note: z.string().max(2000).optional(),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => {
      return json(runView(await qr().runs.continue(a.runId, { guards: a.guards, note: a.note })));
    },
  );

  server.registerTool(
    "cancel_run",
    {
      title: "Cancel a Playground run",
      description: "Stops a run. Its sandboxes are deleted as usual.",
      inputSchema: { runId: z.string() },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => json(runView(await qr().runs.cancel(a.runId))),
  );

  server.registerTool(
    "pin_run",
    {
      title: "Pin or unpin a Playground run",
      description:
        "A finished run keeps its step outputs and agent conversations for your plan's run history (7 days on Free, 30 on Pay as you go), then only its status, cost and timing. A flow's newest 10 runs are always kept. Pin a run to keep it in full; pinned: false unpins.",
      inputSchema: { runId: z.string(), pinned: z.boolean().optional().describe("false unpins. Default true.") },
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    async (a) => {
      const r = a.pinned === false ? await qr().runs.unpin(a.runId) : await qr().runs.pin(a.runId);
      return json({ ...runView(r), pinned: r.pinned ?? a.pinned !== false, trimmedAt: r.trimmedAt ?? null });
    },
  );
}

async function fetchIntentDocs(goal: string, limit: number) {
  try {
    const r = await searchDocs(goal, { limit });
    return r.results.map((h) => ({ title: h.title, section: h.heading, markdown: h.markdown, snippet: h.snippet }));
  } catch {
    // The docs site being unreachable never hides the catalog's answer.
    return undefined;
  }
}

function registerSearchDocsTool(ctx: McpToolContext) {
  const { server } = ctx;
  // Docs for the agent itself: search them, or say a goal and get the way to it. No sandbox needed.
  server.registerTool(
    "search_docs",
    {
      title: "Search the Quiet Robot docs",
      description:
        "Searches the developer docs (Sandboxes, GitHub runners, Agent Playground, Kip, Sithu) and the guides, and returns the best sections with their text and a link to each page's Markdown. " +
        `Use it before guessing at an option, an endpoint or a limit. Every page is also at its address plus .md; the index is ${DOCS_SITE}/docs/llms.txt.`,
      inputSchema: {
        query: z.string().min(2).max(300).describe("What you want to know, in plain words, like 'pause a sandbox when idle'"),
        product: z.enum(["all", ...DOCS_PRODUCTS]).optional().describe("Narrow to one product (default all)"),
        limit: z.number().int().min(1).max(20).optional().describe("How many sections (default 6)"),
      },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => {
      const r = await searchDocs(a.query, { product: a.product, limit: a.limit ?? 6 });
      if (!r.results.length) return json({ query: a.query, results: [], ...(r.didYouMean ? { didYouMean: r.didYouMean } : {}), hint: `Nothing matched. Try other words, or read the index: ${DOCS_SITE}/docs/llms.txt` });
      return json(r);
    },
  );
}

function registerIntentTool(ctx: McpToolContext) {
  const { server } = ctx;
  server.registerTool(
    "intent",
    {
      title: "Say your goal, get the way to it",
      description:
        "Tell it what you are trying to do, in plain words ('run my tests on every push', 'keep an agent from touching the internet', 'what did the agent do'). " +
        "It answers with the tools to call and in what order, an example call, the matching qr command and the docs pages to read, plus the best docs sections for anything the catalog doesn't cover. " +
        "Use it first when you are not sure which tool fits.",
      inputSchema: { goal: z.string().min(3).max(500).describe("The goal in your own words") },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => {
      const ways = matchIntents(a.goal).map((i) => ({ goal: i.title, tools: i.tools, steps: i.steps, example: i.example, cli: i.cli, docs: i.docs }));
      const docs = await fetchIntentDocs(a.goal, ways.length ? 3 : 6);
      if (!ways.length && !docs) return text(`No match for that goal here. Browse the tools (${INTENTS.length} common goals are covered) or read ${DOCS_SITE}/docs/llms.txt.`, true);
      return json({ goal: a.goal, ways, ...(docs ? { docs } : {}), note: ways.length ? "Tools run under your organization's policy; a held command waits for a person." : "No catalog match; these are the best docs sections." });
    },
  );
}

export function registerPlaygroundRunAndDocsTools(ctx: McpToolContext) {
  registerRunFlowTool(ctx);
  registerGetRunTool(ctx);
  registerGetRunActivityTool(ctx);
  registerGetRunFileTool(ctx);
  registerRunControlTools(ctx);
  registerRunFinalizeTools(ctx);
  registerSearchDocsTool(ctx);
  registerIntentTool(ctx);
}
