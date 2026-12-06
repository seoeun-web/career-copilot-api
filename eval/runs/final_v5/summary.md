# RAGAS 결과 — final_v5

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 22개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.897 | 0.954 | 0.794 |
| answer_relevancy | 생성 | 0.662 | 0.691 | 0.584 |
| context_precision | 검색 | 0.607 | 0.5 | 0.0 |
| context_recall | 검색 | 0.907 | 1.0 | 0.625 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.411s (p10 4.88s), 첫 글자(TTFT) 평균 3.262s
- 토큰/질문: 평균 80310.462, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G06 | phase | 0.5476 | 0.6896 | 1.0 | 1.0 |  | getExamSchedule, notion_user_context |
| G16 | single | 0.5926 | 0.0 | 0.25 | 0.0 |  | getExamSchedule, fetch_page, naver_search |
| U03 | unanswerable | 0.7143 | None | None | None | PASS | getExamSchedule, search_exam_docs |
| E03 | multi | 0.7936 | 0.8215 | 0.0 | 1.0 |  | getExamSchedule, naver_search |
| G03 | single | 0.7936 | 0.7241 | 1.0 | 1.0 |  | getExamSchedule |
| U01 | unanswerable | 0.8 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G13 | detail | 0.8111 | 0.6607 | 0.3333 | 1.0 |  | getExamSchedule, fetch_page |
| G09 | detail | 0.8222 | 0.6054 | 0.5 | 1.0 |  | getExamSchedule |
| E02 | phase | 0.8311 | 0.8098 | 0.3333 | 1.0 |  | getExamSchedule, naver_search |
| E06 | detail | 0.8381 | 0.7917 | 0.8889 | 0.3333 |  | web_search_global, fetch_page |
| G14 | detail | 0.9056 | 0.6198 | 0.5 | 1.0 |  | getExamSchedule |
| E04 | detail | 0.9333 | 0.7677 | 0.5 | 1.0 |  | getExamSchedule |
| E05 | detail | 0.9524 | 0.705 | 0.3873 | 0.625 |  | getExamSchedule |
| G08 | multi | 0.9554 | 0.5842 | 0.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G05 | phase | 0.9667 | 0.7528 | 0.3333 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E01 | single | 1.0 | 0.879 | 1.0 | 1.0 |  | getExamSchedule |
| EU01 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, search_exam_docs |
| G01 | single | 1.0 | 0.732 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.7089 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.5975 | 1.0 | 1.0 |  | getExamSchedule |
| G07 | multi | 1.0 | 0.481 | 0.0 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.6763 | 1.0 | 1.0 |  | getExamSchedule |
| G11 | single | 1.0 | 0.6926 | 1.0 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 1.0 | 0.6041 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G15 | single | 1.0 | 0.6676 | 0.3333 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| U02 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, naver_search |
