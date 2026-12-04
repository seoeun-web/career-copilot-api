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
