"""仅安装时下载校验过的工具和权重，运行时不引入安装依赖。"""

import hashlib
import shutil
import tarfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

TOOLS = Path(__file__).resolve().parents[2] / ".local" / "media-tools"
TOOLS.mkdir(parents=True, exist_ok=True)
ONNX = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FFMPEG = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
PACKAGES = [
    (FFMPEG, "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"),
    (
        ONNX + "asr-models/silero_vad.onnx",
        "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    ),
    (
        ONNX
        + "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
        "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
    ),
    (
        ONNX
        + "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    ),
    (
        ONNX
        + "asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
        "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
    ),
]


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def install(url, expected):
    path = TOOLS / url.split("/")[-1]
    if not path.exists() or digest(path) != expected:
        tmp = path.with_suffix(".download")
        with urlopen(url, timeout=120) as stream, tmp.open("wb") as dst:
            shutil.copyfileobj(stream, dst)
        if digest(tmp) != expected:
            raise ValueError(f"包校验失败 {path.name}")
        tmp.replace(path)
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.endswith(("/ffprobe.exe", "/ffmpeg.exe", "/LICENSE")):
                    with (
                        z.open(name) as src,
                        (TOOLS / Path(name).name).open("wb") as dst,
                    ):
                        shutil.copyfileobj(src, dst)
    if path.suffix == ".bz2":
        prefix = "speaker" if "pyannote" in path.name else "asr"
        files = {
            "model.int8.onnx": prefix + ".onnx",
            "tokens.txt": "tokens.txt",
            "LICENSE": prefix + ".LICENSE",
            "README.md": prefix + ".md",
        }
        with tarfile.open(path, "r|bz2") as archive:
            for member in archive:
                name = Path(member.name).name
                if member.isfile() and name in files:
                    with (
                        archive.extractfile(member) as src,
                        (TOOLS / files[name]).open("wb") as dst,
                    ):
                        shutil.copyfileobj(src, dst)
                    print(files[name], digest(TOOLS / files[name]), flush=True)
        if not (TOOLS / (prefix + ".onnx")).is_file():
            raise ValueError(f"缺少量化模型 {prefix}")


if __name__ == "__main__":
    for item in PACKAGES:
        install(*item)
