"""从本地已核准的版本提取本次获准的一个画面或音频时段。"""

import io
import json
import sys
import tempfile
import wave
from pathlib import Path


def encode(ext, part, raw):
    if part == "annotate":
        # 云端结果复用本机金额、主体、日期和原文候选规则。
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "document-parser"))
        from protocol import Result
        from rules import annotate

        data = json.loads(raw)
        result = Result()
        for u in data["units"]:
            result.emit(u["kind"], u["text"], u["location"], **u["quality"])
        result.issues = data["issues"]
        annotate(result, ext)
        return json.dumps(result.as_dict(), ensure_ascii=False).encode()
    if ext == "pdf":
        import pymupdf

        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            page = doc[int(part) - 1]
            scale = min(2.5, 3200 / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "media-parser"))
    from media import Media

    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / ("input." + ext)
        path.write_bytes(raw)
        media = Media.inspect(path)
        kind, start, end, *_ = part.split("_")
        if kind == "v":
            return media.image(int(start))
        pcm = media.pcm(int(start), int(end))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            stream.writeframes(pcm.tobytes())
        return buf.getvalue()


if __name__ == "__main__":
    sys.stdout.buffer.write(encode(sys.argv[1], sys.argv[2], sys.stdin.buffer.read()))
