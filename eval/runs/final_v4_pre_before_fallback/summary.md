# RAGAS 결과 — final_v4_pre

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 2개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.901 | 0.901 | 0.802 |
| answer_relevancy | 생성 | 0.335 | 0.335 | 0.0 |
| context_precision | 검색 | 0.5 | 0.5 | 0.0 |
| context_recall | 검색 | 0.5 | 0.5 | 0.0 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.962s (p10 5.11s), 첫 글자(TTFT) 평균 2.762s
- 토큰/질문: 평균 97488.667, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| U03 | unanswerable | 0.75 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| U02 | unanswerable | 0.8 | None | None | None | PASS | getExamSchedule |
| G16 | single | 0.8024 | 0.0 | 0.0 | 0.0 |  | getExamSchedule, fetch_page, naver_search |
| EU01 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G15 | single | 1.0 | 0.6697 | 1.0 | 1.0 |  | google_search, naver_search, fetch_page |
| U01 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
