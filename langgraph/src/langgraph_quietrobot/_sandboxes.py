"""Finds or starts the sandbox for a graph thread, so a node or a tool gets the
same sandbox back when the graph resumes, even in another process."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from quietrobot_sandboxes import Sandbox, Sandboxes, SandboxesError

# Metadata keys a sandbox is tagged with, so it can be found again.
KEY = "langgraph_key"
THREAD = "langgraph_thread"


class SandboxManager:
    """Starts one sandbox per key and finds it again later.

    A key is "<thread id>:<node or tool group>". The sandbox is tagged with it
    (metadata), so a graph that resumes after an approval, or in a new
    process, gets the same sandbox and the same files back.

    template, timeout_sec and auto_pause_sec apply to every sandbox it
    starts; create= passes anything else Sandboxes.create takes (egress,
    secrets, cpus, ...). Sandboxes pause after auto_pause_sec idle seconds
    (none is billed for CPU while paused) and any command wakes them.
    """

    def __init__(
        self,
        client: Optional[Sandboxes] = None,
        *,
        template: Optional[str] = None,
        timeout_sec: int = 3600,
        auto_pause_sec: Optional[int] = 300,
        create: Optional[Dict[str, Any]] = None,
    ):
        self._client = client
        self.template = template
        self.timeout_sec = timeout_sec
        self.auto_pause_sec = auto_pause_sec
        self.create_args = dict(create or {})
        self._cache: Dict[str, Sandbox] = {}
        self._lock = threading.Lock()

    @property
    def client(self) -> Sandboxes:
        if self._client is None:
            self._client = Sandboxes()
        return self._client

    def get(self, key: str, thread_id: str, template: Optional[str] = None) -> Sandbox:
        """The sandbox for this key: from memory, then from the API by tag, else a new one."""
        with self._lock:
            sbx = self._cache.get(key)
            if sbx is None:
                sbx = self._find(key) or self._start(key, thread_id, template)
                self._cache[key] = sbx
            return sbx

    def forget(self, key: str) -> None:
        with self._lock:
            self._cache.pop(key, None)

    def _find(self, key: str) -> Optional[Sandbox]:
        for status in ("running", "paused"):
            try:
                rows = self.client.list(status=status)
            except SandboxesError:
                return None
            for row in rows:
                if (row.get("metadata") or {}).get(KEY) == key:
                    return Sandbox(self.client, row)
        return None

    def _start(self, key: str, thread_id: str, template: Optional[str]) -> Sandbox:
        args = dict(self.create_args)
        metadata = dict(args.pop("metadata", None) or {})
        metadata.update({KEY: key, THREAD: thread_id})
        args.setdefault("timeout_sec", self.timeout_sec)
        if self.auto_pause_sec:
            args.setdefault("auto_pause_sec", self.auto_pause_sec)
        t = template or self.template
        if t:
            args.setdefault("template", t)
        return self.client.create(metadata=metadata, **args)

    def sandboxes(self, thread_id: Optional[str] = None) -> List[Sandbox]:
        """This manager's running and paused sandboxes, for one thread or all of them."""
        out = []
        for status in ("running", "paused"):
            for row in self.client.list(status=status):
                md = row.get("metadata") or {}
                if KEY in md and (thread_id is None or md.get(THREAD) == thread_id):
                    out.append(Sandbox(self.client, row))
        return out

    def close(self, thread_id: Optional[str] = None) -> int:
        """Destroys the sandboxes of a thread (or of every thread). Returns how many."""
        n = 0
        for sbx in self.sandboxes(thread_id):
            try:
                sbx.destroy()
                n += 1
            except SandboxesError:
                pass
        with self._lock:
            for k in [k for k, s in self._cache.items() if thread_id is None or k.startswith(f"{thread_id}:")]:
                del self._cache[k]
        return n
