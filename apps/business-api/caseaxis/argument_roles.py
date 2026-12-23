"""只处理服务端已核权的快照。模型只能返回本步意见，不得新增证据、角色、调用或决定。"""

import json
import os
import re
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from . import argument_language as language

ROOT = Path(__file__).resolve().parents[3]
GATE = ROOT / "apps/model-gateway/argument_generation.py"
READS = {
    "draft": (),
    "preread": (),
    "challenge": ("draft",),
    "response": ("draft", "challenge"),
    "review": ("preread", "draft", "challenge", "response"),
    "followup": ("draft", "challenge", "response"),
    "rebuttal": ("draft", "challenge", "response", "followup"),
}
VERSIONS = {
    "draft": "C18.draft.5",
    "challenge": "C19.challenge.5",
    "response": "C18.response.5",
    "preread": "C20.preread.5",
    "review": "C20.review.5",
    "followup": "C19.followup.1",
    "rebuttal": "C18.rebuttal.1",
}
DIMENSIONS = ("completeness", "accuracy", "sufficiency", "adverse", "law", "burden", "consistency")
Text = Annotated[str, Field(min_length=1, max_length=4000, pattern=r"\S")]
Label = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]
Alias = Annotated[str, Field(pattern=r"^[MFEL](?:0[1-9]|[1-9][0-9]|100)$")]
Kind = Literal["element", "row", "fact", "evidence", "unit", "law"]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Source(Strict):
    alias: Alias
    version: Label
    kind: Kind
    text: Annotated[str, Field(min_length=1, max_length=100000, pattern=r"\S")]


class Row(Strict):
    alias: Alias
    element: Label
    burden: Label
    gap: str = Field(max_length=1000)
    reason: str = Field(max_length=1000)
    facts: list[Alias]
    support: list[Alias]
    counter: list[Alias]
    laws: list[Alias] = Field(min_length=1)


class Ref(Strict):
    alias: Alias
    version: Label
    use: Kind
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: Text


class Record(Strict):
    text: Text
    refs: list[Ref] = Field(max_length=300)


class Claim(Record):
    kind: Literal["claim"]
    key: str = Field(pattern=r"^P[0-9]{2,3}$")
    element: Alias
    burden: Label
    alternative: Text
    condition: Text
    gap: Text


class Challenge(Record):
    kind: Literal["challenge"]
    key: str = Field(pattern=r"^A[0-9]{2,3}$")
    origin: Literal["simulated"]
    target: str = Field(pattern=r"^P[0-9]{2,3}$")
    risk: Literal["major", "normal", "minor"]
    impact: Text
    gap: str = Field(max_length=1000)
    ground: (
        Literal["amount", "nature", "identity", "source", "law", "burden", "procedure"] | None
    ) = None
    transaction: Alias | None = None


class Response(Record):
    kind: Literal["response"]
    key: str = Field(pattern=r"^R[0-9]{2,3}$")
    target: str = Field(pattern=r"^A[0-9]{2,3}$")
    choice: Literal["support", "narrow", "gap", "unable"]


class Precheck(Record):
    kind: Literal["precheck"]
    key: str = Field(pattern=r"^I[0-9]{2,3}$")
    gap: str = Field(max_length=1000)


class Check(Record):
    kind: Literal["check"]
    key: str = Field(pattern=r"^Q[0-9]{2,3}$")
    dimension: Literal[
        "completeness", "accuracy", "sufficiency", "adverse", "law", "burden", "consistency"
    ]
    status: Literal["pass", "issue", "insufficient"]
    parts: list[str]
    reason: Text
    impact: Text
    route: Literal["supplement", "verify_fact", "verify_law", "revise", "none"]
    repair: str = Field(max_length=1000)


class Statement(Strict):
    alias: Alias
    speaker: Label
    quote: Text
    confirmed: bool


AREAS = ("事实", "证据", "法律关系", "举证责任", "法律适用", "程序", "请求与计算")
AREA_STATES = ("已检查", "不适用", "缺少材料", "范围受限", "尚未检查")


def version(phase, mode):
    if mode == "practice":
        return (
            ("C19" if phase in ("challenge", "followup") else "C20") + ".practice." + phase + ".1"
        )
    return "C19.survey.1" if mode == "limited" and phase == "challenge" else VERSIONS[phase]


