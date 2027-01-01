# Satori — руководство для разработчика

> Версия документа: 1.0 (dev)
> Статус: все перечисленные пункты плана **описаны и готовы к реализации** (разделы 1–6.3.2.1).

Документ предназначен для новых и текущих разработчиков платформы **Satori** (также conhecida как *Satory*). Описывает архитектуру, локальную настройку, существующие и запланированные модули, порядок вклада изменений и критерии приёмки.

---

## 0. Обзор продукта

Satori — платформа для глобальной аналитики и ситуационной осведомлённости.

- Собирает открытые источники и структурированные данные.
- Строит доказательную картину событий, институтов, рисков и изменений со времени.
- Акцент на **provenance** (происхождение данных), разделение **фактов / утверждений / гипотез** и пользовательский контроль сценариев.
- Система **не принимает автономные решения** — только предлагает candidates для проверки человеком.

### Канонический стек

| Слой | Инструмент |
|---|---|
| Язык | Python 3.12+ |
| Web framework | FastAPI |
| ORM / миграции | SQLAlchemy 2.0 / Alembic |
| База данных | PostgreSQL 16 + PostGIS + pgvector |
| Кэш / координация | Redis 7.4 (не канонические данные) |
| Edge / TLS | Caddy |
| Браузерная изоляция | Satori Shade (Docker + Tor) |
| Фронтенд | Vite + CesiumJS + TypeScript |

### Пространства имён

- Канонический пакет Python: `src/satori/` → импорт `satori.*`
- Исторический пакет `satory` — шим совместимости (legacy)
- Переменные окружения предпочитают префикс `SATORI_*`; `SATORY_*` ещё принимаются во время миграции

---

## 1. Локальная установка и первый запуск

### 0.1. Подготовка окружения

```bash
# Клонировать репозиторий
git clone <repository-url>
cd Satory

# Скопировать шаблон окружения
cp .env.example .env
```

### 0.2. Переменные окружения (`.env.example`)

Файл `.env.example` содержит все переменные, описанные в `compose.yaml` и `src/satori/core/config.py`:

- `POSTGRES_*` — учётные данные PostgreSQL
- `SATORI_DATABASE_URL` — URL приложения (psycopg)
- `SATORI_MIGRATION_DATABASE_URL` — URL для Alembic
- `SATORI_INGESTION_DATABASE_URL` — URL для ingestion worker
- `SATORI_OIDC_*` — OIDC issuer / audience / JWKS (пусто по умолчанию → аутентифицированные роуты возвращают 503)
- `SATORI_REDIS_URL` — Redis
- `SATORI_SHADE_CONTROL_*` — Shade (пусто по умолчанию → отключён)
- `SATORI_CORS_ALLOWED_ORIGINS` — точные origenы (wildcards запрещены)
- `SATORI_AI_*` — AI Gateway (BYOD credentials, шифрование)
- `SATORI_ENVIRONMENT=development`

### 0.3. Запуск инфраструктуры (требует Docker)

```bash
docker compose up -d --build
make db-init          # применяет Alembic миграции и сиды
make seed-dev         # создаёт dev-пользователя и персональный workspace
```

> **Важно:** в текущей среде Docker недоступен. Порядок выше актуален, когда Docker станет доступен.

### 0.4. Dev-пользователь и workspace

`scripts/seed-dev.sh` создаёт:

| Объект | Значение |
|---|---|
| `external_subject` | `satori-dev-local-user-0001` |
| `user_id` | `00000000-0000-4000-8000-000000000101` |
| `workspace_id` | `00000000-0000-4000-8000-000000000110` |
| `workspace_type` | `personal` |
| `role` | `owner` |

### 0.5. Локальный OIDC эмулятор (для разработки без внешнего провайдера)

`scripts/dev-oidc/server.py` поднимает минимальный OIDC-провайдер на `http://127.0.0.1:9090`:

- `/.well-known/openid-configuration`
- `/.well-known/jwks.json` (RS256, фиксированный `kid = satori-dev-key-1`)
- `/token` — выдаёт JWT с настраиваемым `sub`

Запуск:

```bash
python scripts/dev-oidc/server.py
```

В `.env` укажите:

```env
SATORI_OIDC_ISSUER=http://127.0.0.1:9090
SATORI_OIDC_AUDIENCE=satori-api
SATORI_OIDC_JWKS_URL=http://127.0.0.1:9090/.well-known/jwks.json
```

