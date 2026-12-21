"""用本机合成音和文字绘制测试材料，不使用案件文件。"""

import argparse
import subprocess
import wave
from pathlib import Path

import numpy as np
from media import RATE, TOOLS
from PIL import Image, ImageDraw, ImageFont


def wav(path, samples):
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, RATE, 0, "NONE", ""))
        writer.writeframes(samples.astype("<i2").tobytes())


def speech(n):
    with wave.open(str(TOOLS / f"speaker-{n}.wav")) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2)
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")


def ffmpeg(*args):
    subprocess.run(
        [TOOLS / "ffmpeg.exe", "-v", "error", "-nostdin", "-y", *args],
        check=True,
        timeout=60,
    )


def create(folder):
    folder.mkdir(parents=True, exist_ok=True)
    blank = np.zeros(RATE, dtype="<i2")
    voices = [speech(i) for i in range(4)]
    wav(folder / "silence.wav", np.tile(blank, 6))
    wav(folder / "noise.wav", np.random.default_rng(7).integers(-4000, 4000, RATE * 3))
    wav(
        folder / "turns.wav",
        np.concatenate([piece for v in voices for piece in (blank, v)]),
    )
    wav(folder / "long.wav", np.tile(voices[0], 8))
    wav(folder / "speech.wav", voices[0])
    for ext in ("mp3", "m4a"):
        ffmpeg("-i", folder / "speech.wav", folder / ("speech." + ext))
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 54)
    for n, title in enumerate(("还款金额200000元", "借款日期2025年3月")):
        frame = Image.new("RGB", (768, 432), "white" if not n else "black")
        ImageDraw.Draw(frame).text(
            (112, 170), title, "black" if not n else "white", font=font
        )
        frame.save(folder / f"image-{n}.png")
    ffmpeg(
        "-framerate",
        "1/3",
        "-i",
        folder / "image-%d.png",
        "-vf",
        "fps=12",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        folder / "silent.mp4",
    )
    for name in ("speech", "silence"):
        ffmpeg(
            "-i",
            folder / "silent.mp4",
            "-i",
            folder / (name + ".wav"),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            folder / (name + ".mp4"),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    create(parser.parse_args().folder)
