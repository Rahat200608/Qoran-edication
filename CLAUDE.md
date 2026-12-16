# ECO QUEST — руководство для Claude Code

ECO QUEST (ранее EDU QUEST) — экологическая образовательная платформа с играми в реальном времени:
«Эко-ребусы» и «Правда или ложь». Слоган: «Исследуй. Узнавай. Сохраняй».
Администратор (ведущий) создаёт игровую комнату из набора вопросов, игроки-гости подключаются
по QR-коду или PIN, отвечают на время, получают очки, а рейтинг обновляется у всех мгновенно.

> Статус: проект готов, прогресс и решения — в `PROJECT_STATUS.md`. Папка проекта и файл БД сохраняют
> старое имя (`EDU QUEST`, `instance/eduquest.db`), чтобы не потерять данные.
> Не переписывай рабочий код без необходимости; после изменений запускай `pytest`.

## Технологический стек (строго)

| Слой | Технологии |
|------|------------|
| Фронтенд | HTML5, CSS3, Vanilla JavaScript (ES2020+, без сборщиков) |
| Бэкенд | Python 3.11+, Flask |
| Реальное время | Flask-SocketIO (клиент — `socket.io.js`) |
| База данных | SQL (SQLite для разработки; схема совместима с PostgreSQL) |
| Тесты | pytest, pytest-flask, клиент `socketio.test_client` |

### Запрещено

- **React, Vue, Angular, Svelte** и любые другие фронтенд-фреймворки.
- **Node.js** (включая npm, сборщики Webpack/Vite, серверы на Express).
- **TypeScript** — только чистый JavaScript.
- **Tailwind CSS**, Bootstrap и прочие CSS-фреймворки — только собственный CSS.
- jQuery — не нужен, используем нативный DOM API.
- ORM-магия, скрывающая SQL, без согласования (допустим `sqlite3`/`psycopg` с параметризованными запросами).

Если задача кажется требующей запрещённой технологии — предложи решение на разрешённом стеке
и спроси пользователя, а не добавляй зависимость молча.

## Архитектура

```
Браузер (HTML/CSS/JS)
   │  HTTP (страницы, REST JSON)        WebSocket (Socket.IO события)
   ▼                                     ▼
Flask app ──── blueprints (routes) ──── Flask-SocketIO handlers
   │                                     │
   └──────── services (бизнес-логика, игровое состояние) ────────┘
                         │
                     db (SQL-запросы, репозитории)
                         │
                    SQL база данных
```

### Структура каталогов

```
EDU QUEST/
├── CLAUDE.md, PROJECT_STATUS.md, requirements.txt
├── run.py                    # точка входа: socketio.run(app)
├── config.py                 # конфигурация (Dev/Test/Prod), секреты из env
├── app/
│   ├── __init__.py           # create_app() + экземпляр socketio, обработчики ошибок
│   ├── auth.py               # пароли, лимит попыток, вход/выход, admin_required
│   ├── helpers.py            # ошибки/JSON-ответы, CSRF, загрузка изображений, CSV, plural
│   ├── management.py         # наборы и вопросы, проверка владения, очистка истории
│   ├── sockets.py            # обработчики Socket.IO (только валидация → game.service)
│   ├── routes/               # Blueprints: public.py (main + api), admin.py
│   ├── game/                 # rules.py (типы игр, очки), state.py (Room, GameManager),
│   │                         # service.py (комнаты, PIN/QR, игровой цикл)
│   ├── db/                   # __init__.py (SQLite/PostgreSQL, миграции, CLI, демо-наборы), repositories.py (SQL),
│   │                         # backup.py (перенос SQLite→PG, резервные копии)
│   ├── templates/            # base.html, partials/_ui.html, public/*, admin/*
│   └── static/               # css/ (base, components, pages/*), js/, img/ (иконки, фоны)
├── migrations/               # SQL-миграции SQLite 001_init.sql ...; migrations/postgres/ — те же для PostgreSQL
├── render.yaml, gunicorn.conf.py  # сервер: Render Free + Neon + Cloudinary, 1 воркер gunicorn (gthread)
└── tests/                    # pytest: unit, api, db, sockets, scenarios
```

