# RAGAS 결과 — after_pr17_full

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.881 | 0.866 | 0.806 |
| answer_relevancy | 생성 | 0.546 | 0.569 | 0.31 |
| context_precision | 검색 | 0.764 | 1.0 | 0.167 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **3/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 14.829s (p10 4.97s), 첫 글자(TTFT) 평균 2.765s
- 토큰/질문: 평균 80440.267, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U03 | unanswerable | 0.5 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| U01 | unanswerable | 0.6667 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G06 | phase | 0.754 | 0.7738 | 1.0 | 1.0 |  | getExamSchedule |
| U02 | unanswerable | 0.8 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| G12 | ambiguous | 0.8056 | 0.0 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G09 | detail | 0.8227 | 0.6038 | 0.5 | 1.0 |  | getExamSchedule |
| G05 | phase | 0.8283 | 0.5732 | 0.1667 | 1.0 |  | getExamSchedule, naver_search |
| G04 | single | 0.8472 | 0.4801 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G07 | multi | 0.8492 | 0.3281 | 0.1667 | 1.0 |  | getExamSchedule |
| G08 | multi | 0.8824 | 0.5638 | 0.3333 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G01 | single | 0.9167 | 0.7821 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 0.9333 | 0.9846 | 1.0 | 1.0 |  | getExamSchedule |
| G11 | single | 0.9333 | 0.539 | 1.0 | 1.0 |  | getExamSchedule |
| G03 | single | 1.0 | 0.6102 | 1.0 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.31 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
