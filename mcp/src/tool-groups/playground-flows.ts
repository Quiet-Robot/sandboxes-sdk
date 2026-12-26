// MCP tools for Agent Playground agents, recipes, flows, policy rule testing, and saving flows.

import { type ActionRule, type FlowDocument, type Run, type Sandboxes, type SpendEvent, type SpendRules } from "@quietrobot/sandboxes";
import { z } from "zod";
import { type McpToolContext, clip, json, text, yamlDoc } from "./shared.js";

// -- Agent Playground: flows and runs ----------------------------------------
//
// A flow is steps that run in sandboxes, the arrows between them and the
// guards that stop a run. The flow JSON is the same document the
// playground's JSON editor shows: {name, graph, guards, layout?}. Runs check
// the plan's sandboxes at once and the organization's Policies on the server.

const flowDoc = z
  .object({
    name: z.string().optional(),
    graph: z.record(z.string(), z.unknown()).describe("{start, nodes: [{id, kind, ...}], edges: [{from, to, when?}], template?, secrets?, policy?, files?, instructions?} (files: the flow's input files, path to text, written into the sandbox before the first step)"),
    guards: z.object({ maxLoops: z.number().int().optional(), timeSec: z.number().int().optional(), budgetUsd: z.number().optional(), waitSec: z.number().int().optional(), dayUsd: z.number().nullable().optional(), atLimit: z.enum(["pause", "stop"]).optional() }).optional(),
    layout: z.record(z.string(), z.object({ x: z.number(), y: z.number() })).optional(),
  })
  .passthrough();

