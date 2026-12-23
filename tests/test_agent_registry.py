import json
from copy import deepcopy

import pytest
from caseaxis import agent_registry as reg
from caseaxis.runtime import ROOT


def test_catalog():
    assert reg.validate()
    defs = json.loads(
        (ROOT / "contracts/api/agent-tools.schema.json").read_text("utf8")
    )["$defs"]
    assert len(reg.TOOLS) == 16 and all(
        k + "Input" in defs and k + "Output" in defs for k in reg.TOOLS
    )
    assert all(len(item) == 14 for item in reg.SKILLS.values())
    roles = deepcopy(reg.ROLES)
    roles["证据智能体"].append("A01")
    with pytest.raises(ValueError):
        reg.validate(roles=roles)
    for change in (
        {"version": "withdrawn"},
        {"dependencies": ["C03"]},
        {"allowed_tools": ["T99"]},
    ):
        skills = deepcopy(reg.SKILLS)
        skills["C03"].update(change)
        with pytest.raises(ValueError):
            reg.validate(skills)


def test_context():
    with pytest.raises(ValueError):
        reg.packet("r", "C10", "INITIAL", ["C03"])
    for key, tool, allowed in [
        ("C10", "T12", ["T12"]),
        ("C17", "T13", ["T13"]),
        ("C03", "T05", []),
    ]:
        with pytest.raises(ValueError):
            reg.permit(key, tool, allowed)
    for skill in reg.INITIAL:
        p = reg.packet("r", skill, "INITIAL", [])
        sources = {k: reg.manifest()["sources"][k] for k in p["sources"]}
        item = reg.simulate(p, sources)
        assert reg.check(p, item)
        item["refs"][0]["text"] = "篡改"
        assert not reg.check(p, item)
        with pytest.raises(ValueError):
            reg.simulate(p, dict(sources, foreign={}))
