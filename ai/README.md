# @quietrobot/sandboxes-ai

Quiet Robot sandboxes as tools for your agent framework. Each adapter gives
the model the same six tools on one sandbox, started on first use:
`run_command`, `run_code`, `read_file`, `write_file`, `list_files` and
`expose_port`. Every command goes through your organization's policy.

```sh
npm install @quietrobot/sandboxes-ai zod
export QR_API_KEY=qr_live_...   # quietrobot.ai/app → API keys
```

Each `sandboxTools(options)` returns `{ tools, session }`. Call
`session.close()` when the agent is done to destroy the sandbox.

## Vercel AI SDK

```ts
import { generateText, stepCountIs } from "ai";
import { sandboxTools } from "@quietrobot/sandboxes-ai/vercel-ai";

const { tools, session } = sandboxTools();
try {
  const r = await generateText({ model, tools, stopWhen: stepCountIs(20), prompt: "Write and run a script that prints the first 10 primes." });
  console.log(r.text);
} finally {
  await session.close();
}
```

## OpenAI Agents SDK

```ts
import { Agent, run } from "@openai/agents";
import { sandboxTools } from "@quietrobot/sandboxes-ai/openai-agents";

const { tools, session } = sandboxTools();
const agent = new Agent({ name: "coder", instructions: "Use the sandbox to run code.", tools });
console.log((await run(agent, "How many lines does /etc/passwd have?")).finalOutput);
await session.close();
```

## LangChain

```ts
import { sandboxTools } from "@quietrobot/sandboxes-ai/langchain";
const { tools, session } = sandboxTools();   // DynamicStructuredTool[]
const agent = createReactAgent({ llm, tools });
```

## Mastra

```ts
import { Agent } from "@mastra/core/agent";
import { sandboxTools } from "@quietrobot/sandboxes-ai/mastra";

const { tools, session } = sandboxTools();
const agent = new Agent({ name: "coder", instructions: "Use the sandbox to run code.", model, tools });
```

## ComputeSDK

```ts
import { quietrobot } from "@quietrobot/sandboxes-ai/computesdk";

const provider = quietrobot({ apiKey: process.env.QR_API_KEY });
const sbx = await provider.instances.create();
console.log((await sbx.runCommand("echo hi")).stdout);
await sbx.filesystem.writeFile("notes.txt", "hello");
await sbx.destroy();
```

`quietrobot({ create })` takes any create option as the default for every sandbox, such as its CPU class and
size; `cpuClass`, `region`, `cpus` and `memoryMb` given to a create win over it.

```ts
const provider = quietrobot({ create: { cpuClass: "performance", cpus: 2, memoryMb: 4096 } });
```

## Options

```ts
sandboxTools({
  create: { egress: { mode: "allowlist", allow: ["pypi.org", "github.com"] }, timeoutSec: 3600 },
  tools: ["run_command", "read_file", "write_file"],   // a subset
  noWaitForApproval: true,   // tell the model a command is waiting instead of waiting for the decision
  sandbox,                   // or work in a sandbox you already have (close() leaves it alone)
});
```

Pass the same `session` to two adapters to share one sandbox between them.

Licensed under Apache 2.0.
