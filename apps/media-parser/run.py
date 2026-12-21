"""受权业务工作进程的单分片媒体工具。所有位置使用原始播放时间的毫秒半开区间。"""

import base64
import json
import math
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

sys.path.insert(1, str(Path(__file__).resolve().parents[1] / "document-parser"))
import speech
from media import CODECS, MAX_PARTS, ROOT, Media, MediaError, execute
from protocol import Result
from rules import annotate

LIMIT = 32 * 1024**2
DETAILS = {
    "UNSUPPORTED_MEDIA": "格式、编码或轨道组合暂不支持，请核对原件。",
    "MEDIA_LIMIT": "文件时长、分辨率或片段数量超过限制，请分段后重新提交。",
    "TOOL_UNAVAILABLE": "当前无法读取媒体，请稍后再试。",
    "DECODE_FAILED": "该段媒体无法完整读取，请核对原件或补录。",
    "FRAME_TIME_UNKNOWN": "无法核对画面时间，请回看原视频。",
    "TIMEOUT": "该段处理超时，其他已完成内容保留。",
    "NO_AUDIO_TRACK": "原视频没有音轨，保留画面检查。",
    "SILENT_AUDIO": "该音轨无声，不生成语音文字。",
    "BACKGROUND_NOISE": "存在持续背景声或音量失真，请核对转写。",
    "QUIET_AUDIO": "录音音量过低，请核对原音。",
    "SPEECH_UNCERTAIN": "有声音但未检出清晰发言，请回听核对。",
    "VAD_UNAVAILABLE": "当前无法定位发言时段，请稍后恢复或人工核对。",
    "SPEAKER_UNKNOWN": "无法可靠区分说话人，请回听核对。",
    "OVERLAP": "疑似多人同时说话，请核对发言人和原话。",
    "ASR_UNAVAILABLE": "该段语音暂时无法转写，请稍后恢复或人工补录。",
    "ASR_EMPTY": "该段发言未得到有效文字，请回听核对。",
    "LANGUAGE_CHECK": "可能存在方言或语种差异，请核对原话。",
    "OCR_UNAVAILABLE": "当前无法识别画面文字，请稍后恢复或人工补录。",
    "FRAME_REVIEW": "画面文字需要人工核对。",
    "FRAME_EMPTY": "此关键帧没有可核对的文字，请回看原画面。",
    "INVALID_PART": "片段与原件不匹配，请重新核对。",
    "INVALID_INPUT": "无法读取该份媒体，请检查格式和材料大小。",
}


def issue(code, loc, severity="BLOCK"):
    return {
        "code": code,
        "detail": DETAILS[code],
        "location": loc,
        "severity": severity,
    }


def location(media, kind, start, end, **extra):
    stream = media.audio if kind == "audio" else media.video
    if not stream or not 0 <= start < end <= media.duration:
        raise MediaError("INVALID_PART")
    return {
        "type": kind,
        "track": stream["index"],
        "start_ms": start,
        "end_ms": end,
        **extra,
    }


def result():
    return {"parts": [], "part_seconds": {}, "issues": [], "units": []}


