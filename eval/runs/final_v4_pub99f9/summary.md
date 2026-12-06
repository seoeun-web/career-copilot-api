# RAGAS 결과 — final_v4

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 21개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.893 | 0.906 | 0.788 |
| answer_relevancy | 생성 | 0.629 | 0.696 | 0.575 |
| context_precision | 검색 | 0.636 | 0.5 | 0.083 |
| context_recall | 검색 | 0.895 | 1.0 | 0.607 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 15.165s (p10 4.53s), 첫 글자(TTFT) 평균 3.136s
- 토큰/질문: 평균 86126.68, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U03 | unanswerable | 0.3333 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| U01 | unanswerable | 0.5714 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G06 | phase | 0.6349 | 0.6901 | 1.0 | 1.0 |  | getExamSchedule |
| EU01 | unanswerable | 0.7273 | None | None | None | PASS | getExamSchedule, fetch_page, search_exam_docs |
| E01 | single | 0.7833 | 0.8771 | 1.0 | 1.0 |  | getExamSchedule |
| E04 | detail | 0.7876 | 0.7344 | 0.5 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 0.798 | 0.5986 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G02 | single | 0.8 | 0.6311 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| E03 | multi | 0.8168 | 0.834 | 0.0 | 1.0 |  | getExamSchedule, naver_search |
| G09 | detail | 0.8191 | 0.7146 | 0.5 | 1.0 |  | getExamSchedule |
| G01 | single | 0.8333 | 0.7289 | 1.0 | 1.0 |  | getExamSchedule |
| G16 | single | 0.8333 | 0.0 | 0.0 | 0.0 |  | getExamSchedule, fetch_page, naver_search |
| U02 | unanswerable | 0.8333 | None | None | None | PASS | getExamSchedule |
| G11 | single | 0.875 | 0.6964 | 1.0 | 1.0 |  | getExamSchedule |
| G08 | multi | 0.9063 | 0.5848 | 0.1667 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G15 | single | 0.9333 | 0.0 | 0.0833 | 0.5556 |  | getExamSchedule, naver_search, fetch_page |
| G13 | detail | 0.9339 | 0.628 | 0.3873 | 0.6071 |  | getExamSchedule |
| E02 | phase | 1.0 | 0.7972 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E05 | detail | 1.0 | 0.7195 | 0.3873 | 0.625 |  | getExamSchedule |
| G03 | single | 1.0 | 0.7068 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.6017 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.755 | 0.5 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G07 | multi | 1.0 | 0.5749 | 0.3333 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.6197 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G14 | detail | 1.0 | 0.7072 | 0.5 | 1.0 |  | getExamSchedule |
