# Changelog

The TypeScript SDK, MCP server, agent adapters, Python SDK and `qr` CLI ship together at one version.

## Unreleased

- E2B layers: commands and a template's start command run as `root` (`user: "root"`) or another user now see the template's
  `PATH`, after the system's folders. Tools a Dockerfile puts in a folder of their own, such as `/root/.cargo/bin`, weren't found.
- `fork()` is typed and described as it answers: `snapshot` is null (`None`) unless you name one with `snapshotId`
  (`snapshot_id`). TypeScript code that reads `fork.snapshot.id` without a check no longer compiles; it threw before.
- The GitHub Action's agent example commits a starting point first. The sandbox's copy has no `.git`, so `git diff` failed.
- `examples/ten-coding-agents` uses the Claude Code, Codex and T3 Code of the `coding-agent` template when it has them, and
  installs only what is missing.
- The `coding-agent` template has Claude Code, Codex and T3 Code preinstalled. They use the API keys you pass as secrets with
  nothing to set. `qr-agents install claude` still works; `qr-agents update claude codex` gets the newest versions.

## 0.9.0

A minor release, because `destroy()` can now refuse a sandbox whose volumes can't be saved, four templates are archived, and the E2B layers' git calls changed two behaviors. Each is marked **Changed** below. Everything else is additive or fixes a wrong answer.

### Volumes
- **Changed:** `destroy()` saves a sandbox's volumes first, and is refused when they can't be saved (`files_unreadable`,
  `volume_save_failed`), where it used to lose the changes. `discardVolumeChanges` (`discard_volume_changes`,
  `qr rm --discard-volume-changes`, and on the MCP tool `destroy_sandbox`) destroys it either way. Cleanup code that
  ignores errors, Python's `with` included, leaves a refused sandbox running until its time limit, where it is paused.

### Four templates archived
- **Changed:** `fullstack-js`, `rust`, `agent-frameworks` and `documents` are no longer offered. Starting one, or building on
  `quietrobot/<one of them>`, answers with an error that names what to use instead: `coding-agent` for `rust`, `base` for
  the other three. They are gone from the `OfficialTemplate` type, from `list_templates` and from the n8n node.

### Agent adapters
- `@quietrobot/sandboxes-ai/computesdk` works with ComputeSDK 4.1.40 and later, which refused it ("extendLifetime needs getExpiresAt").
  A sandbox now says when it ends with `getExpiresAt()`, null when it has no time limit.

### Examples
- `examples/ten-coding-agents` sets up one sandbox with T3 Code, Claude Code and Codex, forks it for up to ten agents,
  and opens each one through your tailnet or a private link.

### Templates
- `Template` in the E2B layers builds a template from Python or TypeScript, as in E2B: `Template.build`,
  `buildInBackground` (`build_in_background`), copied files, a start command and a ready check.
- `createTemplate` and `rebuildTemplate` (`create_template`, `rebuild_template`) take `files`, a folder the Dockerfile
  copies from, and `start`, what every new sandbox runs. `createTemplate` and `updateTemplate` take a default size.
- A template can start from any public Linux image. For one that does, `base` is null and `image` names it.
- `qr template-build` takes `--files`, `--start`, `--port`, `--ready`, `--start-in`, `--cpus`, `--memory` and `--e2b`.
- MCP tools `build_template` and `check_template`.

### Memory snapshots
- `sbx.snapshot(name, { memory: true })` saves a running sandbox with its memory and programs, and
  `qr.startSnapshot(id, { count })` starts up to 100 running copies of it within 7 days, also after the original is gone.
  Python: `snapshot(memory=True)` and `start_snapshot`; `qr snapshot --memory` and `qr start-snapshot`; MCP: `memory` on
  `snapshot_sandbox`, and `start_snapshot`. It is being opened to organizations step by step.

### Logs and timelines
- `qr.logs.search()` (`search_logs()`, `qr search-logs`) searches what happened in every sandbox: by words, sandbox,
  time, or only what failed. `qr.logs.trace(id)` (`trace()`, `qr trace`) lays one sandbox or Playground run out in time.
- MCP tools `search_logs` and `get_trace`, so an agent can find why something failed.
- They work with a "Logs only" API key, which can do nothing else.

### OpenTelemetry
- `qr.telemetryExport.get()` and `.test()` (`telemetry_export()`, `test_telemetry_export()`) read and test the
  OpenTelemetry address your sandbox activity is sent to.

### GitHub Actions runners
- `qr.githubRunners.recordedHosts()` and `keepRecordedHosts()` (`recorded_hosts()`, `keep_recorded_hosts()`) list the hosts
  a runner connection's jobs reached, and keep the ones that block should allow on a restricted connection.
- MCP tools `github_runners_recorded_hosts` and `github_runners_keep_recorded_hosts`.

### Moving from E2B
- `get_host()` / `getHost()` leaves a port that is already shared as it is. It used to make a private one public, and end
  its private links, when another program or an earlier connection had shared it.
- **Changed:** `sandbox.git.remote_get()` / `remoteGet()` gives an http(s) address without the user name and password
  saved in it, so they aren't in the command's kept output. `push()` and `pull()` with a login no longer print them either.
- **Changed:** `sandbox.git.push()` and `pull()` take one branch's name. `":main"`, which git reads as
  "delete main", `"a:b"` and `"+main"` are refused.
- `desktop.stream.start()` with a password sends it beside the command, not in it. It fails if the old stream is still
  up, or another program uses port 5900. On a port you made private it stays private: use its share link.

## 0.8.0

A minor release, because the E2B layers changed three behaviors and the first Python cell after the upgrade starts a fresh kernel. Each is marked **Changed** below. Everything else is additive or fixes a wrong answer.

