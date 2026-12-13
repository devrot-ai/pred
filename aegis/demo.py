"""Synthetic store and local payment provider. No network or real money."""

import json
from uuid import uuid4

from .engine import Recorder, encode
from .storage import is_postgres

NAME = "Refund agent"
FAULTS = ("database", "receipt", "none")


def is_sandbox(run):
    # Also recognize refund traces written by the first release.
    config = run["config"]
    return (
        run["workflow"] == NAME
        and isinstance(config, dict)
        and set(config) == {"order", "fault", "window"}
        and isinstance(config["order"], str)
        and config["order"].startswith("ORD-")
        and config["fault"] in FAULTS
        and type(config["window"]) is int
    )


class Sandbox:
    def __init__(self, path, *, queued=False):
        if queued and not is_postgres(path):
            raise ValueError("Background jobs require PostgreSQL")
        self.queued = queued
        self.store = Recorder(path)
        with self.store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS provider (
                    key TEXT PRIMARY KEY, receipt TEXT
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY, receipt TEXT
                );
            """)

    def lookup(self, key):
        with self.store.db() as db:
            row = db.execute(
                "SELECT receipt FROM provider WHERE key=?", (key,)
            ).fetchone()
            return json.loads(row["receipt"]) if row else None

    def pay(self, data, key, lose_response):
        receipt = {**data, "refund_id": "rf_" + uuid4().hex[:10], "state": "settled"}
        with self.store.db() as db:
            db.execute(
                "INSERT INTO provider VALUES(?,?) ON CONFLICT(key) DO NOTHING",
                (key, encode(receipt)),
            )
        if lose_response:
            raise TimeoutError("Provider response lost")
        return self.lookup(key)

    def workflow(self, t, config):
        order = config["order"]
        ticket = t.step(
            "Read support ticket",
            {"order": order},
            lambda x: {
                **x,
                "message": "My headphones arrived damaged. Please refund my order.",
            },
        )
        item = t.step(
            "Look up order",
            {"order": ticket["order"]},
            lambda x: {**x, "amount_cents": 8490, "age_days": 12, "currency": "USD"},
        )
        decision = t.step(
            "Evaluate refund",
            {"item": item, "window_days": config["window"], "model": "local-policy-v1"},
            lambda x: {"approved": x["item"]["age_days"] <= x["window_days"]},
            kind="model",
        )
        if not decision["approved"]:
            return
        receipt = t.step(
            "Issue refund",
            {
                "order": order,
                "amount_cents": item["amount_cents"],
                "currency": item["currency"],
            },
            lambda data, key: self.pay(data, key, config["fault"] == "receipt"),
            kind="action",
            key="refund:" + order,
            reconcile=self.lookup,
        )

        def update(data, key):
            with self.store.db() as db:
                db.execute("INSERT INTO orders VALUES(?,?)", (order, data["refund_id"]))
            return {"order": order, "status": "refunded"}

        # An availability probe fails before any write intent is reserved.
        def check(data):
            if config["fault"] == "database":
                raise TimeoutError("Order database unavailable. Write has not started.")
            return {"ready": True}

        t.step("Check database", {"target": "orders"}, check)

        def lookup_update(key):
            with self.store.db() as db:
                row = db.execute(
                    "SELECT receipt FROM orders WHERE id=?", (order,)
                ).fetchone()
                if row and row["receipt"] == receipt["refund_id"]:
                    return {"order": order, "status": "refunded"}
                return None

        t.step(
            "Update order",
            receipt,
            update,
            kind="action",
            key="update:" + order,
            reconcile=lookup_update,
        )

    def _dispatch(self, config, **options):
        if self.queued:
            return self.store.enqueue(NAME, config, **options)
        return self.store.run(NAME, self.workflow, config, **options)

    def start(self, fault="database", window=30):
        return self._dispatch(
            {
                "order": "ORD-" + uuid4().hex[:8].upper(),
                "fault": fault,
                "window": window,
            },
        )

    def get(self, rid):
        run = self.store.read(rid)
        if not is_sandbox(run):
            raise KeyError(rid)
        return run

    def replay(self, rid, checkpoint, window):
        config = self.get(rid)["config"]
        if checkpoint > 2 and window != config["window"]:
            raise ValueError(
                "Restart at or before Evaluate refund to change the policy"
            )
        return self._dispatch(
            {**config, "fault": "none", "window": window},
            parent=rid,
            checkpoint=checkpoint,
        )

    def inspect(self, rid):
        run = self.get(rid)
        order = run["config"]["order"]
        with self.store.db() as db:
            count = db.execute(
                "SELECT count(*) AS total FROM provider WHERE key=?",
                ("refund:" + order,),
            ).fetchone()["total"]
            updated = db.execute("SELECT 1 FROM orders WHERE id=?", (order,)).fetchone()
        return {
            **run,
            "ledger": {
                "refunds": count,
                "updated": bool(updated),
                "receipt": self.lookup("refund:" + order),
            },
        }

    def regression(self, rid):
        """Export the ancestry, excluding sibling branches and random IDs."""
        path = []
        while rid:
            run = self.get(rid)
            path.append(
                (
                    run["config"]["fault"],
                    run["config"]["window"],
                    run["checkpoint"],
                    run["status"],
                    [s.get("origin", s["status"]) for s in run["steps"]],
                )
            )
            rid = run["parent"]
        records = ",\n    ".join(repr(r) for r in reversed(path))
        return f'''"""Replay this branch from scratch with pytest. Sibling forks are excluded."""
from aegis.demo import Sandbox

# Fault, policy days, cached steps, expected result, event origins.
PATH = [
    {records}
]


def test_refund_recovery(tmp_path):
    demo = Sandbox(tmp_path / "test.sqlite3")
    run = None
    paid = updated = False
    for fault, window, checkpoint, status, origins in PATH:
        if run is None:
            run = demo.start(fault=fault, window=window)
        else:
            run = demo.replay(run["id"], checkpoint, window)
        assert run["status"] == status
        # Siblings may have saved a provider receipt before this run.
        # Compare action outcomes independently of that shared cache.
        for step, origin in zip(run["steps"], origins, strict=True):
            if step["kind"] == "action" and origin in ("receipt", "reconciled", "executed"):
                assert step["origin"] in ("receipt", "reconciled", "executed")
            else:
                assert step.get("origin", step["status"]) == origin
        if window >= 12:
            paid = True
            updated |= status == "ok"
        ledger = demo.inspect(run["id"])["ledger"]
        assert ledger["refunds"] == int(paid)
        assert ledger["updated"] == updated
        if paid:
            assert ledger["receipt"]["amount_cents"] == 8490
        if status == "ok" and window >= 12:
            assert run["steps"][3]["output"] == ledger["receipt"]

    if run["status"] != "ok":
        checkpoint = sum(s["status"] == "ok" for s in run["steps"])
        retry = demo.replay(run["id"], checkpoint, run["config"]["window"])
        assert retry["status"] == "ok"
        ledger = demo.inspect(retry["id"])["ledger"]
        assert ledger["refunds"] == 1
        assert ledger["updated"]
        assert ledger["receipt"] == retry["steps"][3]["output"]
'''
