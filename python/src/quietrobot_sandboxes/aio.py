"""Quiet Robot Sandboxes: the async Python client.

    from quietrobot_sandboxes import AsyncSandboxes

    async with AsyncSandboxes() as qr:  # reads QR_API_KEY
        async with await qr.create() as sbx:
            run = await sbx.exec("python3 -c 'print(42)'")
            print(run["stdout"])

It has every call of Sandboxes, with the same parameters. Callbacks may be async. A call in flight uses one thread
of the client's own, so many can run at once without holding up the event loop or its default executor.

Written by scripts/async-client.py from client.py. Change that file, then run the script.
"""

from __future__ import annotations

import contextlib
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Union

from . import _threads
from .client import (
    Agents,
    Channels,
    Files,
    Flows,
    GitHubRunners,
    Graphs,
    Ports,
    Process,
    Recipes,
    Runs,
    Sandbox,
    Sandboxes,
    Ssh,
    Terminal,
    Tokens,
    Tries,
    Wallet,
    Json,
    SandboxesError,
)

__all__ = [
    "AsyncAgents",
    "AsyncChannels",
    "AsyncFiles",
    "AsyncFlows",
    "AsyncGitHubRunners",
    "AsyncGraphs",
    "AsyncPorts",
    "AsyncProcess",
    "AsyncRecipes",
    "AsyncRuns",
    "AsyncSandbox",
    "AsyncSandboxes",
    "AsyncSsh",
    "AsyncTerminal",
    "AsyncTokens",
    "AsyncTries",
    "AsyncWallet",
]


def _wrap(value: Any) -> Any:
    """An answer with the client's own objects in it as their async twins."""
    twin = _TWINS.get(type(value))
    if twin:
        return twin._of(value)
    if isinstance(value, list) and value and type(value[0]) in _TWINS:
        return [_wrap(v) for v in value]
    if isinstance(value, dict) and any(isinstance(v, list) and v and type(v[0]) in _TWINS for v in value.values()):
        return {k: _wrap(v) if isinstance(v, list) else v for k, v in value.items()}
    return value


def _callbacks(options: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _threads.callback(v) if k.startswith("on_") else v for k, v in options.items()}


class _Twin:
    _sync: Any

    @classmethod
    def _of(cls, sync: Any) -> Any:
        self = object.__new__(cls)
        self._sync = sync
        return self

    def __repr__(self) -> str:
        return repr(self._sync).replace("<", "<Async", 1)


class AsyncWallet(_Twin):
    """Wallet, to await."""

    _sync: Wallet

    @classmethod
    def in_sandbox(cls, url: Optional[str]=None, timeout: float=60) -> AsyncWallet:
        """The wallets of this sandbox, through $QR_WALLET_URL (no key)."""
        return cls._of(Wallet.in_sandbox(url, timeout))

    async def list(self) -> List[Json]:
        """The wallets this sandbox was started with: name, address, chains."""
        return _wrap(await _threads.run(self._sync.list))

    async def sign(self, name: str, tx: Json) -> Json:
        """Asks the wallet to sign one transaction (chainId, nonce, gas, to, value, data and
        maxFeePerGas or gasPrice). Check ``status``: only "signed" has ``rawTransaction``."""
        return _wrap(await _threads.run(self._sync.sign, name, tx))

    async def request(self, request_id: str) -> Json:
        """What became of a held request: held, denied, expired, or signed once a person approved it."""
        return _wrap(await _threads.run(self._sync.request, request_id))

    async def sign_and_wait(self, name: str, tx: Json, timeout: float=600, poll: float=3) -> Json:
        """Signs, and when the transaction is held for a person, waits for the answer."""
        return _wrap(await _threads.run(self._sync.sign_and_wait, name, tx, timeout, poll))


class AsyncChannels(_Twin):
    """Channels, to await."""

    _sync: Channels

    @classmethod
    def in_sandbox(cls, url: Optional[str]=None, timeout: float=60) -> AsyncChannels:
        """Channels from inside a sandbox, through $QR_CHANNELS_URL (no key)."""
        return cls._of(Channels.in_sandbox(url, timeout))

    async def list(self) -> List[Json]:
        """The channels you can use (inside a sandbox: the ones it was started with)."""
        return _wrap(await _threads.run(self._sync.list))

    async def get(self, name: str) -> Json:
        return _wrap(await _threads.run(self._sync.get, name))

    async def send(self, name: str, body: Any) -> Json:
        """Sends any JSON value. Readers waiting on the channel get it at once."""
        return _wrap(await _threads.run(self._sync.send, name, body))

    async def read(self, name: str, after: Union[int, str]=0, limit: Optional[int]=None, wait: Optional[int]=None) -> Json:
        """Messages after ``after`` (0 = the oldest kept, "latest" = only new ones), oldest
        first; wait (seconds, up to 25) waits for one. Pass the answer's "next" as after."""
        return _wrap(await _threads.run(self._sync.read, name, after, limit, wait))

    def listen(self, name: str, after: Union[int, str]='latest') -> AsyncIterator[Any]:
        """Yields every new message, in order, waiting as long as it takes."""
        return _threads.iterate(self._sync.listen(name, after))

    async def take(self, name: str, lease_sec: Optional[int]=None, wait: Optional[int]=None) -> Optional[Json]:
        """Takes the oldest message nobody has (one taker per message), or None when none
        came within wait seconds. With lease_sec it is offered again unless acked in time."""
        return _wrap(await _threads.run(self._sync.take, name, lease_sec, wait))

    async def ack(self, name: str, seq: int) -> Json:
        """Marks a message you took with a lease as done."""
        return _wrap(await _threads.run(self._sync.ack, name, seq))

    async def delete(self, name: str) -> Json:
        """Deletes a channel and its messages (API key only)."""
        return _wrap(await _threads.run(self._sync.delete, name))


class AsyncGraphs(_Twin):
    """Graphs, to await."""

    _sync: Graphs

    async def templates(self) -> List[Json]:
        """The recipes under their old name. Use qr.recipes.list()."""
        return _wrap(await _threads.run(self._sync.templates))

    async def simulate(self, graph: Optional[Json]=None, *, recipe: Optional[str]=None, flow: Optional[str]=None, template: Optional[str]=None, guards: Optional[Json]=None, size: Optional[Json]=None) -> Json:
        """Plays a graph, a recipe (by id) or a saved flow (by id) 2,000 times
        (seeded) without starting anything. Returns {"graph" (its name), "recipe",
        "guards", "size", "forecast"}; the forecast says what it will cost (costUsd
        p50/p90/max, worstCaseUsd), how long it takes, how many loops it makes and
        which guard stops it. guards is {"maxLoops", "timeSec", "budgetUsd"}; size is
        {"cpuClass", "cpus", "memoryMb"}. template is the old name for recipe."""
        return _wrap(await _threads.run(self._sync.simulate, graph, recipe=recipe, flow=flow, template=template, guards=guards, size=size))


class AsyncRecipes(_Twin):
    """Recipes, to await."""

    _sync: Recipes

    async def list(self, level: Optional[str]=None) -> List[Json]:
        """Each is {"id", "name", "shape", "description", "category", "level",
        "needsKey", "icon", "sandboxes", "paidPlan", "guards", "graph", "links"}.
        "links" is {"open", "simulate", "run"}: pages that open the recipe in a
        person's Playground builder (hand them to a person; they are not API
        calls). level="everyday" or "advanced" lists one level."""
        return _wrap(await _threads.run(self._sync.list, level))

    async def get(self, recipe_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.get, recipe_id))


class AsyncAgents(_Twin):
    """Agents, to await."""

    _sync: Agents

    async def list(self) -> List[Json]:
        """Your flows with an agent step, newest change first. Each is {"id",
        "name", "recipe", "purpose", "agents", "skills", "helpers", "apps",
        "approvals", "memory", "memoryWaiting", "lastRun", "runnable",
        "problem", "createdAt", "updatedAt"}. "memoryWaiting" counts the memory
        changes waiting for a person (0 when memory is off)."""
        return _wrap(await _threads.run(self._sync.list))

    async def library(self) -> List[Json]:
        """The Library's ready-made agents, without their graphs: {"id",
        "name", "purpose", "category", "level", "recipe", "needsKey", "agents",
        "skills", "helpers", "apps", "approvals", "memory"}. "recipe" is the
        recipe it is, or None for the Library's own agents."""
        return _wrap(await _threads.run(self._sync.library))

    async def library_agent(self, agent_id: str) -> Json:
        """One Library agent, with its "graph" and "guards"."""
        return _wrap(await _threads.run(self._sync.library_agent, agent_id))

    async def use(self, agent_id: str, *, name: Optional[str]=None) -> Json:
        """Copies a Library agent into your flows and returns the new flow:
        from its recipe when it is one (the flow keeps the recipe's id), else
        from its graph and guards. name: the flow's name (default the
        agent's)."""
        return _wrap(await _threads.run(self._sync.use, agent_id, name=name))


class AsyncTries(_Twin):
    """Tries, to await."""

    _sync: Tries

    async def start(self, sandbox_id: str, task: str, ways: Sequence[Union[str, Json]], *, folder: Optional[str]=None, max_minutes: Optional[int]=None, idempotency_key: Optional[str]=None) -> Json:
        """Copies the project in a t3-code or coding-agent sandbox into a new sandbox for each way (2 to 5) and starts an agent in each.
        A way is a direction, or {"direction", "agent": "claude-code" | "codex", "model"}. folder is needed only when the
        sandbox has several projects. An agent is stopped after max_minutes (30). Answers once every agent has started."""
        return _wrap(await _threads.run(self._sync.start, sandbox_id, task, ways, folder=folder, max_minutes=max_minutes, idempotency_key=idempotency_key))

    async def list(self, sandbox_id: str) -> List[Json]:
        """A sandbox's tries, the newest first."""
        return _wrap(await _threads.run(self._sync.list, sandbox_id))

    async def get(self, try_id: str, diff: bool=False) -> Json:
        """How each way is doing. diff=True adds the changes line by line."""
        return _wrap(await _threads.run(self._sync.get, try_id, diff))

    async def wait(self, try_id: str, timeout: float=4500, poll: float=10) -> Json:
        """Waits until no agent is working. One that waits for a person's approval doesn't hold it up."""
        return _wrap(await _threads.run(self._sync.wait, try_id, timeout, poll))

    async def stop(self, try_id: str, way: Optional[int]=None) -> Json:
        """Stops one way's agent, or all of them. What they changed so far stays to compare."""
        return _wrap(await _threads.run(self._sync.stop, try_id, way))

    async def keep(self, try_id: str, way: int, beside: bool=False) -> Json:
        """Brings one way's changes into the project, after a snapshot of it, and deletes the copies: {"folder", "snapshotId",
        "try"}. When the project has changed in the same places nothing is kept and it raises project_changed; beside=True
        puts the way in a folder of its own next to the project instead."""
        return _wrap(await _threads.run(self._sync.keep, try_id, way, beside))

    async def close(self, try_id: str, keep_sandboxes: bool=False) -> Json:
        """Ends it with nothing kept. The copies are deleted, or with keep_sandboxes=True left as sandboxes of their own."""
        return _wrap(await _threads.run(self._sync.close, try_id, keep_sandboxes))


