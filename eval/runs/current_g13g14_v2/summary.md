# RAGAS 결과 — current_g13g14_v2

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 2개 / 답이 없는 질문 0개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.799 | 0.799 | 0.599 |
| answer_relevancy | 생성 | 0.683 | 0.683 | 0.632 |
| context_precision | 검색 | 0.375 | 0.375 | 0.25 |
| context_recall | 검색 | 0.619 | 0.619 | 0.238 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **0/0**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 18.735s (p10 8.95s), 첫 글자(TTFT) 평균 9.27s
- 토큰/질문: 평균 83902, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G13 | detail | 0.5988 | 0.632 | 0.25 | 0.2381 |  | getQualificationInfo, naver_search, fetch_page |
| G14 | detail | 1.0 | 0.7349 | 0.5 | 1.0 |  | getExamSchedule |
