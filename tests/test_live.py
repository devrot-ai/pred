import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from aegis import Recorder
from aegis.live import changes
from aegis.web import create_app


@pytest.fixture
def store(tmp_path):
    return Recorder(tmp_path / "sdk.db")


def test_live_events_across_connections(store):
    async def watch():
        stream = changes(store.path, interval=0.005)
        try:
            assert await anext(stream) == "data: refresh\n\n"
            Recorder(store.path).run("external", lambda t, c: None, {})
            assert await asyncio.wait_for(anext(stream), 1) == "data: refresh\n\n"
        finally:
            await stream.aclose()

    asyncio.run(watch())


def test_custom_workflow_in_progress_and_read_only(store):
    client = TestClient(create_app(store.path))
    entered, release = threading.Event(), threading.Event()

    def workflow(trace, c):
        def step(x):
            entered.set()
            assert release.wait(10)
            return "done"

        trace.step("wait", c, step)

    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(store.run, "Workflow <1>", workflow, {})
        assert entered.wait(5)
        try:
            row = client.get("/api/runs").json()[0]
            url = "/api/runs/" + row["id"]
            assert row["status"] == "running"
            assert client.get(url).json()["steps"][0]["status"] == "running"
        finally:
            release.set()
        assert task.result()["status"] == "ok"
    assert client.get(url).json()["steps"][0]["output"] == "done"
    assert client.get(url + "/test").status_code == 404
    assert (
        client.post(url + "/fork", json={"checkpoint": 0, "window": 30}).status_code
        == 404
    )


def test_compare_handles_repeated_and_inserted_steps(store):
    def workflow(t, config):
        for name in config:
            t.step(name, {}, lambda _: 42)

    a = store.run("sample", workflow, ["first", "repeat", "repeat", "last"])
    b = store.run("sample", workflow, ["repeat", "extra", "repeat", "last"])
    c = store.run("other", workflow, [])
    client = TestClient(create_app(store.path))
    url = "/api/runs/" + b["id"] + "/compare/"
    rows = client.get(url + a["id"]).json()["rows"]
    assert [r["changes"] for r in rows] == [
        ["removed"],
        ["position"],
        [],
        [],
        ["added"],
    ]
    assert rows[2]["occurrence"] == 2
    assert client.get(url + c["id"]).status_code == 409
    assert client.get(url + "unknown").status_code == 404


def test_streaming_usage_and_no_network_on_replay(store, monkeypatch):
    calls = []

    def lines():
        yield 'data: {"choices":[{"delta":{"content":"Hello"}}]}'
        live = store.read(store.history()[0]["id"])
        assert live["steps"][0]["partial"] == "Hello"
        yield 'data: {"choices":[{"delta":{"content":"!"},"finish_reason":"stop"}]}'
        yield 'data: {"choices":[],"usage":{"total_tokens":19}}'
        yield "data: [DONE]"

    @contextmanager
    def stream(method, url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer test-secret"
        calls.append(kwargs["json"])
        yield type(
            "Response", (), {"is_success": True, "iter_lines": staticmethod(lines)}
        )()

    monkeypatch.setattr(httpx, "stream", stream)

    def agent(t, c):
        t.chat("Answer", model=c["model"], messages=[], api_key="test-secret")

    first = store.run("chat", agent, {"model": "a"})
    assert first["status"] == "ok"
    assert first["steps"][0]["output"]["message"] == "Hello!"
    assert "test-secret" not in json.dumps(first)
    cached = store.run("chat", agent, first["config"], parent=first["id"], checkpoint=1)
    assert len(calls) == 1
    client = TestClient(create_app(store.path))
    diff = client.get(f"/api/runs/{cached['id']}/compare/{first['id']}").json()
    assert diff["base"]["tokens"] == 19
    assert diff["current"]["tokens"] == 0
    assert diff["rows"][0]["changes"] == ["origin"]


@pytest.mark.parametrize(
    "data",
    [
        "",
        "data: [DONE]",
        'data: {"error":"private"}',
        'data: {"choices":[{"delta":{"content":"part"}}]}',
    ],
)
def test_incomplete_stream_is_never_a_checkpoint(store, monkeypatch, data):
    @contextmanager
    def stream(*args, **kwargs):
        yield httpx.Response(200, text=data)

    monkeypatch.setattr(httpx, "stream", stream)

    def flow(t, c):
        t.chat("test", model="test", messages=[])

    run = store.run("chat", flow, {})
    assert run["status"] == "failed"
    assert "private" not in json.dumps(run)
    with pytest.raises(ValueError):
        store.run("chat", flow, {}, parent=run["id"], checkpoint=1)


def test_rejects_endpoint_credentials_before_logging(store):
    def flow(t, c):
        t.chat(
            "test",
            model="test",
            messages=[],
            endpoint="https://example.org/chat?key=private",
        )

    run = store.run("chat", flow, {})
    assert run["status"] == "failed"
    assert "private" not in json.dumps(run)