class AsyncFlows(_Twin):
    """Flows, to await."""

    _sync: Flows

    async def list(self) -> List[Json]:
        """Your flows, newest change first, without their graphs ("steps" is how
        many steps each has)."""
        return _wrap(await _threads.run(self._sync.list))

    async def get(self, flow_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.get, flow_id))

    async def create(self, graph: Optional[Json]=None, *, recipe: Optional[str]=None, name: Optional[str]=None, guards: Optional[Json]=None, layout: Optional[Json]=None) -> Json:
        """Saves a new flow from a graph, from a recipe (recipe="fix-until-pass"),
        or blank when neither is given. Recorded as version 1."""
        return _wrap(await _threads.run(self._sync.create, graph, recipe=recipe, name=name, guards=guards, layout=layout))

    async def update(self, flow_id: str, *, name: Optional[str]=None, graph: Optional[Json]=None, guards: Optional[Json]=None, layout: Optional[Json]=None) -> Json:
        """Saves the flow. Arguments left out keep their value. This doesn't record
        a version: save_version and a run of a changed flow do."""
        return _wrap(await _threads.run(self._sync.update, flow_id, name=name, graph=graph, guards=guards, layout=layout))

    async def delete(self, flow_id: str) -> Json:
        """Deletes the flow and its versions. Its runs stay."""
        return _wrap(await _threads.run(self._sync.delete, flow_id))

    async def validate(self, document: Optional[Json]=None, *, flow: Optional[str]=None, recipe: Optional[str]=None, size: Optional[Json]=None) -> Json:
        """Checks a flow without saving or running it: a flow JSON document
        ({"graph", "guards", "layout", "name"}), a saved flow (flow="flw_...")
        or a recipe. The same checks as a save and a run, your plan's sandboxes
        at once, and the steps your Policies will likely hold. Returns
        {"valid", "problems", "sandboxes", "policy", ...}; a flow that wouldn't
        run is valid False with its problems, not an error. Each problem has
        "message", "code", and "step" and "path" when it points at one. Merge
        steps that wait on each other in a circle are a problem (none could
        ever start); "warnings" include a loop with no way to finish."""
        return _wrap(await _threads.run(self._sync.validate, document, flow=flow, recipe=recipe, size=size))

    async def test_rules(self, rules: list, call: Json, *, step: Optional[str]=None) -> Json:
        """Tries a flow's action rules on one tool call, without saving or running
        anything: rules is the list a flow keeps in policy.rules, call is
        {"tool": "create_refund", "app": "stripe", "args": {"amount": 750}}.
        Returns {"decision": "allow" | "ask" | "block" | "none", "rule", "why"}.
        Works on every plan; saving and running a flow with rules is for paid plans."""
        return _wrap(await _threads.run(self._sync.test_rules, rules, call, step=step))

    async def check_app(self, url: Optional[str]=None, *, key: Optional[str]=None, header: Optional[str]=None, kind: Optional[str]=None, account: Optional[str]=None) -> Json:
        """Opens an app connection (a remote MCP server) the way a run would, with a
        saved secret's name as its key, and lists the tools an agent would get.
        For Quiet Robot's own Gmail app pass kind="gmail", account (the Gmail address)
        and key (the saved app password's name); it signs in for real.
        Returns {"ok", "app", "tools", "notes", "problem"}. Nothing is saved."""
        return _wrap(await _threads.run(self._sync.check_app, url, key=key, header=header, kind=kind, account=account))

    async def draft(self, description: str, *, key: Optional[str]=None, save: bool=False) -> Json:
        """Drafts a flow from plain words, like "Every morning, summarize the news
        about our competitors and ask me before posting it". Claude drafts it
        with your own saved Claude key (ANTHROPIC_API_KEY first, or name one in
        key), and it is checked like any flow. Returns {"name", "summary" (one
        sentence per step), "graph", "guards", "key", "costUsd"}, and "flowId"
        with save=True."""
        return _wrap(await _threads.run(self._sync.draft, description, key=key, save=save))

    async def export(self, flow_id: str) -> Json:
        """The flow JSON ({"$schema", "name", "graph", "guards", "layout"}) without
        ids or timestamps. Pass it to import_flow() to make a copy, here or in
        another organization."""
        return _wrap(await _threads.run(self._sync.export, flow_id))

    async def export_yaml(self, flow_id: str) -> str:
        """The flow as YAML text. Its first line points YAML editors at the flow schema."""
        return _wrap(await _threads.run(self._sync.export_yaml, flow_id))

    async def validate_yaml(self, text: str) -> Json:
        """Like validate() with a flow document, from YAML text."""
        return _wrap(await _threads.run(self._sync.validate_yaml, text))

    async def create_from_yaml(self, text: str) -> Json:
        """Like create(), from YAML text: a new flow."""
        return _wrap(await _threads.run(self._sync.create_from_yaml, text))

    async def update_from_yaml(self, flow_id: str, text: str) -> Json:
        """Like update(), from YAML text: keys left out keep their value."""
        return _wrap(await _threads.run(self._sync.update_from_yaml, flow_id, text))

    async def import_flow(self, document: Json, *, name: Optional[str]=None) -> Json:
        """Saves a flow JSON document (from export() or the playground's JSON
        editor) as a new flow. Returns the flow."""
        return _wrap(await _threads.run(self._sync.import_flow, document, name=name))

    async def schema(self) -> Json:
        """The flow JSON's schema (JSON Schema 2020-12), for editors."""
        return _wrap(await _threads.run(self._sync.schema))

    async def versions(self, flow_id: str) -> List[Json]:
        """The flow's versions, newest first: {"version", "createdAt", "createdBy",
        "note", "steps"}. The newest 50 are kept."""
        return _wrap(await _threads.run(self._sync.versions, flow_id))

    async def version(self, flow_id: str, version: int) -> Json:
        """One version in full: its graph, guards and layout."""
        return _wrap(await _threads.run(self._sync.version, flow_id, version))

    async def save_version(self, flow_id: str, note: Optional[str]=None) -> int:
        """Saves the flow as it is now as a new version, with a note of up to 200
        characters. Returns its number."""
        return _wrap(await _threads.run(self._sync.save_version, flow_id, note))

    async def restore(self, flow_id: str, version: int) -> Json:
        """Puts a version back: the flow's graph, guards and layout become that
        version's (the name stays), recorded as a new version. Returns the flow."""
        return _wrap(await _threads.run(self._sync.restore, flow_id, version))

    async def run(self, flow_id: str, *, guards: Optional[Json]=None, size: Optional[Json]=None, metadata: Optional[Dict[str, str]]=None) -> Json:
        """Runs the flow, like qr.runs.create(flow=flow_id). Guards left out are the
        flow's. The run's "flowVersion" says which version it ran."""
        return _wrap(await _threads.run(self._sync.run, flow_id, guards=guards, size=size, metadata=metadata))

    async def ag_ui(self, flow_id: str) -> Json:
        """The flow as an AG-UI agent (https://docs.ag-ui.com): {"url", "headers"}
        for the AG-UI client in your server. The headers hold your API key, so
        never pass them to a web page."""
        return _wrap(await _threads.run(self._sync.ag_ui, flow_id))

    async def runs(self, flow_id: str, limit: Optional[int]=None) -> List[Json]:
        """The flow's runs, newest first (limit up to 100)."""
        return _wrap(await _threads.run(self._sync.runs, flow_id, limit))

    async def simulate(self, flow_id: str, *, guards: Optional[Json]=None, size: Optional[Json]=None) -> Json:
        """What a run of the flow will do and cost, like qr.graphs.simulate(flow=flow_id)."""
        return _wrap(await _threads.run(self._sync.simulate, flow_id, guards=guards, size=size))

    async def triggers(self, flow_id: str) -> List[Json]:
        """The flow's triggers: {"id", "kind", "enabled", "schedule", "nextFireAt",
        "events", "repo", "url", "lastFiredAt", "lastRunId", "lastError", ...}."""
        return _wrap(await _threads.run(self._sync.triggers, flow_id))

    async def add_trigger(self, flow_id: str, kind: str, *, schedule: Optional[Json]=None, events: Optional[List[str]]=None, repo: Optional[str]=None, enabled: Optional[bool]=None, form: Optional[Json]=None, email: Optional[Json]=None, slack: Optional[Json]=None, signing_secret: Optional[str]=None) -> Json:
        """Adds a trigger, up to 10 a flow. kind is "webhook", "schedule", "github", "form",
        "email" or "slack". form: {"title", "fields": [{"name", "label", "type", "required"}],
        "thanks"}; email: {"from": ["@acme.com"], "subject"}; slack: {"channel", "keyword"}
        with signing_secret (your Slack app's). Form, email and Slack take "perHour" (1-60).
        schedule: {"every": "minutes", "minutes": 15 or more}, {"every": "hour", "minute": 0},
        {"every": "day", "hour": 9, "minute": 0} or {"every": "week", "weekday": 1, "hour": 9,
        "minute": 0} (UTC; weekday 0 is Sunday). github: events from push, pull_request,
        release and repo "owner/name". Returns {"trigger", "secret"}: the secret (the webhook's
        X-QR-Token, or GitHub's webhook secret) is shown only here. Triggers need Pay as you
        go with a card; otherwise 402 card_required."""
        return _wrap(await _threads.run(self._sync.add_trigger, flow_id, kind, schedule=schedule, events=events, repo=repo, enabled=enabled, form=form, email=email, slack=slack, signing_secret=signing_secret))

    async def update_trigger(self, flow_id: str, trigger_id: str, *, enabled: Optional[bool]=None, schedule: Optional[Json]=None, events: Optional[List[str]]=None, repo: Optional[str]=None, form: Optional[Json]=None, email: Optional[Json]=None, slack: Optional[Json]=None, signing_secret: Optional[str]=None) -> Json:
        """Turns a trigger on or off, or changes its schedule, events, repository or its
        form, email or Slack settings."""
        return _wrap(await _threads.run(self._sync.update_trigger, flow_id, trigger_id, enabled=enabled, schedule=schedule, events=events, repo=repo, form=form, email=email, slack=slack, signing_secret=signing_secret))

    async def delete_trigger(self, flow_id: str, trigger_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_trigger, flow_id, trigger_id))

    async def memory(self, flow_id: str) -> Json:
        """The flow's memory: notes its agents keep between runs (on when graph.memory is
        true), whether their updates are approved on their own, and how many wait."""
        return _wrap(await _threads.run(self._sync.memory, flow_id))

    async def update_memory(self, flow_id: str, content: Optional[str]=None, auto_approve: Optional[bool]=None) -> Json:
        """Writes the memory yourself (saved at once, kept in its history), or turns
        auto_approve on or off (on needs a signed-in person who may approve)."""
        return _wrap(await _threads.run(self._sync.update_memory, flow_id, content, auto_approve))

    async def memory_changes(self, flow_id: str, status: Optional[str]=None) -> List[Json]:
        """Changes to the memory, newest first: agents' proposals and people's edits,
        each with its diff. status: pending, approved or rejected."""
        return _wrap(await _threads.run(self._sync.memory_changes, flow_id, status))

    async def decide_memory_change(self, flow_id: str, change_id: str, decision: str, force: Optional[bool]=None) -> Json:
        """Approves or rejects a waiting change ("approve" or "reject"). Only a person
        signed in to the dashboard may: an API key gets 403."""
        return _wrap(await _threads.run(self._sync.decide_memory_change, flow_id, change_id, decision, force))


class AsyncGitHubRunners(_Twin):
    """GitHubRunners, to await."""

    _sync: GitHubRunners

    async def list(self) -> List[Json]:
        return _wrap(await _threads.run(self._sync.list))

    async def get(self, pool_id: str, limit: Optional[int]=None) -> Json:
        """The pool and its latest jobs."""
        return _wrap(await _threads.run(self._sync.get, pool_id, limit))

    async def create(self, token: str, *, repository: Optional[str]=None, organization: Optional[str]=None, **options: Any) -> Json:
        """Adds a pool for repository ("owner/name") or organization. token is a GitHub token
        (fine-grained is best) with Administration or Self-hosted runners: Read and write.
        options: labels, template, cpuClass, cpus, region, egress, maxRunners, jobTimeoutSec,
        enabled, name. Paste webhookUrl and webhookSecret into GitHub's webhook form."""
        return _wrap(await _threads.run(self._sync.create, token, repository=repository, organization=organization, **_callbacks(options)))

    async def update(self, pool_id: str, **options: Any) -> Json:
        """Changes the pool: token, labels, template, cpuClass, cpus, region, egress,
        maxRunners, jobTimeoutSec, standbyRunners (0 to 2 fresh runners kept waiting per size; needs a card), saveLogs (keep finished jobs' logs, to search), enabled, name; for an app pool, repositories ("all" or a
        list of owner/name). forkPullRequests="allow" needs a signed-in person (dashboard)."""
        return _wrap(await _threads.run(self._sync.update, pool_id, **_callbacks(options)))

    async def delete(self, pool_id: str) -> Json:
        """Removes the pool; its running runners are stopped."""
        return _wrap(await _threads.run(self._sync.delete, pool_id))

    async def rotate_secret(self, pool_id: str) -> Json:
        """A new webhook secret: the old one stops working at once."""
        return _wrap(await _threads.run(self._sync.rotate_secret, pool_id))

    async def jobs(self, *, limit: Optional[int]=None, pool: Optional[str]=None, repo: Optional[str]=None, status: Optional[str]=None, q: Optional[str]=None, failed: Optional[bool]=None, before: Optional[str]=None) -> List[Json]:
        """Jobs across every pool, newest first, each with waitSec, billedSec, costUsd and
        githubUsd (a GitHub-hosted runner with the same core count, rounded up to the minute).
        q finds words in the names of the job, its workflow and its repository, failed keeps only
        jobs that failed, before (the last job's id) goes further back."""
        return _wrap(await _threads.run(self._sync.jobs, limit=limit, pool=pool, repo=repo, status=status, q=q, failed=failed, before=before))

    async def job(self, job_id: str) -> Json:
        """One job in full (steps, timings, size, peak use, cost, why it failed): {"job": ..., "connection": ...}."""
        return _wrap(await _threads.run(self._sync.job, job_id))

    async def job_log(self, job_id: str, *, sections: bool=False) -> Json:
        """GitHub's log of a job: the last 400,000 characters as `text`, or with sections=True split into the set-up, each step and the clean-up."""
        return _wrap(await _threads.run(self._sync.job_log, job_id, sections=sections))

    async def search_logs(self, q: str, *, repo: Optional[str]=None, workflow: Optional[str]=None, job: Optional[str]=None, failed: bool=False, from_time: Any=None, to_time: Any=None, before: Optional[str]=None, limit: Optional[int]=None, matches: Optional[int]=None) -> Json:
        """Finds words in the logs of finished jobs across every repository, newest first:
        {"jobs", "next", "from", "saving", "noPermission"}. The last 7 days unless from_time
        says otherwise. Pass "next" back as before for older jobs. Searches connections that
        save their logs: update(pool_id, saveLogs=True)."""
        return _wrap(await _threads.run(self._sync.search_logs, q, repo=repo, workflow=workflow, job=job, failed=failed, from_time=from_time, to_time=to_time, before=before, limit=limit, matches=matches))

    async def rerun_job(self, job_id: str, *, debug: bool=False) -> Json:
        """Re-runs a finished job on GitHub, like its Re-run button. Needs the app's Actions: Read and write permission
        (otherwise a 409 github_permission says what to approve). debug turns on GitHub's debug logging."""
        return _wrap(await _threads.run(self._sync.rerun_job, job_id, debug=debug))

    async def summary(self, days: Optional[int]=None) -> Json:
        """The last days (default 30): jobs, minutes, costUsd, githubUsd, savedUsd, savedPct, medianStartSec."""
        return _wrap(await _threads.run(self._sync.summary, days))

    async def setup(self, size: Optional[str]=None) -> Json:
        """The guided setup: checklist and next step, sizes with prices, credit check for size (like "eco-2"), runsOn, workflowDiff, agentInstructions."""
        return _wrap(await _threads.run(self._sync.setup, size))

    async def app(self) -> Json:
        """The GitHub App: available, installUrl (open it in a browser), installations."""
        return _wrap(await _threads.run(self._sync.app))

    async def repos(self, pool_id: str) -> Json:
        """An app pool's repositories and which run jobs. Change with update(pool_id, repositories=[...] or "all")."""
        return _wrap(await _threads.run(self._sync.repos, pool_id))

    async def cache(self, pool_id: str, *, repository: Optional[str]=None, limit: Optional[int]=None) -> Json:
        """What the connection's Actions cache holds (actions/cache, setup-node cache:, Buildx type=gha):
        enabled, limitBytes, orgLimitBytes, unusedDays, totalBytes, use (how often jobs found what they asked for), repositories and the
        newest entries."""
        return _wrap(await _threads.run(self._sync.cache, pool_id, repository=repository, limit=limit))

    async def purge_cache(self, pool_id: str, repository: str) -> Json:
        """Removes every cache of one repository (owner/name). The next job starts without one."""
        return _wrap(await _threads.run(self._sync.purge_cache, pool_id, repository))

    async def recorded_hosts(self, pool_id: str, *, repository: Optional[str]=None) -> Json:
        """Audit, then block: the hosts each repository's jobs were seen to reach. Each rule's status is allowed,
        approved or needs_review (block refuses it on a restricted connection until it is kept)."""
        return _wrap(await _threads.run(self._sync.recorded_hosts, pool_id, repository=repository))

    async def keep_recorded_hosts(self, pool_id: str, repository: str, hosts: List[str], *, approved: bool=True) -> Json:
        """Keeps (or, with approved=False, un-keeps) recorded hosts of one repository, so block allows them. A host must already be recorded."""
        return _wrap(await _threads.run(self._sync.keep_recorded_hosts, pool_id, repository, hosts, approved=approved))


