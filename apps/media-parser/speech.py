"""本地语音识别及单份材料内的匿名标签，不持久化声纹。"""

import itertools
import math

import numpy as np
import sherpa_onnx as onnx
from media import RATE, TOOLS, MediaError

VAD = TOOLS / "silero_vad.onnx"
SEGMENTATION = TOOLS / "speaker.onnx"
EMBEDDING = TOOLS / "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
ASR = TOOLS / "asr.onnx"
VOCAB = TOOLS / "tokens.txt"
MS = RATE // 1000
MAX_SEGMENT_MS = 25_000


def is_silent(pcm):
    # 过低、有失真的信号另行提示，不把可疑片段当作空白。
    return int(pcm.max()) < 4 and int(pcm.min()) > -4


def signal_warnings(pcm):
    """以 20ms 窗口检测削顶、过低音量及持续强背景声等线索。"""
    if len(pcm) < 320:
        return []
    warnings = []
    windows = pcm[: len(pcm) // 320 * 320].reshape(-1, 320)
    power = np.concatenate(
        [
            np.mean(np.square(part, dtype=np.float32), axis=1)
            for part in np.array_split(windows, max(1, len(windows) // 1000))
        ]
    )
    low, high = np.percentile(power, [10, 99])
    if high < 120**2:
        warnings.append("QUIET_AUDIO")
    if low > high * 0.16 or np.count_nonzero(pcm >= 32760) > len(pcm) // 100:
        warnings.append("BACKGROUND_NOISE")
    return warnings


def activity(pcm):
    if not VAD.exists():
        raise MediaError("VAD_UNAVAILABLE")
    config = onnx.VadModelConfig()
    config.sample_rate = RATE
    config.silero_vad.model = str(VAD)
    config.silero_vad.min_silence_duration = 0.42
    config.silero_vad.min_speech_duration = 0.16
    config.silero_vad.max_speech_duration = MAX_SEGMENT_MS / 1000
    config.silero_vad.threshold = 0.45
    detector = onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
    spans = []
    # 检测器可为相邻窗口引入重复静音边界，取半开区间的并集，限制单段长度。
    for i in range(0, len(pcm), RATE):
        detector.accept_waveform(pcm[i : i + RATE].astype(np.float32) / 32768)
        if i + RATE >= len(pcm):
            detector.flush()
        while not detector.empty():
            part = detector.front
            start = max(spans[-1][1] if spans else 0, part.start // MS)
            end = min(len(pcm) // MS, math.ceil((part.start + len(part.samples)) / MS))
            if end > start:
                spans.append((start, end))
            detector.pop()
    return spans


def diarize(pcm):
    if not SEGMENTATION.exists() or not EMBEDDING.exists():
        raise MediaError("SPEAKER_UNKNOWN")
    config = onnx.OfflineSpeakerDiarizationConfig(
        segmentation=onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(SEGMENTATION)
            ),
            num_threads=2,
        ),
        embedding=onnx.SpeakerEmbeddingExtractorConfig(
            model=str(EMBEDDING), num_threads=2
        ),
        clustering=onnx.FastClusteringConfig(num_clusters=-1, threshold=0.55),
        min_duration_on=0.20,
        min_duration_off=0.30,
    )
    if not config.validate():
        raise MediaError("SPEAKER_UNKNOWN")
    engine = onnx.OfflineSpeakerDiarization(config)
    result = engine.process(pcm.astype(np.float32) / 32768)
    identifiers = {}
    return [
        (
            round(t.start * 1000),
            round(t.end * 1000),
            identifiers.setdefault(t.speaker, len(identifiers) + 1),
        )
        for t in result.sort_by_start_time()
    ]


def label_ranges(spans, turns):
    """按真实说话人切换拆段。不重复拼接交叠的语音；混合片段不作身份归属。"""
    cursor = 0
    for left, right in spans:
        start = max(left, cursor)
        if start >= right:
            continue
        active = [
            (max(a, start), min(b, right), speaker)
            for a, b, speaker in turns
            if a < right and b > start and min(b, right) - max(a, start) >= 80
        ]
        cuts = [start]
        for prev, nxt in itertools.pairwise(active):
            if prev[2] == nxt[2]:
                continue
            cut = (prev[1] + nxt[0]) // 2
            if cut - cuts[-1] >= 420 and right - cut >= 420:
                cuts.append(cut)
        cuts.append(right)
        for lo, hi in itertools.pairwise(cuts):
            while lo < hi:
                end = min(hi, lo + MAX_SEGMENT_MS)
                covered = [
                    (min(b, end) - max(a, lo), spk)
                    for a, b, spk in active
                    if min(b, end) - max(a, lo) >= 80
                ]
                mixed = len({spk for _, spk in covered}) > 1
                speaker = 0
                if (
                    not mixed
                    and covered
                    and sum(n for n, _ in covered) >= 0.45 * (end - lo)
                ):
                    speaker = covered[0][1]
                yield lo, end, speaker, mixed
                lo = cursor = end


def transcribe(pcm):
    if not ASR.exists() or not VOCAB.exists():
        raise MediaError("ASR_UNAVAILABLE")
    model = onnx.OfflineRecognizer.from_sense_voice(
        model=str(ASR),
        tokens=str(VOCAB),
        num_threads=2,
        language="auto",
        use_itn=True,
        provider="cpu",
    )
    stream = model.create_stream()
    stream.accept_waveform(RATE, pcm.astype(np.float32) / 32768)
    model.decode_stream(stream)
    result = stream.result
    text = result.text.strip()
    if not text:
        raise MediaError("ASR_EMPTY")
    lang = getattr(result, "lang", "").strip("<|>")
    return text, lang


def merge_activity(spans, turns, duration):
    """融合语音活动与说话人边界，避免句首轻声被单个检测器截掉。"""
    ranges = []
    events = list(spans) + [(left, right) for left, right, _ in turns]
    for start, end in sorted(events):
        start, end = max(0, start - 140), min(duration, end + 100)
        if end <= start:
            continue
        if ranges and start <= ranges[-1][1]:
            ranges[-1] = (ranges[-1][0], max(end, ranges[-1][1]))
        else:
            ranges.append((start, end))
    return ranges
