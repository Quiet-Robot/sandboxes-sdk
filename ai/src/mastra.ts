/**
 * Mastra tools.
 *
 *   import { Agent } from "@mastra/core/agent";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/mastra";
 *   const { tools, session } = sandboxTools();
 *   const agent = new Agent({ name: "coder", instructions: "...", model, tools });
 */
import { createTool } from "@mastra/core/tools";
import { pick, schemaFor, SandboxSession, type SessionOptions, type ToolName } from "./index.js";

export function sandboxTools(opts: SessionOptions & { tools?: ToolName[]; session?: SandboxSession } = {}) {
  const session = opts.session ?? new SandboxSession(opts);
  const tools: Record<string, ReturnType<typeof createTool>> = {};
  for (const spec of pick(opts.tools)) {
    tools[spec.name] = createTool({
      id: spec.name,
      description: spec.description,
      inputSchema: schemaFor(spec) as any,
      execute: async (input: any) => spec.run(session, input),
    } as any);
  }
  return { tools, session };
}

export { SandboxSession };
