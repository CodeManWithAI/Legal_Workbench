"""AR13 固定虚构样本的拒收回放。无供应商调用，无业务库连接。"""

import json
import os
import re
import sys
import time
from hashlib import sha256
from html import escape
from uuid import UUID

from caseaxis import argument_checks
from caseaxis import argument_protocol as protocol

import argument_probe as probe

ROOT = probe.roles.ROOT / ".local" / "ar13-synthetic-replays"
TTL = 24 * 60 * 60
LIMIT = 256_000
PHASES = {
    "preread": "独立预读",
    "draft": "我方起稿",
    "challenge": "模拟质疑",
    "response": "我方回应",
    "review": "对照终审",
}
RULES = {
    "PERFORMANCE": "检查原件是否支持履行断言，特别注意是否把比较、否定或疑问读成了肯定陈述。",
    "GAP_PERFORMANCE": "核对是否将材料差额推断为实际付款。",
    "GAP_QUALIFIER": "核对差额的限定对象，区分核查请求与事实陈述。",
    "GAP_EVIDENCE": "核对两份原件是否属于同一要件，并且所引句子都包含金额。",
    "AMOUNT": "核对数字、币种和单位，检查该金额是否能由所引凭证得出。",
    "SPEAKER": "核对说话人和经主办确认的实际陈述，模拟质疑不能当成真实发言。",
    "LITERAL": "核对日期、中文金额、法规名和条号是否有原文支持。",
    "QUOTE": "逐字核对引文，保留主体、否定词和限制条件。",
    "SERIAL": "核对交易编号是否来自本条引用的原件。",
}
_FIELDS = {"text", "gap", "condition", "alternative", "reason", "impact", "repair"}
_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def _require(ok):
    if not ok:
        raise ValueError("REPLAY_REFUSED")


def _path(key, ext):
    _require(_ID.fullmatch(key) and ext in ("json", "html"))
    path = ROOT / (key + "." + ext)
    _require(not path.is_symlink() and path.resolve().parent == ROOT.resolve())
    return path


def prepare_capture():
    """以实际联验账户创建私有目录，发送前确认能写入和回读。"""
    from tempfile import TemporaryFile

    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(ROOT.resolve() == ROOT.absolute())
    cleanup()
    with TemporaryFile(dir=ROOT) as check:
        check.write(b"ar13")
        check.seek(0)
        _require(check.read() == b"ar13")


def cleanup():
    """过期后不再读取。仅清理本模块目录内按调用号命名的文件。"""
    if not ROOT.exists():
        return
    _require(ROOT.resolve() == ROOT.absolute())
    now = time.time()
    for item in ROOT.iterdir():
        if not _ID.fullmatch(item.stem) or item.suffix not in (".json", ".html"):
            continue
        if item.is_symlink() or not item.is_file():
            continue
        source = item.with_suffix(".json")
        if source.is_symlink() or not source.exists() or now - source.stat().st_mtime >= TTL:
            item.unlink(missing_ok=True)


def _business(phase, value):
    """只接收结构完整的业务对象。未知字段、推理封装和工具内容一律不保存。"""
    kind, prefix, model = protocol.KINDS[phase]
    _require(set(value) == {"records", "uncovered"})
    _require(type(value["records"]) is list and 0 < len(value["records"]) <= 100)
    _require(type(value["uncovered"]) is list)
    _require(
        all(isinstance(s, str) and re.fullmatch(r"[MFEL]\d{2,3}", s) for s in value["uncovered"])
    )
    for i, row in enumerate(value["records"], 1):
        _require(type(row) is dict and not protocol.BOUND.intersection(row))
        refs = row["refs"]
        _require(isinstance(refs, list) and len(refs) <= 300)
        _require(
            all(isinstance(r, str) and re.fullmatch(r"[MFEL]\d{2,3}(?:\.\d+)?", r) for r in refs)
        )
        bound = {"kind": kind, "key": f"{prefix}{i:02}", "refs": []}
        if phase == "draft":
            bound["burden"] = "冻结要件"
        if phase == "challenge":
            bound["origin"] = "simulated"
        model.model_validate(row | bound)
        if phase == "review":
            _require(all(re.fullmatch(r"[IAPR]\d{2,3}", k) for k in row["parts"]))


def _check(data):
    packet, output = data["packet"], data["output"]
    ctx = packet["context"]
    _require((ctx | {"parts": []}) == probe.sample())
    _require(
        packet["snapshot_digest"] == sha256(probe.providers.canonical(probe.sample())).hexdigest()
    )
    _require(str(UUID(packet["step_id"])) == packet["step_id"])
    _require(set(packet) == {"context", "phase", "snapshot_digest", "skill_version", "step_id"})
    _require(probe.roles.Context.model_validate(ctx).model_dump(exclude_none=True) == ctx)
    _require(packet["phase"] in PHASES)
    if packet["phase"] in ("draft", "preread"):
        _require(not ctx["parts"])
    _require(re.fullmatch(r"C(?:18|19|20)\.[a-z]+\.\d+", packet["skill_version"]))
    _business(packet["phase"], output)
    _require(
        not re.search(
            r"(?i)<(?:think|analysis|reasoning)\b|bearer\s+|sk-[a-z0-9_-]{16,}",
            json.dumps(data, ensure_ascii=False),
        )
    )