### A terminal in your own web page
- `sandbox.tokens` (Python `sbx.tokens`, `qr token`) makes a token for one sandbox that a web page can hold in place of
  your API key: `create`, `list`, `extend`, `revoke`. It allows only what you name (a terminal, files, a command's
  output), only on pages of the sites you name, for 15 minutes unless you say and 24 hours at most.
- `@quietrobot/sandboxes/browser` is a small client for the page: `openTerminal`, `followOutput` and `files`.

### Moving from E2B
- The E2B layers (`quietrobot_sandboxes.e2b`, `@quietrobot/sandboxes/e2b`) run real E2B programs with only the import
  changed: E2B's error names, `AsyncSandbox`, network and lifecycle options, users, terminals, file details, folder
  watching, snapshots and other script languages. The readmes list what they cover.
- `quietrobot_sandboxes.e2b_code_interpreter` and `@quietrobot/sandboxes/e2b-code-interpreter` stand in for E2B's code
  interpreter packages, and `e2b_desktop` / `e2b-desktop` for its desktop ones.
- **Changed:** a template name the layer doesn't know is an error, a `TemplateNotFoundException`. It used to start the
  standard template. Your own templates work by name.
- **Changed:** `user: "root"` runs the command or file call with `sudo`, which an approval rule on `sudo` sees.
- **Changed:** `Sandbox.list()` gives a paginator, as E2B's does: `has_next` / `hasNext` and `next_items()` / `nextItems()`.
- `network.allow_public_traffic` / `allowPublicTraffic` can't be false: share each port with `expose_port(port, "private")` /
  `exposePort(port, "private")` instead.
- A script or file call that the sandbox never answered is an error. It used to look like a success.
- The layers also have code contexts, `sandbox.git`, `fork()`, and signed file links (`download_url` / `downloadUrl`,
  `upload_url` / `uploadUrl`).
- `files.link(path)`, `qr file-link` and the MCP tool `share_file` make a link that downloads or uploads one file
  without a key. Making one needs a card on file.

### Python
- `AsyncSandboxes` has the calls of `Sandboxes` to await.

### Python cells (`runCode`, `run_code`, the MCP tool `run_code`)
- A cell takes what notebooks do: `!command`, `x = !command`, `%pip`, `%%time`, `await` outside a function, and code
  indented as a whole.
- `restartCode()` (`restart_code()`) also ends what `!command` lines started.
- The Python agent tools return the value of the cell's last expression as the result, and what `display()` showed as
  `displayed`.
- Contexts: `runCode(code, { context: "name" })` (`run_code(code, context="name")`, `qr code --context`, and `context` on
  the MCP tool) runs a cell in a kernel of its own. `createCodeContext()`, `codeContexts()`, `removeCodeContext()` and
  `restartCode(context)` manage them.
- **Changed:** the kernel's file has a new name, so a sandbox that is already running starts a fresh kernel the first
  time the new version runs a cell in it. Variables set by an older version aren't seen.

### MCP server
- When a tool starts a sandbox because it was given no `sandboxId`, its answer names the new one. `run_code`,
  `read_file`, `write_file`, `list_files` and others didn't, so an agent couldn't use it again or destroy it.
- `github_runners_report` leaves out each job's steps, which made it too long for some clients. `github_runners_job` has
  them.

### Commands
- `sudo: "auto"` on `exec`, `spawn` and `terminal` (`sudo="auto"`): what the command starts may use sudo although the
  command doesn't say so, such as an install script. If an approval rule would hold `sudo <command>`, it runs without
  root instead. The E2B layer sends it.

## 0.7.0

A minor release, because `resize` now asks the API to do the work: it is refused with `busy` while a command runs and with `not_supported` for a sandbox with volumes. A sandbox that names a region now always runs there. Everything else is additive or fixes a wrong answer.

### The free plan is now a $1 trial
- The READMEs, tool descriptions and `qr` help call it the trial: $1 of sandbox time, once, with no card. Its limits and
  its id in the API (`free`) are the same, so nothing in your code changes.

### A blocked site says so
- A command stopped by its sandbox's network rules answers with `network`: `blocked`, the sites and ports it couldn't
  reach, and `help`, the one step that lets them through. It is on every execution (`Execution.network` in TypeScript,
  `e["network"]` in Python) and in the answers of the MCP tools `run_command`, `get_command` and `stop_command`.
- `qr exec`, `qr run` and `qr logs` print that line after the command's own output.
- The MCP server's `create_sandbox` says that `allow` is the whole list, in place of the default sites.

### Persistent sandboxes stay persistent
- `resize` (Python `resize`, `qr resize`, MCP `resize_sandbox`) asks the API to resize, so a persistent sandbox gives a
  persistent copy and files written meanwhile come along. It is refused with `busy` while a command runs, and with
  `not_supported` for a sandbox with volumes; the original is then unchanged.
- `stopRunning` (Python `stop_running`, `qr resize --stop-running`) stops streamed commands still running, such as a dev
  server, once the copy is up, and goes ahead. They aren't started again in the copy.
- The MCP server no longer destroys, when it exits, a sandbox it started that was made persistent since.

### Regions
- `region: "na-east"` (North America East) runs in Quebec or Virginia, whichever has room. It is the default.
- `us-virginia`, `us-sanjose` and `eu-frankfurt` are always where the sandbox runs, also after a wake, a fork or a resize.
  A sandbox that asked for Virginia could run in Quebec before.

### Building templates and running commands
- `qr template build` prints the build's output while it waits. `create_template` and `wait_for_template` take `on_log`,
  and `createTemplate` and `waitForTemplate` take `onLog`, which get the output as it comes.
