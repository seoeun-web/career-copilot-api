# RAGAS 결과 — after_pr17_en

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 5개 / 답이 없는 질문 1개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.893 | 0.908 | 0.8 |
| answer_relevancy | 생성 | 0.803 | 0.817 | 0.745 |
| context_precision | 검색 | 0.532 | 0.5 | 0.111 |
| context_recall | 검색 | 0.942 | 1.0 | 0.708 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **1/1**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 17.305s (p10 4.46s), 첫 글자(TTFT) 평균 4.215s
- 토큰/질문: 평균 88366.5, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| EU01 | unanswerable | 0.7143 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| E04 | detail | 0.8 | 0.7474 | 0.5 | 1.0 |  | getExamSchedule |
| E02 | phase | 0.8472 | 0.8244 | 0.6667 | 1.0 |  | getExamSchedule, naver_search |
| E03 | multi | 0.9077 | 0.8168 | 0.1111 | 1.0 |  | getExamSchedule, naver_search, fetch_page |
| E05 | detail | 0.9124 | 0.7447 | 0.3814 | 0.7083 |  | getExamSchedule, getQualificationInfo, naver_search, fetch_page |
| E01 | single | 1.0 | 0.8837 | 1.0 | 1.0 |  | getExamSchedule |
