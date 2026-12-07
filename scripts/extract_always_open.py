"""상시검정 종목 데이터(data/always_open.json) 만들기.
- 큐넷: 국가기술자격검정 시행계획 공고 PDF의 '상시검정 시행종목(N종목) : …' 문장과 '정기검정과 병행' 문장을 그대로 뽑는다.
- 대한상공회의소: 자격검정 시행일정 PDF가 이미지라 글자를 뽑을 수 없어, 그 이미지의 '상시시험' 표 종목명을 옮긴 KORCHAM_ROWS를 쓴다.
사용: python scripts/extract_always_open.py <큐넷 시행계획 PDF>"""
import json
import re
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "always_open.json"
# 대한상공회의소 2027 자격검정 시행일정(img_2027_examschedule01.pdf) '상시시험' 표의 종목·등급 (이미지에서 옮김)
KORCHAM_ROWS = [("워드프로세서", None), ("컴퓨터활용능력", "1·2급"), ("전산회계운용사", "1·2·3급"), ("비서", "1·2·3급"),
                ("무역영어", "1·2·3급"), ("상공회의소 한자", "1~9급"), ("경영정보시각화능력", None)]


def qnet(pdf: str) -> dict:
    text = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True).stdout
    flat = re.sub(r"\s+", "", text)
    m = re.search(r"상시검정시행종목\((\d+)종목\):(.+?)※", flat)
    names = m.group(2).split(",")
    assert len(names) == int(m.group(1)), (m.group(1), names)
    both = re.search(r"상시검정시행종목은\d+종목이며,(.+?)\d+종목은정기검정과병행", flat).group(1)
    both = re.split(r"및", both)
    year = int(re.search(r"(\d{4})년도국가기술자격검정시행계획", flat).group(1))
    return {"year": year, "names": names, "also_regular": both}


def main(pdf: str) -> None:
    q = qnet(pdf)
    data = {
        "qnet": {
            "agency": "한국산업인력공단(큐넷)", "year": q["year"], "names": q["names"], "also_regular": q["also_regular"],
            "apply_url": "https://www.q-net.or.kr/rcv001.do?id=rcv00103&gSite=Q&gId=",
            "source": f"{q['year']}년도 국가기술자격검정 시행계획 공고 (공고 제2026-195호) '상시검정 안내'",
            "source_url": "https://www.q-net.or.kr/man004.do?id=man00402&gSite=Q&gId=&ARTL_SEQ=5283125",
            "announced": "2026-11-30",
            "note": "상시 시행종목은 변경될 수 있음(공고 원문). 건축도장기능사·방수기능사 상시 실기는 공단 자체시험장에서만 시행(공고 원문).",
        },
        "korcham": {
            "agency": "대한상공회의소 자격평가사업단", "year": 2027,
            "names": [n for n, _ in KORCHAM_ROWS], "grades": {n: g for n, g in KORCHAM_ROWS if g},
            "apply_url": "https://license.korcham.net/ex/dailyExam_join.do",
            "source": "대한상공회의소 2027 자격검정 시행일정 '상시시험' 표",
            "source_url": "https://license.korcham.net/co/examschedule.do",
            "announced": None,
            "note": "원서접수는 개설일로부터 시험일 4일 전까지, 시험 개설 여부는 시험장별 상황에 따라 다름(시행일정 원문).",
            "extracted_by": "시행일정 PDF가 이미지라 표의 종목명을 사람이 옮김 (2026-12-07)",
        },
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(OUT, len(q["names"]), q["also_regular"])


if __name__ == "__main__":
    main(sys.argv[1])