class AsyncRuns(_Twin):
    """Runs, to await."""

    _sync: Runs

    async def create(self, graph: Optional[Json]=None, *, recipe: Optional[str]=None, flow: Optional[str]=None, template: Optional[str]=None, guards: Optional[Json]=None, size: Optional[Json]=None, mode: Optional[str]=None, metadata: Optional[Dict[str, str]]=None) -> Json:
        """Starts a run of a graph, of a recipe (recipe="fix-until-pass") or of a
        saved flow (flow="flw_..."; guards left out are the flow's).
        mode="external" makes a run whose steps you report yourself. template is
        the old name for recipe."""
        return _wrap(await _threads.run(self._sync.create, graph, recipe=recipe, flow=flow, template=template, guards=guards, size=size, mode=mode, metadata=metadata))

    async def list(self, limit: Optional[int]=None) -> List[Json]:
        """Recent runs, newest first (limit up to 100)."""
        return _wrap(await _threads.run(self._sync.list, limit))

    async def get(self, run_id: str) -> Json:
        """The run with its steps."""
        return _wrap(await _threads.run(self._sync.get, run_id))

    async def activity(self, run_id: str, kind=None, tone: Optional[str]=None, step: Optional[str]=None) -> Json:
        """Everything the run did, in time order: steps, agent turns, commands, files, checks and holds for a person.

        ``kind`` is a list of kinds (``"tool.call"``, ``"check"``, ...), ``tone`` one of ``ok``, ``fail``, ``wait``, ``info``."""
        return _wrap(await _threads.run(self._sync.activity, run_id, kind, tone, step))

    async def ag_ui(self, run_id: str) -> Json:
        """A run that already started, as an AG-UI stream: like flows.ag_ui, and
        following it changes nothing."""
        return _wrap(await _threads.run(self._sync.ag_ui, run_id))

    async def cancel(self, run_id: str) -> Json:
        """Stops a run; its sandboxes are deleted as usual."""
        return _wrap(await _threads.run(self._sync.cancel, run_id))

    async def continue_(self, run_id: str, guards: Optional[Json]=None, note: Optional[str]=None) -> Json:
        """A paused run goes on where it was. guards raises the limit it is at (400 still_at_limit when it isn't
        raised enough; limits left out stay), note tells the agents at work something."""
        return _wrap(await _threads.run(self._sync.continue_, run_id, guards, note))

    async def pin(self, run_id: str) -> Json:
        """Keeps a finished run's step outputs past your plan's run history."""
        return _wrap(await _threads.run(self._sync.pin, run_id))

    async def unpin(self, run_id: str) -> Json:
        """Lets a pinned run's outputs be removed with your other old runs."""
        return _wrap(await _threads.run(self._sync.unpin, run_id))

    async def link(self, run_id: str) -> Json:
        """A new result link for the files a finished run kept: {"url", "entry"}. The old address stops working."""
        return _wrap(await _threads.run(self._sync.link, run_id))

    async def unlink(self, run_id: str) -> Json:
        """Turns a run's result link off at once."""
        return _wrap(await _threads.run(self._sync.unlink, run_id))

    async def preview(self, run_id: str, command: Optional[str]=None, port: Optional[int]=None) -> Json:
        """Starts what a finished run built from its last checkpoint and shares its port for an hour:
        {"sandboxId", "command", "port", "url", "expiresAt"}. Left out: the flow's graph serve, else a guess."""
        return _wrap(await _threads.run(self._sync.preview, run_id, command, port))

    async def rerun(self, run_id: str, step: str, version: Optional[str]=None, guards: Optional[Json]=None) -> Json:
        """Reruns a finished run from one of its steps, as a new run. The steps before it don't run again: the
        main sandbox starts from the checkpoint the last of them saved (kept 24 hours) and their results are
        carried over. step: a step's id from runs.get (steps[].id), or a step's id in the flow. version
        "latest" plays the saved flow as it is now. The answer is the new run, with "warnings" (what it
        won't have) and "checkpointOf"."""
        return _wrap(await _threads.run(self._sync.rerun, run_id, step, version, guards))

    async def wait(self, run_id: str, timeout_sec: float=1800, on_step: Optional[Callable[[Json, Json], Any]]=None, interval: float=1.0) -> Json:
        """Polls the run every second until it is done, failed, stopped, cancelled or
        paused at a limit, and returns it. on_step(step, run) is called for each step when it first shows
        up and each time its status changes. Raises SandboxesError run_timeout after
        timeout_sec."""
        return _wrap(await _threads.run(self._sync.wait, run_id, timeout_sec, _threads.callback(on_step), interval))

    async def report_step(self, run_id: str, node: str, status: str, *, label: Optional[str]=None, sandbox_id: Optional[str]=None, snapshot_id: Optional[str]=None, message: Optional[str]=None, started_at: Any=None, finished_at: Any=None) -> Json:
        """External runs: reports one step (status running, waiting, ok, fail, stopped
        or skipped). Returns {"step", "stop", "reason"}: when stop is true a guard was
        reached and the run is stopped, so stop the loop."""
        return _wrap(await _threads.run(self._sync.report_step, run_id, node, status, label=label, sandbox_id=sandbox_id, snapshot_id=snapshot_id, message=message, started_at=started_at, finished_at=finished_at))

    async def finish(self, run_id: str, status: str='done', error: Optional[str]=None) -> Json:
        """External runs: ends the run as "done" or "failed" (with the error)."""
        return _wrap(await _threads.run(self._sync.finish, run_id, status, error))


class AsyncProcess(_Twin):
    """Process, to await."""

    _sync: Process

    @property
    def execution(self) -> Json:
        return self._sync.execution

    @property
    def done(self) -> bool:
        return self._sync.done

    @property
    def exit_code(self) -> Optional[int]:
        return self._sync.exit_code

    @property
    def missed(self) -> int:
        return self._sync.missed

    @property
    def id(self) -> str:
        return self._sync.id

    async def read(self, wait_ms: int=25000) -> Json:
        """The next output, waiting up to wait_ms (max 25 s) for some to arrive."""
        return _wrap(await _threads.run(self._sync.read, wait_ms))

    def __aiter__(self) -> AsyncIterator[Any]:
        return _threads.iterate(iter(self._sync))

    async def wait(self, on_stdout: Optional[Callable[[str], Any]]=None, on_stderr: Optional[Callable[[str], Any]]=None) -> Json:
        """Waits for the end, passing output along as it arrives. The returned
        execution's stdout and stderr hold everything read."""
        return _wrap(await _threads.run(self._sync.wait, _threads.callback(on_stdout), _threads.callback(on_stderr)))

    async def send_stdin(self, data: str, close: bool=False) -> None:
        """Sends input. close ends stdin (a terminal gets ^D)."""
        await _threads.run(self._sync.send_stdin, data, close)

    async def close_stdin(self) -> None:
        await _threads.run(self._sync.close_stdin)

    async def kill(self, signal: str='TERM') -> Json:
        """Stops it and what it started. signal: TERM, KILL, INT, HUP, QUIT, USR1 or USR2."""
        return _wrap(await _threads.run(self._sync.kill, signal))


class AsyncTerminal(AsyncProcess):
    """Terminal, to await."""

    _sync: Terminal

    async def resize(self, cols: int, rows: int) -> None:
        await _threads.run(self._sync.resize, cols, rows)


class AsyncFiles(_Twin):
    """Files, to await."""

    _sync: Files

    async def read(self, path: str) -> bytes:
        return _wrap(await _threads.run(self._sync.read, path))

    async def read_text(self, path: str, encoding: str='utf-8') -> str:
        return _wrap(await _threads.run(self._sync.read_text, path, encoding))

    async def write(self, path: str, data: Union[str, bytes]) -> Json:
        """Writes a file. One over 8 MiB is sent in parts of that size, one after the other, so no
        part waits at the proxy in front of the API; a sandbox whose image is from before parts
        gets it whole."""
        return _wrap(await _threads.run(self._sync.write, path, data))

    async def remove(self, path: str) -> Json:
        return _wrap(await _threads.run(self._sync.remove, path))

    async def list(self, path: Optional[str]=None) -> Json:
        return _wrap(await _threads.run(self._sync.list, path))

    async def link(self, path: str, access: str='read', expires_in: Any=None, expires_at: Any=None) -> Json:
        """A signed link that downloads one file with no API key: {"url", "path", "access", "expiresAt"}.
        access="write" makes one that uploads it: PUT the bytes to the url, or POST a form with a file field
        (a path ending in "/" keeps the form's file name). It works for an hour unless you give expires_in
        ("30m", "24h" or seconds) or expires_at, 7 days at most. Anyone who has the link can use it. Needs a card on file."""
        return _wrap(await _threads.run(self._sync.link, path, access, expires_in, expires_at))


class AsyncPorts(_Twin):
    """Ports, to await."""

    _sync: Ports

    async def list(self) -> List[Json]:
        return _wrap(await _threads.run(self._sync.list))

    async def set(self, ports: List[Json], rotate: Optional[bool]=None) -> List[Json]:
        """Replaces the exposed ports: [{"port": 3000, "access": "private" | "public",
        "name": "meeting-meter", "expiresIn": "24h"} or "expiresAt": "<ISO time>" | None].
        A port already shared that gives neither keeps its expiry; "expiresAt": None
        lifts it. name picks the words of its address; left out, it keeps its address.
        rotate=True revokes every private link shared before."""
        return _wrap(await _threads.run(self._sync.set, ports, rotate))

    async def expose(self, port: int, access: str='private', expires_in: Any=None, expires_at: Any=None, name: Optional[str]=None) -> Json:
        """Exposes one port (keeping the others and their expiry) and returns it with
        its url and shareUrl. name ("meeting-meter") picks the words of its address."""
        return _wrap(await _threads.run(self._sync.expose, port, access, expires_in, expires_at, name))

    async def link(self, port: int, expires_in: Any=None, expires_at: Any=None) -> Json:
        """A private short link to one port that stops working at its own time (never
        later than the port's): {code, url, shareUrl, token, expiresAt}. revoke_link or
        rotate revokes it."""
        return _wrap(await _threads.run(self._sync.link, port, expires_in, expires_at))

    async def links(self, port: int) -> List[Json]:
        """A private port's short links: its standing one (its shareUrl) and any made with link()."""
        return _wrap(await _threads.run(self._sync.links, port))

    async def revoke_link(self, port: int, code: str) -> Json:
        """Revokes one short link at once, also for browsers it already signed in."""
        return _wrap(await _threads.run(self._sync.revoke_link, port, code))

    async def close(self, port: int) -> List[Json]:
        """Stops exposing one port."""
        return _wrap(await _threads.run(self._sync.close, port))


