# 커리어 코칭 공공 API 중계 서버

Dify 에이전트가 커스텀 도구(OpenAPI)로 호출하는 FastAPI 서버입니다. 공공 API를 호출하고, 필터링·날짜 계산·접수 상태 판단까지 서버에서 끝낸 JSON을 돌려줍니다.

| 엔드포인트 | 상태 |
|---|---|
| `GET /exam/schedule` | 구현됨 (국가기술자격·국가전문자격·국시원) |
| `GET /training/search` | 구현됨 (고용24 국민내일배움카드 훈련과정 목록·상세) |
| `GET /jobs/public` | 구현됨 (재정경제부 공공기관 채용정보 조회서비스·잡알리오 목록) |
| `GET /jobs/public/{sn}` | 구현됨 (공공기관 채용공고 상세: 자격요건·전형절차·전형단계·첨부파일) |

## 실행

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # 서버 패키지 + pytest
cp .env.example .env        # 키 입력
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

호출 예시:

```bash
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/exam/schedule?name=정보처리기사"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/training/search?region=서울&keyword=파이썬"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/jobs/public?keyword=데이터&region=서울"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/jobs/public/307032"
```

테스트: `.venv/bin/python -m pytest -q tests` (tests/fixtures 의 실제 응답 원본 사용, 네트워크 불필요)

## 환경변수

키는 코드·이미지·저장소에 넣지 않고 환경변수에서만 읽습니다. 로컬은 `.env`, 배포는 Vercel 환경변수, 일일 점검은 GitHub Secrets.

| 이름 | 로컬 `.env` | Vercel 환경변수 | GitHub Secrets | 설명 |
|---|---|---|---|---|
| `DATA_GO_KR_SERVICE_KEY` | ✅ | ✅ | ✅ | 공공데이터포털 인증키 (16진수 64자리). 시험일정·종목 목록·국시원·공공기관 채용공고 공통 |
| `WORK24_TRAINING_AUTH_KEY` | ✅ | ✅ | ✅ | 고용24 훈련과정 목록·상세 API 키 |
| `SERVER_API_KEY` | ✅ | ✅ | — | 이 서버 접근 키. 요청 헤더 `X-API-Key`. 없으면 모든 요청이 503 |
| `PUBLIC_BASE_URL` | 터널 쓸 때 | ✅ | — | `/openapi.json`의 `servers` 주소. 예: `https://career-copilot-api.vercel.app` |
| `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | ✅ | ✅ | — | 네이버 **NCP API HUB** 검색 Application 키 (developers.naver.com 키 아님). `/news/search`용 |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | ✅ | ✅ | — | 홈페이지 로그인 확인. anon 키는 브라우저에 줘도 되는 공개 키 |
| `SUPABASE_SERVICE_ROLE_KEY` | ✅ | ✅ | — | 서버 전용(RLS 우회). 브라우저·Dify에 절대 넣지 않음. `notion_connections`는 이 키로만 접근 |
| `NOTION_OAUTH_CLIENT_ID`, `NOTION_OAUTH_CLIENT_SECRET` | ✅ | ✅ | — | 노션 **공개 통합**(OAuth) 값. 사용자별 노션 연결 `/notion/connect` |
| `NOTION_OAUTH_REDIRECT_URI` | ✅ | ✅ | — | 노션에 등록한 Redirect URI와 똑같이: `https://career-copilot-api.vercel.app/notion/callback` |
| `NOTION_TOKEN_KEY` | ✅ | ✅ | — | 사용자 노션 토큰 암호화 키(Fernet). 바꾸면 모든 사용자가 노션을 다시 연결해야 함 |
| `AGENT_TOKEN_SECRET` | ✅ | ✅ | — | 노션 연결 state·Dify용 사용자 토큰 서명 비밀값 (임의의 긴 문자열) |
| `HOME_URL` | ✅ | ✅ | — | 노션 연결 후 돌아갈 홈페이지 주소 (`?notion=connected|cancelled|error`가 붙음) |
| `PROMPT_LEAK_CANARY` | 선택 | 선택 | — | 시스템 프롬프트 유출 감시용 표식 문자열. 설정법은 [`docs/agent-system-prompt.md`](docs/agent-system-prompt.md) 참고. 안 넣으면 감시가 꺼짐 |

