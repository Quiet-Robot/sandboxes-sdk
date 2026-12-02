/**
 * OpenAI Agents SDK tools.
 *
 *   import { Agent, run } from "@openai/agents";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/openai-agents";
 *   const { tools, session } = sandboxTools();
 *   const agent = new Agent({ name: "coder", instructions: "...", tools });
 *   await run(agent, "...");
 *   await session.close();
 */
import { tool } from "@openai/agents";
import { pick, schemaFor, SandboxSession, type SessionOptions, type ToolName } from "./index.js";

export function sandboxTools(opts: SessionOptions & { tools?: ToolName[]; session?: SandboxSession } = {}) {
  const session = opts.session ?? new SandboxSession(opts);
  const tools = pick(opts.tools).map((spec) =>
    tool({
      name: spec.name,
      description: spec.description,
      parameters: schemaFor(spec, true) as any,
      execute: (input: unknown) => spec.run(session, input as Record<string, unknown>),
    }),
  );
  return { tools, session };
}

export { SandboxSession };