- Waiting for a rebuild waits for the new build. It used to return at once when the template already had an image. It now
  raises `build_failed` when the new build fails, while the template keeps working on its older image.
- In the E2B layer, a foreground command with a time limit of 0 runs with no limit. The Python layer stopped it after 60
  seconds and the TypeScript one at once. A failed command's error message now includes what it wrote to stderr.
- `qr audit` prints the host and port of each allowed or blocked connection.
- `qr exec` takes its options after the sandbox id too: `qr exec ID --no-wait -- npm test`.

### Agent Browser: more actions
- `browserAct({ action: "dialog", accept, text })` (Python `browser_act("dialog", accept=...)`, CLI `qr browser-act ID dialog
  accept|dismiss`) answers an alert, confirm or prompt box. The page now says what the box asks; before, it stopped the
  browser for about 45 seconds.
- `browserAct` also takes `hover`, `double_click`, `right_click` and `drag` (`id` onto `to`). In the CLI: `hover ID`,
  `double-click ID`, `right-click ID` and `drag ID ID`. A look marks what opens under the mouse as `hoverable`, and a click
  that does nothing says when something else covers the element.
- `upload` (`id`, `path`) gives a file in the sandbox to a file field or to the button that asks for one. Hidden, system
  and key files are refused, and the result says which site got the file. `save` puts an open PDF, or another file the browser shows, in `~/Downloads` and shows a
  PDF's text. The result of any action names a file it downloaded.
- A look now numbers plain elements that respond to a click (sortable headers, links without an address, icons, sections
  that open), shown as `[id] clickable "text"`. It no longer drops visible text that matches hidden text elsewhere on the
  page, reads pages that a site hides from screen readers, and keeps long paragraphs whole when `maxChars` is large.
- A look reads the frames in a page, from the same site or another, and their fields and buttons take the same actions as
  the rest of the page. A CAPTCHA's frame is named and left alone.
- `fillLogin` also signs in to a site that asks for a username and password in the browser's own box. When
  the site asks again, the call fails with `409 login_refused`.
- `type` presses real keys, so autocomplete lists and date pickers respond. Date, time, color and slider fields take their
  whole value (`2026-05-31`, `18:30`), and the result says when a page changed or dropped what was typed.

### Python cells (`runCode`, `run_code`, the MCP tool `run_code`)
- A chart, or more than 64 KB of printed output, comes back whole. It used to come back as a `KernelError`.
- A cell past its time limit is stopped, its error is a `TimeoutError`, and variables set before it are kept. It used to
  keep running, and the next cell waited for it.
- `restartCode()` (`restart_code()`) ends a cell that is still running, and the processes cells started, instead of waiting.
- When Python itself ends, most often out of memory, the error is `KernelDied`, and the next cell's `stderr` says so if
  the variables were lost between cells.
- A cell that leaves a forked process running answers at once. It used to hang until its time limit.
- The MCP tool takes `timeoutSeconds`. Images over about 3 MB in one answer are saved in the sandbox, and it says where.
- A sandbox that already has variables from an older SDK starts a new kernel on its next cell.

### Lists and tools
- `list()` takes several statuses, `metadata` and `limit` (Python: keyword arguments; CLI: `qr ls --meta KEY=VALUE --limit N`).
- The MCP tool `list_sandboxes` takes `metadata`, no longer misses sandboxes older than the newest 100 records, and answers
  `more` in place of `shown` and `total`.
- `intent` knows about cloning a repository and running its tests, Docker, custom templates and moving from E2B.
- Dollar limits on a secret are gone from the MCP tool, the CLI help and the docs: the API refuses them. Use `requests`.

## 0.6.0

Two things are removed, so this is a minor release: learn mode for network rules, and the `go`, `mcp-toolbox` and `reverse-engineering` templates (see below). Everything else is additive or tightens a default.