`.env`는 `.gitignore`·`.vercelignore`에 포함되어 있습니다.

## 데이터 출처

| 구분 | API | 조회 키 | 비고 |
|---|---|---|---|
| 국가기술자격 | `B490007/qualExamSchd/getQualExamSchdList` | `jmCd` | 응답에 종목코드가 없어 종목별로 호출. 한 페이지 최대 50건. 같은 회차 2줄 = 정기/추가(빈자리) 필기 접수 |
| 국가전문자격 | `InquiryTestDatesNationalProfessionalQualificationSVC/getList` | `seriesCd` | 계열 단위 일정. 1차/2차는 `description`에서 파싱 |
| 국시원 | `api.odcloud.kr/api/15061941/v1/uddi:…` | 전체 조회 후 필터 | 2026-06-02 기준 데이터. 이후 공고 회차 없음 |
| 자격명 → 코드 | `InquiryListNationalQualifcationSVC/getList` | — | 613개 종목. 실패 시 `config/qualifications.json` 사용 |
| 공공기관 채용공고 | `1051000/recruitment/list` · `1051000/recruitment/detail` | `ongoingYn`·`sn` 등 | data.go.kr 15125273 (잡알리오). 목록은 `result` 객체 배열, 상세는 `files`·`steps` 포함 |

- 캐시: 시험일정·종목 목록은 자정(Asia/Seoul)까지 메모리 캐시
- 외부 호출: 타임아웃 10초, 실패 시 1회 재시도. 오류는 타임아웃/인증 오류/서버 오류로 구분해 `reason`에 표시
- 응답에 없는 값은 `null`로 둡니다.
- 서버 재시작: 메모리 캐시만 비워지고 다음 요청 때 다시 채웁니다. `config/qualifications.json`은 이미지에 포함된 사본을 쓰며, 디스크에 쓰지 못해도(재시작으로 사라지거나 읽기 전용이어도) API 결과로 그대로 동작합니다.

훈련과정 (`/training/search`):
- 목록 API에서 훈련유형(기본 C0061 국민내일배움카드 + C0054 국가기간전략산업직종, `config/training_types.json`. 요청 `training_types`로 변경 가능)·시·도·키워드·개강일로 먼저 거르고, 서버에서 모집 중(개강일이 내일 이후, 모집기간 필드 없음)·잔여석·훈련기간으로 다시 거른다.
- 훈련유형은 `config/training_types.json`의 `types`에 있는 확인된 코드(C0031, C0054, C0055, C0061, C0102, C0104, C0105)만 허용한다. 그 외 코드는 API가 무시하고 전체 결과를 주므로 `invalid_input`으로 거부한다.
- 안전장치: 같은 개강일 범위에서 유형 필터를 넣은 건수와 뺀 건수가 같으면 필터가 무시된 것으로 보고 `api_error` + 로그.
- 남은 과정 중 개강일이 이른 15개만 상세 API를 호출(동시 5개, 하루 캐시)해 수업 방식을 확인한다. `offline_only=true`면 대면이 limit개 찰 때까지 최대 45개.
- 상세 호출이 실패한 과정은 빼지 않고 수업 방식 "확인 불가"로 표시한다.
- 정렬: 대면 → 혼합 → 확인 불가 → 원격, 같은 방식 안에서는 개강일 순.
- 인원: `capacity`=정원, `confirmed_count`=수강확정 인원, `seats_left_estimate`=정원-확정 (확정 전 신청자가 있으면 실제 남은 자리는 더 적음)
- 담당자 이메일/전화는 응답에만 넣고 로그·fixture에는 남기지 않는다.

