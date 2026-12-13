import json

import pytest

from aegis import Recorder
from aegis.telemetry import export_run


@pytest.fixture
def collector():
    sdk = pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    sink = InMemorySpanExporter()
    provider = sdk.TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    try:
        yield provider.get_tracer("test"), sink
    finally:
        provider.shutdown()


def test_spans_preserve_hierarchy_and_omit_payloads(tmp_path, collector):
    tracer, sink = collector
    store = Recorder(tmp_path / "test.db")

    def workflow(t, c):
        t.step("private step", c, lambda x: "private result")

        def fail(x):
            raise ValueError("private message")

        t.step("private tool", c, fail)

    original = store.run("private name", workflow, {"key": "private data"})
    run = store.run(
        "private name",
        workflow,
        original["config"],
        parent=original["id"],
        checkpoint=1,
    )
    trace_id = export_run(run, tracer)
    cached, failed, root = sink.get_finished_spans()
    assert root.context.trace_id == trace_id
    assert cached.parent.span_id == failed.parent.span_id == root.context.span_id
    assert cached.attributes["aegis.step.origin"] == "cached"
    assert root.attributes["aegis.run.parent"] == original["id"]
    assert root.status.status_code.name == failed.status.status_code.name == "ERROR"
    assert (
        root.start_time
        <= cached.start_time
        <= cached.end_time
        <= failed.start_time
        <= root.end_time
    )
    for span in sink.get_finished_spans():
        assert "private" not in json.dumps(dict(span.attributes))
        assert span.status.description is None


def test_legacy_timestamps_and_unfinished_run(tmp_path, collector):
    tracer, sink = collector
    run = Recorder(tmp_path / "x.db").run(
        "tool", lambda t, c: t.step("a", {}, lambda _: 1), {}
    )
    del run["steps"][0]["start_unix_ns"]
    export_run(run, tracer)
    assert sink.get_finished_spans()[0].attributes["aegis.step.estimated_start"]
    with pytest.raises(ValueError):
        export_run({**run, "status": "running"}, tracer)
