"""按 PRD §12.5～12.7 登记。仅允许合成适配器使用获准的工具。"""

import json
from pathlib import Path

from .agent_graph import INITIAL
from .operations import digest

CATALOG = json.loads(Path(__file__).with_name("agent_catalog.json").read_text("utf8"))
ROLES = CATALOG["roles"]
TOOLS = CATALOG["tools"]
LOCAL = {"T05", "T12", "T16"}
RELEASE = "lab-1"
ACTIVE = set(INITIAL) | {"A02", "A03", "A04", "A05", "A06", "A08", "C24"}


def register(rows):
    skills = {}
    for key, (name, inputs, outputs, deps, required, conditional) in rows.items():
        skills[key] = {
            "skill_id": key,
            "name": name,
            "version": RELEASE,
            "description": f"依据{inputs}提供{outputs}",
            "applicable_case_types": ["民间借贷"] if key.startswith("L") else ["通用"],
            "instructions": f"只在授权范围内执行{name}，标记缺失依据和未覆盖范围。",
            "dependencies": deps,
            "allowed_tools": required + conditional,
            "input_schema": inputs,
            "output_schema": outputs,
            "quality_rules": ["原文定位", "同一快照", "保留不同解释"],
            "completion_conditions": ["逐项报告覆盖"],
            "stop_conditions": ["失权", "超时", "额度不足"],
            "token_budget": 0,
        }
    return skills


SKILLS = register(CATALOG["skills"])


def validate(skills=SKILLS, roles=ROLES):
    owners = [key for group in roles.values() for key in group]
    expected = {
        f"{p}{n:02}" for p, count in (("A", 8), ("C", 24), ("L", 6)) for n in range(1, count + 1)
    }
    if len(roles) != 6 or len(owners) != 38 or set(owners) != expected or set(skills) != expected:
        raise ValueError("技能登记或主责不唯一")
    seen = set()

    def visit(key, path):
        if key in path or key not in skills:
            raise ValueError("循环或缺失依赖")
        if key in seen:
            return
        skill = skills[key]
        if (
            skill["version"] != RELEASE
            or set(skill) != set(SKILLS["A01"])
            or skill["skill_id"] != key
        ):
            raise ValueError("版本或字段不匹配")
        if not set(skill["allowed_tools"]) <= TOOLS.keys():
            raise ValueError("工具未登记")
        for dep in skill["dependencies"]:
            visit(dep, path | {key})
        seen.add(key)

    for key in skills:
        visit(key, set())
    return digest([roles, skills, TOOLS])


def permit(key, tool, allowed):
    if key not in ACTIVE or SKILLS[key]["version"] != RELEASE:
        raise ValueError("技能未启用")
    if tool not in LOCAL.intersection(allowed, SKILLS[key]["allowed_tools"]):
        raise ValueError("工具未授权或未启用")


# 这三段只来自本地演练材料，绝不接收前端上传或指定文件路径。
TEXTS = {
    "note": ("借条", "第 1 页第 1 行", "今借到人民币 500000 元。"),
    "receipt": ("回单", "第 1 页第 2 行", "收款人甲，转账金额 450000 元。"),
    "chat": ("聊天记录", "第 3 条", "余款另由乙代收？之前说的投资款还要核实。"),
}
SCOPE = {
    "C03": ["note"],
    "C04": ["chat"],
    "C05": ["note", "receipt"],
    "C06": ["receipt", "chat"],
    "C10": ["note", "receipt"],
    "C11": ["chat"],
}
LABELS = dict(
    zip(INITIAL, ["有利证据", "不利证据", "矛盾分析", "证据关联", "证据缺口", "关键线索"])
)
RESULTS = {
    "C03": "借条载明 50 万元，交付范围仍需核对。",
    "C04": "聊天出现投资款表述，保留其他交易性质的可能。",
    "C05": "借条与回单相差 5 万元。差额性质尚未确定。",
    "C06": "核对甲收款与乙代收的关系，尚无乙收款回单。",
    "C10": "所查借条与回单未覆盖其余 5 万元交付。",
    "C11": "其他收款渠道仅为待核假设。",
}
QUESTIONS = {
    "C06": "核对乙是否代收及对应转账凭证",
    "C10": "核对差额是否另有交付凭证",
}


def manifest():
    return {
        "kind": "agent-lab-v1",
        "scope_ids": [],
        "rows": [],
        "sources": {
            k: {
                "title": title,
                "location": loc,
                "text": body,
                "version": digest([k, title, loc, body]),
            }
            for k, (title, loc, body) in TEXTS.items()
        },
    }


def packet(run, skill, phase, upstream):
    if skill not in INITIAL or (phase == "INITIAL" and upstream):
        raise ValueError("不允许跨分支发现")
    if phase not in ("INITIAL", "FOLLOWUP") or (
        phase == "FOLLOWUP" and (skill not in QUESTIONS or not upstream)
    ):
        raise ValueError("缺少专项依据")
    sources = SCOPE[skill] if phase == "INITIAL" else list(TEXTS)
    return {
        "run": str(run),
        "phase": phase,
        "skill": skill,
        "version": RELEASE,
        "sources": sources,
        "upstream": upstream,
        "tools": sorted(LOCAL.intersection(SKILLS[skill]["allowed_tools"])),
    }


def simulate(context, sources):
    skill = context["skill"]
    if skill not in ACTIVE or SKILLS[skill]["version"] != RELEASE:
        raise ValueError("技能已撤回")
    if set(sources) != set(context["sources"]):
        raise ValueError("越界读取")
    for required in CATALOG["skills"][skill][4]:
        permit(skill, required, context["tools"])
    refs = [{"key": k, **source} for k, source in sources.items()]
    finding = {"refs": refs, "text": RESULTS[skill], "hypothesis": True}
    if skill == "C05":
        permit(skill, "T12", context["tools"])
        import re

        amounts = [int(re.search(r"[0-9]+", sources[k]["text"])[0]) for k in ("note", "receipt")]
        finding["difference"] = amounts[0] - amounts[1]
    if context["phase"] == "FOLLOWUP":
        finding["text"] = "已复查三份合成材料，未找到其他付款凭证。是否代收仍待人工核实。"
    return finding


def check(context, answer):
    permit("C24", "T16", {"T16"})
    source = manifest()["sources"]
    if not answer.get("refs") or answer["refs"] != [
        {"key": k, **source[k]} for k in context["sources"]
    ]:
        return False
    if context["skill"] == "C05" and answer.get("difference") != 50000:
        return False
    expected = (
        RESULTS[context["skill"]]
        if context["phase"] == "INITIAL"
        else "已复查三份合成材料，未找到其他付款凭证。是否代收仍待人工核实。"
    )
    return answer.get("text") == expected and answer.get("hypothesis") is True
