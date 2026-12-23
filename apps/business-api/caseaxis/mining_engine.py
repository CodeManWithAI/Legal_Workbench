"""六路证据核查。调用者固定获权快照；各路独立提取原文，不接收其他初查结果。"""

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import chain, combinations

from . import semantic_input
from .agent_graph import INITIAL as SKILLS
from .agent_registry import LABELS
from .retrieval_rank import fields, normalize, terms

__all__ = ["LABELS", "SKILLS", "analyze", "model_available", "suggest", "validate_result"]
MAX_SOURCES = 100
MAX_QUOTE = 8000
MAX_QUESTION = 500
MAX_FINDINGS = 12
EXCERPT = 360
RULES = "rules"
LOAN = re.compile("借条|借据|借款(?!人)|借到|出借(?!人)|借贷|本金|欠条|欠款|借入")
TRANSFER = re.compile("转账|转入|转出|汇款|回单|打款|入账|到账|收款|支付|收据|收到|已付")
DENIAL = re.compile(
    "尚未|从未|没有|并非|否认|反对|不曾|未曾|不属实|不是|未[付收签到账交还]|不[认可欠还付]"
)
UNCERTAIN = re.compile("如果|将于|计划|拟于|承诺|愿意|约定|应当|下周|明天|待付|会还|听说|据说|转述")
SUPPORT = re.compile(
    "确认|承认|签收|签订|签字|盖章|已经|已交|已还|验收|归还|偿还|还清|尚欠|同意|承诺|属实"
)
ADVERSE = re.compile(
    "异议|争议|退款|退回|冲正|撤销|作废|投资|赠与|股权|货款|保证金|抵扣|代偿|结清|还清"
)
THIRD = re.compile("代收|代付|代转|第三[方人]|指定账户|他人账户|另一个账户|另付|另行支付")
LEAD = re.compile(
    "现金|分笔|另有|补签|倒签|删[除掉]|涂改|撤回|案外人|未备注|抵销|抵扣|冲正|补充协议"
)
TX = re.compile(
    r"(?:交易编号|交易号|流水号|转账号|回单编号)[：:\s]*([A-Za-z0-9_-]{3,48})(?![A-Za-z0-9_-])"
)
PERSON = re.compile(
    r"(付款人|收款人|借款人|用人单位)[：:\s]*([\u3400-\u9fff·]{1,30})(?=[，,。；、\s]|$)"
)
AMOUNT = re.compile(r"\d[\d.,，]{0,30}\s*(?:万|亿|元|块)")
RECEIPT = re.compile("收据|回单|转账|汇款|到账|入账|收款凭证|转入|转出|打款")
TASKS = {
    "C06": "核对第三方代收、代付线索与其他材料中的交易或入账凭证",
    "C10": "查找金额差额对应的独立付款、补付或收款凭证",
}
# 仅提供核查方向。数字由原文重算，模型只返回片段序号。
MESSAGES = {
    "support": "有确认、承诺或履行相关表述，请结合主张核对陈述人、条件及实际履行。",
    "deny_support": "原文有否认或未履行表述，可核对其是否支持待证事项中的否定主张。",
    "deny": "存在否认或未履行表述，请对照主张和相反记载。",
    "alternative": "有其他用途、异议或款项变动的表述，请核对其对主张的影响。",
    "limited": "原文有条件、转述或未来安排，请区分意思表示与已履行事实。",
    "opposite": "有确认或履行表述，可能影响待证事项中的否定主张。",
    "dates": "同一交易编号出现不同日期，请区分交易日期、到账日期与记载日期。",
    "person": "同一交易编号下的主体记载有差异，请核对账户信息和主体身份。",
    "statement": "同一交易编号下履行表述方向不同，请核对各方陈述及记录时点。",
    "tx": "不同材料出现相同交易编号，请核对是否同笔，避免重复计入。",
    "graph": "图谱提示跨材料的候选关联，请核对主体、金额和交易背景，暂不视为印证。",
    "semantic": "本机模型发现语义相近的原文，请核对是否同一事项，不能据此确定事实。",
    "duplicate": "跨件原文相同，请核对来源，重复文本不能直接视作独立印证。",
    "no_receipt": "所查范围内有借贷记载，未检出明确的付款凭证线索，建议补核流水或收据。",
    "gap": "借贷记载与所查付款金额未能逐笔对应，请核对其他支付渠道、分笔及费用扣除。",
    "no_agreement": "有资金往来记载，所查范围内未检出明确借贷约定，请核对款项性质。",
    "third": "出现其他支付渠道或代收付表述，建议核对委托、收款人和后续去向。",
    "lead": "有需核查的交易方式或记录变动线索，请调取原始记录与相关凭证。",
    "follow_third": "另有付款或到账相关记载，请核对账户和代收付指示是否对应。",
    "follow_gap": "另有金额等于差额的凭证线索，请核对时间、主体和流水号，不能直接累计。",
}

