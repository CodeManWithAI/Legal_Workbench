"""核实案轴身份后管理个人 MCP。仅 --balance 或 --prices 会查询一次北大法宝账户。"""

import argparse
import json
import re
import subprocess
import sys
from getpass import getpass
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

# 允许从项目根目录直接执行 python -m scripts.bind_pkulaw。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "apps" / "business-api"
VENV = BACKEND_ROOT / ".venv"
if __name__ == "__main__" and Path(sys.prefix) != VENV:
    python = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file():
        raise SystemExit("缺少案轴后端虚拟环境，请先初始化项目。")
    raise SystemExit(
        subprocess.call(
            [str(python), "-X", "utf8", "-m", "scripts.bind_pkulaw", *sys.argv[1:]],
            cwd=PROJECT_ROOT,
        )
    )
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from caseaxis import auth, legal_policy, pkulaw
from caseaxis.protocol import Problem
from caseaxis.runtime import Runtime


def normalize_token(value):
    value = value.strip()
    if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
        value = value[1:-1].strip()
    value = re.sub(r"^Bearer\s+", "", value, flags=re.IGNORECASE)
    if not value:
        raise ValueError("没有收到 Token。请在终端中粘贴后再按回车。")
    if (
        value.lower() in {"bearer", "your_access_token"}
        or not re.fullmatch(r"[!-~]{1,4096}", value)
        or any(c in value for c in "\"'{}<>")
        or value.lower().startswith("authorization:")
    ):
        raise ValueError(
            "Token 格式不符。请只复制令牌或 Bearer 后的值，勿粘贴整段配置。"
        )
    return value


def authenticate(rt, login, password, remove):
    # 完成身份检查即结束事务，等待用户粘贴令牌时不占用凭据行锁。
    with rt.db.begin() as db:
        ctx = SimpleNamespace(db=db, rt=rt, rid=uuid4())
        row = auth.identify(ctx, "a.login_key=:key", key=login.strip().lower())
        if row is None:
            return None, "请核对案轴登录名和密码。"
        try:
            auth.limited(ctx, row)
            if not row.enabled or not auth.matches(row.password_hash, password):
                auth.failure(ctx, row, "login")
        except Problem as exc:
            if exc.status == 429:
                return None, "案轴账号登录受限，请在 15 分钟后重试。"
            return None, "案轴身份验证未通过。请核对登录名和案轴密码。"
        if not remove and not row.can_lead:
            return None, "当前案轴账号没有主办权限。"
        return (
            row.account_id,
            row.membership_id,
            row.firm_id,
            row.version,
            row.session_epoch,
        ), None


def save(rt, identity, token):
    with rt.db.begin() as db:
        ctx = SimpleNamespace(db=db, rt=rt, rid=uuid4())
        row = auth.identify(
            ctx, "a.id=:uid AND m.id=:mid", uid=identity[0], mid=identity[1]
        )
        if (
            not row
            or not row.enabled
            or (row.locked and row.locked > rt.now())
            or (row.firm_id, row.version, row.session_epoch) != identity[2:]
        ):
            return False
        folder = legal_policy.ROOT / ".local" / "pkulaw"
        path = folder / (str(row.membership_id) + ".bin")
        if token is None:
            path.unlink(missing_ok=True)
            return True
        if not row.can_lead or not re.fullmatch(r"[!-~]{1,4096}", token):
            return False
        payload = {
            "db": rt.db.url.database,
            "firm": str(row.firm_id),
            "member": str(row.membership_id),
            "account": str(row.account_id),
            "permitted": True,
            "token": token,
            "binding": str(uuid4()),
        }
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / (uuid4().hex + ".tmp")
        try:
            tmp.write_bytes(rt.cipher.encrypt(json.dumps(payload).encode()))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return True


def configure(rt, login, password, token):
    identity, error = authenticate(rt, login, password, token is None)
    if error:
        return False
    try:
        return save(rt, identity, None if token is None else normalize_token(token))
    except ValueError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--login", required=True, help="自己的案轴登录名")
    parser.add_argument("--db", default="caseaxis")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--permit",
        action="store_true",
        help="确认本人有个人应用接入及展示权限，绑定或替换令牌",
    )
    action.add_argument("--remove", action="store_true", help="解除本人本地绑定")
    action.add_argument(
        "--balance", action="store_true", help="仅用已有绑定查询一次本人法宝积分余额"
    )
    action.add_argument(
        "--prices", action="store_true", help="仅查询一次本人关键词检索开通状态与单价"
    )
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit("请在本机交互式终端操作。")
    rt = Runtime(args.db)
    identity, error = authenticate(
        rt, args.login, getpass("本人案轴密码（不回显）"), args.remove
    )
    if error:
        raise SystemExit("未更改。" + error)
    if args.balance or args.prices:
        bound = legal_policy.personal_binding(rt, *identity[:3])
        if not bound.token:
            raise SystemExit("未联网。" + bound.reason)
        if args.prices:
            report = pkulaw.price_report(bound.token)
            rates = report["rates"]
            if not rates:
                raise SystemExit(report["reason"] + "未执行检索。")
            for kind, label in (("law", "法规"), ("case", "类案")):
                rate = rates.get(kind)
                if not rate:
                    print(f"{label}关键词检索　未核实")
                    continue
                state = "已开通" if rate["enabled"] else "不可用"
                print(f"{label}关键词检索　{state}　{rate['points']} 分/次")
            print("仅为本次账户查询的单价，不能保证只扣赠分。未执行检索。")
            return
        total = pkulaw.balance(bound.token).get("total")
        if total is None:
            raise SystemExit(
                "未能核实余额。请检查网络、法宝授权或返回格式。本地绑定未更改。"
            )
        print(f"北大法宝账户可用总积分 {total:,}。未执行计分检索，赠分来源仍需核实。")
        return
    token = None
    if not args.remove:
        print("案轴身份验证通过。")
        for _ in range(3):
            try:
                token = normalize_token(
                    getpass("粘贴本人法宝 Token（可带 Bearer，不回显）")
                )
                break
            except ValueError as exc:
                print(exc)
        else:
            raise SystemExit("未更改。请从法宝控制台重新复制 Token。")
    if not save(rt, identity, token):
        raise SystemExit("未更改。案轴登录状态或主办权限已变化，请重新验证。")
    print(
        "已解除本地绑定。"
        if args.remove
        else "已加密保存。尚未联网验证或启用计分检索。"
    )


if __name__ == "__main__":
    main()
