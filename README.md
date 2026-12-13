# Aegis · Time-travel debugger for Python agents

A refund settles. The network drops the response. Is it safe to try again?

Aegis records each step, forks a run at a checkpoint and looks up ambiguous writes before continuing. The included sandbox lets you break the workflow and inspect the recovery without an API key or real payments.

**Version 0.5** adds [interactive branches](#explore-a-run-family), [authenticated workspaces](#protect-the-dashboard) and [OpenTelemetry export](#export-opentelemetry-spans).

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

## Explore a run family

With the dashboard open, run `python examples/branches.py` in a second terminal in the project directory. Click **Branches** on the latest trace. The [example](examples/branches.py) creates a synthetic refund with a lost receipt, a successful recovery and three policy forks.

![Five related executions with the recovery selected and the current branch highlighted](docs/branches.png)

Select any node to see the parent, checkpoint, step count and errors. Click **Compare with** to use the selected node as the baseline against your current trace. Click **Open trace** to switch runs. The map shows one root and its descendants, including sibling forks. Opening it pauses **Follow latest**.

## Protect the dashboard

Without an access key or workspace directory the server keeps the original open local mode. Keep the service on loopback. Do not expose it to the public internet. Use synthetic data and protect files and database credentials separately.

### Create isolated SQLite workspaces

```bash
aegis init-workspaces .aegis-workspaces alpha beta
aegis serve --workspaces .aegis-workspaces
```

The first command creates a new directory and prints a viewer key and an editor key for each workspace once. Store them privately. Only SHA-256 digests are written to `access.json`. Each workspace has a separate database file for runs, action receipts and sandbox state. Write SDK traces with `Recorder(".aegis-workspaces/alpha.sqlite3")` or run `python examples/branches.py --db .aegis-workspaces/alpha.sqlite3`.

- Viewers can read **all** traces, live updates, comparisons and downloads in their workspace, including raw inputs and outputs. Editors can also start and fork sandbox runs.
- Paste the key into the browser prompt. The tab holds it in memory. **Lock** or reload to clear it. API clients send `Authorization: Bearer <key>` on every request, including the event stream. The static dashboard, API schema and health endpoint are public.
- To revoke a key, stop the server, run `aegis rotate-key .aegis-workspaces alpha viewer`, save the replacement and restart. Running servers read credentials at startup.
- These shared role keys protect HTTP access only. Processes with filesystem or database access can bypass them. Workspace directory mode uses SQLite only and cannot be combined with queued processing or a single shared key.

### Protect one existing database

For SQLite or PostgreSQL, set `AEGIS_ACCESS_KEY` to a random URL-safe key of 32–128 characters before starting `aegis serve`. Generate one with `openssl rand -hex 32`. This grants editor access to the selected database. The queue check script also reads this environment variable.

For Compose, set both `AEGIS_DB_PASSWORD` and `AEGIS_ACCESS_KEY` in a private environment or untracked `.env` file. Use the authenticated override on every start.

```bash
docker compose -f compose.yaml -f compose.auth.yaml build api
docker compose -f compose.yaml -f compose.auth.yaml up -d --no-build --scale worker=2 --wait
```

## Export OpenTelemetry spans

Install `python -m pip install -e ".[otel]"`. Print a trace locally using a completed run's full ID, which is available from the run history API.

```bash
aegis --db aegis.sqlite3 spans YOUR_RUN_ID
```

To use a configured tracer in Python, call `aegis.telemetry.export_run(store.read(run_id), tracer)`. Each explicit call creates a fresh root span and one child span per recorded step. The root covers run creation through the last recorded step. Older records without start timestamps use consecutive estimated step times.

Aegis exports IDs, timings, checkpoint, status, step index, kind and origin. It excludes workflow and step names, prompts, configuration, action keys, outputs and exception messages. Your tracer may add resource metadata. The CLI uses a console exporter. No collector is configured by default.

## Build the Python wheel

```bash
python -m pip wheel --no-deps . -w dist
python -m pip install dist/aegis_replay-0.5.0-py3-none-any.whl
```

The wheel includes the dashboard. CI installs it, runs [a browser smoke test](tests/browser_smoke.py) in Chrome and attaches the tested wheel to the workflow run. To run the smoke test locally, install Playwright and Chrome or Chromium, then run `python tests/browser_smoke.py` from the checkout.

## Run the PostgreSQL worker demo

Use Docker Compose v2 from the repository root. Set `AEGIS_DB_PASSWORD` to a random hex value once. Save it in a local, untracked `.env` file so future restarts use the same password as the database volume. For a new checkout, these commands create the file only if it does not already exist.

```bash
test -f .env || (umask 077 && printf 'AEGIS_DB_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env)
docker compose build api
docker compose up -d --no-build --scale worker=2 --wait
```

Open [the dashboard](http://127.0.0.1:8000). Choose **Sandbox run → Payment receipt lost**, wait for **Blocked**, and click **Resume run**. Inspect **Issue refund** to see the reconciled receipt. The worker ID and attempt count appear above the trace. [Health status](http://127.0.0.1:8000/healthz) checks connectivity to the database. The API can accept jobs even when no worker is online.

![A queued refund recovered by a PostgreSQL worker with a single settled payment](docs/recovery.png)

```bash
docker compose logs --tail 20 worker
docker compose stop worker
# Start another sandbox run in the dashboard. It should remain queued.
docker compose start worker
# Watch the pending run finish, then stop the stack when done.
docker compose down
```

The named volume keeps the database. Only the API port is published, on loopback. Set `AEGIS_PORT` to change it. The base Compose file uses open local mode. Use the [authenticated override](#protect-one-existing-database) to require a key. Keep it private and use synthetic data. The local Compose setup uses a single database owner for simplicity.

### Reproduce the reliability checks

While the stack is running, use a Python environment with the project installed and run `python examples/queue_check.py`. This creates 16 new synthetic orders and verifies the worker attempt count, order updates and refund ledger. A local two-worker run completed all 16 with one attempt and one refund per order. Worker distribution can vary.

[The PostgreSQL integration tests](tests/test_postgres.py) also start a child worker that exits immediately after the provider commits the payment. A replacement worker has to recover the original trace without invoking the provider's payment method again. Set `AEGIS_TEST_DB` to a dedicated disposable PostgreSQL URL with schema creation privileges and run `python -m pytest tests/test_postgres.py -q` with the dev and postgres extras. Each integration test creates and drops an isolated schema. The tests skip when the variable is absent.

### Connect your own workers

Install `python -m pip install -e ".[dev,postgres]"`. Set `AEGIS_DB` to a dedicated PostgreSQL connection URL in each process. Use a direct session or session-mode pool. Transaction pooling is incompatible with the worker locks and event listener. The CLI reads this variable by default. Pass the URL explicitly to the Python SDK.

```python
import os
from aegis import Recorder, Worker

store = Recorder(os.environ["AEGIS_DB"])

def triage(trace, config):
    trace.step("Classify", config, lambda data: "billing" if "invoice" in data["text"] else "support")

job = store.enqueue("triage-v1", {"text": "Please send my invoice"})
worker = Worker(store, {"triage-v1": triage})
worker.run_once()
print(store.read(job["id"]))
```

Move the worker into its own process and poll `run_once()` with a short idle sleep for continuous processing. It claims one eligible job or returns `None`. Each worker runs only registered synchronous functions. Use versioned names and keep inputs JSON-compatible. Direct SDK calls through `run` and `arun` still work with either storage backend. The bundled `aegis worker` command registers only the refund demo. Pair it with `aegis serve --queued` to run the demo outside Compose.

- The queued API returns HTTP 202 and a run ID. Follow the same run with `GET /api/runs/{id}`. PostgreSQL notifications refresh the dashboard. In-process mode still returns HTTP 201.
- PostgreSQL session advisory locks hold ownership across separate commits. When the session dies, another worker can claim the run, validate and reuse its completed prefix, and reconcile outstanding action intents. Application errors finish the run. After three interrupted attempts the next claim blocks the run for inspection.
- Worker delivery is at least once. Code outside traced steps may execute again. A hung worker can hold its lock until the connection closes. Use bounded timeouts, stable provider keys and read-only receipt lookup. A missing receipt blocks the action. There is no automatic migration from a local SQLite file.

## A one-minute walkthrough

1. Inspect **Check database**. The order write hasn't started. The sandbox ledger already shows one $84.90 refund.
2. Click **Resume run**. Steps 1–4 come from the trace. The database check and order update run with the injected fault removed. Compare the new trace with its parent.
3. Choose **New run → Payment receipt lost**. The payment commits but the agent gets a timeout. Resume and inspect **Issue refund**. The origin is **Reconciled** because the provider confirmed the outcome.
4. Choose **Fork run → Evaluate refund**, set the window to 7 days and create the fork. The 12-day-old order is declined. The earlier refund stays in the ledger. A fork never reverses history.
5. **Export test** downloads a standalone pytest scenario for the selected branch. Run `python -m pytest path/to/test_refund_....py` in the same environment. The test reconstructs the ancestry with fresh IDs in a temporary database. It excludes siblings.

The sandbox's policy is a deterministic local function. Each new sandbox run uses a fresh synthetic order.

## Watch your own workflow and compare forks

Keep the debugger open with **Follow latest** enabled. From a second terminal in the same directory and virtual environment, run the offline [triage example](examples/triage.py).

```bash
python examples/triage.py
```

The first run routes a duplicate-charge ticket to general support. The fork reuses the first two steps, switches routing policy and drafts a different action. Choose **Compare** and check **Changed outcomes only** to see where the two runs diverge.

![Side-by-side comparison of two ticket routing policies](docs/compare.png)

- Any sequential SDK workflow recorded to the same database appears automatically. To use a different file, match the path in `Recorder(path)` and `aegis --db PATH serve`. Keep the database on a local filesystem.
- Server-sent events at `/api/live` notify the browser of database changes. SQLite checks every 250 ms. PostgreSQL uses LISTEN and NOTIFY. Fast steps may appear together. Click a history item to stay on that run or select a particular step to keep inspecting it as new events arrive.
- Compare finished runs of the same workflow. The default baseline is the parent when available. Steps match by kind, name and occurrence number. Reordering repeated steps with identical names can make this ambiguous. Give distinct operations meaningful names.
- **Changed outcomes only** shows added and removed steps, changed statuses, exceptions and outputs. Turn it off to inspect input, origin, key and position differences too. Raw comparisons are available at `/api/runs/{current_id}/compare/{baseline_id}`.
- Step time sums recorded step durations, excluding time between steps. Model calls count successfully executed model steps. Tokens count reported total usage on those calls. Cached responses contribute zero. A dash indicates missing usage. These metrics are not a billing ledger.
- Custom traces offer JSON download and a Python replay snippet. Only the sandbox supports browser-triggered execution and pytest export. The server never imports user workflows from recorded data.

## Recover a cancelled async action

With the dashboard open, run `python examples/async_recovery.py` in a second terminal from the repository root. The [example](examples/async_recovery.py) settles a synthetic payment, cancels the task before the response arrives, then recovers from a read-only receipt lookup. Choose **Compare** to see the interrupted action and its reconciled result. The example provider lives in memory for this demonstration.

```python
import asyncio
from aegis import Recorder

async def classify(data):
    return {"team": "billing" if "charged" in data["text"] else "support"}

async def agent(trace, config):
    await trace.step("Classify ticket", config, classify)

async def main():
    store = Recorder()
    first = await store.arun("Routing", agent, {"text": "I was charged twice"})
    replay = await store.arun("Routing", agent, first["config"],
                              parent=first["id"], checkpoint=1)
    assert replay["steps"][0]["origin"] == "cached"

asyncio.run(main())
```

- Use `await store.arun(...)` for async workflows and `store.run(...)` for sync workflows. Both share the trace format, checkpoint validation and action keys. Each async step awaits async handlers directly and runs sync handlers in worker threads. The same applies to reconciliation callbacks.
- Await steps in order on each trace. Run independent workflows concurrently with `asyncio.gather`. Overlapping steps on one async trace are rejected.
- When a task is cancelled during a step, the SDK records the interruption and re-raises `asyncio.CancelledError`. Cancellation cannot reverse an external write. Preserve the same key and provide a read-only `reconcile` callback. If no receipt can be verified, the action remains blocked.
- Threads cannot be forcibly stopped. Cancellation waits for a running sync callback or `await trace.chat(...)` stream to finish before closing the trace. Set timeouts on blocking integrations.

## Trace a LangGraph branch

```bash
python -m pip install -e ".[dev,graph]"
python examples/graph_triage.py
```

The [routing graph](examples/graph_triage.py) classifies a ticket once and forks into a priority queue. It runs offline. Wrap a node with `traced_node(trace, "Classify ticket", classify)` from `aegis.graph` when constructing the graph inside the workflow. For actions, pass `kind="action"`, a stable `key(state)` function and a receipt lookup as `reconcile`. Action handlers receive both state and key.

The adapter records sequential nodes with JSON-compatible state and outputs. Routing functions execute again. Include all node inputs that affect cached results in the state. Parallel graph branches, message objects and LangGraph's native checkpoint store are outside this adapter's scope.

## Estimate model costs

Start the dashboard with `aegis serve --rates examples/rates.json`. The [sample rates](examples/rates.json) are fictional. Replace the model IDs and prices with your provider's USD per million input and output tokens. Reload the server after changes. Estimates use the current rate file even on historical traces.

A model step needs `inputs.model`, `output.usage.prompt_tokens` and `output.usage.completion_tokens`. The estimate sums input and output token charges over executed calls. Aegis cache hits add zero. Missing rates, failed calls or incomplete usage show **Unavailable**. Provider discounts, cached-input pricing and extra fees are excluded. With no rate file, the estimate is hidden.

## Record a model call

```python
from aegis import Recorder

store = Recorder("aegis.sqlite3")

def agent(trace, config):
    ticket = trace.step("Read ticket", {"id": 42}, lambda x: {"text": "Arrived broken"})
    trace.step("Classify", {"text": ticket["text"], "prompt": config["prompt"]},
               lambda x: {"category": "damage"}, kind="model")

a = store.run("support", agent, {"prompt": "Choose a category"})
b = store.run("support", agent, a["config"], parent=a["id"], checkpoint=2)
assert [s["origin"] for s in b["steps"]] == ["cached", "cached"]
```

## Stream text from a model

[examples/model.py](examples/model.py) uses the SDK's synchronous Chat Completions adapter. Set `AEGIS_CHAT_MODEL` and, if required, `AEGIS_CHAT_KEY` in the environment, then run `python examples/model.py`. This makes one potentially billable call followed by a cached replay. Setting `AEGIS_COMPARE_MODEL` adds a second live request using the same prompt. Compare that branch against its parent in the UI.

```python
import os

def summarize(trace, config):
    return trace.chat(
        "Summarize ticket",
        model=config["model"],
        messages=[{"role": "user", "content": config["text"]}],
        api_key=os.environ.get("AEGIS_CHAT_KEY"),
    )
```

The default endpoint is OpenAI Chat Completions. Set `AEGIS_CHAT_URL` in the example only for a trusted compatible HTTPS or loopback endpoint. The adapter sends the key in the Authorization header, outside recorded step inputs. Keep secrets out of configs, messages and URLs. Set `AEGIS_DB` to change the example database.

The adapter expects text deltas in single-line SSE data frames, supports `stream_options.include_usage`, and requires a stop finish reason followed by `[DONE]`. It saves partial text while running. Interrupted or truncated streams fail the step and cannot become cached checkpoints. Tool-call deltas, multimodal responses and provider-specific streaming protocols are outside this adapter's scope.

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

The recorder commits a unique action intent before invoking the handler. A repeat with matching inputs reuses its receipt. If the outcome is unknown, Aegis attempts reconciliation on the next run. A missing receipt or changed request blocks execution. Inspect [the implementation](aegis/engine.py) and [the sandbox](aegis/demo.py).

## Verification

```bash
python -m pytest -q
python -m ruff check .
aegis demo --fault receipt
python examples/benchmark.py --trials 100
```

The benchmark alternates database outages and lost receipts. It counts calls to the payment handler, checks receipts and order state, and reports elapsed resume time including local SQLite operations. Two local development runs on Linux with Python 3.12 used the same benchmark on a fresh database each time.

| Revision | Recoveries | Payment calls | Median resume | p95 resume |
| --- | ---: | ---: | ---: | ---: |
| v0.2 (7815ed2) | 100 | 100 | 81.69 ms | 151.53 ms |
| v0.3 | 100 | 100 | 30.21 ms | 68.90 ms |

v0.3 keeps one connection open during each run and skips transient running events for cached steps. Intent and receipt writes still commit independently. These are sequential synthetic scenarios. Timing depends on storage and excludes external network latency.

## Scope and limits

- Local prototype with FastAPI and either SQLite or PostgreSQL. Key-based access is optional. There is no built-in TLS, at-rest encryption or automatic trace redaction. Keep it on loopback and use synthetic data. Inputs, outputs and exception text are stored in plaintext.
- The sandbox provider has a separate table and commit in the same database. Its unique keys and the recorder's intent table give two layers of protection. Real providers need their own idempotency and reconciliation guarantees. Aegis cannot ensure exactly-once execution across arbitrary systems.
- Exceptions are recorded. A hard process kill may leave a direct SDK run marked running. Queued PostgreSQL jobs support worker takeover. Re-executing with the same business keys can reuse saved receipts, but an unresolved intent requires provider verification. Never clear intents just to force a retry.
- The SDK targets sequential sync and async workflows. It does not snapshot the Python process or automatically detect unmarked writes. Use a distinct workflow name for each agent. The built-in sandbox uses `Refund agent`.