def _failure(exc):
    return {"code": exc.code, "index": exc.index, "field": exc.field, "rule": exc.rule}


def _run(data):
    try:
        probe.decode(data["packet"], probe.providers.canonical(data["output"]).decode())
    except protocol.ProtocolError as exc:
        return _failure(exc)
    except probe.Refused:
        return {"code": "INCOMPLETE_SAMPLE", "index": None, "field": "", "rule": ""}
    return {"code": "PASS", "index": None, "field": "", "rule": ""}


def _locate(data):
    """将同字段的句子逐条送回相同校验器。只标出能独立复现相同错误的原句。"""
    fail = data["failure"]
    if fail["field"] not in _FIELDS or fail["index"] is None:
        return None
    rows = data["output"]["records"]
    row = rows[fail["index"]]
    field = fail["field"]
    text = row[field]
    for i, match in enumerate(re.finditer(r"[^。！？!?；;\n]+[。！？!?；;\n]*", text)):
        if i >= 24:
            break
        if not match[0].strip():
            continue
        changed = rows.copy()
        changed[fail["index"]] = row | {field: match[0]}
        candidate = data | {"output": data["output"] | {"records": changed}}
        if _run(candidate) == fail:
            return list(match.span())
    return None


def _make(packet, content, exc):
    _require(type(content) is str and len(content.encode()) <= LIMIT)
    value = protocol._load(content, set())
    data = {"packet": packet, "output": value, "failure": _failure(exc)}
    _check(data)
    _require(_run(data) == data["failure"])
    data["span"] = _locate(data)
    data["created"] = int(time.time())
    _require(len(probe.providers.canonical(data)) <= LIMIT)
    return data


def capture(packet, content, exc):
    """只从合成联验中已计量且协议拒收的步骤调用，失败时保留原拒收结果。"""
    if exc.code in {"OUTPUT_FORMAT", "OUTPUT_BINDING"}:
        return "not_eligible"
    data = _make(packet, content, exc)
    key = packet["step_id"]
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(ROOT.resolve() == ROOT.absolute())
    path = _path(key, "json")
    payload = probe.providers.canonical(data)
    with open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        out.write(probe.providers.canonical({"sha256": sha256(payload).hexdigest(), "case": data}))
    return key


