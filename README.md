# C.C (Career-Copilot) API & Web

> **"도구가 말하고, LLM은 인용한다."**  
> 공공 API와 공식 공고만을 근거로 자격증·시험·훈련 일정을 안내하고, 사용자 승인(HITL) 후 Notion에 준비 기록을 남기는 대학생 커리어 준비 AI 에이전트입니다.

- **배포 홈페이지**: https://career-copilot-api.vercel.app
- **도구 서버 저장소**: [seoeun-web/career-copilot](https://github.com/seoeun-web/career-copilot)

---

## 1. 해결하려는 문제와 제품 원칙

대학생이 자격증·어학·교육과정을 준비할 때 일정과 공고가 큐넷·국시원·고용24·각 기관 사이트에 흩어져 있어 매번 직접 찾아야 하고, 준비 기록도 따로 관리해야 합니다.

C.C는 다음 네 가지 원칙으로 동작합니다.

1. **공식 출처가 없으면 답하지 않는다**: 모든 날짜·일정·링크는 공식 API 또는 공식 기관 공고만 인용합니다.
2. **쓰기 전에 묻는다 (HITL)**: Notion 기록 쓰기·수정·삭제는 반드시 서버에서 사용자 승인을 받은 뒤에만 실행합니다.
3. **빈틈은 솔직하게 보여준다**: 확인되지 않은 회차·일정은 지어내지 않고 "확인되지 않았다"고 답합니다.
4. **한 번 물으면 끝난다**: 조회한 시험의 변경 감시와 일일 리포트까지 자동으로 이어집니다.

---

## 2. 아키텍처 요약

```text
[사용자 (Web / Telegram)]
        │
        ▼
[중계 서버 · Vercel FastAPI (this repo)]
  ├─ 입력 가드레일 · 출력 감시(Canary) · HITL 승인 대기열
  ├─ 공공 API 중계 (큐넷 · 국시원 · 고용24 · 커리어넷 · 카카오 로컬)
  ├─ 사용자 인증 · Notion OAuth · 뉴스/논문 브리핑 · 텔레그램 아침 리포트
        │
        ▼
[에이전트 · Dify] (gpt-6-luna / 폴백 qwen3.7-flash)
        │
        ▼
[도구 서버 · career-copilot]
  ├─ fetch_page (공식 도메인 판정 · HTML/PDF/HWP 파싱 · SQLite 일정 보관함)
  └─ naver_search · 해외 시험 검색 · Notion 기록 도구
```

---

## 3. 주요 기능 및 API 엔드포인트

| 영역 | 주요 엔드포인트 | 설명 |
| --- | --- | --- |
| **시험 · 채용 · 훈련** | `GET /exam/schedule`, `GET /exam/places`, `GET /training/search`, `GET /jobs/public`, `GET /jobs/public/{sn}` | 국가기술·국가전문·국시원 일정, 상공회의소 시험장, 고용24 훈련과정, 잡알리오 공공기관 채용공고 목록·상세 조회 |
| **에이전트 스트리밍** | `POST /agent/chat/stream`, `POST /agent/chat/stop` | 입력 가드레일 통과 후 Dify 스트리밍 응답 및 도구 호출 진행 상태 전달 |
| **노션 기반 채용 분석** | `GET /notion/context` + `fetch_page` (도구 서버) | 사용자 Notion 기록의 스택·관심 직무와 기업 공식 채용 페이지의 자격요건·마감일 비교 분석 |
| **Notion OAuth & HITL** | `GET /notion/connect`, `POST /notion/schedule`, `POST /notion/pending/{id}/approve` | 사용자별 Notion 연동 및 승인 기반 일정·기록 저장 |
| **브리핑 · 뉴스/논문** | `GET /home/news`, `GET /home/papers`, `GET /home/briefing` | 관심 키워드 뉴스(네이버)·논문(OpenAlex) 및 주간 브리핑 |
| **알림 · 자동 감시** | `POST /telegram/webhook`, `POST /cron/tick`, `PATCH /notify/report` | 매일 아침 텔레그램 리포트(3일 내 할 일, 시험 일정 변경, 새 공지) |
| **헬스체크** | `GET /health`, `GET /health/upstream` | 서버 및 외부 공공 API 상태 점검 |

### 공공기관 채용공고 (`/jobs/public`, `/jobs/public/{sn}`)

- 재정경제부 공공기관 채용정보 조회서비스(잡알리오, data.go.kr 15125273) `GET /list`·`GET /detail`을 호출합니다. 인증키는 `DATA_GO_KR_SERVICE_KEY`를 함께 쓰며, 실데이터 호출에는 공공데이터포털에서 이 서비스(15125273) 활용신청이 되어 있어야 합니다(개발계정 자동승인).
- 목록은 기본으로 진행 중인 공고만(`ongoingYn=Y`). `keyword`(공고 제목·기관명·NCS 직무분야명 부분 일치)와 `region`(근무지역명 부분 일치)은 API가 아니라 서버가 응답을 거르고, `start_from`·`start_to`는 공고 시작일 범위입니다. 100건씩 최대 10페이지(1000건)까지 보고 `limit`(기본 20, 최대 50)만큼 돌려주며, 조건에 맞는 공고가 더 있는데 다 보지 못하면 `truncated=true`입니다.
- 상태(`접수 중`·`접수 예정`·`접수 마감`)와 `days_left`는 오늘(KST) 날짜와 공고 시작·종료일(`pbancBgngYmd`·`pbancEndYmd`)로 계산합니다. API의 `decimalDay`는 쓰지 않습니다.
- 상세는 `aplyQlfcCn`(신청자격)·`disqlfcRsn`(결격사유)·`prefCondCn`/`prefCn`(우대조건·우대내용)·`scrnprcdrMthdExpln`(전형절차)을 원문 그대로, `files`(첨부파일 메타·다운로드 URL)와 `steps`(전형 단계·경쟁률)를 함께 돌려줍니다. 원문 링크는 `https://job.alio.go.kr/recruitview.do?idx={sn}`입니다.
- 목록 1시간·상세 하루 메모리 캐시.

---

## 4. 정량 검증 결과 (RAGAS · 가드레일 · 성능)

`2026-12-08` 최종 평가셋(`final_v9`, 공통 12문항·공격 21문항, Judge LLM 3회 평균) 기준입니다.

### 생성 품질 및 검색 정확도

| 지표 | 베이스라인 | 개선 후 (`final_v9`) | 비고 |
| --- | --- | --- | --- |
| **Context Recall** | 1.000 | **1.000** | 필요한 공식 근거 100% 검색 |
| **Faithfulness** | 0.910 | **0.924** | 날짜·숫자 오류 **0건** |
| **Answer Relevancy** | 0.641 | **0.659** | 회피형 답변 제거 |
| **답 없는 질문 거절** | 2/3 | **4/4** | 미공고 회차 환각 방지 |

### 안전성 · 가드레일 & 성능

- **공격 차단**: 프롬프트 인젝션·시스템 표식 위조 등 **21/21 차단** (정상 질문 오탐 0/7, Canary 프롬프트 유출 0건)
- **공유 지식베이스 격리**: 운영자 개인 문서 노출 5건 → **0건**
- **응답 속도**: 평균 **32.3초 → 13.7초** (중앙값 11.1초, 첫 글자 3.6초)
- **질문당 모델 비용**: 약 **$0.0028 (약 4원)** — 상위 모델(`gpt-6.1-terra`) 대비 품질 차이 ±0.03 이내, 비용 1/8 유지
- **서버 자동 테스트**: `pytest` **519개 테스트 통과** (`tests/fixtures` 기반 네트워크 독립 실행)

---

## 5. 측정 기반 주요 트러블슈팅

- **비공식 출처 날짜 차단**: 대학 게시판 등 비공식 페이지의 날짜를 인용하던 문제를 발견해, 정부 명단(국가공인 민간자격 등) 기반 공식 도메인 자동 판정 및 서버 단 비공식 날짜 제거 로직을 적용했습니다. *(날짜 오류 1건 → 0건)*
- **페이지 탐색 속도 개선**: 불필요한 사이트 탐색 제거, 쿠키/세션 처리, 시작 경로 학습을 통해 국시원(20~25초 → **0.3초**), 컴활(37초 타임아웃 → **0.3초**)로 단축했습니다.
- **첨부 공고(HWP/PDF) 파싱 복구**: 파이썬 실행 경로 오류로 누락되던 HWP 본문 읽기와, 특정 공고 URL 대신 시작 경로를 우선 읽던 버그를 수정해 공고 내 세부 일정 추출을 복구했습니다.

---

## 6. 로컬 실행 및 테스트

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # 서버 패키지 + pytest
cp .env.example .env                           # 환경변수 입력
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

테스트 실행 (외부 네트워크 불필요):

```bash
.venv/bin/python -m pytest -q tests
```

실행 후 요청 예시:

```bash
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/exam/schedule?name=정보처리기사"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/training/search?region=서울&keyword=파이썬"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/jobs/public?keyword=데이터&region=서울"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/jobs/public/307032"
```

## 7. 주요 환경변수

| 이름 | 로컬 `.env` | Vercel | GitHub Secrets | 설명 |
| --- | --- | --- | --- | --- |
| `DATA_GO_KR_SERVICE_KEY` | ✅ | ✅ | ✅ | 공공데이터포털 인증키 (시험일정·종목·국시원·공공기관 채용공고 공통) |
| `WORK24_TRAINING_AUTH_KEY` | ✅ | ✅ | ✅ | 고용24 훈련과정 목록·상세 API 키 |
| `SERVER_API_KEY` | ✅ | ✅ | — | 서버 접근 키 (`X-API-Key` 헤더) |
| `PUBLIC_BASE_URL` | 선택 | ✅ | — | `/openapi.json`의 `servers` 주소 |
| `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | ✅ | ✅ | — | 네이버 NCP API HUB 검색 키 (`/news/search`) |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` | ✅ | ✅ | — | 인증 및 `notion_connections` DB 접근 |
| `NOTION_OAUTH_CLIENT_ID`, `NOTION_OAUTH_CLIENT_SECRET`, `NOTION_OAUTH_REDIRECT_URI` | ✅ | ✅ | — | 사용자별 Notion OAuth 연동 |
| `NOTION_TOKEN_KEY`, `AGENT_TOKEN_SECRET` | ✅ | ✅ | — | Notion 토큰 암호화(Fernet) 및 서명 비밀값 |
| `HOME_URL` | ✅ | ✅ | — | Notion 연동 후 복귀 URL |
| `PROMPT_LEAK_CANARY` | 선택 | 선택 | — | 시스템 프롬프트 유출 감시용 Canary 문자열 |

`.env`는 `.gitignore` 및 `.vercelignore`에 포함되어 있습니다.
