"""Sequential workflow recorder. Each completed step is a checkpoint."""

import inspect
import json
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from time import perf_counter_ns, time_ns
from uuid import uuid4

from .chat import DEFAULT_URL, stream_text, validate_endpoint
from .storage import connect, is_postgres


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


class Blocked(Exception):
    """Continuing would risk an unsafe side effect or invalid replay."""


class Recorder:
    def __init__(self, path="aegis.sqlite3"):
        self.path = path
        self.postgres = is_postgres(path)
        with self.db() as db:
            if not self.postgres:
                db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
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
            if self.postgres:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS jobs (
                        run TEXT PRIMARY KEY REFERENCES runs(id),
                        worker TEXT, attempts INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS pending_runs ON runs(started)
                        WHERE status IN ('queued','running');
                """)

    @contextmanager
    def db(self):
        with closing(connect(self.path)) as db, db:
            yield db

    def history(self, workflow=None):
        with self.db() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id, workflow, parent, checkpoint, started, status FROM runs
                   WHERE CAST(? AS TEXT) IS NULL OR workflow=? ORDER BY started DESC,id DESC""",
                    (workflow, workflow),
                )
            ]

    def read(self, run_id):
        with self.db() as db:
            db.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
                if self.postgres
                else "BEGIN"
            )
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            events = db.execute(
                "SELECT payload FROM events WHERE run=? ORDER BY position", (run_id,)
            )
            job = (
                db.execute(
                    "SELECT worker, attempts FROM jobs WHERE run=?", (run_id,)
                ).fetchone()
                if self.postgres
                else None
            )
            return {
                **row,
                **({"job": dict(job)} if job else {}),
                "config": json.loads(row["config"]),
                "steps": [json.loads(e["payload"]) for e in events],
            }

    def run(self, name, workflow, config, *, parent=None, checkpoint=0):
        """Re-enter the workflow and substitute outputs before the checkpoint."""
        if inspect.iscoroutinefunction(workflow):
            raise TypeError("Use await store.arun(...) for an async workflow")
        trace = self._start(name, config, parent, checkpoint)
        return self._execute(trace, workflow)

    def _execute(self, trace, workflow):
        try:
            result = workflow(trace, trace.config)
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise TypeError("Use await store.arun(...) for an async workflow")
        except BaseException as exc:
            run = trace._finish(exc)
            if not isinstance(exc, Exception):
                raise
            return run
        return trace._finish()

    async def arun(self, name, workflow, config, *, parent=None, checkpoint=0):
        """Run a sequential async workflow without blocking the caller's event loop."""
        from .asyncio_sdk import run_async

        return await run_async(self, name, workflow, config, parent, checkpoint)

    def enqueue(self, name, config, *, parent=None, checkpoint=0):
        """Queue a registered synchronous workflow. Only JSON data crosses processes."""
        if not self.postgres:
            raise ValueError("Background jobs require PostgreSQL")
        return self._start(name, config, parent, checkpoint, queued=True)

    def _start(self, name, config, parent, checkpoint, *, queued=False):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Provide a workflow name")
        source = self.read(parent) if parent else None
        if source and (
            source["workflow"] != name or source["status"] in ("running", "queued")
        ):
            raise ValueError("Choose a finished run of the same workflow")
        steps = source["steps"] if source else []
        if not 0 <= checkpoint <= len(steps) or any(
            s["status"] != "ok" for s in steps[:checkpoint]
        ):
            raise ValueError("Cannot skip an incomplete step")
        run_id = uuid4().hex
        # One connection per trace keeps the WAL open between independent commits.
        # Async calls can move between executor threads but never overlap on a trace.
        db = connect(self.path)
        try:
            payload = encode(config)
            with db:
                db.execute(
                    "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        name,
                        parent,
                        checkpoint,
                        payload,
                        datetime.now(UTC).isoformat(),
                        "queued" if queued else "running",
                        None,
                    ),
                )
                if queued:
                    db.execute("INSERT INTO jobs(run) VALUES(?)", (run_id,))
            if queued:
                db.close()
                return self.read(run_id)
            return Trace(self, run_id, steps[:checkpoint], db, json.loads(payload))
        except BaseException:
            db.close()
            raise

    def _reserve(self, key, request):
        # Commit intent before calling the provider. A second worker may only look up.
        with self.db() as db:
            inserted = db.execute(
                "INSERT INTO effects VALUES(?,?,NULL) ON CONFLICT(key) DO NOTHING",
                (key, request),
            ).rowcount
            prior = db.execute("SELECT * FROM effects WHERE key=?", (key,)).fetchone()
        if prior["request"] != request:
            raise Blocked("Action key already reserved for different inputs")
        if prior["receipt"] is not None:
            return "receipt", json.loads(prior["receipt"])
        return ("executed" if inserted else "reconciled"), None

    def _confirm(self, key, receipt):
        if receipt is None:
            raise Blocked(f"No verified receipt for {key}. Action suppressed.")
        with self.db() as db:
            db.execute(
                "UPDATE effects SET receipt=? WHERE key=? AND receipt IS NULL",
                (encode(receipt), key),
            )
            saved = db.execute(
                "SELECT receipt FROM effects WHERE key=?", (key,)
            ).fetchone()["receipt"]
            if saved != encode(receipt):
                raise Blocked("Conflicting receipts for the same action")
        return receipt


