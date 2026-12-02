# Coding agent

Claude works on a copy of your repository inside a Quiet Robot sandbox and
hands back a patch. Your files are never touched, the sandbox only reaches
package registries, and your policy decides which commands need a person's OK.

```sh
npm install
export QR_API_KEY=qr_live_...        # Dashboard → API keys
export ANTHROPIC_API_KEY=sk-ant-...
npm start -- ../my-repo "Fix the failing test in utils"
git -C ../my-repo apply "$PWD/agent.patch"
```

What it does, in `agent.ts`:

1. Starts a sandbox with network access limited to npm, PyPI and GitHub.
2. Copies the folder in (skipping `.git`, `node_modules` and build output) and
   commits it, so the patch is exactly the agent's changes.
3. Runs Claude with three tools, `run_command`, `read_file` and `write_file`,
   until it is done. A command your rules hold waits for approval in the
   dashboard; a denied one goes back to Claude as "denied".
4. Writes `git diff` to `agent.patch` and destroys the sandbox.

Change the `egress` rules in `agent.ts` for what your project needs, or leave
them out to use your organization's default.
