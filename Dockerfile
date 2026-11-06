# Hugging Face Spaces (Docker SDK). 로컬 테스트 버전과 같은 Python으로 고정
FROM python:3.14.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Seoul

# Spaces는 UID 1000으로 컨테이너를 실행한다
RUN useradd --create-home --uid 1000 user
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user app ./app
COPY --chown=user config ./config
COPY --chown=user data ./data

# 키는 이미지에 넣지 않는다. Space Settings → Secrets(환경변수)로만 주입 (.env는 .dockerignore로 제외)
USER user
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