class AsyncTokens(_Twin):
    """Tokens, to await."""

    _sync: Tokens

    async def create(self, allow: List[str], origins: List[str], executions: Optional[List[str]]=None, name: Optional[str]=None, expires_in: Any=None, expires_at: Any=None) -> Json:
        """Makes one: {id, token, allow, origins, status, expiresAt, ...}. token is shown this once.
        allow: "terminal", "files:read", "files:write", or "output" with executions, the commands
        whose output it may read. origins: the sites whose pages may use it, such as
        "https://app.example.com". It lasts 15 minutes unless you say, 24 hours at most."""
        return _wrap(await _threads.run(self._sync.create, allow, origins, executions, name, expires_in, expires_at))

    async def list(self) -> List[Json]:
        """This sandbox's tokens, never the tokens themselves. Ended ones stay a week."""
        return _wrap(await _threads.run(self._sync.list))

    async def extend(self, token_id: str, expires_in: Any=None, expires_at: Any=None) -> Json:
        """Moves a working token's end, 15 minutes from now unless you say. The page keeps the token it has."""
        return _wrap(await _threads.run(self._sync.extend, token_id, expires_in, expires_at))

    async def revoke(self, token_id: str) -> Json:
        """Ends it at once and closes the terminals it opened."""
        return _wrap(await _threads.run(self._sync.revoke, token_id))


class AsyncSsh(_Twin):
    """Ssh, to await."""

    _sync: Ssh

    async def create(self, public_key: Optional[str]=None, name: Optional[str]=None, expires_in: Any=None, expires_at: Any=None) -> Json:
        """Lets someone in: {id, command, token, user, host, port, expiresAt, ...}. command is what to run.
        Without public_key the SSH user name is a token, shown this once. With one line of a .pub file,
        `ssh <sandbox id>@...` works for whoever holds its private key. It lasts an hour unless you say:
        24 hours at most, or 30 days with a public_key. Needs a card on file."""
        return _wrap(await _threads.run(self._sync.create, public_key, name, expires_in, expires_at))

    async def list(self) -> List[Json]:
        """Who can connect, and who could: ended ones stay a week. Never the tokens."""
        return _wrap(await _threads.run(self._sync.list))

    async def revoke(self, access_id: str) -> Json:
        """Ends it at once: its connections are cut and what they started stops."""
        return _wrap(await _threads.run(self._sync.revoke, access_id))


