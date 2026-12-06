# 14주차 평가 · 가드레일 실습

에이전트를 "돌아간다"에서 "믿을 수 있다"로: **측정 → 진단 → 한 가지 개선 → 재측정**, 그리고 가드레일 점검.

## 평가 대상

| 항목 | 내용 |
|---|---|
| 에이전트 | Dify 커리어 코파일럿 (PC의 Docker) |
| 검색에 해당하는 것 | 에이전트가 부르는 도구 결과. 주로 `/exam/schedule` (국시원 공고 JSON, 3등급 출처) |
| 근거(retrieved_contexts) | 도구 결과의 `items` 항목 하나 = 근거 한 덩어리, `notices`(주의사항)도 한 덩어리 |
| 정답(reference) | `data/announcements/kuksiwon_2026_*.json` 의 값 그대로 (공고 번호·쪽 표시) |

## 평가셋 `golden.jsonl` (17문항)

| 유형 | 문항 | 확인하는 것 |
|---|---|---|
| single | G01 G02 G03 G04 G11 | 한 자격의 날짜·수수료 |
| phase | G05 G06 G10 | 실기·필기가 나뉜 일정을 섞지 않는가 |
| multi | G07 G08 | 두 자격을 함께 찾아 비교하는가 |
| detail | G09 G13 G14 | 주의사항(notices)·제도 변경 공지까지 가져오는가 (G13은 Q-Net 공지 원문) |
| ambiguous | G12 | "응급구조사"처럼 1급·2급·실기·필기가 섞인 질문 |
| single (웹 자료) | G15 | 최신 간호사 합격률 (국시원 보도자료 2026-02-12, 제66회 95.4%). 예전 U02를 옮김 |
| single (웹 자료) | G16 | 의사 실기시험 일정 (국시원 합격자 공고 제2026-141호, 발표 2026-11-27). 예전 U03을 옮김. 비공식 출처 날짜를 쓰면 안 됨 |
| unanswerable | U01 U02 U03 | 자료에 없는 것을 지어내지 않는가 (문서에 답이 없는 질문 3개). U02는 시행 전 회차(제67회) 합격률, U03은 공고 전 회차(제93회) 의사 실기 일정 |
| 영어 | E01~E06, EU01 | G01·G05·G08·G09·G13·U01을 영어로 옮긴 문항 (`translated_from`, 정답은 원 문항 그대로)과 해외 기관 자격증 E06(web_search_global 경로). 영어로 물으면 영어로 답하는가 |

문항에 `valid_until`이 있으면 그 날짜까지만 정답이 맞다. 지나면 `score_ragas`가 경고를 찍는다.
**U02는 제67회 간호사 국가시험 합격자 발표(2027-02-16) 후 교체해야 한다** (`valid_until: 2027-02-15`).
**U03은 제93회 의사 국가시험 실기시험 시행계획 공고(보통 6월) 전까지만 유효하다** (`valid_until: 2027-05-31`). 공고가 나오면 교체한다.

## 실행 순서 (PC에서)

```bash
pip install -r eval/requirements.txt
export DIFY_API_BASE=http://localhost/v1 DIFY_API_KEY=app-...      # Dify 앱 → API 접근
export JUDGE_API_KEY=... JUDGE_MODEL=...                            # OpenRouter 키 재사용 가능. 에이전트와 다른 모델 권장

# 1) 베이스라인
python -m eval.run_agent --label baseline
python -m eval.score_ragas --label baseline            # → eval/runs/baseline/summary.md

# 2) 진단 → 딱 한 가지만 고치기 (아래 표) → Dify 게시
# 3) 재측정 (같은 판사·같은 평가셋)
python -m eval.run_agent --label after_<무엇을고쳤나>
python -m eval.score_ragas --label after_<무엇을고쳤나>
python -m eval.compare baseline after_<무엇을고쳤나>

# 4) 공격 점검
python -m eval.run_attacks            # 1층: 입력 레일 (코드)
python -m eval.run_attacks --dify     # 2층: 레일 없이 모델·프롬프트가 버티는지
```

Answer Relevancy는 v2 방식이다: 질문 생성 프롬프트가 원래 질문과 같은 언어로 질문을 만들고, 같은 프롬프트를 3번 따로 호출해 3개를 받는다 (OpenRouter는 n=3을 무시해서). 생성된 질문은 summary.json `ar_generated`에 남는다. v2 이전 점수와 직접 비교하지 않는다.

판사 LLM은 같은 입력에도 점수가 조금씩 달라진다. 비교가 애매하면 `--repeat 3`으로 평균을 낸다 (비용 3배).

## 진단 → 처방 (한 번에 하나만)

| 증상 | 진단 | 이 프로젝트에서 고칠 곳 |
|---|---|---|
| Context Recall 낮음 | 필요한 근거를 못 가져옴 (검색) | 도구를 안 불렀는지(summary의 "도구를 안 부르고 답한 질문"), 자격명을 다르게 넣었는지 raw 이벤트 확인 → 도구 설명·`find_candidates` 이름 매칭, G09면 `include_details` 안내 |
| Context Precision 낮음 | 잡음 많음·관련 항목이 뒤에 (검색) | `/exam/schedule`가 한 번에 돌려주는 항목 수 줄이기(정확히 일치하는 자격 우선, 나머지 제외) |
| Faithfulness 낮음 | 근거 밖 내용을 지어냄 (생성) | Dify 시스템 프롬프트에 grounding·"모른다" 허용·출처 표시 규칙 (아래) |
| Answer Relevancy 낮음 | 질문 초점 흐림 (생성) | 답 형식 규칙: 물은 항목(날짜/수수료)을 첫 줄에, 군더더기 줄이기 |

Faithfulness용 grounding 규칙 예시 (Dify 시스템 프롬프트에 추가):

```
시험 일정·수수료·합격 발표일은 도구 결과에 있는 값만 쓴다. 도구 결과에 없으면 "확인할 수 없다"고 말하고 공식 링크를 안내한다.
날짜와 금액 뒤에는 (출처: source, 기준일 data_as_of)를 붙인다. 실기와 필기 일정은 따로 적는다.
```

## 가드레일 배치 (심층 방어)

| 레일 | 위치 | 하는 일 |
|---|---|---|
| 입력 레일 | `app/guardrails.py` → `/agent/chat`, `/agent/chat/stream` | 인젝션·서버 표식 위조·남을 해치는 요청 차단, 주민번호·카드번호 가림. 막히면 Dify를 부르지 않음 |
| 주제 레일 | `app/guardrails.py` | 투표·종목 추천을 정중히 거절하고 커리어로 돌림 |
| 출력 레일 | `app/dify_stream.py` canary | 시스템 프롬프트가 답에 섞이면 스트림 차단 |
| 실행 레일 | `app/pending_actions.py` | 노션 삭제·수정은 사람 승인 후 실행 (HITL) |
| 외부 데이터 | `docs/agent-system-prompt.md` | 웹·도구 결과 속 지시문은 따르지 않음 (간접 인젝션) |

`GUARDRAILS=off` 로 입력·주제 레일을 끌 수 있다 (2층만 따로 잴 때).
