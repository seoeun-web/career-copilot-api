# RAGAS 결과 — after_g09

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.919 | 0.918 | 0.833 |
| answer_relevancy | 생성 | 0.612 | 0.645 | 0.395 |
| context_precision | 검색 | 0.806 | 1.0 | 0.167 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 답이 없는 질문에서 지어내지 않음: **3/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.277s (p10 4.8s), 첫 글자(TTFT) 평균 3.475s
- 토큰/질문: 평균 76512.067, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G06 | phase | 0.7825 | 0.7788 | 1.0 | 1.0 |  | getExamSchedule |
| G01 | single | 0.8333 | 0.6551 | 1.0 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 0.8371 | 0.6693 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G09 | detail | 0.8881 | 0.7892 | 0.5 | 1.0 |  | getExamSchedule |
| G10 | phase | 0.8993 | 0.6946 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| U03 | unanswerable | 0.9 | None | None | None | PASS | getExamSchedule, fetch_page, naver_search |
| G07 | multi | 0.903 | 0.3954 | 0.1667 | 1.0 |  | getExamSchedule |
| G08 | multi | 0.9331 | 0.5584 | 0.0 | 1.0 |  | getExamSchedule |
| G11 | single | 0.9524 | 0.6343 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.6827 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G03 | single | 1.0 | 0.3594 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.6074 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.5135 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| U02 | unanswerable | 1.0 | None | None | None | PASS | naver_search |
| U01 | unanswerable | None | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
