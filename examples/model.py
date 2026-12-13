"""Optional real Chat Completions request, followed by a zero-request replay."""

import json
import os
from urllib.request import Request, urlopen

from aegis import Recorder


def complete(inputs):
    request = Request(
        os.environ.get("AEGIS_CHAT_URL", "https://api.openai.com/v1/chat/completions"),
        data=json.dumps(inputs).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ["AEGIS_CHAT_KEY"],
        },
    )
    with urlopen(request, timeout=45) as response:
        payload = json.load(response)
    return {
        "message": payload["choices"][0]["message"]["content"],
        "usage": payload.get("usage"),
    }


def agent(trace, config):
    trace.step("Summarize ticket", config, complete, kind="model")


if __name__ == "__main__":
    store = Recorder("model.sqlite3")
    config = {
        "model": os.environ["AEGIS_CHAT_MODEL"],
        "messages": [
            {
                "role": "user",
                "content": "Summarize in 5 words: my headphones arrived damaged.",
            }
        ],
    }
    original = store.run("summary", agent, config)
    if original["status"] != "ok":
        raise SystemExit(original["error"])
    replay = store.run("summary", agent, config, parent=original["id"], checkpoint=1)
    print(json.dumps(replay, indent=2))
