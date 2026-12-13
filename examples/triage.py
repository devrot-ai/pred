"""Two deterministic policy runs to demonstrate custom traces without network access."""

import argparse
from time import sleep

from aegis import Recorder


def triage(trace, config):
    ticket = trace.step(
        "Read ticket",
        {"id": "T-1042"},
        lambda data: {
            "id": data["id"],
            "message": "I was charged twice for my plan.",
            "account": "business",
        },
    )
    sleep(config["delay"])
    category = trace.step(
        "Classify request",
        ticket,
        lambda data: "billing" if "charged" in data["message"] else "general",
    )
    sleep(config["delay"])
    route = trace.step(
        "Select queue",
        {"category": category, "policy": config["policy"]},
        lambda data: (
            "priority-billing"
            if data["category"] == "billing" and data["policy"] == "specialist"
            else "support"
        ),
    )
    trace.step(
        "Draft next action",
        {"queue": route},
        lambda data: {
            "action": "review duplicate charge"
            if data["queue"] == "priority-billing"
            else "request more details"
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="aegis.sqlite3")
    parser.add_argument(
        "--delay", type=float, default=0.8, help="Pause between steps for the live demo"
    )
    args = parser.parse_args()
    store = Recorder(args.db)
    a = store.run("Ticket triage", triage, {"policy": "general", "delay": args.delay})
    b = store.run(
        "Ticket triage",
        triage,
        {"policy": "specialist", "delay": args.delay},
        parent=a["id"],
        checkpoint=2,
    )
    print("Compare", a["id"], "with", b["id"])
