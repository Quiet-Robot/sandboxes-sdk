/**
 * LangChain / LangGraph tools.
 *
 *   import { createAgent } from "langchain";
 *   import { sandboxTools } from "@quietrobot/sandboxes-ai/langchain";
 *   const { tools, session } = sandboxTools();
 *   const agent = createAgent({ model, tools });
 */
import { tool } from "@langchain/core/tools";
import { pick, schemaFor, SandboxSession, type SessionOptions, type ToolName } from "./index.js";

export function sandboxTools(opts: SessionOptions & { tools?: ToolName[]; session?: SandboxSession } = {}) {
  const session = opts.session ?? new SandboxSession(opts);
  const tools = pick(opts.tools).map((spec) =>
    tool((input: Record<string, unknown>) => spec.run(session, input), { name: spec.name, description: spec.description, schema: schemaFor(spec) as any }),
  );
  return { tools, session };
}

export { SandboxSession };
