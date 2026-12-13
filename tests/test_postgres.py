"""Integration tests use a fresh schema inside a dedicated PostgreSQL test database."""

import asyncio
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from aegis import Recorder, Worker
from aegis.demo import NAME, Sandbox
from aegis.live import changes
from aegis.web import create_app


@pytest.fixture
def dsn():
    url = os.getenv("AEGIS_TEST_DB")
    if not url:
        pytest.skip("Set AEGIS_TEST_DB to a disposable PostgreSQL database URL")
    import psycopg
    from psycopg import sql

    name = "test_" + uuid4().hex
    schema = sql.Identifier(name)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            separator = "&" if "?" in url else "?"
            yield url + separator + "options=-csearch_path%3D" + name
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_sqlite_rejects_queue(tmp_path):
    store = Recorder(tmp_path / "test.db")
    with pytest.raises(ValueError):
        store.enqueue("test", {})
    with pytest.raises(ValueError):
        Worker(store, {})


def test_postgres_queue_api(dsn):
    client = TestClient(create_app(dsn, queued=True))
    assert client.get("/healthz").json() == {"queued": True, "storage": "postgresql"}
    demo = Sandbox(dsn)
    worker = Worker(demo.store, {NAME: demo.workflow}, name="worker-a")
    response = client.post("/api/runs", json={"fault": "receipt"})
    assert response.status_code == 202
    first = response.json()
    assert first["status"] == "queued"
    url = "/api/runs/" + first["id"]
    assert client.get(url + "/test").status_code == 409
    assert (
        client.post(url + "/fork", json={"checkpoint": 0, "window": 30}).status_code
        == 409
    )
    result = worker.run_once()
    assert result["status"] == "blocked"
    assert result["job"] == {"worker": "worker-a", "attempts": 1}
    fork = client.post(url + "/fork", json={"checkpoint": 3, "window": 30})
    assert fork.status_code == 202
    recovered = worker.run_once()
    assert recovered["status"] == "ok"
    assert recovered["steps"][3]["origin"] == "reconciled"
    assert recovered["id"] == fork.json()["id"]
    assert worker.run_once() is None
    ledger = client.get("/api/runs/" + recovered["id"]).json()["ledger"]
    assert ledger["updated"] and ledger["refunds"] == 1


def test_worker_dies_after_settlement(dsn):
    demo = Sandbox(dsn, queued=True)
    original = demo.start("none")
    # Terminate the actual process between provider commit and Aegis confirmation.
    child = """
import os
from aegis import Worker
from aegis.demo import Sandbox, NAME
sandbox=Sandbox(os.environ["AEGIS_TEST_CHILD_DB"])
pay=sandbox.pay
def crash(*args):
    pay(*args)
    os._exit(42)
sandbox.pay=crash
Worker(sandbox.store,{NAME:sandbox.workflow}).run_once()
"""
    process = subprocess.run(
        [sys.executable, "-c", child],
        check=False,
        env={**os.environ, "AEGIS_TEST_CHILD_DB": dsn},
        timeout=30,
    )
    assert process.returncode == 42
    interrupted = demo.inspect(original["id"])
    assert interrupted["status"] == "running"
    assert interrupted["ledger"]["refunds"] == 1

    def never(*args):
        pytest.fail("Worker invoked the payment a second time")

    demo.pay = never
    recovered = Worker(demo.store, {NAME: demo.workflow}, name="backup").run_once()
    assert recovered["job"] == {"worker": "backup", "attempts": 2}
    assert recovered["id"] == original["id"]
    assert recovered["steps"][:3] == interrupted["steps"][:3]
    assert recovered["steps"][3]["origin"] == "reconciled"
    assert recovered["status"] == "ok"
    assert demo.inspect(recovered["id"])["ledger"]["updated"]


def test_multiple_workers_and_registry(dsn):
    store = Recorder(dsn)
    other = store.enqueue("not-registered", {})
    ids = {store.enqueue("double", {"n": n})["id"] for n in range(8)}

    def workflow(trace, config):
        trace.step("double", config, lambda data: data["n"] * 2)

    def consume(i):
        worker = Worker(store, {"double": workflow}, name=f"worker-{i}")
        runs = []
        while result := worker.run_once():
            assert result["job"]["attempts"] == 1
            runs.append(result["id"])
        return runs

    with ThreadPoolExecutor(4) as pool:
        finished = [rid for group in pool.map(consume, range(4)) for rid in group]
    assert len(finished) == len(ids) and set(finished) == ids
    assert store.read(other["id"])["status"] == "queued"
    assert all(row["status"] == "ok" for row in store.history("double"))


def test_postgres_async_and_notifications(dsn):
    store = Recorder(dsn)

    async def workflow(trace, config):
        await trace.step("classify", config, lambda _: "support")

    async def scenario():
        listener = changes(dsn)
        try:
            assert await anext(listener) == "data: refresh\n\n"
            change = asyncio.create_task(anext(listener))
            run = await store.arun("async", workflow, {})
            assert run["status"] == "ok"
            assert await asyncio.wait_for(change, 5) == "data: refresh\n\n"
            retry = await store.arun(
                "async", workflow, {}, parent=run["id"], checkpoint=1
            )
            assert retry["steps"][0]["origin"] == "cached"
        finally:
            await listener.aclose()

    asyncio.run(scenario())


def test_postgres_concurrent_reservation(dsn):
    store = Recorder(dsn)
    calls = []

    def handler(data, key):
        calls.append(key)
        return {"settled": True}

    def agent(trace, c):
        trace.step("pay", c, handler, kind="action", key="one")

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: store.run("charge", agent, {}), range(6)))
    assert calls == ["one"]
    assert all(r["status"] in {"blocked", "ok"} for r in results)
    assert store.run("charge", agent, {"amount": 10})["status"] == "blocked"
