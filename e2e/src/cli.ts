#!/usr/bin/env node
/** `npx @quietrobot/e2e template [name]`: builds the e2e template in your organization (QR_API_KEY). */
import { buildTemplate } from "./template.js";
import { TEMPLATE_DOCKERFILE } from "./dockerfile.js";

const [cmd, name] = process.argv.slice(2);
if (cmd === "template") {
  try {
    const t = await buildTemplate({ name, log: (l) => console.log(l) });
    console.log(`Template ${t.name} is ready.`);
  } catch (e) {
    console.error(e instanceof Error ? e.message : String(e));
    process.exit(1);
  }
} else if (cmd === "dockerfile") {
  process.stdout.write(TEMPLATE_DOCKERFILE + "\n");
} else {
  console.error("usage: quietrobot-e2e template [name]   build the e2e template in your organization (needs QR_API_KEY)\n       quietrobot-e2e dockerfile        print its Dockerfile");
  process.exit(2);
}
