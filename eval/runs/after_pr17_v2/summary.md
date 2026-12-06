# RAGAS 결과 — after_pr17_v2

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 2개 / 답이 없는 질문 0개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.976 | 0.976 | 0.951 |
| answer_relevancy | 생성 | 0.68 | 0.68 | 0.662 |
| context_precision | 검색 | 0.444 | 0.444 | 0.387 |
| context_recall | 검색 | 0.795 | 0.795 | 0.589 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **0/0**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 8.185s (p10 7.29s), 첫 글자(TTFT) 평균 4.565s
- 토큰/질문: 평균 55897, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G13 | detail | 0.9514 | 0.6616 | 0.3873 | 0.5893 |  | getExamSchedule |
| G14 | detail | 1.0 | 0.6984 | 0.5 | 1.0 |  | getExamSchedule |
