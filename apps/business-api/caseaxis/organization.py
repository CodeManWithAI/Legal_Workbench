"""小规模案件的整理事务。以当前成员及所有收件的交集确定可见范围。"""

from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from sqlalchemy.exc import IntegrityError

from . import auth
from .access import as_id
from .intake_access import Intake, Transfer, denied
from .operations import conflict
from .protocol import Problem
from .team import LAWYER_ACTIONS

TABLES = {
    "unit": "content_unit_version",
    "material": "material_version",
    "review": "review_revision",
    "entry": "evidence_version",
    "proposition": "proposition",
    "use": "evidence_use",
    "fact": "fact_version",
    "assessment": "fact_assessment",
    "origin": "origin_group_version",
    "issue": "manual_issue",
}
WORK = ("edit_split", *LAWYER_ACTIONS)


def check(condition):
    if not condition:
        raise Problem(422, "BAD_REFERENCE")


def ids(values):
    check(isinstance(values, list) and 0 < len(values) <= 100)
    result = [str(as_id(v, 422)) for v in values]
    check(len(result) == len(set(result)))
    return result


def enum(value, choices):
    check(value in choices)
    return value


def impact(op, seeds, cause, reason):
    """仅沿已保存的依赖关系传播。历史快照不可变。"""
    seen = set()
    frontier = {as_id(v) for v in seeds}
    while frontier:
        seen.update(frontier)
        for target in frontier:
            op.query(
                """INSERT INTO org_impact(firm_id,case_id,target_id,cause_id,reason)
              VALUES(:firm,:cid,:t,:cause,:reason) ON CONFLICT DO NOTHING""",
                t=target,
                cause=cause,
                reason=reason,
            )
        dependents = set()
        for table in TABLES.values():
            dependents.update(
                op.query(
                    f"""SELECT id FROM {table} WHERE firm_id=:firm AND case_id=:cid
              AND deps && CAST(:keys AS uuid[])""",
                    keys=list(frontier),
                ).scalars()
            )
        frontier = dependents - seen
    if seen:
        op.meta["affected"] = len(seen)


def stop_item(op, reason):
    affected = []
    for table in TABLES.values():
        affected.extend(
            op.query(f"""SELECT id FROM {table} WHERE firm_id=:firm AND case_id=:cid
           AND :target=ANY(items)""").scalars()
        )
    impact(op, affected, op.event, reason)


