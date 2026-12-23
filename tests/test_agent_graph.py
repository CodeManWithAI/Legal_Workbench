"""仅在独立库验证真实图的跨进程恢复。"""

import os
import subprocess
import sys
from uuid import uuid4

import pytest
from caseaxis import agent_graph as graph
from sqlalchemy import text


def test_durable_graph(space):
    pytest.importorskip("langgraph.checkpoint.postgres")
    name, engine = space
    with engine.begin() as c:
        c.execute(
            text(
                "CREATE SCHEMA IF NOT EXISTS agent_checkpoint AUTHORIZATION caseaxis_app"
            )
        )
    graph.initialize(name)
    thread = uuid4()
    code = """import os,sys
from caseaxis.agent_graph import step,VERSION
name, thread = sys.argv[1:]
assert len(step(name,thread,VERSION,0)["branches"])==6
assert step(name,thread,VERSION,1,{"targets":["C06","C10"]})["phase"]=="APPROVAL"
os._exit(23)
"""
    proc = subprocess.run(
        [sys.executable, "-c", code, name, str(thread)],
        timeout=65,
        check=False,
        env=dict(os.environ, LANGSMITH_TRACING="false"),
    )
    assert proc.returncode == 23
    result = graph.step(name, thread, graph.VERSION, 2, {"choice": "approve"})
    assert result["branches"] == ["C06", "C10"]
    assert graph.step(name, thread, graph.VERSION, 2, {"choice": "approve"}) == result
    assert graph.step(name, thread, graph.VERSION, 3, {})["phase"] == "REVIEW"
    with graph.storage(name) as saver:
        snapshot = saver.get({"configurable": {"thread_id": str(thread)}})
        assert set(snapshot["channel_values"]) <= set(graph.Workflow.__annotations__)
    with pytest.raises(ValueError):
        graph.step(name, thread, "old", 3)
    with pytest.raises(ValueError):
        graph.initialize("caseaxis")
