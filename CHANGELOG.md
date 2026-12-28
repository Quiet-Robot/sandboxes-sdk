# Changelog

The TypeScript SDK, MCP server, agent adapters, Python SDK and `qr` CLI ship together at one version.

**Changed** and **Removed** say what may need a change in your code. Names are TypeScript's; Python uses the same names in
`snake_case`. How to use each feature is in the [docs](https://quietrobot.ai/docs/sandboxes).

## Unreleased

- New: try one project several ways and keep the best. `tries.start(sandboxId, { task, ways })` copies the project in a `t3-code` or
  `coding-agent` sandbox into 2 to 5 new sandboxes with Claude Code or Codex at work in each; `tries.wait()` and `tries.get()` show what each one made;
  `tries.keep(id, way)` brings one into the project and deletes the copies. Also `qr try` and the MCP tools `try_ways`, `check_try` and
  `finish_try`.
- New: the `t3-code` template: T3 Code with Claude Code and Codex, where each agent gets a screen of its own. `sandbox.openScreens()`,
  `qr screens` and the MCP tool `open_screens` open a page that shows them all, where you can take one over.
- Fixed: `qr approvals preview` and `qr exec --preview` show control characters in a preview's notes as text, as they do in file names.
- Fixed: `qr code` with a file it can't read says so in one line, not a Python traceback.

## 0.12.0

- New: a private network between your sandboxes. Start them with the same `privateNetwork: { name: "shop", host: "db", ports: [5432] }`
  and they connect to each other by name, at `db.internal:5432`. Also `setPrivateNetwork()`, `privateNetworks()`, `qr private-network`,
  and `privateNetwork` in the MCP tool `create_sandbox`.
- New: `sandbox.openT3Code()`, `qr t3` and the MCP tool `open_t3_code` open T3 Code, with Claude Code and Codex, in a `coding-agent`
  sandbox. The link pairs once, within an hour. Treat it as a secret.

## 0.11.0

- New: SSH into a sandbox, with `scp`, `sftp`, `rsync`, port forwarding and editors that connect over SSH: `sandbox.ssh.create()`,
  `list()` and `revoke()`, and `qr ssh-access`. Needs a card on file, and a sandbox started after this release. Not open yet:
  until it is, a call answers `not_available`.
- **Changed:** `qr ssh` runs your own `ssh`, so its options work (`qr ssh sbx_123 -L 3000:localhost:3000`). It was another name
  for `qr shell`, which it still opens where SSH isn't available.
- New: open a shared port on your own domain: `domains.add("demo.example.com", { sandboxId, port })`, then `verify()` once its DNS
  record is set. `domains.point()` moves it to another sandbox at once, with no DNS change. In Python `add_domain()`,
  `verify_domain()` and `point_domain()`; in the CLI `qr domains`; the MCP tools `list_domains` and `connect_domain`.
  Needs a card on file. Open since December 27, 2026.
- New: templates from private images. Save a login with `registries.add({ address, username, password })` (in Python
  `add_registry()`) or `qr registries add`, then name the image in a Dockerfile, or pass `image` to `createTemplate()` or
  `qr build NAME --image` to use it as it is. It works with GitHub, Docker Hub, GitLab, Google and Amazon ECR, and any registry
  that takes a username and a password over HTTPS. The password never enters the build.
- New: disk snapshots. `sbx.snapshot("tools", { disk: true })`, `qr snapshot ID --disk` or `disk` on the MCP tool `snapshot_sandbox`
  saves a sandbox's whole disk (system packages, `/opt` and every folder), without its memory. `create({ snapshotId })` starts new
  sandboxes from it, at any size; leave out `template` and `region`. It is kept until you delete it, at most 20 per organization.
  A sandbox started from one can't be forked or resized: save its disk and start from that. Saving one answers
  `disk_snapshots_unavailable` until it is on for your organization.
- New: choose how long a pause keeps a persistent sandbox's whole machine (memory, running programs, everything on its disk) before
  only its files are kept: up to a year, or until you delete it, on a paid plan. `keepMachineSec` when you create one,
  `sandbox.keepMachine(sec)` later, `qr create --keep-machine 30d`, `qr keep-machine` and the MCP tool `keep_machine`.
  `storage.machineUntil` says when a paused one keeps only its files. The default stays a day (an hour on Free).
- **Changed:** a Playground run that reaches a limit (budget, time or loops) pauses with its work kept, instead of ending. Its status
  is `paused` and `paused` says why. `runs.continue()` (`runs.continue_()` in Python), `qr run continue` and the MCP tool
  `continue_run` let it go on where it was, with a higher limit. `runs.wait()` returns a paused run. For the old behavior set
  `atLimit: "stop"` in `guards`. A limit already at its maximum still stops the run, and a paused run is stopped after 30 days.
- New: `guards.dayUsd`, the most a run may spend in one day. A run also pauses when an agent or a loop keeps repeating itself. New
  webhook events: `run.paused`, `run.continued` and `run.budget_warning` (at 50% and 80% of the budget).
- New: a Playground agent step can take up to 1,000 turns (`maxTurns`, still 12 by default). A conversation that grows past 200 KB is
  summarized and the agent goes on, where the step used to fail; that turn has `summary: true`. `runs.get()` lists an agent step's
  latest 40 turns, and `turnCount` says how many there were.
- New: a command in a `run`, `code`, `branch` or `agent` step may take as long as its run (`timeoutMs`), where 10 minutes was the most.
- Fix: `qr run activity` and `qr run rerun` follow and rerun a flow run, instead of starting a sandbox with those words as its command.
- New: Agent Preview, on Pro: see what a command would change before a person approves it. `sandbox.previewCommand()` tries a command on
  a copy of the sandbox, says which files it created, changed and deleted there, and leaves the command waiting. `previewExecution()`
  does it for one that already waits. In Python `preview_command()` and `preview_execution()`, `qr exec ID --preview -- CMD`,
  `qr approvals preview`, and the MCP tool `preview_command`.
- New: `trace()`, `qr trace` and `get_trace` can carry what an agent did inside a command, from Claude Code and any program that uses
  OpenTelemetry: its AI calls, its tool calls, and `kind: "span"` with `attributes` for the rest. Still being tested, so don't build
  on it yet: we'll add it to the docs when it's ready.
- New: alerts in a Slack channel, on Pro and up: `updateSettings({ slack: { url } })` with a Slack incoming webhook,
  `qr alerts --slack on`, or `slack` in the MCP tool `alert_settings`. `events` picks what goes there: `problem`, `paused`,
  `answer` and `finished`.
- New: `sudo: "keep"` on commands and terminals. Like `"auto"`, and what the command leaves running goes on using `sudo` after it ends,
  also in a session of its own, until the sandbox stops: for a coding agent, a terminal server or a setup script. In the CLI:
  `qr exec --sudo-keep` and `qr shell --sudo-keep`. Your approval rules on `sudo` still decide.
- New: a Playground run's timeline (`trace()`, `qr trace`, the MCP tool `get_trace`) has its AI calls with their model, tokens and
  cost, its tool calls, and the time it waited for a person or to try again. `run` adds how long it worked and waited, and what it cost.
  A long timeline comes in parts: pass its `next` back as `before` (`qr trace --before`) for what came earlier.
- New: one search over sandboxes, Playground runs and GitHub jobs: `logs.searchAll()` (in Python `search_all_logs()`),
  `qr search-logs --in all`, and `source` on the MCP tool `search_logs`.
- New: `githubRunners.jobs()` finds jobs by name (`q`), keeps only failed ones (`failed`) and goes further back (`before`). In the
  CLI: `qr runners jobs --find`, `--failed` and `--before`. The MCP tool `github_runners_report` takes `q` and `failed`.
- New: search the logs of your GitHub jobs across every repository: `githubRunners.searchLogs("ECONNREFUSED")`, `qr runners search-logs`
  and the MCP tool `github_runners_search_logs`. Turn on `saveLogs` for a runner connection first.
- New: alerts about Playground runs that need a look: no progress, one step failing again and again, or a cost far above what the
  flow's runs usually have. `alerts.list()`, `mute()`, `unmute()`, `settings()` and `updateSettings()` (in Python `alerts()`,
  `mute_alert()`, `unmute_alert()`, `alert_settings()` and `update_alert_settings()`), `qr alerts`, the MCP tools `list_alerts`,
  `mute_alert` and `alert_settings`, and the webhook events `run.alert` and `run.alert_cleared`. An alert never stops a run.
  The checks are on Pro and up; below it a check reads as off, and changing one answers 403.