class AsyncSandbox(_Twin):
    """Sandbox, to await."""

    _sync: Sandbox

    @property
    def info(self) -> Json:
        return self._sync.info

    @property
    def files(self) -> AsyncFiles:
        return AsyncFiles._of(self._sync.files)

    @property
    def ports(self) -> AsyncPorts:
        return AsyncPorts._of(self._sync.ports)

    @property
    def tokens(self) -> AsyncTokens:
        return AsyncTokens._of(self._sync.tokens)

    @property
    def ssh(self) -> AsyncSsh:
        return AsyncSsh._of(self._sync.ssh)

    @property
    def id(self) -> str:
        return self._sync.id

    @property
    def status(self) -> str:
        return self._sync.status

    async def refresh(self) -> Json:
        return _wrap(await _threads.run(self._sync.refresh))

    async def exec(self, cmd: str, *, cwd: Optional[str]=None, env: Optional[Dict[str, str]]=None, timeout_ms: Optional[int]=None, stdin: Optional[str]=None, on_stdout: Optional[Callable[[str], Any]]=None, on_stderr: Optional[Callable[[str], Any]]=None, wait_for_approval: bool=True, approval_timeout: float=30 * 60, on_pending: Optional[Callable[[Json], Any]]=None, idempotency_key: Optional[str]=None, sudo: Optional[str]=None) -> Json:
        """Runs a shell command and returns the execution. When the sandbox's network rules stopped
        it, e["network"] says which sites were blocked and how to allow them. idempotency_key (a key you make up) makes a
        retry after a timeout get the first answer back instead of running the command twice; it is
        ignored when output streams.

        If a policy rule holds it for approval, waits until a person decides
        (unless wait_for_approval is False). Raises CommandDeniedError if denied.
        timeout_ms defaults to 60 s and may be up to 5 minutes; with on_stdout
        or on_stderr (or a longer timeout) output streams back as it runs, for
        up to an hour. stdin is sent to the command, then closed.

        sudo="auto": what the command starts may use sudo although the command itself doesn't say so, such as an
        install script that calls sudo. When an approval rule would hold `sudo <command>`, it runs without root
        instead of waiting.
        sudo="keep": the same, and what the command leaves running goes on using sudo after it ends, also in a session
        of its own, until that program ends or the sandbox stops. For a coding agent, a terminal server or a setup
        script."""
        return _wrap(await _threads.run(self._sync.exec, cmd, cwd=cwd, env=env, timeout_ms=timeout_ms, stdin=stdin, on_stdout=_threads.callback(on_stdout), on_stderr=_threads.callback(on_stderr), wait_for_approval=wait_for_approval, approval_timeout=approval_timeout, on_pending=_threads.callback(on_pending), idempotency_key=idempotency_key, sudo=sudo))

    async def preview_command(self, cmd: str, *, cwd: Optional[str]=None, env: Optional[Dict[str, str]]=None, timeout_ms: Optional[int]=None, stdin: Optional[str]=None, wait: float=180) -> Json:
        """Asks for a command without running it here: it is tried on a copy of the sandbox, the preview says what it
        changed there, and the command waits for a person whatever your rules say. Returns {"execution", "preview"};
        preview is None if it hasn't started yet. The copy has no network and none of the saved keys. timeout_ms is the
        command's own limit once approved; on the copy it gets at most 2 minutes. On Pro."""
        return _wrap(await _threads.run(self._sync.preview_command, cmd, cwd=cwd, env=env, timeout_ms=timeout_ms, stdin=stdin, wait=wait))

    async def spawn(self, cmd: str, *, cwd: Optional[str]=None, env: Optional[Dict[str, str]]=None, timeout_ms: Optional[int]=None, stdin: Optional[str]=None, interactive: bool=False, wait_for_approval: bool=True, approval_timeout: float=30 * 60, on_pending: Optional[Callable[[Json], Any]]=None, sudo: Optional[str]=None) -> AsyncProcess:
        """Starts a command in the background and returns at once.

        Iterate the Process for output, or call wait(). With interactive=True,
        stdin stays open for send_stdin(); an API key's interactive command
        needs approval when the organization has any approval rule. timeout_ms
        0 or None: runs until it ends or the sandbox stops. sudo: see exec()."""
        return _wrap(await _threads.run(self._sync.spawn, cmd, cwd=cwd, env=env, timeout_ms=timeout_ms, stdin=stdin, interactive=interactive, wait_for_approval=wait_for_approval, approval_timeout=approval_timeout, on_pending=_threads.callback(on_pending), sudo=sudo))

    async def terminal(self, *, cols: int=100, rows: int=30, cmd: Optional[str]=None, cwd: Optional[str]=None, env: Optional[Dict[str, str]]=None, wait_for_approval: bool=True, approval_timeout: float=30 * 60, on_pending: Optional[Callable[[Json], Any]]=None, sudo: Optional[str]=None) -> AsyncTerminal:
        """Opens an interactive shell (a login bash by default) on a pseudo-terminal. sudo: see exec()."""
        return _wrap(await _threads.run(self._sync.terminal, cols=cols, rows=rows, cmd=cmd, cwd=cwd, env=env, wait_for_approval=wait_for_approval, approval_timeout=approval_timeout, on_pending=_threads.callback(on_pending), sudo=sudo))

    async def process(self, execution_id: str) -> AsyncProcess:
        """A command started earlier with spawn() or terminal(), by its execution id."""
        return _wrap(await _threads.run(self._sync.process, execution_id))

    async def run_code(self, code: str, *, timeout_ms: int=300000, context: Optional[str]=None, **exec_kwargs: Any) -> Json:
        """Runs Python in a kernel that keeps its variables between calls, like
        a notebook. The code is part of the command, so policy rules and the
        audit log see every cell.

        Returns {"stdout", "stderr", "results": [{"text", "html"?, "png"?, "main"?}],
        "error": {"name", "value", "traceback"} | None, "execution"}. results
        holds what display() was given, the last expression's value ("main" is
        True), then any matplotlib figures as base64 PNG.

        A cell that runs past timeout_ms is stopped and its error is a
        TimeoutError; variables set before it are kept. When Python itself ends
        (out of memory, usually), the error is KernelDied and they are gone.

        context: run it in a kernel of its own, by a name you choose, so two notebooks in one sandbox don't share
        variables. The first cell makes it; create_code_context() also picks its folder."""
        return _wrap(await _threads.run(self._sync.run_code, code, timeout_ms=timeout_ms, context=context, **_callbacks(exec_kwargs)))

    async def create_code_context(self, name: Optional[str]=None, *, cwd: Optional[str]=None) -> Json:
        """A Python kernel of its own for run_code(context=...), starting in the folder cwd (default: the home
        folder). Returns {"id", "cwd"}; without a name, the id is made up. Each one takes memory until removed."""
        return _wrap(await _threads.run(self._sync.create_code_context, name, cwd=cwd))

    async def code_contexts(self) -> List[Json]:
        """The contexts made so far, oldest first. The sandbox's own kernel isn't one of them."""
        return _wrap(await _threads.run(self._sync.code_contexts))

    async def remove_code_context(self, context: str) -> None:
        """Ends a context's kernel and what its cells started."""
        await _threads.run(self._sync.remove_code_context, context)

    async def restart_code(self, context: Optional[str]=None) -> None:
        """Starts a fresh kernel for run_code(), or for one context: variables are cleared, and a cell still running is ended."""
        await _threads.run(self._sync.restart_code, context)

    def host(self, port: int) -> str:
        """The preview host for a port (no scheme), whether or not it is exposed yet."""
        return self._sync.host(port)

    async def fork(self, count: Optional[int]=None, *, snapshot_id: Optional[str]=None, name: Optional[str]=None, env: Optional[Dict[str, str]]=None, timeout_sec: Optional[int]=None, cpu_class: Optional[str]=None, cpus: Optional[int]=None, memory_mb: Optional[int]=None, disk_gb: Optional[int]=None, egress: Optional[Json]=None, idempotency_key: Optional[str]=None) -> Json:
        """Copies this sandbox's files as they are now (or uses snapshot_id) and starts up to 10 copies. idempotency_key: a key
        you make up so a retry after a timeout gets the first answer back, not more copies.
        cpu_class, cpus, memory_mb and disk_gb give the copies a different size: this is how a
        sandbox is resized (fork, then destroy the original). egress replaces the network
        rules, for example wider than a locked original allows.
        One started from a disk snapshot is refused (409): save its disk with snapshot(name, disk=True) and
        create from that.
        Returns {"snapshot", "sandboxes": [Sandbox, ...], "errors"}. snapshot is the one you named with
        snapshot_id, and None without it: there is nothing to delete."""
        return _wrap(await _threads.run(self._sync.fork, count, snapshot_id=snapshot_id, name=name, env=env, timeout_sec=timeout_sec, cpu_class=cpu_class, cpus=cpus, memory_mb=memory_mb, disk_gb=disk_gb, egress=egress, idempotency_key=idempotency_key))

    async def clone(self, count: Optional[int]=None, *, name: Optional[str]=None, timeout_sec: Optional[int]=None) -> Json:
        """Starts up to 10 running copies of this sandbox with everything in it at this
        instant: memory, running programs, env and files. Each copy has the source's size,
        template, network rules and metadata, its own id and no ports. The source keeps
        running; it is held paused only while it is copied (freezeMs). Copies are named
        <name>-1, <name>-2, ... Returns {"sandboxes": [Sandbox, ...], "errors", "freezeMs", "totalMs"}."""
        return _wrap(await _threads.run(self._sync.clone, count, name=name, timeout_sec=timeout_sec))

    async def resize(self, *, cpu_class: Optional[str]=None, cpus: Optional[int]=None, memory_mb: Optional[int]=None, disk_gb: Optional[int]=None, stop_running: bool=False) -> AsyncSandbox:
        """Gives this sandbox a new size. A sandbox can't change size in place, so this
        copies it (fork with the new size), destroys the original and returns the copy:
        a new id, the same files, name and rules, and the shared ports with their
        addresses, short links and domains. Processes and memory aren't carried over, so
        start a port's server again; qr_token links end with the original.
        A paused original gives a paused copy. A command still running refuses it
        (409 busy) unless stop_running, which stops a streamed one first.
        One started from a disk snapshot is refused (409): save its disk with snapshot(name, disk=True) and
        create one from that at the size you want."""
        return _wrap(await _threads.run(self._sync.resize, cpu_class=cpu_class, cpus=cpus, memory_mb=memory_mb, disk_gb=disk_gb, stop_running=stop_running))

    async def rewind(self, snapshot_id: Optional[str]=None, save_current: Optional[bool]=None) -> Json:
        """Puts the files back as they were in a snapshot (the latest by default).
        save_current keeps a snapshot of now first. Returns {"sandbox", "savedSnapshot"}."""
        return _wrap(await _threads.run(self._sync.rewind, snapshot_id, save_current))

    async def check(self) -> Json:
        """The health check, run now on a running sandbox: clock, writable workdir, disk and memory left.

        ``ok`` is False only when a hard check failed. Forks and resumes already run it
        before handing a sandbox over."""
        return _wrap(await _threads.run(self._sync.check))

    async def metrics(self, hours: Optional[int]=None) -> Json:
        """CPU, memory, disk, runtime, storage and egress, with readings over the last hours (default 24, up to 168,
        or 720 on Pro and up)."""
        return _wrap(await _threads.run(self._sync.metrics, hours))

    async def sync_volumes(self) -> List[Json]:
        """Saves the attached volumes now (they're also saved on pause, stop and near the deadline)."""
        return _wrap(await _threads.run(self._sync.sync_volumes))

    async def pause(self) -> Json:
        """Freezes the sandbox, keeping memory, files and processes. Paused time isn't billed."""
        return _wrap(await _threads.run(self._sync.pause))

    async def persist(self, name: Optional[str]=None) -> Json:
        """Makes a running ephemeral sandbox persistent in place (same id, same VM, no restart): its home folder is saved first. A name also works as its id."""
        return _wrap(await _threads.run(self._sync.persist, name))

    async def keep_machine(self, keep_machine_sec: Optional[int]) -> Json:
        """Sets how long a pause keeps this persistent sandbox's whole machine: 3600 (an hour) to 31536000
        (a year) seconds, 0 until you delete it, or None for your plan's default. Works in any state and
        counts from the pause. A longer time than the default counts the disk space it uses and its memory toward your
        paused storage."""
        return _wrap(await _threads.run(self._sync.keep_machine, keep_machine_sec))

    async def release(self, confirm: bool=False) -> Json:
        """Makes a running persistent sandbox ephemeral in place. Its stored copy is deleted and a stop deletes its files, so confirm=True is required."""
        return _wrap(await _threads.run(self._sync.release, confirm))

    async def resume(self) -> Json:
        """Resumes a paused sandbox with the session time it had left."""
        return _wrap(await _threads.run(self._sync.resume))

    async def set_egress(self, mode: Optional[str]=None, allow: Optional[List[str]]=None, deny: Optional[List[str]]=None, fixed_address: Optional[bool]=None) -> Json:
        """Changes the network rules while the sandbox runs. Arguments left out keep their value.
        fixed_address=True sends its connections out from your fixed outbound address (qr.fixed_address()).
        Can widen up to the sandbox's maxMode; past it (a locked sandbox) the API answers
        409 egress_too_wide: fork it with the new egress instead."""
        return _wrap(await _threads.run(self._sync.set_egress, mode, allow, deny, fixed_address))

    async def set_private_network(self, name: Optional[str]=None, host: Optional[str]=None, ports: Optional[List[int]]=None) -> Json:
        """Changes its private network, its name there or the ports it opens. Arguments left out
        keep their value; host="" takes its name away, ports=[] closes every port. A sandbox
        started without a private network can't join one (409 not_supported)."""
        return _wrap(await _threads.run(self._sync.set_private_network, name, host, ports))

    async def leave_private_network(self) -> Json:
        """Takes it out of its private network, for good. To close it for a while, use set_private_network(ports=[])."""
        return _wrap(await _threads.run(self._sync.leave_private_network))

    async def set_spend_cap(self, cap_usd: Optional[float]) -> Json:
        """Caps what this sandbox may spend, in dollars (None for none). An API key may only
        lower the cap; raising or removing it needs a person in the dashboard."""
        return _wrap(await _threads.run(self._sync.set_spend_cap, cap_usd))

    async def report(self) -> Json:
        """What the agent did: counts, approvals and who decided them, hosts reached and
        blocked, files and the timeline. Written from the audit log, no AI model."""
        return _wrap(await _threads.run(self._sync.report))

    async def report_pdf(self) -> bytes:
        """The same report as a PDF file."""
        return _wrap(await _threads.run(self._sync.report_pdf))

    async def image(self) -> Json:
        """The sandbox's image and the exact package versions in it."""
        return _wrap(await _threads.run(self._sync.image))

    async def set_timeout(self, timeout_sec: int) -> Json:
        """Resets the deadline to now + timeout_sec. 0 removes the time limit, on a plan that allows it."""
        return _wrap(await _threads.run(self._sync.set_timeout, timeout_sec))

    async def fill_login(self, login: str, submit: bool=True) -> Json:
        """Types a saved login's username, password and current two-step code into this
        sandbox's Quiet Robot Agent Browser, on an https page of the login's sites only.
        Your code never receives the values. Returns {"login", "filled", "host", "submitted"};
        call again on the next page when a site asks for them one at a time."""
        return _wrap(await _threads.run(self._sync.fill_login, login, submit))

    async def fill_card(self, secret: str, card: str, sites: Optional[List[str]]=None, submit: bool=False) -> Json:
        """Types a Privacy card (its token, with a saved key that has spending rules) into the
        checkout page open in this sandbox's browser. Your code never receives the number. Returns
        {"filled", "host", "last4", "submitted"}. The key's rules decide first: a held fill raises
        409 approval_required, a refused one 403 spend_blocked."""
        return _wrap(await _threads.run(self._sync.fill_card, secret, card, sites, submit))

    async def browser_look(self, max_chars: Optional[int]=None, all: bool=False, screenshot: bool=False) -> Json:
        """The Agent Browser's open page as text for an agent: one numbered line per thing it can act
        on (`[12] button "Save"`), headings, text, `*` on what is new since the last look. Password,
        card and code fields show only dots. Returns {"snapshot"}. screenshot=True adds "screenshot":
        a JPEG of what is on the screen ("data" in base64, "mimeType", "width", "height") with those
        fields blacked out, or None with "screenshotError" when none could be taken."""
        return _wrap(await _threads.run(self._sync.browser_look, max_chars, all, screenshot))

    async def browser_act(self, action: str, **args: Any) -> Json:
        """One action on the Agent Browser's open page: go (url=), back, click (id=), type (id=, text=),
        press (key=, such as "Enter" or "Control+a"), select (id=, option=), scroll (direction="up"|"down") or wait (ms=).
        dialog (accept=, text= for a prompt box),
        hover (id=), double_click (id=), right_click (id=), drag (id=, to=),
        upload (id=, path= of a file in the sandbox), save (the open PDF, into ~/Downloads), Returns
        {"result", "refused", "snapshot"}. Typing into a password, card or code field is refused: use
        fill_login and fill_card. Raw DevTools access to the browser can reveal passwords, secrets and
        card details; this is the safe way to drive it."""
        return _wrap(await _threads.run(self._sync.browser_act, action, **_callbacks(args)))

    async def ask_for_help(self, reason: str='captcha', message: Optional[str]=None, url: Optional[str]=None, wait_sec: float=1800) -> Json:
        """Asks a person for help with this sandbox's browser: a CAPTCHA ("captcha"), a
        sign-in step ("sign_in"), a bank or text-message code ("code") or anything only a person should do ("other"). The people
        who get approval emails are told; one takes control in the live view, hands back
        and presses Done. Waits up to wait_sec (default 30 minutes; 0 returns at once) and
        returns the request: status "done" means carry on, "cancelled" or "expired" means
        nobody helped."""
        return _wrap(await _threads.run(self._sync.ask_for_help, reason, message, url, wait_sec))

    async def help(self, help_id: str, wait_sec: int=0) -> Json:
        """A help request by id; wait_sec (up to 55) holds while it's open."""
        return _wrap(await _threads.run(self._sync.help, help_id, wait_sec))

    async def finish_help(self, help_id: str, cancel: bool=False, note: Optional[str]=None) -> Json:
        """Finishes a help request: cancel=True when it's no longer needed (the agent got
        past the page itself), else marks it done with an optional note."""
        return _wrap(await _threads.run(self._sync.finish_help, help_id, cancel, note))

    async def request_purchase(self, url: str, items: List[Json], total_cents: int, currency: str='USD', merchant: Optional[str]=None, note: Optional[str]=None, screenshot: Optional[str]=None, wait_sec: float=1800) -> Json:
        """Before the browser agent presses Pay, says what it is buying. The sandbox's budget
        answers: status "approved" (check out), "pending" (a person decides on the Approvals
        page, who sees the cart and the screenshot) or "blocked". Waits for a person (up to
        wait_sec, default 30 minutes; 0 returns at once) and returns the purchase: only status
        "approved" means pay. items is [{"name", "quantity", "priceCents"}]; screenshot is a
        base64 PNG, JPEG or WebP of the checkout page. Never include a card number. After
        checkout, call purchase_receipt."""
        return _wrap(await _threads.run(self._sync.request_purchase, url, items, total_cents, currency, merchant, note, screenshot, wait_sec))

    async def purchase(self, purchase_id: str, wait_sec: int=0) -> Json:
        """A purchase by id; wait_sec (up to 55) holds while a person decides."""
        return _wrap(await _threads.run(self._sync.purchase, purchase_id, wait_sec))

    async def purchase_receipt(self, purchase_id: str, total_cents: int, currency: str='USD', order_id: Optional[str]=None, last4: Optional[str]=None, confirmation_url: Optional[str]=None, note: Optional[str]=None) -> Json:
        """After checkout: the order number, what was charged and the card's last four digits.
        A total over what was approved is flagged and a person is emailed."""
        return _wrap(await _threads.run(self._sync.purchase_receipt, purchase_id, total_cents, currency, order_id, last4, confirmation_url, note))

    async def cancel_purchase(self, purchase_id: str) -> Json:
        """The agent decided not to buy: cancels a pending or approved purchase."""
        return _wrap(await _threads.run(self._sync.cancel_purchase, purchase_id))

    async def purchases(self, status: Optional[str]=None) -> List[Json]:
        """This sandbox's purchases, newest first."""
        return _wrap(await _threads.run(self._sync.purchases, status))

    async def solve_captcha(self, kind: str, site_key: str, url: str, wait_sec: float=180) -> Json:
        """Asks your own CAPTCHA-solving account to solve one CAPTCHA the browser can't pass (kind:
        "recaptcha_v2", "hcaptcha" or "turnstile") and waits for the answer. Off unless an owner or admin
        turned it on; refused on sign-in and payment pages and for a signed browser; each sandbox has a
        limit. The token comes once: put it in the page's response field. If it is off or refused, use ask_for_help."""
        return _wrap(await _threads.run(self._sync.solve_captcha, kind, site_key, url, wait_sec))

    async def browser_identity(self) -> Json:
        """What the browser presents (time zone, language, screen) against where its traffic leaves, and what disagrees."""
        return _wrap(await _threads.run(self._sync.browser_identity))

    async def browser_budget(self) -> Json:
        """What this sandbox's browser may buy, and what it has spent."""
        return _wrap(await _threads.run(self._sync.browser_budget))

    async def set_browser_budget(self, limit_cents: Optional[int]=None, auto_under_cents: Optional[int]=None, merchants: Optional[List[str]]=None, other_merchants: str='ask') -> Json:
        """Sets what the browser may buy: a limit for the whole session, an amount that needs no
        approval, and the sites it may buy from (other_merchants "ask" or "block" for any other).
        With no budget every purchase asks a person. A key can only tighten a budget."""
        return _wrap(await _threads.run(self._sync.set_browser_budget, limit_cents, auto_under_cents, merchants, other_merchants))

    async def open_editor(self, execution_id: Optional[str]=None) -> Json:
        """Opens the code editor in this sandbox (files, terminals, Run, a preview).

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in,
        so give it only to people who may use the sandbox. When the organization holds
        commands for approval, an API key gets {"status": "pending_approval", "executionId": ...}
        first; once a person approves it, call again with that execution_id."""
        return _wrap(await _threads.run(self._sync.open_editor, execution_id))

    async def open_t3_code(self, execution_id: Optional[str]=None) -> Json:
        """Opens T3 Code in a t3-code or coding-agent sandbox: Claude Code and Codex in a browser tab.

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in and
        pairs it with T3 Code. The pairing works once, within an hour; call again for
        another. The sandbox gets time to work: its time limit goes as far as the plan
        allows, and it pauses after 15 minutes with no agent working and nobody there.
        Call set_timeout afterwards to limit it yourself. T3 Code includes a terminal, so treat the link as a secret and give it only
        to people who may use the sandbox. Approvals work as for
        open_editor: {"status": "pending_approval", "executionId": ...} first, then call again
        with that execution_id."""
        return _wrap(await _threads.run(self._sync.open_t3_code, execution_id))

    async def open_screens(self, execution_id: Optional[str]=None) -> Json:
        """Opens the page with every agent's screen, in a t3-code sandbox.

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in. From
        the page a person can watch the agents' browsers and take one over, so give the link
        only to people who may use the sandbox. Approvals work as for open_editor."""
        return _wrap(await _threads.run(self._sync.open_screens, execution_id))

    async def snapshot(self, name: Optional[str]=None, *, memory: Optional[bool]=None, disk: Optional[bool]=None) -> Json:
        """Saves a copy of the sandbox's home folder. Start new sandboxes from it with create(snapshot_id=...).
        memory=True saves the running sandbox whole, its memory and programs too: start copies of it with
        start_snapshot(id), within 7 days and also after this sandbox is gone. Not yet for sandboxes with
        secrets, channels, wallets or volumes.
        disk=True saves the whole disk instead: system packages, /opt and every folder, without memory. Start
        new sandboxes from it, at any size, with create(snapshot_id=...). It is kept until you delete it, at most
        20 per organization, on the one machine that saved it, so it isn't a backup. Files holding keys are copied
        too. A sandbox with volumes answers 409 disk_snapshot_unavailable, and every sandbox 400
        disk_snapshots_unavailable until disk snapshots are on for your organization. Give memory or disk, not both."""
        return _wrap(await _threads.run(self._sync.snapshot, name, memory=memory, disk=disk))

    async def executions(self) -> List[Json]:
        return _wrap(await _threads.run(self._sync.executions))

    async def audit(self, before: Optional[int]=None, limit: Optional[int]=None, action: Optional[str]=None, from_time: Any=None, to_time: Any=None) -> List[Json]:
        """This sandbox's audit log, newest first: up to 1000 events at a time, 100
        when left out. Every one at once: qr.export_audit(sandbox_id=...)."""
        return _wrap(await _threads.run(self._sync.audit, before, limit, action, from_time, to_time))

    async def destroy(self, *, discard_volume_changes: bool=False) -> Json:
        """Stops the sandbox and ends its billing. Answers once it is stopped; its microVM
        is removed a few seconds after. Many at once: Sandboxes.destroy_many().

        Its volumes are saved first. When they can't be, it isn't destroyed, and the error's
        code is files_unreadable or volume_save_failed: discard_volume_changes=True destroys
        it without the unsaved changes, and each volume keeps its last saved copy."""
        return _wrap(await _threads.run(self._sync.destroy, discard_volume_changes=discard_volume_changes))

    async def __aenter__(self) -> "AsyncSandbox":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        with contextlib.suppress(SandboxesError):
            await self.destroy()


