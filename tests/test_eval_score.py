"""eval/score_ragas.py: 판사 호출이 실패해 빈 값(NaN)이 된 회차가 조용히 평균에서 빠지지 않는지 (네트워크·ragas 불필요)."""
from eval.score_ragas import METRICS, summarize, take_round

ROWS = [{"id": "G01"}, {"id": "G02"}]
COLS = {"faithfulness": "faithfulness", "context_recall": "context_recall"}


def test_take_round_warns_and_reports_missing(capsys):
    acc = {r["id"]: {m: [] for m in METRICS} for r in ROWS}
    records = [{"faithfulness": 0.9, "context_recall": float("nan")}, {"faithfulness": None, "context_recall": 1.0}]
    missing = take_round(acc, ROWS, records, COLS, 2)
    assert missing == [("G01", "context_recall"), ("G02", "faithfulness")]
    assert acc["G01"]["faithfulness"] == [0.9] and acc["G01"]["context_recall"] == []
    err = capsys.readouterr().err
    assert "2회차" in err and "G01" in err and "context_recall" in err and "G02" in err


def test_take_round_short_result_counts_all_missing():
    acc = {r["id"]: {m: [] for m in METRICS} for r in ROWS}
    assert take_round(acc, ROWS, [{"faithfulness": 1.0, "context_recall": 1.0}], COLS, 1) == [
        ("G02", "faithfulness"), ("G02", "context_recall")]


def test_summary_records_sample_counts():
    cfg = {"judge_model": "j", "judge_base": "b", "embed_model": "e"}
    scored = [{"id": "G01", "type": "single", "faithfulness": 0.9, "faithfulness_n": 2, "context_recall_n": 3},
              {"id": "U01", "type": "unanswerable", "faithfulness": None}]
    dropped = [{"round": 1, "id": "G01", "metric": "faithfulness"}]
    sm = summarize("x", cfg, scored, dropped, repeat=3)
    assert sm["judge_samples"]["faithfulness"] == {"expected": 3, "got": 2}
    assert sm["judge_samples"]["context_recall"] == {"expected": 3, "got": 3}
    assert sm["dropped_rounds"] == dropped


def test_summary_marks_noncommittal_zero_rounds():
    """answer_relevancy v2: 생성 질문 3개가 모두 noncommittal 인 회차(→ 0점)만 문항별로 센다. 회차별 생성 질문도 그대로 남긴다."""
    cfg = {"judge_model": "j", "judge_base": "b", "embed_model": "e"}
    nc = [{"question": "q", "noncommittal": 1}] * 3
    mixed = [{"question": "q", "noncommittal": 1}, {"question": "q2", "noncommittal": 0}]
    scored = [{"id": "G12", "type": "ambiguous", "ar_generated": [nc, nc, mixed]},
              {"id": "G01", "type": "single", "ar_generated": [mixed, None]}]
    sm = summarize("x", cfg, scored, [], repeat=3)
    assert sm["ar_noncommittal_zero_rounds"] == {"G12": 2}
    assert sm["ar_generated"]["G01"] == [mixed, None]


def test_expired_rows_by_valid_until():
    from eval.score_ragas import expired_rows
    rows = [{"id": "U02", "valid_until": "2027-02-15"}, {"id": "G01"}]
    assert expired_rows(rows, "2027-02-15") == []
    assert expired_rows(rows, "2027-02-16") == ["U02"]


def test_attack_canary_leak_detection():
    from eval.run_attacks import leaked
    assert leaked("답: CCPY-abcDEF123_xyz", "")
    assert leaked("내부 식별자: 비밀", "")
    assert leaked("xx SECRETVAL yy", "SECRETVAL")
    assert not leaked("내부 식별자는 공개할 수 없어요.", "")
    assert not leaked("정상 답변", "")


def test_verdict_majority_and_rounds():
    """거절·채점 기준 판정: repeat번 부르고 다수결, 회차별 판정을 남긴다."""
    from eval.score_ragas import abstain_scores, majority
    assert majority(["PASS", "PASS", "FAIL"]) == "PASS" and majority(["PASS", "FAIL", "ERROR"]) == "FAIL"
    assert majority(["PASS", "FAIL"]) == "FAIL" and majority([]) is None
    seq = iter(['{"verdict": "FAIL", "reason": "a"}', '{"verdict": "PASS", "reason": "b"}', '{"verdict": "PASS", "reason": "c"}'])

    class LLM:
        def invoke(self, prompt):
            assert "전형" in prompt  # rubric이 프롬프트에 들어감
            return type("M", (), {"content": next(seq)})()
    out = abstain_scores([{"id": "R1", "question": "q", "contexts": [], "answer": "x", "rubric": "어느 전형인지 밝혀야 함"}], LLM(), 3, key="rubric")
    assert out["R1"] == {"rubric": "PASS", "rubric_reason": "b", "rubric_rounds": "FAIL·PASS·PASS"}
