# 커리어 코파일럿 공공 API 중계 서버

Dify 에이전트가 커스텀 도구(OpenAPI)로 호출하는 서버. 공공 API를 호출하고,
필터링·날짜 계산·실패 사유 정리를 코드에서 끝낸 JSON을 돌려준다.
LLM이 숫자/날짜를 판단하지 않게 하는 것이 이 서버의 존재 이유다.

## 구조
- app/main.py: 서버, app/schedule.py: 계산 로직, app/sources.py: 외부 API 호출·재시도·캐시
- config/qualifications.json: Q-net 종목 목록 캐시, config/exam_categories.json: 국시원 직종
- data/announcements/: 연간 공고문 데이터 (아래 3등급)
- tests/fixtures/: 실제 응답 원본

## 출처 등급
- 1등급: 실시간 API (큐넷 국가기술·국가전문자격, 고용24)
- 2등급: 정기 갱신 데이터, 기준일 있음 (국시원 odcloud)
- 3등급: 연간 공고문을 사람이 넣고 JSON으로 정리한 것
- 4등급: 자동화 불가, 공식 링크만 안내
같은 자격에 여러 출처가 있으면 "다가오는 일정이 있는 출처 중 가장 최신 데이터"를 쓰고,
source와 data_as_of로 어디서 언제 기준인지 반드시 표시한다.

## 3등급: 연간 공고문 처리
- 사람이 공고 PDF를 data/announcements/raw/{기관}/{연도}/ 에 넣는다.
- 일정을 추출해 data/announcements/{기관}_{연도}_n{게시글번호}.json 으로 만든다 (한 해에 공고가 여러 건일 수 있음).
  원본 출처·해시는 같은 raw 폴더의 sources.json 에 기록한다 (원본 파일은 커밋하지 않음).
  필드는 /exam/schedule 응답 items와 같은 구조를 쓰고, 각 항목에 source_file(원본 파일명)과
  source_page(페이지, HWP처럼 쪽이 없으면 null)를 남긴다. 응시수수료는 fee(원, 정수)·fee_raw(원문 표기).
- 시험 주의사항은 공고 단위 notices 에 둔다: key_points(원문 표현 그대로, 해석·추측 없이, source에 공고 번호·원문 위치)와
  attachments(별첨 제목·파일명·다운로드 주소), contacts(공고문에 실린 기관·협회의 공개 대표 연락처:
  name, purpose는 원문 표현 그대로, phone, source). 개인 휴대폰·개인 이메일로 보이는 것은 넣지 않고 사람에게 알린다.
  직종·단계별이면 applies_to(직종 목록)·phase로 범위를 표시한다.
- 실기·필기가 원문 한 칸(접수기간·수수료)을 함께 쓰면 두 단계에 같은 값을 넣고 note에 "공통 한 칸으로 표기됨(원문)"을 남긴다.
- 저장 전에 추출 결과를 원문 표와 나란히 보여주고 확인받는다. 확인 전에는 저장하지 않는다.
- 공고문의 "예정", "(안)" 표기는 note에 그대로 남긴다.
- data_as_of는 공고일로 한다.
- 시행계획 공고(국시원·큐넷 국가전문자격·KYWA)는 주간 워크플로(app/announce_watch.py, 기관별 차이는 app/announce_adapters.py)가
  자동 추출해 PR로 올린다. 일정·fee·attachments·key_points·contacts를 자동 추출하고, 사람은 PR에서 원문과 대조한 뒤 합친다.
  key_points는 원문 문장을 그대로 복사하고 extracted_by: "auto"를 남기며, applies_to·phase처럼 원문에서 정할 수 없는 값은 null로 둔다.
  처리한 글번호는 data/announcements/processed/{기관}.json 에 기록한다.

## 접수기간 규칙 (실제 데이터로 확인된 것)
- 정기 접수와 추가(빈자리) 접수를 합치지 않는다. reg_regular / reg_additional로 나눈다.
- 추가 접수는 note에 "환불로 생긴 자리 범위 내 선착순, 조기 마감 가능"을 넣는다.
- 접수 상태는 정기 접수 기준으로 계산한다.
- 국가전문자격 일정은 API 3(seriesCd)을 쓴다. qualExamSchd는 정기+빈자리 접수를 한 기간으로 합쳐 준다.
- 정기/추가를 구분할 수 없는 기간은 정기 접수로 표시하지 않는다 (아래 "구분 불가 기간" 참고).

## 새 출처를 추가할 때
1. 명세서와 키가 있는지 확인. 없으면 무엇이 필요한지 표로 보고하고 멈춘다.
2. 실제 호출해서 응답 원본을 tests/fixtures/ 에 저장한다 (키가 들어가지 않게).
3. 필드 매핑 표, 데이터 기준일, 가장 최근 일정 날짜를 보고하고 확인받는다.
4. app/sources.py 에 출처를 추가한다. 기존 출처 코드는 건드리지 않는다.
5. fixture 기반 테스트를 추가한다.

## 공통
- 모든 응답에 status, reason, query, source, data_as_of, official_url, fetched_at, items 를 넣는다.
- 확인되지 않은 값은 만들지 않고 null 로 둔다.
- 명세서에 없는 동작이나 애매한 데이터는 추측하지 말고 물어본다.
- 키나 개인정보를 코드, 로그, fixture, 문서에 남기지 않는다. README 예시도 일반적인 값만 쓴다.
- 시간대는 Asia/Seoul.

## 구분 불가 기간
- 적용 범위: 큐넷 qualExamSchd 처럼 정기/추가 접수가 한 줄로 합쳐져 오는 출처에만 쓴다.
  국시원(odcloud·시행계획 공고문)의 원서접수 기간은 공고된 정식 접수기간이므로 기간 길이와 상관없이 reg_regular에 넣는다.
- 정기/추가 접수가 한 줄로 합쳐져 와서 나눌 수 없는 접수기간을 말한다 (예: 국가기술자격 실기).
- 기간이 7일 이하면 정기 접수로 보고 reg_regular에 넣는다.
- 기간이 7일을 넘으면:
  - reg_regular는 null, 원래 기간은 reg_period_unsplit {start, end}에 넣는다.
  - note: "정기 접수는 시작일부터 며칠간이며, 이후 기간은 빈자리 추가 접수가 포함됐을 수 있음. 시작일에 접수 권장"
  - 상태는 "접수 중" 대신 "접수 기간(추가 접수 포함 가능)"으로 표시한다. 시작 전이면 "접수 예정", 끝났으면 "접수 마감".
- 7일 기준은 config로 뺀다 (나중에 조정할 수 있게).