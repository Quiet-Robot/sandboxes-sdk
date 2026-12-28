// MCP tools for trying one project several ways, each in its own copy, and keeping the best.
import { z } from "zod";
import type { Sandboxes, TryInfo } from "@quietrobot/sandboxes";
import { type McpToolContext, json, text } from "./shared.js";

const tryId = z.string().describe("The try's id (try_...), from try_ways");
const wayNumber = z.number().int().min(1).max(5);

const NEXT = {
  going: "The agents are still working. Call check_try again in a minute or two.",
  waiting: "A way is waiting for a person to approve its command in the dashboard. Tell the person you work for.",
  decide: "Show the person what each way made (siteUrl, files, said) and ask which to keep, then call finish_try.",
};

function nextStep(t: TryInfo): string | undefined {
  if (t.status !== "starting" && t.status !== "open") return undefined;
  const has = (status: string) => t.ways.some((w) => w.status === status);
  if (t.status === "starting" || has("working")) return NEXT.going;
  return has("waiting") ? NEXT.waiting : NEXT.decide;
}

const view = (t: TryInfo) => json({ ...t, next: nextStep(t) });

function registerTryWaysTool({ server, sandbox, qr, sid }: McpToolContext) {
  server.registerTool(
    "try_ways",
    {
      title: "Try it several ways",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Copies the project in a t3-code or coding-agent sandbox into 2 to 5 new sandboxes and starts an agent (Claude Code or Codex) on the same task in each, every one in its own way, so a person can compare the results and keep the best. The project itself isn't touched until finish_try. Each copy is billed as a sandbox of the same size, and the agents use the model key saved in Secrets. .env files and other common key files aren't copied (leftOut names them), but a key in any other file is. Answers once the agents have started; then use check_try.",
      inputSchema: {
        sandboxId: sid,
        task: z.string().min(1).max(8000).describe("What every agent is asked to do. They can't ask questions, so say all they need"),
        ways: z
          .array(
            z.object({
              direction: z.string().min(1).max(1000).describe('What makes this way different, such as "Bold and dark, with large type"'),
              agent: z.enum(["claude-code", "codex"]).optional().describe("Default claude-code"),
              model: z.string().optional().describe("One of the agent's models. Left out: its cheapest"),
            }),
          )
          .min(2)
          .max(5),
        folder: z.string().optional().describe("The project's folder, inside the home folder. Needed only when the sandbox has several projects"),
        maxMinutes: z.number().int().min(5).max(60).optional().describe("When an agent is stopped. Default 30"),
      },
    },
    async ({ sandboxId, ...input }) => view(await qr().tries.start((await sandbox(sandboxId)).id, input)),
  );
}

function registerCheckTryTool({ server, qr }: McpToolContext) {
  server.registerTool(
    "check_try",
    {
      title: "Check on a try",
      annotations: { readOnlyHint: true, openWorldHint: false },
      description:
        "How each way of a try_ways call is doing: its status, the files it changed, the agent's last words, a private link to its running site (siteUrl) and what its sandbox has cost. diff: true adds the changes line by line. Opening a site wakes its paused sandbox, which is then billed again.",
      inputSchema: { tryId, diff: z.boolean().optional().describe("Add the changes line by line") },
    },
    async (a) => view(await qr().tries.get(a.tryId, { diff: a.diff })),
  );
}

type Finish = { tryId: string; action: "stop" | "keep" | "close"; way?: number; beside?: boolean; keepSandboxes?: boolean };

async function finish(tries: Sandboxes["tries"], a: Finish) {
  if (a.action === "stop") return view(await tries.stop(a.tryId, a.way));
  if (a.action === "close") return view(await tries.close(a.tryId, { keepSandboxes: a.keepSandboxes }));
  if (!a.way) return { ...text("Say which way to keep with way, a number from check_try."), isError: true };
  return json(await tries.keep(a.tryId, a.way, { beside: a.beside }));
}

function registerFinishTryTool({ server, qr }: McpToolContext) {
  server.registerTool(
    "finish_try",
    {
      title: "Stop, keep or close a try",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: false },
      description:
        "Ends a try. keep brings one way's changes into the project after saving a snapshot (rewind_sandbox with snapshotId undoes it) and deletes every copy: ask the person which way first. If the project has changed in the same places nothing is kept and the answer is project_changed; beside: true then puts the way in a folder of its own next to the project. close keeps nothing and deletes the copies, or leaves them as sandboxes of their own with keepSandboxes. stop only stops the agents (or one, with way), and what they changed stays to compare.",
      inputSchema: {
        tryId,
        action: z.enum(["stop", "keep", "close"]),
        way: wayNumber.optional().describe("keep: the way to keep. stop: the one to stop; left out, all of them"),
        beside: z.boolean().optional().describe("keep: put it in a new folder next to the project, which stays as it is"),
        keepSandboxes: z.boolean().optional().describe("close: leave the copies running as sandboxes of their own, which stay billed"),
      },
    },
    async (a) => finish(qr().tries, a),
  );
}

export function registerTryTools(ctx: McpToolContext) {
  registerTryWaysTool(ctx);
  registerCheckTryTool(ctx);
  registerFinishTryTool(ctx);
}
