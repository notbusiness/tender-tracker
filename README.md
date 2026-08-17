# Tender Tracker

Микросервис трекинга статуса тендеров: FastAPI + PostgreSQL + SQLAlchemy 2.0 (async).

Решение **Задания 6** тестового задания — REST-сервис для создания тендеров, управления
их жизненным циклом (`Черновик → Активен → Выигран / Проигран`) и полного аудита каждого
изменения статуса (**кто** изменил, **когда** и **почему**) в отдельной таблице истории.

Дополнительно включены артефакты **Задания 9**: `Dockerfile`, `docker-compose.yml`
на три сервиса и пайплайн GitHub Actions с линтерами.

> **Подробное описание логики решения, алгоритмов и принятых компромиссов —
> в [SOLUTION.md](SOLUTION.md).**

---

## Главная гарантия

Изменение статуса и запись в журнал аудита выполняются **одной транзакцией**.
Ситуация «статус изменён, а в истории пусто» невозможна структурно, а не по договорённости.

---

## Быстрый старт

### Вариант 1: Docker (рекомендуемый)

Поднимает приложение, PostgreSQL и Redis; миграции применяются автоматически.

```bash
docker compose up --build
```

Сервис доступен на `http://localhost:8000`, интерактивная документация —
на `http://localhost:8000/docs`.

### Вариант 2: локально на SQLite

Не требует ни Docker, ни PostgreSQL.

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
alembic upgrade head && uvicorn app.main:app --reload
```

На Windows активация окружения выполняется командой `.venv\Scripts\activate`.

---

## Проверка решения

```bash
pytest -q
```

```bash
black --check . && flake8 .
```

```bash
alembic upgrade head && alembic check
```

`alembic check` должен ответить `No new upgrade operations detected` — это подтверждает,
что миграция в точности соответствует моделям.

---

## Пример использования

Все изменяющие запросы требуют заголовок `X-Actor-Id` — это автор изменения для журнала
аудита. В production он извлекается из проверенного шлюзом JWT.

**1. Создать тендер** (всегда появляется в статусе «Черновик»)

```bash
curl -X POST http://localhost:8000/api/v1/tenders -H "Content-Type: application/json" -H "X-Actor-Id: ivanov@example.com" -d '{"registry_number":"0173100004521000123","title":"Поставка серверного оборудования","customer_name":"ГБУ ЦИТ","initial_price":"4500000.00"}'
```

**2. Опубликовать** (`Черновик → Активен`, причина не требуется)

```bash
curl -X POST http://localhost:8000/api/v1/tenders/<ID>/status -H "Content-Type: application/json" -H "X-Actor-Id: ivanov@example.com" -d '{"to_status":"active"}'
```

**3. Зафиксировать победу** (`Активен → Выигран`, причина обязательна)

```bash
curl -X POST http://localhost:8000/api/v1/tenders/<ID>/status -H "Content-Type: application/json" -H "X-Actor-Id: ivanov@example.com" -d '{"to_status":"won","reason":"Опубликован протокол подведения итогов","expected_current_status":"active"}'
```

**4. Посмотреть журнал аудита**

```bash
curl http://localhost:8000/api/v1/tenders/<ID>/history
```

Ответ:

```json
{
  "items": [
    {
      "id": 1,
      "from_status": null,
      "to_status": "draft",
      "changed_by": "ivanov@example.com",
      "reason": "Тендер зарегистрирован в системе",
      "changed_at": "2026-08-17T09:15:04.120Z",
      "transition_label": "Тендер создан со статусом «Черновик»"
    },
    {
      "id": 2,
      "from_status": "draft",
      "to_status": "active",
      "changed_by": "ivanov@example.com",
      "reason": null,
      "changed_at": "2026-08-17T09:16:41.882Z",
      "transition_label": "Черновик → Активен"
    },
    {
      "id": 3,
      "from_status": "active",
      "to_status": "won",
      "changed_by": "ivanov@example.com",
      "reason": "Опубликован протокол подведения итогов",
      "changed_at": "2026-08-17T09:20:13.507Z",
      "transition_label": "Активен → Выигран"
    }
  ],
  "total": 3,
  "limit": 20,
  "offset": 0
}
```

---

## Эндпоинты

| Метод | Путь | Назначение |
|---|---|---|
| `POST` | `/api/v1/tenders` | Создать тендер (всегда «Черновик») |
| `GET` | `/api/v1/tenders` | Список: фильтры `status`, `customer`, `q` + пагинация |
| `GET` | `/api/v1/tenders/{id}` | Карточка тендера |
| `PATCH` | `/api/v1/tenders/{id}` | Частичное обновление карточки (без статуса) |
| `POST` | `/api/v1/tenders/{id}/status` | **Смена статуса с записью в журнал** |
| `GET` | `/api/v1/tenders/{id}/history` | Журнал аудита |
| `DELETE` | `/api/v1/tenders/{id}` | Удалить тендер вместе с историей |
| `GET` | `/api/v1/meta/status-transitions` | Матрица переходов для клиента |
| `GET` | `/health/live` | Liveness: процесс жив |
| `GET` | `/health/ready` | Readiness: БД доступна |

---

## Жизненный цикл тендера

```
            ┌─────────┐    публикация     ┌──────────┐
            │  DRAFT  │ ───────────────▶  │  ACTIVE  │
            │Черновик │ ◀───────────────  │ Активен  │
            └─────────┘  отзыв (причина)  └──────────┘
                                            │      │
                        итог торгов (причина обязательна)
                                            ▼      ▼
                                       ┌────────┐ ┌────────┐
                                       │  WON   │ │  LOST  │
                                       │Выигран │ │Проиграл│
                                       └────────┘ └────────┘
                                        терминальные состояния
```

Статусы «Выигран» и «Проиграл» терминальны: итог торгов не переписывается задним числом.
Актуальную матрицу переходов всегда можно получить из `GET /api/v1/meta/status-transitions`.

---

## Конфигурация

Все параметры читаются из переменных окружения с префиксом `APP_` или из файла `.env`
(шаблон — [.env.example](.env.example)). Секретов в коде нет.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `APP_ENVIRONMENT` | `local` | `local` / `testing` / `production`; в production Swagger отключён |
| `APP_DATABASE_URL` | `sqlite+aiosqlite:///./tender_tracker.db` | DSN; обязателен async-драйвер |
| `APP_REDIS_URL` | пусто | Публикация событий о смене статуса; пусто — события отключены |
| `APP_MAX_PAGE_SIZE` | `100` | Верхняя граница размера страницы |
| `APP_DB_ECHO` | `false` | Логировать SQL (только для отладки) |

---

## Структура проекта

```
app/
├── domain/        конечный автомат статусов и доменные исключения (без FastAPI и ORM)
├── models/        ORM-модели: tenders и tender_status_history
├── schemas/       Pydantic-схемы — публичный контракт API
├── repositories/  SQL-запросы; commit не вызывают
├── services/      бизнес-сценарии и границы транзакций
├── api/           роутеры, зависимости, трансляция ошибок в коды HTTP
├── db/            движок, сессии, переносимые типы колонок
└── main.py        сборка приложения
alembic/           миграции схемы
tests/             66 тестов
```

---

## Технологии

Python 3.11+ · FastAPI · Pydantic v2 · SQLAlchemy 2.0 (async) · Alembic · PostgreSQL ·
Redis · pytest · Docker · GitHub Actions

---

## Лицензия

[MIT](LICENSE)
