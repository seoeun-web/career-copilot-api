---
title: Career Copilot API
emoji: 📅
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# 커리어 코칭 공공 API 중계 서버

Dify 에이전트가 커스텀 도구(OpenAPI)로 호출하는 FastAPI 서버입니다. 공공 API를 호출하고, 필터링·날짜 계산·접수 상태 판단까지 서버에서 끝낸 JSON을 돌려줍니다.

| 엔드포인트 | 상태 |
|---|---|
| `GET /exam/schedule` | 구현됨 (국가기술자격·국가전문자격·국시원) |
| `GET /training/search` | 구현됨 (고용24 국민내일배움카드 훈련과정 목록·상세) |

## 실행

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # 키 입력
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

(맨 위 `---` 블록은 Hugging Face Spaces 설정입니다. 지우지 마세요.)

호출 예시:

```bash
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/exam/schedule?name=정보처리기사"
curl -H "X-API-Key: <SERVER_API_KEY 값>" "http://localhost:8000/training/search?region=서울&keyword=파이썬"
```

테스트: `.venv/bin/python -m pytest -q tests` (tests/fixtures 의 실제 응답 원본 사용, 네트워크 불필요)

## 환경변수

키는 코드·이미지·저장소에 넣지 않고 환경변수에서만 읽습니다. 로컬은 `.env`, 배포는 Space Secrets, 일일 점검은 GitHub Secrets.

| 이름 | 로컬 `.env` | HF Space Secrets | GitHub Secrets | 설명 |
|---|---|---|---|---|
| `DATA_GO_KR_SERVICE_KEY` | ✅ | ✅ | ✅ | 공공데이터포털 인증키 (16진수 64자리). 시험일정·종목 목록·국시원 공통 |
| `WORK24_TRAINING_AUTH_KEY` | ✅ | ✅ | ✅ | 고용24 훈련과정 목록·상세 API 키 |
| `SERVER_API_KEY` | ✅ | ✅ | — | 이 서버 접근 키. 요청 헤더 `X-API-Key`. 없으면 모든 요청이 503 |
| `PUBLIC_BASE_URL` | 터널 쓸 때 | ✅ (Variables) | — | `/openapi.json`의 `servers` 주소. 예: `https://<아이디>-<스페이스>.hf.space` |

`.env`는 `.gitignore`·`.dockerignore`에 포함되어 있습니다.

## 데이터 출처

| 구분 | API | 조회 키 | 비고 |
|---|---|---|---|
| 국가기술자격 | `B490007/qualExamSchd/getQualExamSchdList` | `jmCd` | 응답에 종목코드가 없어 종목별로 호출. 한 페이지 최대 50건. 같은 회차 2줄 = 정기/추가(빈자리) 필기 접수 |
| 국가전문자격 | `InquiryTestDatesNationalProfessionalQualificationSVC/getList` | `seriesCd` | 계열 단위 일정. 1차/2차는 `description`에서 파싱 |
| 국시원 | `api.odcloud.kr/api/15061941/v1/uddi:…` | 전체 조회 후 필터 | 2026-06-02 기준 데이터. 이후 공고 회차 없음 |
| 자격명 → 코드 | `InquiryListNationalQualifcationSVC/getList` | — | 613개 종목. 실패 시 `config/qualifications.json` 사용 |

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

## 배포 (Hugging Face Spaces, 무료)

Docker 기반 공개 Space에 올립니다. 공개 Space는 **올린 파일이 모두 공개**되지만 Secrets 값은 공개되지 않고, API는 `X-API-Key` 없이는 401입니다.
(비공개 Space는 호출에 HF 토큰 헤더가 필요한데, Dify 커스텀 도구는 인증 헤더를 하나만 보낼 수 있어 `X-API-Key`와 함께 쓸 수 없습니다.)

1. 올리기 전 확인 (로컬)
   ```bash
   .venv/bin/python -m pytest -q tests          # test_no_secrets 포함, 전부 통과해야 함
   docker build -t career-api . && docker run --rm -p 7860:7860 -e SERVER_API_KEY=test career-api
   curl http://localhost:7860/health            # {"status":"ok"}
   ```