const flowHelp =
  "Step kinds: run {cmd}, code {code, lang: python|node|bash}, model {prompt, output: text|json|decision, choices?}, agent {goal, done?, maxTurns?, maxUsd?, tools?: Bash|Read|Write|Edit|Grep|Glob|TodoWrite by default; opt in to AskUser|WebFetch|WebSearch|Browser|Notify, permissionMode?: auto|acceptEdits|ask, apps?: ids from graph.apps (outside apps: remote MCP servers called with a saved key), appsReadOnly?: of those apps, the ones it may only look in (read-only tools only; one connection per account)}, " +
  "branch {question: the condition in plain words, like \"the tests passed\" (add from: <step id> to answer it by that step's result, no AI; otherwise Claude answers Yes or No with key), or cmd: a check whose exit code picks the pass or fail arrow; cmd with choices (2-6) is a Switch: its last line picks the arrow choice:<label>}, " +
  "agent doneIf: a plain-words check instead of done; retries (1-5) and retryDelaySec on run, code, model and agent steps; runOnce: true on a run or code step that must never happen twice (a payment, a message): a sandbox lost while the run works is replaced from its last checkpoint and the step under way runs again (get_run lists them as recovered), and such a step fails instead (not with retries); backupModel on Claude model and agent steps (or graph.backupModel for all): another Claude model that answers when the step's model is busy, down, not found or slow, at its own prices (none turns the flow's off for a step; get_run's steps[].backup says when it answered); graph.instructions: a brief for every agent and model step, like a CLAUDE.md; approval (Ask a person) {ask, reply?: approve (default) | edit (draft: text the person changes, may use references) | answer (choices?: buttons, each its own choice:<label> arrow); what they approved or answered is the output}, wait {seconds (up to 604800) or until: an ISO date}, team {members}, fanout {count or items: a file listing items, cmd (QR_INDEX/QR_ITEM), template?, parallel?, collect?}, fork {lanes}, judge {metric, best: min|max}, merge {} (waits for every branch into it, then runs once; new flows set waitForAll: true on the joining step instead), any step: waitForAll: true (runs once, after every branch with an arrow into it has finished), http {url, method?, headers?, body?, key?, keyHeader?, out?}, notify {message, title?, to?: admins|everyone}, end {result?, status?: done|failed} (reaching an end finishes the run). Commands, scripts, http, notify and end may use {{steps.<id>.output|status|choice}}, {{run.loop}}, {{trigger}} (in commands they become env vars like $QR_STEP_<ID>_OUTPUT). " +
  "graph.values {<name>: starting text} (up to 20): flow values any step sets with set {<name>: text, references filled in} when it passes and any step reads as {{values.<name>}} ($QR_VALUE_<NAME> in a command). " +
  "flow {flow: a saved flow's id, version?, input?: what it reads as {{trigger}}, maxUsd?} (Use another flow: runs it as one step in this run's sandbox; its Output's result is this step's output; a flow can't use itself, nesting stops at 3 deep), " +
  "agent subagents?: [{name, description, instructions, tools?, model?, maxTurns?, maxUsd?, skills?}] (helpers it hands work to with its Task tool, same sandbox, one at a time; their spend counts toward its maxUsd), agent skills?: names from graph.skills: [{name, description, instructions, files?}] (it loads one with its Skill tool; files land in .skills/<name>/), " +
  "Arrows: {from, to, when: pass (default) | fail | always | choice:<label>}; an arrow back to an earlier step makes a loop. " +
  "graph.sandbox {cpuClass?: eco|performance, cpus?, memoryMb?, region?, env?: plain variables (never keys), volumes?: [{name, path}] kept between runs, snapshotId?, keep?: true to leave the main sandbox paused with its files after the run instead of deleting it}: the size, region and env of every sandbox the run makes (volumes, snapshotId and keep go to the main one); left out, Standard with 1 vCPU and 2 GB. A fanout may set size {cpuClass, cpus, memoryMb} for each new sandbox; a fork with lanesFrom: new may set laneTemplates {<lane>: template} and laneSizes {<lane>: {cpus, memoryMb}}. Sizes are within the plan's. " +
  "graph.sandboxes {<Name>: {template?, cpuClass?, cpus?, memoryMb?, region?, env?, volumes?, snapshotId?, keep?, start?: step|run, service?: {cmd, port?, ready?}, ports?: [port]}}: up to 10 more named sandboxes in the same run, each with its own size and settings; a step works in one with sandbox: <Name>, and steps in different sandboxes run side by side. A sandbox with ports starts with the run, and the other sandboxes' commands get QR_<NAME>_URL and QR_<NAME>_TOKEN (send it as the X-QR-Preview-Token header) to reach it. " +
  "Guards: maxLoops (1-50), timeSec (10-3600, working time only), budgetUsd (0.01-5), waitSec (60-604800, time waiting for people), dayUsd (0.01-5, optional: the most in one day, UTC), atLimit (pause, the default: the run waits at a limit until someone continues it; stop: it ends there). Model and agent steps need their key's secret name in graph.secrets. " +
  "The full JSON Schema is at GET /api/v1/flows/schema.";

function runStepView(st: NonNullable<Run["steps"]>[number]) {
  return {
    node: st.node,
    label: st.label,
    status: st.status,
    message: st.message,
    choice: st.choice ?? undefined,
    output: st.output ? clip(st.output).slice(-2000) : undefined,
  };
}

function runResultsView(results: NonNullable<Run["results"]>) {
  return {
    ...results,
    output: results.output ? { ...results.output, text: clip(results.output.text).slice(-2000) } : null,
    files: results.files.map((f) => ({ ...f, text: f.text === null ? null : clip(f.text).slice(0, 4000), cut: f.cut || (f.text?.length ?? 0) > 4000 })),
  };
}

export function runView(r: Run) {
  return {
    id: r.id,
    name: r.name,
    status: r.status,
    flowId: r.flowId,
    flowVersion: r.flowVersion,
    loops: r.loops,
    costUsd: r.costUsd,
    elapsedSec: r.elapsedSec,
    // Time spent waiting for people, not counted in elapsedSec.
    waitedSec: r.waitedSec || undefined,
    // What its Output step handed back.
    result: r.result ?? undefined,
    values: r.values ?? undefined,
    stopReason: r.stopReason,
    paused: r.paused ?? undefined,
    error: r.error,
    guards: r.guards,
    steps: (r.steps ?? []).map(runStepView),
    // Once it has ended: its last output and the files it wrote, each file's text cut to 4,000 characters (get_run_file has more).
    results: r.results ? runResultsView(r.results) : undefined,
  };
}