# 正文中的要素触发补证方向，不根据单个关键词认定案件类型。
CHECKS = (
    ("合同|协议|订单", "签收|验收|交货|交付|对账|履行", "合同履行、交付或验收记录"),
    ("入职|劳动关系|劳动合同|考勤", "工资|发薪|薪资|工资条", "工资和发薪主体记录"),
    ("受伤|事故|侵权|损害", "病历|诊断|发票|医疗费|鉴定|损失", "损害、因果关系和费用凭证"),
    ("夫妻|婚姻|离婚|婚后", "登记|权属|购置|出资|抚养费", "财产权属、出资或抚养记录"),
)
for _, _, subject in CHECKS:
    MESSAGES[subject] = f"所查范围内未检出明确的{subject}，请核对是否需要补证。"


def model_available():
    """只做本机文件预检。模型版本、权重及运行能力由离线网关实际校验。"""
    manifest = semantic_input.GATEWAY / "gateway/bge-m3.sha256"
    root = semantic_input.ROOT / ".local/models/bge-m3"
    try:
        names = [
            line.split()[1]
            for line in manifest.read_text().splitlines()
            if line and not line.startswith("#")
        ]
        return bool(
            names and semantic_input.EXE.is_file() and all((root / n).is_file() for n in names)
        )
    except (IndexError, OSError, UnicodeError):
        return False


def _amount(quote):
    # 多笔、多币种、带符号、无数值边界时不作差。保留逐字引用，不拼接金额。
    raw = normalize(quote)
    if re.search(
        r"负|[+-]\s*\d|美元|欧元|港元|日元|英镑|万[人吨件份]|亿[人吨件份]|\d{19}",
        TX.sub("", re.sub(r"\d{4}-\d\d?-\d\d?", "", raw)),
    ):
        return None
    chunks = AMOUNT.findall(raw)
    if len(chunks) != 1 or not re.fullmatch(
        r"(?:\d{1,18}|\d{1,3}(?:,\d{3}){1,5})(?:\.\d{1,6})?\s*[亿万元块]", chunks[0]
    ):
        return None
    values = fields(raw)[0]
    if len(values) == 1:
        n = next(iter(values))
        if Decimal(0) < n < Decimal("1e18") and n == n.quantize(Decimal(".01")):
            return n
    return None


def _difference(refs):
    a, b = (_amount(r["quote"]) for r in refs)
    if a and b and a != b:
        return abs(a - b)
    return None


def _message(code, refs):
    if code == "difference":
        value = _difference(refs)
        if not value:
            raise ValueError("金额差额无法核对")
        return (
            f"两处记载相差 {value:,.2f} 元。请核对是否同笔、是否分付或扣费，差额本身不能认定矛盾。"
        )
    return MESSAGES[code]


@dataclass(frozen=True)
class Unit:
    id: str
    item: str
    text: str

    def ref(self, pattern=None):
        match = pattern.search(self.text) if pattern else None
        start = max(0, match.start() - 100) if match else 0
        end = min(len(self.text), start + EXCERPT)
        return {"id": self.id, "quote": self.text[max(0, end - EXCERPT) : end]}

    def payment(self):
        return RECEIPT.search(self.text) and not (
            DENIAL.search(self.text) or UNCERTAIN.search(self.text)
        )


def _finding(code, *refs):
    return {"text": _message(code, refs), "refs": list(refs), "hypothesis": True}


def _direction(skill, units, question):
    reverse = DENIAL.search(question)
    favorable = skill == "C03"
    for u in units:
        denied = DENIAL.search(u.text)
        if favorable == bool(reverse):
            if denied:
                yield _finding("deny_support" if favorable else "deny", u.ref(DENIAL))
        elif not denied:
            for pattern in (SUPPORT, LOAN, TRANSFER):
                if pattern.search(u.text):
                    yield _finding("support" if favorable else "opposite", u.ref(pattern))
                    break
        if not favorable:
            if ADVERSE.search(u.text):
                yield _finding("alternative", u.ref(ADVERSE))
            if UNCERTAIN.search(u.text):
                yield _finding("limited", u.ref(UNCERTAIN))


