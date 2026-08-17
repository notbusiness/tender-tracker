# syntax=docker/dockerfile:1

# ---------- Этап 1: сборка зависимостей ----------
# Многоэтапная сборка: компиляторы и заголовочные файлы нужны только для установки
# пакетов и не должны попадать в финальный образ — это и вес, и площадь атаки.
FROM python:3.13-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Копируем ТОЛЬКО файл зависимостей. Слой с pip install переиспользуется из кэша,
# пока requirements.txt не изменился, — правка кода не вызывает переустановку пакетов.
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt


# ---------- Этап 2: рантайм ----------
FROM python:3.13-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

# Пользователь без прав root: процесс в контейнере не должен иметь возможности
# менять системные файлы образа даже при компрометации приложения.
RUN groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app alembic ./alembic
COPY --chown=app:app app ./app
COPY --chown=app:app entrypoint.sh ./
RUN chmod +x entrypoint.sh

USER app

EXPOSE 8000

# Проверка обращается к /health/live, а не к /health/ready: readiness ходит в БД,
# и при её недоступности Docker убивал бы полностью исправный контейнер.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)"

ENTRYPOINT ["./entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
