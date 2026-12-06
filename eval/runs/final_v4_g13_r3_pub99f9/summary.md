# RAGAS 결과 — final_v4_g13_r3

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 1개 / 답이 없는 질문 0개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.926 | 0.926 | 0.926 |
| answer_relevancy | 생성 | 0.659 | 0.659 | 0.659 |
| context_precision | 검색 | 0.25 | 0.25 | 0.25 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **0/0**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 20.24s (p10 20.24s), 첫 글자(TTFT) 평균 2.66s
- 토큰/질문: 평균 129485, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G13 | detail | 0.9257 | 0.6593 | 0.25 | 1.0 |  | getExamSchedule, google_search, fetch_page |