def _comparisons(units):
    records = []
    for u in units:
        tx = set(TX.findall(u.text))
        records.append((u, tx, _amount(u.text), LOAN.search(u.text), u.payment()))
    for (a, ta, x, loan_a, paid_a), (b, tb, y, loan_b, paid_b) in combinations(records, 2):
        if a.item == b.item or (ta and tb and not ta & tb):
            continue
        same = bool(ta & tb)
        if (same or (loan_a and paid_b) or (loan_b and paid_a)) and x and y and x != y:
            pair = [a.ref(AMOUNT), b.ref(AMOUNT)]
            if _difference(pair) == abs(x - y):
                yield _finding("difference", *pair)
        if not same:
            continue
        left, right = a.ref(TX), b.ref(TX)
        days = [fields(r["quote"])[1] for r in (left, right)]
        if all(days) and days[0].isdisjoint(days[1]):
            yield _finding("dates", left, right)
        people = [dict(PERSON.findall(r["quote"])) for r in (left, right)]
        if any(people[0][k] != people[1][k] for k in people[0].keys() & people[1].keys()):
            yield _finding("person", left, right)
        if all(TRANSFER.search(r["quote"]) for r in (left, right)) and (
            bool(DENIAL.search(left["quote"])) != bool(DENIAL.search(right["quote"]))
        ):
            yield _finding("statement", left, right)


def _gaps(units, question):
    payments = [u for u in units if u.payment()]
    loans = [u for u in units if LOAN.search(u.text)]
    if loans and not payments:
        yield _finding("no_receipt", loans[0].ref(LOAN))
    elif not loans and payments and LOAN.search(question):
        yield _finding("no_agreement", payments[0].ref(RECEIPT))
    elif loans and payments:
        amounts = {u.id: _amount(u.text) for u in units}
        for left in loans:
            amount = amounts[left.id]
            alternatives = [p for p in payments if p.item != left.item]
            if not amount or any(amounts[p.id] == amount for p in alternatives):
                continue
            for right in alternatives:
                if amounts[right.id]:
                    yield _finding("gap", left.ref(AMOUNT), right.ref(AMOUNT))
                    break
    for topic, proof, subject in CHECKS:
        hit = next((u for u in units if re.search(topic, u.text)), None)
        if hit and not any(re.search(proof, u.text) for u in units):
            yield _finding(subject, hit.ref(re.compile(topic)))


def _links(units, graph):
    by_id = {u.id: u for u in units}
    for edge in (graph or {}).get("edges", []):
        ids = edge.get("sources", [])
        if edge.get("state") != "candidate" or len(ids) != 2 or not by_id.keys() >= set(ids):
            continue
        a, b = map(by_id.get, ids)
        if a.item != b.item:
            yield _finding("graph", a.ref(), b.ref())
    transactions = {u.id: set(TX.findall(u.text)) for u in units}
    for a, b in combinations(units, 2):
        if a.item == b.item:
            continue
        if a.text.strip() == b.text.strip():
            yield _finding("duplicate", a.ref(), b.ref())
        elif transactions[a.id] & transactions[b.id]:
            yield _finding("tx", a.ref(TX), b.ref(TX))


def _semantic(units):
    # 网关每次最多 128 个千字片段。只对整段入模的原文声明模型覆盖。
    chunks = []
    missed = []
    for u in units:
        parts = [u.text[start : start + 1000] for start in range(0, len(u.text), 1000)]
        if len(chunks) + len(parts) > 128:
            missed.append(u.id)
        else:
            chunks.extend((u, part) for part in parts if part.strip())
    if len({u.item for u, _ in chunks}) < 2:
        return [], RULES, "缺少可对照的跨件片段，未运行模型。", missed
    links, version = semantic_input.related([part for _, part in chunks])
    if not version:
        return [], RULES, "本机模型未就绪或执行失败，仅保留规则关联。", []
    found = []
    for i, j in links.items():
        a, x = chunks[i]
        b, y = chunks[j]
        if a.item != b.item and x.strip() != y.strip():
            found.append(
                _finding(
                    "semantic",
                    {"id": a.id, "quote": x.strip()[:EXCERPT]},
                    {"id": b.id, "quote": y.strip()[:EXCERPT]},
                )
            )
    return found, version, "超出模型输入上限，部分片段仅查规则。" if missed else "", missed


def _leads(units):
    for u in units:
        if THIRD.search(u.text):
            yield _finding("third", u.ref(THIRD))
        if LEAD.search(u.text):
            yield _finding("lead", u.ref(LEAD))


