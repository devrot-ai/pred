# Aegis · Time-travel debugger for Python agents

A refund settles. The network drops the response. Is it safe to try again?

Aegis records each step, forks a run at a checkpoint and looks up ambiguous writes before continuing. The included sandbox lets you break the workflow and inspect the recovery without an API key or real payments.

![Aegis dashboard showing a failed database check after a settled refund](docs/dashboard.png)

## Run locally

Use Python 3.11+ in a fresh virtual environment.

```bash
git clone https://github.com/devrot-ai/pred.git
cd pred
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
aegis serve
```

On Windows PowerShell activate with `.venv\Scripts\Activate.ps1`. Open [the debugger](http://127.0.0.1:8000) or [the API docs](http://127.0.0.1:8000/docs). The first launch seeds a failed run in `aegis.sqlite3`. Use `aegis --db another.sqlite3 serve --port 8080` for a separate workspace.

## A one-minute walkthrough

1. Inspect **Check database**. The order write hasn't started. The sandbox ledger already shows one $84.90 refund.
2. Click **Resume run**. Steps 1–4 come from the trace. The database check and order update run with the injected fault removed. Compare the new trace with its parent.
3. Choose **New run → Payment receipt lost**. The payment commits but the agent gets a timeout. Resume and inspect **Issue refund**. The origin is **Reconciled** because the provider confirmed the outcome.
4. Choose **Fork run → Evaluate refund**, set the window to 7 days and create the fork. The 12-day-old order is declined. The earlier refund stays in the ledger. A fork never reverses history.
5. **Export test** downloads a standalone pytest scenario for the selected branch. Run `python -m pytest path/to/test_refund_....py` in the same environment. The test reconstructs the ancestry with fresh IDs in a temporary database. It excludes siblings.

The dashboard currently visualizes the bundled refund workflow. Its policy is a deterministic local function. The Python recorder also works with your own synchronous workflows.

## Record a model call

```python
from aegis import Recorder

store = Recorder("tickets.sqlite3")

def agent(trace, config):
    ticket = trace.step("Read ticket", {"id": 42}, lambda x: {"text": "Arrived broken"})
    trace.step("Classify", {"text": ticket["text"], "prompt": config["prompt"]},
               lambda x: {"category": "damage"}, kind="model")

a = store.run("support", agent, {"prompt": "Choose a category"})
b = store.run("support", agent, a["config"], parent=a["id"], checkpoint=2)
assert [s["origin"] for s in b["steps"]] == ["cached", "cached"]
```

Replace the lambda with a synchronous model client. [examples/model.py](examples/model.py) includes an optional Chat Completions example. Supply `AEGIS_CHAT_KEY` and `AEGIS_CHAT_MODEL` in the environment and run `python examples/model.py`. The first request can incur charges. The replay uses the recorded response. Only override `AEGIS_CHAT_URL` with a trusted endpoint because it receives the key.

### Replay contract

- A checkpoint is the **number of completed steps to reuse**. Zero recomputes from the beginning. Aegis re-enters the workflow and verifies the name, kind, key and JSON inputs of each cached step. Include prompt, model version and other meaningful inputs. Change the workflow name when changing incompatible logic.
- Put every nondeterministic operation in a step. Code outside steps runs again. Use JSON-compatible values. Inspect the returned run's `status` and `error` because workflow exceptions become trace data.
- Mark writes explicitly. Supply a stable business key, unique across the database, and pass it through to an idempotent provider. The callback must return a verified JSON receipt. The reconciliation function must be read-only and return a verified receipt or `None`.

```python
receipt = trace.step(
    "Refund", {"order": order_id, "cents": 8490},
    lambda data, key: provider.refund(data, idempotency_key=key),
    kind="action", key=f"store-1:refund:{order_id}",
    reconcile=provider.lookup_by_key,
)
```

SQLite commits a unique action intent before invoking the handler. A repeat with matching inputs reuses its receipt. If the outcome is unknown, Aegis attempts reconciliation on the next run. A missing receipt or changed request blocks execution. Inspect [the implementation](aegis/engine.py) and [the sandbox](aegis/demo.py).

## Verification

```bash
python -m pytest -q
python -m ruff check .
aegis demo --fault receipt
python examples/benchmark.py --trials 100
```

The benchmark alternates database outages and lost receipts. It counts calls to the payment handler, checks receipts and order state, and reports elapsed resume time including local SQLite operations. A development run on Linux with Python 3.12 completed 100 recoveries with 100 payment calls. These are sequential synthetic scenarios. Timing depends on storage and excludes external network latency.

## Scope and limits

- Local, single-user prototype with SQLite and FastAPI. There is no authentication, encryption or automatic redaction. Keep it on loopback and use synthetic data. Inputs, outputs and exception text are stored in plaintext.
- The sandbox provider has a separate table and commit in the same SQLite file. Its unique keys and the recorder's intent table give two layers of protection. Real providers need their own idempotency and reconciliation guarantees. Aegis cannot ensure exactly-once execution across arbitrary systems.
- Exceptions are recorded. A hard process kill may leave a run marked running. Re-executing with the same business keys can reuse saved receipts, but an unresolved intent requires provider verification. Never clear intents just to force a retry.
- The SDK targets sequential synchronous code. It does not snapshot the Python process or automatically detect unmarked writes. The dashboard and test exporter currently support the refund sandbox only.