def plan_audio(media, response):
    pcm = media.pcm()
    offset = media.audio_start
    whole = location(media, "audio", offset, offset + len(pcm) // speech.MS)
    if speech.is_silent(pcm):
        response["issues"].append(issue("SILENT_AUDIO", whole, "INFO"))
        return
    for code in speech.signal_warnings(pcm):
        response["issues"].append(issue(code, whole, "NORMAL"))
    spans = speech.activity(pcm)
    if not spans:
        response["issues"].append(issue("SPEECH_UNCERTAIN", whole, "SERIOUS"))
        return
    try:
        turns = speech.diarize(pcm)
    except (MediaError, RuntimeError, ValueError):
        turns = []
    spans = speech.merge_activity(spans, turns, len(pcm) // speech.MS)
    for a, b, number, mixed in speech.label_ranges(spans, turns):
        name = f"a_{a + offset}_{b + offset}_{number}_{int(mixed)}"
        response["part_seconds"][name] = math.ceil((b - a) / 1000)


def plan_video(media, response):
    frames = media.frames()
    for start, end in zip(frames, frames[1:] + [media.duration], strict=True):
        response["parts"].append(f"v_{start}_{end}")


def probe(media):
    response = result()
    # 缺少语音能力时画面仍独立处理。缺少画面能力时保留原音。
    for kind, stream, plan in (
        ("audio", media.audio, plan_audio),
        ("video", media.video, plan_video),
    ):
        if not stream:
            if kind == "audio":
                loc = location(media, "video", 0, media.duration)
                response["issues"].append(issue("NO_AUDIO_TRACK", loc, "INFO"))
            continue
        try:
            plan(media, response)
        except (RuntimeError, ValueError, MediaError) as exc:
            code = str(exc) if isinstance(exc, MediaError) else "DECODE_FAILED"
            response["issues"].append(
                issue(code, location(media, kind, 0, media.duration))
            )
    response["parts"] = [*response["part_seconds"], *response["parts"]]
    if len(response["parts"]) > MAX_PARTS:
        raise MediaError("MEDIA_LIMIT")
    # 在探测时冻结原始轨道和范围，转写进程在返回任何内容前超时也能回到原音。
    response["part_locations"] = {}
    for part in response["parts"]:
        kind, start, end, *_ = part.split("_")
        response["part_locations"][part] = location(
            media, "audio" if kind == "a" else "video", int(start), int(end)
        )
    return response


def read_audio(media, loc, speaker, mixed):
    response = result()
    if mixed:
        response["issues"].append(issue("OVERLAP", loc, "SERIOUS"))
    elif not speaker:
        response["issues"].append(issue("SPEAKER_UNKNOWN", loc, "NORMAL"))
    else:
        loc["speaker"] = f"说话人 {speaker}"
    pcm = media.pcm(loc["start_ms"], loc["end_ms"])
    if speech.is_silent(pcm):
        raise MediaError("ASR_EMPTY")
    try:
        text, lang = speech.transcribe(pcm)
    except (RuntimeError, ValueError):
        raise MediaError("ASR_UNAVAILABLE") from None
    if lang not in ("zh", "en"):
        response["issues"].append(issue("LANGUAGE_CHECK", loc, "NORMAL"))
    response["units"].append(
        {
            "kind": "TRANSCRIPT",
            "location": loc,
            "text": text,
            "quality": {
                "method": "ASR",
                "language": lang,
                "overlap": bool(mixed),
                "speaker_verified": False,
                "precision": "utterance",
                "confidence": None,
            },
            "candidates": [],
        }
    )
    output = Result()
    output.units = response["units"]
    annotate(output, media.path.suffix[1:])
    output.units[0]["quality"]["content_type"] = "语音转写"
    response["issues"].extend(output.issues)
    return response


def recognize_frame(image):
    payload = {
        "ext": "png",
        "part": "probe",
        "data": base64.b64encode(image).decode(),
        "attachments": [],
    }
    try:
        raw = execute(
            [
                ROOT / ".local/parser-venv/Scripts/python.exe",
                "-I",
                ROOT / "apps/document-parser/run.py",
            ],
            80,
            json.dumps(payload).encode(),
        )
        data = json.loads(raw.stdout)
        if not isinstance(data.get("units"), list) or data.get("parts"):
            raise MediaError("OCR_UNAVAILABLE")
        return data
    except (ValueError, MediaError) as exc:
        if isinstance(exc, MediaError) and str(exc) == "TIMEOUT":
            raise
        raise MediaError("OCR_UNAVAILABLE") from None


def read_video(media, loc):
    response = result()
    loc.update(rotation=media.rotation, frame_ms=loc["start_ms"])
    recognized = recognize_frame(media.image(loc["start_ms"]))
    for unit in recognized["units"]:
        source = unit["location"]
        x, y, w, h = (float(source[k]) for k in "xywh")
        if not (0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001):
            response["issues"].append(issue("FRAME_TIME_UNKNOWN", loc))
            continue
        unit["quality"].update(file_type="MP4", content_type="画面文字")
        response["units"].append(
            {
                "kind": "FRAME_TEXT",
                "text": unit["text"],
                "location": dict(loc, x=x, y=y, w=w, h=h),
                "quality": unit.get("quality", {}),
                "candidates": unit.get("candidates", []),
            }
        )
    for problem in recognized.get("issues", []):
        level = problem["severity"]
        code = "OCR_UNAVAILABLE" if level == "BLOCK" else "FRAME_REVIEW"
        response["issues"].append(issue(code, loc, level))
    if not response["units"] and not response["issues"]:
        response["issues"].append(issue("FRAME_EMPTY", loc, "INFO"))
    return response


def parse(media, part):
    if part == "probe":
        return probe(media)
    audio = re.fullmatch(r"a_(\d{1,7})_(\d{1,7})_(\d{1,4})_([01])", part)
    frame = re.fullmatch(r"v_(\d{1,7})_(\d{1,7})", part)
    loc = {}
    try:
        if audio:
            start, end, speaker, mixed = map(int, audio.groups())
            loc = location(media, "audio", start, end)
            if start < media.audio_start or end - start > speech.MAX_SEGMENT_MS:
                raise MediaError("INVALID_PART")
            return read_audio(media, loc, speaker, mixed)
        if frame:
            start, end = map(int, frame.groups())
            loc = location(media, "video", start, end)
            return read_video(media, loc)
        raise MediaError("INVALID_PART")
    except MediaError as exc:
        return dict(result(), issues=[issue(str(exc), loc)])


def handle(request):
    ext, part = request["ext"], request["part"]
    if ext not in CODECS or not isinstance(part, str):
        raise MediaError("INVALID_INPUT")
    content = base64.b64decode(request["data"], validate=True)
    if not 0 < len(content) <= LIMIT:
        raise MediaError("INVALID_INPUT")
    with tempfile.TemporaryDirectory(prefix="axis-media-") as work:
        path = Path(work) / ("input." + ext)
        path.write_bytes(content)
        return parse(Media.inspect(path), part)


def main():
    try:
        line = sys.stdin.buffer.readline(4 * math.ceil(LIMIT / 3) + 65536)
        response = handle(json.loads(line))
    except MediaError as exc:
        response = dict(result(), issues=[issue(str(exc), {})])
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError):
        response = dict(result(), issues=[issue("INVALID_INPUT", {})])
    sys.stdout.buffer.write(
        json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")
        + b"\n"
    )


if __name__ == "__main__":
    main()
