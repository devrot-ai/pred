import json

import pytest
from fastapi.testclient import TestClient

from aegis import Recorder
from aegis.pricing import load_rates
from aegis.web import create_app


@pytest.mark.parametrize(
    "invalid",
    [
        {},
        {"x": {}},
        {"x": {"input": True, "output": 0}},
        {"x": {"input": -2, "output": 0}},
        {"x": {"input": 0, "output": "?"}},
    ],
)
def test_bad_rates(tmp_path, invalid):
    file = tmp_path / "rates.json"
    file.write_text(json.dumps(invalid))
    with pytest.raises(ValueError):
        load_rates(file)


def test_cost_on_comparison_and_cached_run(tmp_path):
    path = tmp_path / "db.sqlite3"
    store = Recorder(path)
    rates = tmp_path / "rates.json"
    rates.write_text('{"small":{"input":0.25,"output":1.5}}')

    def agent(t, c):
        t.step(
            "model",
            {"model": c["model"]},
            lambda _: {"usage": c["usage"]},
            kind="model",
        )

    cfg = {"model": "small", "usage": {"prompt_tokens": 400, "completion_tokens": 100}}
    first = store.run("chat", agent, cfg)
    replay = store.run("chat", agent, cfg, parent=first["id"], checkpoint=1)
    client = TestClient(create_app(path, rates=load_rates(rates)))
    diff = client.get(f"/api/runs/{replay['id']}/compare/{first['id']}").json()
    assert float(diff["base"]["estimated_usd"]) == 0.00025
    assert diff["current"]["estimated_usd"] == "0"
    for config in [
        {**cfg, "model": "other"},
        {**cfg, "usage": None},
        {**cfg, "usage": {"prompt_tokens": 100}},
    ]:
        row = store.run("chat", agent, config)
        assert (
            client.get("/api/runs/" + row["id"]).json()["summary"]["estimated_usd"]
            is None
        )