## 0.10.0

- New: a Playground run whose sandbox is lost goes on in another, from its last checkpoint. `runs.get()` lists them as
  `recovered`. A `run` or `code` step takes `runOnce: true` when it must never happen twice: it then fails instead of running again.
- **Changed:** San Jose (`us-sanjose`) is available on request: ask support@quietrobot.ai. Until we turn it on for your organization,
  a new sandbox that names it is refused with a 400 that says so. One already there still wakes, forks and resizes there.
- New: show and steer flow runs in your own app over [AG-UI](https://docs.ag-ui.com). `flows.agUi(id)` and `runs.agUi(id)` give an
  AG-UI client the address and headers to connect with, from your server.
- On Pay as you go and up, a paused sandbox is kept until you delete it, and paused sandboxes can hold 200 GB together. One that was
  already paused with an end date keeps that date; resume it and pause it again to keep it for good. On Free it is still 1 day and 10 GB.
- New: support requests take the topic "A region or higher limits" (`contactSupport`, `qr support new --topic`, the MCP tool
  `contact_support`).
- **Changed:** `fork()` is typed to give `snapshot` as null (`None`) unless you name one with `snapshotId`. TypeScript code that reads
  `fork.snapshot.id` without a check no longer compiles.
- **Changed:** GitHub runner jobs on `quietrobot` run on Ubuntu 26.04, as `ubuntu-latest` does. For Ubuntu 24.04, use
  `quietrobot-full`.
- **Changed:** every CPU type, size and disk is open to every organization, Free included: Performance CPUs and sizes over
  2 vCPU no longer wait for a card or for funds. Without a card, one sandbox or runner runs at a time.
- **Changed:** the small runner image is retired. `quietrobot-slim` and the template `github-runner-slim` still work and mean
  `quietrobot` and `github-runner`, which have Docker.
- New: `browserLook({ screenshot: true })` adds a picture of what is on the screen, for charts, maps and images, with password,
  card and code fields blacked out. In the CLI: `qr browser-look ID --screenshot page.jpg`. The MCP tool `browser_look` takes it too.
- The Agent Browser reads and acts on more pages: scrolling a long page shows the part on the screen, a click that opens a new
  tab goes on there (`back` returns), `press` takes keys held together (`Control+a`, `Shift+Tab`) and single characters, and
  `select` works on a site's own drop-downs. These need a sandbox started after this release.
- New: a runner connection's cache says how often it helped in the last 30 days: `use` in `githubRunners.cache()` and in
  `qr runners cache`, for Docker builds and for Actions caches.
- The `coding-agent` template has Claude Code, Codex and T3 Code preinstalled.
- Fixes for the E2B layers (`PATH` for `root` and other users) and the GitHub Action's agent example.
- GitHub runners have an Ultra size: `runs-on: quietrobot-ultra`, 4 vCPUs and 16 GB at $0.010 a minute. The runners setup
  (`qr runners setup`, `githubRunners.setup()`, `github_runners.setup()`) takes `ultra-4`. `quietrobot-ultra-disk32gb` is
  the same runner, and at least a 32 GB disk if the job has to run on performance CPUs instead.
- GitHub runner jobs can use `/dev/kvm`, for the Android emulator, QEMU and other virtual machines: `runs-on: quietrobot-kvm`,
  or `-2cpu`, `-4cpu` or `-8cpu`, at the price of performance CPUs.
- On Pro and up, `metrics(hours)` goes back 30 days (720 hours). Free and Pay as you go go back 7 days.
- Sending activity to an OpenTelemetry tool is on Pro and up. `telemetryExport.get()` says `available: false` when your plan
  doesn't send it.
- New: `exportAudit()` gives every event of the audit log, past the 1,000 of one page, and `audit()` takes `from` and `to`. In the
  CLI: `qr audit --all --from TIME --to TIME --json`.
- `qr approvals` shows a held command in full.

## 0.9.0

- **Changed:** `destroy()` saves a sandbox's volumes first, and is refused (`files_unreadable`, `volume_save_failed`) when they
  can't be saved. A refused sandbox keeps running until its time limit, so check for the error in cleanup code. To destroy
  it either way, pass `discardVolumeChanges` (`qr rm --discard-volume-changes`).
- **Removed:** the templates `fullstack-js`, `rust`, `agent-frameworks` and `documents`. Use `coding-agent` in place of `rust`,
  and `base` in place of the others, also in a Dockerfile that builds on one of them.
- **Changed:** in the E2B layers, `git.remoteGet()` leaves out a saved user name and password, and `git.push()` and `git.pull()`
  take one branch's name: `":main"`, `"a:b"` and `"+main"` are refused.
- **Changed:** in the E2B layers, `getHost()` leaves a port that is already shared as it is, so a private port stays private.
- **Changed:** in the E2B desktop layer, `stream.start()` with a password fails if the old stream is still up or another program
  uses port 5900.
- **Changed:** `base` on a template build is null when the template starts from a public image. `image` names it.
- New: `Template` in the E2B layers, and `files`, `start` and a default size on `createTemplate`. Templates can start from any
  public Linux image.
- New: `qr.logs.search()` and `qr.logs.trace()`, `qr.telemetryExport`, and recorded hosts for GitHub runners.
- `@quietrobot/sandboxes-ai/computesdk` works with ComputeSDK 4.1.40 and later.

## 0.8.0

- **Changed:** in the E2B layers, an unknown template name is a `TemplateNotFoundError` (Python: `TemplateNotFoundException`),
  `user: "root"` runs with `sudo` (your approval rules on `sudo` apply), `Sandbox.list()` gives a paginator, and `allowPublicTraffic` can't be false: share a port
  with `exposePort(port, "private")` instead. A script or file call that got no answer is now an error.
- **Changed:** the first Python cell after the upgrade starts a fresh kernel, so variables set by an older version aren't seen.
- **Changed:** the MCP tool `github_runners_report` leaves out each job's steps. `github_runners_job` has them.
- New: `sandbox.tokens`, short-lived tokens for a web page, and `@quietrobot/sandboxes/browser` to use them.
- New: E2B code interpreter and desktop layers, `AsyncSandboxes` in Python, `files.link()`, named contexts for Python cells, and
  `sudo: "auto"` on commands.

## 0.7.0

- **Changed:** `resize` is refused with `busy` while a command runs (`stopRunning` goes ahead) and with `not_supported` for a
  sandbox with volumes.
- **Changed:** a sandbox that names a region always runs there. `na-east`, the default, runs in Quebec or Virginia.
- **Changed:** a Python cell past its time limit is stopped with a `TimeoutError`, and waiting for a template rebuild waits for the
  new build and raises `build_failed` when it fails.
- **Changed:** the MCP tool `list_sandboxes` answers `more` in place of `shown` and `total`.
- **Removed:** dollar limits on a secret. Use `requests`.
- The free plan is now a $1 trial. Its id in the API (`free`) is the same.
- New: `network` on a command's result says which sites were blocked. More Agent Browser actions, build output while a template
  builds, and filters on `list()`.

## 0.6.0

- **Removed:** learn mode for network rules (`learnEgress`, `learnedEgress`, `applyLearnedEgress`, `stopLearningEgress`, `qr learn`).
  Start on an allow list and add the hosts the audit log shows as blocked with `setEgress`.
- **Removed:** the templates `go`, `mcp-toolbox` and `reverse-engineering`. Use `base`, `browser-agent` or `coding-agent`.
- **Changed:** folder uploads leave out files that commonly hold secrets, such as `.env` and private keys. `--include-secrets` copies
  them too.
- **Changed:** the API address must start with `https://`, except for `localhost`. `QR_ALLOW_INSECURE_HTTP=1` allows `http://`.
- **Changed:** more MCP tools are marked destructive, so some clients ask before running them.
- New: `sandbox.solveCaptcha()` with your own solver account.

## 0.5.2

- A rewritten `templates/browser-agent/` starter.

## 0.5.1

- New: `sandbox.fillCard()`, browser purchases a person approves (`requestPurchase`, `browserBudget`), `browserIdentity()`,
  `humanize(page)`, and `qr logins vault --from-1password`.

## 0.5.0

- **Changed:** a sandbox made through the ComputeSDK provider is ephemeral by default. Ask for a saved one with `durable: true`.
- **Changed:** in the ComputeSDK provider, a command an approval rule holds fails at once. `waitForApproval: true` waits for a person.
- New: `idempotencyKey` for safe retries, `diskGb` for a bigger disk, `timeoutSec: 0` for no time limit, the `ubuntu` template and
  `contactSupport()`.
- New: the `managed-agents-quietrobot` package for Claude Managed Agents.
- New for Playground flows: YAML files, agents and the Library, questions for a person, values, agent memory, rerun from a step,
  backup models, `waitForAll`, flows as steps, helper agents and skills.

## 0.4.1

- Fixed: `qr` on macOS failed every call with a certificate error. `qr` and the Python client now trust the operating system's
  certificates. `SSL_CERT_FILE` and `SSL_CERT_DIR` still win when set.

## 0.4.0

- **Changed:** memory starts at 1 GB, in multiples of 256 MB. Less is raised to 1 GB.
- **Changed:** `flows.validate` refuses Merge steps that wait on each other in a circle.
- New: GitHub runner jobs, savings and the GitHub App (`qr runners`), `qr.runs.activity()`, and sandbox settings, setup forms and
  more step kinds for Playground flows.

## 0.3.3

- **Changed:** a `browser-agent` sandbox starts in Chrome mode. For the light build, pass `browser: { mode: "light" }`.
- New: `qr.createMany()` and `qr.destroyMany()`, `retryAfter` on errors, and error flows, app connections, and form, email and Slack
  triggers for Playground flows.

## 0.3.2

- New: `sandbox.check()`, a health check.

## 0.3.1

- New for the Agent Browser: saved logins, Chrome mode, your own proxies, a signed agent identity, and `askForHelp()` for a person
  to step in.
- New: `sandbox.openEditor()` and the `code-editor` template.

## 0.3.0

- **Changed:** the default size is 1 vCPU and 2 GB, and `qr create` takes your organization's default network.
- New: Agent Playground flows, runs, triggers and recipes; channels; `clone()`; GitHub Actions runner pools; rules and budgets for
  keys; usage and storage reports; `qr login`, and `npx @quietrobot/cli`.
- Fixed: `qr.audit()` in Python.