2. https://huggingface.co/new-space 에서 Space 만들기
   - SDK: **Docker** → Blank, Hardware: CPU basic (무료), Visibility: **Public**
3. Space → Settings → **Variables and secrets**
   - New secret: `DATA_GO_KR_SERVICE_KEY`, `WORK24_TRAINING_AUTH_KEY`, `SERVER_API_KEY` (임의의 긴 문자열. 예: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - New variable: `PUBLIC_BASE_URL` = `https://<아이디>-<스페이스>.hf.space` (Space 화면 ⋮ → Embed this Space에서 주소 확인)
4. 코드 올리기 — 서버에 필요한 파일만 Space 저장소로 복사합니다 (docs·tests·scripts는 올리지 않음)
   ```bash
   git clone https://huggingface.co/spaces/<아이디>/<스페이스> ../hf-space   # 비밀번호 대신 HF 토큰(write) 입력
   cp -r Dockerfile .dockerignore requirements.txt README.md app config data ../hf-space/
   cd ../hf-space && git add . && git status    # .env가 목록에 없는지 확인
   git commit -m "deploy" && git push
   ```
   push하면 Space가 자동으로 빌드합니다 (Logs 탭에서 진행 확인, 몇 분 소요).
5. 동작 확인
   ```bash
   curl https://<아이디>-<스페이스>.hf.space/health
   SPACE_URL=https://<아이디>-<스페이스>.hf.space SERVER_API_KEY=<값> .venv/bin/python scripts/check_deployed.py
   ```
   `check_deployed.py`는 Space(해외 리전) 안에서 6개 공공 API를 실제로 호출한 결과를 보여줍니다. ❌가 있으면 그 API가 해외 접속을 막는 것일 수 있습니다.
6. 아래 "Dify 등록"에서 스키마 URL을 `https://<아이디>-<스페이스>.hf.space/openapi.json`으로 바꿔 등록
7. 코드를 고친 뒤에는 4번의 `cp`부터 다시 하면 됩니다. Secrets를 바꾸면 Space가 재시작됩니다.

참고: 무료 Space는 48시간 동안 요청이 없으면 잠듭니다. 잠든 뒤 첫 호출은 깨어나는 데 시간이 걸려 Dify에서 타임아웃이 날 수 있으니, 그때는 다시 호출하세요.

## 공공 API 일일 점검 (GitHub Actions)

`.github/workflows/healthcheck.yml`이 매일 09:00(KST)에 6개 API를 실제로 호출합니다 (GitHub 러너도 해외라 해외 접속 여부도 함께 확인됩니다).

- 점검: 국가기술자격 시험일정, 종목 목록, 국가전문자격 시행일정, 국시원, 고용24 목록(유형 필터 무시 여부 포함)·상세
- 국시원 데이터 기준일(`app/sources.py`의 `KUKSIWON_AS_OF`)이 6개월을 넘으면 경고
- 실패하면 `[헬스체크 실패] 공공 API 응답 이상`, 경고만 있으면 `[헬스체크 경고] 국시원 데이터 기준일 오래됨` 이슈를 만듭니다. 같은 제목의 열린 이슈가 있으면 댓글을 답니다.
- 설정: GitHub 저장소 → Settings → Secrets and variables → Actions → `DATA_GO_KR_SERVICE_KEY`, `WORK24_TRAINING_AUTH_KEY` 등록. 키는 출력하지 않고, 오류 메시지에 섞여도 `***`로 가립니다.
- 수동 실행: Actions 탭 → 공공 API 헬스체크 → Run workflow. 로컬: `.venv/bin/python -m app.healthcheck` (환경변수에 키 필요)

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
2. 스키마: `https://<아이디>-<스페이스>.hf.space/openapi.json` URL로 가져오기 (또는 JSON 붙여넣기)
3. 인증 방법: API Key → 헤더 / 키 이름 `X-API-Key` / 값은 `SERVER_API_KEY`
4. 도구 테스트에서 `name=정보처리기사`로 호출해 `status: ok` 확인
5. 에이전트 프롬프트에 "시험 날짜와 접수 상태는 도구 결과를 그대로 쓰고, `reason`과 `data_as_of`를 함께 안내"를 넣는 것을 권장
