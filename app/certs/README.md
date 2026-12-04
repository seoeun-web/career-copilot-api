# 동봉 인증서

## kywa_intermediate_sectigo_dv_r36.pem — 한국청소년활동진흥원(www.kywa.or.kr) 전용 중간 인증서

www.kywa.or.kr 서버가 TLS 핸드셰이크에서 중간 인증서를 빠뜨리고 보내서(2026-12-04 확인), 기본 설정으로는
`CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` 가 난다. 검증을 끄지 않고, 빠진 **공개 중간 인증서 하나**만 동봉한다.

| 항목 | 값 |
|---|---|
| 주체 | CN=Sectigo Public Server Authentication CA DV R36, O=Sectigo Limited, C=GB |
| 발급자(루트) | CN=Sectigo Public Server Authentication Root R46 — certifi 2026.10.23 묶음에 있음, 직접 서명 확인 |
| 출처 | KYWA 서버 인증서의 Authority Information Access(CA Issuers): http://crt.sectigo.com/SectigoPublicServerAuthenticationCADVR36.crt (DER → PEM 변환) |
| SHA-256 지문 | 8C:54:C3:34:B6:6B:A4:E4:26:77:2A:F4:A3:F9:13:6C:19:A1:AE:C7:29:FD:B2:8C:53:5C:07:A5:A4:EF:22:E0 |
| 유효기간 | 2021-03-22 ~ **2036-03-21** |

- 루트 인증서·자체 서명 인증서는 넣지 않는다. 신뢰의 근거는 certifi 의 루트다.
- 쓰는 곳: `app/announce_adapters.py` 의 `Kywa.verify` 만 (certifi 기본 묶음 + 이 파일로 만든 SSLContext 를 그 어댑터의 요청에만 `verify=` 로).
  전역 CA 설정·다른 출처에는 섞지 않는다.
- 지키는 장치: `tests/test_announce_adapters.py` 가 (1) 루트가 아님 (2) certifi 루트로 이어짐 (3) **만료 30일 전부터 실패**를 검사한다.
  주간 워크플로에서 KYWA 인증서 검증이 실패하면 `scan` 이 종료 코드 3 으로 끝나고 "[공고 감시 실패] 인증서 갱신 필요" 이슈가 열린다.

### 갱신 방법
1. `echo | openssl s_client -connect www.kywa.or.kr:443 -servername www.kywa.or.kr 2>/dev/null | openssl x509 -noout -issuer -ext authorityInfoAccess`
   로 지금 발급자와 CA Issuers 주소를 확인한다 (서버가 체인을 제대로 보내기 시작했다면 이 파일과 `Kywa.verify` 를 지우면 된다).
2. 그 주소에서 받은 DER 을 `openssl x509 -inform DER -in x.crt -out kywa_intermediate_....pem` 으로 바꿔 이 파일을 교체하고,
   위 표(주체·발급자·지문·유효기간)와 `KYWA_INTERMEDIATE` 경로를 고친다. 발급자가 certifi 에 있는 루트인지 테스트가 확인한다.