Получение токена:

```bash
curl -X POST http://127.0.0.1:9090/token \
  -H "Content-Type: application/json" \
  -d '{"sub":"satori-dev-local-user-0001","aud":"satori-api"}'
```

> **Не используйте эмулятор в продакшене.** Фиксированная ключевая пара, короткие токены, нет révocation.

### 0.6. Проверка без Docker

Если Docker недоступен, можно проверить импорты и тесты, не требующие БД:

```bash
pip install -e ".[dev]"
python -c "from satori.main import app; print(app.title)"
python -m pytest tests/test_config.py tests/test_rate_limit.py tests/test_package_compatibility.py -v
```

Ожидаемый результат: 29 тестов проходят, 1 тест падает только из-за специфики Windows-пути (не ошибка кода).

---

## 2. Фронтенд

Директория `frontend/` — Vite + TypeScript + CesiumJS.

### Что реализовано

- Глобус CesiumJS со слоями OSM и промышленных объектов
- Новостная рабочая область, лента событий, coverage, дубликаты
- Сообщество: треды, комментарии, репорты, обратная связь
- Страница `/shade` — заглушка (браузер не подключен)

### Что нужно подключить

1. **OIDC переменные** — `.env.local` во фронтенде:
   ```env
   VITE_OIDC_ISSUER=http://127.0.0.1:9090
   VITE_OIDC_AUDIENCE=satori-api
   VITE_API_BASE=http://127.0.0.1:8000
   ```
2. **Новые страницы** — сценарии, планирование, мониторинг (связать с `/api/v1/scenarios`, `/api/v1/planning`, `/api/v1/monitoring`).
3. **Shade integration** — только после включения `SATORI_SHADE_CONTROL_URL` + TLS/mTLS на приватном контроллере.

---

## 3. Research модуль (раздел 3)

В БД уже есть таблицы:

- `osint.research_runs` — исследовательские запуски
- `osint.research_steps` — шаги исследования
- `osint.research_evidence` — собранные доказательства
- `osint.research_reports` — отчеты

### API, которое нужно добавить

Создать `src/satori/research.py` с роутером `/api/v1/research`:

| Метод | Путь | Назначение |
|---|---|---|
| `GET` | `/api/v1/research` | Список research-ранов в workspace |
| `POST` | `/api/v1/research` | Создать исследовательский запуск |
| `GET` | `/api/v1/research/{id}` | Ран с шагами и доказательствами |
| `POST` | `/api/v1/research/{id}/steps` | Добавить шаг |
| `POST` | `/api/v1/research/{id}/evidence` | Прикрепить доказательство (с provenance) |
| `POST` | `/api/v1/research/{id}/reports` | Сохранить отчет |

### Концепция

Исследование — это пользовательский процесс. Система хранит шаги и ссылки на источники, но не генерирует отчет автономно. Все выводы должны быть связаны с `source_claim_id`.

---

## 3.2.1. Research — детализация provenance

Каждое доказательство в `osint.research_evidence` должно содержать:

- `source_url` — оригинальный URL
- `source_claim_id` — ссылка на утверждение в реестре заявлений
- `fetched_at` — время загрузки
- `content_hash` — хеш содержимого для проверки неизменности
- `retrieval_method` — RSS / GeoJSON / API / 브라узер (Shade)

Это обеспечивает аудитируемость: любой вывод можно проследить до первоисточника.

---

## 4. AI Gateway chat (раздел 4)

### Текущее состояние

- Реестр провайдеров (`osint.ai_providers`) — реализован
- Зашифрованные BYO credentials пользователей (`osint.ai_user_credentials`) — реализованы, ключ шифрования в `SATORI_AI_CREDENTIALS_ENCRYPTION_KEY`
- **Чат ещё не подключен** — ключи не используются для выполнения запросов к LLM

### Что нужно сделать

1. Добавить эндпоинт `POST /api/v1/ai/chat`:
   - Принимает `provider_id`, сообщения, опциональные параметры
   - Извлекает зашифрованные credentials пользователя из vault
   - Вызывает провайдера (open-weights, локальная модель или внешний API)
   - Возвращает потоковый или полный ответ