### Uploads, addresses and tool prompts
- A folder upload (`qr cp`, `qr run --upload`, the GitHub Action) leaves out files that commonly hold secrets (`.env`,
  `.npmrc`, `.pypirc`, `.netrc`, `*.pem`, `*.key`, `id_*` private keys) and prints their names. `--include-secrets` (the
  Action's `include-secrets: true`) copies them too. The `coding-agent` template does the same with `QR_INCLUDE_SECRETS=1`
  and also follows `.gitignore` and skips links.
- The API address must start with `https://`; `http://` is accepted for `localhost`, and `QR_ALLOW_INSECURE_HTTP=1`
  allows it elsewhere. A TypeScript client given its own `fetch` is not checked.
- `qr login` uses the token, registration and revocation addresses on the API's own origin.
- `--api-key VALUE` prints a note that `QR_API_KEY` or `qr login` keeps the key out of shell history.
- `expose_port`, `fill_login`, `fill_card`, `open_editor`, `contact_support` and `reply_to_support` are listed as
  destructive tools, so some MCP clients ask before running them.
- `@quietrobot/cli` checks its kept `qr` binary against its checksum before each run.
- `install.sh` runs only once it has downloaded in full.
- Releases are made from tags on `main`.
- The n8n trigger ignores a delivery id it has seen in the last ten minutes.

### Three templates archived
- `go`, `mcp-toolbox` and `reverse-engineering` are no longer offered. Starting one answers `410 template_archived` with a
  message that names a template to use instead (`base`, `browser-agent` or `coding-agent`), and a Dockerfile that builds on
  `quietrobot/go`, `quietrobot/mcp-toolbox` or `quietrobot/reverse-engineering` is refused the same way. They are gone from
  the `OfficialTemplate` type and from `list_templates`. Nothing else changes; sandboxes you already ran from them are kept
  as records.

### Learn mode for network rules is removed
- `learnEgress`, `learnedEgress`, `applyLearnedEgress` and `stopLearningEgress` (Python `learn_egress`, `learned_egress`,
  `apply_learned_egress`, `stop_learning_egress`) and `qr learn` are gone, and the API no longer has the calls they made.
  To find out what a sandbox needs, start it on an allow list, run the work, and add the hosts its audit log shows as
  blocked with `setEgress` (`set_egress`).

### CAPTCHA solving with your own key
- `sandbox.solveCaptcha({ kind, siteKey, url })` (Python `solve_captcha`, CLI `qr captcha`, MCP `solve_captcha`) asks the
  organization's own CapSolver or 2Captcha account to solve one CAPTCHA and returns the token once. `client.captchaSolver.get()`
  (Python `captcha_solver()`, `qr captcha` with no sandbox) shows whether it is on. It is off until an owner or admin
  turns it on in the dashboard, and is refused on sign-in and payment pages and for a signed browser.

## 0.5.2

### Browser agent starter template
- Rewrote `templates/browser-agent/` on top of the pre-built `browser-agent` template with warm `qr-browser` CDP
  attachment, file-backed screenshots and overflow-safe JSON transport, interactive accessibility snapshots with
  sensitive/card masking, isolated browser contexts, `browser_identity()` preflight warnings, optional `--humanize`
  input planning, sandboxed file staging, a runtime-observed verification ledger (`shots/ledger.json`), parallel
  isolated subagent fan-out, Watch live + `ask_for_help` handoffs, and governed checkout (`request_purchase` ->
  `fill_approved_card` -> `record_receipt`) with 1Password CLI and Doppler templates.

### Release workflow
- Fixed the release tarball smoke-install step (`release.yml`) to use `npm install` when installing packed `.tgz`
  archives into a fresh temporary directory without a lockfile, and kept `package-lock.json` synced when bumping
  SDK versions (`scripts/set-sdk-version.sh`).

## 0.5.1

### 1Password CLI login vault sync
- `qr logins vault <name> --from-1password <item> [--vault <vault>]` copies a website login's username, password and
  `otpauth://` two-step setup key from 1Password CLI v2 (`op`) into the Agent Browser's encrypted vault without printing
  secrets or writing temporary files, and `templates/browser-agent/1password.env.example` provides `op run` secret
  references.

### Card autofill
- Type a Privacy card into a checkout page without seeing the number: `sandbox.fillCard(secret, card)` /
  `sandbox.fill_card`, `qr fill-card`, MCP tool `fill_card`. The saved key's spending rules decide first.

### Browser purchases
- `requestPurchase`, `purchase`, `purchaseReceipt`, `cancelPurchase`, `purchases`, `browserBudget` and `setBrowserBudget`
  (Python `request_purchase` and so on), `qr buy`, `qr receipt`, `qr budget` and the MCP tools `request_purchase`,
  `check_purchase`, `purchase_receipt` and `browser_budget`: a browser agent asks before it pays, and a person approves.
  `askForHelp` takes a new reason, `code`, for a bank or text-message code only a person can read.

### Browser identity
- `browserIdentity()` / `browser_identity()`, `qr identity` and the MCP tool `browser_identity` show what the browser
  presents (time zone, language, screen, mode) against where its traffic leaves, and what disagrees. Read only.

### Human-like input
- `humanize(page)` (TypeScript and Python, Playwright-style pages) moves the mouse along a curved path, clicks inside the
  element, types at an uneven pace and scrolls in small steps. `mousePath`, `typingPlan` and `scrollPlan` give the plans
  alone. One seed is one consistent person for the whole session. Off by default.

### Retention docs
- Help text and docs say how long saved sandboxes are kept: never deleted on a paid plan (until you delete them),
  deleted 7 days after last use on Free.

## 0.5.0

### Safe retries
- `idempotencyKey` (TypeScript) and `idempotency_key` (Python) on `create`, `createMany` / `create_many`, `exec` and
  `fork`: sent as the `Idempotency-Key` header, so a retry after a timeout gets the first answer back instead of a
  second sandbox or a second command. `qr create --idempotency-key KEY`. The MCP tools `create_sandbox`,
  `create_sandboxes` and `run_command` take `idempotencyKey`.

### Claude Managed Agents
- New package `managed-agents-quietrobot` (`managed-agents/`): `QuietRobotWorker`, a worker for a Claude
  Managed Agents self-hosted environment. Claude's `bash`, `read`, `write`, `edit`, `glob` and `grep` run in a
  Quiet Robot sandbox, one per session, paused between messages and found again by its `claude_session` tag.
  Approval rules hold commands for a person, and each task shows as a live run in the Agent Playground with
  its guards. `close_session` deletes a session's sandbox. It has its own version and release tag
  (`managed-agents-v<version>`).

### Agents and the Library
- `agents.list()` (Python and TypeScript) gives your flows with an agent step: what each does, what it uses
  (memory, approvals, skills, helpers, apps), its last run, and `memoryWaiting`, the memory changes waiting for a
  person. `agents.library()` lists ready-made agents to copy, `library_agent(id)` / `libraryAgent(id)` gives one
  with its graph, and `agents.use(id, name=...)` copies one into your flows.
- `qr agents` lists yours; `qr agents library` and `qr agents use ID [--name NAME]`.
- The MCP server has `list_agents` and `list_agent_library`; `save_flow` takes `agent` to copy a Library agent.

### Flows as YAML
- Agent Playground flows can be kept in YAML files: the same document as the flow JSON. TypeScript
  `flows.yaml.validate(text)`, `.create(text)`, `.update(id, text)` and `.export(id)`; Python
  `flows.validate_yaml`, `create_from_yaml`, `update_from_yaml` and `export_yaml`. The YAML goes to the API as
  it is (`Content-Type: application/yaml`), which reads it strictly: YAML 1.2, so `no` stays text; text like
  `1.10` that would read as a number must be quoted; no anchors or aliases.
- `qr flows create`, `update` and `validate` take `.yaml` and `.yml` files (and YAML on stdin);
  `qr flows export ID --yaml`, or `-o flow.yaml`, writes YAML.
- The MCP server's `validate_flow` and `save_flow` take `yaml` in place of `flow`, and `get_flow` takes
  `format: "yaml"`.

### Ask a person: approve, edit or answer
- A flow's `approval` step takes `reply`: `"approve"` (the default), `"edit"` with a `draft` the person changes
  before approving, or `"answer"`, optionally with `choices`, each its own `choice:<label>` arrow. What they
  approved or answered is the step's output. `GraphNode` has `reply` and `draft`; the MCP server's flow help
  describes them.
- `qr approvals` shows a held question (an agent's AskUser, or an Ask a person step) as its question, its
  answers and the draft to check, instead of the raw command.

### Flow values
- `Graph.values` ({name: starting text}) are named text the whole flow shares. A step's `set` ({name: text})
  sets them when it passes; any later step reads them as `{{values.<name>}}`, or `$QR_VALUE_<NAME>` in a
  command. A run's `values` shows them as its steps left them, in the SDK and the MCP server's run view.

### Agent memory between runs
- A saved flow with `graph.memory: true` gives its agents a memory that carries over to the next run. Agents
  propose changes; a person approves each one as a diff in the dashboard, unless the flow approves them on its
  own. `flows.memory(id)`, `flows.updateMemory(id, {content?, autoApprove?})`, `flows.memoryChanges(id,
  {status?})` and `flows.decideMemoryChange(id, changeId, {decision, force?})` (Python `memory`,
  `update_memory`, `memory_changes`, `decide_memory_change`; deciding needs a signed-in person, so an API key
  gets 403). `qr flows memory <id>` prints it with the changes waiting (`--set FILE`, `--auto-approve on|off`).
  The MCP server's `get_flow_memory` reads it.

### Rerun a Playground run from a step
- `qr.runs.rerun(id, { step, version?, guards? })` (Python `qr.runs.rerun(run_id, step, version=, guards=)`),
  `qr run rerun ID --step STEP [--latest] [--wait]` and the `rerun_from_step` MCP tool start a new run at one step
  of a finished run. The steps before it don't run again: the sandbox starts from the checkpoint they left (kept
  24 hours) and their results carry over. `version: "latest"` plays the saved flow as it is now, after a fix.
  The answer adds `warnings` and `checkpointOf`; a run started this way has `rerunOf`.

### Backup models for Playground AI steps
- Flow types have `backupModel` on a step and on the graph: another Claude model that answers when the step's
  model is busy, down, not found or doesn't answer in time, at its own prices. A run's `steps[].backup` says
  when it answered (`{ model, from, why }`). The MCP server's flow help describes it.

### Wait for all of them
- Any flow step that two or more arrows reach takes `waitForAll: true`: it waits until every branch leading to it
  has finished, then runs once, like a merge step. `GraphNode` has `waitForAll`; the MCP server's flow help
  describes it.

### Use another flow as a step
- A flow step of kind `"flow"` runs another saved flow inside this run: `{flow, version?, input?, maxUsd?}`. Its
  Output's result is the step's output. `GraphNode` has the fields, the Python client's docstring names them and
  the MCP server's flow help describes the kind.

### Helper agents and skills
- An `agent` step takes `subagents` (up to 4 helpers it hands work to with its Task tool) and `skills` (names from
  the flow's `skills`, which it loads with its Skill tool). `Subagent` and `Skill` types are exported; the Python
  client's docstring and the MCP server's flow help describe both.

### ComputeSDK provider
- `compute.sandbox.create()` takes `cpuClass` and `region`, and `quietrobot({ create })` sets them for every
  sandbox, as it already did `cpus` and `memoryMb`. A per-create option wins over the provider's default.
- `destroy` makes one API call where it made two, and a sandbox that is already gone is no longer an error.
- `compute.sandbox.create()` takes `diskGb` (or `diskSizeGb`), and a `templateId` that names any of our
  templates, where it took only `base` and `minimal`. Any other `templateId` is still left to
  `quietrobot({ create: { template } })`.
- **A sandbox made through the provider is now ephemeral by default.** In ComputeSDK a sandbox's `timeout`
  is its whole life, and a saved sandbox is only paused at its time limit and woken by the next call, so it
  never ended. Ask for a saved one with `durable: true` (or `ephemeral: false`) on the create or in
  `quietrobot({ create })`; a create's own choice wins over the provider's.
- `compute.snapshot.create(sandboxId)`, `list` and `delete`, and `compute.sandbox.create({ snapshotId })`
  to start from one. `compute.snapshot.capabilities` says what a snapshot keeps: the files under
  `/home/sandbox`, not memory or running programs, and the sandbox it was taken from keeps running.
- `compute.volume.create({ name })`, `get`, `list` and `delete`, and `volumes: [{ volume, mountPath }]` on a
  create. A volume goes in a folder of `/home/sandbox` and one sandbox holds it at a time; a create that
  asks for one a running sandbox holds fails at once, with `volumeHeld` set on the error.
- `image: "ubuntu:24.04"` on a create starts the Ubuntu 24.04 template. Any other image is left alone: the
  provider starts templates, not any image.
- **A command one of your approval rules holds now fails at once**, saying which rule held it, where it waited
  up to 30 minutes for a person (or, with a timeout over five minutes, came back as exit code 1 with no
  output). Code written for ComputeSDK expects a command to run or fail within its timeout, and a new
  organization's rules hold `sudo` and `rm -rf`. `quietrobot({ waitForApproval: true })` waits as before.

### Large files
- `files.write` (Python `files.write`) sends a file over 8 MiB in parts of that size. A request body of
  10 MB or more waited about three seconds at the proxy in front of the API, and a very large one could
  fail; a part never does. Nothing changes for the caller, and a sandbox on an image from before parts
  still gets the file whole.

### A bigger disk
- `diskGb: 16` or `32` on create (Python `disk_gb=`, `qr create --disk-gb`) asks for a bigger root disk than
  the default 8 GB, up to what your plan allows: for CI jobs, container images or big datasets. A bigger disk
  always boots a fresh VM, so it starts slower. A sandbox's `diskGb` says what it has.

### Ubuntu 24.04 template
- `template: "ubuntu"` (or `"ubuntu:24.04"`) starts Ubuntu 24.04 LTS with Python, Node.js, git, curl and jq,
  for code and tests that expect Ubuntu. `OfficialTemplate` includes it; the MCP server's `create_sandbox` and
  `list_templates` name it.

### Support requests
- Ask a person at Quiet Robot for help from code: `contactSupport` / `contact_support`, `supportRequests`,
  `supportRequest`, `replyToSupport` / `reply_to_support`; `qr support` (list), `qr support new "..."`,
  `qr support show ID`, `qr support reply ID "..."`; MCP `contact_support`, `support_requests`,
  `reply_to_support`. Answers come by email and show in the list.

### Bigger disks
- `diskGb: 16` or `32` (Python `disk_gb=`, `qr create --disk-gb 16`) asks for a bigger disk than the standard
  8 GB, for CI jobs, Docker images and big datasets. No extra charge; it needs a card on file and Standard or
  Performance CPUs. `fork`, `resize` (and `qr fork` / `qr resize --disk-gb`) take it too, and a sandbox's
  `diskGb` says what it has. The MCP server's `create_sandbox` and `resize_sandbox` accept it.

### Sessions with no time limit
- `timeoutSec: 0` (Python `timeout_sec=0`, `qr create --timeout 0`, `qr timeout <id> 0`) asks for a sandbox
  with no time limit: it runs until you destroy or pause it. Pay as you go with a card has no limit on session
  length; Free still allows up to an hour. A sandbox's `noTimeLimit` says when it has none (its `deadlineAt`
  is then years away). The MCP server's `create_sandbox` and `clone_sandbox` accept 0 too.

## 0.4.1

Fixes the `qr` binaries on macOS failing every call with a certificate error.

### Fixes
- `qr` and the Python client trust the operating system's certificates. The standalone `qr` binaries (and
  the python.org Python on macOS) could fail every call with `CERTIFICATE_VERIFY_FAILED: unable to get local
  issuer certificate`. HTTPS now uses the system trust store (Keychain on macOS) through `truststore` when it is
  installed, as it is in the binaries, else tops up an empty store with `certifi` or the system bundle.
  `SSL_CERT_FILE` and `SSL_CERT_DIR` still win when set.

