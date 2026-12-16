---
name: flask-backend
description: Серверная разработка ECO QUEST на Python и Flask — фабрика приложения, Blueprints, маршруты, REST JSON API, конфигурация, сервисный слой, авторизация и обработка ошибок. Используй при создании или изменении любого серверного кода Flask, эндпоинтов, форм, сессий и бизнес-логики (кроме Socket.IO событий — для них realtime-game).
---

# Flask Backend — ECO QUEST

Стек: Python 3.11+, Flask, Jinja2, Werkzeug. Запрещены Node.js, TypeScript, сторонние фронтенд-фреймворки.
Общая архитектура описана в `CLAUDE.md` в корне проекта — сверяйся с ней.

## 1. Структура приложения

- **Фабрика приложения** `create_app(config_name)` и экземпляр `socketio` — в `app/__init__.py`.
  Модули, ссылающиеся на `socketio`, импортируются внутри `create_app` (нет циклических импортов).
- Небольшое число модулей по направлениям (не создавай файл на каждую функцию):
  - `app/routes/public.py` — Blueprints `main` (главная, вход по PIN/QR, экран игрока) и `api` (`/api/v1`);
  - `app/routes/admin.py` — Blueprint `admin` (панель, наборы/вопросы, проведение игры, история, результаты);
  - `app/auth.py` — вход/выход, пароли, лимит попыток, `load_current_admin`, `admin_required`;
  - `app/management.py` — валидация наборов/вопросов, проверка владения, очистка истории;
  - `app/game/` — `rules.py`, `state.py`, `service.py` (см. skill `realtime-game`);
  - `app/helpers.py` — ошибки и JSON-ответы, CSRF, загрузка изображений, CSV;
  - `app/db/` — подключение, миграции, SQL-запросы (skill `database-sql`).
- Маршрут не содержит SQL и сложных вычислений — только валидацию и вызов функций модулей выше.

## 2. Правила маршрутов

1. Маршрут = валидация входа → вызов сервиса → формирование ответа. Не более ~20 строк.
2. Явно указывай методы: `@bp.route("/quizzes", methods=["GET", "POST"])`.
3. HTML-маршруты возвращают `render_template(...)`; после успешного POST — `redirect` (PRG-паттерн).
4. API-маршруты возвращают JSON единого формата:
   ```json
   {"ok": true, "data": {...}}
   {"ok": false, "error": {"code": "QUIZ_NOT_FOUND", "message": "Квиз не найден"}}
   ```
5. Правильные HTTP-коды: 200/201 — успех, 400 — неверные данные, 401 — не авторизован,
   403 — нет прав, 404 — не найдено, 409 — конфликт, 422 — ошибка валидации, 500 — сбой.
6. Никогда не доверяй `request.json` / `request.form`: проверяй наличие полей, типы, длины, диапазоны.
   Используй `request.get_json(silent=True)` и возвращай 400, если тело не JSON.
7. Идентификаторы в URL — через конвертеры: `/quizzes/<int:quiz_id>`.

## 3. Сервисный слой

- Функции сервисов чистые по возможности: принимают данные, возвращают результат или бросают
  доменное исключение (`NotFoundError`, `PermissionDeniedError`, `ValidationError`).
- Централизованные обработчики `@app.errorhandler(...)` превращают доменные исключения в ответы.
- Логика подсчёта очков и правильности ответов — в `app/game/rules.py`, используется и REST, и Socket.IO.

## 4. Авторизация и безопасность

- Пароли: `werkzeug.security.generate_password_hash` / `check_password_hash`. Никогда не храни открытый пароль.
- Сессия Flask: `SECRET_KEY` только из переменной окружения; `SESSION_COOKIE_HTTPONLY=True`,
  `SESSION_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_SECURE=True` в продакшене.
- Декоратор `@admin_required` и загрузка `g.admin` — в `app/auth.py`.
- Проверяй **владение ресурсом** (`management.get_owned_set/get_owned_room`): ведущий меняет только своё.
- CSRF-защита для всех HTML-форм (токен в шаблоне); JSON API — проверка заголовка/токена.
- Ограничивай размер запроса: `MAX_CONTENT_LENGTH`.
- Не выводи трассировки и SQL-ошибки пользователю; логируй их через `app.logger`.
- Шаблоны Jinja2 экранируют вывод автоматически — не используй `|safe` для пользовательских данных.

## 5. Конфигурация

- `config.py`: классы `Config`, `DevelopmentConfig`, `TestingConfig`, `ProductionConfig`.
- Секреты и строки подключения — из `os.environ` (допустим `.env` + `python-dotenv` локально, `.env` в `.gitignore`).
- `DEBUG=False` в продакшене всегда.
- Запуск через `socketio.run(app)` в `run.py` (а не `app.run`), так как используется Flask-SocketIO.

## 6. Стиль кода

- PEP 8, type hints, docstrings на русском для публичных функций.
- Импорты: стандартная библиотека → сторонние → локальные.
- Никаких `print` для отладки в итоговом коде — `app.logger.debug/info/warning/error`.
- Зависимости фиксируются в `requirements.txt` с версиями.

## Пример эндпоинта

```python
@api_bp.post("/quizzes")
@login_required
@role_required("teacher")
def create_quiz():
    payload = request.get_json(silent=True)
    if payload is None:
        return error_response("BAD_JSON", "Ожидается JSON", 400)
    title = (payload.get("title") or "").strip()
    if not 3 <= len(title) <= 120:
        return error_response("VALIDATION", "Название: от 3 до 120 символов", 422)
    quiz = quiz_service.create_quiz(owner_id=g.user.id, title=title)
    return success_response(quiz.to_dict(), 201)
```

## Чек-лист проверки

- [ ] Код находится в правильном слое (route / service / db), маршрут тонкий.
- [ ] Используется фабрика `create_app`, Blueprint зарегистрирован.
- [ ] Все входные данные валидируются; неверный ввод даёт 400/422, а не 500.
- [ ] Ответы API в едином формате `{ok, data | error}` с корректными HTTP-кодами.
- [ ] Проверены аутентификация, роль и владение ресурсом.
- [ ] Нет SQL-конкатенации строк, нет открытых паролей, секреты не в коде.
- [ ] CSRF-защита для форм, `|safe` не применяется к пользовательскому вводу.
- [ ] Ошибки логируются, пользователь видит понятное сообщение на русском.
- [ ] Новые зависимости добавлены в `requirements.txt`, запрещённых технологий нет.
- [ ] Написаны/обновлены тесты (skill `testing-debugging`), `pytest` проходит.
