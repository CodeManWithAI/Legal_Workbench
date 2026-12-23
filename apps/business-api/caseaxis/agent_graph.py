"""本地演练图。只持久化编排指令，业务副作用由调用方事务负责。"""

from contextlib import contextmanager
from typing import TypedDict
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .runtime import db_url

VERSION = "evidence.v1"
INITIAL = ("C03", "C04", "C05", "C06", "C10", "C11")


class Workflow(TypedDict, total=False):
    version: str
    phase: str
    branches: list[str]
    targets: list[str]
    choice: str
    sequence: int


@contextmanager
def storage(name):
    if not name.startswith("caseaxis_test_"):
        raise ValueError("演练只允许隔离库")
    from langgraph.checkpoint.postgres import PostgresSaver

    cfg = db_url(name).translate_connect_args(username="user", database="dbname")
    with psycopg.connect(
        **cfg,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        connect_timeout=3,
        options="-c search_path=agent_checkpoint -c lock_timeout=3000",
    ) as conn:
        yield PostgresSaver(conn)


def initialize(name):
    with storage(name) as saver:
        saver.setup()


def compile_graph(saver):
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    def initial(state):
        return {"phase": "INITIAL", "branches": list(INITIAL)}

    def collect(state):
        message = interrupt({"await": "INITIAL"})
        targets = message["targets"]
        if not set(targets) <= set(INITIAL):
            raise ValueError("无效分支")
        return {"targets": targets, "phase": "APPROVAL" if targets else "REVIEW", "sequence": 1}

    def approval(state):
        decision = interrupt({"await": "APPROVAL"})
        if decision["choice"] not in ("approve", "skip"):
            raise ValueError("无效决定")
        return {"choice": decision["choice"], "sequence": 2}

    def supplement(state):
        return {"branches": state["targets"], "phase": "FOLLOWUP"}

    def await_batch(state):
        interrupt({"await": "FOLLOWUP"})
        return {"sequence": 3}

    sub = StateGraph(Workflow)
    sub.add_node("plan", initial)
    sub.add_edge(START, "plan")
    sub.add_edge("plan", END)
    g = StateGraph(Workflow)
    g.add_node("evidence", sub.compile())
    g.add_node("collect", collect)
    g.add_node("approval", approval)
    g.add_node("supplement", supplement)
    g.add_node("await_batch", await_batch)
    g.add_node("summary", lambda _: {"phase": "REVIEW", "branches": []})
    g.add_edge(START, "evidence")
    g.add_edge("evidence", "collect")
    g.add_conditional_edges("collect", lambda s: "approval" if s["targets"] else "summary")
    g.add_conditional_edges(
        "approval", lambda s: "supplement" if s["choice"] == "approve" else "summary"
    )
    g.add_edge("supplement", "await_batch")
    g.add_edge("await_batch", "summary")
    g.add_edge("summary", END)
    return g.compile(checkpointer=saver)


def step(name, thread, version, expected, message=None):
    """同一事件重放只读已提交的指令。运行锁由上层按业务运行持有。"""
    if version != VERSION:
        raise ValueError("图版本不兼容")
    from langgraph.types import Command
    from langsmith import tracing_context

    config = {"configurable": {"thread_id": str(UUID(str(thread)))}}
    with tracing_context(enabled=False), storage(name) as saver:
        graph = compile_graph(saver)
        current = graph.get_state(config)
        if current.values and current.values["version"] != version:
            raise ValueError("检查点版本不兼容")
        if current.next and not current.interrupts:
            graph.invoke(None, config, durability="sync")
            current = graph.get_state(config)
        if current.values and current.values.get("sequence", -1) == expected:
            return current.values
        if expected == 0 and not current.values:
            data = {"version": version, "sequence": 0}
        elif (
            current.interrupts
            and current.values["sequence"] == expected - 1
            and message is not None
        ):
            data = Command(resume=message or {"complete": True})
        else:
            raise ValueError("检查点与业务序号冲突")
        graph.invoke(data, config, durability="sync")
        result = graph.get_state(config).values
        if result["sequence"] != expected:
            raise ValueError("图未完成")
        return result