class Workspace(Intake):
    def match(self, revision):
        super().match(revision)
        self.meta["input_revision"] = revision

    def load(self):
        if "read_original" not in self.actions:
            denied()
        self.docs = {}
        self.raw = {}
        self.rights = {}
        for (
            item
        ) in self.query("""SELECT i.id,i.submission_id,i.receipt_no,i.original_name,i.sensitivity,
             i.sha256,i.file_version_id,i.source_check,i.provider_name,i.provider_org,i.source_type,
             i.received_at,i.revision,i.category,i.notes,b.task_id,b.submission_no,i.size_bytes,
             v.detected_type,a.object_key,a.object_version
             FROM intake_item i JOIN intake_submission b ON i.submission_id=b.id
             JOIN file_version v ON v.id=i.file_version_id AND v.sha256=i.sha256 AND v.size_bytes=i.size_bytes
             JOIN object_asset a ON a.file_version_id=v.id AND a.scan_state='ACCEPTED'
             WHERE i.case_id=:cid AND i.firm_id=:firm AND i.state='ACCEPTED' AND i.blocked_at IS NULL
             AND b.state='submitted' ORDER BY i.received_at DESC,i.id""").mappings():
            actions = [
                x
                for x in self.actions
                if self.permits(x, item.sensitivity, item.task_id, item.id)
                and (x not in LAWYER_ACTIONS or self.manager or self.case.case_role == "counsel")
            ]
            if "read_original" not in actions:
                continue
            key = str(item.id)
            self.raw[key] = item
            self.rights[key] = actions
            self.docs[key] = jsonable_encoder(
                {
                    k: v
                    for k, v in item.items()
                    if k not in ("object_key", "object_version", "task_id")
                }
            )
            self.docs[key]["actions"] = actions
        self.rows = {}
        impacts = {
            str(r.target_id): r.reason
            for r in self.query("""
            SELECT target_id,reason FROM org_impact WHERE firm_id=:firm AND case_id=:cid ORDER BY created_at""")
        }
        for kind, table in TABLES.items():
            seen = set()
            for r in self.query(f"""SELECT v.*,coalesce(a.display_name,'自动解析') AS display_name FROM {table} v LEFT JOIN case_member m ON m.id=v.author_id
                    LEFT JOIN firm_member f ON f.id=m.membership_id LEFT JOIN account a ON a.id=f.account_id
                    WHERE v.firm_id=:firm AND v.case_id=:cid ORDER BY v.created_at DESC,v.revision DESC""").mappings():
                current = r.chain_id not in seen
                seen.add(r.chain_id)
                items = [str(i) for i in r["items"]]
                if not all(i in self.docs for i in items):
                    continue
                if (
                    kind in ("unit", "review", "material")
                    or (
                        kind in ("use", "origin", "fact", "issue")
                        and r.state in ("候选", "待核实", "来源待核", "待核查")
                    )
                ) and not all(set(WORK).intersection(self.rights[i]) for i in items):
                    continue
                key = str(r.id)
                self.rows[key] = dict(
                    r.payload,
                    id=key,
                    chain=str(r.chain_id),
                    previous=str(r.previous_id) if r.previous_id else None,
                    kind=kind,
                    items=items,
                    deps=[str(v) for v in r.deps],
                    state=r.state,
                    revision=r.revision,
                    author=r.display_name,
                    at=r.created_at.isoformat(),
                    current=current,
                    impact=impacts.get(key, "")
                    or (
                        "来源待核"
                        if any(self.docs[i]["source_check"] != "CHECKED" for i in items)
                        else ""
                    ),
                )
                row = self.rows[key]
                if kind == "unit" and row.get("checks"):
                    from .parse_quality import restrict_attachments

                    row["checks"] = restrict_attachments(row["checks"], self.docs)
                if kind == "fact":
                    row["active"] = r.active
                    row["validity"] = (
                        "已被替代"
                        if not current or row["impact"] == "新事实版本已替代"
                        else "需复核"
                        if row["impact"] or not r.active
                        else "当前"
                    )
                    row["premise"] = row["validity"] == "当前" and r.state == "律师确认"
                elif kind == "issue" and current and row["impact"]:
                    row["prior_state"] = row["state"]
                    row["state"] = "重新核查"
        # 一个命题若有当前成员不能阅读的必要正反依据，整组不显示，避免呈现偏向一方的残缺账本。
        restricted = {
            str(v.prop_id)
            for v in self.query(
                """SELECT u.prop_id FROM evidence_use u
          WHERE u.case_id=:cid AND u.firm_id=:firm AND NOT (u.items <@ CAST(:visible AS uuid[]))
          AND NOT EXISTS(SELECT 1 FROM evidence_use n WHERE n.chain_id=u.chain_id AND n.revision>u.revision)""",
                visible=[as_id(i) for i in self.docs],
            )
        }
        self.rows = {
            k: r
            for k, r in self.rows.items()
            if k not in restricted and r.get("prop") not in restricted
            and not restricted.intersection(r.get("case_props", []))
            and (not r.get("case_pair") or all("resolve_conflict" in self.rights[i] for i in r["items"]))
        }
        self.used = set()

    def allowed(self, items, act=None, ready=True):
        check(items)
        for i in items:
            if i not in self.docs:
                raise Problem(404)
            if act and act not in self.rights[i]:
                denied()
            if ready and self.docs[i]["source_check"] != "CHECKED":
                conflict()
            self.used.add(i)

    def find(self, key, kind, *, fresh=False):
        row = self.rows.get(str(as_id(key)))
        if not row or row["kind"] != kind:
            raise Problem(404)
        if fresh and (not row["current"] or row["impact"]):
            raise Problem(412)
        return row

    def insert(self, table, **fields):
        cols = ",".join(fields)
        values = ",".join(":" + k for k in fields)
        return self.query(
            f"""INSERT INTO {table}(firm_id,case_id,{cols})
            VALUES(:firm,:cid,{values}) RETURNING id""",
            **fields,
        ).scalar_one()

    def save(self, kind, state, payload, items, deps=(), prior=None, chain=None, **extra):
        affected = sorted(set(items))
        check(affected and set(affected) <= self.used)
        if "kind_label" in extra:
            extra["kind"] = extra.pop("kind_label")
        key = self.insert(
            TABLES[kind],
            chain_id=prior["chain"] if prior else chain or uuid4(),
            revision=prior["revision"] + 1 if prior else 1,
            previous_id=prior["id"] if prior else None,
            author_id=self.viewer,
            items=[as_id(i) for i in affected],
            deps=[as_id(v) for v in dict.fromkeys(deps)],
            state=state,
            payload=Jsonb(payload),
            **extra,
        )
        return {"id": str(key), "revision": prior["revision"] + 1 if prior else 1}

    def perform_org(self, action, handler, target):
        self.prepare()
        self.load()
        self.kind = "organization"
        if target:
            self.target = as_id(target)
            self.path += "/" + str(self.target)
        key = str(self.target) if target else None
        if action and action not in self.actions:
            denied()
        if (
            self.action in (
                "org_confirm_draft", "org_generate_facts", "org_manual_fact",
                "org_confirm_facts", "org_build_index",
            )
            and not self.manager
        ):
            denied()
        if self.action.startswith("org_mining_"):
            from .mining import authorize

            authorize(self)
        reasoning_action = self.action.startswith("org_reasoning_")
        if reasoning_action:
            from .reasoning import authorize

            authorize(self)
        argument_action = self.action.startswith("org_argument_")
        if argument_action:
            from . import argument_scope

            argument_scope.authorize(self)
            if self.action == "org_argument_practice":
                from . import argument_practice

                if not argument_practice.allowed(self):
                    raise Problem(404)
            for name in ("part_id","issue_id"):
                if name in self.ctx.request.path_params:
                    self.path += "/" + str(as_id(self.ctx.request.path_params[name]))
        strategy_action = self.action.startswith("org_strategy_")
        if strategy_action:
            from . import strategy_scope

            strategy_scope.authorize(self)
        old = self.replay() if self.writing else None
        if old:
            # 要件可先记缺口，暂无材料时仍应能重试。已在重放前复核主办身份。
            if old["items"] or not (reasoning_action or argument_action or strategy_action):
                self.allowed(old["items"], action)
            if self.action == "org_argument_plan":
                return argument_scope.replay_plan(self, old["result"])
            return old["result"]
        with self.db.begin_nested():
            result = handler(self, key, self.body)
            if isinstance(result, Transfer):
                return result
            if action and not (self.action == "org_conflict_status" and not self.used):
                self.allowed(self.used.copy(), action)
            if self.writing:
                self.meta.update(
                    output=result.get("id"),
                    revision=result.get("revision"),
                    grants=[
                        str(self.grants[a].id)
                        for a in ("read_original", action)
                        if a in self.grants
                    ],
                )
                # 预检回包有原文。只审计编号，重试须从获权的计划重建。
                receipt = {"plan_id": result["plan_id"]} if self.action == "org_argument_plan" else result
                self.record({"items": sorted(self.used), "result": receipt})
                auth.touch(self.ctx)
            elif self.action not in ("org_browse", "org_conflict_status") and not (
                self.action == "org_check_case_conflicts" and self.meta.get("reused")
            ):
                self.record({})
            return result


def serve(ctx, action, handler, target, body, status):
    op = Workspace(ctx, "org_" + handler.__name__, body)
    try:
        if handler.__name__ in ("propose", "use", "candidate"):
            action = "verify_fact" if body.get("lawyer") is True else "edit_split"
        if handler.__name__ in ("origin", "issue") and body.get("lawyer") is True:
            action = "confirm_origin" if handler.__name__ == "origin" else "resolve_conflict"
        if handler.__name__ == "review":
            action = "edit_split" if body.get("decision") == "建议" else "verify_material"
        result = op.perform_org(action, handler, target)
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) not in ("23505", "23503", "23514"):
            raise
        exc = Problem(409, "STATE_CONFLICT")
        op.record(error=exc)
        raise exc from None
    except Problem as exc:
        if hasattr(ctx, "identity"):
            op.record(error=exc)
        raise
    ctx.success_status = status
    return result
