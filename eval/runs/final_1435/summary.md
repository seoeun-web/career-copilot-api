# RAGAS 결과 — final_1435

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 20개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.908 | 0.94 | 0.742 |
| answer_relevancy | 생성 | 0.691 | 0.699 | 0.585 |
| context_precision | 검색 | 0.689 | 0.833 | 0.0 |
| context_recall | 검색 | 0.961 | 1.0 | 0.625 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **3/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.285s (p10 4.6s), 첫 글자(TTFT) 평균 3.306s
- 토큰/질문: 평균 78034.958, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U02 | unanswerable | 0.6 | None | None | None | PASS | naver_search, getExamSchedule |
| G06 | phase | 0.6667 | 0.6452 | 1.0 | 1.0 |  | getExamSchedule |
| U01 | unanswerable | 0.6667 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G14 | detail | 0.7417 | 0.6588 | 0.5 | 1.0 |  | getExamSchedule |
| G09 | detail | 0.7798 | 0.749 | 0.5 | 1.0 |  | getExamSchedule |
| U03 | unanswerable | 0.7857 | None | None | None | FAIL | getExamSchedule, fetch_page, naver_search |
| E03 | multi | 0.7886 | 0.817 | 0.0 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 0.8418 | 0.5808 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E04 | detail | 0.8447 | 0.6998 | 0.5 | 1.0 |  | getExamSchedule |
| E02 | phase | 0.8519 | 0.7754 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E05 | detail | 0.8886 | 0.719 | 0.3873 | 0.625 |  | getExamSchedule |
| G10 | phase | 0.8963 | 0.6054 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| E01 | single | 0.9333 | 0.9076 | 1.0 | 1.0 |  | getExamSchedule |
| G13 | detail | 0.9463 | 0.6702 | 0.3873 | 0.5893 |  | getExamSchedule |
| G08 | multi | 0.9762 | 0.5881 | 0.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| EU01 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G01 | single | 1.0 | 0.6976 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.7469 | 1.0 | 1.0 |  | getExamSchedule |
| G03 | single | 1.0 | 0.7213 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.5848 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.7083 | 0.6667 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G07 | multi | 1.0 | 0.5996 | 0.5 | 1.0 |  | getExamSchedule |
| G11 | single | 1.0 | 0.7224 | 1.0 | 1.0 |  | getExamSchedule |
| G15 | single | 1.0 | 0.6145 | 0.3333 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
