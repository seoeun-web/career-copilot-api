"""직업 검색(커리어넷 직업사전) 앞뒤 정리: 줄임말 풀기, 검색어와 거의 관계없는 후보 거르기."""
import os
import re

import httpx

from app import sources as src

CAREERNET = "https://www.career.go.kr/cnet/openapi/getOpenApi.json"
SOURCE = "커리어넷 직업사전 (한국직업능력연구원)"
# 검색어 줄임말 → 직업사전 표기. 대소문자 무시, 단어 안에 붙어 있어도("응용SW엔지니어링") 푼다
ABBR = {"SW": "소프트웨어", "HW": "하드웨어", "S/W": "소프트웨어", "H/W": "하드웨어", "IT": "정보기술", "AI": "인공지능",
        "DB": "데이터베이스", "NW": "네트워크", "UI": "사용자인터페이스", "UX": "사용자경험", "PM": "프로젝트관리자"}
_ABBR_RE = re.compile("|".join(re.escape(k) for k in sorted(ABBR, key=len, reverse=True)), re.I)
MIN_SIMILARITY = 0.25  # 이보다 낮으면 엉뚱한 후보로 보고 내놓지 않는다 (경계 예: '응용SW엔지니어링' vs '네트워크시스템개발자' ≈ 0.06)
STOP = ("엔지니어링", "직무", "역량", "필요한", "직업")  # NCS 직무명 꼬리·질문 말투: 직업명과 겹치지 않아 비교에서 뺀다


def expand(q: str) -> str:
    return _ABBR_RE.sub(lambda m: ABBR[m.group(0).upper()], q or "").strip()


def _core(s: str) -> str:
    s = re.sub(r"[\s·・ㆍ,()/\-]", "", expand(s))
    for w in STOP:
        s = s.replace(w, "")
    return s


def _bigrams(s: str) -> set[str]:
    return {s[i:i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


def similarity(query: str, name: str) -> float:
    """두 이름의 글자 2-gram 겹침 비율 (검색어 쪽 기준). 줄임말을 푼 뒤 비교한다."""
    a, b = _bigrams(_core(query)), _bigrams(_core(name))
    return len(a & b) / len(a) if a else 0.0


def search_terms(q: str) -> list[str]:
    """커리어넷에 보낼 검색어: 줄임말 푼 것, 꼬리(엔지니어링 등) 뗀 것, 원문 순. 중복 없이."""
    e = expand(q)
    return list(dict.fromkeys(t for t in (e, _core(q), q.strip()) if t))


def _careernet(term: str) -> list[dict]:
    key = os.environ.get("CAREERNET_API_KEY", "")
    if not key:
        raise src.ApiError("auth", "CAREERNET_API_KEY 없음")
    try:
        r = httpx.get(CAREERNET, params={"apiKey": key, "svcType": "api", "svcCode": "JOB", "gubun": "job_dic_list",
                                         "contentType": "json", "searchJobNm": term}, timeout=10)
    except httpx.HTTPError as e:
        raise src.ApiError("server", f"연결 실패 ({type(e).__name__})")
    if r.status_code != 200:
        raise src.ApiError("server", f"HTTP {r.status_code}")
    try:
        content = (r.json().get("dataSearch") or {}).get("content") or []
    except ValueError:
        raise src.ApiError("bad_response", "JSON이 아님")
    return content if isinstance(content, list) else [content]


def search(q: str, fetch=None) -> tuple[list[dict], list[dict]]:
    """(관련 있는 후보, 걸러낸 후보). 후보는 {name, similarity, ...원본}. 유사도 높은 순."""
    fetch = fetch or _careernet
    seen, keep, drop = set(), [], []
    for term in search_terms(q):
        for row in fetch(term):
            name = row.get("job") or row.get("jobNm") or ""
            if not name or name in seen:
                continue
            seen.add(name)
            item = {"name": name, "similarity": round(similarity(q, name), 2), "summary": row.get("summary") or row.get("work"),
                    "job_seq": row.get("jobdicSeq") or row.get("seq")}
            (keep if item["similarity"] >= MIN_SIMILARITY else drop).append(item)
        if keep:
            break  # 앞 검색어에서 관련 후보를 찾으면 더 넓히지 않는다
    key = lambda x: -x["similarity"]
    return sorted(keep, key=key), sorted(drop, key=key)
