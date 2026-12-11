"""A self-hosted environment worker whose tools run in Quiet Robot sandboxes."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import anyio
from anthropic import AsyncAnthropic
from anthropic.lib.environments import EnvironmentWorker
from quietrobot_sandboxes import Sandboxes

from ._session import SessionSandbox
from ._tools import quietrobot_toolset


class QuietRobotWorker:
    """Anthropic's `EnvironmentWorker`, with Claude's tools run in Quiet Robot.

    Each session gets its own sandbox, kept (paused) between messages, and each
    burst of work shows as a live run in the Agent Playground.

    Args:
      environment_id: The self-hosted environment (`env_...`). Default: `ANTHROPIC_ENVIRONMENT_ID`.
      environment_key: Its key from the Console. Default: `ANTHROPIC_ENVIRONMENT_KEY`.
      sandboxes: A Quiet Robot client. Default: `Sandboxes()`, which reads `QR_API_KEY`.
      template: The sandbox template, e.g. "python". Default: your account's default.
      create: More arguments for `Sandboxes.create`, e.g. `{"egress": {...}, "secrets": [...]}`.
      guards: The Playground run's guards: `maxLoops`, `timeSec`, `budgetUsd` (sandbox spend).
      playground: False to run the tools without a Playground run.
      concurrency: How many tasks this worker takes at once (default 1). Each is a
        session's work from a message until it goes idle.
      **worker_options: Passed to `EnvironmentWorker`, e.g. `max_idle`.
    """

    def __init__(
        self,
        *,
        environment_id: Optional[str] = None,
        environment_key: Optional[str] = None,
        sandboxes: Optional[Sandboxes] = None,
        template: Optional[str] = None,
        create: Optional[Dict[str, Any]] = None,
        guards: Optional[Dict[str, Any]] = None,
        playground: bool = True,
        concurrency: int = 1,
        **worker_options: Any,
    ):
        environment_id = environment_id or os.environ.get("ANTHROPIC_ENVIRONMENT_ID")
        environment_key = environment_key or os.environ.get("ANTHROPIC_ENVIRONMENT_KEY")
        if not environment_id or not environment_key:
            raise ValueError("Set ANTHROPIC_ENVIRONMENT_ID and ANTHROPIC_ENVIRONMENT_KEY, or pass them.")
        self.sandboxes = sandboxes or Sandboxes()
        self.template = template
        self.create = create
        self.guards = guards
        self.playground = playground
        #: session id -> sandbox id, so a session's next message finds its sandbox quickly.
        self.known: Dict[str, str] = {}
        if concurrency < 1:
            raise ValueError("concurrency is at least 1")
        # Memory stores would land on this machine, where the sandbox can't see them.
        worker_options.setdefault("memory_sync_interval", None)
        worker_id = worker_options.pop("worker_id", None)
        client = AsyncAnthropic(auth_token=environment_key)
        #: One EnvironmentWorker per task taken at once; each polls with its own worker id.
        self.workers = [
            EnvironmentWorker(
                client,
                environment_id=environment_id,
                environment_key=environment_key,
                tools=self.tools_for,
                worker_id=f"{worker_id}-{i}" if worker_id and concurrency > 1 else worker_id,
                **worker_options,
            )
            for i in range(concurrency)
        ]
        self.worker = self.workers[0]

    def tools_for(self, ctx: Any) -> List[Any]:
        """The tools for one piece of a session's work (the worker calls this)."""
        session = ctx.session
        agent = getattr(session, "agent", None)
        title = getattr(session, "title", None) or getattr(agent, "name", None) or "session"
        box = SessionSandbox(
            self.sandboxes,
            session.id,
            name=f"Claude: {title}",
            agent_id=getattr(agent, "id", None),
            template=self.template,
            create=self.create,
            playground=self.playground,
            guards=self.guards,
            known=self.known,
        )
        return quietrobot_toolset(box)

    async def run(self) -> None:
        """Takes the environment's work until stopped: `concurrency` tasks at a time."""
        if len(self.workers) == 1:
            await self.worker.run()
            return
        async with anyio.create_task_group() as tg:
            for worker in self.workers:
                tg.start_soon(worker.run)

    async def handle_item(self, **kwargs: Any) -> None:
        """Handles one piece of work and returns (see `EnvironmentWorker.handle_item`)."""
        await self.worker.handle_item(**kwargs)
