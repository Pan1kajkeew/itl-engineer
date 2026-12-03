FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY dota2 ./dota2

CMD ["python", "-m", "dota2.telegram_bot"]