class AsyncSandboxes(_Twin):
    """Sandboxes, to await."""

    _sync: Sandboxes

    def __init__(self, api_key: Optional[str]=None, base_url: Optional[str]=None, timeout: float=120.0) -> None:
        """Client for the Sandboxes API.

        api_key defaults to $QR_API_KEY and base_url to $QR_BASE_URL (or the hosted service)."""
        self._sync = Sandboxes(api_key, base_url, timeout)

    @property
    def root(self) -> str:
        return self._sync.root

    @property
    def api_key(self) -> str:
        return self._sync.api_key

    @property
    def preview_domain(self) -> str:
        return self._sync.preview_domain

    @property
    def graphs(self) -> AsyncGraphs:
        return AsyncGraphs._of(self._sync.graphs)

    @property
    def recipes(self) -> AsyncRecipes:
        return AsyncRecipes._of(self._sync.recipes)

    @property
    def flows(self) -> AsyncFlows:
        return AsyncFlows._of(self._sync.flows)

    @property
    def tries(self) -> AsyncTries:
        return AsyncTries._of(self._sync.tries)

    @property
    def agents(self) -> AsyncAgents:
        return AsyncAgents._of(self._sync.agents)

    @property
    def runs(self) -> AsyncRuns:
        return AsyncRuns._of(self._sync.runs)

    @property
    def github_runners(self) -> AsyncGitHubRunners:
        return AsyncGitHubRunners._of(self._sync.github_runners)

    @property
    def channels(self) -> AsyncChannels:
        return AsyncChannels._of(self._sync.channels)

    async def close(self) -> None:
        """Closes this thread's kept-alive connection. Calls after this open a new one."""
        await _threads.run(self._sync.close)

    async def request(self, method: str, path: str, body: Any=None, raw: bool=False, keep_none: bool=False, timeout: Optional[float]=None, content_type: Optional[str]=None, idempotency_key: Optional[str]=None) -> Any:
        """One API call. timeout (seconds) replaces the client's for this call only.
        content_type sends a str body as is, with that type (flows as YAML).
        idempotency_key is sent as the Idempotency-Key header."""
        return _wrap(await _threads.run(self._sync.request, method, path, body, raw, keep_none, timeout, content_type, idempotency_key))

    async def create(self, *, name: Optional[str]=None, template: Optional[str]=None, cpu_class: Optional[str]=None, cpus: Optional[int]=None, memory_mb: Optional[int]=None, disk_gb: Optional[int]=None, timeout_sec: Optional[int]=None, region: Optional[str]=None, reservation_id: Optional[str]=None, snapshot_id: Optional[str]=None, pool: Optional[bool]=None, egress: Optional[Json]=None, env: Optional[Dict[str, str]]=None, metadata: Optional[Dict[str, str]]=None, run: Optional[Union[str, Json]]=None, secrets: Optional[List[str]]=None, secret_budgets: Optional[Dict[str, Json]]=None, identity_hosts: Optional[List[str]]=None, channels: Optional[List[str]]=None, wallets: Optional[List[str]]=None, private_network: Optional[Json]=None, auto_pause_sec: Optional[int]=None, keep_machine_sec: Optional[int]=None, durable: Optional[bool]=None, ephemeral: Optional[bool]=None, mode: Optional[str]=None, if_exists: Optional[str]=None, volumes: Optional[List[Json]]=None, browser_login: Optional[str]=None, browser: Optional[Json]=None, idempotency_key: Optional[str]=None) -> AsyncSandbox:
        """Starts a sandbox. idempotency_key is a key you make up (a UUID is good) so a retry after a
        timeout is safe: if the first call succeeded, the same key gets that answer back instead of a
        second sandbox. Kept 24 hours. It is sent as a header, not in the body. egress is {"mode": "deny"|"allowlist"|"open", "allow": [...], "deny": [...],
        "lock": bool, "maxMode": ..., "fixedAddress": bool}. Rules are domains, IP addresses or CIDR ranges with an optional
        port. Anything left out (mode, allow, deny, lock) comes from your organization's default network,
        set on the dashboard's Policies page (open internet for new organizations). The rules can later be widened with set_egress to anything your plan allows,
        unless lock is true (copies keep the lock) or maxMode sets a narrower ceiling.

        disk_gb is the root disk: 8 (the default), 16 or 32, up to what your plan allows. Pick 16 or 32
        for CI jobs, Docker images or big datasets. A bigger disk always boots a fresh VM, so it starts slower.

        region is where it runs: "na-east" (the default) is Quebec or Virginia, whichever has room;
        "us-virginia", "eu-frankfurt" or "us-sanjose" (on request: ask support@quietrobot.ai) is always
        there, also after a wake, a fork or a resize. The sandbox's own region says where it runs.

        snapshot_id starts it with the files of a snapshot, or, for a disk snapshot ("dsk_..."), with its whole
        disk. Then leave out template and region, which follow from it. Size, CPU class and disk are the source's
        unless you give others (a disk no smaller). Env, secrets and network rules aren't carried over: give them again.

        run is a first command (a string, or {"cmd", "cwd", "env", "timeoutMs"}) run in the same request; its result
        is in sandbox.info["run"].

        secrets names secrets (see set_secret) the sandbox may use without holding them. Each arrives as an env var
        with a stand-in value; send calls to $QR_GATEWAY_URL/<host>/<path> with the stand-in where the key goes.
        Needs egress mode allowlist or open. secret_budgets sets tighter per-run limits for them by name, e.g.
        {"OPENAI_KEY": {"requests": 200}}; they can only lower a secret's own budget.
        identity_hosts gives the sandbox QR_IDENTITY_TOKEN, which the gateway swaps for a signed five-minute token
        those hosts can check.
        channels names channels (or ["*"] for all) programs in the sandbox may send to and read from with
        Channels.in_sandbox(), at $QR_CHANNELS_URL, with no key. Needs egress mode allowlist or open.
        wallets names wallets (made on the dashboard's Wallets page) the sandbox may ask to sign transactions with
        Wallet.in_sandbox(), at $QR_WALLET_URL. The private key never enters the sandbox. Needs egress mode
        allowlist or open.
        private_network joins a private network, {"name": "shop", "host": "db", "ports": [5432]}: your other sandboxes
        in the network "shop" reach this one at db.internal on the ports it lists, and it reaches theirs. TCP only.
        Without ports it can call the others and none can call it; without a host it is reached at its id, with a dash
        for the underscore. Needs egress mode allowlist or open.
        auto_pause_sec pauses the sandbox after that many idle seconds; any command or file call wakes it again.
        keep_machine_sec (saved sandboxes) is how long a pause keeps the whole machine: memory, running programs and
        everything on its disk, so it wakes exactly where it was. 3600 (an hour) to 31536000 (a year), or 0 until
        you delete it. Left out: a day on a paid plan, an hour on Free, which can't have more. After that its home
        folder is kept.

        Sandboxes are saved by default: the files are kept through pauses, the time limit and a lost host. On a paid
        plan the sandbox is kept until you delete it; on Free it is deleted 7 days after its last use (take a snapshot
        to keep files longer). A saved sandbox's name works as its id. ephemeral=True makes a throwaway one, deleted
        when it stops; durable=True insists on saved (an error if it can't be). mode="persistent" or "ephemeral" says
        the same in words (an error if it disagrees with durable or ephemeral). if_exists ("error" or "return") says
        what happens when a saved sandbox already has that name. volumes attaches folders kept between sandboxes:
        [{"name": "cache", "path": "cache"}].

        browser_login names a saved login (see browser_logins): the Quiet Robot Agent Browser starts already signed in
        to its sites. Needs template "browser-agent" or "browser"; any number of sandboxes can use one login at once.

        browser sets how that browser presents itself: {"mode": "chrome"} runs it as a person's Chrome, with the time
        zone, languages and screen of the region its traffic leaves from, or the "timezone", "locale" and "screen" you
        give. Left out, "browser-agent" starts as Chrome and "browser" as the light build; {"mode": "light"} starts
        fastest. {"signed": True} signs its https requests with Quiet Robot's agent identity (Web Bot Auth), so sites
        that check can tell it's a known agent."""
        return _wrap(await _threads.run(self._sync.create, name=name, template=template, cpu_class=cpu_class, cpus=cpus, memory_mb=memory_mb, disk_gb=disk_gb, timeout_sec=timeout_sec, region=region, reservation_id=reservation_id, snapshot_id=snapshot_id, pool=pool, egress=egress, env=env, metadata=metadata, run=run, secrets=secrets, secret_budgets=secret_budgets, identity_hosts=identity_hosts, channels=channels, wallets=wallets, private_network=private_network, auto_pause_sec=auto_pause_sec, keep_machine_sec=keep_machine_sec, durable=durable, ephemeral=ephemeral, mode=mode, if_exists=if_exists, volumes=volumes, browser_login=browser_login, browser=browser, idempotency_key=idempotency_key))

    async def get(self, sandbox_id: str) -> AsyncSandbox:
        """A sandbox by id, or by name for a saved one."""
        return _wrap(await _threads.run(self._sync.get, sandbox_id))

    connect = get

    async def list(self, status: Union[str, Sequence[str], None]=None, *, metadata: Optional[Dict[str, str]]=None, limit: Optional[int]=None) -> List[Json]:
        """Your organization's sandboxes, newest first, stopped ones included. status: one, or
        several; metadata: only the ones with every pair; limit: 100 unless given, up to 500."""
        return _wrap(await _threads.run(self._sync.list, status, metadata=metadata, limit=limit))

    async def create_many(self, count: int, **options: Any) -> Json:
        """Starts count sandboxes (1 to 100) in one call, each made from options exactly
        as create() makes one (the same keyword arguments, except run). With count over
        1, a name is numbered: <name>-1, <name>-2, ...

        Returns {"sandboxes": [Sandbox, ...], "failed": [{"code", "message"}, ...]}:
        the ones started, in order, and one entry per sandbox that wasn't (codes such as
        limit_reached, capacity, name_taken, start_failed, or batch_timeout when the
        call ran out of time: start the rest in another call). When none started, raises
        the first failure as SandboxesError.

        The call counts as count creates against the per-minute create limit, all or
        none: when it doesn't fit it raises SandboxesError 429 rate_limited with
        retry_after, and nothing starts. It can take up to about three minutes, so it
        waits up to 330 seconds whatever the client's timeout."""
        return _wrap(await _threads.run(self._sync.create_many, count, **_callbacks(options)))

    async def destroy_many(self, ids: Optional[List[str]]=None, *, metadata: Optional[Dict[str, str]]=None, discard_volume_changes: bool=False) -> Json:
        """Destroys many sandboxes in one call, each as Sandbox.destroy() does. Give ids
        (1 to 200 sandbox ids or saved sandbox names), metadata (every key and value must
        match), or both (only the ids whose metadata matches). ids alone takes sandboxes
        in any status; metadata alone takes your sandboxes that aren't stopped yet, at
        most 200 a call, and "more" is True when others match: call again, or use
        destroy_matching(). One already stopped counts as destroyed. discard_volume_changes
        is as in Sandbox.destroy().

        Returns {"destroyed": [ids], "notFound": [refs], "failed": [{"id", "code",
        "message"}], "more": bool}. Neither, or an empty list or dict, raises ValueError
        before anything is sent: this never destroys everything."""
        return _wrap(await _threads.run(self._sync.destroy_many, ids, metadata=metadata, discard_volume_changes=discard_volume_changes))

    async def destroy_matching(self, metadata: Dict[str, str], *, discard_volume_changes: bool=False) -> Json:
        """Destroys every sandbox not yet stopped whose metadata has each key and value
        given, calling destroy_many(metadata=...) again while more match. Stops early,
        with "more" still True, when a call destroys none (each one it took failed).
        metadata must have at least one key."""
        return _wrap(await _threads.run(self._sync.destroy_matching, metadata, discard_volume_changes=discard_volume_changes))

    async def execution(self, execution_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.execution, execution_id))

    async def snapshots(self) -> List[Json]:
        return _wrap(await _threads.run(self._sync.snapshots))

    async def delete_snapshot(self, snapshot_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_snapshot, snapshot_id))

    async def start_snapshot(self, snapshot_id: str, count: Optional[int]=None, *, name: Optional[str]=None, timeout_sec: Optional[int]=None, idempotency_key: Optional[str]=None) -> Json:
        """Starts up to 100 running sandboxes from a memory snapshot (sbx.snapshot(name, memory=True)).
        Each carries on from the moment of the save, with its memory, running programs, env and files,
        its own id and no ports. A few start at a time, so a large count can take minutes;
        idempotency_key makes a retry safe. Copies are named <name>-1, <name>-2, ...
        Returns {"sandboxes": [Sandbox, ...], "errors", "totalMs"}."""
        return _wrap(await _threads.run(self._sync.start_snapshot, snapshot_id, count, name=name, timeout_sec=timeout_sec, idempotency_key=idempotency_key))

    async def wallets(self) -> List[Json]:
        """The organization's wallets: name, address, rules. The private key never comes back."""
        return _wrap(await _threads.run(self._sync.wallets))

    async def wallet(self, name: str) -> Json:
        return _wrap(await _threads.run(self._sync.wallet, name))

    async def create_wallet(self, name: str, rules: Optional[Json]=None, private_key: Optional[str]=None) -> Json:
        """Makes a wallet whose key is generated on our servers and never shown. Only an owner or
        admin signed in to the dashboard can; an API key gets 403. It signs nothing until rules are set."""
        return _wrap(await _threads.run(self._sync.create_wallet, name, rules, private_key))

    async def set_wallet_rules(self, name: str, rules: Json) -> Json:
        """Replaces the wallet's rules (a person signed in to the dashboard only)."""
        return _wrap(await _threads.run(self._sync.set_wallet_rules, name, rules))

    async def delete_wallet(self, name: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_wallet, name))

    async def wallet_requests(self, status: Optional[str]=None, wallet: Optional[str]=None, limit: Optional[int]=None) -> List[Json]:
        """What sandboxes asked wallets to sign, newest first. status="held" for those waiting for a person."""
        return _wrap(await _threads.run(self._sync.wallet_requests, status, wallet, limit))

    async def wallet_request(self, request_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.wallet_request, request_id))

    async def secrets(self) -> List[Json]:
        """Names, hosts and last use of the organization's secrets. Values never come back."""
        return _wrap(await _threads.run(self._sync.secrets))

    async def set_secret(self, name: str, value: str, hosts: List[str], rules: Optional[List[Json]]=None, budget: Optional[Json]=None, spend: Optional[Json]=None) -> Json:
        """Adds a secret, or replaces the value and hosts of one with the same name.

        spend is for a card service's key (host api.privacy.com): spending rules in
        cents, {"provider": "privacy", "autoUnder": 5000, "blockOver": 20000,
        "newMerchants": "ask"}. See test_spend_rules.

        rules lists the only calls the key may make, e.g.
        [{"methods": ["POST"], "paths": ["/v1/chat/completions"]}]; `*` matches one
        path part and `**` any number. budget limits use per run (one sandbox, or
        one whole Playground run) and per month: {"perRun": {"requests": 200},
        "perMonth": {"requests": 5000}}. There are no dollar limits. Owners and
        admins are told at 80%; at 100% calls are refused. Left out, both are kept."""
        return _wrap(await _threads.run(self._sync.set_secret, name, value, hosts, rules, budget, spend))

    async def update_secret(self, name: str, hosts: Any=Sandboxes._KEEP, rules: Any=Sandboxes._KEEP, budget: Any=Sandboxes._KEEP, spend: Any=Sandboxes._KEEP) -> Json:
        """Changes a secret's hosts, call rules, budget or spending rules without sending
        the value again. Pass None to clear rules, budget or spend; leave an argument out
        to keep it. An API key can only tighten them."""
        return _wrap(await _threads.run(self._sync.update_secret, name, hosts, rules, budget, spend))

    async def test_spend_rules(self, rules: Json, event: Optional[Json]=None, call: Optional[Json]=None) -> Json:
        """Tries spending rules on one thing without saving or sending anything. Give
        event ({"kind": "card.create", "amountCents": 2500, "cardType": "SINGLE_USE"}) or
        call ({"method": "POST", "path": "/v1/cards", "body": {...}}), a call to Privacy's
        API. Returns {"action": "allow" | "ask" | "block", "reason": ...}. Every plan."""
        return _wrap(await _threads.run(self._sync.test_spend_rules, rules, event, call))

    async def spend_holds(self, status: Optional[str]=None) -> List[Json]:
        """Card actions and charges waiting for a person (status: pending, approved,
        denied, used or expired). Only a person signed in to the dashboard can decide them."""
        return _wrap(await _threads.run(self._sync.spend_holds, status))

    async def roll_secret(self, name: str, value: str, hosts: Optional[List[str]]=None) -> Json:
        """Replaces a secret's value (rolls the key), keeping its allowed hosts,
        rules and budget unless hosts is given. Where the service can be checked
        (Anthropic, OpenAI), the new value is tested first and refused with
        SandboxesError code "key_rejected" if the service turns it down; the old
        value then stays. Running sandboxes use the new value on their next call."""
        return _wrap(await _threads.run(self._sync.roll_secret, name, value, hosts))

    async def test_secret(self, name: str, value: Optional[str]=None) -> Json:
        """Checks a key with its service. Without value, tests the saved one (a
        refusal marks it failing, a pass clears that). With value, tests that
        candidate without saving it or changing anything. Returns {"tested",
        "ok", "status", "service", "message"}; tested is False for hosts that
        can't be checked automatically."""
        return _wrap(await _threads.run(self._sync.test_secret, name, value))

    async def delete_secret(self, name: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_secret, name))

    async def approvals(self) -> List[Json]:
        """Commands waiting for a person to approve or deny them, newest first.
        Only a person signed in to the dashboard can decide; see approval_url()."""
        return _wrap(await _threads.run(self._sync.approvals))

    def dashboard_url(self) -> str:
        """The dashboard that goes with this API address."""
        return self._sync.dashboard_url()

    def approval_url(self, execution_id: Optional[str]=None) -> str:
        return self._sync.approval_url(execution_id)

    async def reservations(self) -> List[Json]:
        return _wrap(await _threads.run(self._sync.reservations))

    async def usage(self, days: Optional[int]=None) -> Json:
        """This month's usage and limits, or the last `days` days."""
        return _wrap(await _threads.run(self._sync.usage, days))

    async def ai_key_usage(self, days: Optional[int]=None, key: Optional[str]=None) -> Json:
        """What your own AI keys (Claude, OpenAI) were used for: every call made or passed on
        with one, by key, where it was used, model and day, with tokens (cache reads and writes
        too) and the cost estimated at list price. `days`: 1 to 400 (default 30); `key`: one key."""
        return _wrap(await _threads.run(self._sync.ai_key_usage, days, key))

    async def contact_support(self, message: str, subject: Optional[str]=None, topic: Optional[str]=None, sandbox_id: Optional[str]=None, run_id: Optional[str]=None) -> Json:
        """Asks a person at Quiet Robot for help with the account, billing or something that isn't
        working. Opens a support request; the answer comes by email to the key's owner and shows in
        support_requests(). Don't put secrets in the message."""
        return _wrap(await _threads.run(self._sync.contact_support, message, subject, topic, sandbox_id, run_id))

    async def support_requests(self) -> List[Json]:
        """The organization's support requests, newest activity first."""
        return _wrap(await _threads.run(self._sync.support_requests))

    async def support_request(self, id: str) -> Json:
        """One support request and its conversation (`messages`), our answers included."""
        return _wrap(await _threads.run(self._sync.support_request, id))

    async def reply_to_support(self, id: str, message: str) -> Json:
        """Adds to a support request. A closed request opens again."""
        return _wrap(await _threads.run(self._sync.reply_to_support, id, message))

    async def storage(self) -> Json:
        """Everything the organization stores, item by item, with its monthly cost and this month's storage bill."""
        return _wrap(await _threads.run(self._sync.storage))

    async def fixed_address(self) -> Json:
        """Your fixed outbound address: {"fixedAddress": {"ip", "createdAt"} or None, "usedByDefault"}.
        The one IPv4 address your sandboxes can leave from, for a database or an API that lets in only
        addresses it knows. Turn it on for a sandbox with egress={"fixedAddress": True} at its start,
        or set_egress(fixed_address=True)."""
        return _wrap(await _threads.run(self._sync.fixed_address))

    async def private_networks(self) -> List[Json]:
        """Your private networks, each with the sandboxes in it: [{"name", "sandboxes": [{"id", "name",
        "status", "host", "address", "ports"}]}]."""
        return _wrap(await _threads.run(self._sync.private_networks))

    async def policy(self) -> Json:
        """Your organization's rules, read-only: {"defaults", "approvalRules",
        "checkpointRisky", ...}. Owners and admins change them on the dashboard's
        Policies page, so an API key can't loosen them."""
        return _wrap(await _threads.run(self._sync.policy))

    async def outbound_check(self) -> Json:
        """Your outbound check's address: {"url"}, null when there is none."""
        return _wrap(await _threads.run(self._sync.outbound_check))

    async def audit(self, before: Optional[int]=None, limit: Optional[int]=None, action: Optional[str]=None, from_time: Any=None, to_time: Any=None) -> List[Json]:
        """The audit log, newest first: up to 1000 events at a time, 100 when left
        out, from from_time on and before to_time. Every one at once: export_audit()."""
        return _wrap(await _threads.run(self._sync.audit, before, limit, action, from_time, to_time))

    async def export_audit(self, *, sandbox_id: Optional[str]=None, action: Optional[str]=None, from_time: Any=None, to_time: Any=None) -> List[Json]:
        """Every event of the audit log that matches, newest first, however many
        there are. sandbox_id takes an id or a name."""
        return _wrap(await _threads.run(self._sync.export_audit, sandbox_id=sandbox_id, action=action, from_time=from_time, to_time=to_time))

    async def templates(self) -> Json:
        """Your templates ("templates") and ours that can start now ("official")."""
        return _wrap(await _threads.run(self._sync.templates))

    async def template(self, id_or_name: str) -> Json:
        """One of your templates by id or name, with its recent builds."""
        return _wrap(await _threads.run(self._sync.template, id_or_name))

    async def create_template(self, name: str, dockerfile: Optional[str]=None, description: Optional[str]=None, warm_pool: Optional[int]=None, wait: bool=True, timeout_sec: float=1800, on_log: Optional[Callable[[str], Any]]=None, files: Optional[Union[str, bytes, 'os.PathLike[str]']]=None, start: Optional[Json]=None, cpus: Optional[int]=None, memory_mb: Optional[int]=None, image: Optional[str]=None) -> Json:
        """Builds your own template from a Dockerfile that starts FROM one of ours
        (quietrobot/base, quietrobot/browser, ...) or any public Linux image (node:24),
        or a private image a saved login covers (add_registry). image alone, without a
        dockerfile, makes a template of that image as it is.
        files is the folder COPY and ADD take from (see send_template_files). start is what
        every new sandbox runs: {"cmd": "npm start", "cwd": "/app", "port": 3000}; a create
        waits until something listens on port, or readyCmd exits 0. cpus and memory_mb are the
        size of a sandbox that names none. Builds are billed at Eco rates. wait=True (the default)
        waits until the build is ready, or raises with the build's error. on_log gets the
        build's output as it comes while it waits."""
        return _wrap(await _threads.run(self._sync.create_template, name, dockerfile, description, warm_pool, wait, timeout_sec, _threads.callback(on_log), files, start, cpus, memory_mb, image))

    async def send_template_files(self, files: Union[str, bytes, 'os.PathLike[str]']) -> str:
        """Sends the folder a template's Dockerfile copies from, and returns its id for create_template
        and rebuild_template, which also take the folder itself. Its .dockerignore is followed; without
        one, .git and node_modules stay out. bytes are sent as they are: a gzipped tar, at most 100 MB."""
        return _wrap(await _threads.run(self._sync.send_template_files, files))

    async def rebuild_template(self, id_or_name: str, dockerfile: Optional[str]=None, files: Optional[Union[str, bytes, 'os.PathLike[str]', bool]]=None, start: Optional[Union[Json, bool]]=None, image: Optional[str]=None) -> Json:
        """Builds a template again. What you leave out (dockerfile, files, start) is the last build's;
        False for files or start means none. image takes the place of a dockerfile. Returns the build."""
        return _wrap(await _threads.run(self._sync.rebuild_template, id_or_name, dockerfile, files, start, image))

    async def update_template(self, id_or_name: str, **fields: Any) -> Json:
        """Changes description, warmPool, start, or cpus and memoryMb, without a build. None takes one away."""
        return _wrap(await _threads.run(self._sync.update_template, id_or_name, **_callbacks(fields)))

    async def delete_template(self, id_or_name: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_template, id_or_name))

    async def registries(self) -> List[Json]:
        """Saved logins to private registries: address, username and last use. Passwords never come back."""
        return _wrap(await _threads.run(self._sync.registries))

    async def add_registry(self, address: str, username: str, password: str) -> Json:
        """Saves a login to a private registry, once the registry has accepted it, so templates can start
        from its images. address is a registry (ghcr.io) or part of one (ghcr.io/acme); the longest match
        is used. For Amazon ECR, username is an access key id and password its secret key. An API key only
        adds logins: an owner or admin replaces and deletes them on the dashboard."""
        return _wrap(await _threads.run(self._sync.add_registry, address, username, password))

    async def delete_registry(self, registry_id: str) -> Json:
        """Deletes a login. Owners and admins only: an API key can't."""
        return _wrap(await _threads.run(self._sync.delete_registry, registry_id))

    async def template_build(self, build_id: str) -> Json:
        """A build and the end of its log."""
        return _wrap(await _threads.run(self._sync.template_build, build_id))

    async def wait_for_template(self, id_or_name: str, timeout_sec: float=1800, on_log: Optional[Callable[[str], Any]]=None) -> Json:
        """Waits for a template's newest build: returns the template when it is ready, raises SandboxesError
        build_failed when it failed or was cancelled, also when an older build's image still works.
        on_log gets the build's output as it comes."""
        return _wrap(await _threads.run(self._sync.wait_for_template, id_or_name, timeout_sec, _threads.callback(on_log)))

    async def execution_preview(self, execution_id: str) -> Json:
        """The newest preview of a command that waits for approval. Raises SandboxesError (404, "no_preview") when it has none."""
        return _wrap(await _threads.run(self._sync.execution_preview, execution_id))

    async def preview_execution(self, execution_id: str, wait: float=180) -> Json:
        """Tries a command that waits for approval on a copy of its sandbox and says what it changed there. The sandbox
        isn't touched and the command keeps waiting. Waits up to `wait` seconds for the result (0 returns at once), then
        answers with status "running". Read "verdict" ("changes", "no_changes" or "unclear", which never means safe),
        "headline" and "report". On Pro."""
        return _wrap(await _threads.run(self._sync.preview_execution, execution_id, wait))

    async def undo(self, execution_id: str) -> Json:
        """Undoes a command: puts the sandbox's files back as they were just before it ran.
        Works for commands that were held for approval or ran with sudo, which save the files
        first; others raise SandboxesError. The current files are saved as a snapshot first.
        Returns {"sandbox", "savedSnapshot"}."""
        return _wrap(await _threads.run(self._sync.undo, execution_id))

    async def volumes(self) -> List[Json]:
        """Folders kept between sandboxes. Attach one with create(volumes=[{"name": ..., "path": ...}])."""
        return _wrap(await _threads.run(self._sync.volumes))

    async def create_volume(self, name: str, mode: Optional[str]=None, durability: Optional[str]=None) -> Json:
        """mode "shared" is a live folder many sandboxes mount at once (refused while not offered).
        durability (shared only): "peer" (default: a write survives the loss of a machine) or "local" (faster, but the last few seconds of writes can be lost if the machine fails)."""
        return _wrap(await _threads.run(self._sync.create_volume, name, mode, durability))

    async def get_volume(self, volume_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.get_volume, volume_id))

    async def delete_volume(self, volume_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_volume, volume_id))

    async def browser_purchases(self, status: Optional[str]=None) -> List[Json]:
        """Purchases browser agents asked to make, across the organization, newest first. A person
        approves them on the Approvals page; sandbox.request_purchase makes one."""
        return _wrap(await _threads.run(self._sync.browser_purchases, status))

    async def browser_logins(self) -> List[Json]:
        """Saved logins: websites a person signed in to once. Start a sandbox signed in with
        create(template="browser-agent", browser_login=name). Cookies and storage are never returned."""
        return _wrap(await _threads.run(self._sync.browser_logins))

    async def create_browser_login(self, name: str, sites: List[str]) -> Json:
        """An empty saved login. Sign in next with start_browser_login_sign_in, then save_browser_login."""
        return _wrap(await _threads.run(self._sync.create_browser_login, name, sites))

    async def get_browser_login(self, login_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.get_browser_login, login_id))

    async def update_browser_login(self, login_id: str, sites: List[str]) -> Json:
        return _wrap(await _threads.run(self._sync.update_browser_login, login_id, sites))

    async def delete_browser_login(self, login_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_browser_login, login_id))

    async def start_browser_login_sign_in(self, login_id: str, url: Optional[str]=None) -> Json:
        """Starts a 30-minute browser sandbox open at the site (or url). Sign in from its live view,
        then call save_browser_login with its id."""
        return _wrap(await _threads.run(self._sync.start_browser_login_sign_in, login_id, url))

    async def save_browser_login(self, login_id: str, sandbox_id: str) -> Json:
        """Saves what a running sandbox's browser is signed in to, replacing the saved copy."""
        return _wrap(await _threads.run(self._sync.save_browser_login, login_id, sandbox_id))

    async def set_browser_login_credentials(self, login_id: str, username: Optional[str]=None, password: Optional[str]=None, totp_secret: Optional[str]=None) -> Json:
        """Sets the login's vault: what Sandbox.fill_login types into the page. Write-only:
        no call returns the values. Arguments left as None keep what's stored; pass "" to clear one.
        totp_secret is the two-step setup key (base32, or an otpauth:// link)."""
        return _wrap(await _threads.run(self._sync.set_browser_login_credentials, login_id, username, password, totp_secret))

    async def clear_browser_login_credentials(self, login_id: str) -> Json:
        """Removes the vault's username, password and two-step key. The saved login is kept."""
        return _wrap(await _threads.run(self._sync.clear_browser_login_credentials, login_id))

    async def captcha_solver(self) -> Json:
        """Your own CAPTCHA-solving account: which service, whether it is on and the per-sandbox
        limit. Off unless an owner or admin turns it on, signed in to the dashboard. The key is never returned."""
        return _wrap(await _threads.run(self._sync.captcha_solver))

    async def domains(self, sandbox_id: Optional[str]=None) -> List[Json]:
        """Your own domains for shared ports, such as demo.example.com; with sandbox_id, that sandbox's."""
        return _wrap(await _threads.run(self._sync.domains, sandbox_id))

    async def add_domain(self, hostname: str, sandbox_id: Optional[str]=None, port: Optional[int]=None) -> Json:
        """Opens a shared port on your own domain. Set the record in ["dns"]["cname"] where you manage the domain's
        DNS, then call verify_domain. Share the port first (sandbox.ports.expose), or point the domain later."""
        return _wrap(await _threads.run(self._sync.add_domain, hostname, sandbox_id, port))

    async def get_domain(self, domain: str) -> Json:
        """One domain, by its name or id."""
        return _wrap(await _threads.run(self._sync.get_domain, domain))

    async def verify_domain(self, domain: str) -> Json:
        """Reads the domain's DNS now. While its status stays "pending", "problem" says what is missing."""
        return _wrap(await _threads.run(self._sync.verify_domain, domain))

    async def point_domain(self, domain: str, sandbox_id: Optional[str], port: Optional[int]) -> Json:
        """Moves a domain to another sandbox's port at once, with no DNS change. None for both: it opens nothing."""
        return _wrap(await _threads.run(self._sync.point_domain, domain, sandbox_id, port))

    async def remove_domain(self, domain: str) -> Json:
        return _wrap(await _threads.run(self._sync.remove_domain, domain))

    async def browser_proxies(self) -> List[Json]:
        """Ways out for the Quiet Robot Agent Browser's traffic: create(browser={"proxy": name}).
        Addresses and passwords are never returned."""
        return _wrap(await _threads.run(self._sync.browser_proxies))

    async def put_browser_proxy(self, name: str, url: str, country: Optional[str]=None) -> Json:
        """Adds a proxy, or replaces the one with that name. url: http://user:pass@host:port.
        country (like "de") sets the browser's time zone and language."""
        return _wrap(await _threads.run(self._sync.put_browser_proxy, name, url, country))

    async def get_browser_proxy(self, proxy_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.get_browser_proxy, proxy_id))

    async def delete_browser_proxy(self, proxy_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_browser_proxy, proxy_id))

    async def webhooks(self) -> Json:
        """{"webhooks": [...], "events": [every event name]}."""
        return _wrap(await _threads.run(self._sync.webhooks))

    async def create_webhook(self, url: str, events: Optional[List[str]]=None, description: Optional[str]=None) -> Json:
        """Adds an endpoint. The answer carries its signing secret, shown this once.
        events defaults to sandbox.*, approval.*, volume.save_failed and run.*
        (flow runs started, finished, failed, stopped, cancelled or waiting for a person)."""
        return _wrap(await _threads.run(self._sync.create_webhook, url, events, description))

    async def update_webhook(self, webhook_id: str, **fields: Any) -> Json:
        """Changes url, events, description or enabled."""
        return _wrap(await _threads.run(self._sync.update_webhook, webhook_id, **_callbacks(fields)))

    async def delete_webhook(self, webhook_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.delete_webhook, webhook_id))

    async def test_webhook(self, webhook_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.test_webhook, webhook_id))

    async def rotate_webhook_secret(self, webhook_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.rotate_webhook_secret, webhook_id))

    async def webhook_deliveries(self, webhook_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.webhook_deliveries, webhook_id))

    async def redeliver_webhook(self, webhook_id: str, delivery_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.redeliver_webhook, webhook_id, delivery_id))

    async def search_logs(self, q: Optional[str]=None, *, sandbox_id: Optional[str]=None, kind: Optional[str]=None, failed: bool=False, from_time: Any=None, to_time: Any=None, before: Optional[int]=None, limit: Optional[int]=None, output_chars: Optional[int]=None) -> Json:
        """What happened in your sandboxes, newest first: {"entries", "next", "from"}.
        q is words in a command, what it printed, or a host it connected to. kind
        is activity (the default), commands, network or all. The last 24 hours
        unless from_time says otherwise. Pass "next" back as before for older
        entries; it is None when there are none. Secrets we recognize are hidden."""
        return _wrap(await _threads.run(self._sync.search_logs, q, sandbox_id=sandbox_id, kind=kind, failed=failed, from_time=from_time, to_time=to_time, before=before, limit=limit, output_chars=output_chars))

    async def search_all_logs(self, q: Optional[str]=None, *, source: Optional[str]=None, kind: Optional[str]=None, failed: bool=False, from_time: Any=None, to_time: Any=None, before: Optional[str]=None, limit: Optional[int]=None, output_chars: Optional[int]=None) -> Json:
        """Searches sandboxes, Playground runs and GitHub jobs at once, newest first:
        {"items", "next", "from", "leftOut", "jobLogs"}. source is all (the default),
        sandboxes, runs or jobs. Pass "next" back as before for older ones. leftOut
        names what took too long to search. The rest is as in search_logs()."""
        return _wrap(await _threads.run(self._sync.search_all_logs, q, source=source, kind=kind, failed=failed, from_time=from_time, to_time=to_time, before=before, limit=limit, output_chars=output_chars))

    async def trace(self, ref: str, *, before: Any=None) -> Json:
        """One sandbox (id or name) or one Playground run (run_...) laid out in
        time: {"spans", "events", ...}, its commands, their results and what went wrong. Pass "next" back as
        before for what came earlier."""
        return _wrap(await _threads.run(self._sync.trace, ref, before=before))

    async def alerts(self, *, state: Optional[str]=None, run: Optional[str]=None, limit: Optional[int]=None) -> Json:
        """Playground runs that need a look, newest first ({"alerts": [...]}): stuck,
        failing again and again, or costing far more than usual. state is open
        (the default), muted or cleared. An alert never stops a run."""
        return _wrap(await _threads.run(self._sync.alerts, state=state, run=run, limit=limit))

    async def mute_alert(self, alert_id: str, *, minutes: Optional[int]=None) -> Json:
        """Mutes an alert for some minutes, or for the rest of its run."""
        return _wrap(await _threads.run(self._sync.mute_alert, alert_id, minutes=minutes))

    async def unmute_alert(self, alert_id: str) -> Json:
        return _wrap(await _threads.run(self._sync.unmute_alert, alert_id))

    async def alert_settings(self) -> Json:
        """When a run raises an alert, who is emailed, and what goes to Slack."""
        return _wrap(await _threads.run(self._sync.alert_settings))

    async def update_alert_settings(self, changes: Json) -> Json:
        """Changes the fields given, such as {"stalledMinutes": 60}, and keeps the
        rest. None turns a rule off. "flows" is replaced whole. "slack" takes
        {"url": ...}, a Slack incoming webhook, which gets a test message first, and
        "events" (problem, paused, answer, finished); None stops it. The checks and
        Slack are on Pro and up."""
        return _wrap(await _threads.run(self._sync.update_alert_settings, changes))

    async def telemetry_export(self) -> Json:
        """Where sandbox activity is sent ({"export": {...} or None, "usage": {...}}).
        An owner or admin sets the address in the dashboard, under OpenTelemetry."""
        return _wrap(await _threads.run(self._sync.telemetry_export))

    async def test_telemetry_export(self) -> Json:
        """Sends one test record of each signal that is on, and says what your tool answered to each."""
        return _wrap(await _threads.run(self._sync.test_telemetry_export))

    async def __aenter__(self) -> "AsyncSandboxes":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        with contextlib.suppress(SandboxesError):
            await self.close()


_TWINS: Dict[type, Any] = {
    Wallet: AsyncWallet,
    Channels: AsyncChannels,
    Graphs: AsyncGraphs,
    Recipes: AsyncRecipes,
    Agents: AsyncAgents,
    Tries: AsyncTries,
    Flows: AsyncFlows,
    GitHubRunners: AsyncGitHubRunners,
    Runs: AsyncRuns,
    Process: AsyncProcess,
    Terminal: AsyncTerminal,
    Files: AsyncFiles,
    Ports: AsyncPorts,
    Tokens: AsyncTokens,
    Ssh: AsyncSsh,
    Sandbox: AsyncSandbox,
    Sandboxes: AsyncSandboxes,
}
