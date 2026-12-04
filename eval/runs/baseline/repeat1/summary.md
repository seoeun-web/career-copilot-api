# RAGAS 결과 — baseline

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.924 | 1.0 | 0.808 |
| answer_relevancy | 생성 | 0.541 | 0.503 | 0.327 |
| context_precision | 검색 | 0.75 | 1.0 | 0.0 |
| context_recall | 검색 | 1.0 | 1.0 | 1.0 |

- 답이 없는 질문에서 지어내지 않음: **2/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 32.277s (p10 8.96s), 첫 글자(TTFT) 평균 7.181s
- 토큰/질문: 평균 98775.733, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U02 | unanswerable | 0.6 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| G09 | detail | 0.7143 | 0.7618 | 0.5 | 1.0 |  | fetch_page, naver_search |
| U03 | unanswerable | 0.75 | None | None | None | FAIL | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G12 | ambiguous | 0.8077 | 0.3003 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G01 | single | 0.8182 | 0.6668 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G11 | single | 0.8333 | 0.4345 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G06 | phase | 0.9091 | 0.7465 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G02 | single | 1.0 | 0.9503 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G03 | single | 1.0 | 0.353 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G04 | single | 1.0 | 0.4172 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G05 | phase | 1.0 | 0.3502 | 0.5 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G07 | multi | 1.0 | 0.3269 | 0.0 | 1.0 |  | getExamSchedule, naver_search |
| G08 | multi | 1.0 | 0.5711 | 0.0 | 1.0 |  | getExamSchedule, naver_search |
| G10 | phase | 1.0 | 0.6171 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| U01 | unanswerable | None | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
