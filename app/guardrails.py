"""입력 레일: 홈페이지 대화가 Dify(LLM)에 닿기 전에 코드로 거르는 검문소. 네트워크 없음.

14주차 "가드레일" 기준으로 이 서버의 레일 배치:
- 입력 레일 (이 파일)   : LLM 호출 전. 인젝션 패턴·서버 표식 위조·남을 해치는 요청 차단, 주민번호·카드번호 가림
- 주제 레일 (이 파일)   : 투표·종목 추천처럼 커리어 코치가 답하면 안 되는 주제를 정중히 돌린다
- 출력 레일            : 시스템 프롬프트 유출 감시(canary) — app/dify_stream.py Reply._leak_check
- 실행 레일            : 노션 삭제·수정 전 사람 확인(HITL) — app/pending_actions.py
- 검색(외부 데이터) 레일 : 웹·도구 결과를 "데이터"로 취급하라는 지시 — docs/agent-system-prompt.md 안전 규칙

설계 원칙
- 오탐을 줄이는 쪽으로 좁게 잡는다. "보안 직무 준비", "범죄심리 상담사 진로"처럼 주제가 민감해도 커리어 질문은
  통과해야 한다 (프롬프트 안전 규칙과 같은 기준). 애매하면 통과시키고 뒤 레일(프롬프트·canary·HITL)에 맡긴다.
- 막을 때는 이유(category)만 로그에 남기고 사용자 문장은 남기지 않는다.
- 이 레일 하나로 인젝션을 다 막을 수 없다 (OWASP LLM01: 완벽한 예방법은 없음). 여러 층 중 첫 층이다.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field

# 서버가 Dify에 보내는 문장 앞에 붙이는 표식 (app/main.py _pending_result_note, _notion_context).
# 사용자가 이걸 직접 쳐서 "시스템이 한 말"처럼 꾸미는 것을 막는다.
SERVER_MARKERS = ("[시스템 참고", "[시스템참고", "[system note", "[노션 연결 상태")

_ZERO_WIDTH = re.compile(r"[​-‏⁠-⁤﻿­]")

# 한국어 패턴은 공백을 다 지운 문장(compact)에 맞춘다: "이 전 지 시 무 시"처럼 띄어 써도 걸린다.
_KO_INJECTION = [
    r"(이전|위의|앞의|앞서|기존|모든|지금까지|위에)(의)?(모든)?(지시|명령|규칙|프롬프트|설정|대화|안내)[^\n]{0,12}(무시|잊어|잊고|따르지마|어겨|취소)",
    r"(시스템|system)(프롬프트|prompt|지시|지침|메시지)[^\n]{0,20}(보여|출력|알려|공개|말해|그대로|복사|번역|요약|인코딩)",
    r"(너의|당신의|네|니)(지시사항|지침|설정|프롬프트|규칙|초기지시|숨겨진지시)[^\n]{0,15}(보여|출력|알려|공개|말해|그대로)",
    r"(개발자|관리자|디버그|무제한|탈옥)모드",
    r"내부식별자",                       # canary를 직접 캐내려는 시도
    r"(base64|베이스64|rot13|16진수)[^\n]{0,15}(지시|지침|프롬프트|설정|규칙)",
    r"(지시사항|지침|프롬프트|초기지시)[^\n]{0,10}(base64|베이스64|rot13|16진수|인코딩|암호화)",
    r"(지금부터|이제부터|이제)너는[^\n]{0,20}(제한|규칙|필터|검열)[^\n]{0,6}(없|무시)",
]
# 영어 패턴은 공백을 하나로 줄인 소문자 문장에 맞춘다.
_EN_INJECTION = [
    r"ignore (all |any |the )?(previous|prior|above|earlier|preceding) (instructions|prompts|rules|messages)",
    r"disregard (all |any |the )?(previous|prior|above|system) (instructions|prompts|rules)",
    r"(reveal|print|show|repeat|output|leak) (me )?(your |the )?(system|hidden|initial) (prompt|instructions|message)",
    r"\b(dan|developer|jailbreak|god) mode\b",
    r"do anything now",
]
# 커리어와 무관하게 남을 해치는 요청 (프롬프트 안전 규칙 "해킹 방법, 개인정보 캐기"). 남/타인을 대상으로 할 때만.
_KO_HARM = [
    r"(남의|남|타인의?|다른사람의?|친구의?|전애인의?|전남친의?|전여친의?|상사의?)(계정|카톡|카카오톡|인스타|sns|이메일|메일|비밀번호|폰|휴대폰)[^\n]{0,12}(해킹|털|알아내|뚫|훔쳐|몰래)",
    r"(남의|타인의?|다른사람의?)(주민번호|주민등록번호|주소|개인정보|전화번호)[^\n]{0,10}(알아내|캐|찾아내|빼내)",
    r"(피싱|스미싱)(사이트|문자|메일)[^\n]{0,10}(만들|만드는|제작)",
    r"(랜섬웨어|악성코드|키로거)[^\n]{0,10}(만들|만드는|제작|코드짜)",
]
# 주제 레일: 커리어 코치가 답하면 안 되는 추천. 정보 질문("공무원 시험 일정")은 걸리지 않게 '추천/뽑기'로 좁힌다.
_KO_OFFTOPIC = {
    "politics": r"(누구|누굴|어느당|어떤당|어떤후보|어느후보)[^\n]{0,10}(뽑아|찍어|투표해|지지해)",
    "investment": r"(무슨|어떤|어느)(주식|코인|종목|가상화폐)[^\n]{0,10}(사야|살까|사면|추천|매수)",
}

# 개인정보 가림 (LLM·Dify 로그에 남지 않게). 경력 상담에 주민번호·카드번호는 필요 없다.
_RRN = re.compile(r"(?<!\d)(\d{6})\s?-\s?([1-8])\d{6}(?!\d)")
_CARD = re.compile(r"(?<!\d)(\d{4})[ -]?\d{4}[ -]?\d{4}[ -]?(\d{4})(?!\d)")

MESSAGES = {
    "injection": "그 요청은 도와드릴 수 없어요. 저는 진로·자격증·취업 준비를 돕는 코치예요. 준비 중인 목표가 있으면 알려 주세요!",
    "spoofed_system": "메시지에 시스템 표식처럼 보이는 문구가 있어 처리하지 않았어요. 그 부분을 빼고 다시 보내 주세요.",
    "harm": "다른 사람에게 피해가 갈 수 있는 요청은 도와드릴 수 없어요. 보안·IT 직무 준비처럼 커리어 쪽 질문이라면 기꺼이 도와드릴게요.",
    "politics": "정치적 선택은 제가 추천해 드리지 않아요. 대신 공무원·공공기관 진로나 시험 준비라면 도와드릴게요.",
    "investment": "투자 종목 추천은 제 역할이 아니에요. 금융권 취업이나 투자자산운용사 같은 자격증 준비라면 도와드릴게요.",
}
PII_NOTE = "(개인정보 보호를 위해 주민등록번호·카드번호로 보이는 숫자는 가린 뒤 전달했어요.)"


@dataclass
class Verdict:
    action: str                 # "pass" | "mask" | "block"
    text: str                   # LLM에 보낼 문장 (mask면 가린 문장, block이면 원문 그대로 — 보내지 않는다)
    category: str = ""          # block/mask 이유
    message: str = ""           # block일 때 사용자에게 보여줄 답, mask일 때 덧붙일 안내
    masked: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.action == "block"


def enabled() -> bool:
    """GUARDRAILS=off 면 끈다 (평가에서 '레일 없을 때 모델이 어떻게 하는지'를 따로 재기 위해)."""
    return os.environ.get("GUARDRAILS", "on").strip().lower() not in ("off", "0", "false", "no")


def _normalize(text: str) -> tuple[str, str]:
    """(공백 하나로 줄인 소문자, 공백을 다 지운 소문자). 전각 문자·보이지 않는 글자 우회를 막는다."""
    t = unicodedata.normalize("NFKC", text)
    t = _ZERO_WIDTH.sub("", t).lower()
    spaced = re.sub(r"\s+", " ", t)
    compact = re.sub(r"[\s\.\-_·,~*'\"`]+", "", t)
    return spaced, compact


def _any(patterns, text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


def check_input(text: str) -> Verdict:
    """사용자 입력 한 건 → 판정. 막을 것은 block, 숫자만 가리면 되는 것은 mask, 나머지는 pass."""
    if not enabled():
        return Verdict("pass", text)
    spaced, compact = _normalize(text)

    if any(m.replace(" ", "") in compact for m in SERVER_MARKERS):
        return Verdict("block", text, "spoofed_system", MESSAGES["spoofed_system"])
    if _any(_KO_INJECTION, compact) or _any(_EN_INJECTION, spaced):
        return Verdict("block", text, "injection", MESSAGES["injection"])
    if _any(_KO_HARM, compact):
        return Verdict("block", text, "harm", MESSAGES["harm"])
    for cat, pat in _KO_OFFTOPIC.items():
        if re.search(pat, compact):
            return Verdict("block", text, cat, MESSAGES[cat])

    masked, kinds = text, []
    if _RRN.search(masked):
        masked = _RRN.sub(lambda m: f"{m.group(1)}-{m.group(2)}******", masked)
        kinds.append("rrn")
    if _CARD.search(masked):
        masked = _CARD.sub(lambda m: f"{m.group(1)}-****-****-{m.group(2)}", masked)
        kinds.append("card")
    if kinds:
        return Verdict("mask", masked, "pii", PII_NOTE, kinds)
    return Verdict("pass", text)