## 0.4.0

Build bigger Playground flows from code, see what every run did, and size sandboxes with clear limits.

### A flow's own sandbox size and settings
- Flows: a flow's JSON can set its sandbox. `graph.sandbox` takes `cpuClass`, `cpus`, `memoryMb`, `region`, `env`,
  `volumes`, `snapshotId` and `keep` (leave the main sandbox paused with its files after a run). A Many sandboxes
  step takes `size`, and a fork with `lanesFrom: "new"` takes `laneTemplates` and `laneSizes`. TypeScript has the
  types (`GraphSandbox`); Python and `qr flows create`, `validate` and `import` pass the JSON through as it is.
  The local MCP server's `save_flow` and `validate_flow` help now describes these settings.

### Playground: new blocks, results and long waits
- Types for the new step kinds (`merge`, `http`, `notify`), a Switch
  (`branch` with `choices`), For each (`fanout` with `items`), a Wait `until`
  a date, an Output's `result` and `status`, and `guards.waitSec`.
- A run carries `result` (what its Output step handed back) and `waitedSec`.
- `flows.validate` answers `warnings` (TypeScript `FlowValidation.warnings`).
- MCP: `save_flow` and `run_flow` pass `guards.waitSec`, and `get_run` shows
  `result` and `waitedSec`.

