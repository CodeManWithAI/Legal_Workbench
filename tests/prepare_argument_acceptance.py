"""生成分角色的虚构试标包。只运行本机协议，不接受卷宗路径、模型配置或联网参数。"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "argument_preparation"
DEST = HERE.parents[1] / "产出" / "案轴V0.8-验收准备包-06"
REPORTS = {
    "lead": "00-负责人入口",
    "test": "01-五步联验",
    "reviewer1": "02-律师甲-独立试标",
    "reviewer2": "03-律师乙-独立试标",
    "judge": "04-第三人裁决",
    "blind": "05-负责人-匿名分发",
    "rate": "06-律师-匿名评阅",
    "score": "07-负责人-配对汇总",
}


def exercise():
    import argument_probe as p
    import argument_trial as t

    preview = t.preview("full-v5")
    phases = preview["stages"]["full"]["phases"]
    if phases != ("preread", "draft", "challenge", "response", "review"):
        raise RuntimeError("阶段顺序发生变化")
    cases = []
    for scenario in ("clean", "qualified", "gap-request", "dedicated"):
        accepted = {}
        for phase in phases:
            packet, _ = p.build(phase, accepted)
            rows, fixes = p.decode(packet, p.simulated_content(phase, scenario))
            if fixes:
                raise RuntimeError("出现未预期的格式整理")
            accepted[phase] = rows
        checks = t.sample_checks("full", accepted)
        if not all(checks.values()) or len(accepted["review"]) != 7:
            raise RuntimeError("合成对照未通过")
        cases.append([scenario, len(accepted), len(checks)])
    controls = []
    for target, field, text, rule in (
        ("preread", "text", "两份记载相差7万元。", "GAP_QUALIFIER"),
        (
            "draft",
            "alternative",
            "若有其他安排，差额7万元或以现金交付。",
            "GAP_QUALIFIER",
        ),
        ("challenge", "impact", "差额7万元仍待核实。", "GAP_EVIDENCE"),
        ("response", "text", "差额8万元待核。", "AMOUNT"),
        ("review", "reason", "借款人已收到64万元。", "PERFORMANCE"),
    ):
        accepted = {}
        for phase in phases:
            packet, _ = p.build(phase, accepted)
            value = json.loads(p.simulated_content(phase, "clean"))
            if phase == target:
                record = value["records"][0]
                record[field] = text
                if target == "challenge":
                    record.update(refs=["L01"], text="依据是否充分？")
            try:
                rows, _ = p.decode(packet, json.dumps(value))
            except p.protocol.ProtocolError as error:
                if (phase, error.code, error.field, error.rule) != (
                    target,
                    "UNSUPPORTED_CLAIM",
                    field,
                    rule,
                ):
                    raise
                controls.append([phase, field, rule, len(accepted)])
                break
            if phase == target:
                raise RuntimeError("反例未被拒收")
            accepted[phase] = rows
    comparisons = []
    for case, expected in (
        ("one-sided", "GAP_EVIDENCE"),
        ("law-only", "GAP_EVIDENCE"),
        ("duplicate", "GAP_REPEATED"),
        ("omitted", "GAP_MISSING"),
    ):
        result = p.offline_stage("full", case)
        (step,) = result["steps"]
        if (
            result["passed"]
            or step["state"] != "rejected"
            or (step["rule"] or step["reason"]) != expected
        ):
            raise RuntimeError("差额校验未按预期在预读拒收")
        comparisons.append([case, expected])
    # 独立构造补证问项，避免读取受限回执或将历史批次误当成通过。
    inquiries = []
    packet, _ = p.build("preread", {})
    for sentence, expected in (
        ("核实64万元借款的实际交付方式与对应交易。", "PASS"),
        ("核实65万元借款的实际交付方式与对应交易。", "AMOUNT"),
        ("核实64万元借款的实际交付方式，借款人已收到64万元。", "PERFORMANCE"),
        ("核实64万元借款的实际交付方式，仍有7万元尚未支付。", "GAP_QUALIFIER"),
    ):
        sample = json.loads(p.simulated_content("preread", "dedicated"))
        sample["records"][0]["gap"] = sentence
        try:
            p.decode(packet, json.dumps(sample))
            rule = "PASS"
        except p.protocol.ProtocolError as error:
            rule = error.rule
        if rule != expected:
            raise RuntimeError(f"补证分句检查异常，预期 {expected}，实际 {rule}")
        inquiries.append([sentence, rule])
    return {
        "inquiries": inquiries,
        "day": p.DAY,
        "plan": preview,
        "cases": cases,
        "controls": controls,
        "comparisons": comparisons,
        "paid_calls": 0,
        "simulated": True,
    }


def build(dest):
    cases = json.loads((ASSETS / "cases.json").read_text("utf8"))
    template = (ASSETS / "page.html").read_text("utf8")
    evidence = exercise()
    dest.mkdir(parents=True, exist_ok=True)
    for role, name in REPORTS.items():
        payload = {"role": role, "name": name}
        if role in ("lead", "test"):
            payload["evidence"] = evidence
        if role == "lead":
            payload["files"] = list(REPORTS.values())[1:]
        if role != "test":
            payload["samples"] = cases
        if role in ("judge", "score"):
            payload["metrics"] = json.loads((ASSETS / "metrics.json").read_text("utf8"))
        program = "review" if role.startswith("reviewer") else role
        js = (ASSETS / (program + ".js")).read_text("utf8")
        page = template.replace("/*PROGRAM*/", js).replace(
            "/*PAYLOAD*/",
            json.dumps(payload, ensure_ascii=False).replace("<", r"\u003c"),
        )
        target = dest / f"{name}.html"
        if target.is_symlink() or target.exists() and target.read_text("utf8") != page:
            raise FileExistsError("请保留已有准备包，再生成新目录。")
        if not target.exists():
            target.write_text(page, "utf8")
    return evidence


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit(2)
    result = build(DEST)
    print(
        json.dumps(
            {
                "files": len(REPORTS),
                "positive": len(result["cases"]),
                "negative": len(result["controls"]) + len(result["comparisons"]),
                "inquiry_controls": len(result["inquiries"]),
                "paid_calls": 0,
                "simulated": True,
            }
        )
    )
