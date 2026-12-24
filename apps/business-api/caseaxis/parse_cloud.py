"""材料外发策略。只有已冻结的单件授权可进入外部适配器。"""

import json
import os
import re
import subprocess

from sqlalchemy import text

from . import ai_dispatch, parse_formats, parse_limits, parse_quality
from .organization import check
from .runtime import CFG, ROOT

OFFICE = {"doc", "docx", "xlsx"}
KEYS = {"mineru": "MINERU_TOKEN", "omni": "DASHSCOPE_API_KEY"}


def config(key):
    return os.getenv(key, CFG.get(key)) or ""


def installed(op):
    return bool(op.db.scalar(text("SELECT to_regclass('public.parse_dispatch') IS NOT NULL")))


def provider(ext):
    if ext in parse_formats.MEDIA:
        return "omni"
    if ext in OFFICE or ext in parse_formats.LEGACY:
        return "mineru"
    return None


def enabled(name, cid):
    return (
        name in KEYS
        and bool(config(KEYS[name]))
        and str(cid) in config("CASEAXIS_PARSE_CASES").split()
        and name in config("CASEAXIS_PARSE_FREE_ONLY").split()
    )


def option(op, key, available):
    item = op.raw[key]
    name = provider(item.detected_type)
    if item.sensitivity != "L1":
        return {"local_reason": "敏感或未分级材料禁止外发"}
    if not name:
        return {"local_reason": "按原始文本和结构精确读取"}
    if not available:
        return {"local_reason": "当前版本或权限未开放外部解析"}
    if not enabled(name, op.cid):
        return {"local_reason": "本案未配置外发许可、服务密钥或零付费额度"}
    return {"provider": name}


def profiles(op, entries):
    body = op.body
    if body.get("local_only", True) is True:
        check(not {"routes", "mode", "confirmed"}.intersection(body))
        return {}
    routes = body.get("routes")
    mode = body.get("mode")
    check(
        body.get("local_only") is False
        and body.get("confirmed") is True
        and mode in ("manual", "cloud", "hybrid")
        and isinstance(routes, dict)
        and bool(routes)
        and routes.keys() <= set(entries)
        and installed(op)
    )
    for key, name in routes.items():
        check(name in KEYS if isinstance(name, str) else False)
        check(name == option(op, key, True).get("provider"))
    return {k: name + "-" + mode for k, name in routes.items()}


def decision(item, part, out):
    # PDF 和音视频按页、按时段核对，清点请求绝不发送原件。
    if part == "probe" and (item.ext == "pdf" or item.ext in parse_formats.MEDIA):
        return "local"
    rows = out.get("units", [])
    if item.sensitivity != "L1" or any(
        parse_quality.PRIVATE.search(u["text"])
        or u.get("quality", {}).get("sensitivity", "L1") != "L1"
        or any(c.get("kind") in ("ACCOUNT", "IDENTITY") for c in u.get("candidates", []))
        for u in rows
    ):
        return "private"
    if any(
        i.get("severity") == "BLOCK"
        and i.get("code") not in ("NO_TEXT", "OCR_EMPTY", "ASR_EMPTY", "EMPTY")
        for i in out.get("issues", [])
    ):
        return "local"
    if item.profile.endswith("-hybrid"):
        weak = any(
            i.get("severity") in ("BLOCK", "SERIOUS", "NORMAL") for i in out.get("issues", [])
        )
        for u in rows:
            score = u.get("quality", {}).get("confidence")
            if (score is not None and score < 0.90) or "�" in u["text"]:
                weak = True
            if item.ext in parse_formats.MEDIA and score is None:
                weak = True
            if item.ext == "pdf" and u["kind"] == "OCR" and score is None:
                weak = True
        if rows and not weak:
            return "local"
    return "send"


def prepare(item, part, raw, lease):
    if item.ext not in parse_formats.MEDIA and item.ext != "pdf":
        return item.ext, raw
    return ("wav" if part.startswith("a_") else "png"), isolated(lease, item.ext, part, raw)


