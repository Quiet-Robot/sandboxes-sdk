# Contributing to Quiet Robot Sandboxes SDKs

Thanks for helping. This repository is licensed under the Apache License 2.0
([LICENSE](LICENSE)); `n8n/` is under the MIT License
([n8n/LICENSE.md](n8n/LICENSE.md)).

## Setup

Node 22 and Python 3.12 match `.github/workflows/check.yml`. Unit checks do not
need a `QR_API_KEY`:

```bash
scripts/check-sdk-release.sh
scripts/sync-kernel.sh --check
node scripts/check-agent-packages.mjs

npm ci
npm run build
npm test -w typescript
npm test -w mcp
npm test -w ai
npm test -w e2e
npm test -w cli-npm

sh -n install/install.sh
bash -n action/run.sh
python3 scripts/cli-reference.py > /dev/null
python3 -m unittest discover -s examples/cross-chain-arb-scanner -p "test_chain.py" -v
PYTHONPATH=python/src python3 -m unittest discover -s examples/ten-coding-agents -p "test_ten_agents.py" -v
for f in examples/ten-coding-agents/*.sh; do bash -n "$f"; done
```

When you touch `python/`, `langgraph/`, or `managed-agents/`, install `build`,
`twine`, and `pytest` in a virtual environment, build and install the wheels for
all three packages (`python -m build <folder>` and `twine check --strict`), and
run `pytest -q python/tests langgraph/tests managed-agents/tests` (see
`.github/workflows/check.yml`). When you touch `n8n/`, run
`npm ci && npm run lint && npm run build && npm test` inside `n8n/`. Live tests
under `tests/` need `QR_API_KEY` and create real sandboxes.

## Ground rules

* **Keep the TypeScript and Python SDKs in step.** New API methods, options, and
  CLI or MCP surfaces belong in both SDKs unless one language does not apply.
* **One kernel copy.** Edit `python/src/quietrobot_sandboxes/_kernel.py` and run
  `scripts/sync-kernel.sh` to update `typescript/src/kernel.ts`. Never edit the
  generated file by hand.
* **One Python client.** `aio.py`, the async client, is written from `client.py`:
  after a change there run `python3 scripts/async-client.py`. The tests fail when
  it is out of date.
* **Leave release versions alone in feature changes.** The TypeScript, Python,
  MCP, `ai`, and `cli-npm` packages share one version, set at release time with
  `scripts/set-sdk-version.sh`; the default API address is set with
  `scripts/set-sdk-base-url.sh`. `langgraph`, `managed-agents`, and `n8n`
  carry their own release versions; `e2e` is not published to npm.
* No secrets, API keys, personal addresses, or customer data in code, tests,
  examples, or commit messages.

## Branches

* **`main`** is the only long-lived branch and the default branch on GitHub.
  Nobody pushes to it directly: it changes only by export from the repository
  `sandboxes-sdk` is developed in. Each export opens a pull request from
  `copybara/sandboxes-sdk`, and a maintainer fast-forwards `main` to that
  branch, with no squash and no merge commit, so each commit keeps its
  `GitOrigin-RevId` trailer for the next export.
* **No direct feature branches here.** Pull requests from branches pushed
  directly to `Quiet-Robot/sandboxes-sdk` (other than `copybara/sandboxes-sdk`)
  fail `check` and are not merged here. Maintainers make changes in the
  repository this one is exported from and run the export; contributors open
  pull requests from a fork.
* **Working branches** in your fork come off the latest `main` and are named
  `<type>/<short-description>` in lowercase with hyphens, for example
  `feat/stream-timeout`, `fix/retry-header`, `docs/quickstart`. `<type>` is one
  of the commit types listed under Commits.
* One topic per branch. Keep it short-lived and delete it once the pull request
  is closed.
* Never force-push or delete a branch someone else is working on.

## Pull requests

* Fork `Quiet-Robot/sandboxes-sdk`, push your branch to your fork, and open a
  pull request into `main` of `Quiet-Robot/sandboxes-sdk`. Its title becomes the
  commit subject, so write it as one (see Commits), for example
  `fix(python): retry 502 responses on idempotent calls`.
* One topic per pull request. Split unrelated work, such as a refactor and a bug
  fix, into separate pull requests. Tests go with the code they cover. A tiny
  cleanup in lines you already touch, such as a variable name, is fine.
* Keep it small enough to review in one sitting. A draft pull request is fine
  for work in progress.
* Describe what changed, why, and how you checked it. All checks in
  `.github/workflows/check.yml` must pass.
* Write the title, description, commit messages, and code comments in short
  plain words that describe what the code changes. Reread them before asking for
  review.
* Pull requests from forks are not merged on GitHub here. A maintainer imports
  an accepted pull request into the repository this one is exported from,
  keeping you as the commit author; it arrives on `main` here with the next
  export, and the pull request is closed with a link to the exported commit.

## Commits

* Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/):
  `type(scope): summary`, for example
  `feat(mcp): add timeout option to run_command`.
  * Type, one of:
    * `feat` something new
    * `fix` a bug fix
    * `docs` documentation only
    * `test` tests only
    * `refactor` tidier code, same behavior
    * `perf` faster code, same behavior
    * `style` formatting only, no behavior change
    * `build` how packages are built or bundled
    * `ci` the GitHub workflows
    * `chore` other upkeep, such as dependency updates
    * `revert` undoes an earlier commit
  * Scope, one of these, or none when none fits:
    * `typescript`, `python`, `mcp`, `ai`, `e2e`, `n8n` the package of that name
    * `cli` the `qr` command line (`python/` and `cli-npm/`)
    * `langgraph`, `managed-agents` the Python integration of that name
    * `plugin` the agent plugin and skills (`plugin/` and marketplace manifests)
    * `action`, `runners`, `install`, `examples` the folder of that name
    * `deps` dependency updates
  * Summary: imperative, starts with a lowercase letter, no period. Keep the
    whole line within 72 characters.
* Add a body only when the why isn't obvious: a blank line, then a few plain
  sentences.

## License

Contributions are accepted under the repository's license: Apache License 2.0
(section 5 of [LICENSE](LICENSE)), or the MIT License
([n8n/LICENSE.md](n8n/LICENSE.md)) for changes under `n8n/`.

## Reporting a security problem

Please don't open a public issue or pull request. Email **hello@quietrobot.ai**
with "Security" in the subject, or use GitHub's private vulnerability reporting
on this repository (the **Security** tab, then **Report a vulnerability**) if it
is turned on.
