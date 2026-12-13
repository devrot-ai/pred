"""Optional user-provided USD per million token rates."""

import json
from decimal import Decimal
from pathlib import Path


def load_rates(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    if not isinstance(data, dict) or not data:
        raise ValueError("Expected an object keyed by model name")
    rates = {}
    for model, entry in data.items():
        if (
            not model.strip()
            or not isinstance(entry, dict)
            or set(entry) != {"input", "output"}
        ):
            raise ValueError("Each model requires input and output rates")
        for rate in entry.values():
            if (
                type(rate) not in (int, Decimal)
                or not Decimal(rate).is_finite()
                or not 0 <= rate <= 1_000_000
            ):
                raise ValueError("Rates must be numeric and between 0 and 1000000")
        rates[model] = (Decimal(entry["input"]), Decimal(entry["output"]))
    return rates


def estimate(events, rates):
    """Return a decimal string, or None for unknown charges. Ignore cached results."""
    if not rates:
        return None
    total = Decimal(0)
    for step in events:
        if step["kind"] != "model" or step.get("origin") == "cached":
            continue
        inputs = step["inputs"]
        model = inputs.get("model") if isinstance(inputs, dict) else None
        output = step.get("output")
        usage = output.get("usage") if isinstance(output, dict) else None
        if (
            not isinstance(model, str)
            or model not in rates
            or not isinstance(usage, dict)
        ):
            return None
        counts = [usage.get(field) for field in ("prompt_tokens", "completion_tokens")]
        if any(type(count) is not int or count < 0 for count in counts):
            return None
        total += sum(n * rate for n, rate in zip(counts, rates[model], strict=True))
    return format(total / 1_000_000, "f")
