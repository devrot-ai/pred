import json

import pytest
from fastapi.testclient import TestClient

from aegis import Recorder
from aegis.access import initialize, rotate
from aegis.web import create_app


@pytest.fixture
def spaces(tmp_path):
    path = tmp_path / "spaces"
    keys = initialize(path, ["north", "south"])
    return path, keys, TestClient(create_app(workspaces=path))


def auth(key):
    return {"Authorization": "Bearer " + key}


def test_anonymous_and_invalid_credentials(spaces):
    path, keys, client = spaces
    assert client.get("/").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/live").status_code == 401
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/runs", headers=auth("wrong")).status_code == 401
    assert client.post("/api/runs", json={}).status_code == 401
    assert client.get("/api/session", headers=auth(keys["north"]["viewer"])).json() == {
        "name": "north",
        "role": "viewer",
        "protected": True,
    }
    assert keys["north"]["viewer"] not in (path / "access.json").read_text()


def test_workspace_isolation_across_all_run_routes(spaces):
    _, keys, client = spaces
    a, b = [auth(keys[name]["editor"]) for name in ("north", "south")]
    first = client.post("/api/runs", headers=a, json={}).json()["id"]
    second = client.post("/api/runs", headers=b, json={}).json()["id"]
    assert [x["id"] for x in client.get("/api/runs", headers=b).json()] == [second]
    for path in (
        first,
        first + "/test",
        first + "/compare/" + second,
        second + "/compare/" + first,
    ):
        assert client.get("/api/runs/" + path, headers=b).status_code == 404
    assert (
        client.post(
            f"/api/runs/{first}/fork", headers=b, json={"window": 30, "checkpoint": 2}
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/runs/{first}", headers=a).headers["cache-control"]
        == "no-store"
    )


def test_same_action_key_is_independent(spaces):
    path, _, _ = spaces
    results = []

    def agent(t, c):
        t.step(
            "charge",
            {},
            lambda x, k: results.append(c) or {"id": c},
            kind="action",
            key="order:1",
        )

    for name in ("north", "south"):
        run = Recorder(path / f"{name}.sqlite3").run("payment", agent, name)
        assert run["status"] == "ok"
    assert results == ["north", "south"]


def test_viewer_can_inspect_and_download_but_not_write(spaces):
    _, keys, client = spaces
    editor, viewer = [auth(keys["north"][role]) for role in ("editor", "viewer")]
    rid = client.post("/api/runs", headers=editor, json={}).json()["id"]
    assert client.get(f"/api/runs/{rid}/test", headers=viewer).status_code == 200
    assert client.post("/api/runs", headers=viewer, json={}).status_code == 403
    assert (
        client.post(
            f"/api/runs/{rid}/fork",
            headers=viewer,
            json={"checkpoint": 1, "window": 30},
        ).status_code
        == 403
    )
    assert len(client.get("/api/runs", headers=viewer).json()) == 1


def test_rotation_preserves_other_keys_and_data(spaces):
    path, keys, client = spaces
    old = auth(keys["north"]["editor"])
    rid = client.post("/api/runs", headers=old, json={}).json()["id"]
    new = rotate(path, "north", "editor")
    restarted = TestClient(create_app(workspaces=path))
    assert restarted.get("/api/session", headers=old).status_code == 401
    for token in (new, keys["north"]["viewer"]):
        assert restarted.get("/api/runs/" + rid, headers=auth(token)).status_code == 200


def test_existing_database_key(tmp_path):
    key = "a" * 48
    client = TestClient(create_app(tmp_path / "demo.db", access_key=key))
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/runs", headers=auth(key)).json() == []
    with pytest.raises(ValueError):
        create_app(tmp_path / "db", access_key="")


@pytest.mark.parametrize(
    "names", [[], ["."], ["one", "one"], ["../outside"], ["UPPER"]]
)
def test_names_are_restricted(tmp_path, names):
    with pytest.raises(ValueError):
        initialize(tmp_path / "new", names)


def test_duplicate_digests_fail_closed(spaces):
    root, _, _ = spaces
    file = root / "access.json"
    manifest = json.loads(file.read_text())
    manifest["north"]["viewer"] = manifest["south"]["editor"]
    file.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        create_app(workspaces=root)
