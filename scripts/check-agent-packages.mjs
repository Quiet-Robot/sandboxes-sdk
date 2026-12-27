#!/usr/bin/env node
// Checks the agent packages in plugin/ agree with each other and with the
// marketplaces that point at it: names, versions, the MCP URL, and that every
// skill follows the Agent Skills format (agentskills.io/specification).
//
// Run: node scripts/check-agent-packages.mjs
import { readFileSync, readdirSync, existsSync, statSync } from "node:fs";
import { join } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const errors = [];
const fail = (m) => errors.push(m);
const json = (p) => {
  try {
    return JSON.parse(readFileSync(join(root, p), "utf8"));
  } catch (e) {
    fail(`${p}: ${e.message}`);
    return {};
  }
};

// Names a skill must never carry. In pieces, so this public file does not spell them out itself.
const HOSTING_VENDOR = new RegExp(`\\b(${["fl" + "y\\.io", "supa" + "base"].join("|")})\\b`, "i");
const NAME = "quietrobot-sandboxes";
const URL_ = "https://api.quietrobot.ai/mcp";

const claude = json("plugin/.claude-plugin/plugin.json");
const cursor = json("plugin/.cursor-plugin/plugin.json");
const codex = json("plugin/.codex-plugin/plugin.json");
const gemini = json("gemini-extension.json");
const mcp = json("plugin/.mcp.json");

for (const [file, m] of Object.entries({ claude, cursor, codex, gemini })) {
  if (m.name !== NAME) fail(`${file} manifest: name is "${m.name}", expected "${NAME}"`);
  if (m.version !== claude.version) fail(`${file} manifest: version ${m.version} differs from Claude's ${claude.version}`);
}
for (const m of [cursor, codex]) {
  if (m.mcpServers !== "./.mcp.json") fail(`a manifest's mcpServers should be "./.mcp.json", got ${JSON.stringify(m.mcpServers)}`);
  if (m.skills !== "./skills/") fail(`a manifest's skills should be "./skills/", got ${JSON.stringify(m.skills)}`);
}
for (const p of [cursor.logo, codex.interface?.logo, codex.interface?.composerIcon]) {
  if (p && !existsSync(join(root, "plugin", p))) fail(`plugin/${p} is missing`);
}

const server = mcp.mcpServers?.[NAME];
if (!server || server.type !== "http" || server.url !== URL_) fail(`plugin/.mcp.json: ${NAME} must be {type: "http", url: "${URL_}"}`);
if (gemini.mcpServers?.[NAME]?.httpUrl !== URL_) fail(`gemini-extension.json: httpUrl must be ${URL_}`);
if (gemini.contextFileName && !existsSync(join(root, gemini.contextFileName))) fail(`gemini-extension.json: ${gemini.contextFileName} is missing`);

const claudeMarket = json(".claude-plugin/marketplace.json");
const cursorMarket = json(".cursor-plugin/marketplace.json");
const codexMarket = json(".agents/plugins/marketplace.json");
const entry = (mk, file) => {
  const e = (mk.plugins ?? []).find((p) => p.name === NAME);
  if (!e) fail(`${file}: no "${NAME}" entry`);
  return e ?? {};
};
if (entry(claudeMarket, ".claude-plugin/marketplace.json").source !== "./plugin") fail(".claude-plugin/marketplace.json: source must be ./plugin");
if (entry(cursorMarket, ".cursor-plugin/marketplace.json").source !== "plugin") fail(".cursor-plugin/marketplace.json: source must be plugin");
const cx = entry(codexMarket, ".agents/plugins/marketplace.json");
if (cx.source?.source !== "local" || cx.source?.path !== "./plugin") fail(".agents/plugins/marketplace.json: source must be {source: local, path: ./plugin}");

// Agent Skills: name matches the folder, lowercase-hyphen, 1-64 chars, no
// leading, trailing or double hyphen; description 1-1024 chars.
const skillsDir = join(root, "plugin/skills");
const skills = readdirSync(skillsDir).filter((d) => statSync(join(skillsDir, d)).isDirectory());
if (skills.length === 0) fail("plugin/skills has no skills");
for (const dir of skills) {
  const file = join(skillsDir, dir, "SKILL.md");
  if (!existsSync(file)) {
    fail(`plugin/skills/${dir}: no SKILL.md`);
    continue;
  }
  const text = readFileSync(file, "utf8");
  const fm = /^---\n([\s\S]*?)\n---\n/.exec(text);
  if (!fm) {
    fail(`plugin/skills/${dir}/SKILL.md: no frontmatter`);
    continue;
  }
  const field = (k) => new RegExp(`^${k}:\\s*(.+)$`, "m").exec(fm[1])?.[1].trim();
  const name = field("name");
  const description = field("description");
  if (name !== dir) fail(`plugin/skills/${dir}/SKILL.md: name "${name}" must match its folder`);
  if (!name || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(name) || name.length > 64) fail(`plugin/skills/${dir}/SKILL.md: name "${name}" isn't lowercase letters, digits and single hyphens (max 64)`);
  if (!description || description.length > 1024) fail(`plugin/skills/${dir}/SKILL.md: description must be 1 to 1024 characters`);
  if (HOSTING_VENDOR.test(text)) fail(`plugin/skills/${dir}/SKILL.md: names a hosting vendor`);
}

if (errors.length) {
  for (const e of errors) console.error(`::error::${e}`);
  process.exit(1);
}
console.log(`Agent packages OK: ${NAME} ${claude.version}, ${skills.length} skills (${skills.join(", ")}).`);
