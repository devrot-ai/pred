"""Export a finished run to a caller-provided OpenTelemetry tracer, on demand."""

from datetime import datetime


def export_run(run, tracer):
    """Emit metadata only. Pre-v0.5 steps use consecutive estimated start times."""
    from opentelemetry.context import Context
    from opentelemetry.trace import StatusCode, set_span_in_context

    if run["status"] not in {"ok", "blocked", "failed"}:
        raise ValueError("Only finished runs can be exported")
    started = datetime.fromisoformat(run["started"])
    start = int(started.timestamp()) * 1_000_000_000 + started.microsecond * 1000
    attributes = {
        "aegis.run.id": run["id"],
        "aegis.run.status": run["status"],
        "aegis.run.checkpoint": run["checkpoint"],
    }
    if run["parent"]:
        attributes["aegis.run.parent"] = run["parent"]
    root = tracer.start_span(
        "aegis.run", context=Context(), start_time=start, attributes=attributes
    )
    end = start
    try:
        if run["status"] != "ok":
            root.set_status(StatusCode.ERROR)
        context = set_span_in_context(root, Context())
        for index, event in enumerate(run["steps"]):
            step_start = int(event.get("start_unix_ns", end))
            step_end = step_start + round(event["ms"] * 1_000_000)
            end = max(end, step_end)
            attributes = {
                "aegis.step.index": index,
                "aegis.step.kind": event["kind"],
                "aegis.step.status": event["status"],
                "aegis.step.origin": event.get("origin", "unknown"),
                "aegis.step.estimated_start": "start_unix_ns" not in event,
            }
            span = tracer.start_span(
                "aegis.step",
                context=context,
                start_time=step_start,
                attributes=attributes,
            )
            try:
                if event["status"] != "ok":
                    span.set_status(StatusCode.ERROR)
            finally:
                span.end(end_time=step_end)
    finally:
        root.end(end_time=end)
    return root.get_span_context().trace_id


def print_spans(run):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

    provider = TracerProvider()
    try:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        export_run(run, provider.get_tracer("aegis-replay"))
    finally:
        provider.shutdown()
