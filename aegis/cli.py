import argparse
import json

import uvicorn

from .demo import FAULTS, NAME, Sandbox
from .pricing import load_rates
from .web import create_app


def main():
    parser = argparse.ArgumentParser(description="Aegis replay debugger")
    parser.add_argument("--db", default="aegis.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--rates", help="JSON file of USD rates per million input/output tokens"
    )
    demo = commands.add_parser("demo")
    demo.add_argument("--fault", choices=FAULTS, default="database")
    args = parser.parse_args()
    if args.command == "serve":
        try:
            rates = load_rates(args.rates) if args.rates else None
        except (OSError, ValueError) as exc:
            parser.error(f"Invalid rate file: {exc}")
        sandbox = Sandbox(args.db)
        if not sandbox.store.history(NAME):
            sandbox.start()
        uvicorn.run(create_app(args.db, rates=rates), host="127.0.0.1", port=args.port)
    else:
        sandbox = Sandbox(args.db)
        original = sandbox.start(args.fault)
        checkpoint = sum(s["status"] == "ok" for s in original["steps"])
        replay = sandbox.replay(original["id"], checkpoint, 30)
        print(json.dumps(sandbox.inspect(replay["id"]), indent=2))


if __name__ == "__main__":
    main()
