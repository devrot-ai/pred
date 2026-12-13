"""Adapters for sequential, JSON-compatible LangGraph nodes."""

from .asyncio_sdk import AsyncTrace


def traced_node(trace, name, handler, *, kind="tool", key=None, reconcile=None):
    """Wrap one node per run. An action's key function receives the input state."""

    def options(state):
        return {
            "kind": kind,
            "key": key(state) if key else None,
            "reconcile": reconcile,
        }

    if isinstance(trace, AsyncTrace):

        async def async_node(state):
            return await trace.step(name, state, handler, **options(state))

        return async_node

    def sync_node(state):
        return trace.step(name, state, handler, **options(state))

    return sync_node