type SaveFlowInput = {
  flow?: Record<string, unknown>;
  yaml?: string;
  flowId?: string;
  recipe?: string;
  agent?: string;
  name?: string;
};

function flowSummary(f: { id: string; name: string; recipe?: string | null; runnable: boolean; problem: unknown; graph: { nodes: unknown[] }; updatedAt: string }, includeRecipe = false) {
  return {
    id: f.id,
    name: f.name,
    ...(includeRecipe ? { recipe: f.recipe ?? null } : {}),
    runnable: f.runnable,
    problem: f.problem,
    steps: f.graph.nodes.length,
    updatedAt: f.updatedAt,
  };
}

function hasAnyFlowArg(a: SaveFlowInput): boolean {
  if (a.flow) return true;
  if (a.yaml) return true;
  return Boolean(a.flowId);
}

function validateSaveFlowArgs(a: SaveFlowInput): string | null {
  const otherFlow = hasAnyFlowArg(a);
  if (a.recipe && otherFlow) return "Give a recipe for a new flow, or flow JSON: not both.";
  if (a.agent) {
    if (a.recipe || otherFlow) return "Give a Library agent for a new flow on its own: not with a recipe or flow JSON.";
    return null;
  }
  if (a.flow && a.yaml !== undefined) return "Give flow or yaml: not both.";
  return null;
}

async function persistYamlFlow(c: Sandboxes, a: SaveFlowInput) {
  let f = a.flowId ? await c.flows.yaml.update(a.flowId, a.yaml!) : await c.flows.yaml.create(a.yaml!);
  if (a.name) f = await c.flows.update(f.id, { name: a.name });
  return json(flowSummary(f));
}

async function persistJsonOrRecipeFlow(c: Sandboxes, a: SaveFlowInput) {
  if (a.recipe) return json(flowSummary(await c.flows.create({ recipe: a.recipe, name: a.name })));
  const doc = a.flow as unknown as FlowDocument | undefined;
  if (a.flowId) {
    const f = await c.flows.update(a.flowId, { name: a.name ?? doc?.name, graph: doc?.graph, guards: doc?.guards, layout: doc?.layout });
    return json(flowSummary(f));
  }
  if (!doc) return text("Give flow JSON, a flowId with flow JSON, or a recipe.", true);
  const f = await c.flows.create({ name: a.name ?? doc.name, graph: doc.graph, guards: doc.guards, layout: doc.layout });
  return json(flowSummary(f));
}

function registerAgentAndRecipeTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_agents",
    {
      title: "List Playground agents",
      description:
        "The organization's agents: its saved Agent Playground flows with at least one agent step, newest change first. " +
        "Each has its purpose (its main agent's goal), the skills, helper agents and apps it uses, how many places it waits for a person, " +
        "whether memory is on, how many memory changes wait for a person (send the person to the flow's Memory panel; get_flow_memory shows them), and its last run. " +
        "An agent is a flow: read it with get_flow, change it with save_flow, run it with run_flow.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => json(await qr().agents.list()),
  );

  server.registerTool(
    "list_agent_library",
    {
      title: "List the Agents Library",
      description:
        "Ready-made agents to copy into the organization's flows, each with its purpose and what it uses (memory, skills, helper agents, apps, approvals). " +
        "Copy one with save_flow's agent; one with a recipe can also be saved as that recipe. Give id for one agent with its graph and guards.",
      inputSchema: { id: z.string().optional().describe("One Library agent's id, for its graph and guards") },
      annotations: { readOnlyHint: true },
    },
    async ({ id }) => {
      const c = qr();
      return json(id ? await c.agents.libraryAgent(id) : await c.agents.library());
    },
  );

  server.registerTool(
    "list_recipes",
    {
      title: "List Playground recipes",
      description: "Ready-made Agent Playground flows to start from, with their level (everyday: office work with no code; advanced: agents, evals and safety), whether they need a Claude key, their default guards, and links that open each one in a person's Playground builder (open, simulate, run; give these to the person). Save one with save_flow's recipe.",
      inputSchema: { level: z.enum(["everyday", "advanced"]).optional().describe("Only recipes of this level") },
      annotations: { readOnlyHint: true },
    },
    async ({ level }) => json((await qr().recipes.list({ level })).map((r) => ({ id: r.id, name: r.name, level: r.level, category: r.category, needsKey: r.needsKey, description: r.description, guards: r.guards, links: r.links }))),
  );
}

function registerFlowReadTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_flows",
    {
      title: "List Playground flows",
      description: "The organization's saved Agent Playground flows, newest change first: id, name, steps, and whether each can run (problem says why not).",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => json(await qr().flows.list()),
  );

  server.registerTool(
    "get_flow",
    {
      title: "Get a Playground flow",
      description: "A saved flow as flow JSON ({name, graph, guards, layout}), the same document the playground's JSON editor shows. Change it and pass it to save_flow. format yaml gives the same document as YAML, for a person who keeps flows in YAML files (save_flow and validate_flow take it back as yaml).",
      inputSchema: { flowId: z.string().describe("The flow's id (flw_...)"), format: z.enum(["json", "yaml"]).optional().describe("json (default) or yaml") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      if (a.format === "yaml") return text(await qr().flows.yaml.export(a.flowId));
      return json({ id: a.flowId, ...(await qr().flows.export(a.flowId)) });
    },
  );

  server.registerTool(
    "get_flow_memory",
    {
      title: "Read a Playground flow's memory",
      description:
        "A saved flow's memory: notes its agents keep between runs, like an AGENTS.md that grows (on when graph.memory is true). " +
        "Returns the memory, whether agents' updates are approved on their own, and the changes waiting for a person, each with its line diff (+ added, - removed). " +
        "Approving or rejecting a change is the person's: send them to the flow's Memory panel in the dashboard.",
      inputSchema: { flowId: z.string().describe("The flow's id (flw_...)") },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const c = qr();
      const [memory, waiting] = await Promise.all([c.flows.memory(a.flowId), c.flows.memoryChanges(a.flowId, { status: "pending" })]);
      return json({ ...memory, waiting: waiting.map((w: { id: string; step: string | null; reason: string | null; runId: string | null; createdAt: string; diff: { op: string; text: string }[] }) => ({ id: w.id, step: w.step, reason: w.reason, runId: w.runId, createdAt: w.createdAt, diff: w.diff.filter((l) => l.op !== " ").map((l) => `${l.op} ${l.text}`).join("\n") })) });
    },
  );
}

function registerFlowDraftAndValidateTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "draft_flow",
    {
      title: "Draft a Playground flow from plain words",
      description:
        "Turns a plain-language request (\"every morning, summarize the news about our competitors and ask me before posting it\") into a flow, checked like any other. " +
        "Claude drafts it with the organization's own saved Claude key; it costs a few cents on that key. Returns the flow JSON, a one-line summary per step, and with save: true the new flow's id. " +
        "Show the person the summary, then change the flow with save_flow or run it with run_flow.",
      inputSchema: {
        description: z.string().min(8).max(2000).describe("What the flow should do, in plain words"),
        key: z.string().optional().describe("The saved secret to draft with (default: ANTHROPIC_API_KEY, else another Claude key)"),
        save: z.boolean().optional().describe("Also save it as a new flow"),
      },
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    },
    async (a) => json(await qr().flows.draft({ description: a.description, key: a.key, save: a.save })),
  );

  server.registerTool(
    "validate_flow",
    {
      title: "Check a Playground flow",
      description:
        "Checks a flow without saving or running it: the same checks as a run, the plan's sandboxes at once (Free runs 1 without a card), model keys, and which steps the organization's Policies will likely hold for a person. " +
        "Give flow (flow JSON), yaml (the same document as YAML text), flowId or recipe. Each problem says where it is (a step and a JSON path). " +
        "It refuses Merge steps that wait on each other in a circle (none could ever start) and names the arrows to remove; warnings include a loop with no way to finish. " +
        flowHelp,
      inputSchema: { flow: flowDoc.optional(), yaml: yamlDoc, flowId: z.string().optional(), recipe: z.string().optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const given = [a.flow, a.yaml, a.flowId, a.recipe].filter((x) => x !== undefined).length;
      if (given !== 1) return text("Give one of flow, yaml, flowId or recipe.", true);
      const v = a.yaml !== undefined ? await qr().flows.yaml.validate(a.yaml) : a.flow ? await qr().flows.validate(a.flow as unknown as FlowDocument) : a.flowId ? await qr().flows.validate({ flow: a.flowId }) : await qr().flows.validate({ recipe: a.recipe! });
      return json(v);
    },
  );
}

function registerRuleAndSpendTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "test_action_rules",
    {
      title: "Try a Playground flow's action rules",
      description:
        "Action rules are a flow's own if-then rules for what its AI agents may do, worked out by code before each tool call (so the same call always gets the same answer, whatever the model was told): ask holds the call for a person, block refuses it, allow lifts only the step's own ask mode (the organization's approval rules still apply). They live in graph.policy.rules, on paid plans. " +
        "This tries them on one call without saving or running anything, and works on every plan: give rules (the list), and call {tool, app?, args?}, like {tool: \"create_refund\", app: \"stripe\", args: {amount: 750}}. It answers allow, ask, block or none (no rule has a say), with the rule that decided. " +
        "A rule is {description, if, then: allow|ask|block, steps?: [agent step ids], examples?: {match?: [call], notMatch?: [call]}} (the examples are checked, and a rule that comes out differently is refused). A test is {tool: name or names}, {app: name or names}, {arg: path, <one of> is|in|contains|startsWith|endsWith|matches|over|under|atLeast|atMost|present: value} or {all: [tests]}, {any: [tests]}, {not: test}. arg paths use dots (lines.0.amount) and * for every item of a list. A value a rule can't read (an amount of \"call me\") holds the call for a person. Built-in tools: Bash {command}, Write {file_path, content}, Edit, Grep, Glob, WebFetch {url}, WebSearch, Browser, Notify; an app's tool is its own name with app set to the connection's id.",
      inputSchema: {
        rules: z.array(z.record(z.string(), z.unknown())).max(50).describe("The rules, as graph.policy.rules"),
        call: z.object({ tool: z.string(), app: z.string().optional(), args: z.record(z.string(), z.unknown()).optional() }).describe("The tool call to try"),
        step: z.string().optional().describe("An agent step's id: only the rules that cover it"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => json(await qr().flows.testRules({ rules: a.rules as unknown as ActionRule[], call: a.call, ...(a.step ? { step: a.step } : {}) })),
  );

  server.registerTool(
    "test_spend_rules",
    {
      title: "Try spending rules for a card key",
      description:
        "A saved key for a card service (Privacy.com) can carry spending rules, worked out by code so the same call always gets the same answer: a card or charge at or under autoUnder is allowed, over blockOver is refused, anything between waits for a person; a new merchant is asked about or blocked (newMerchants); turning a card back on and handing out a card's number wait for a person. Amounts are cents (5000 is $50). " +
        "This tries the rules on one thing without saving or sending anything, on every plan. Give rules {provider: \"privacy\", autoUnder?, blockOver?, newMerchants?: ask|block, knownMerchants?, cardTypes?, askToReveal?} and either event ({kind: card.create, amountCents, cardType} | {kind: card.raise, amountCents} | {kind: card.open} | {kind: card.reveal} | {kind: charge, amountCents, merchant}) or call ({method, path, body}: a call to api.privacy.com as the agent would make it, like POST /v1/cards {type: SINGLE_USE, spend_limit: 2500}). It answers allow, ask or block, with why. " +
        "An agent can't change these rules or approve a hold: owners and admins set them on the Secrets page and decide holds on the Approvals page.",
      inputSchema: {
        rules: z.record(z.string(), z.unknown()).describe("The spending rules, as a secret's spend"),
        event: z.record(z.string(), z.unknown()).optional().describe("One card action or charge"),
        call: z.object({ method: z.string(), path: z.string(), body: z.unknown().optional() }).optional().describe("Or a call to Privacy's API"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => json(await qr().spend.test({ rules: a.rules as unknown as SpendRules, ...(a.event ? { event: a.event as unknown as SpendEvent } : {}), ...(a.call ? { call: a.call } : {}) })),
  );

  server.registerTool(
    "list_spend_holds",
    {
      title: "See card actions waiting for a person",
      description:
        "Lists the card actions and charges that the spending rules held for a person: making a card, raising a limit, turning a card back on, reading a card's number, or a charge at a new merchant. status: pending (default), approved, denied, used or expired. A held call is not sent. When a person approves it on the Approvals page, send the same call again within an hour and it goes through once. Only a person signed in to the dashboard can approve or deny, never an API key or an agent.",
      inputSchema: { status: z.enum(["pending", "approved", "denied", "used", "expired"]).optional() },
      annotations: { readOnlyHint: true },
    },
    async (a) => json({ holds: await qr().spend.holds(a.status ?? "pending") }),
  );
}

function registerAppCheckAndSaveFlowTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "check_app",
    {
      title: "Check an app connection",
      description:
        "Opens a remote MCP server (an app connection for a Playground agent step, like Zapier, GitHub, Linear or Stripe) the way a run would, with a saved secret from the organization's Secrets as its key, and lists the tools an agent would get as mcp__<app id>__<tool>. Nothing is saved. " +
        "For Gmail send kind gmail, the Gmail address as account and the saved app password's name as key: it signs in for real and lists gmail_find_emails, gmail_read_email, gmail_create_draft and gmail_send_email. " +
        "Then add it to the flow's graph.apps and name its id in an agent step's apps. The secret must list the server's host under its allowed hosts (Gmail: imap.gmail.com and smtp.gmail.com).",
      inputSchema: {
        url: z.string().optional().describe("The MCP server's https address (not used for kind gmail)"),
        kind: z.enum(["gmail"]).optional().describe("gmail: Quiet Robot's own Gmail app, signed in with an app password"),
        account: z.string().optional().describe("kind gmail: the Gmail address"),
        key: z.string().optional().describe("A saved secret's name (not its value)"),
        header: z.string().optional().describe("Send the key in this header as it is, like X-API-Key (default Authorization: Bearer)"),
      },
      annotations: { readOnlyHint: true, openWorldHint: true },
    },
    async (a) => json(await qr().flows.checkApp({ url: a.url, key: a.key, header: a.header, kind: a.kind, account: a.account })),
  );

  server.registerTool(
    "save_flow",
    {
      title: "Save a Playground flow",
      description:
        "Saves flow JSON (flow, or yaml for the same document as YAML text) as a new flow, or over flowId (fields left out keep their value), or a new flow from a recipe or from a Library agent (list_agent_library). A flow may be saved as a draft that can't run yet: problem says why. " +
        "Run validate_flow first to see problems with their place. " +
        flowHelp,
      inputSchema: {
        flow: flowDoc.optional().describe("The flow JSON"),
        yaml: yamlDoc,
        flowId: z.string().optional().describe("Save over this flow instead of making a new one"),
        recipe: z.string().optional().describe("A recipe id (list_recipes), for a new flow"),
        agent: z.string().optional().describe("A Library agent's id (list_agent_library), for a new flow: a copy of it"),
        name: z.string().optional(),
      },
      annotations: { readOnlyHint: false, destructiveHint: false },
    },
    async (a) => {
      const error = validateSaveFlowArgs(a);
      if (error) return text(error, true);
      const c = qr();
      if (a.agent) return json(flowSummary(await c.agents.use(a.agent, { name: a.name }), true));
      if (a.yaml !== undefined) return persistYamlFlow(c, a);
      return persistJsonOrRecipeFlow(c, a);
    },
  );
}

export function registerPlaygroundFlowTools(ctx: McpToolContext) {
  registerAgentAndRecipeTools(ctx);
  registerFlowReadTools(ctx);
  registerFlowDraftAndValidateTools(ctx);
  registerRuleAndSpendTools(ctx);
  registerAppCheckAndSaveFlowTools(ctx);
}
