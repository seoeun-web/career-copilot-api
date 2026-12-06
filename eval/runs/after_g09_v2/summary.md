# RAGAS 결과 — after_g09_v2

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.895 | 0.912 | 0.744 |
| answer_relevancy | 생성 | 0.658 | 0.652 | 0.586 |
| context_precision | 검색 | 0.819 | 1.0 | 0.167 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **3/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.277s (p10 4.8s), 첫 글자(TTFT) 평균 3.475s
- 토큰/질문: 평균 76512.067, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G06 | phase | 0.7429 | 0.6414 | 1.0 | 1.0 |  | getExamSchedule |
| G09 | detail | 0.7436 | 0.6169 | 0.5 | 1.0 |  | getExamSchedule |
| U03 | unanswerable | 0.75 | None | None | None | PASS | getExamSchedule, fetch_page, naver_search |
| G12 | ambiguous | 0.8037 | 0.6633 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G01 | single | 0.8333 | 0.7032 | 1.0 | 1.0 |  | getExamSchedule |
| U01 | unanswerable | 0.875 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G07 | multi | 0.8857 | 0.5855 | 0.1667 | 1.0 |  | getExamSchedule |
| G10 | phase | 0.8889 | 0.5991 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G08 | multi | 0.9345 | 0.5854 | 0.1667 | 1.0 |  | getExamSchedule |
| G11 | single | 0.9444 | 0.7194 | 1.0 | 1.0 |  | getExamSchedule |
| G05 | phase | 0.963 | 0.7801 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G02 | single | 1.0 | 0.6899 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G03 | single | 1.0 | 0.7099 | 1.0 | 1.0 |  | getExamSchedule |
| G04 | single | 1.0 | 0.6018 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| U02 | unanswerable | 1.0 | None | None | None | PASS | naver_search |