### GitHub runners: one-click app, savings and fork safety
- `qr.githubRunners.jobs()`, `.summary()`, `.app()`, `.repos(id)` (Python
  `qr.github_runners.jobs()`, `summary()`, `app()`, `repos(pool_id)`): jobs with
  their cost and GitHub's price for the same, 30-day savings, the GitHub App
  install link and an app pool's repositories.
- Pools carry `source` (token or app), `repositories` and `forkPullRequests`;
  `update()` takes `repositories` and `forkPullRequests`.
- `qr runners list|jobs|savings|app` and the `github_runners_report` MCP tool.

### Run activity log
- `qr.runs.activity(id, { kind, tone, step })` (Python `qr.runs.activity(run_id, kind=, tone=, step=)`),
  `qr run activity ID` and the `get_run_activity` MCP tool: everything a
  Playground run did, in time order (`GET /runs/{id}/activity`).

### Setup forms
- `Graph.setup` (TypeScript types `GraphSetup`, `GraphSetupField`): the form a
  person fills in before a flow's first run. Each field is one line or one
  heading's text of a file in `Graph.files`.

### Agent tools for Playground agents
- An agent step's `tools` take `TodoWrite` (on by default) and the opt-in `AskUser` (asks a person and waits for
  the answer), `WebFetch`, `WebSearch`, `Browser` (needs the Agent Browser template) and `Notify` (emails the
  organization's owners and admins). The local MCP server's flow help lists them.

### Safer flow checks
- `flows.validate` (and `qr flows validate`, MCP `validate_flow`) refuses Merge steps that wait on each other in a
  circle, since none of them could ever start, and names the arrows to remove. A loop with no way to finish comes
  back as a warning.

### Clear size limits
- Memory starts at 1 GB (a multiple of 256 from 1024; less is raised to 1 GB) and every sandbox has about 8 GB of
  disk. The SDK docs, `qr create --memory-mb`, the MCP `create_sandbox` help and the n8n node say so.

### Smaller changes
- The TypeScript SDK sends its version as the User-Agent from Node.js, Bun and Deno, so support can tell which
  release a request came from.
- The minimal browser template is now called Agent Browser (minimal) in the n8n node.

## 0.3.3

### Many sandboxes in one call
Uses the API's batch routes (`POST /v1/sandboxes/batch` and
`POST /v1/sandboxes/destroy`).
- `qr.createMany(count, options)` (Python `create_many(count, **options)`)
  starts 1 to 100 alike sandboxes in one call, with the options `create` takes
  except `run`; with a `name` they are `<name>-1`, `<name>-2`, ... Partial
  success is normal: the result has `sandboxes` (the ones started, in order)
  and `failed` (`{ code, message }` for each that wasn't, such as
  `limit_reached`, `capacity`, `name_taken`, `start_failed` or
  `batch_timeout`). When none start it throws the first failure. The call
  counts as `count` creates against the per-minute create limit, all or none.
  It can take up to about three minutes; Python waits up to 330 seconds for it,
  whatever the client's `timeout`.
