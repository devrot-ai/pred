"""Stream a Chat Completions response, replay it and optionally compare a second model."""

import os

from aegis import Recorder
from aegis.chat import DEFAULT_URL


def agent(trace, config):
    trace.chat(
        "Summarize ticket",
        model=config["model"],
        messages=config["messages"],
        api_key=os.environ.get("AEGIS_CHAT_KEY"),
        endpoint=config["endpoint"],
    )


if __name__ == "__main__":
    store = Recorder(os.environ.get("AEGIS_DB", "aegis.sqlite3"))
    config = {
        "model": os.environ["AEGIS_CHAT_MODEL"],
        "endpoint": os.environ.get("AEGIS_CHAT_URL", DEFAULT_URL),
        "messages": [
            {
                "role": "user",
                "content": "Summarize in 5 words: my headphones arrived damaged.",
            }
        ],
    }
    original = store.run("Ticket summary", agent, config)
    if original["status"] != "ok":
        raise SystemExit(original["error"])
    cached = store.run(
        "Ticket summary", agent, config, parent=original["id"], checkpoint=1
    )
    print("Original", original["id"], "cached replay", cached["id"])
    if second := os.environ.get("AEGIS_COMPARE_MODEL"):
        fork = store.run(
            "Ticket summary", agent, {**config, "model": second}, parent=original["id"]
        )
        if fork["status"] != "ok":
            raise SystemExit(fork["error"])
        print("Model comparison", fork["id"])
