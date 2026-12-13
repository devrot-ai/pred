"""PostgreSQL jobs. A dedicated session owns each run until its trace closes."""

import inspect
import socket
from contextlib import closing
from uuid import uuid4

from .engine import Blocked, Trace
from .storage import connect


class Worker:
    def __init__(self, store, workflows, *, name=None):
        if not store.postgres:
            raise ValueError("Workers require a PostgreSQL database")
        if not workflows or any(
            not callable(fn) or inspect.iscoroutinefunction(fn)
            for fn in workflows.values()
        ):
            raise ValueError("Register at least one synchronous workflow")
        self.store = store
        self.workflows = dict(workflows)
        self.name = name or f"{socket.gethostname()}-{uuid4().hex[:6]}"

    def _claim(self, db):
        # Session locks survive step commits, but disappear when the worker dies.
        # Lock only one ID at a time, then recheck for completion by a competitor.
        with db:
            candidates = db.execute(
                """
                SELECT r.id FROM jobs j JOIN runs r ON r.id=j.run
                WHERE r.status IN ('queued','running') AND r.workflow=ANY(?)
                ORDER BY r.started,r.id
            """,
                (list(self.workflows),),
            ).fetchall()
            for candidate in candidates:
                rid = candidate["id"]
                locked = db.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(?,17)) AS acquired",
                    (rid,),
                ).fetchone()
                if not locked["acquired"]:
                    continue
                changed = db.execute(
                    """UPDATE runs SET status='running'
                    WHERE id=? AND status IN ('queued','running')""",
                    (rid,),
                ).rowcount
                if changed:
                    db.execute(
                        "UPDATE jobs SET worker=?, attempts=attempts+1 WHERE run=?",
                        (self.name, rid),
                    )
                    return rid
                db.execute("SELECT pg_advisory_unlock(hashtextextended(?,17))", (rid,))
        return None

    def run_once(self):
        """Claim one registered job, or return None when none are available."""
        with closing(connect(self.store.path)) as db:
            rid = self._claim(db)
            if not rid:
                return None
            run = self.store.read(rid)
            prefix = []
            if run["parent"]:
                parent = self.store.read(run["parent"])
                prefix = parent["steps"][: run["checkpoint"]]
            completed = []
            for event in run["steps"]:
                if event["status"] != "ok":
                    break
                completed.append(event)
            if len(completed) > len(prefix):
                prefix = completed
            trace = Trace(self.store, rid, prefix, db, run["config"])
            trace.preserved = len(completed)
            if run["job"]["attempts"] > 3:
                return trace._finish(
                    Blocked("Worker interrupted three times. Inspect before resuming.")
                )
            # A failure recorded just before process death is still a failure.
            if run["steps"] and run["steps"][-1]["status"] in ("blocked", "failed"):
                event = run["steps"][-1]
                error = Blocked if event["status"] == "blocked" else RuntimeError
                return trace._finish(error(event["error"]))
            return self.store._execute(trace, self.workflows[run["workflow"]])
