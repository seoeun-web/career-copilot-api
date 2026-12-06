# RAGAS 결과 — after_pr17_r2_v2

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 1개 / 답이 없는 질문 0개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.865 | 0.865 | 0.865 |
| answer_relevancy | 생성 | 0.662 | 0.662 | 0.662 |
| context_precision | 검색 | 0.333 | 0.333 | 0.333 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **0/0**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 11.29s (p10 11.29s), 첫 글자(TTFT) 평균 2.69s
- 토큰/질문: 평균 101544, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G13 | detail | 0.8651 | 0.6621 | 0.3333 | 1.0 |  | getExamSchedule, fetch_page |
