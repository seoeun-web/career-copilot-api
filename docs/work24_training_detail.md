\# 고용24 국민내일배움카드 훈련과정 상세 API


\#\# 요청 URL

`https://www.work24.go.kr/cm/openApi/call/hr/callOpenApiSvcInfo310L02.do?authKey=***&returnType=XML&outType=2&srchTrprId=...&srchTrprDegr=...&srchTorgId=...`

(docs/상세페이지_링크.docx 의 링크에서 옮김, 키는 가림)


\#\# 요청 파라미터

| 항목 | 필수 | 설명 |

|---|---|---|

| authKey | 필수 | 인증키 (WORK24\_TRAINING\_AUTH\_KEY) |

| returnType | 필수 | XML 또는 JSON |

| outType | 필수 | 출력형태 ('1':리스트 '2':상세) → 상세는 2 |

| srchTrprId | 필수 | 훈련과정 ID |

| srchTrprDegr | 필수 | 훈련과정 회차 |

| srchTorgId | 필수 | 훈련기관 ID |


\#\# 응답 구조 (주요 항목)

최상위 노드: \<HRDNet\>


\#\#\# \<inst\_base\_info\> 훈련기관 기초정보

addr1(주소지), addr2(상세주소), hpAddr(홈페이지), inoNm(훈련기관명), instIno(훈련기관 코드),

instPerTrco(실제 훈련비), perTrco(정부지원금), ncsCd/ncsNm(NCS 코드/명), trDcnt(총 훈련일수),

traingMthCd(훈련방법코드), trprChap/trprChapEmail/trprChapTel(담당자 이름/이메일/전화),

trprDegr(회차), trprGbn(훈련과정 구분), trprId(과정ID), trprNm(과정명),

trprTarget/trprTargetNm(주요 훈련과정 구분/명), trprUpYn(국가기간전략산업직종훈련 여부),

trtm(총 훈련시간), zipCd(우편번호), torgParGrad(평가등급)


\#\#\# \<inst\_detail\_info\> 훈련기관 상세정보

govBusiNm(훈련분야명), torgGbnCd(훈련종류), totTraingDyct(훈련일수), totTraingTime(훈련시간),

tgcrGnrlTrneOwepAllt(본인부담액), trprDegr, trprId, trprNm


\#\#\# \<inst\_facility\_info\> 시설 정보 리스트

cstmrId(훈련기관ID), cstmrNm(등록훈련기관), trafcltyNm(시설명), fcltyArCn(시설 면적),

holdQy(시설 수), ocuAcptnNmprCn(인원 수), changeCstmrId(변동훈련기관ID)


\#\#\# \<inst\_eqnm\_info\> 장비 정보 리스트

cstmrNm(등록훈련기관), eqpmnNm(장비명), holdQy(보유 수량)


\#\# 주의

- 명세서에 traingMthCd 코드값의 뜻은 나와 있지 않음. 실제 응답으로 확인 필요.

- 담당자 이메일/전화는 개인 연락처일 수 있으므로 로그와 fixture에 남기지 않음.


## 훈련방법코드(traingMthCd) 코드표

공식 코드표 (사용자 제공, 2026-11-06):

| 코드 | 뜻 | 서버 표시(delivery) |
|---|---|---|
| M1001 | 일반과정 | 대면 |
| M1005 | 인터넷과정 | 원격 |
| M1010 | 혼합과정(BL) | 혼합 |
| M1014 | 스마트혼합훈련(집체+비대면 원격) | 혼합 |

공식 표에 없지만 관찰된 코드:

| 코드 | 확인 방법 | 서버 표시 |
|---|---|---|
| M2005 | 근로자원격훈련(C0031) 과정 4개에서 관찰, 실제 과정 페이지에서 원격으로 확인 | 원격 (source: observed) |

표에 없는 코드는 "확인 불가"로 표시하고 로그에 남긴다. 매핑은 config/training_methods.json.

## 실제 호출로 확인한 동작 (2026-11-06)

- srchTorgId: 값을 검증하지 않음. 비어 있지 않으면 어떤 값이든 같은 전체 응답(시설·장비 목록 포함), 빈 값이면 기초정보만. 목록의 trainstCstId를 넣는다 (시설정보 cstmrId와 같음).
- 회차·과정ID가 틀려도 HTTP 200 + 빈 inst_base_info. 오류 메시지 없음 → 기초정보가 비면 상세 조회 실패로 처리.
- 목록 API에 훈련방법으로 거르는 파라미터는 없음 (traingMthCd, srchTraingMthCd 등 7개 이름 시험, 결과 수 변화 없음).
