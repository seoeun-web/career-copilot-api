"""관심 키워드 후보: 노션 기록·프로젝트 글에서 자주 나온 단어를 뽑는다 (LLM 없이 빈도로).
career-copilot/tools/home/home.py의 extract_interests를 옮겨 온 것. 자격증 이름은 키워드가 아니라 관심 자격증 후보로 따로 모은다."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

SUGGESTIONS = json.loads((Path(__file__).resolve().parent.parent / "config" / "keyword_suggestions.json").read_text(encoding="utf-8"))
MIN_MENTIONS = 2
CERT_NAMES = ("정보처리기사", "정보처리산업기사", "SQLD", "SQLP", "ADsP", "ADP", "빅데이터분석기사", "정보보안기사",
              "컴퓨터활용능력", "리눅스마스터", "네트워크관리사", "전자계산기기사", "TOEIC", "토익", "OPIc", "오픽", "한국사능력검정")
STOPWORDS = set("""
시험 접수 일정 기타 메모 정기 정기접수 특별추가 추가 응시 응시료 결제 원서 원서접수 내일 오늘 어제 예정 시간 마감 발표 결과
신청 제출 준비 정리 노트 기록 관련 내용 위해 대한 그리고 하기 하는 있는 없음 확인 원문 요약 계획 이번 다음 지난 오전 오후
공부 사용자 직접 입력 공식 안됨 날짜 출처 링크 페이지 하위 메인 기간 장소 방법 안내 참고 정보 사항 진행 완료 시작 종료
프로젝트명 프로젝트 역할 기술 스택 기간 결과물 배운 배운점 문제 해결 사용 구현 개발 담당 팀원 경험 성과 목표 프로필 카드
사람 작업 설명 개요 상세정보 상세 파일 습관 대학 지원 제공 이용 경우 부분 생각 정도 이후 이전 모든 각각 해당 가능 필요
test todo
http https www com kr net org html
""".split())
PARTICLES = ("에서", "으로", "에게", "까지", "부터", "하고", "이랑", "은", "는", "이", "가", "을", "를", "의", "에", "로",
             "와", "과", "도", "만")
VERB_END = re.compile(r"(하세요|세요|해야|합니다|니다|했다|한다|하는|되는|되어|있다|없다|하기|해서|하고|이다)$")  # 명사가 아닌 말
TOKEN_RE = re.compile(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]|[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://\S+")
LINK_MD_RE = re.compile(r"\[([^\]]*)\]\(https?://[^)\s]+\)")
CERT_RE = re.compile("|".join(re.escape(n) for n in sorted(CERT_NAMES, key=len, reverse=True)), re.I)


def _strip_particle(tok: str) -> str:
    for p in PARTICLES:
        if len(tok) - len(p) >= 2 and tok.endswith(p):
            return tok[: -len(p)]
    return tok


def extract(texts: list[str], limit: int = 15) -> tuple[list[dict], list[str]]:
    """([{keyword, count}] 빈도순, [자격증 이름]). 2번 이상 나온 단어만, 동률은 먼저 나온 순."""
    counts: Counter[str] = Counter()
    order: dict[str, int] = {}
    certs: dict[str, None] = {}
    for text in texts:
        text = URL_RE.sub(" ", LINK_MD_RE.sub(r"\1", text or ""))
        for m in CERT_RE.finditer(text):
            certs.setdefault(next(n for n in CERT_NAMES if n.lower() == m.group(0).lower()))
        text = CERT_RE.sub(" ", text)
        for tok in TOKEN_RE.findall(text):
            tok = _strip_particle(tok)
            if re.search(r"\d", tok) and len(re.findall(r"[A-Za-z]", tok)) < 2:
                continue  # 584회, 2026년 …
            key = tok.lower() if tok.isascii() else tok
            if key in STOPWORDS or len(tok) < 2 or VERB_END.search(tok):
                continue
            word = tok.upper() if tok.isascii() and len(tok) <= 4 else tok
            counts[word] += 1
            order.setdefault(word, len(order))
    ranked = sorted((w for w, c in counts.items() if c >= MIN_MENTIONS), key=lambda w: (-counts[w], order[w]))
    return [{"keyword": w, "count": counts[w]} for w in ranked[:limit]], list(certs)


def default_candidates() -> dict:
    return {"keywords": [{"keyword": k, "category": c, "source": "기본 추천"} for c, ks in SUGGESTIONS["keywords"].items() for k in ks],
            "certificates": [{"name": n, "source": "기본 추천"} for n in SUGGESTIONS["certificates"]]}
