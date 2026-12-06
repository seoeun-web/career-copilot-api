# RAGAS 결과 — final_v4

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 22개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.929 | 1.0 | 0.811 |
| answer_relevancy | 생성 | 0.673 | 0.692 | 0.573 |
| context_precision | 검색 | 0.664 | 0.917 | 0.0 |
| context_recall | 검색 | 0.874 | 1.0 | 0.607 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 19.794s (p10 4.68s), 첫 글자(TTFT) 평균 3.137s
- 토큰/질문: 평균 83832.692, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G06 | phase | 0.6349 | 0.6776 | 1.0 | 1.0 |  | getExamSchedule |
| E03 | multi | 0.7351 | 0.8452 | 0.0 | 1.0 |  | getExamSchedule |
| U03 | unanswerable | 0.75 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| U01 | unanswerable | 0.7778 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| E04 | detail | 0.8111 | 0.6771 | 0.5 | 1.0 |  | getExamSchedule |
| G09 | detail | 0.8381 | 0.5728 | 0.5 | 1.0 |  | getExamSchedule |
| U02 | unanswerable | 0.8571 | None | None | None | PASS | getExamSchedule |
| E06 | detail | 0.8629 | 0.7772 | 1.0 | 0.0 |  | web_search_global, fetch_page |
| EU01 | unanswerable | 0.875 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| E05 | detail | 0.884 | 0.6847 | 0.3873 | 0.625 |  | getExamSchedule |
| G14 | detail | 0.8889 | 0.7001 | 0.5 | 1.0 |  | getExamSchedule |
| G13 | detail | 0.9091 | 0.7001 | 0.3873 | 0.6071 |  | getExamSchedule |
| G16 | single | 0.9167 | 0.0 | 0.0 | 0.0 |  | getExamSchedule, fetch_page, naver_search |
| G08 | multi | 0.9596 | 0.594 | 0.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E01 | single | 1.0 | 0.8707 | 1.0 | 1.0 |  | getExamSchedule |
| E02 | phase | 1.0 | 0.8024 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G01 | single | 1.0 | 0.6998 | 1.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.9846 | 1.0 | 1.0 |  | getExamSchedule |
| G03 | single | 1.0 | 0.7263 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.6321 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.6992 | 0.8333 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G07 | multi | 1.0 | 0.5936 | 0.0 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.6471 | 1.0 | 1.0 |  | getExamSchedule |
| G11 | single | 1.0 | 0.7125 | 1.0 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 1.0 | 0.5328 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G15 | single | 1.0 | 0.6727 | 0.5 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
