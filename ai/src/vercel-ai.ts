/**
 * Vercel AI SDK tools.
 *
 *   import { generateText } from "ai";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/vercel-ai";
 *   const { tools, session } = sandboxTools();
 *   const r = await generateText({ model, tools, prompt: "...", stopWhen: stepCountIs(10) });
 *   await session.close();
 */
import { tool, type Tool } from "ai";
import { pick, schemaFor, SandboxSession, type SessionOptions, type ToolName } from "./index.js";

export function sandboxTools(opts: SessionOptions & { tools?: ToolName[]; session?: SandboxSession } = {}) {
  const session = opts.session ?? new SandboxSession(opts);
  const tools: Record<string, Tool> = {};
  for (const spec of pick(opts.tools)) {
    tools[spec.name] = tool({
      description: spec.description,
      inputSchema: schemaFor(spec),
      execute: (input: Record<string, unknown>) => spec.run(session, input),
    } as any) as Tool;
  }
  return { tools, session };
}

export { SandboxSession };
