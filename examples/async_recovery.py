"""Cancel a running async payment after settlement, then recover from its receipt."""

import asyncio
from uuid import uuid4

from aegis import Recorder


async def demonstrate(store):
    settled = asyncio.Event()
    receipts = {}
    calls = []

    async def pay(data, key):
        calls.append(key)
        receipts[key] = {**data, "state": "settled"}
        settled.set()
        await asyncio.Event().wait()  # Simulate a lost response.

    async def lookup(key):
        return receipts.get(key)

    async def workflow(trace, config):
        order = await trace.step(
            "Load order", config, lambda data: {**data, "cents": 8490}
        )
        await trace.step(
            "Issue payment",
            order,
            pay,
            kind="action",
            key="payment:" + order["order"],
            reconcile=lookup,
        )

    async def capture(trace, config):
        nonlocal parent
        parent = trace.run_id
        await workflow(trace, config)

    parent = None
    config = {"order": uuid4().hex}
    task = asyncio.create_task(store.arun("Async payment", capture, config))
    await asyncio.wait_for(settled.wait(), timeout=10)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    replay = await store.arun(
        "Async payment", workflow, config, parent=parent, checkpoint=1
    )
    assert replay["status"] == "ok" and len(calls) == 1
    assert replay["steps"][1]["origin"] == "reconciled"
    print("Cancelled", parent, "recovered", replay["id"], "payment calls", len(calls))


if __name__ == "__main__":
    asyncio.run(demonstrate(Recorder()))