공공기관 채용공고 (`/jobs/public`, `/jobs/public/{sn}`):
- 재정경제부 공공기관 채용정보 조회서비스(잡알리오, data.go.kr 15125273) `GET /list`·`GET /detail`을 호출한다.
- 목록은 기본으로 진행 중인 공고만(`ongoingYn=Y`). `keyword`(공고 제목·기관명·NCS 직무분야명 부분 일치, 공백·대소문자 무시)와 `region`(근무지역명 부분 일치)은 API가 아니라 서버가 응답 기준으로 거른다. `start_from`·`start_to`는 공고 시작일 범위다.
- 목록은 100건씩 최대 10페이지(1000건)까지 확인하고 `limit`(기본 20, 최대 50)만큼 돌려준다. 조건(keyword·region)에 맞는 공고가 limit보다 더 있을 수 있는데 전체를 다 보지 못하면 `truncated=true`.
- 상태(`접수 중`·`접수 예정`·`접수 마감`)와 `days_left`는 오늘(KST) 날짜와 공고 시작·종료일(`pbancBgngYmd`·`pbancEndYmd`)로 계산한다. API의 `decimalDay`는 쓰지 않는다.
- 상세는 `aplyQlfcCn`(신청자격)·`disqlfcRsn`(결격사유)·`prefCondCn`/`prefCn`(우대조건·우대내용)·`scrnprcdrMthdExpln`(전형절차)을 원문 그대로, `files`(첨부파일 메타·다운로드 URL)와 `steps`(전형 단계·경쟁률)를 함께 돌려준다.
- 응답의 성공 `resultCode`는 실제로 200(명세상 0도 성공). swagger는 배열 항목을 `item`·`file` 키로 한 겹 감싼다고 적지만 실제 응답은 감싸지 않아 둘 다 받는다.
- 목록 1시간·상세 하루 메모리 캐시. `srcUrl`(기관 페이지)은 http(s) 주소만 남기고, 원문 링크는 `https://job.alio.go.kr/recruitview.do?idx={sn}`을 쓴다.
- 실데이터 호출에는 공공데이터포털에서 이 서비스(15125273) 활용신청이 되어 있어야 한다(개발계정 자동승인).

설정 파일:
- `config/qualifications.json`: 종목 목록 캐시 (API 성공 시 자동 갱신)
- `config/exam_categories.json`: 자격명 → 출처 매핑 (국시원 직종, 수동 보정용)
- `config/rules.json`: 판단 기준값
  - `unsplit_max_days`: 정기·추가 접수가 합쳐진 기간을 정기 접수로 볼 최대 일수 (기본 7, 양 끝 포함)
  - `pro_grade_specific_series`: 급수·분야별 일정이 다른 국가전문자격 계열. 종목이 하나로 특정되면 해당 종목에 있는 단계만 보여줌
- `config/regions.json`: 시·도 → 고용24 지역 코드와 별칭 (광주·전남은 통합 코드 12)
- `config/training_types.json`: 기본 조회 훈련유형 목록과 확인된 유형 코드
- `config/training_methods.json`: 훈련방법코드 → 대면/혼합/원격. 코드 수정 없이 추가 가능 (source: official/observed)
- `data/announcements/`: 연간 공고문 정리본 (3등급). 형식과 절차는 `CLAUDE.md` 참고. 원본 PDF는 `data/announcements/raw/{기관}/{연도}/`

fixture 갱신: `.venv/bin/python scripts/fetch_fixtures.py` (키는 마스킹되어 저장)

헬스체크: `GET /health` (키 없음, 외부 호출 없음), `GET /health/upstream` (키 필요, 공공 API 실제 호출). 둘 다 Dify 스키마에는 나오지 않습니다.

## 관심 키워드 뉴스 `GET /news/search`