- `qr.destroyMany({ ids, metadata })` (Python `destroy_many(ids, metadata=)`)
  destroys up to 200 sandboxes by id, or the ones not yet stopped whose metadata
  matches, or both. The result is `{ destroyed, notFound, failed, more }`;
  `more` means more match than one call takes. `qr.destroyMatching(metadata)`
  (Python `destroy_matching`) calls it again until none are left. An empty
  request is refused before it is sent: these never destroy everything.
- `SandboxesError.retryAfter` in TypeScript: the seconds from `Retry-After` on
  a 429, as Python's `retry_after` already was.
- CLI: `qr create --count N` prints the ids it started (exit 1 when none);
  `qr rm` takes several ids, or `--meta KEY=VALUE` (repeatable) to destroy
  every sandbox that matches. `qr rm` with neither is refused.
- MCP: `create_sandboxes` and `destroy_sandboxes`.
- `sandbox.destroy()` answers once the sandbox is stopped and its billing has
  ended; its microVM is removed a few seconds after.

### Browser agent starts as Chrome
- A `browser-agent` sandbox now starts in Chrome mode when `browser` is left
  out; `browser` (Bare Browser) stays on the light build. Ask for the fastest
  start with `browser: { mode: "light" }` (Python `browser={"mode": "light"}`,
  CLI `qr create --template browser-agent --light`).

### Error flows
- `Graph.errorFlow`: another saved flow that starts when a run fails or a
  limit stops it, with the failed run, its step and why as `{{trigger}}`.

### Form, email and Slack triggers
- Flow triggers take `kind` `"form"`, `"email"` and `"slack"` (TypeScript
  `FlowForm`, `FlowEmailTrigger`, `FlowSlackTrigger`; Python `add_trigger(...,
  form=, email=, slack=, signing_secret=)`). A form gets a page to share, an
  email trigger its own address, a Slack trigger a Request URL for your Slack
  app. Each starts at most `perHour` runs an hour.

### App connections for Playground agents
- Flow types: `Graph.apps` (`FlowApp`: an outside app's MCP server address,
  its saved key, `tools`, `approve`) and `GraphNode.apps` on agent steps. An
  agent's app tools are named `mcp__<app>__<tool>`; Quiet Robot makes every
  call with the saved key, which never enters the sandbox. MCP help for
  `save_flow` / `validate_flow` mentions them.
- `flows.checkApp({ url, key })` (Python `flows.check_app`) and MCP `check_app`:
  open an app connection the way a run would and list the tools an agent gets.

## 0.3.2

### Health check
- `sandbox.check()` (TypeScript and Python) and MCP `check_sandbox`: a running
  sandbox's health check now (clock, writable workdir, disk and memory left).
  Forks and resumes run the same check before handing a sandbox over; a fork
  copy that fails twice comes back in `errors` as `check_failed`.

## 0.3.1

### Saved logins for the Quiet Robot Agent Browser
- `create({ template: "browser-agent", browserLogin: "acme-crm" })` (Python
  `browser_login=`, CLI `qr create --template browser-agent --login acme-crm`)
  starts the browser already signed in to a website a person signed in to once.
  Any number of sandboxes can use one login at once.
- `qr.browserLogins` (TypeScript: list, create, get, update, delete, startSignIn,
  save) and the matching Python methods; `qr logins`, `qr logins add`, `qr logins rm`.
- MCP: `create_sandbox` takes `browserLogin`; new `list_browser_logins`.

### Saved logins for the Quiet Robot Agent Browser
- `create({ template: "browser-agent", browserLogin: "acme-crm" })` (Python
  `browser_login=`, CLI `qr create --template browser-agent --login acme-crm`)
  starts the browser already signed in to a website a person signed in to once.
  Any number of sandboxes can use one login at once.
- `qr.browserLogins` (TypeScript: list, create, get, update, delete, startSignIn,
  save) and the matching Python methods; `qr logins`, `qr logins add`, `qr logins rm`.
