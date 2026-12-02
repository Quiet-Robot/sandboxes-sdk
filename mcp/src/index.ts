#!/usr/bin/env node
// stdio entry point: `npx @quietrobot/sandboxes-mcp`, with QR_API_KEY set.
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { createServer } from "./server.js";

const { server, cleanup } = createServer();
await server.connect(new StdioServerTransport());

let closing = false;
const shutdown = async () => {
  if (closing) return;
  closing = true;
  await cleanup().catch(() => {});
  process.exit(0);
};
process.stdin.on("close", shutdown);
process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
