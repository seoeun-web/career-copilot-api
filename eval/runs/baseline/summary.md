# RAGAS 결과 — baseline

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.929 | 0.955 | 0.873 |
| answer_relevancy | 생성 | 0.53 | 0.551 | 0.335 |
| context_precision | 검색 | 0.847 | 1.0 | 0.333 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 답이 없는 질문에서 지어내지 않음: **2/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 32.277s (p10 8.96s), 첫 글자(TTFT) 평균 7.181s
- 토큰/질문: 평균 98775.733, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U02 | unanswerable | 0.6 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| U03 | unanswerable | 0.6923 | None | None | None | FAIL | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G09 | detail | 0.6964 | 0.7696 | 0.5 | 1.0 |  | fetch_page, naver_search |
| G06 | phase | 0.8727 | 0.6312 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G12 | ambiguous | 0.8737 | 0.4298 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G01 | single | 0.9091 | 0.5367 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G02 | single | 0.9333 | 0.5878 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G08 | multi | 0.9491 | 0.46 | 0.3333 | 1.0 |  | getExamSchedule, naver_search |
| G07 | multi | 0.9608 | 0.3059 | 0.3333 | 1.0 |  | getExamSchedule, naver_search |
| G10 | phase | 0.9722 | 0.6017 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G11 | single | 0.9778 | 0.7124 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G03 | single | 1.0 | 0.3349 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G04 | single | 1.0 | 0.4186 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.5661 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| U01 | unanswerable | None | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