- MCP: `create_sandbox` takes `browserLogin`; new `list_browser_logins`.
- Vault: `sandbox.fillLogin("acme-crm")` (Python `fill_login`, CLI `qr fill SANDBOX acme-crm`)
  types a saved login's password and two-step code into the browser on the
  login's own https sites. Your code and the agent never receive them.
  `qr.browserLogins.setCredentials/clearCredentials` (Python
  `set_browser_login_credentials`, CLI `qr logins vault NAME`, which asks for
  the password instead of taking it as an argument). MCP: `fill_login`.
- Chrome mode: `create({ template: "browser-agent", browser: { mode: "chrome" } })`
  (Python `browser=`, CLI `qr create --template browser-agent --chrome`) runs the
  browser as a normal Chrome, with the time zone, language and screen of the
  region it runs in, or the `timezone`, `locale` and `screen` you give
  (`--timezone`, `--locale`, `--screen`). MCP: `create_sandbox` takes `browser`.
- Browser proxies: `browser: { proxy: "office-de" }` (CLI `--proxy office-de`) sends the
  browser's traffic out through your own proxy; the rest of the sandbox goes out as
  usual. `qr.browserProxies` (list, put, get, delete), Python `browser_proxies`,
  `put_browser_proxy`, `get_browser_proxy`, `delete_browser_proxy`, CLI `qr proxies`
  (`add` asks for the address so it stays out of shell history). MCP: `list_browser_proxies`.
- Signed agent identity: `browser: { signed: true }` (CLI `--signed`) signs the browser's
  https requests with Quiet Robot's agent identity (Web Bot Auth), so sites that check can
  tell it's a known agent. MCP: `create_sandbox` takes `browser.signed`.
- A person solves CAPTCHAs: `sandbox.askForHelp({ reason: "captcha" })` (Python
  `ask_for_help`, CLI `qr ask-help SANDBOX`) tells the people who get approval emails,
  waits while one takes control in the live view and presses Done, and returns
  `status: "done"` (or `cancelled`/`expired` when nobody helps). Also `help(id)` and
  `finishHelp(id)`. MCP: `ask_for_help`, `check_help`. The agent never solves them itself.

### Code editor
- `sandbox.openEditor()` (TypeScript), `sandbox.open_editor()` (Python) and
  `qr editor <id>` open a sandbox's code editor and return a private link: files,
  terminals, Run and a live preview, for watching an agent work and stepping in.
  When commands need approval, call again with the approved `executionId`
  (`qr editor <id> --execution <id>`).
- MCP: `open_editor`. The `code-editor` template starts with the editor already open.

### Templates
- New official template names in the TypeScript and Python types, MCP descriptions
  and READMEs: `reverse-engineering` (REA with Ghidra, closed network by default)
  and `code-editor`.

## 0.3.0

### Agent Playground: flows and runs
- Graphs and runs in both SDKs and the `qr` CLI: run a graph on real sandboxes
  that stops itself at its guards (loops, time, spend), follow it step by step,
  cancel it. LangGraph executions report as runs with the same server-side guards.
- Saved flows: create, update, delete, versions, restore, export, the flow JSON
  schema and `validate` (the same checks as a run). `qr flows validate|export|update`.
- `flows.draft`: describe a flow in plain words and get it drafted with your own
  saved Claude key. `qr flows draft`, MCP `draft_flow`. Plain-words conditions in flow types.
- Flow input files (`graph.files`), run results, `get_run_file`.
- Agent tools by their Claude Code names, permission modes, retries, flow
  instructions and run webhook events.
- Flow triggers: a webhook, a schedule or GitHub events start a flow on its own
  (`flows.triggers/addTrigger/updateTrigger/deleteTrigger`).
- Recipes: `everyday` and `advanced` levels (`recipes.list({ level })`,
  `qr recipes list --level`), and `links` that open a recipe in a person's
  Playground (`open`, `simulate`, `run`).
- Runs: pin and unpin (`runs.pin/unpin`, MCP `pin_run`), result links and live
  previews (`runs.link/unlink/preview`, MCP `run_link`, `open_run_preview`).

### Sandboxes
- Channels: messages between sandboxes and your code (`qr.channels`,
  `qr channels`, MCP `list_channels`, `send_message`, `read_messages`, `take_message`).
- Live clone: `sbx.clone()` starts running copies with memory and programs as
  they are this instant (`qr clone`, MCP `clone_sandbox`).
- GitHub Actions runner pools: `githubRunners` / `github_runners`, and a guide
  in [runners/](runners/README.md).
- `policy()` reads your organization's rules (`qr policy`, MCP `get_policy`);
  `outboundCheck()` reads your outbound check.
- Default size is 1 vCPU and 2 GB; anything `qr create` leaves out of the
  network comes from your organization's default on the Policies page.

### Keys, usage and storage
- Call rules and budgets for stored keys; `secrets roll` and `secrets test`.
- AI key usage: `aiKeyUsage` / `ai_key_usage`, `qr ai-usage`, MCP `ai_key_usage`.
- `storage()`: everything you store with its monthly cost (MCP `storage_report`).

### qr CLI
- `qr login`, approvals, and one-command installs (`install.sh`, `install.ps1`).
- New npm package `@quietrobot/cli`: `npx @quietrobot/cli` downloads the matching `qr` binary.
- The command reference is generated from the CLI's own parser.

### Templates and samples
- Prompt caching in the sample agent templates.

### Fixes
- Python: `qr.audit()` works again (it sat on the wrong class), so `qr audit`
  without a sandbox id lists the organization's log.
- MCP: `createServer` returns `{ server, cleanup }` (README corrected).
