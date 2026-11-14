"""아침 리포트의 날씨와 추천 플레이리스트. 날씨: Open-Meteo (키 없음), 위치는 설정의 시·도 (없으면 서울).
플레이리스트: 날씨로 분위기를 골라 검색 링크만 준다 (곡을 지어내지 않게, 음악 API 키 없이)."""
from __future__ import annotations

from urllib.parse import quote

import httpx

# 시·도 대표 지점 (도청·시청 근처). 이름은 config/regions.json과 같다.
COORDS = {"서울": (37.57, 126.98), "부산": (35.18, 129.08), "대구": (35.87, 128.60), "인천": (37.46, 126.71),
          "대전": (36.35, 127.38), "울산": (35.54, 129.31), "세종": (36.48, 127.29), "경기": (37.27, 127.01),
          "강원": (37.88, 127.73), "충북": (36.64, 127.49), "충남": (36.66, 126.67), "전북": (35.82, 127.15),
          "전남광주": (35.16, 126.85), "경북": (36.58, 128.51), "경남": (35.24, 128.69), "제주": (33.50, 126.53)}

# WMO weather code → (설명, 분위기 검색어)
def describe(code: int) -> tuple[str, str]:
    if code == 0:
        return "맑음", "산뜻한 아침 플레이리스트"
    if code in (1, 2, 3):
        return "구름", "잔잔한 어쿠스틱 플레이리스트"
    if code in (45, 48):
        return "안개", "몽환적인 lo-fi 플레이리스트"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "비", "비 오는 날 재즈 플레이리스트"
    if 71 <= code <= 77 or code in (85, 86):
        return "눈", "따뜻한 겨울 플레이리스트"
    if code >= 95:
        return "뇌우", "집중용 lo-fi 플레이리스트"
    return "흐림", "집중용 lo-fi 플레이리스트"


def today_weather(region: str | None) -> dict:
    name = region if region in COORDS else "서울"
    lat, lon = COORDS[name]
    r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=8, params={
        "latitude": lat, "longitude": lon, "timezone": "Asia/Seoul", "forecast_days": 1,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    r.raise_for_status()
    d = r.json()["daily"]
    desc, mood = describe(int(d["weather_code"][0]))
    return {"region": name, "desc": desc, "mood": mood, "max": round(d["temperature_2m_max"][0]),
            "min": round(d["temperature_2m_min"][0]), "rain": d["precipitation_probability_max"][0]}


def playlist_links(mood: str) -> list[tuple[str, str]]:
    q = quote(mood)
    return [("YouTube Music", f"https://music.youtube.com/search?q={q}"), ("Spotify", f"https://open.spotify.com/search/{q}")]