class Context(Strict):
    survey: Literal[True] | None = None
    practice: Literal[True] | None = None
    side: Literal["claimant", "respondent"]
    opponent: Label
    claim: Label
    issue: Label
    as_of: str
    cutoff: str
    rows: list[Row] = Field(min_length=1, max_length=20)
    sources: list[Source] = Field(min_length=1, max_length=320)
    actual_statements: list[Statement] = Field(max_length=100)
    parts: list[Claim | Challenge | Response | Precheck] = Field(max_length=300)


class Output[T: Record](Strict):
    directions: dict[str, str] | None = None
    step_id: str
    snapshot_digest: str
    skill_version: str
    covered: list[Alias]
    uncovered: list[Alias]
    records: list[T] = Field(max_length=100)


OUTPUT = {
    "draft": Output[Claim],
    "challenge": Output[Challenge],
    "response": Output[Response],
    "preread": Output[Precheck],
    "review": Output[Check],
    "followup": Output[Challenge],
    "rebuttal": Output[Response],
}


def _require(ok):
    if not ok:
        raise ValueError("INVALID_ROLE_RESULT")


def _unique(values):
    return len(values) == len(set(values))


def _check_context(ctx, phase):
    _require(date.fromisoformat(ctx.as_of).isoformat() == ctx.as_of)
    _require(datetime.fromisoformat(ctx.cutoff).tzinfo is not None)
    sources = {s.alias: s for s in ctx.sources}
    _require(len(sources) == len(ctx.sources) and _unique([r.alias for r in ctx.rows]))
    for s in ctx.sources:
        _require(
            s.kind
            in {"M": ("row", "element"), "F": ("fact",), "E": ("evidence", "unit"), "L": ("law",)}[
                s.alias[0]
            ]
        )
    for row in ctx.rows:
        for ids, prefix in (
            ([row.alias], "M"),
            (row.facts, "F"),
            (row.support, "E"),
            (row.counter, "E"),
            (row.laws, "L"),
        ):
            _require(_unique(ids) and all(a.startswith(prefix) and a in sources for a in ids))
        _require(sources[row.alias].text == row.element)
    for statement in ctx.actual_statements:
        _require(
            statement.confirmed
            and statement.alias.startswith("E")
            and statement.quote == sources[statement.alias].text
            and statement.speaker == ctx.opponent
        )
    kinds = {r.kind for r in ctx.parts}
    parts = {p.key: p for p in ctx.parts}
    _require(len(parts) == len(ctx.parts))
    for p in ctx.parts:
        if isinstance(p, Challenge):
            _require(isinstance(parts[p.target], Claim))
        elif isinstance(p, Response):
            _require(isinstance(parts[p.target], Challenge))
    if phase in ("draft", "preread"):
        _require(not kinds)
    else:
        _require("claim" in kinds)
        _require(("precheck" in kinds) == (phase == "review"))
        if phase == "response":
            _require("challenge" in kinds)
        if phase in ("followup", "rebuttal"):
            _require({"challenge", "response"} <= kinds)
            answered = [r.target for r in ctx.parts if isinstance(r, Response)]
            challenges = {r.key for r in ctx.parts if isinstance(r, Challenge)}
            _require(
                _unique(answered) and (bool(challenges - set(answered)) == (phase == "rebuttal"))
            )
        if phase == "review":
            _require(
                sorted(r.target for r in ctx.parts if isinstance(r, Response))
                == sorted(c.key for c in ctx.parts if isinstance(c, Challenge))
            )
    return sources


def prepare(step_id, snapshot_digest, phase, context):
    """核对步骤、来源类别、立场和可读前序，独审预读禁止携带任何论点。"""
    try:
        ctx = Context.model_validate(context)
        _require(re.fullmatch("[0-9a-f]{64}", snapshot_digest))
        _require(not ctx.survey or phase == "challenge" and not ctx.practice)
        _require(not ctx.practice or phase in ("preread", "challenge", "followup", "review"))
        sources = _check_context(ctx, phase)
        for record in ctx.parts:
            _check_refs(record, sources)
        return {
            "step_id": str(UUID(str(step_id))),
            "snapshot_digest": snapshot_digest,
            "phase": phase,
            "skill_version": version(
                phase, "practice" if ctx.practice else "limited" if ctx.survey else "standard"
            ),
            "context": ctx.model_dump(exclude_none=True),
        }
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ValueError("INVALID_ROLE_INPUT") from None