- 네이버 뉴스 검색(NCP API HUB `search/v1/news`)을 분류별 검색어(`키워드 + 분류 단어`)로 관련도순 50건씩 받아 서버에서 거른다:
  최근 `days`일, 네이버 연예·스포츠 모음 제외, **제목**에 키워드(띄어쓰기 무시), 제목·요약에 분류 단어 중 하나, 같은 원문 링크·비슷한 제목(≥0.85) 제거, 최신순.
- 응답 항목은 제목·원문 링크·언론사(도메인 기준, `config/news_categories.json`의 `press_names`)·발행 시각·짧은 요약(120자)만. 본문은 받지도 저장하지도 않음.
- 분류는 `config/news_categories.json`의 `categories` (기술·정책·최근 트렌드). 항목을 더하면 분류가 늘어난다.
- 키워드·분류·기간별 1시간 메모리 캐시 (Vercel은 인스턴스마다 따로라 캐시가 안 맞을 수 있음).
- 정책 분류용 무료 정부 출처는 2026-11 현재 없음 (정책브리핑 RSS 중단, 공공데이터포털 정책뉴스 API 폐기) → `gov_sources` 자리만 둠.

## 배포 (Vercel 무료 플랜, GitHub 저장소 연결)

FastAPI를 Vercel Python 런타임으로 실행합니다. 별도 진입 파일 없이 `app/main.py`의 `app`을 Vercel이 자동으로 찾습니다.

관련 파일:
- `vercel.json`: 함수 리전을 서울(`icn1`)로 지정 (무료 플랜은 리전 1개 선택 가능, 기본은 미국 `iad1`)
- `.python-version`: Python 3.14 (Vercel 지원 3.12~3.14)
- `requirements.txt`: 서버 패키지만 (Vercel이 설치). 테스트용 pytest는 `requirements-dev.txt`
- `.vercelignore`: tests·docs·scripts 등은 함수 번들에서 제외

Vercel에서 달라지는 점:
- **파일 쓰기는 `/tmp`만 가능.** 종목 목록 갱신본은 `/tmp`에 쓰고, 저장소의 `config/qualifications.json`은 읽기 전용 기본값으로만 씁니다.
- **메모리 캐시와 `/tmp`는 요청 사이에 남아 있지 않을 수 있습니다** (인스턴스 교체·재시작). 그래도 매번 공공 API를 다시 부르거나 기본값을 써서 같은 결과를 냅니다. 대신 캐시가 없으면 조금 느려집니다.
- **실행 시간 제한:** 무료 플랜은 함수당 최대 300초입니다. 캐시 없는 상태로 잰 `/training/search`(상세 15건 포함)는 1~3초였고, 모든 외부 호출이 타임아웃(10초 × 재시도)으로 끝나는 최악의 경우도 300초 안에 끝납니다. 더 줄이려면 `config/rules.json`의 `training_detail_top_n`(기본 15)·`training_detail_max`(기본 45)를 낮추세요.

### 단계별 배포

1. 올리기 전 확인 (로컬)
   ```bash
   .venv/bin/python -m pytest -q tests          # test_no_secrets 포함, 전부 통과해야 함
   git status                                   # .env 가 목록에 없는지 확인
   git push                                     # GitHub 저장소에 최신 코드 반영
   ```
2. https://vercel.com 에 GitHub 계정으로 로그인 (Hobby 플랜)
3. **Add New… → Project** → GitHub 저장소 목록에서 이 저장소 **Import**
   - 비공개 저장소가 안 보이면 "Adjust GitHub App Permissions"에서 이 저장소 접근 허용
   - Framework Preset: **FastAPI** (자동 인식. 안 되면 Other), Root Directory: `./`, Build/Output 설정은 비워 둠
