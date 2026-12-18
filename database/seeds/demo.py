"""本机演示账号初始化。只新增缺少的密码，不覆盖已有凭据。"""

import argparse
import getpass
import sys

from caseaxis.credentials import hasher
from caseaxis.runtime import database
from sqlalchemy import text

PEOPLE = {
    "lead": ("林知远", "主办律师", True),
    "counsel": ("林书瑶", "协办律师", False),
    "assistant": ("周晴", "律师助理", False),
    "admin": ("顾宁", "律所管理员", False),
    "ops": ("方远", "系统运维", False),
    "successor": ("宋川", "接任律师", True),
    "observer": ("陈溪", "律师", False),
}


def seed(admin):
    with admin.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(3801)"))
        firm = db.scalar(
            text("""INSERT INTO firm(name) VALUES ('云衡律师事务所（模拟）')
            ON CONFLICT (name) DO UPDATE SET name=excluded.name RETURNING id""")
        )
        for key, (name, role, can_lead) in PEOPLE.items():
            uid = db.scalar(
                text("""INSERT INTO account(login_key,display_name) VALUES (:key,:name)
                ON CONFLICT (login_key) DO UPDATE SET login_key=excluded.login_key RETURNING id"""),
                {"key": key, "name": name},
            )
            member = db.scalar(
                text("""INSERT INTO firm_member(firm_id,account_id,role,can_lead)
                VALUES (:firm,:uid,:role,:eligible) ON CONFLICT (firm_id,account_id)
                DO UPDATE SET account_id=excluded.account_id RETURNING id"""),
                {"firm": firm, "uid": uid, "role": role, "eligible": can_lead},
            )
            if key == "lead":
                owner = member
        case = db.scalar(
            text("""INSERT INTO case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
            VALUES (:firm,'YH-2026-001','青禾公司与远山公司借贷纠纷（模拟）','民事诉讼','一审','办理中',:lead)
            ON CONFLICT (firm_id,case_no) DO NOTHING RETURNING id"""),
            {"firm": firm, "lead": owner},
        )
        if case:
            # 升级样本也会使用此种子初始化 v3。
            legacy = db.scalar(text("SELECT version_num FROM alembic_version")) == "v3_password"
            sql = (
                "INSERT INTO case_member(firm_id,case_id,membership_id,is_lead) VALUES (:f,:c,:m,true)"
                if legacy
                else "INSERT INTO case_member(firm_id,case_id,membership_id,is_lead,case_role) VALUES (:f,:c,:m,true,'lead')"
            )
            db.execute(text(sql), {"f": firm, "c": case, "m": owner})


def enroll(admin, key, prompt):
    if key not in PEOPLE:
        raise ValueError("账号不在演示范围内。")
    with admin.connect() as db:
        row = db.execute(
            text("""SELECT a.id, c.account_id FROM account a LEFT JOIN credential c
            ON c.account_id=a.id WHERE a.login_key=:key AND a.active"""),
            {"key": key},
        ).one_or_none()
    if row is None:
        raise ValueError("请先初始化并确认账号处于启用状态。")
    if row.account_id is not None:
        return False
    password = prompt(key)
    if not 12 <= len(password) <= 512 or not password.strip():
        raise ValueError("密码需为 12 至 512 位，不能全为空格。")
    digest = hasher.hash(password)
    with admin.begin() as db:
        created = db.scalar(
            text("""INSERT INTO credential (account_id,password_hash,enabled)
           VALUES (:id,:digest,true) ON CONFLICT DO NOTHING RETURNING account_id"""),
            {"id": row.id, "digest": digest},
        )
        if created:
            db.execute(
                text("""INSERT INTO identity_audit(request_id,account_id,event,result,reason)
                VALUES (gen_random_uuid(),:id,'enroll','ok','local')"""),
                {"id": created},
            )
        return bool(created)


def interactive(key):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("请在本机窗口设置密码。")
    print(f"首次使用账号 {key}。输入时屏幕上不显示字符。")
    password = getpass.getpass("请设置登录密码（至少 12 位） ")
    if password != getpass.getpass("请再次输入 "):
        raise ValueError("两次输入不一致。")
    return password


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", required=True)
    parser.add_argument("--password", choices=PEOPLE)
    args = parser.parse_args()
    admin = database(admin=True)
    seed(admin)
    if args.password:
        try:
            if enroll(admin, args.password, interactive):
                print("密码设置成功，可以登录。")
        except ValueError as error:
            raise SystemExit(str(error)) from None
    else:
        print("演示账号和案件已就绪。")