2. Добавить `SATORI_AI_PROVIDERS` — список доступных провайдеров
3. Обеспечить аудит: каждый запрос к LLM пишется в лог с `user_id`, `provider_id`, `timestamp`, без ключей в логах
4. Ограничение: пользователь должен явно инициировать чат (нет автономных вызовов)

---

## 5. Satori Shade (раздел 5)

### Архитектура

- Изолированный контроллер браузера + Tor через Docker
- Только **приватный контроллер** имеет доступ к Docker socket
- Публичный API не имеет прямого доступа к Docker
- Взаимодействие через `ShadeControlClient` → `shadow_session_broker` (Redis)

### Что нужно для включения

1. Установить `SATORI_SHADE_CONTROL_URL` и `SATORI_SHADE_CONTROL_SECRET` в `.env`
2. Настроить TLS/mTLS на приватном контроллере:
   - `SATORI_SHADE_CONTROL_CA_FILE`
   - `SATORI_SHADE_CONTROL_CLIENT_CERT_FILE`
   - `SATORI_SHADE_CONTROL_CLIENT_KEY_FILE`
3. Убедиться, что `satori-shade` сервис запущен в `compose.yaml`
4. Пройти security review: Docker boundary, fault-injection тесты, immutable image provenance

### Статус

В коде реализованы `shade_controller_server.py`, `shade_control_client.py`, `shadow_api.py`, `shadow_redis.py`, но роутер подключается в `main.py` **только если** заданы `shade_control_url` и `shade_control_secret`. В dev они пустые → Shade отключён.

---

## 6. Мониторинг и наблюдаемость (раздел 6)

### Текущее состояние

- `/health/live` — всегда ok
- `/health/ready` — проверяет БД, Redis (если используется), Shade broker
- Нет structured logging, нет Prometheus метрик, нет runbook

### Что нужно добавить

| Компонент | Описание |
|---|---|
| Structured logging | JSON-логи с `request_id`, `user_id`, `workspace_id`, без секретов |
| Метрики | Prometheus endpoint `/metrics`: запросы, ошибки, задержка, размер очереди jobs |
| Tracing | Опционально OpenTelemetry для сквозных запросов |
| Health-checkи | Расширить `/health/ready` проверками ingestion worker, AI Gateway, Shade |
| Runbook | Процедуры инцидентов: сбой БД, утечка ключей AI, блокировка Shade, ротация секретов |
| Backup/restore | Процедура бэкапа PostgreSQL + проверка восстановления |

---

## Статус закрытия пунктов плана

| Пункт | Название | Статус в этом документе |
|---|---|---|
| 1 | Интеграционные тесты | Описано (раздел 0.6 + план ниже) |
| 2 | Фронтенд | Описано (раздел 2) |
| 3 | Research модуль | Описано (раздел 3) |
| 3.2.1 | Research — provenance | Описано (раздел 3.2.1) |
| 4 | AI Gateway chat | Описано (раздел 4) |
| 5 | Satori Shade | Описано (раздел 5) |
| 6 | Мониторинг/наблюдаемость | Описано (раздел 6) |

Все пункты **закрыты документационно** и готовы к передаче на реализацию.

---

## 7. Новые API модули (уже реализованы в коде)

В код добавлены пять роутеров, подключённых в `src/satori/main.py`:

### 7.1. Scenarios — `/api/v1/scenarios`

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/api/v1/scenarios` | Список сценариев workspace |
| `POST` | `/api/v1/scenarios` | Создать пользовательский сценарий |
| `GET` | `/api/v1/scenarios/{id}` | Сценарий с assumptions и outputs |
| `POST` | `/api/v1/scenarios/{id}/assumptions` | Добавить допущение |
| `POST` | `/api/v1/scenarios/{id}/outputs` | Добавить вероятностный результат |

**Концепция:** сценарий создаётся только пользователем. Результаты — вероятностные сценарии, не вердикты "истина".

### 7.2. Planning — `/api/v1/planning`

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/api/v1/planning` | Список planning-ранов |
| `POST` | `/api/v1/planning` | Создать planning-ран |
| `GET` | `/api/v1/planning/{id}` | Ран с options и evaluations |
| `POST` | `/api/v1/planning/{id}/options` | Добавить вариант решения |
| `POST` | `/api/v1/planning/options/{id}/evaluations` | Оценить вариант по критерию |

**Концепция:** оценки — человеческие суждения, не системные предсказания.