4. 같은 화면의 **Environment Variables**에 4개 입력 (Production 체크)
   - `DATA_GO_KR_SERVICE_KEY`, `WORK24_TRAINING_AUTH_KEY`
   - `SERVER_API_KEY`: 임의의 긴 문자열 (예: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - `PUBLIC_BASE_URL`: 아직 주소를 모르면 비워 두고 6번에서 입력
5. **Deploy** → 완료되면 `https://career-copilot-api.vercel.app` 주소가 나옵니다
6. Project → Settings → Environment Variables에서 `PUBLIC_BASE_URL` = `https://career-copilot-api.vercel.app` 입력 → Deployments → 최신 배포 ⋯ → **Redeploy** (환경변수는 다시 배포해야 반영)
7. 리전 확인: Project → Settings → Functions → Function Region이 **Seoul (icn1)** 인지 확인
8. 동작 확인
   ```bash
   curl https://career-copilot-api.vercel.app/health                 # {"status":"ok"}
   curl -s https://career-copilot-api.vercel.app/openapi.json | python3 -c "import json,sys; print(json.load(sys.stdin)['servers'])"
   BASE_URL=https://career-copilot-api.vercel.app SERVER_API_KEY=<값> .venv/bin/python scripts/check_deployed.py
   ```
   `check_deployed.py`는 배포된 서버(서울 리전) 안에서 6개 공공 API를 실제로 호출한 결과를 보여줍니다. ❌가 있으면 그 API를 배포 환경에서 부를 수 없는 것입니다.
9. 아래 "Dify 등록"에서 스키마 URL을 `https://career-copilot-api.vercel.app/openapi.json`으로 바꿔 등록

이후에는 GitHub `main`에 push할 때마다 자동으로 다시 배포됩니다. 다른 브랜치에 push하면 미리보기 주소로 배포됩니다.

## 공공 API 일일 점검 (GitHub Actions)

`.github/workflows/healthcheck.yml`이 매일 09:00(KST)에 6개 API를 실제로 호출합니다 (GitHub 러너도 해외라 해외 접속 여부도 함께 확인됩니다).

- 점검: 국가기술자격 시험일정, 종목 목록, 국가전문자격 시행일정, 국시원, 고용24 목록(유형 필터 무시 여부 포함)·상세
- 국시원 데이터 기준일(`app/sources.py`의 `KUKSIWON_AS_OF`)이 6개월을 넘으면 경고. 단 `data/announcements/`에 더 최신 국시원 공고문 JSON이 있으면 공고문 기준일로 판단
- 실패하면 `[헬스체크 실패] 공공 API 응답 이상`, 경고만 있으면 `[헬스체크 경고] 국시원 데이터 기준일 오래됨` 이슈를 만듭니다. 같은 제목의 열린 이슈가 있으면 댓글을 답니다.
- 설정: GitHub 저장소 → Settings → Secrets and variables → Actions → `DATA_GO_KR_SERVICE_KEY`, `WORK24_TRAINING_AUTH_KEY` 등록. 키는 출력하지 않고, 오류 메시지에 섞여도 `***`로 가립니다.
- 수동 실행: Actions 탭 → 공공 API 헬스체크 → Run workflow. 로컬: `.venv/bin/python -m app.healthcheck` (환경변수에 키 필요)

## 시행계획 공고 주간 감시 (GitHub Actions)

`.github/workflows/announce-watch.yml`이 매주 월요일 10:00(KST)에 기관별 게시판을 확인합니다. AI API는 쓰지 않습니다 (pyhwp·pdfplumber). 기관별 차이는 `app/announce_adapters.py`의 어댑터에, 추출·저장·PR 만들기는 `app/announce_watch.py`에 있습니다.

| 어댑터 키 | 기관 | 대상 |
|---|---|---|
| `kuksiwon` | 국시원 | 보건의료인국가시험 시행계획 |
| `qnet_L66` | 큐넷(국가전문자격) | 청소년지도사 1·2·3급 |
| `qnet_L67` | 큐넷(국가전문자격) | 청소년상담사 1·2·3급 |
| `kywa` | 한국청소년활동진흥원 | 2027년부터 청소년지도사 2급 시행 공고 |

- 새 공고(`data/announcements/processed/<어댑터 키>.json`에 없는 글)마다 본 공고문 첨부를 받습니다. 일정 표는 본 공고문(HWP 우선)에서, 주의사항·연락처 문장은 PDF(없으면 HWP)에서 읽습니다.
- **추출 성공** → 브랜치 `announce/<어댑터 키>-<글번호>`에 `data/announcements/<어댑터 키>_<연도>_n<글번호>.json`과 처리 기록을 커밋하고 PR을 엽니다. 자동으로 채우는 것:
  - 일정·응시수수료(`fee`·`fee_raw`)·추가(빈자리) 접수·별첨 목록(`notices.attachments`)
  - 핵심 주의사항(`notices.key_points`): 폐지·변경·신분증·입실·응시 불가 등이 들어간 문장을 **원문 그대로** 복사합니다(요약 없음). `source`에 공고 번호·쪽·위치, `"extracted_by": "auto"`. 직종·단계(`applies_to`·`phase`)는 null로 둡니다.
  - 연락처(`notices.contacts`): 기관 대표번호만. 개인 휴대폰·이메일로 보이는 줄은 넣지 않고 PR 본문에 따로 적습니다.
  PR 본문에는 원문과 추출 값을 나란히 놓은 표가 들어갑니다. **병합해야 서버에 반영됩니다.**
- **형식이 다르거나 날짜가 이상함** → `[<기관> 공고] <글번호> 자동 추출 실패` 이슈 (예: 청소년상담사 일정 표는 PDF·HWP 모두 칸이 안정적으로 읽히지 않아 이슈로 옵니다). 사람이 CLAUDE.md 3등급 절차로 정리한 뒤 처리 기록에 글번호를 추가하세요 (정리하지 않을 공고도 추가하면 다시 알리지 않습니다).
- 이미 PR이나 이슈가 있는 공고는 다시 만들지 않습니다. PR을 닫으면(병합 안 함) 그 공고는 자동으로 다시 시도하지 않습니다.
- 한 기관 게시판이 실패해도 다른 기관은 계속 처리하고, 마지막에 워크플로를 실패시켜 `[공고 감시 실패]` 이슈를 엽니다. 인증서 오류면 제목에 **"인증서 갱신 필요"**가 붙습니다 (KYWA 중간 인증서 관리는 `app/certs/README.md`).
- 설정: 저장소 Settings → Actions → General → Workflow permissions에서 **"Allow GitHub Actions to create and approve pull requests"** 체크. 키는 필요 없습니다.
- 수동 실행: Actions 탭 → 시행계획 공고 감시 → Run workflow. 로컬: `pip install -r requirements-watch.txt` 후 `python -m app.announce_watch scan`

## 1년 운영 체크리스트

| 시기 | 할 일 | 어디서 |
|---|---|---|
| 매주 | 공고 PR이 오면 일정·`key_points`·연락처를 원문과 나란히 대조하고, 틀린 줄은 고치거나 지운 뒤 병합. 직종·단계(`applies_to`·`phase`)도 필요하면 지정. 실패 이슈가 오면 수동 정리 후 `processed/<어댑터 키>.json`에 추가 | GitHub Pull requests / Issues |
| 매주 | 헬스체크 이슈 확인. 실패면 키 만료·API 변경, 경고면 국시원 기준일 확인 | GitHub Issues (`[헬스체크 …]`) |
| 매년 5~6월 | 공공데이터포털 국시원 시험일정(15061941)에 새 데이터셋이 올라왔는지 확인 → `app/sources.py`의 `KUKSIWON_URL`·`KUKSIWON_AS_OF` 갱신 (2023-05-26, 2024-05-21, 2025-05-09, 2026-06-02에 올라옴) | [Swagger](https://infuser.odcloud.kr/oas/docs?namespace=15061941/v1) |
| 매년 7월 | 국시원 하반기·다음 해 상반기 시행계획(PBT·CBT) 공고 PR이 왔는지 확인. 없으면 감시 워크플로 로그 확인 | Actions 탭 |
| 매년 11~12월 | 큐넷 다음 해 국가기술·국가전문자격 시행일정이 API에 올라왔는지 확인 (`/exam/schedule`을 year 없이 조회해 다음 해 1회차가 나오는지) | 배포 서버 또는 [큐넷](https://www.q-net.or.kr) |
| 매년 | 공공데이터포털 API 키 활용기간 만료일 확인 후 연장 신청 (만료되면 헬스체크가 인증 오류로 실패) | 공공데이터포털 마이페이지 |

## 로컬 서버를 임시 터널로 공개해 Dify에서 테스트하기 (cloudflared)

배포 전에 로컬 서버를 Dify(클라우드)에 연결해 보는 방법입니다. 임시 터널 주소는 실행할 때마다 바뀌고, 계정 없이 쓸 수 있습니다.

1. cloudflared 설치 (한 번만)
   ```bash
   sudo pacman -S cloudflared        # Arch 계열
   # 다른 OS: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
   ```
2. `.env`에 `SERVER_API_KEY`가 있는지 확인 (없으면 터널로 들어온 모든 요청이 503)
3. 터미널 1 — 터널 열기 (서버보다 먼저 실행해 주소를 받습니다)
   ```bash
   cloudflared tunnel --url http://localhost:8000
   ```
   출력에 나오는 `https://<임의 단어>.trycloudflare.com` 주소를 복사합니다.
4. 터미널 2 — 그 주소를 `PUBLIC_BASE_URL`로 넣고 서버 실행
   ```bash
   PUBLIC_BASE_URL=https://<임의 단어>.trycloudflare.com .venv/bin/uvicorn app.main:app --port 8000
   ```
   `PUBLIC_BASE_URL`은 서버 시작 시 한 번 읽으므로, 터널 주소가 바뀌면 서버도 다시 시작해야 합니다.
   (`.env`의 `PUBLIC_BASE_URL`보다 명령줄 값이 우선합니다.)
5. 확인
   ```bash
   curl -s https://<임의 단어>.trycloudflare.com/openapi.json | python3 -c "import json,sys; print(json.load(sys.stdin)['servers'])"
   # → [{'url': 'https://<임의 단어>.trycloudflare.com'}]
   ```
6. 아래 "Dify 등록"에서 스키마 URL로 `https://<임의 단어>.trycloudflare.com/openapi.json`을 사용
7. 테스트가 끝나면 두 터미널 모두 Ctrl+C로 종료 (터널이 열려 있는 동안 서버가 인터넷에 공개됩니다. `X-API-Key`가 없으면 401)

참고: `PUBLIC_BASE_URL`이 없으면 `/openapi.json`에 `servers`가 빠져 Dify가 호출 주소를 알 수 없습니다.

## Dify 등록

1. Dify → 도구 → 커스텀 도구 만들기
2. 스키마: `https://career-copilot-api.vercel.app/openapi.json` URL로 가져오기 (또는 JSON 붙여넣기)
3. 인증 방법: API Key → 헤더 / 키 이름 `X-API-Key` / 값은 `SERVER_API_KEY`
4. 도구 테스트에서 `name=정보처리기사`로 호출해 `status: ok` 확인
5. 에이전트 프롬프트에 "시험 날짜와 접수 상태는 도구 결과를 그대로 쓰고, `reason`과 `data_as_of`를 함께 안내"를 넣는 것을 권장
6. 안전 규칙(웹 내용의 지시문 무시, 노션 쓰기 전 확인, 무관한 요청 거절 등)은 [`docs/agent-system-prompt.md`](docs/agent-system-prompt.md)를 시스템 프롬프트 칸에 붙여넣기