def replay(key):
    cleanup()
    source = _path(key, "json")
    _require(0 <= time.time() - source.stat().st_mtime < TTL)
    _require(source.stat().st_size <= LIMIT + 128)
    envelope = json.loads(source.read_bytes())
    data = envelope["case"]
    _require(sha256(probe.providers.canonical(data)).hexdigest() == envelope["sha256"])
    _require(0 <= time.time() - data["created"] < TTL)
    _check(data)
    _require(data["packet"]["step_id"] == key)
    current = _run(data)
    span = _locate(data | {"failure": current})
    same = current == data["failure"] and span == data["span"]
    page = render(data, current, span, same)
    target = _path(key, "html")
    if target.exists():
        target.unlink()
    with open(target, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        out.write(page)
    return {"id": key, "same_result": same, "current": current["code"]}


def cli(args):
    if args == ["--demo"]:
        packet, _ = probe.build("preread", {})
        value = json.loads(probe.simulated_content("preread", "clean"))
        value["records"][0]["text"] = (
            "两份材料记载的金额有差异。借款人已收到64万元。需回查其他凭证。"
        )
        content = json.dumps(value, ensure_ascii=False)
        try:
            probe.decode(packet, content)
        except protocol.ProtocolError as exc:
            data = _make(packet, content, exc)
            demo = ROOT.with_name("ar13-replay")
            demo.mkdir(mode=0o700, parents=True, exist_ok=True)
            _require(demo.resolve() == demo.absolute())
            target = demo / "demo.html"
            _require(not target.is_symlink())
            target.write_text(
                render(data, data["failure"], data["span"], True, demo=True), encoding="utf-8"
            )
            return {"demo": True, "paid_calls": 0}
        raise ValueError
    if args == ["--list"]:
        cleanup()
        return {
            "ids": sorted(
                f.stem for f in ROOT.glob("*.json") if _ID.fullmatch(f.stem) and not f.is_symlink()
            )
        }
    if len(args) == 2 and args[0] == "--replay":
        return replay(args[1])
    if len(args) == 2 and args[0] == "--delete":
        _require(ROOT.resolve() == ROOT.absolute())
        for ext in ("html", "json"):
            _path(args[1], ext).unlink(missing_ok=True)
        return {"deleted": True}
    raise ValueError


def _comparison(packet, row, rule):
    """仅展示固定虚构样本里的预计原件与本条选择。对照不回填原回执。"""
    if rule not in {"GAP_EVIDENCE", "GAP_MISSING", "GAP_REPEATED", "GAP_MIXED"}:
        return ""
    pairs = argument_checks.differences(packet["context"])
    if len(pairs) != 1:
        return ""
    refs = set(row.get("refs", []))
    labels = []
    for alias in pairs[0]["refs"]:
        state = (
            "缺少独立核对意见"
            if rule == "GAP_MISSING"
            else "本条已引"
            if alias in refs
            else "本条未引"
        )
        labels.append(f"<code>{escape(alias)}</code> {state}")
    return "<h2>待核差额所需原件</h2><p>" + "　".join(labels) + "</p>"


def _issue(data, fail, span, title):
    packet, index = data["packet"], fail["index"]
    row = data["output"]["records"][index] if index is not None else {}
    body = row.get(fail["field"], row.get("text", ""))
    label = "触发字段" if fail["field"] in _FIELDS else "涉及记录（无法定位到单个字段）"
    if index is None:
        label = "整份回复"
    if not isinstance(body, str):
        body = json.dumps(body, ensure_ascii=False)
    excerpt = escape(body)
    if span:
        start, end = span
        excerpt = (
            escape(body[:start])
            + "<mark>"
            + escape(body[start:end])
            + "</mark>"
            + escape(body[end:])
        )
        label = "可独立复现的原句"
    links = {s["alias"]: s for s in packet["context"]["sources"]}
    lines = []
    for ref in row.get("refs", []):
        src = links.get(ref)
        quote = src["text"] if src else "编号未匹配固定样本，请回查引用。"
        lines.append(f"<li><code>{escape(ref)}</code> {escape(quote)}</li>")
    position = f"第 {index + 1} 条" if index is not None else "整份回复"
    rule = fail["rule"] or fail["code"]
    advice = RULES.get(rule, protocol.MESSAGES.get(fail["code"], "请核对样本完整性。"))
    excerpt = f"<blockquote>{excerpt}</blockquote>" if excerpt else ""
    cited = ""
    if index is not None:
        items = "".join(lines) or "<li>本条没有可展示的引用。</li>"
        cited = f"<h2>本条引用的材料</h2><ul>{items}</ul>"
    return f"""<section><h2>{title} · {label}</h2>
<small>{position}　/　{escape(fail["field"] or "整体")}　/　{escape(fail["code"])}　/　{escape(rule)}</small>
{excerpt}<p>{escape(advice)}</p>
{_comparison(packet, row, rule)}{cited}</section>"""


def render(data, current, span, same, *, demo=False):
    packet, fail = data["packet"], data["failure"]
    phase = packet["phase"]
    result = (
        "复现相同错误"
        if same
        else "当前校验通过"
        if current["code"] == "PASS"
        else "触发位置已变化"
        if current == fail
        else "结果已变化"
    )
    origin = "离线演示 · 人工构造，非历史模型回复" if demo else "固定虚构材料 · 合成联验"
    issues = _issue(data, fail, data["span"], "首次检查")
    if not same and current["code"] != "PASS":
        issues += _issue(data, current, span, "本地回放")
    whole = escape(json.dumps(data["output"], ensure_ascii=False, indent=2))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>案轴 · 拒收回放</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f5ef;color:#203834;font:16px/1.8 system-ui,"Microsoft YaHei",sans-serif}}
main{{max-width:850px;margin:auto;padding:36px 5vw 60px;overflow-wrap:anywhere}}
header{{color:#17655a;font-size:14px;border-top:4px solid;padding-top:12px;display:flex;justify-content:space-between;flex-wrap:wrap}}
h1{{font-size:clamp(25px,4vw,35px);margin:24px 0 0}}h2,summary{{font-size:16px;font-weight:650;margin:0 0 8px}}
section,details{{background:white;border:1px solid #d9dfd8;border-radius:10px;padding:20px;margin:15px 0}}
small{{color:#49635e}}code{{color:#185e55;background:#e9f3ef;padding:4px 7px;border-radius:4px}}
mark{{background:#ffe3ad;color:#65350e;padding:3px 0}}blockquote{{margin:14px 0;font-size:20px;white-space:pre-wrap}}
ul{{padding:0;list-style:none}}li{{margin:10px 0}}summary{{cursor:pointer}}pre{{white-space:pre-wrap;font-size:14px}}
</style></head><body><main><header><b>案轴　/　法律论证</b><span>{origin}</span></header>
<h1>{PHASES[phase]} · {result}</h1><small>{escape(packet["skill_version"])}</small>
{issues}
<section>
<small>固定样本中，借条与回单相差 7 万元。该差额待核，不能据此确认交付。</small></section>
<details><summary>查看本步业务字段</summary><pre>{whole}</pre></details>
<small>离线回放不调用模型，也不改变原批次的用量、拒收或审批结果。高亮表示该句能独立触发原规则，未高亮时请核对完整字段。</small>
</main></body></html>"""


if __name__ == "__main__":
    try:
        print(json.dumps(cli(sys.argv[1:]), ensure_ascii=True))
    except Exception:  # noqa: BLE001 不回显路径、样本与上游异常。
        raise SystemExit("REPLAY_UNAVAILABLE") from None
