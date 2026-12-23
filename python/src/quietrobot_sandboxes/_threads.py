"""Runs our blocking client from asyncio. A call takes a thread of our own pool, never one of the event loop's
default executor, so a thousand sandboxes waiting for a command can't hold up the rest of a program."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import os
import queue
import threading
from typing import Any, AsyncIterator, Callable, Iterator, List, Optional, TypeVar

T = TypeVar("T")

#: A thread with nothing to do ends after this many seconds, and its connection with it.
_IDLE_SECONDS = 30.0

_lock = threading.Lock()
_idle: "List[_Worker]" = []
_call = threading.local()


def _after_fork() -> None:
    """A forked child has none of its parent's threads, and nobody to release a lock one of them held."""
    global _lock
    _lock = threading.Lock()
    _idle.clear()


if hasattr(os, "register_at_fork"):  # not on Windows, which has no fork
    os.register_at_fork(after_in_child=_after_fork)


class Cancelled(BaseException):
    """The task that waited for this call was cancelled. Ends the thread's work at its next request."""


def check_cancelled() -> None:
    stop: Optional[threading.Event] = getattr(_call, "stop", None)
    if stop is not None and stop.is_set():
        raise Cancelled


class _Worker(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="quietrobot-sandboxes", daemon=True)
        self.jobs: "queue.SimpleQueue[Callable[[], Callable[[], None]]]" = queue.SimpleQueue()

    def run(self) -> None:
        while True:
            try:
                job = self.jobs.get(timeout=_IDLE_SECONDS)
            except queue.Empty:
                with _lock:
                    if self not in _idle:
                        continue  # a job is on its way
                    _idle.remove(self)
                return
            answer = job()
            # Free before the answer is out: a caller that goes on with its next call gets this thread, and
            # its open connection, again.
            with _lock:
                _idle.append(self)
            answer()
            del job, answer


def _submit(job: Callable[[], Callable[[], None]]) -> None:
    with _lock:
        worker = _idle.pop() if _idle else None
    if worker is None:
        worker = _Worker()
        worker.start()
    worker.jobs.put(job)


async def run(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """fn(*args, **kwargs) in a thread. When the awaiting task is cancelled, the call stops at its next request."""
    loop = asyncio.get_running_loop()
    done: "asyncio.Future[T]" = loop.create_future()
    stop = threading.Event()
    context = contextvars.copy_context()

    def settle(value: Any, error: Optional[BaseException]) -> None:
        if done.done():
            return
        if error is None:
            done.set_result(value)
        else:
            done.set_exception(error)

    def job() -> Callable[[], None]:
        value: Any = None
        error: Optional[BaseException] = None
        _call.stop = stop
        try:
            value = context.run(fn, *args, **kwargs)
        except StopIteration:
            error = RuntimeError("the call raised StopIteration")  # a future can't carry one
        except BaseException as e:  # noqa: BLE001 (it is raised where the call is awaited)
            error = e
        finally:
            _call.stop = None

        def answer() -> None:
            try:
                loop.call_soon_threadsafe(settle, value, error)
            except RuntimeError:
                pass  # the loop was closed meanwhile

        return answer

    _submit(job)
    try:
        return await done
    except asyncio.CancelledError:
        stop.set()
        raise


async def call(fn: Callable[..., Any], *args: Any) -> Any:
    """Calls a callback on the event loop, awaiting it when it is async."""
    r = fn(*args)
    return await r if inspect.isawaitable(r) else r


def callback(fn: Optional[Callable[..., Any]]) -> Optional[Callable[..., Any]]:
    """A callback, sync or async, for code that runs in one of our threads: it runs on the event loop."""
    if fn is None:
        return None
    loop = asyncio.get_running_loop()

    def from_thread(*args: Any) -> Any:
        check_cancelled()
        answer = asyncio.run_coroutine_threadsafe(call(fn, *args), loop)  # type: ignore[arg-type]
        return answer.result()

    return from_thread


_END = object()


async def iterate(items: Iterator[T]) -> AsyncIterator[T]:
    """A blocking iterator as an async one."""
    it = iter(items)
    while True:
        item = await run(next, it, _END)
        if item is _END:
            return
        yield item  # type: ignore[misc]
