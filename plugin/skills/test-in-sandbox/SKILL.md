---
name: test-in-sandbox
description: Run a project's install, build and tests in a clean Quiet Robot sandbox and report the results. Use when asked to check that code works on a fresh machine, reproduce a CI failure, try an unfamiliar repository safely, or run tests without touching the user's machine.
license: Apache-2.0
metadata:
  homepage: https://quietrobot.ai/sandboxes
---

# Test in a clean sandbox

Read the `sandboxes` skill first if you haven't: it covers the tools, the
network rules and what to do when a command waits for approval.

## 1. Work out what to run

Before starting anything, read the project's own instructions: `README`,
`CONTRIBUTING`, `AGENTS.md`, the CI workflow (`.github/workflows/*.yml`),
`package.json` scripts, `pyproject.toml`, `Makefile`, `go.mod`, `Cargo.toml`.
Use the exact commands CI uses when there are any. Note the language version
CI pins.

## 2. Start the right sandbox

- Template: `base` for Node.js and Python, `coding-agent` when
  something has to compile (for Rust, see below), `postgres` when the tests
  need a database, `browser` for Playwright or Cypress suites, otherwise
  `base`. Check `list_templates` if unsure.
- Egress: `allowlist` with only what the install needs. Common sets:
  - git: `github.com`, `codeload.github.com`
  - npm: `registry.npmjs.org`
  - Python: `pypi.org`, `files.pythonhosted.org`
  - Go: `proxy.golang.org`, `sum.golang.org`
  - Rust: `sh.rustup.rs`, `static.rust-lang.org`, `crates.io`, `index.crates.io`,
    `static.crates.io`
- Rust: install it with
  `curl -fsSL https://sh.rustup.rs | sh -s -- -y && mkdir -p ~/.local/bin && ln -sf ~/.cargo/bin/* ~/.local/bin/`
  (the links put `cargo` on the PATH every command gets).
- Size: 2 vCPUs and 4096 MB is a good start for builds; ask for more only if
  the build runs out of memory.

## 3. Get the code in

- A public repository or a pushed branch: `git clone --depth 1 --branch <branch> <url> app`
  in the sandbox (allow the git host).
- Local, unpushed changes with the `qr` command line: `qr cp . <id>:app`
  (skip `node_modules`, `.venv`, build output).
- Local changes with only MCP tools: `write_file` the changed files over a
  clone of the base branch. Say so if there are too many files to copy this
  way, and suggest pushing a branch.

Never copy `.env` files, keys or credentials into the sandbox.

## 4. Run it

1. Install dependencies. Run long installs with `background: true` and poll
   `get_command`, so the call doesn't time out.
2. `snapshot_sandbox` once dependencies are in, named like `deps-installed`.
   Later runs can start from it (`snapshotId`) or `rewind_sandbox` back to it.
3. Build, then run the tests the way CI does. Set `CI=1`.
4. On a failure, re-run only the failing tests with more output (for example
   `-k name -vv`, `--testNamePattern`, `-run Name -v`) before reporting.

## 5. Report

Lead with the result: passed, or how many failed. Then give, for each
failure, the test name, the key lines of output and your best reading of the
cause, and say whether it also looks like it would fail on the user's
machine or is specific to a clean environment (a missing system package, an
unpinned version, a test that needs the network). List the exact commands you
ran, so the user can repeat them.

Destroy the sandbox when done, unless the user wants to keep investigating;
then pause it and give them its id.