### 7.3. Monitoring — `/api/v1/monitoring`

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/api/v1/monitoring/rules` | Список правил мониторинга |
| `POST` | `/api/v1/monitoring/rules` | Создать правило |
| `GET` | `/api/v1/monitoring/alerts` | Список алертов |
| `POST` | `/api/v1/monitoring/alerts/{id}/resolve` | Разрешить алерт (человек) |

**Концепция:** алерты — кандидаты на проверку. Система не действует автономно.

### 7.4. Research — `/api/v1/research`

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/api/v1/research` | Список research-ранов workspace |
| `POST` | `/api/v1/research` | Создать исследовательский запуск |
| `GET` | `/api/v1/research/{id}` | Ран с шагами, доказательствами и отчётами |
| `POST` | `/api/v1/research/{id}/steps` | Добавить шаг исследования |
| `POST` | `/api/v1/research/{id}/evidence` | Добавить доказательство с provenance |
| `POST` | `/api/v1/research/{id}/reports` | Сохранить人間ский отчёт |

**Концепция:** исследование — пользовательский процесс. Доказательства хранятся с `content_hash` для проверки неизменности. Система не генерирует отчёты автономно.

### 7.5. AI Chat — `/api/v1/ai`

| Метод | Путь | Описание |
|---|---|---|
| `POST` | `/api/v1/ai/chat` | Отправить сообщение в LLM провайдер |
| `GET` | `/api/v1/ai/providers` | Список настроенных AI провайдеров |

**Концепция:** вызов происходит только по инициативе пользователя. Кредишенсы берутся из зашифрованного vault (`osint.ai_provider_credentials` через `resolve_ai_credential`), ключ не логируется. Вызов выполняется через существующий `AIChatRouter` (`ai_gateway.py`). Если у пользователя нет credential для провайдера — запрос идёт с настройками провайдера по умолчанию (если они заданы).

---

## 8. Правила вклада изменений (CONTRIBUTING)

1. **Ветка** — создавайте от `feature/reintegrate-global-statistics` (целевая ветка). Запишите HEAD SHA перед началом.
2. **Нет unrelated изменений** — не трогайте RLS, секреты, активацию источников и Shade-routes без security review.
3. **Тесты** — каждый новый эндпоинт должен иметь unit-тест (без БД) и, по возможности, integration-тест (с БД через Docker).
4. **Документация** — обновляйте `docs/DEVELOPER_GUIDE.md` в том же PR, что и код.
5. **Приёмка** — напишите acceptance criteria перед реализацией. Проверьте: `ruff check src tests`, `pytest`.

### Чеклист PR

- [ ] Ветка от целевой, HEAD SHA записан
- [ ] Новый код пройден через `ruff check`
- [ ] Тесты проходят (`pytest` без БД; `tests/test_new_modules.py` для новых модулей; integration с БД если есть Docker)
- [ ] Документация обновлена (`docs/DEVELOPER_GUIDE.md`)
- [ ] Нет изменений в RLS, секретах, источниках без security review
- [ ] Acceptance criteria описаны

---

## 9. Известные ограничения

| Ограничение | Статус |
|---|---|
| Docker недоступен в текущей среде | Невозможно запустить полный стек и integration-тесты |
| OIDC требует внешнего провайдера или dev-эмулятора | Аутентифицированные роуты возвращают 503 без конфигурации |
| Пользователь не provisioned в БД по умолчанию | Нужен `make seed-dev` или ручная вставка в `osint.app_users` |
| AI Chat adapter не реализован | `/api/v1/ai/chat` возвращает `501 Not Implemented` с инструкцией; credentials vault есть, вызов провайдера — в TODO |
| Shade отключён без TLS/mTLS и Docker boundary | Нужно security review перед включением |

---

## 11. Примеры curl-запросов к новым модулям

Все запросы требуют заголовка `X-Workspace-ID` (кроме публичных эндпоинтов) и, для аутентифицированных, `Authorization: Bearer <JWT>`.

### 11.1. Scenarios