def outcome(exc):
    if exc is None:
        return "ok", None
    return (
        "blocked" if isinstance(exc, Blocked) else "failed"
    ), f"{type(exc).__name__}: {exc}"


class Trace:
    def __init__(self, recorder, run_id, prefix, db, config):
        self._db = db
        self.config = config
        self.recorder = recorder
        self.run_id = run_id
        self.prefix = prefix
        self.position = 0
        self.preserved = 0

    def _finish(self, exc=None):
        if exc is None and self.position < len(self.prefix):
            exc = Blocked("Workflow ended before the selected checkpoint")
        status, error = outcome(exc)
        try:
            with self._db as db:
                db.execute(
                    "UPDATE runs SET status=?, error=? WHERE id=?",
                    (status, error, self.run_id),
                )
            return self.recorder.read(self.run_id)
        finally:
            self._db.close()

    def _save(self, index, event):
        # During worker recovery, retain completed events and their original timings.
        if index < self.preserved:
            return
        with self._db as db:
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

    def _prepare(self, name, inputs, kind, key):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Provide a step name")
        if kind not in {"tool", "model", "action"} or (kind == "action") != bool(key):
            raise ValueError("Use kind='action' with a nonempty key for writes")
        index = self.position
        request = encode({"name": name, "inputs": inputs, "kind": kind, "key": key})
        event = json.loads(request)
        self.position += 1
        if index >= len(self.prefix):
            self._save(index, {**event, "status": "running", "ms": 0})
        return Step(self, index, event, request)

    def step(self, name, inputs, invoke, *, kind="tool", key=None, reconcile=None):
        """invoke receives inputs. For an action it also receives the stable key."""
        step = self._prepare(name, inputs, kind, key)
        try:
            origin, result = step.resolve()
            if origin == "executed":
                result = invoke(inputs, key) if key else invoke(inputs)
            elif origin == "reconciled":
                result = reconcile(key) if reconcile else None
            return step.complete(origin, result)
        except BaseException as exc:
            if step.fail(exc):
                raise step.unknown(exc) from exc
            raise


class Step:
    """Shared rules for sync and async execution. User code runs outside SQL transactions."""

    def __init__(self, trace, index, event, request):
        self.trace = trace
        self.index = index
        self.event = event
        self.request = request
        self.key = event["key"]
        self.started = perf_counter_ns()
        self.start_unix_ns = str(time_ns())
        self.reserved = False
        self.saved = False

    def resolve(self):
        if self.index < len(self.trace.prefix):
            prior = self.trace.prefix[self.index]
            if encode({k: prior[k] for k in self.event}) != self.request:
                raise Blocked("Inputs changed before checkpoint. Fork earlier.")
            return "cached", prior["output"]
        if self.key:
            origin, result = self.trace.recorder._reserve(self.key, self.request)
            self.reserved = origin == "executed"
            return origin, result
        return "executed", None

    def save(self, **details):
        elapsed = round((perf_counter_ns() - self.started) / 1_000_000, 3)
        self.trace._save(
            self.index,
            {
                **self.event,
                **details,
                "ms": elapsed,
                "start_unix_ns": self.start_unix_ns,
            },
        )
        self.saved = True

    def complete(self, origin, result):
        if self.key and origin in ("executed", "reconciled"):
            self.trace.recorder._confirm(self.key, result)
        snapshot = encode(result)
        self.save(output=json.loads(snapshot), origin=origin, status="ok")
        return json.loads(snapshot)

    def unknown(self, exc):
        return Blocked(
            f"Unknown outcome for {self.key}. Reconcile before retrying. {exc}"
        )

    def fail(self, exc):
        ambiguous = self.reserved and not isinstance(exc, Blocked)
        status, error = outcome(self.unknown(exc) if ambiguous else exc)
        self.save(status=status, error=error)
        return ambiguous and isinstance(exc, Exception)
