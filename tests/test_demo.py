import pytest
from fastapi.testclient import TestClient

from aegis.demo import FAULTS, Sandbox
from aegis.web import create_app


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(tmp_path / "demo.sqlite3")


@pytest.mark.parametrize("fault", FAULTS)
def test_replay_at_every_checkpoint(sandbox, fault, monkeypatch):
    original = sandbox.start(fault)
    assert (
        original["status"]
        == {"none": "ok", "database": "failed", "receipt": "blocked"}[fault]
    )
    last = sum(s["status"] == "ok" for s in original["steps"])
    monkeypatch.setattr(sandbox, "pay", lambda *a: pytest.fail("payment reissued"))
    for point in range(last, -1, -1):
        replay = sandbox.replay(original["id"], point, 30)
        assert replay["status"] == "ok"
        assert all(s["origin"] == "cached" for s in replay["steps"][:point])
        ledger = sandbox.inspect(replay["id"])["ledger"]
        assert ledger["updated"] and ledger["refunds"] == 1
        assert ledger["receipt"] == replay["steps"][3]["output"]
        if fault == "receipt" and point == last:
            assert replay["steps"][3]["origin"] == "reconciled"
    assert sandbox.get(original["id"]) == original


def test_branches_are_not_rollbacks(sandbox):
    original = sandbox.start()
    denied = sandbox.replay(original["id"], 2, 7)
    assert denied["steps"][-1]["output"] == {"approved": False}
    assert sandbox.inspect(denied["id"])["ledger"]["refunds"] == 1
    with pytest.raises(ValueError):
        sandbox.replay(original["id"], 3, 7)


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("fork", [False, True])
def test_api_and_export(tmp_path, fault, fork):
    client = TestClient(create_app(tmp_path / "api.db"))
    assert client.get("/").status_code == 200
    assert client.get("/api/runs").json() == []
    root = client.post("/api/runs", json={"fault": fault}).json()
    url = "/api/runs/" + root["id"]
    assert client.get(url).json()["ledger"]["refunds"] == 1
    if fork:
        for days in (7, 20):
            child = client.post(url + "/fork", json={"checkpoint": 2, "window": days})
            assert child.status_code == 201
            url = "/api/runs/" + child.json()["id"]
    test = client.get(url + "/test")
    assert test.status_code == 200
    namespace = {}
    exec(test.text, namespace)  # noqa: S102 - generated locally from this test fixture
    namespace["test_refund_recovery"](tmp_path)


def test_api_errors(tmp_path):
    client = TestClient(create_app(tmp_path / "api.db"))
    assert client.get("/api/runs/missing").status_code == 404
    assert client.post("/api/runs", json={"fault": "invalid"}).status_code == 422
    rid = client.post("/api/runs", json={}).json()["id"]
    url = "/api/runs/" + rid + "/fork"
    assert client.post(url, json={"checkpoint": 5, "window": 30}).status_code == 409
    assert client.post(url, json={"checkpoint": 2, "window": 0}).status_code == 422


def test_second_sibling_export(tmp_path, sandbox):
    root = sandbox.start("receipt")
    sandbox.replay(root["id"], 3, 30)
    second = sandbox.replay(root["id"], 3, 30)
    namespace = {}
    exec(sandbox.regression(second["id"]), namespace)  # noqa: S102 - local fixture
    namespace["test_refund_recovery"](tmp_path)