Дизайн: палитра лес `#173D2B` · мох `#398653` · росток `#B8DDA0` · пергамент `#F4F1E6` · янтарь `#E9B957`;
шрифты Montserrat Alternates (заголовки) + Onest (интерфейс, буквы в игре — однозначные глифы).
Фотографии природы — настоящие снимки Unsplash в `static/img/photos/` (авторы в README там же);
без файла показывается ровный цветной фон (`helpers.photo_path`). Нарисованные иллюстрации не используются.

Настройки игры задаются в комнате ожидания ведущего и хранятся в `rooms`: основные баллы, бонус за скорость
(вкл/выкл, максимум), режим перехода (`auto` по умолчанию / `manual`) и пауза 2–10 с. Баллы и переходы
считает только сервер (`game/rules.calculate_points`, `game/service._schedule_advance`).

Навигация ведущего: «Панель» (наборы, запуск игры) · «История» (завершённые соревнования) · «Выйти».
Страницы участника (`/join`, `/join/<PIN>`, `/play/<PIN>`) — без меню.

### Основные сущности

- **Admin** — ведущий (таблица `admins`).
- **QuestionSet** — набор вопросов одного типа игры (`rebus` / `truth_or_lie`).
- **Question** — ребус (ответ + допустимые варианты) или утверждение (правда/ложь), с изображением.
- **Room** — проведённая игра по набору, с PIN и QR-кодом.
- **Player** — участник конкретной сессии (может быть гостем с ником).
- **PlayerAnswer** — ответ игрока на вопрос, время ответа, начисленные очки.

### Ключевые принципы

1. **Сервер — источник истины.** Правильность ответа, очки, таймер и рейтинг считает только сервер.
   Клиент никогда не получает правильный ответ до окончания вопроса.
2. **Тонкие маршруты, толстые сервисы.** Routes и socket-handlers только валидируют вход
   и вызывают функции модулей; логика — в `game/`, `management.py`, `auth.py`.
3. **Фабрика приложения** `create_app(config)` — для тестируемости.
4. **Безопасность по умолчанию:** параметризованные SQL-запросы, хеширование паролей
   (`werkzeug.security`), CSRF для форм, экранирование вывода (Jinja2 autoescape, `textContent` в JS),
   секреты только из переменных окружения.
5. **Прогрессивное улучшение:** страницы рендерятся Jinja2, JS добавляет интерактивность.
6. **Mobile-first адаптивность** — ученики чаще всего играют с телефона.

## Соглашения по коду

- Python: PEP 8, type hints, docstrings для публичных функций, `snake_case`.
- JavaScript: ES-модули (`<script type="module">`), `const`/`let`, `camelCase`, без глобальных переменных.
- CSS: CSS-переменные в `:root`, методология BEM (`.quiz-card__title--active`).
- SQL: ключевые слова ВЕРХНИМ регистром, таблицы во множественном числе `snake_case`.
- Socket.IO события: `snake_case`, глагол + объект: `join_room`, `submit_answer`, `question_started`.
- Комментарии и пользовательский интерфейс — на русском; идентификаторы — на английском.

## Skills проекта

Подробные инструкции лежат в `.claude/skills/`. Используй соответствующий skill перед работой в его области:

| Skill | Когда использовать |
|-------|--------------------|
| `flask-backend` | маршруты, Blueprints, REST API, конфигурация, сервисы, авторизация |
| `realtime-game` | Socket.IO, комнаты, таймеры, приём ответов, подсчёт очков, рейтинг |
| `frontend-ui` | HTML-шаблоны, CSS, Vanilla JS, адаптивность, доступность |
| `database-sql` | схема, миграции, связи, запросы, индексы, безопасность данных |
| `testing-debugging` | pytest, тесты API и сокетов, игровые сценарии, поиск ошибок |

## Команды (после начала разработки)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run.py
pytest -q
$env:ECOQUEST_TEST_DB="postgres"; pytest -q   # те же тесты на PostgreSQL (pgserver)
```