def _same_refs(a, b):
    return {r["id"] for r in a} == {r["id"] for r in b}


def suggest(results):
    """只汇总经调用方二次校验的初查；专项结果不得再次进入此入口。"""
    rows = {r["skill"]: r["findings"] for r in results if r["status"] in ("FOUND", "PARTIAL")}
    targets = []
    for f in rows.get("C11", []):
        if f["text"] == MESSAGES["third"] and any(
            any(
                r["id"] != f["refs"][0]["id"]
                and r["quote"].strip() != f["refs"][0]["quote"].strip()
                for r in other["refs"]
            )
            for k in ("C03", "C04", "C06", "C10")
            for other in rows.get(k, [])
        ):
            targets.append({"skill": "C06", "question": TASKS["C06"], "refs": f["refs"]})
            break
    for f in rows.get("C05", []):
        if f["text"].startswith("两处记载相差") and any(
            g["text"] == MESSAGES["gap"] and _same_refs(f["refs"], g["refs"])
            for g in rows.get("C10", [])
        ):
            targets.append({"skill": "C10", "question": TASKS["C10"], "refs": f["refs"]})
            break
    return targets


def _bound(refs, scope):
    return (
        isinstance(refs, list)
        and 1 <= len(refs) <= 3
        and all(
            isinstance(r, dict)
            and set(r) == {"id", "quote"}
            and isinstance(r["id"], str)
            and r["id"] in scope
            and isinstance(r["quote"], str)
            and r["quote"].strip()
            and len(r["quote"]) <= EXCERPT
            and r["quote"] in scope[r["id"]].text
            for r in refs
        )
        and len({scope[r["id"]].item for r in refs}) == len(refs)
    )


def _follow(skill, units, task):
    scope = {u.id: u for u in units}
    if (
        skill not in TASKS
        or task.get("skill") != skill
        or task.get("question") != TASKS[skill]
        or not _bound(task.get("refs"), scope)
    ):
        raise ValueError("专项问题或依据与输入不符")
    refs = task["refs"]
    if skill == "C10":
        if (
            len(refs) != 2
            or not (diff := _difference(refs))
            or any(_amount(scope[r["id"]].text) != _amount(r["quote"]) for r in refs)
        ):
            raise ValueError("差额缺少可核对的金额")
    elif len(refs) != 1 or not THIRD.search(refs[0]["quote"]):
        raise ValueError("缺少代收付原文")
    origins = {scope[r["id"]].item for r in refs}
    for u in units:
        if u.item not in origins and u.payment():
            if skill == "C06":
                yield _finding("follow_third", *refs, u.ref(RECEIPT))
            elif _amount(u.text) == diff:
                yield _finding("follow_gap", *refs, u.ref(AMOUNT))


def _scope(sources):
    selected, omitted = {}, []
    seen = set()
    for src in sources:
        key = src["id"]
        if not isinstance(key, str) or not key or key in seen or src.get("history"):
            raise ValueError("片段版本无效")
        seen.add(key)
        quote = src["quote"]
        if len(selected) == MAX_SOURCES or not quote.strip() or len(quote) > MAX_QUOTE:
            omitted.append(key)
            continue
        selected[key] = Unit(key, src.get("item_id") or key, quote)
    return selected, omitted


def analyze(skill, sources, *, question="", graph=None, mode="rules", followup=None):
    if skill not in SKILLS or mode not in ("rules", "bge") or len(question) > MAX_QUESTION:
        raise ValueError("技能、模式或问题无效")
    if followup is not None and (skill not in TASKS or not isinstance(followup, dict)):
        raise ValueError("仅允许已登记的专项")
    scope, omitted = _scope(sources)
    result = {
        "skill": skill,
        "engine": RULES,
        "status": "UNCOVERED",
        "findings": [],
        "reason": "",
        "covered": list(scope),
        "uncovered": omitted,
    }
    units = list(scope.values())
    if not units or (skill in ("C05", "C06") and len({u.item for u in units}) < 2):
        result.update(
            reason="没有可查原文。" if not units else "需至少两件不同材料才能跨件核对。",
            covered=[],
            uncovered=list(scope) + omitted,
        )
        return result
    if question:
        keys = set(terms(question))
        units.sort(key=lambda u: -len(keys.intersection(terms(u.text))))
    limitations = ["超出片段限制或原文为空，已列为未覆盖。"] if omitted else []
    if followup is not None:
        findings = _follow(skill, units, followup)
    elif skill in ("C03", "C04"):
        findings = _direction(skill, units, question)
    elif skill == "C05":
        findings = _comparisons(units)
    elif skill == "C06":
        model = []
        if mode == "bge":
            model, result["engine"], warning, missed = _semantic(units)
            if warning:
                limitations.append(warning)
            if missed:
                result["uncovered"] += missed
                result["covered"] = [key for key in scope if key not in missed]
        findings = chain(model, _links(units, graph))
    elif skill == "C10":
        findings = _gaps(units, question)
    else:
        findings = _leads(units)
    seen = set()
    for f in findings:
        key = (f["text"], frozenset(r["id"] for r in f["refs"]))
        if key in seen:
            continue
        if len(seen) == MAX_FINDINGS:
            limitations.append("达到单路发现上限，存在未展示的候选。")
            break
        seen.add(key)
        result["findings"].append(f)
    result["status"] = "PARTIAL" if limitations else "FOUND" if seen else "NO_HIT"
    result["reason"] = "".join(limitations) or ("" if seen else "在本次输入范围内未检出匹配线索。")
    return result


