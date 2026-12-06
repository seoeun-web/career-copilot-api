> **진단용 run — G13 재측정 결과로 쓰지 않음.** fetch_page를 `sections`로 부른 경로(read_sections)가 #1의 큐넷 공지 처리를 거치지 않아 공지 본문을 못 읽었어요.

# G13 재측정: current_g13g14 → after_pr1_pr15_sections_bug

- 조건: career-copilot #1(fetch_page 큐넷 공지) 서버 재시작(2026-12-06 11:26 KST) + fetch-page 도구 스키마 재가져오기(11:31) + #15 규칙이 들어간 Dify 게시본(11:33)
- 판사 anthropic/claude-haiku-5.5, --repeat 3, 빠진 채점 **0건** (지표마다 6/6). 채점 기준·정답 데이터 변경 없음
- 표본: 문항당 답 1개 × 판사 3회. 답 자체가 실행마다 달라지는 흔들림은 반영되지 않아요

| 문항 | 지표 | 이전 (current_g13g14) | 이번 (after_pr1_pr15_sections_bug) | 차이 |
|---|---|---|---|---|
| G13 | faithfulness | 0.521 | 0.863 | +0.342 |
| G13 | answer_relevancy | 0.690 | 0.218 | -0.472 ⚠️ 0.05 이상 하락 |
| G13 | context_precision | 0.250 | 0.500 | +0.250 |
| G13 | context_recall | 0.159 | 0.145 | -0.014 |
| G14 | faithfulness | 1.000 | 1.000 | +0.000 |
| G14 | answer_relevancy | 0.577 | 0.402 | -0.175 ⚠️ 0.05 이상 하락 |
| G14 | context_precision | 0.500 | 0.500 | +0.000 |
| G14 | context_recall | 1.000 | 1.000 | +0.000 |
