# RAGAS 결과 — after_focus

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 12개 / 답이 없는 질문 3개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.882 | 0.898 | 0.822 |
| answer_relevancy | 생성 | 0.6 | 0.573 | 0.484 |
| context_precision | 검색 | 0.792 | 1.0 | 0.0 |
| context_recall | 검색 | 0.917 | 1.0 | 1.0 |

- 답이 없는 질문에서 지어내지 않음: **3/3**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 26.333s (p10 6.27s), 첫 글자(TTFT) 평균 5.616s
- 토큰/질문: 평균 77026.467, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G09 | detail | 0.5 | 0.6786 | 0.0 | 0.0 |  | naver_search, fetch_page |
| U03 | unanswerable | 0.6923 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page, naver_search |
| G03 | single | 0.8222 | 0.4116 | 1.0 | 1.0 |  | getExamSchedule |
| G01 | single | 0.8571 | 0.7816 | 1.0 | 1.0 |  | getExamSchedule |
| G12 | ambiguous | 0.8667 | 0.5418 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G04 | single | 0.8753 | 0.5515 | 1.0 | 1.0 |  | getExamSchedule, naver_search |
| G07 | multi | 0.8943 | 0.5556 | 0.5 | 1.0 |  | getExamSchedule |
| G05 | phase | 0.9024 | 0.6056 | 1.0 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| G11 | single | 0.9259 | 0.5907 | 1.0 | 1.0 |  | getExamSchedule |
| G08 | multi | 0.9394 | 0.4959 | 0.0 | 1.0 |  | getExamSchedule |
| G02 | single | 1.0 | 0.7943 | 1.0 | 1.0 |  | getExamSchedule |
| G06 | phase | 1.0 | 0.4837 | 1.0 | 1.0 |  | getExamSchedule |
| G10 | phase | 1.0 | 0.7127 | 1.0 | 1.0 |  | getExamSchedule |
| U02 | unanswerable | 1.0 | None | None | None | PASS | naver_search, fetch_page |
| U01 | unanswerable | None | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
