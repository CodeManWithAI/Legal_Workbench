"""有限时的单次 HTTPS 传输。关闭重定向与客户端重发，不记录 URL、请求头或响应正文。"""

import json
import math
import re
from http.client import HTTPSConnection
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

from .policy import Refused
from .providers import BASES, DASH_API, audio_data, safe_id


def request(
    url: str,
    *,
    deadline: float,
    key: str | None = None,
    body: bytes | None = None,
    mime: str = "application/json",
    asynchronous: bool = False,
) -> dict:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.fragment or parts.netloc != parts.hostname:
        raise Refused("ENDPOINT_FORBIDDEN")
    # 云厂商的上传策略和结果链接不带 Bearer。只允许指定地域下百炼的独立对象存储域名。
    if key:
        if parts.hostname not in {urlsplit(v[0]).hostname for v in BASES.values()}:
            raise Refused("ENDPOINT_FORBIDDEN")
    elif not re.fullmatch(
        r"dashscope(?:-[a-z0-9-]+)?\.oss-cn-beijing\.aliyuncs\.com", parts.netloc
    ):
        raise Refused("STORAGE_FORBIDDEN")
    left = deadline - monotonic()
    if left <= 0:
        raise TimeoutError
    conn = HTTPSConnection(parts.hostname, timeout=left)
    # OSS 签名下载未指定 Content-Type。GET 不附加上传时的实体头。
    headers = {"Accept-Encoding": "identity"}
    if body is not None:
        headers["Content-Type"] = mime
    if key:
        headers["Authorization"] = "Bearer " + key
    if asynchronous:
        headers.update({"X-DashScope-Async": "enable", "X-DashScope-OssResourceResolve": "enable"})
    try:
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        conn.request("POST" if body is not None else "GET", path, body, headers)
        with conn.getresponse() as response:
            if response.status != 200:
                errors = {401: "AUTH", 403: "FORBIDDEN", 400: "PARAMETER", 429: "LIMIT"}
                category = "REDIRECT" if 300 <= response.status < 400 else "UPSTREAM_HTTP"
                raise Refused(errors.get(response.status, category))
            if mime.startswith("multipart/"):
                return {}
            data = response.read(1_048_577)
            if len(data) > 1_048_576 or monotonic() > deadline:
                raise Refused("INVALID_RESPONSE")
            value = json.loads(data)
            if not isinstance(value, dict):
                raise Refused("INVALID_RESPONSE")
            return value
    finally:
        conn.close()


def private_audio(key: str, deadline: float) -> str:
    """只允许该账号与 paraformer-v2 绑定的临时文件，拒绝公开 ACL 和任意外部文件。"""
    content, _ = audio_data()
    target = DASH_API + "/uploads?action=getPolicy&model=paraformer-v2"
    policy = request(target, deadline=deadline, key=key)["data"]
    host, folder = policy["upload_host"], policy["upload_dir"]
    if (
        not re.fullmatch(
            r"https://dashscope-file-[a-z0-9-]+\.oss-cn-beijing\.aliyuncs\.com/?", host
        )
        or not re.fullmatch(r"dashscope-instant/[a-zA-Z0-9/_-]{1,256}", folder)
        or policy.get("x_oss_object_acl") != "private"
        or str(policy.get("x_oss_forbid_overwrite")).lower() != "true"
    ):
        raise Refused("PRIVATE_UPLOAD_UNAVAILABLE")
    path = folder + "/caseaxis-v05.wav"
    fields = {
        "OSSAccessKeyId": policy["oss_access_key_id"],
        "Signature": policy["signature"],
        "policy": policy["policy"],
        "x-oss-object-acl": "private",
        "x-oss-forbid-overwrite": "true",
        "key": path,
        "success_action_status": "200",
    }
    marker = uuid4().hex
    parts = []
    for name, value in fields.items():
        if not isinstance(value, str) or not value or not value.isprintable():
            raise Refused("INVALID_UPLOAD_POLICY")
        parts.append(
            f'--{marker}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        f'--{marker}\r\nContent-Disposition: form-data; name="file"; filename="caseaxis-v05.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    )
    parts.extend((content, f"\r\n--{marker}--\r\n".encode()))
    request(
        host,
        deadline=deadline,
        body=b"".join(parts),
        mime="multipart/form-data; boundary=" + marker,
    )
    return "oss://" + path


def poll_asr(key: str, task_id: str, result: dict, deadline: float) -> dict:
    """轮询严格限于已受理任务。不会从轮询流程回到 POST。"""
    resource = DASH_API + "/tasks/" + safe_id(task_id, key)
    for _ in range(12):
        left = deadline - monotonic()
        if not math.isfinite(left) or left <= 0:
            raise TimeoutError
        sleep(min(1.5, left))
        result["poll_count"] = result.get("poll_count", 0) + 1
        data = request(resource, deadline=deadline, key=key)
        output = data["output"]
        if output["task_id"] != task_id:
            raise Refused("ASR_TASK_MISMATCH")
        if output["task_status"] in ("PENDING", "RUNNING"):
            continue
        if output["task_status"] != "SUCCEEDED":
            raise Refused("ASR_FAILED")
        (row,) = output["results"]
        if row["subtask_status"] != "SUCCEEDED":
            raise Refused("ASR_SUBTASK_FAILED")
        url = row["transcription_url"]
        # 厂商回执中的临时 URL 仅在内存使用，绝不传回业务服务。
        if not url.startswith("https://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/"):
            raise Refused("RESULT_HOST")
        try:
            response = request(url, deadline=deadline)
        except Refused as error:
            raise Refused("RESULT_DOWNLOAD_DENIED") from error
        return {"usage": data["usage"], "transcripts": response["transcripts"]}
    raise TimeoutError
