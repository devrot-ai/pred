"""Run with python examples/graph_triage.py after installing the graph extra."""

import asyncio
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from aegis import Recorder
from aegis.graph import traced_node


class Ticket(TypedDict, total=False):
    message: str
    category: str
    queue: str
    next_action: str


async def agent(trace, config):
    async def classify(state):
        return {"category": "billing" if "charged" in state["message"] else "general"}

    def priority(state):
        return {
            "queue": "billing-review",
            "next_action": "Check for duplicate transaction",
        }

    def support(state):
        return {"queue": "support", "next_action": "Request transaction number"}

    graph = StateGraph(Ticket)
    graph.add_node("classify", traced_node(trace, "Classify ticket", classify))
    graph.add_node("priority", traced_node(trace, "Route to billing", priority))
    graph.add_node("support", traced_node(trace, "Route to support", support))
    graph.add_edge(START, "classify")
    graph.add_conditional_edges(
        "classify",
        lambda state: (
            "priority"
            if config["priority"] and state["category"] == "billing"
            else "support"
        ),
        ["priority", "support"],
    )
    graph.add_edge("priority", END)
    graph.add_edge("support", END)
    await graph.compile().ainvoke({"message": config["message"]})


async def compare_policies(store):
    config = {"message": "I was charged twice.", "priority": False}
    first = await store.arun("LangGraph routing", agent, config)
    if first["status"] != "ok":
        raise RuntimeError(first["error"])
    fork = await store.arun(
        "LangGraph routing",
        agent,
        {**config, "priority": True},
        parent=first["id"],
        checkpoint=1,
    )
    if fork["status"] != "ok":
        raise RuntimeError(fork["error"])
    return first, fork


if __name__ == "__main__":
    original, updated = asyncio.run(compare_policies(Recorder()))
    print("Compare", original["id"], "with", updated["id"])
