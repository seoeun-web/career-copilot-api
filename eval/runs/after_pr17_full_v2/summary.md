# RAGAS 결과 — after_pr17_full_v2

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.89 | 0.879 | 0.782 |
| answer_relevancy | 생성 | 0.597 | 0.658 | 0.56 |
| context_precision | 검색 | 0.806 | 1.0 | 0.333 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **3/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 14.829s (p10 4.97s), 첫 글자(TTFT) 평균 2.765s
- 토큰/질문: 평균 80440.267, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U02 | unanswerable | 0.4 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| U03 | unanswerable | 0.5 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| U01 | unanswerable | 0.6667 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G12 | ambiguous | 0.7778 | 0.0 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G06 | phase | 0.7825 | 0.751 | 1.0 | 1.0 |  | getExamSchedule |
| G07 | multi | 0.8 | 0.5668 | 0.3333 | 1.0 |  | getExamSchedule |
| G09 | detail | 0.8283 | 0.654 | 0.5 | 1.0 |  | getExamSchedule |
| G05 | phase | 0.8535 | 0.6902 | 0.8333 | 1.0 |  | getExamSchedule, naver_search |
| G04 | single | 0.875 | 0.5605 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G08 | multi | 0.8824 | 0.572 | 0.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G03 | single | 0.9524 | 0.7217 | 1.0 | 1.0 |  | getExamSchedule |
| G01 | single | 0.9583 | 0.6807 | 1.0 | 1.0 |  | getExamSchedule |
| G11 | single | 0.9697 | 0.7048 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.6625 | 1.0 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.6043 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
