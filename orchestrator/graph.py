"""Wiring: steps, edges and the checkpointer (PLAN.md section 6).

START → load_message → triage ─┬─(vulnerable)→ prioritise ─┐
                               └───────────────────────────┴→ fan_out (one Send per issue)
fan_out → payment | change | health | handoff → gather → review ─┬─(failed)→ failed → END
                                               ├─(nothing to draft)→ needs_human → END
                                               └→ save_draft → approval (pause) → apply → END
any error → failed → END
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from orchestrator.nodes import Deps, Steps, after_prioritise, after_review, after_triage, ok_or_failed
from orchestrator.state import CaseState


def build_graph(deps: Deps | None = None, checkpointer=None):
    steps = Steps(deps or Deps.from_settings())
    g = StateGraph(CaseState)
    for name in ("load_message", "triage", "prioritise", "payment", "change", "health", "handoff", "gather", "review",
                 "save_draft", "approval", "apply", "needs_human", "failed"):
        g.add_node(name, getattr(steps, name))

    g.add_edge(START, "load_message")
    g.add_conditional_edges("load_message", ok_or_failed("triage"), ["triage", "failed"])
    branches = ["payment", "change", "health", "handoff"]
    g.add_conditional_edges("triage", after_triage, ["prioritise", *branches, "failed"])
    g.add_conditional_edges("prioritise", after_prioritise, [*branches, "failed"])
    for b in branches:
        g.add_edge(b, "gather")
    g.add_edge("gather", "review")
    g.add_conditional_edges("review", after_review, ["save_draft", "needs_human", "failed"])
    g.add_conditional_edges("save_draft", ok_or_failed("approval"), ["approval", "failed"])
    g.add_conditional_edges("approval", ok_or_failed("apply"), ["apply", "failed"])
    g.add_conditional_edges("apply", ok_or_failed(END), [END, "failed"])
    g.add_edge("needs_human", END)
    g.add_edge("failed", END)
    return g.compile(checkpointer=checkpointer)
