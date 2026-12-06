# RAGAS 결과 — final_v3

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 21개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.865 | 0.897 | 0.691 |
| answer_relevancy | 생성 | 0.656 | 0.695 | 0.513 |
| context_precision | 검색 | 0.643 | 0.5 | 0.167 |
| context_recall | 검색 | 0.929 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 16.183s (p10 4.98s), 첫 글자(TTFT) 평균 4.112s
- 토큰/질문: 평균 85635.04, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G16 | single | 0.3444 | 0.5109 | 0.3333 | 0.0 |  | getExamSchedule, naver_search, fetch_page |
| U02 | unanswerable | 0.5 | None | None | None | PASS | naver_search, fetch_page |
| G06 | phase | 0.6222 | 0.6486 | 1.0 | 1.0 |  | getExamSchedule |
| G01 | single | 0.6905 | 0.7317 | 1.0 | 1.0 |  | getExamSchedule |
| G09 | detail | 0.6984 | 0.6644 | 0.5 | 1.0 |  | getExamSchedule |
| E01 | single | 0.8412 | 0.8608 | 1.0 | 1.0 |  | getExamSchedule |
| E03 | multi | 0.8593 | 0.815 | 0.0 | 1.0 |  | getExamSchedule |
| G15 | single | 0.8667 | 0.0 | 0.0 | 0.5 |  | ddgo_search, naver_search, fetch_page |
| G03 | single | 0.8677 | 0.7343 | 1.0 | 1.0 |  | getExamSchedule |
| G08 | multi | 0.8733 | 0.5733 | 0.1667 | 1.0 |  | getExamSchedule, naver_search |
| U01 | unanswerable | 0.875 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| E04 | detail | 0.8771 | 0.6947 | 0.5 | 1.0 |  | getExamSchedule |
| U03 | unanswerable | 0.8889 | None | None | None | PASS | getExamSchedule, fetch_page, search_exam_docs, naver_search |
| G11 | single | 0.8968 | 0.7284 | 1.0 | 1.0 |  | getExamSchedule |
| E05 | detail | 0.902 | 0.8086 | 0.3333 | 1.0 |  | getExamSchedule, fetch_page |
| EU01 | unanswerable | 0.9091 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G12 | ambiguous | 0.9275 | 0.6325 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G14 | detail | 0.938 | 0.7627 | 0.5 | 1.0 |  | getExamSchedule |
| G05 | phase | 0.963 | 0.7157 | 0.5 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E02 | phase | 1.0 | 0.8108 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G02 | single | 1.0 | 0.7184 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.6183 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G07 | multi | 1.0 | 0.5127 | 0.3333 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.5995 | 1.0 | 1.0 |  | getExamSchedule |
| G13 | detail | 1.0 | 0.6298 | 0.3333 | 1.0 |  | getExamSchedule, fetch_page |
