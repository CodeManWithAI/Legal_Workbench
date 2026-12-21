"""评测器的故障样本只验证统计逻辑，不充当真实解析结果。"""

import json
from copy import deepcopy

import pytest

from tests.parsing_eval import ANSWERS, evaluate, select, speaker_score


@pytest.fixture
def sample():
    manifest = json.loads(ANSWERS.read_text("utf-8"))
    predictions = {
        row["id"]: dict(
            deepcopy(row["expected"]), sha256=row["sha256"], source="automatic"
        )
        for row in select(manifest, "evaluation")
    }
    return manifest, predictions


def test_frozen_counts_and_empty_denominators(sample):
    report = evaluate(*sample)
    assert report["quality_blocked"] and not report["key_gate_blocked"]
    assert "asr_wer" in report["unmeasured_targets"]
    assert report["cases"] == 2 and report["files"] == 2
    assert report["critical_total"] == {"DATE": 1, "AMOUNT": 2, "MESSAGE": 2}
    assert report["metrics"]["critical_miss"] == {"n": 0, "d": 5, "value": 0}
    for name in (
        "ocr_cer",
        "asr_wer",
        "speaker_accuracy",
        "table_precision",
        "replay_success",
    ):
        assert report["metrics"][name]["value"] is None
    assert report["metrics"]["index_per_100_pages_p95_seconds"]["value"] is None


@pytest.mark.parametrize("origin", ["manual", "simulation", "not_run"])
def test_no_credit_for_manual_or_unmeasured(sample, origin):
    manifest, pred = sample
    pred["test-note"]["source"] = origin
    report = evaluate(manifest, pred)
    assert report["quality_blocked"]
    assert report["critical_missed"] == {"DATE": 1, "AMOUNT": 1}
    assert report["metrics"]["parse_success"]["value"] == 0.5
    assert report["untested"] == ["test-note"]


def test_wrong_position_and_omission_are_misses(sample):
    manifest, pred = sample
    pred["test-note"]["critical"][0][0] = "line:1"
    pred["test-chat"]["critical"].pop(0)
    pred["test-chat"]["parts"] = []
    report = evaluate(manifest, pred)
    assert report["critical_missed"] == {"DATE": 1, "MESSAGE": 1}
    assert report["metrics"]["critical_miss"]["value"] == 0.4
    assert ["test-note", "line:2", "DATE", "misplaced"] in report["issues"]
    assert ["test-chat", "unfinished"] in report["issues"]


@pytest.mark.parametrize("field", ["id", "body", "family", "case"])
def test_no_cross_case_leakage_or_duplicate(sample, field):
    manifest, pred = sample
    first, second, _ = manifest["samples"]
    second[field] = first[field]
    if field == "body":
        second["sha256"] = first["sha256"]
    with pytest.raises(ValueError):
        evaluate(manifest, pred)


def test_original_and_output_hashes(sample):
    manifest, pred = sample
    pred["test-note"]["sha256"] = "other"
    with pytest.raises(ValueError):
        evaluate(manifest, pred)
    manifest["samples"][1]["body"] += "!"
    with pytest.raises(ValueError):
        select(manifest, "evaluation")


def test_illegible_fields_must_be_flagged(sample):
    manifest, pred = sample
    expected = manifest["samples"][1]["expected"]
    expected["illegible"] = [["line:4", "DATE"]]
    assert evaluate(manifest, pred)["key_gate_blocked"]
    pred["test-note"]["review"] = expected["illegible"]
    assert not evaluate(manifest, pred)["key_gate_blocked"]
    pred["test-note"]["critical"].append(["line:4", "DATE", "2020年"])
    assert evaluate(manifest, pred)["key_gate_blocked"]


def test_anonymous_one_to_one_assignment():
    gold = [[0, 5, "a"], [5, 10, "b"], [10, 12, "overlap"], [12, 15, "silence"]]
    correct, durations = speaker_score(gold, [[0, 5, "2"], [5, 10, "1"]])
    assert correct == 10
    assert durations == {"speech": 10, "overlap": 2, "silence": 3}
    assert speaker_score(gold, [[0, 10, "1"]])[0] == 5
    with pytest.raises(ValueError):
        speaker_score(gold, [[0, 6, "1"], [3, 10, "2"]])


def test_metric_denominators_and_wrong_boundaries(sample):
    manifest, pred = sample
    manifest["samples"][1]["expected"].update(
        ocr="归还10万",
        words=["归还", "十", "万"],
        split_boundaries=[1, 5],
        table=[["C1", "10"], ["C2", "11"]],
        anchors={"amount": ["p2", "p3"]},
    )
    pred["test-note"].update(
        ocr="归还0万",
        words=["归还", "十", "元"],
        split_boundaries=[1, 4],
        table=[["C1", "10"], ["C3", "11"], ["C1", "10"]],
        anchors={"amount": "p1"},
        index_seconds=10,
        pages=20,
        end_to_end_seconds=90,
    )
    metrics = evaluate(manifest, pred)["metrics"]
    assert metrics["ocr_cer"]["value"] == 1 / 5
    assert metrics["asr_wer"]["value"] == 1 / 3
    assert metrics["table_precision"]["value"] == 1 / 3
    assert metrics["table_recall"]["value"] == 1 / 2
    assert metrics["split_accuracy"]["value"] == 0
    assert metrics["replay_success"]["value"] == 0
    assert metrics["index_per_100_pages_p95_seconds"]["value"] == 50
    assert metrics["end_to_end_p95_seconds"]["value"] == 90
