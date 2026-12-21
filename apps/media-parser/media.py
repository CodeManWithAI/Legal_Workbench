"""本地解码。只读取工作目录的私有副本；工具输出不进入业务日志。"""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / ".local" / "media-tools"
CODECS = {
    "wav": ("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_u8"),
    "mp3": ("mp3",),
    "m4a": ("aac",),
    "mp4": ("aac",),
}
RATE = 16000
MAX_PARTS = 1000


class MediaError(Exception):
    """仅传递封闭枚举错误码。"""


def local_env():
    keep = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    return env


def execute(command, timeout, stdin=None):
    try:
        return subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            timeout=timeout,
            check=True,
            env=local_env(),
            cwd=ROOT,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise MediaError("TIMEOUT") from None
    except subprocess.CalledProcessError:
        raise MediaError("DECODE_FAILED") from None
    except OSError:
        raise MediaError("TOOL_UNAVAILABLE") from None


def source(path):
    ext = path.suffix[1:]
    fmt = ext if ext in ("wav", "mp3") else "mov"
    args = ["-protocol_whitelist", "file", "-f", fmt, "-threads", "2"]
    if fmt == "mov":
        args += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return [*args, "-i", str(path)]


def decode(path, options, *, seek=None, info=False, timeout=45):
    command = [
        TOOLS / "ffmpeg.exe",
        "-v",
        "info" if info else "error",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-xerror",
        "-max_alloc",
        "134217728",
        "-filter_threads",
        "2",
    ]
    if seek is not None:
        command += ["-ss", f"{seek / 1000:.6f}"]
    return execute(
        [*command, *source(path), "-map_metadata", "-1", "-threads", "2", *options],
        timeout,
    )


@dataclass(frozen=True)
class Media:
    path: Path
    duration: int
    audio: dict | None
    video: dict | None
    audio_start: int = 0
    rotation: int = 0

    @classmethod
    def inspect(cls, path):
        ext = path.suffix[1:]
        if ext not in CODECS:
            raise MediaError("UNSUPPORTED_MEDIA")
        data = json.loads(
            execute(
                [
                    TOOLS / "ffprobe.exe",
                    "-v",
                    "error",
                    "-max_alloc",
                    "134217728",
                    "-of",
                    "json",
                    "-show_entries",
                    (
                        "format=duration,start_time:stream=index,codec_type,codec_name,width,height,"
                        "avg_frame_rate,channels,sample_rate,start_time,duration:stream_side_data=rotation"
                    ),
                    *source(path),
                ],
                15,
            ).stdout
        )
        container = data["format"]
        duration = round(float(container.get("duration", 0)) * 1000)
        if not 0 < duration <= (600_000 if ext == "mp4" else 3_600_000):
            raise MediaError("MEDIA_LIMIT")
        audio = video = None
        offset = rotation = 0
        for track in data["streams"]:
            kind, codec = track.get("codec_type"), track.get("codec_name")
            if kind == "audio" and audio is None and codec in CODECS[ext]:
                audio = track
                if (
                    not 0 < int(track["channels"]) <= 2
                    or not 0 < int(track["sample_rate"]) <= 192000
                ):
                    raise MediaError("MEDIA_LIMIT")
                offset = round(
                    1000
                    * (
                        float(track.get("start_time", 0))
                        - float(container.get("start_time", 0))
                    )
                )
                if not 0 <= offset < duration:
                    raise MediaError("MEDIA_LIMIT")
            elif kind == "video" and ext == "mp4" and not video and codec == "h264":
                video = track
                if not (
                    0 < track["width"] * track["height"] <= 3840 * 2160
                    and max(track["width"], track["height"]) <= 4096
                    and 0 < Fraction(track["avg_frame_rate"]) <= 60
                ):
                    raise MediaError("MEDIA_LIMIT")
                rotation = next(
                    (
                        int(s["rotation"])
                        for s in track.get("side_data_list", ())
                        if "rotation" in s
                    ),
                    0,
                )
            else:
                raise MediaError("UNSUPPORTED_MEDIA")
        if (ext == "mp4" and not video) or (ext != "mp4" and not audio):
            raise MediaError("UNSUPPORTED_MEDIA")
        return cls(path, duration, audio, video, offset, rotation % 360)

    def pcm(self, start=None, end=None):
        # 以原件播放时间定位。整段探测保留少量余量，检查异常膨胀和截断。
        span = self.duration - self.audio_start if start is None else end - start
        raw = decode(
            self.path,
            [
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-t",
                f"{(span + (1000 if start is None else 0)) / 1000:.6f}",
                "-f",
                "s16le",
                "pipe:1",
            ],
            seek=start,
        ).stdout
        samples = np.frombuffer(raw, dtype="<i2")
        expected = min(
            span, round(1000 * float(self.audio.get("duration", span / 1000)))
        )
        actual = 1000 * len(samples) / RATE
        if not samples.size or actual > span + 250 or actual < expected - 250:
            raise MediaError("DECODE_FAILED")
        return samples[: span * (RATE // 1000)]

    def frames(self):
        # PTS 由解码器给出。为长时间未切换的画面另取关键帧，避免按平均帧率推算。
        select = (
            "scale=192:-2,select='eq(n,0)+gt(scene,0.23)+"
            "eq(key,1)*gte(t-prev_selected_t,15)',showinfo=checksum=0"
        )
        result = decode(
            self.path,
            [
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                select,
                "-fps_mode",
                "passthrough",
                "-frames:v",
                str(MAX_PARTS + 1),
                "-f",
                "null",
                "-",
            ],
            info=True,
            timeout=95,
        )
        times = frame_times(result.stderr)
        if len(times) > MAX_PARTS:
            raise MediaError("MEDIA_LIMIT")
        if not times or any(t < 0 or t >= self.duration for t in times):
            raise MediaError("FRAME_TIME_UNKNOWN")
        return sorted(set(times))

    def image(self, start):
        # 预留 1ms 以免取到四舍五入后的下一帧，同时复核目标帧的真实显示时刻。
        seek = max(0, start - 1)
        result = decode(
            self.path,
            [
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                "showinfo=checksum=0",
                "-frames:v",
                "1",
                "-c:v",
                "png",
                "-f",
                "image2pipe",
                "pipe:1",
            ],
            info=True,
            seek=seek,
        )
        times = frame_times(result.stderr)
        if not times or abs(times[0] + seek - start) > 2 or not result.stdout:
            raise MediaError("FRAME_TIME_UNKNOWN")
        return result.stdout


def frame_times(log):
    return [
        round(float(t) * 1000)
        for t in re.findall(
            rb"(?m)^\[Parsed_showinfo_[0-9]+ @ [0-9a-fA-Fx]+\]\s+n:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*([-+.0-9eE]+)",
            log,
        )
    ]
