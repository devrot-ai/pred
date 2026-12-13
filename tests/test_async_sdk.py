import asyncio
import threading

import pytest

from aegis import Recorder
from aegis.graph import traced_node


@pytest.fixture
def store(tmp_path):
    return Recorder(tmp_path / "async.sqlite3")


def test_replay_across_sync_and_async(store):
    calls = []

    def sync(t, c):
        t.step("model", c, lambda x: {"response": x}, kind="model")

    async def async_agent(t, c):
        async def invoke(x):
            calls.append(x)
            return {"response": x}

        await t.step("model", c, invoke, kind="model")

    a = store.run("agent", sync, {"a": 1})

    async def scenario():
        b = await store.arun(
            "agent", async_agent, a["config"], parent=a["id"], checkpoint=1
        )
        assert b["steps"][0]["origin"] == "cached"
        changed = {"a": 2}
        blocked = await store.arun(
            "agent", async_agent, changed, parent=b["id"], checkpoint=1
        )
        assert blocked["status"] == "blocked"
        c = await store.arun("agent", async_agent, changed, parent=b["id"])
        assert c["status"] == "ok"
        assert calls == [changed]
        return c

    c = asyncio.run(scenario())
    assert (
        store.run("agent", sync, c["config"], parent=c["id"], checkpoint=1)["steps"][0][
            "origin"
        ]
        == "cached"
    )
    with pytest.raises(TypeError):
        store.run("agent", async_agent, {})


def test_synchronous_callback_uses_worker(store):
    async def workflow(trace, c):
        await trace.step("thread", {}, lambda _: threading.get_ident())

    run = asyncio.run(store.arun("worker", workflow, {}))
    assert run["steps"][0]["output"] != threading.get_ident()


def test_cancel_after_settlement(store):
    async def scenario():
        settled = asyncio.Event()
        calls = []

        async def pay(data, key):
            calls.append(key)
            settled.set()
            await asyncio.Event().wait()

        async def verify(key):
            return {"id": key}

        async def agent(t, c):
            await t.step(
                "pay", {}, pay, key="payment-1", kind="action", reconcile=verify
            )

        job = asyncio.create_task(store.arun("refund", agent, {}))
        await asyncio.wait_for(settled.wait(), timeout=5)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        prior = store.read(store.history()[0]["id"])
        assert prior["status"] == prior["steps"][0]["status"] == "blocked"
        for origin in ("reconciled", "receipt"):
            run = await store.arun("refund", agent, {}, parent=prior["id"])
            assert run["status"] == "ok"
            assert run["steps"][0]["origin"] == origin
        assert calls == ["payment-1"]

    asyncio.run(scenario())


def test_concurrent_runs_same_key(store):
    calls = []

    async def pay(data, key):
        calls.append(key)
        await asyncio.sleep(0.02)
        return {"id": key}

    async def agent(t, c):
        await t.step("pay", {}, pay, key="payment", kind="action")

    async def scenario():
        return await asyncio.gather(
            *(store.arun("orders", agent, {}) for _ in range(8))
        )

    results = asyncio.run(scenario())
    assert calls == ["payment"]
    assert sum(r["steps"][0].get("origin") == "executed" for r in results) == 1
    assert all(r["status"] in {"ok", "blocked"} for r in results)


def test_overlapping_steps_on_one_trace_fail(store):
    async def workflow(t, c):
        async def pause(data):
            await asyncio.sleep(0.05)
            return data

        await asyncio.gather(t.step("a", {}, pause), t.step("b", {}, pause))

    run = asyncio.run(store.arun("bad", workflow, {}))
    assert run["status"] == "failed"
    assert all(s["status"] != "running" for s in run["steps"])


def test_async_chat_cached(store, monkeypatch):
    calls = []

    def fake(data, key, publish):
        calls.append(data)
        publish("par")
        return {"message": "partial"}

    monkeypatch.setattr("aegis.engine.stream_text", fake)

    async def workflow(t, c):
        await t.chat("chat", model="fixture", messages=[])

    run = asyncio.run(store.arun("chat", workflow, {}))
    cached = asyncio.run(
        store.arun("chat", workflow, {}, parent=run["id"], checkpoint=1)
    )
    assert cached["steps"][0]["origin"] == "cached"
    assert len(calls) == 1


def test_graph_action_adapter(store):
    calls = []

    def pay(state, key):
        calls.append(key)
        return {"paid": True}

    def agent(trace, config):
        node = traced_node(
            trace, "charge", pay, kind="action", key=lambda x: x["order"]
        )
        node(config)

    for _ in range(2):
        assert store.run("graph", agent, {"order": "invoice-1"})["status"] == "ok"
    assert calls == ["invoice-1"]


def test_langgraph_branch(store):
    pytest.importorskip("langgraph.graph")
    from examples.graph_triage import compare_policies

    first, fork = asyncio.run(compare_policies(store))
    assert first["steps"][1]["output"]["queue"] == "support"
    assert fork["steps"][0]["origin"] == "cached"
    assert fork["steps"][1]["output"]["queue"] == "billing-review"


def test_repeated_cancellation_drains_thread(store):
    started = threading.Event()
    release = threading.Event()

    def slow(_):
        started.set()
        assert release.wait(5)
        return True

    async def agent(trace, config):
        await trace.step("worker", {}, slow)

    async def scenario():
        task = asyncio.create_task(store.arun("worker", agent, {}))
        assert await asyncio.to_thread(started.wait, 5)
        try:
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    record = store.read(store.history()[0]["id"])
    assert record["status"] == "blocked"
    assert record["steps"][0]["status"] == "failed"


def test_async_entry_rejects_sync_agent(store):
    with pytest.raises(TypeError):
        asyncio.run(store.arun("wrong", lambda t, c: None, {}))
    assert store.history() == []
