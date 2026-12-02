// Live checks of the MCP server and the framework adapters. Needs QR_API_KEY
// and a workspace build (npm install && npm run build at the repo root).
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { sandboxTools as vercelTools } from "@quietrobot/sandboxes-ai/vercel-ai";
import { sandboxTools as openaiTools } from "@quietrobot/sandboxes-ai/openai-agents";
import { sandboxTools as lcTools } from "@quietrobot/sandboxes-ai/langchain";
import { sandboxTools as mastraTools } from "@quietrobot/sandboxes-ai/mastra";
import { quietrobot } from "@quietrobot/sandboxes-ai/computesdk";
import { SandboxSession } from "@quietrobot/sandboxes-ai";

let failed = 0;
const ok = (name, cond, extra = "") => {
  console.log(`${cond ? "ok  " : "FAIL"} ${name}${extra ? ` (${extra})` : ""}`);
  if (!cond) failed++;
};
const step = async (name, f) => {
  try {
    await f();
  } catch (e) {
    ok(name, false, String(e?.stack ?? e).slice(0, 400));
  }
};

await step("mcp", async () => {
  const c = new Client({ name: "live-test", version: "1" });
  await c.connect(new StdioClientTransport({ command: "node", args: ["mcp/dist/index.js"], env: { ...process.env } }));
  const tools = (await c.listTools()).tools.map((t) => t.name);
  ok("mcp lists tools", tools.includes("run_command") && tools.includes("run_code"), tools.join(","));
  const r = await c.callTool({ name: "run_command", arguments: { command: "echo mcp-$((2+3))" } });
  const out = JSON.parse(r.content[0].text);
  ok("mcp run_command", out.stdout === "mcp-5\n", r.content[0].text.slice(0, 200));
  const code = await c.callTool({ name: "run_code", arguments: { code: "sum(range(5))" } });
  ok("mcp run_code", code.content[0].text.includes("10"), code.content[0].text);
  await c.callTool({ name: "write_file", arguments: { path: "m.txt", content: "via mcp" } });
  const rf = await c.callTool({ name: "read_file", arguments: { path: "m.txt" } });
  ok("mcp files", rf.content[0].text === "via mcp");
  const d = await c.callTool({ name: "destroy_sandbox", arguments: {} });
  ok("mcp destroy", JSON.parse(d.content[0].text).status === "stopped", d.content[0].text);
  await c.close();
});

const session = new SandboxSession({ create: { timeoutSec: 300 } });
await step("adapters", async () => {
  const v = vercelTools({ session });
  const r = await v.tools.run_command.execute({ command: "echo vercel" }, { toolCallId: "1", messages: [] });
  ok("vercel-ai run_command", JSON.parse(r).stdout === "vercel\n", r);
  const o = openaiTools({ session });
  ok("openai-agents tools", o.tools.length === 6 && o.tools[0].name === "run_command");
  ok("openai-agents strict schema", JSON.stringify(o.tools[0].parameters).includes("required"));
  const l = lcTools({ session });
  const lr = await l.tools.find((t) => t.name === "run_code").invoke({ code: "6*7" });
  ok("langchain run_code", String(lr).includes("42"), String(lr));
  const m = mastraTools({ session });
  const mr = await m.tools.write_file.execute({ path: "w.txt", content: "mastra" }, {});
  ok("mastra write_file", String(mr).startsWith("Wrote"), String(mr));
});
await session.close();

await step("computesdk", async () => {
  const provider = quietrobot({ create: { timeoutSec: 300 } });
  const sbx = await provider.instances.create();
  const r = await sbx.runCommand("echo compute");
  ok("computesdk runCommand", r.stdout === "compute\n" && r.exitCode === 0, JSON.stringify(r));
  await sbx.filesystem.writeFile("c.txt", "cs");
  ok("computesdk filesystem", (await sbx.filesystem.readFile("c.txt")) === "cs");
  await sbx.destroy();
});

console.log(failed ? `${failed} failed` : "all passed");
process.exit(failed ? 1 : 0);
