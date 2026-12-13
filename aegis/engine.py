"""Sequential workflow recorder. Each completed step is a checkpoint."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from time import perf_counter_ns
from uuid import uuid4

from .chat import DEFAULT_URL, stream_text, validate_endpoint


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


class Blocked(Exception):
    """Continuing would risk an unsafe side effect or invalid replay."""


class Recorder:
    def __init__(self, path="aegis.sqlite3"):
        self.path = path
        with self.db() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, workflow TEXT, parent TEXT, checkpoint INTEGER,
                config TEXT, started TEXT, status TEXT, error TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                run TEXT, position INTEGER, payload TEXT, PRIMARY KEY(run, position)
            );
            CREATE TABLE IF NOT EXISTS effects (
                key TEXT PRIMARY KEY, request TEXT, receipt TEXT
            );
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def history(self, workflow=None):
        with self.db() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id, workflow, parent, checkpoint, started, status FROM runs
                   WHERE ? IS NULL OR workflow=? ORDER BY rowid DESC""",
                    (workflow, workflow),
                )
            ]

    def read(self, run_id):
        with self.db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            events = db.execute(
                "SELECT payload FROM events WHERE run=? ORDER BY position", (run_id,)
            )
            return {
                **row,
                "config": json.loads(row["config"]),
                "steps": [json.loads(e[0]) for e in events],
            }

    def run(self, name, workflow, config, *, parent=None, checkpoint=0):
        """Re-enter workflow from the top, substituting recorded outputs before checkpoint."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Provide a workflow name")
        source = self.read(parent) if parent else None
        if source and (source["workflow"] != name or source["status"] == "running"):
            raise ValueError("Choose a finished run of the same workflow")
        steps = source["steps"] if source else []
        if not 0 <= checkpoint <= len(steps) or any(
            s["status"] != "ok" for s in steps[:checkpoint]
        ):
            raise ValueError("Cannot skip an incomplete step")
        run_id = uuid4().hex
        with self.db() as db:
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    name,
                    parent,
                    checkpoint,
                    encode(config),
                    datetime.now(UTC).isoformat(),
                    "running",
                    None,
                ),
            )
        trace = Trace(self, run_id, steps[:checkpoint])
        status, error = "ok", None
        try:
            workflow(trace, json.loads(encode(config)))
            if trace.position < checkpoint:
                raise Blocked("Workflow ended before the selected checkpoint")
        except Exception as exc:  # noqa: BLE001 - persist workflow errors at the run boundary
            status = "blocked" if isinstance(exc, Blocked) else "failed"
            error = f"{type(exc).__name__}: {exc}"
        with self.db() as db:
            db.execute(
                "UPDATE runs SET status=?, error=? WHERE id=?", (status, error, run_id)
            )
        return self.read(run_id)

    def effect(self, key, request, invoke, reconcile):
        # Commit intent before calling the provider. A second worker may only look up.
        with self.db() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO effects VALUES(?,?,NULL)", (key, request)
            ).rowcount
            prior = db.execute("SELECT * FROM effects WHERE key=?", (key,)).fetchone()
        if prior["request"] != request:
            raise Blocked("Action key already reserved for different inputs")
        if prior["receipt"] is not None:
            return json.loads(prior["receipt"]), "receipt"
        if inserted:
            try:
                receipt = invoke(key)
            except Exception as exc:
                raise Blocked(
                    f"Unknown outcome for {key}. Reconcile before retrying. {exc}"
                ) from exc
            origin = "executed"
        else:
            receipt = reconcile(key) if reconcile else None
            origin = "reconciled"
        if receipt is None:
            raise Blocked(f"No verified receipt for {key}. Action suppressed.")
        with self.db() as db:
            db.execute(
                "UPDATE effects SET receipt=? WHERE key=? AND receipt IS NULL",
                (encode(receipt), key),
            )
            saved = db.execute(
                "SELECT receipt FROM effects WHERE key=?", (key,)
            ).fetchone()[0]
            if saved != encode(receipt):
                raise Blocked("Conflicting receipts for the same action")
        return receipt, origin


class Trace:
    def __init__(self, recorder, run_id, prefix):
        self.recorder = recorder
        self.run_id = run_id
        self.prefix = prefix
        self.position = 0

    def _save(self, index, event):
        with self.recorder.db() as db:
            db.execute(
                """INSERT INTO events VALUES(?,?,?)
                   ON CONFLICT(run,position) DO UPDATE SET payload=excluded.payload""",
                (self.run_id, index, encode(event)),
            )

    def chat(self, name, *, model, messages, api_key=None, endpoint=DEFAULT_URL):
        """Stream a text completion into a model step. Credentials stay outside the trace."""
        validate_endpoint(endpoint)
        inputs = {"model": model, "messages": messages, "endpoint": endpoint}
        index = self.position

        def invoke(data):
            def publish(text):
                self._save(
                    index,
                    {
                        "name": name,
                        "kind": "model",
                        "key": None,
                        "inputs": data,
                        "status": "running",
                        "partial": text,
                        "ms": 0,
                    },
                )

            return stream_text(data, api_key, publish)

        return self.step(name, inputs, invoke, kind="model")

    def step(self, name, inputs, invoke, *, kind="tool", key=None, reconcile=None):
        """invoke receives inputs. For an effect it also receives a stable action key."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Provide a step name")
        if kind not in {"tool", "model", "action"} or (kind == "action") != bool(key):
            raise ValueError("Use kind='action' with a nonempty key for writes")
        index = self.position
        self.position += 1
        request = {"name": name, "inputs": inputs, "kind": kind, "key": key}
        snapshot = encode(request)
        event = json.loads(snapshot)
        self._save(index, {**event, "status": "running", "ms": 0})
        start = perf_counter_ns()
        try:
            if index < len(self.prefix):
                prior = self.prefix[index]
                if encode({k: prior[k] for k in request}) != snapshot:
                    raise Blocked("Inputs changed before checkpoint. Fork earlier.")
                result, origin = prior["output"], "cached"
            elif key:
                result, origin = self.recorder.effect(
                    key, snapshot, lambda k: invoke(inputs, k), reconcile
                )
            else:
                result, origin = invoke(inputs), "executed"
            event.update(output=json.loads(encode(result)), origin=origin, status="ok")
            return json.loads(encode(result))
        except Exception as exc:
            event.update(
                status="blocked" if isinstance(exc, Blocked) else "failed",
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        finally:
            event["ms"] = round((perf_counter_ns() - start) / 1_000_000, 3)
            self._save(index, event)
