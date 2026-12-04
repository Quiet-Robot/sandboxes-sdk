// Starts the MCP server over stdio, as an MCP client would, and checks it
// answers the handshake and lists its tools. Needs no API key.
//   node tests/mcp-handshake.mjs [path to the server's bin]
import { spawn } from "node:child_process";

const bin = process.argv[2] ?? "mcp/dist/index.js";
const env = { ...process.env };
delete env.QR_API_KEY;
const child = spawn(process.execPath, [bin], { env, stdio: ["pipe", "pipe", "inherit"] });
const timer = setTimeout(() => { console.error("FAIL: no answer in 15 s"); child.kill(); process.exit(1); }, 15_000);

let buf = "";
const waiting = new Map();
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i).trim();
    buf = buf.slice(i + 1);
    if (!line) continue;
    const msg = JSON.parse(line);
    waiting.get(msg.id)?.(msg);
  }
});
let next = 1;
const send = (method, params) => new Promise((resolve) => {
  const id = next++;
  waiting.set(id, resolve);
  child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
});

const init = await send("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "handshake-test", version: "0" } });
if (!init.result?.serverInfo) { console.error("FAIL initialize", JSON.stringify(init)); process.exit(1); }
child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
const list = await send("tools/list", {});
const names = (list.result?.tools ?? []).map((t) => t.name);
const need = ["create_sandbox", "run_command", "run_code", "write_file", "read_file", "expose_port", "pause_sandbox", "destroy_sandbox", "list_flows", "validate_flow", "save_flow", "run_flow", "get_run"];
const missing = need.filter((n) => !names.includes(n));
clearTimeout(timer);
child.kill();
if (missing.length) { console.error("FAIL missing tools:", missing.join(", ")); process.exit(1); }
console.log(`mcp ok: ${init.result.serverInfo.name} ${init.result.serverInfo.version}, ${names.length} tools`);
