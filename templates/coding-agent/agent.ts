/**
 * A coding agent in a governed sandbox.
 *
 *   QR_API_KEY=... ANTHROPIC_API_KEY=... npm start -- ./my-repo "Fix the failing test in utils"
 *
 * Copies the folder into a fresh sandbox, lets Claude read, edit and run
 * code there (your sandbox policy decides what it may run and reach, and
 * holds risky commands for approval), then writes what changed to
 * agent.patch. Your folder is never touched; apply the patch with `git apply`.
 */
import Anthropic from "@anthropic-ai/sdk";
import { betaZodTool } from "@anthropic-ai/sdk/helpers/beta/zod";
import { CommandDeniedError, Sandboxes } from "@quietrobot/sandboxes";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { z } from "zod";

const [dir = ".", ...words] = process.argv.slice(2);
const task = words.join(" ") || "Run the tests and fix anything that fails.";
const SKIP = new Set([".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".next"]);
const MAX_OUT = 20_000;
const clip = (s: string | null) => ((s ?? "").length > MAX_OUT ? `${s!.slice(0, MAX_OUT / 2)}\n...[cut]...\n${s!.slice(-MAX_OUT / 2)}` : (s ?? ""));

function* files(root: string, at = root): Generator<string> {
  for (const name of readdirSync(at)) {
    if (SKIP.has(name)) continue;
    const p = join(at, name);
    const st = statSync(p);
    if (st.isDirectory()) yield* files(root, p);
    else if (st.isFile() && st.size < 2_000_000) yield relative(root, p);
  }
}

const qr = new Sandboxes();
const sbx = await qr.create({
  timeoutSec: 3600,
  // Package registries only. Widen this, or let your policy decide, as the task needs.
  egress: { mode: "allowlist", allow: ["registry.npmjs.org", "pypi.org", "files.pythonhosted.org", "github.com", "*.githubusercontent.com"] },
  metadata: { template: "coding-agent" },
});
console.error(`sandbox ${sbx.id}`);

try {
  let n = 0;
  for (const f of files(dir)) {
    await sbx.files.write(`repo/${f}`, readFileSync(join(dir, f)));
    n++;
  }
  // A baseline commit, so the patch at the end is exactly what the agent changed.
  await sbx.exec("cd repo && git init -q && git add -A && git -c user.email=agent@sandbox -c user.name=agent commit -qm base");
  console.error(`copied ${n} files`);

  const tools = [
    betaZodTool({
      name: "run_command",
      description: "Run a shell command in the repository (/home/sandbox/repo). Returns exit code, stdout and stderr.",
      inputSchema: z.object({ command: z.string(), timeoutSeconds: z.number().optional().describe("Default 120, up to 1800") }),
      run: async ({ command, timeoutSeconds }) => {
        console.error(`$ ${command}`);
        try {
          const e = await sbx.exec(command, { cwd: "repo", timeoutMs: (timeoutSeconds ?? 120) * 1000, onPending: () => console.error("  (waiting for approval in the dashboard)") });
          return JSON.stringify({ exitCode: e.exitCode, timedOut: e.timedOut || undefined, stdout: clip(e.stdout), stderr: clip(e.stderr) });
        } catch (err) {
          if (err instanceof CommandDeniedError) return `Denied by a person: ${err.message}. Find another way.`;
          throw err;
        }
      },
    }),
    betaZodTool({
      name: "read_file",
      description: "Read a file, path relative to the repository.",
      inputSchema: z.object({ path: z.string() }),
      run: async ({ path }) => clip(await sbx.files.readText(`repo/${path}`).catch((e) => `Error: ${e.message}`)),
    }),
    betaZodTool({
      name: "write_file",
      description: "Create or replace a file, path relative to the repository.",
      inputSchema: z.object({ path: z.string(), content: z.string() }),
      run: async ({ path, content }) => {
        console.error(`write ${path}`);
        const r = await sbx.files.write(`repo/${path}`, content);
        return `Wrote ${r.bytes} bytes`;
      },
    }),
  ];

  const client = new Anthropic();
  const final = await client.beta.messages.toolRunner({
    model: "claude-opus-5-5",
    max_tokens: 16000,
    output_config: { effort: "high" },
    // If the model declines, the API reruns the turn on a fallback model.
    betas: ["server-side-fallback-2026-07-01"],
    fallbacks: "default",
    max_iterations: 60,
    // Cache the conversation so far: each turn pays full price only for what is new.
    cache_control: { type: "ephemeral" },
    system:
      "You are a careful software engineer working in a sandboxed copy of the user's repository at /home/sandbox/repo. " +
      "Explore before editing, make the smallest change that does the job, and run the tests to check your work. " +
      "Some commands may be denied or held by the sandbox's policy; work around them rather than retrying. " +
      "Finish with a short summary of what you changed and how you checked it.",
    tools,
    messages: [{ role: "user", content: task }],
  });

  if (final.stop_reason === "refusal") console.error("The model declined this task.");
  for (const b of final.content) if (b.type === "text") console.log(b.text);

  const diff = await sbx.exec("cd repo && git add -A && git diff --cached");
  writeFileSync("agent.patch", diff.stdout ?? "");
  console.error(diff.stdout ? "wrote agent.patch (apply it with: git apply agent.patch)" : "no changes");
} finally {
  await sbx.destroy();
}
