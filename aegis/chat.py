"""Synchronous text-only Chat Completions stream with no credential persistence."""

import json
from time import monotonic
from urllib.parse import urlsplit

import httpx

DEFAULT_URL = "https://api.openai.com/v1/chat/completions"


def validate_endpoint(endpoint):
    url = urlsplit(endpoint)
    if url.username or url.password or url.query or url.fragment:
        raise ValueError("Use a credential-free endpoint")
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("Use HTTPS or a loopback endpoint")


def stream_text(inputs, api_key, publish):
    endpoint = inputs["endpoint"]
    if api_key and (
        not api_key.isascii() or not api_key.isprintable() or api_key.strip() != api_key
    ):
        raise ValueError("Invalid chat API key format")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    request = {
        "model": inputs["model"],
        "messages": inputs["messages"],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    message = ""
    usage = None
    last = None
    finish = None
    with httpx.stream(
        "POST", endpoint, json=request, headers=headers, timeout=45
    ) as response:
        if not response.is_success:
            raise RuntimeError(f"Chat provider returned HTTP {response.status_code}")
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                if finish != "stop" or not message:
                    raise RuntimeError("Model did not finish a text response")
                return {"message": message, "usage": usage}
            chunk = json.loads(data)
            if chunk.get("error"):
                raise RuntimeError("Provider reported an error in the stream")
            if chunk.get("usage"):
                usage = chunk["usage"]
            if not chunk.get("choices"):
                continue
            choice = chunk["choices"][0]
            finish = choice.get("finish_reason") or finish
            text = choice.get("delta", {}).get("content")
            if text:
                message += text
                now = monotonic()
                if last is None or now - last >= 0.15:
                    publish(message)
                    last = now
    raise RuntimeError("Incomplete chat stream")
