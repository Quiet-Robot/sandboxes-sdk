/**
 * `@quietrobot/e2e`: `quietrobot()`, a browser provider that leases headless
 * Chromium from Quiet Robot Sandboxes for `@e2e-dev/web`, and the "e2e"
 * sandbox template it boots.
 */
export { quietrobot, CDP_PORT, DOWNLOADS_DIR, TOKEN_HEADER, PROVIDER_TAG } from "./provider.js";
export type { QuietRobotBrowserOptions } from "./provider.js";
export { TEMPLATE_NAME, TEMPLATE_DOCKERFILE } from "./dockerfile.js";
export { buildTemplate } from "./template.js";
