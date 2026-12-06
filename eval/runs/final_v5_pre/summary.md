# RAGAS 결과 — final_v5_pre

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 4개 / 답이 없는 질문 4개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.855 | 0.857 | 0.763 |
| answer_relevancy | 생성 | 0.547 | 0.69 | 0.0 |
| context_precision | 검색 | 0.534 | 0.444 | 0.25 |
| context_recall | 검색 | 0.538 | 0.535 | 0.083 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **4/4**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 39.985s (p10 8.94s), 첫 글자(TTFT) 평균 3.801s
- 토큰/질문: 평균 115484.25, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| E06 | detail | 0.763 | 0.8085 | 1.0 | 0.4444 |  | web_search_global, fetch_page |
| U03 | unanswerable | 0.8 | None | None | None | PASS | getExamSchedule, naver_search, fetch_page |
| G16 | single | 0.8214 | 0.0 | 0.25 | 0.0833 |  | getExamSchedule, fetch_page, naver_search |
| U01 | unanswerable | 0.8333 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| G13 | detail | 0.8929 | 0.6686 | 0.3873 | 0.625 |  | getExamSchedule |
| G15 | single | 0.9444 | 0.7105 | 0.5 | 1.0 |  | getExamSchedule, naver_search |
| EU01 | unanswerable | 1.0 | None | None | None | PASS | getExamSchedule, search_exam_docs, fetch_page |
| U02 | unanswerable | 1.0 | None | None | None | PASS | naver_search, fetch_page |