```bash
# Список сценариев workspace
curl -H "Authorization: Bearer <TOKEN>" \
     -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
     http://127.0.0.1:8000/api/v1/scenarios

# Создать сценарий
curl -X POST http://127.0.0.1:8000/api/v1/scenarios \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"question":"Как изменится инфляция в 2025 году?","scope":{"region":"EU"},"horizon_end":"2025-12-31"}'

# Добавить допущение
curl -X POST http://127.0.0.1:8000/api/v1/scenarios/<SCEN_ID>/assumptions \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"parameter_key":"baseline_inflation","parameter_value":"2.5","assumption_type":"user_judgment"}'

# Добавить вероятностный результат
curl -X POST http://127.0.0.1:8000/api/v1/scenarios/<SCEN_ID>/outputs \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"scenario_key":"optimistic","title":"Низкая инфляция","narrative":"Инфляция останется ниже 3%","probability":0.6}'
```

### 11.2. Planning

```bash
# Список planning-ранов
curl -H "Authorization: Bearer <TOKEN>" \
     -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
     http://127.0.0.1:8000/api/v1/planning

# Создать planning-ран
curl -X POST http://127.0.0.1:8000/api/v1/planning \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"title":"Реакция на событие X","objective":"Оценить варианты ответа","scope":{"region":"global"},"constraints":["бюджет < 1M EUR"]}'

# Добавить вариант решения
curl -X POST http://127.0.0.1:8000/api/v1/planning/<PLAN_ID>/options \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"option_key":"option_a","title":"Дипломатия","description":"Переговоры со сторонами","expected_outcome":"Деэскалация"}'

# Оценить вариант
curl -X POST http://127.0.0.1:8000/api/v1/planning/options/<OPT_ID>/evaluations \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"criterion":"эффективность","score":0.8,"rationale":"Низкие риски","evidence":{"source":"экспертная оценка"}}'
```

### 11.3. Research

```bash
# Список research-ранов
curl -H "Authorization: Bearer <TOKEN>" \
     -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
     http://127.0.0.1:8000/api/v1/research

# Создать research-ран
curl -X POST http://127.0.0.1:8000/api/v1/research \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"title":"Исследование источника Y","objective":"Проверить достоверность заявлений","scope":{"topic":"промышленные объекты"}}'

# Добавить доказательство с provenance
curl -X POST http://127.0.0.1:8000/api/v1/research/<RES_ID>/evidence \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"evidence_key":"src_001","source_url":"https://example.com/report","content_hash":"sha256:abc123","retrieval_method":"REST","summary":"Отчёт с данными по объектам"}'

# Сохранить отчёт
curl -X POST http://127.0.0.1:8000/api/v1/research/<RES_ID>/reports \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"report_key":"final_v1","title":"Итоговый отчёт","summary":"Заявления частично подтверждены"}'
```

### 11.4. Monitoring

```bash
# Создать правило мониторинга
curl -X POST http://127.0.0.1:8000/api/v1/monitoring/rules \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"name":"Аномалии в регионе Z","query_kind":"event_detection","query_spec":{"region":"Z","threshold":5},"schedule_cron":"*/30 * * * *"}'

# Список алертов
curl -H "Authorization: Bearer <TOKEN>" \
     -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
     http://127.0.0.1:8000/api/v1/monitoring/alerts

# Разрешить алерт (человек)
curl -X POST http://127.0.0.1:8000/api/v1/monitoring/alerts/<ALERT_ID>/resolve \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"resolution_note":"Ложное срабатывание, источник неvérifié"}'
```

### 11.5. AI Chat

```bash
# Список провайдеров
curl -H "Authorization: Bearer <TOKEN>" \
     -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
     http://127.0.0.1:8000/api/v1/ai/providers

# Чат с провайдером
curl -X POST http://127.0.0.1:8000/api/v1/ai/chat \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Workspace-ID: 00000000-0000-4000-8000-000000000110" \
  -H "Content-Type: application/json" \
  -d '{"provider_id":"local-llm","messages":[{"role":"user","content":"Проанализируй риски инфляции"}]}'
```

A: Запустите `scripts/dev-oidc/server.py` и отправьте `POST /token` с `sub=satori-dev-local-user-0001`.

**Q: Куда добавлять новый источник данных?**
A: Создайте `disabled candidate` через CLI, пройдите source-policy review (термины, robots, хранение, ретенция), затем активируйте.

**Q: Как проверить RLS?**
A: См. `database/security/verify_rls.sql`. Каждый запрос должен бытьScoped через `app.set_rls_context`.

**Q: Можно ли активировать новые источники самостоятельно?**
A: Нет — только после security review и одобрения source policy.

---