def _check_refs(record, sources):
    aliases = [ref.alias for ref in record.refs]
    _require(_unique(aliases))
    for ref in record.refs:
        s = sources[ref.alias]
        _require(ref.version == s.version and ref.use == s.kind and ref.alias[0] != "M")
        _require(
            0 <= ref.start < ref.end <= len(s.text) and s.text[ref.start : ref.end] == ref.quote
        )
        # 原文区间必须覆盖完整句。保留前置否定、主体、金额单位与句尾的限制条件。
        stops = "。！？!?"
        _require(ref.start == 0 or s.text[ref.start - 1] in stops)
        _require(ref.end == len(s.text) or ref.quote[-1] in stops)
    return set(aliases)


# 未识别的中文金额只允许按原文引用。阿拉伯数字统一为十进制元，差额不代表交付。
MONEY = re.compile(
    r"(?<![\d.])([+-]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?)\s*([万亿]?)\s*(?:元|圆|块|(?<=[万亿]))"
)
LITERAL = re.compile(
    r"[零〇一二两三四五六七八九十百千壹贰叁肆伍陆柒捌玖拾佰仟][零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]*(?:元|圆|块|(?<=[万亿萬億]))"
    r"|\d{4}(?:[-/.年])\d{1,2}(?:[-/.月])\d{1,2}日?|《[^》]+》|第[一二三四五六七八九十百千万〇零\d]+条"
)


def money_value(match):
    """已匹配的数字精确换算为元。构造十进制数不依赖调用方的精度设置。"""
    number = match[1].replace(",", "").replace("，", "")
    _require(len(number) <= 20)
    return Decimal(number + {"": "", "万": "E+4", "亿": "E+8"}[match[2]])


def _money(text):
    return {money_value(match) for match in MONEY.finditer(text)}


class GroundingError(ValueError):
    """字段和规则仅由服务端指定，不携带意见或原件内容。"""

    def __init__(self, field, rule):
        super().__init__("UNSUPPORTED_CLAIM")
        self.field = field
        self.rule = rule


class PrereadError(ValueError):
    """独立预读只传递固定类别及条目位置，不包含金额或正文。"""

    def __init__(self, code, index=None):
        super().__init__("INVALID_ROLE_RESULT")
        self.code = code
        self.index = index


def _grounded(record, ctx):
    from . import argument_checks

    review = None
    allowed = None
    passages = [r.quote for r in record.refs]
    amounts = set().union(*(_money(s) for s in passages))
    verified = {s.quote for s in ctx.actual_statements if s.quote in passages}
    for name, text in record.model_dump().items():
        if name not in {"text", "impact", "condition", "alternative", "gap", "reason", "repair"}:
            continue
        _require("\x00" not in text)
        for quote in re.findall("“([^”]+)”", text):
            if not any(quote.rstrip("。！？!?") == s.rstrip("。！？!?") for s in passages):
                raise GroundingError(name, "QUOTE")
        for quote in LITERAL.findall(text):
            if not any(quote in s for s in passages):
                raise GroundingError(name, "LITERAL")
        for sentence in re.split("[。！？!?；;\n]", text):
            difference = False
            for match in MONEY.finditer(sentence):
                amount = money_value(match)
                state = language.gap_status(sentence, match)
                if amount in amounts and state is None:
                    continue
                difference = True
                # 后台落稿会独立校验已展开的意见。摘要、其他要件或无金额的分句不能凑成差额。
                if allowed is None:
                    allowed = argument_checks.allowed_differences(
                        ctx.model_dump(),
                        record.model_dump(),
                        {r.alias: r.quote for r in record.refs},
                    )
                if amount not in allowed:
                    # 只以全表区分“金额陌生”与“本条少引”，绝不据此放行或补引。
                    known = state is not None and any(
                        amount == Decimal(pair["difference_yuan"])
                        for pair in argument_checks.differences(ctx.model_dump())
                    )
                    if (
                        not known
                        and amount not in amounts
                        and not any(value - amount in amounts for value in amounts)
                    ):
                        raise GroundingError(name, "AMOUNT")
                    raise GroundingError(name, "GAP_EVIDENCE")
                if name == "gap" and language.gap_request(sentence, match):
                    continue
                if state in (None, "missing"):
                    raise GroundingError(name, "GAP_QUALIFIER")
                if state == "review":
                    review = (name, "GAP_QUALIFIER")
            if re.search(
                r"(?:对方|被告|原告|"
                + re.escape(ctx.opponent)
                + r")(?:已|明确|正式)?(?:说|称|表示|主张|承认|抗辩|答辩|否认|陈述|自认)",
                sentence,
            ) and not any(sentence in s for s in verified):
                raise GroundingError(name, "SPEAKER")
            performance = language.performance_status(sentence, passages)
            if performance == "unsupported":
                raise GroundingError(name, "GAP_PERFORMANCE" if difference else "PERFORMANCE")
            if performance == "review":
                review = (name, "PERFORMANCE")
    return review


