import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from aegis import Recorder


@pytest.fixture
def store(tmp_path):
    return Recorder(tmp_path / "traces.db")


def test_cached_model_across_restart(store):
    calls = []

    def model(x):
        calls.append(x)
        return {"tokens": [1, 2]}

    def agent(t, c):
        result = t.step("estimate", c, model, kind="model")
        result["tokens"].append(3)

    a = store.run("agent", agent, {"prompt": "a"})
    reopened = Recorder(store.path)
    b = reopened.run("agent", agent, a["config"], parent=a["id"], checkpoint=1)
    assert b["steps"][0]["output"] == {"tokens": [1, 2]}
    assert b["steps"][0]["origin"] == "cached"
    assert len(calls) == 1
    assert reopened.read(a["id"]) == a
    c = store.run("agent", agent, {"prompt": "b"}, parent=a["id"], checkpoint=1)
    assert c["status"] == "blocked" and len(calls) == 1
    d = store.run("agent", agent, {"prompt": "b"}, parent=a["id"])
    assert d["status"] == "ok" and len(calls) == 2


def test_unknown_action_is_never_automatically_reissued(store):
    calls = []

    def charge(x, key):
        calls.append(key)
        raise TimeoutError()

    def workflow(t, c):
        t.step("pay", c, charge, kind="action", key="order-1")

    for _ in range(3):
        assert store.run("a", workflow, {})["status"] == "blocked"
    assert calls == ["order-1"]


def test_parallel_workers_and_conflicting_input(store):
    started = threading.Event()
    release = threading.Event()
    count = []

    def pay(x, key):
        count.append(key)
        started.set()
        assert release.wait(5)
        return {"id": "payment"}

    def flow(t, c):
        t.step("pay", c, pay, kind="action", key="same")

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(store.run, "flow", flow, {"amount": 1})
        assert started.wait(5)
        try:
            assert store.run("flow", flow, {"amount": 1})["status"] == "blocked"
        finally:
            release.set()
        assert first.result()["status"] == "ok"
    assert store.run("flow", flow, {"amount": 1})["steps"][0]["origin"] == "receipt"
    assert store.run("flow", flow, {"amount": 2})["status"] == "blocked"
    assert count == ["same"]


@pytest.mark.parametrize("point", [-1, 1, 2])
def test_invalid_checkpoint(store, point):
    def broken(t, c):
        t.step("fail", {}, lambda _: 1 / 0)

    a = store.run("failure", broken, {})
    assert a["status"] == "failed"
    with pytest.raises(ValueError):
        store.run("failure", broken, {}, parent=a["id"], checkpoint=point)


def test_requires_key(store):
    def bad(t, c):
        t.step("unsafe", {}, lambda _: pytest.fail("must never execute"), kind="action")

    assert store.run("bad", bad, {})["status"] == "failed"


def test_cannot_mix_workflows(store):
    run = store.run("a", lambda t, c: None, {})
    with pytest.raises(ValueError):
        store.run("b", lambda t, c: None, {}, parent=run["id"])
