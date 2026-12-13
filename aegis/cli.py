import argparse
import json
import os
import time

import uvicorn

from .demo import FAULTS, NAME, Sandbox
from .pricing import load_rates
from .storage import is_postgres
from .web import create_app
from .worker import Worker


def main():
    parser = argparse.ArgumentParser(description="Aegis replay debugger")
    parser.add_argument("--db", default=os.environ.get("AEGIS_DB", "aegis.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument(
        "--queued", action="store_true", help="Send sandbox runs to PostgreSQL workers"
    )
    worker = commands.add_parser("worker", help="Process queued refund workflows")
    worker.add_argument("--once", action="store_true")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--rates", help="JSON file of USD rates per million input/output tokens"
    )
    demo = commands.add_parser("demo")
    demo.add_argument("--fault", choices=FAULTS, default="database")
    args = parser.parse_args()
    if (args.command == "worker" or getattr(args, "queued", False)) and not is_postgres(
        args.db
    ):
        parser.error("Workers require a PostgreSQL URL in AEGIS_DB or --db")
    if args.command == "worker":
        sandbox = Sandbox(args.db)
        pool = Worker(sandbox.store, {NAME: sandbox.workflow})
        while True:
            result = pool.run_once()
            if result:
                print(pool.name, result["id"], result["status"], flush=True)
            if args.once:
                return
            if not result:
                time.sleep(0.5)
    if args.command == "serve":
        try:
            rates = load_rates(args.rates) if args.rates else None
        except (OSError, ValueError) as exc:
            parser.error(f"Invalid rate file: {exc}")
        sandbox = Sandbox(args.db, queued=args.queued)
        if not sandbox.store.history(NAME):
            sandbox.start()
        uvicorn.run(
            create_app(args.db, rates=rates, queued=args.queued),
            host=args.host,
            port=args.port,
        )
    else:
        sandbox = Sandbox(args.db)
        original = sandbox.start(args.fault)
        checkpoint = sum(s["status"] == "ok" for s in original["steps"])
        replay = sandbox.replay(original["id"], checkpoint, 30)
        print(json.dumps(sandbox.inspect(replay["id"]), indent=2))


if __name__ == "__main__":
    main()
