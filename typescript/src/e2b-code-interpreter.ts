/**
 * @e2b/code-interpreter's Sandbox, on our code-interpreter template. Switch with one line:
 *
 *   - import { Sandbox } from "@e2b/code-interpreter";
 *   + import { Sandbox } from "@quietrobot/sandboxes/e2b-code-interpreter";
 *
 * The same as "@quietrobot/sandboxes/e2b", but a sandbox with no template named starts with NumPy, pandas and
 * Matplotlib, as E2B's does.
 */

import { Sandbox as BaseSandbox } from "./e2b.js";

export * from "./e2b.js";

export class Sandbox extends BaseSandbox {
  protected static override readonly defaultTemplate: string | undefined = "code-interpreter";
}

export default Sandbox;
