"""Align steps by name, kind and occurrence, even when a branch adds steps."""

from collections import Counter

from .engine import encode
from .pricing import estimate


def summary(run, rates=None):
    events = run["steps"]
    calls = [
        e for e in events if e["kind"] == "model" and e.get("origin") == "executed"
    ]
    tokens = []
    for e in calls:
        out = e["output"]
        usage = out.get("usage") if isinstance(out, dict) else None
        value = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(value) is int and value >= 0:
            tokens.append(value)
    return {
        "id": run["id"],
        "status": run["status"],
        "error": run["error"],
        "step_ms": round(sum(e["ms"] for e in events), 3),
        "models": len(calls),
        "estimated_usd": estimate(events, rates),
        "pricing_enabled": bool(rates),
        "cached": sum(e.get("origin") == "cached" for e in events),
        "tokens": sum(tokens) if len(tokens) == len(calls) else None,
    }


def _index(events):
    counts = Counter()
    for i, step in enumerate(events):
        key = (step["kind"], step["name"])
        counts[key] += 1
        yield (*key, counts[key]), (i, step)


def compare(base, current, rates=None):
    if base["workflow"] != current["workflow"]:
        raise ValueError("Select two runs from the same workflow")
    a, b = [dict(_index(r["steps"])) for r in (base, current)]
    rows = []
    for key in dict.fromkeys([*a, *b]):
        i, left = a.get(key, (None, None))
        j, right = b.get(key, (None, None))
        if not left or not right:
            changes = ["added" if right else "removed"]
        else:
            changes = [
                field
                for field in ("inputs", "key", "status", "output", "error", "origin")
                if encode(left.get(field)) != encode(right.get(field))
            ]
            if i != j:
                changes.append("position")
        rows.append(
            {
                "name": key[1],
                "kind": key[0],
                "occurrence": key[2],
                "changes": changes,
                "left": left,
                "right": right,
            }
        )
    return {
        "base": summary(base, rates),
        "current": summary(current, rates),
        "rows": rows,
    }