ALLOWED = {
    "C03": ("support", "deny_support"),
    "C04": ("deny", "alternative", "limited", "opposite"),
    "C05": ("difference", "dates", "person", "statement"),
    "C06": ("tx", "duplicate", "graph", "semantic", "follow_third"),
    "C10": ("no_receipt", "no_agreement", "gap", "follow_gap", *(title for _, _, title in CHECKS)),
    "C11": ("third", "lead"),
}


def _valid_finding(f, skill, scope, engine):
    if not isinstance(f, dict) or set(f) != {"text", "refs", "hypothesis"}:
        return False
    refs = f["refs"]
    if f["hypothesis"] is not True or not _bound(refs, scope):
        return False
    for code in ALLOWED[skill]:
        count = 3 if code == "follow_gap" else 2 if skill in ("C05", "C06") or code == "gap" else 1
        if len(refs) != count:
            continue
        if code in ("difference", "follow_gap", "gap") and (
            not _difference(refs[:2])
            or not all(_amount(ref["quote"]) == _amount(scope[ref["id"]].text) for ref in refs)
        ):
            continue
        if _message(code, refs) != f["text"]:
            continue
        if code == "semantic":
            return engine.startswith("bge-m3/")
        if code in ("deny", "deny_support"):
            return bool(DENIAL.search(refs[0]["quote"]))
        if code in ("support", "opposite"):
            quote = refs[0]["quote"]
            return not DENIAL.search(scope[refs[0]["id"]].text) and any(
                regex.search(quote) for regex in (SUPPORT, LOAN, TRANSFER)
            )
        if code in ("third", "follow_third"):
            return bool(THIRD.search(refs[0]["quote"]))
        if code == "duplicate":
            return len({scope[r["id"]].text.strip() for r in refs}) == 1
        if code == "follow_gap":
            delta = _difference(refs[:2])
            return bool(delta and delta == _amount(refs[2]["quote"]))
        return True
    return False


def validate_result(result, sources, *, skill=None):
    """提交前独立核验覆盖清单、技能、输出结构、金额及逐字引文。权限和版本由业务层重验。"""
    try:
        scope, omitted = _scope(sources)
        branch = result["skill"]
        engine = result["engine"]
        covered, uncovered = result["covered"], result["uncovered"]
        status, findings = result["status"], result["findings"]
        if (
            set(result)
            != {"skill", "engine", "status", "findings", "reason", "covered", "uncovered"}
            or branch not in SKILLS
            or (skill is not None and branch != skill)
            or not isinstance(engine, str)
            or (engine != RULES and not (branch == "C06" and engine.startswith("bge-m3/")))
            or not isinstance(covered, list)
            or not isinstance(uncovered, list)
            or not isinstance(findings, list)
            or len(findings) > MAX_FINDINGS
            or set(covered + uncovered) != set(scope) | set(omitted)
            or len(covered + uncovered) != len(scope) + len(omitted)
            or not set(covered) <= scope.keys()
            or not isinstance(result["reason"], str)
        ):
            return False
        if status == "UNCOVERED":
            return not covered and not findings and bool(result["reason"])
        if not covered:
            return False
        if status == "PARTIAL":
            if not result["reason"]:
                return False
        elif uncovered or status != ("FOUND" if findings else "NO_HIT"):
            return False
        return all(_valid_finding(f, branch, scope, engine) for f in findings)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
