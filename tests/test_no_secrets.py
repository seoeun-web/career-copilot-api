"""저장소 파일(docs, fixture, 코드, 문서) 어디에도 .env의 키 값이 없는지 검사한다."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", "__pycache__", ".git", ".pytest_cache", "node_modules", "target"}  # target: 데스크탑 앱 빌드 결과
SKIP_FILES = {".env"}


def _secrets():
    env = ROOT / ".env"
    if not env.exists():
        pytest.skip(".env 없음 (CI 등)")
    vals = []
    for line in env.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            if len(v.strip()) >= 16 and k.strip() != "PUBLIC_BASE_URL":  # 짧은 값·공개 주소는 비밀이 아님
                vals.append((k.strip(), v.strip()))
    return vals


def test_env_secrets_not_in_repository_files():
    secrets = _secrets()
    leaks = []
    for f in ROOT.rglob("*"):
        if not f.is_file() or f.name in SKIP_FILES or SKIP_DIRS & set(f.relative_to(ROOT).parts):
            continue
        data = f.read_bytes()
        leaks += [f"{f.relative_to(ROOT)}: {k}" for k, v in secrets if v.encode() in data]
    assert not leaks, "키가 들어 있는 파일: " + ", ".join(leaks)


def test_no_raw_keys_in_urls():
    """.env에 없는 다른 키(예: 브라우저에서 복사한 링크)도 잡는다: URL의 authKey/serviceKey 값은 *** 이어야 한다."""
    import re
    pat = re.compile(rb"(?i)(authKey|serviceKey)=(?!\*\*\*)[A-Za-z0-9%+/=_-]{16,}")
    leaks = []
    for f in ROOT.rglob("*"):
        if f.is_file() and f.name not in SKIP_FILES and not SKIP_DIRS & set(f.relative_to(ROOT).parts):
            if pat.search(f.read_bytes()):
                leaks.append(str(f.relative_to(ROOT)))
    assert not leaks, "URL에 키가 그대로 들어 있는 파일: " + ", ".join(leaks)
