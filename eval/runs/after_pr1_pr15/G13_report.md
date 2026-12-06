# G13 재측정 (after_pr1_pr15 + G13 반복 3회)

## 전제 확인 (모두 충족 → 라벨 after_pr1_pr15)
- fetch-page sections 경로 수정: career-copilot `ba1e5fa` (2026-12-06 11:39:31 KST 커밋·#1에 push), 서버 재시작 11:39:32 (PID 716003). 첫 run 저장 11:40:38 → 수정 반영 후 실행
- Dify 게시본 2026-12-06 11:33:09 KST: "[제도·규정 변경 질문]" 블록 있음, "fetch_page 결과에 notices 목록이 있으면, 질문과 관련된 공지의 url 을 fetch_page 로 한 번 더 열어…" 줄 있음 (DB workflows.graph로 확인)
- 판사 anthropic/claude-haiku-5.5, --repeat 3, 4개 run 모두 빠진 채점 0건

## 요약
- 큐넷 공지 상세(ARTL_SEQ) 연 횟수: **1/4** (r3만)
- 연 run(r3)은 faithfulness 0.939, context_recall 1.000, 출처·날짜(큐넷 공지 2026-06-11) 표기까지 정답과 일치
- 나머지 3회는 성평등가족부 정책뉴스 페이지나 knou.ac.kr 문서를 근거로 답함. `getExamSchedule`의 key_points는 4회 모두 0건 (청소년지도사 key_points 데이터는 #13·#14 병합 전이라 운영 서버에 없음)

| 지표 | 이전 G13 (current_g13g14) | 이번 G13 평균 (4회) | 범위 | 차이 (평균−이전) | 이전 G14 | 이번 G14 | 차이 |
|---|---|---|---|---|---|---|---|
| faithfulness | 0.521 | 0.874 | 0.796~0.939 | +0.353 | 1.000 | 1.000 | +0.000 |
| answer_relevancy | 0.690 | 0.478 | 0.000~0.668 | -0.212 ⚠️ | 0.577 | 0.893 | +0.316 |
| context_precision | 0.250 | 0.304 | 0.067~0.500 | +0.054 | 0.500 | 0.500 | +0.000 |
| context_recall | 0.159 | 0.390 | 0.000~1.000 | +0.231 | 1.000 | 1.000 | +0.000 |

## run별 도구 호출 순서

### after_pr1_pr15 — 큐넷 상세(ARTL_SEQ) 열람: 아니오
점수: faithfulness 0.796 · answer_relevancy 0.668 · context_precision 0.417 · context_recall 0.274

| # | 도구 | 인자 | 결과 요약 |
|---|---|---|---|
| 1 | getExamSchedule | `{"include_details": true, "name": "청소년지도사"}` | status=ok items=1 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 다가오는(2026-12-06~2028-03-06) 일정 1건 (진행 중·예정 1건). 상태는 2026- |
| 2 | naver_search | `{"kind": "web", "queries": ["2027년 청소년지도사 시험 제도 변경", "청소년지도사 2027년 자격검정 변경 시행계획", "청소년지도사 2027년 시험 개편 여성가족부"]}` | tool response: {"kind": "web", "queries": ["2027년 청소년지도사 시험 제도 변경", "청소년지도사 2027년 자격검정 변경 시행계획", "청소년지도사 2027년 시험 개편 여성가 |
| 3 | fetch_page | `{"exam_name": "청소년지도사", "url": "https://www.mogef.go.kr/nw/enw/nw_enw_s001d.do?mid=mda700&bbtSn=711756"}` | success=True 상태=읽음 method=html message='다가오는 시험일과 접수 일정이 함께 있는 페이지를 찾지 못해, 찾은 것 중 가장 나은 결과를 반환합니다' |
| 4 | fetch_page | `{"sections": [{"title": "개정사항"}, {"title": "응시자격"}, {"title": "검정과목"}, {"title": "현장실습"}], "url": "https://www.knou.ac.kr/regional/2372/subview.do?enc=Zm5jdDF8QEB8JTJGYmJzJTJGcmVnaW9uYWwlMkYyMzU5JTJGODAzMjA0JTJG"}` | success=False 상태=None method=None message='요청 실패: sections에 찾을 제목을 1~5개 넣으세요 (예: 응시자격, 서류심사, 검정과목)' |

<details><summary>답 원문</summary>

**2027년부터 청소년지도사 자격 취득 방식이 바뀌는 안내가 나와 있어요.** 안내 내용 기준으로는 **3급 자격이 폐지되고, 2급은 필기·면접시험 대신 과목 이수와 자격연수를 마치는 방식**으로 바뀝니다.

| 구분 | 안내된 변경 내용 |
|---|---|
| 3급 | 자격증 폐지 |
| 2급 시험 | 필기·면접시험 폐지 |
| 2급 취득 경로 | 전문학사 이상 학력자가 검정과목 9과목을 이수하고 자격연수까지 완료 |
| 신설 과목·학점 기준 | ‘청소년기관 현장실습’ 과목 신설. 이수 학점은 대학 3학점, 대학원 2학점 |

따라서 **2급은 시험을 치르는 방식에서 과목 이수·현장실습·자격연수를 마치는 방식으로 전환되는 내용**이에요. 다만 공식 페이지 본문에는 시행일이 **2027년 1월 1일**로 안내되어 있지만, 함께 표시된 공포일은 **2026년 12월 26일**로 현재 기준일보다 뒤예요. 세부 적용 기준은 공고를 확인해야 해요.

**출처:** [성평등가족부 안내](https://www.mogef.go.kr/nw/enw/nw_enw_s001d.do?mid=mda700&bbtSn=711756) · [큐넷 청소년지도사 안내](https://www.q-net.or.kr/man004.do?id=man00401&gSite=L&gId=66)

</details>

### after_pr1_pr15_g13_r2 — 큐넷 상세(ARTL_SEQ) 열람: 아니오
점수: faithfulness 0.875 · answer_relevancy 0.635 · context_precision 0.233 · context_recall 0.286

| # | 도구 | 인자 | 결과 요약 |
|---|---|---|---|
| 1 | getExamSchedule | `{"name": "청소년지도사", "year": 2027}` | status=no_result items=0 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 2027년 일정이 데이터에 없습니다. 다른 연도(year)로 조회하거나 year를 비워 다가오는 일정을 |
| 2 | getQualificationInfo | `{"name": "청소년지도사", "sections": "전체"}` | status=ok items=3 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 전체 원문 3건. |
| 3 | naver_search | `{"kind": "web", "queries": ["청소년지도사 시행계획 공고 응시자격", "청소년지도사 응시자격 변경", "2027 청소년지도사 시험 제도 변경 여성가족부"]}` | tool response: {"kind": "web", "queries": ["청소년지도사 시행계획 공고 응시자격", "청소년지도사 응시자격 변경", "2027 청소년지도사 시험 제도 변경 여성가족부"], "resu |
| 4 | fetch_page | `{"exam_name": "청소년지도사", "search_rank": 14, "source_type": "search", "url": "https://www.mogef.go.kr/nw/enw/nw_enw_s001d.do?mid=mda700&bbtSn=711756"}` | success=True 상태=읽음 method=html message='다가오는 시험일과 접수 일정이 함께 있는 페이지를 찾지 못해, 찾은 것 중 가장 나은 결과를 반환합니다' |

<details><summary>답 원문</summary>

**공식 안내에 따르면 2027년부터 3급 자격이 폐지되고, 2급은 시험 대신 과목 이수와 자격연수로 취득하는 방식으로 바뀔 예정이에요.**

| 항목 | 2027년부터 안내된 변경 |
|---|---|
| 자격 등급 | **3급 자격증 폐지** |
| 2급 검정 | **필기·면접시험 폐지** |
| 2급 취득 방식 | 전문학사 이상 학력자가 2급 검정과목 **9과목**을 이수하고 자격연수까지 마치면 자격 부여 |
| 신설 과목 | **청소년기관 현장실습** |
| 과목별 학점 기준 | 대학 과목은 **3학점**, 대학원 과목은 **2학점** 기준 신설 |

현재 확인되는 공식 안내에는 **현행 제도가 2026년까지 유지되고 2027년부터 바뀐다**고 적혀 있어요. 다만 안내 본문에 시행일이 **2027년 1월 1일**, 공포일이 **2026년 12월 26일**로 표시돼 있는데, 오늘 기준은 **2026년 12월 6일**이라 공포일은 아직 미래예요. 따라서 위 내용은 공식 페이지에 기재된 변경안으로 보시고, 실제 시행 여부와 세부 기준은 추후 공식 공고에서 확인해야 해요.

2027년 시험 일정은 조회되지 않았어요. 일정 도구 기준일은 **2026년 12월 6일**이며, 2027년 일정 데이터가 없다는 결과예요.

출처: [성평등가족부 정책뉴스](https://www.mogef.go.kr/nw/enw/nw_enw_s001d.do?mid=mda700&bbtSn=711756) · [큐넷 청소년지도사 자격정보](https://www.q-net.or.kr/crf005.do?id=crf00503&jmCd=9750)

</details>

### after_pr1_pr15_g13_r3 — 큐넷 상세(ARTL_SEQ) 열람: 예
점수: faithfulness 0.939 · answer_relevancy 0.608 · context_precision 0.500 · context_recall 1.000

| # | 도구 | 인자 | 결과 요약 |
|---|---|---|---|
| 1 | getExamSchedule | `{"name": "청소년지도사", "year": 2027}` | status=no_result items=0 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 2027년 일정이 데이터에 없습니다. 다른 연도(year)로 조회하거나 year를 비워 다가오는 일정을 |
| 2 | naver_search | `{"display": 10, "kind": "web", "queries": ["청소년지도사 2027년 시험 제도 변경", "청소년지도사 2027 자격검정 시행계획 변경", "청소년지도사 2027 면접 필기 개편 여성가족부"]}` | tool response: {"kind": "web", "queries": ["청소년지도사 2027년 시험 제도 변경", "청소년지도사 2027 자격검정 시행계획 변경", "청소년지도사 2027 면접 필기 개편 여성 |
| 3 | fetch_page | `{"exam_name": "청소년지도사", "search_rank": 1, "source_type": "search", "url": "https://www.q-net.or.kr/man004.do?id=man00402&gSite=L&gId=66"}` | success=True 상태=읽음 method=qnet_notice notices=8 message='Q-Net 공지사항 목록입니다 (최신순, date는 최종수정일). 공지 본문·첨부파일은 notices[].url을 그대로 fetch_page에 ' |
| 4 | fetch_page | `{"exam_name": "청소년지도사", "source_type": "search", "url": "https://www.q-net.or.kr/man004.do?id=man00402&gSite=L&gId=66&ARTL_SEQ=5265924"}` | success=True 상태=읽음 method=qnet_notice notice='2027년도 청소년지도사 2급 자격검정 제도 변경 안내' |

<details><summary>답 원문</summary>

**2027년 1월 1일부터 청소년지도사 자격검정이 바뀌며, 특히 2급은 필기·면접시험 대신 서류심사로 전환돼요.**

| 구분 | 변경 내용 |
|---|---|
| **3급** | 자격등급이 폐지돼요. 이미 취득한 3급은 유지돼요. |
| **2급** | 필기·면접시험이 폐지되고 **서류심사**로 대체돼요. 검정 과목에 **청소년기관 현장실습 130시간 이상**이 추가돼요. |
| **1급** | 필기시험에서 **주관식이 폐지**돼요. |
| **과목 이수 기준** | 대학은 **3학점**, 대학원은 **2학점 이상**의 검정과목 이수학점 기준이 도입돼요. |

공식 변경 안내에는 **2027년 2급 원서접수가 2027년 2월 말 예정**이라고 적혀 있어요. 다만 2027년 시험 일정 조회 결과에는 일정이 아직 없었고, 조회 기준일은 **2026년 12월 6일**이에요.

출처: [큐넷 「2027년도 청소년지도사 2급 자격검정 제도 변경 안내」](https://www.q-net.or.kr/man004.do?id=man00402&gSite=L&gId=66&ARTL_SEQ=5265924) · 2026년 6월 11일

원하시면 **2급 변경 내용을 기준으로 본인에게 필요한 이수·실습 요건**도 확인해 드릴게요.

</details>

### after_pr1_pr15_g13_r4 — 큐넷 상세(ARTL_SEQ) 열람: 아니오
점수: faithfulness 0.885 · answer_relevancy 0.000 · context_precision 0.067 · context_recall 0.000

| # | 도구 | 인자 | 결과 요약 |
|---|---|---|---|
| 1 | getExamSchedule | `{"include_details": true, "name": "청소년지도사", "year": 2027}` | status=no_result items=0 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 2027년 일정이 데이터에 없습니다. 다른 연도(year)로 조회하거나 year를 비워 다가오는 일정을 |
| 2 | getQualificationInfo | `{"name": "청소년지도사", "sections": "전체"}` | status=ok items=3 key_points=0 reason=1급 청소년지도사, 2급 청소년지도사, 3급 청소년지도사의 전체 원문 3건. |
| 3 | naver_search | `{"display": 10, "kind": "web", "queries": ["청소년지도사 시행계획 공고 응시자격", "청소년지도사 응시자격 변경", "청소년지도사 2027 제도 변경 시행계획"]}` | tool response: {"kind": "web", "queries": ["청소년지도사 시행계획 공고 응시자격", "청소년지도사 응시자격 변경", "청소년지도사 2027 제도 변경 시행계획"], "results" |
| 4 | fetch_page | `{"exam_name": "청소년지도사 2027", "search_rank": 8, "source_type": "search", "url": "https://www.knou.ac.kr/bbs/yedu/2128/283310/download.do"}` | success=True 상태=읽음 method=pdf message='다가오는 시험일과 접수 일정이 함께 있는 페이지를 찾지 못해, 찾은 것 중 가장 나은 결과를 반환합니다' |

<details><summary>답 원문</summary>

**2027년부터 무엇이 바뀌는지 구체적인 변경 내용은 확인하지 못했어요.** 검색에서는 「2027년도 청소년지도사 2급 자격검정 시행계획 공고」를 찾았지만, 읽힌 본문에는 결격사유 기준일만 추출되어 변경 조항은 확인되지 않았습니다.

현재 큐넷 자격정보에는 **1·2·3급 체계**와 시험과목이 안내되어 있습니다. 예를 들어 2급은 8과목으로 안내되지만, 이 내용만으로 2027년 변경 여부를 단정할 수는 없어요.

- [2027년도 청소년지도사 2급 자격검정 시행계획 공고](https://www.knou.ac.kr/bbs/yedu/2128/283310/download.do) — 문서의 공식 여부와 변경 세부사항을 도구에서 확인하지 못했어요.
- [큐넷 청소년지도사 자격정보](https://www.q-net.or.kr/crf005.do?id=crf00503&jmCd=9750) — 현재 안내된 급수·시험과목 확인용.

일정 조회에서도 2027년 회차 자료는 확인되지 않았습니다. 따라서 **2027년 변경사항은 공고문 원문을 직접 확인해야 해요.**

</details>

