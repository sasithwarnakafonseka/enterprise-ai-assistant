"""LangGraph wiring.

    input_guard ─┬─(blocked)──────────────────────────────► refuse ─┐
                 └► load_memory ► supervisor ─► dispatch ─┐          │
                         ┌────────────────────────────────┘          │
                         ▼                                           │
       ┌─► retrieval_agent ─┐                                        │
       ├─► research_agent  ─┼─► dispatch (next planned agent) ...    │
       ├─► tools_agent ─────┤        └─(privileged)─► human_approval │
       │                    ▼                                        │
       └──────────────── response_agent ► validator ─(retry)─┐       │
                                               │◄────────────┘       │
                                               ▼                     │
                                         memory_update ◄─────────────┘ ► END

Plug-and-play: agents are registered in AGENTS; adding a specialist = write a
node + add it to AGENTS + let the supervisor plan it. The checkpointer is
injectable (InMemorySaver here; Postgres/Redis savers for multi-replica).
"""
from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.guard import input_guard, load_memory
from app.agents.research_agent import research_agent
from app.agents.response_agent import after_validation, memory_update, refuse, response_agent, validator
from app.agents.retrieval_agent import retrieval_agent
from app.agents.state import AgentState
from app.agents.supervisor import dispatch, supervisor
from app.agents.tools_agent import human_approval, tools_agent

AGENTS = {"retrieval_agent": retrieval_agent, "research_agent": research_agent, "tools_agent": tools_agent}
__version__ = "1.0.0"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("input_guard", input_guard)
    g.add_node("load_memory", load_memory)
    g.add_node("supervisor", supervisor)
    for name, fn in AGENTS.items():
        g.add_node(name, fn)
    g.add_node("human_approval", human_approval)
    g.add_node("response_agent", response_agent)
    g.add_node("validator", validator)
    g.add_node("refuse", refuse)
    g.add_node("memory_update", memory_update)

    route_targets = [*AGENTS, "human_approval", "response_agent", "refuse"]
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", lambda s: "refuse" if s.get("blocked") else "load_memory",
                            ["refuse", "load_memory"])
    g.add_edge("load_memory", "supervisor")
    g.add_conditional_edges("supervisor", dispatch, route_targets)
    for name in [*AGENTS, "human_approval"]:
        g.add_conditional_edges(name, dispatch, route_targets)
    g.add_edge("response_agent", "validator")
    g.add_conditional_edges("validator", after_validation, ["response_agent", "memory_update"])
    g.add_edge("refuse", "memory_update")
    g.add_edge("memory_update", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())