_SERIAL = re.compile(r"(?:交易编号|交易号|流水号)[：:\s]*([A-Za-z0-9_-]+)")


def _review_coverage(parts, checks):
    """即使两方说法一致，也要核对所引交易编号，不能以一致替代核验。"""
    if all(check.status == "pass" for check in checks):
        covered = {key for c in checks for key in c.parts}
        _require(all(p.key in covered for p in parts if p.kind != "precheck" or p.gap.strip()))
    for part in parts:
        if part.kind == "precheck":
            continue
        assumes_same = any(
            re.search("同一笔|同一交易|同笔交易", sentence)
            and not re.search("不|无|未|待核|存疑|否|如果|可能|假设", sentence)
            for sentence in re.split("[。！？!?]", part.text)
        )
        numbers = {
            n for ref in part.refs if ref.alias.startswith("E") for n in _SERIAL.findall(ref.quote)
        }
        if assumes_same and len(numbers) > 1:
            _require(any(c.status != "pass" and part.key in c.parts for c in checks))


def _validate_records(ctx, phase, out):
    sources = _check_context(ctx, phase)
    scope = out.covered + out.uncovered
    _require(_unique(scope) and set(scope) == set(sources))
    rows = {r.alias: r for r in ctx.rows}
    parts = {p.key: p for p in ctx.parts}
    records = out.records
    _require(_unique([r.key for r in records]) and not (parts.keys() & {r.key for r in records}))
    if phase == "draft":
        _require(sorted(r.element for r in records) == sorted(rows))
    elif phase in ("response", "rebuttal"):
        answered = {p.target for p in ctx.parts if isinstance(p, Response)}
        _require(
            sorted(r.target for r in records)
            == sorted(p.key for p in ctx.parts if p.kind == "challenge" and p.key not in answered)
        )
    elif phase == "review":
        _require(sorted(r.dimension for r in records) == sorted(DIMENSIONS))
        _review_coverage(ctx.parts, records)
    elif phase == "preread":
        _require(records)
    for index, r in enumerate(records):
        refs = _check_refs(r, sources)
        _require(refs <= set(out.covered))
        if isinstance(r, Claim):
            row = rows[r.element]
            _require(
                r.burden == row.burden
                and r.element in out.covered
                and refs == set(row.facts + row.support + row.counter + row.laws)
            )
        elif isinstance(r, Challenge):
            _require(parts[r.target].kind == "claim" and (refs or r.gap.strip()))
            if r.transaction is not None:
                _require(r.transaction.startswith("E") and r.transaction in refs)
        elif isinstance(r, Response):
            _require(
                parts[r.target].kind == "challenge" and (refs or r.choice in ("gap", "unable"))
            )
        elif isinstance(r, Precheck):
            _require(refs or r.gap.strip())
        elif isinstance(r, Check):
            _require(_unique(r.parts) and set(r.parts) <= parts.keys())
            if r.status == "pass":
                _require(r.route == "none" and r.parts and refs and not out.uncovered)
            else:
                _require(r.route != "none" and r.repair.strip())
        try:
            _require(_grounded(r, ctx) is None)
        except GroundingError as exc:
            if phase == "preread" and not ctx.practice and exc.rule == "GAP_EVIDENCE":
                raise PrereadError(exc.rule, index) from None
            raise
    if phase == "preread" and not ctx.practice:
        from . import argument_checks

        argument_checks.validate_preread(ctx.model_dump(), records, out.uncovered)


def validate(packet, output):
    """全批校验，失败不发布任何记录。调用方在断点保留未执行状态。"""
    try:
        phase = packet["phase"]
        _require(
            packet
            == prepare(packet["step_id"], packet["snapshot_digest"], phase, packet["context"])
        )
        out = OUTPUT[phase].model_validate(output)
        if packet["context"].get("practice") and phase in ("challenge", "followup"):
            _require(len(out.records) <= 1)
        if packet["context"].get("survey"):
            _require(
                out.directions
                and set(out.directions) == set(AREAS)
                and set(out.directions.values()) <= set(AREA_STATES)
            )
        else:
            _require("directions" not in output)
        for key in ("step_id", "snapshot_digest", "skill_version"):
            _require(getattr(out, key) == packet[key])
        _validate_records(Context.model_validate(packet["context"]), phase, out)
        return out.model_dump(exclude_none=True)
    except PrereadError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ValueError("INVALID_ROLE_RESULT") from None


