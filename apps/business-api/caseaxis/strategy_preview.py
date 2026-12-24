"""逐项保留客户约束、未知项和未决风险。不用费用或综合分抵销缺口。"""

from .operations import fields, string
from .organization import check

CLIENT = ("name", "goal", "limits", "preference", "confirmed")
PATH = (
    "key",
    "name",
    "premise",
    "support",
    "counter",
    "risks",
    "steps",
    "owner",
    "time",
    "cost",
    "estimate",
    "switch",
    "fallback",
    "missing",
    "conflicts",
)


def validate(draft, scope):
    check(isinstance(draft, dict))
    fields(draft, ("clients", "paths"))
    clients, paths = draft["clients"], draft["paths"]
    check(isinstance(clients, list) and 1 <= len(clients) <= 12)
    check(isinstance(paths, list) and 1 <= len(paths) <= 6)
    names = set()
    for c in clients:
        check(isinstance(c, dict))
        fields(c, CLIENT)
        for k in ("name", "goal", "limits", "preference"):
            if k != "preference" or c[k] != "":
                check(string(c[k], 500) == c[k])
        check(c["name"] not in names and type(c["confirmed"]) is bool)
        names.add(c["name"])
    aliases = {s["alias"] for s in scope["sources"]}
    result = {}
    titles = set()
    for p in paths:
        check(isinstance(p, dict))
        fields(p, PATH)
        for k in PATH:
            if k in ("support", "counter", "conflicts"):
                check(isinstance(p[k], list) and len(p[k]) <= 100)
                choices = names if k == "conflicts" else aliases
                check(all(isinstance(x, str) and x in choices for x in p[k]))
                check(len(set(p[k])) == len(p[k]))
            elif k not in ("time", "cost", "estimate", "missing") or p[k] != "":
                check(string(p[k], 80 if k in ("key", "name") else 1000) == p[k])
        check(p["key"] not in result and p["name"] not in titles)
        check(not set(p["support"]).intersection(p["counter"]))
        titles.add(p["name"])
        blocked = []
        if not all(c["confirmed"] for c in clients):
            blocked.append("委托目标尚未全部确认")
        if p["conflicts"]:
            blocked.append("约束未满足 · " + "、".join(p["conflicts"]))
        if not p["support"]:
            blocked.append("缺少支持依据")
        if p["missing"]:
            blocked.append("关键材料待补 · " + p["missing"])
        result[p["key"]] = {
            "blocked": blocked,
            "time": p["time"] if p["estimate"] and p["time"] else "未知",
            "cost": p["cost"] if p["estimate"] and p["cost"] else "未知",
            "counter_missing": not p["counter"],
        }
    return result
