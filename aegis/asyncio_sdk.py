"""Async SDK for sequential traces. Independent runs can execute concurrently."""

import asyncio
import inspect
from functools import partial

from .engine import Blocked


async def _blocking(fn, *args, cleanup=None):
    # A worker thread cannot be interrupted. Drain it before its trace is closed.
    task = asyncio.create_task(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as cancelled:
        try:
            # Repeated cancellation must not close SQLite under a running worker.
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
            result = task.result()
        except Exception as exc:
            raise cancelled from exc
        if cleanup:
            await asyncio.to_thread(cleanup, result, cancelled)
        raise


async def _invoke(fn, *args):
    if inspect.iscoroutinefunction(fn):
        return await fn(*args)
    result = await _blocking(fn, *args)
    return await result if inspect.isawaitable(result) else result


class AsyncTrace:
    """Await step and chat in workflow order. Never share a trace across runs."""

    def __init__(self, trace):
        self._trace = trace
        self.run_id = trace.run_id
        self._active = None
        self._closed = False

    async def _serial(self, fn, *args):
        if self._closed:
            raise RuntimeError("Trace is closed")
        if self._active:
            raise RuntimeError("Await one step at a time on each trace")
        self._active = asyncio.create_task(fn(*args))
        try:
            return await self._active
        finally:
            self._active = None

    async def step(
        self, name, inputs, invoke, *, kind="tool", key=None, reconcile=None
    ):
        return await self._serial(
            self._step, name, inputs, invoke, kind, key, reconcile
        )

    async def _step(self, name, inputs, invoke, kind, key, reconcile):
        step = await _blocking(
            self._trace._prepare,
            name,
            inputs,
            kind,
            key,
            cleanup=lambda item, exc: item.fail(exc),
        )
        try:
            origin, result = await _blocking(step.resolve)
            if origin == "executed":
                args = (inputs, key) if key else (inputs,)
                result = await _invoke(invoke, *args)
            elif origin == "reconciled":
                result = await _invoke(reconcile, key) if reconcile else None
            return await _blocking(step.complete, origin, result)
        except BaseException as exc:
            if not step.saved and await _blocking(step.fail, exc):
                raise step.unknown(exc) from exc
            raise

    async def chat(self, name, **options):
        return await self._serial(_blocking, partial(self._trace.chat, name, **options))

    async def _close(self):
        self._closed = True
        if self._active:
            task = self._active
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return True
        return False


async def run_async(store, name, workflow, config, parent, checkpoint):
    if not (
        inspect.iscoroutinefunction(workflow)
        or (callable(workflow) and inspect.iscoroutinefunction(workflow.__call__))
    ):
        raise TypeError("Use store.run(...) for a synchronous workflow")
    trace = await _blocking(
        store._start,
        name,
        config,
        parent,
        checkpoint,
        cleanup=lambda item, exc: item._finish(exc),
    )
    proxy = AsyncTrace(trace)
    try:
        try:
            await workflow(proxy, trace.config)
        finally:
            unfinished = await proxy._close()
        if unfinished:
            raise RuntimeError("Workflow returned with an unfinished step")
    except BaseException as exc:
        failure = exc
        if isinstance(exc, asyncio.CancelledError):
            failure = Blocked(
                "Workflow cancelled. Check outstanding actions before recovery."
            )
        run = await _blocking(trace._finish, failure)
        if not isinstance(exc, Exception):
            raise
        return run
    return await _blocking(trace._finish)