TASKS = {
    "followup": "只对首轮回应提出的实质新疑点追问。仅针对eligible的P编号及对应ground，给出具体影响，标明major和依据。不得重复原问题或新增事实。没有新疑点返回空records。",
    "rebuttal": "仅对尚无回应的第二轮A编号逐条回应，不重复首轮。明确补强、缩小、承认缺口或暂不能回应，禁止新增事实。",
    "draft": (
        "你是我方律师助手，claimant 为请求方，respondent 为相对方。按代理立场围绕请求和争点逐要件限定结论。"
        "每行一条意见，element 填该行 M 编号，列明替代解释、条件与缺口。"
        "refs 逐条列全该行 facts、support、counter、laws。反证不得略去。"
    ),
    "challenge": (
        "独立模拟相反立场。仅针对已有 P 编号逐一质疑，target 填该 P 编号。"
        "ground 指主要理由，transaction 仅填本问题所引的交易原件 E 编号。不清楚时省略。"
        "按核心请求影响优先列依据或明确缺口，说明风险与影响，实质重复的理由合并。无质疑返回空 records。"
    ),
    "response": (
        "回到我方立场，每个 A 编号回应一次，target 填该 A 编号。结合已核依据补强、缩小主张或承认缺口。"
        "无法回应写明具体原因。不得用新假设冒充已查事实。"
    ),
    "preread": (
        "独立预读事实、原文与规则，列出检查清单、反例、矛盾、待核缺口和适用条件。"
        "严查金额单位、主体、交易对应关系、说话人、否定词和版本。"
    ),
    "review": (
        "根据独立预读与原始材料逐条复核，双方一致不能代替依据。对事实完整性、表述准确性、"
        "证据充分性、反向风险、法律适用、举证责任、论证一致性各写一次。列明双方段落或缺失原因、"
        "覆盖每条 P/A/R 编号和预读缺口，特别检查将不同交易号误作同一笔款项的情况，"
        "依据、影响和修复方向；全部来源已查且有依据才可 pass，此时 route=none。"
    ),
}


def fits(packet, route):
    """预检只计算网关的保守上界，不连接模型。"""
    from . import argument_protocol

    system, wire = argument_protocol.request(packet)
    content = json.dumps(wire, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    size = len(system.encode()) + len(content.encode()) + 512
    return size <= route["input_limit"]


def _gateway(request, timeout):
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(GATE)],
            check=False,
            input=json.dumps(request, ensure_ascii=False, allow_nan=False).encode(),
            env={k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR"}},
            timeout=timeout,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and len(proc.stdout) <= 1_000_000:
            return json.loads(proc.stdout)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass
    raise ValueError("MODEL_UNAVAILABLE")


def local_route():
    if (ROOT / ".local/argument-local.json").is_file():
        try:
            return _gateway({"action": "route"}, 5)
        except ValueError:
            pass
    return None


def practice_route():
    if (ROOT / ".local/practice-local.json").is_file():
        try:
            return _gateway({"action": "route", "purpose": "PRACTICE"}, 5)
        except ValueError:
            pass
    return None


def generate(packet, route, timeout=120):
    from . import argument_protocol

    if not route or type(timeout) is not int or timeout <= 0:
        raise ValueError("MODEL_UNAVAILABLE")
    try:
        system, wire = argument_protocol.request(packet)
    except (ValueError, KeyError, TypeError):
        raise ValueError("INVALID_ROLE_INPUT") from None
    limit = min(timeout, 120)
    # 子进程在发出前再读当前登记并比对完整绑定，避免计划生成后换端口或换模型。
    reply = _gateway(
        {
            "action": "generate",
            "purpose": "PRACTICE" if packet["context"].get("practice") else "ARGUMENT",
            "route": route,
            "packet": {"phase": packet["phase"], "context": wire},
            "timeout": limit,
            "system": system,
        },
        limit,
    )
    content = reply.pop("content", None)
    try:
        if content is None:
            raise argument_protocol.ProtocolError("INCOMPLETE")
        out, fixes = argument_protocol.decode(packet, content)
    except argument_protocol.ProtocolError as exc:
        # 保留可核用量，拒收内容不进入业务结果或日志。
        diagnostic = "GAP_EVIDENCE" if exc.rule == "GAP_EVIDENCE" else exc.code
        return reply | {"output": None, "diagnostic": diagnostic, "index": exc.index}
    return reply | {"output": out, "fixes": fixes}
