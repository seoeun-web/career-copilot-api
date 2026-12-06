> **진단용 run — G13 재측정 결과로 쓰지 않음.** fetch_page를 `sections`로 부른 경로(read_sections)가 #1의 큐넷 공지 처리를 거치지 않아 공지 본문을 못 읽었어요.

# RAGAS 결과 — after_pr1_pr15_sections_bug

판사 `anthropic/claude-haiku-5.5` · 임베딩 `openai/text-embedding-3-small` · 답할 수 있는 질문 2개 / 답이 없는 질문 0개

| 지표 | 구분 | 평균 | 중앙값 | p10 |
|---|---|---|---|---|
| faithfulness | 생성 | 0.931 | 0.931 | 0.863 |
| answer_relevancy | 생성 | 0.31 | 0.31 | 0.218 |
| context_precision | 검색 | 0.5 | 0.5 | 0.5 |
| context_recall | 검색 | 0.572 | 0.572 | 0.145 |

- 판사 호출 실패로 빠진 채점: **0건**
- 답이 없는 질문에서 지어내지 않음: **0/0**
- 도구를 안 부르고 답한 질문: 없음
- 지연: 평균 32.055s (p10 8.06s), 첫 글자(TTFT) 평균 3.905s
- 토큰/질문: 평균 126703, 총비용 0.0 USD

## 질문별 (낮은 점수부터 열어볼 것)

| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |
|---|---|---|---|---|---|---|---|
| G13 | detail | 0.8629 | 0.2182 | 0.5 | 0.1449 |  | getExamSchedule, naver_search, fetch_page |
| G14 | detail | 1.0 | 0.4019 | 0.5 | 1.0 |  | getExamSchedule |
