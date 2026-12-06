# 진단용 run (after_pr1_pr15_sections_bug)

G13 재측정 결과로 쓰지 않아요. 2026-12-06에 career-copilot #1 + #15를 반영한 뒤 돌렸지만,
에이전트가 상세 URL(ARTL_SEQ=5265924)을 `sections=["변경","응시자격","검정과목"]`로 불렀고
read_sections 경로에는 #1의 큐넷 공지 처리가 없어 본문을 못 읽었어요 ("본문에서 찾지 못한 제목").
원인 진단 기록으로만 남겨요. 채점: 판사 anthropic/claude-haiku-5.5, --repeat 3, 빠진 채점 0건.
