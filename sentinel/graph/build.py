"""Graph assembly (base spec 8.3). One checkpointed thread per case."""

from langgraph.graph import END, START, StateGraph

from sentinel.graph.nodes import Nodes
from sentinel.graph.state import SentinelState


def _event(routes: dict[str, str]):
    return lambda state: routes[state["event"]["type"]]


def _unless_failed(next_node: str):
    return lambda state: END if state["status"] == "failed" else next_node


def build_graph(nodes: Nodes, checkpointer):
    graph = StateGraph(SentinelState)
    for name in (
        "enrich", "assess", "decide_tier", "log_only", "propose", "approval_gate", "remind", "expire",
        "record_rejection", "execute_actions", "await_recovery", "check_recovery",
        "open_recovery_gate", "recovery_gate", "resume_monitoring", "close_out", "postmortem",
        "open_resolve_gate", "resolve_gate", "resolve",
    ):
        graph.add_node(name, getattr(nodes, name))

    graph.add_edge(START, "enrich")
    graph.add_edge("enrich", "assess")
    graph.add_edge("assess", "decide_tier")
    graph.add_conditional_edges("decide_tier", nodes.after_tier,
                                ["log_only", "propose", "approval_gate"])
    graph.add_edge("log_only", END)
    graph.add_edge("propose", "approval_gate")
    graph.add_conditional_edges("approval_gate", _event({
        "approve": "execute_actions", "reject": "record_rejection", "reevaluate": "enrich",
        "remind": "remind", "expire": "expire",
    }), ["execute_actions", "record_rejection", "enrich", "remind", "expire"])
    graph.add_conditional_edges(
        "remind", lambda s: {"propose": "approval_gate", "recovery": "recovery_gate",
                             "resolve": "resolve_gate"}[s["pending_gate"]],
        ["approval_gate", "recovery_gate", "resolve_gate"])
    graph.add_edge("expire", END)
    graph.add_edge("record_rejection", END)
    graph.add_conditional_edges("execute_actions", _unless_failed("await_recovery"),
                                [END, "await_recovery"])
    graph.add_edge("await_recovery", "check_recovery")
    graph.add_conditional_edges("check_recovery", nodes.after_check,
                                ["open_recovery_gate", "await_recovery"])
    graph.add_edge("open_recovery_gate", "recovery_gate")
    graph.add_conditional_edges("recovery_gate", _event({
        "approve": "close_out", "reject": "resume_monitoring", "remind": "remind",
    }), ["close_out", "resume_monitoring", "remind"])
    graph.add_edge("resume_monitoring", "await_recovery")
    graph.add_conditional_edges("close_out", _unless_failed("postmortem"), [END, "postmortem"])
    graph.add_edge("postmortem", "open_resolve_gate")
    graph.add_edge("open_resolve_gate", "resolve_gate")
    graph.add_conditional_edges("resolve_gate", _event({
        "approve": "resolve", "reject": "resolve_gate", "remind": "remind",
    }), ["resolve", "resolve_gate", "remind"])
    graph.add_edge("resolve", END)
    return graph.compile(checkpointer=checkpointer)