def isolated(lease, ext, part, raw):
    exe, _ = parse_formats.executor("txt" if part == "annotate" else ext)
    script = ROOT / "apps/model-gateway/gateway/parse_slice.py"
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in ("SYSTEMROOT", "PATH", "WINDIR", "SYSTEMDRIVE")
    }
    with parse_limits.temporary(lease) as tmp:
        env.update(TEMP=tmp, TMP=tmp, HOME=tmp, USERPROFILE=tmp)
        proc = subprocess.run(
            [str(exe), "-I", str(script), ext, part],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=ROOT,
            timeout=25,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if len(proc.stdout) > 32 * 1024**2:
        raise ValueError
    return proc.stdout


def enhance(rt, lease, item, part, raw, out):
    from . import parse_jobs, parse_providers

    if item.ext == "pdf" and part == "probe" and not out.get("parts"):
        part = "1"
    route, mode = item.profile.split("-")
    if route != provider(item.ext) or mode not in ("cloud", "hybrid", "manual"):
        return None, "CLOUD_DENIED"
    try:
        with rt.db.begin() as db:
            _, job = parse_jobs.lock(db, lease)
            if not job:
                return None, "STALE"
            parse_jobs.validate(out, item, job)
            loc = db.scalar(
                text("SELECT limits->'location' FROM execution_binding WHERE unit_id=:u"),
                {"u": job.id},
            )
        choice = decision(item, part, out)
        if choice == "private":
            out.setdefault("issues", []).append(
                {
                    "code": "LOCAL_PRIVATE",
                    "severity": "NORMAL",
                    "location": {},
                    "detail": "发现敏感线索，本段仅本地处理。",
                }
            )
        if choice != "send":
            return out, ""
        ext, data = prepare(item, part, raw, lease)
        if not 0 < len(data) <= 32 * 1024**2:
            return None, "TOOL_LIMIT"

        def authorize(reserve=False):
            with rt.db.begin() as db:
                if not enabled(route, item.case_id) or not ai_dispatch.heartbeat(
                    db, lease, parsing=True
                ):
                    raise PermissionError
                if reserve:
                    db.execute(
                        text("INSERT INTO parse_dispatch(unit_id,provider) VALUES(:u,:p)"),
                        {"u": job.id, "p": route},
                    )

        authorize(True)
        token = config(KEYS[route])
        if route == "mineru":
            blocks = parse_providers.mineru(token, ext, data, authorize)
            if item.ext in OFFICE:
                return parse_providers.compare_office(out, blocks), ""
            units = parse_providers.page_units(blocks, int(part) if item.ext == "pdf" else 1)
        else:
            value = parse_providers.omni(token, ext, data, authorize)
            if not loc or not re.fullmatch(r"[av]_\d+_\d+(_\d+_[01])?", part):
                raise ValueError
            if ext == "wav" and part.split("_")[3] != "0" and part.endswith("_0"):
                loc["speaker"] = "说话人 " + part.split("_")[3]
            units = [
                {
                    "text": value,
                    "location": loc,
                    "kind": "TRANSCRIPT" if ext == "wav" else "FRAME_TEXT",
                    "quality": {"method": "QWEN_OMNI", "confidence": None},
                }
            ]
        if not units:
            return None, "CLOUD_EMPTY"
        issues = [
            i
            for i in out.get("issues", [])
            if i["code"] in ("OVERLAP", "SPEAKER_UNKNOWN", "LANGUAGE_CHECK")
        ]
        payload = json.dumps({"units": units, "issues": issues}, ensure_ascii=False).encode()
        if len(payload) > 32 * 1024**2:
            raise ValueError
        return json.loads(isolated(lease, item.ext, "annotate", payload)), ""
    except PermissionError:
        return None, "CLOUD_DENIED"
    except Exception:  # noqa: BLE001 外部异常一律不携带原文
        # 响应可能含临时 URL 或原文。禁止日志、自动重试或回落后报成功。
        return None, "CLOUD_FAILED"
