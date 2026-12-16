---
name: database-sql
description: База данных ECO QUEST на SQL — проектирование схемы, таблицы и связи (пользователи, квизы, вопросы, варианты, игровые сессии, игроки, ответы), миграции, индексы, параметризованные запросы, транзакции и защита от SQL-инъекций. Используй при изменении схемы, написании запросов, репозиториев в app/db и любых вопросах хранения данных.
---

# Database SQL — ECO QUEST

СУБД: SQLite для разработки и тестов, схема совместима с PostgreSQL для продакшена.
Доступ из Python — модуль `sqlite3` (или `psycopg` для PostgreSQL) с **параметризованными** запросами.
Весь SQL живёт в `app/db/` и `migrations/` — не в маршрутах и шаблонах.

## 1. Базовая схема

```sql
CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    email         VARCHAR(254) NOT NULL UNIQUE,
    username      VARCHAR(40)  NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(10)  NOT NULL CHECK (role IN ('teacher', 'student')),
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE quizzes (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       VARCHAR(120) NOT NULL,
    description TEXT,
    is_published BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE questions (
    id         INTEGER PRIMARY KEY,
    quiz_id    INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    text       TEXT    NOT NULL,
    time_limit INTEGER NOT NULL DEFAULT 20 CHECK (time_limit BETWEEN 5 AND 120),
    points     INTEGER NOT NULL DEFAULT 1000 CHECK (points >= 0),
    UNIQUE (quiz_id, position)
);

CREATE TABLE answer_options (
    id          INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    text        VARCHAR(200) NOT NULL,
    is_correct  BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE game_sessions (
    id          INTEGER PRIMARY KEY,
    quiz_id     INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    host_id     INTEGER NOT NULL REFERENCES users(id),
    pin         CHAR(6) NOT NULL,
    status      VARCHAR(12) NOT NULL DEFAULT 'lobby'
                CHECK (status IN ('lobby', 'running', 'finished', 'aborted')),
    started_at  TIMESTAMP,
    finished_at TIMESTAMP
);

CREATE TABLE players (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,  -- NULL для гостя
    nickname    VARCHAR(20) NOT NULL,
    total_score INTEGER NOT NULL DEFAULT 0,
    joined_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, nickname)
);

CREATE TABLE player_answers (
    id               INTEGER PRIMARY KEY,
    player_id        INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    question_id      INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    option_id        INTEGER REFERENCES answer_options(id) ON DELETE SET NULL,
    is_correct       BOOLEAN NOT NULL,
    response_time_ms INTEGER NOT NULL CHECK (response_time_ms >= 0),
    points_awarded   INTEGER NOT NULL DEFAULT 0,
    answered_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (player_id, question_id)        -- один ответ на вопрос
);

CREATE INDEX idx_quizzes_owner        ON quizzes(owner_id);
CREATE INDEX idx_questions_quiz       ON questions(quiz_id, position);
CREATE INDEX idx_options_question     ON answer_options(question_id);
CREATE INDEX idx_sessions_pin_status  ON game_sessions(pin, status);
CREATE INDEX idx_players_session      ON players(session_id, total_score DESC);
CREATE INDEX idx_answers_question     ON player_answers(question_id);
```

Связи: `users 1─N quizzes 1─N questions 1─N answer_options`;
`quizzes 1─N game_sessions 1─N players 1─N player_answers N─1 questions`.

## 2. Правила проектирования

1. Каждая таблица — суррогатный `id INTEGER PRIMARY KEY`; имена таблиц во множественном числе, `snake_case`.
2. Все внешние ключи объявлены явно с осознанным `ON DELETE` (CASCADE / SET NULL / RESTRICT).
3. Бизнес-ограничения — в схеме: `NOT NULL`, `UNIQUE`, `CHECK`. Не полагайся только на Python.
4. Индексы на все FK и на поля фильтрации/сортировки; не создавай лишних.
5. Время храни в UTC.
6. В SQLite включай `PRAGMA foreign_keys = ON;` при каждом подключении.
7. Не храни производные данные без причины; `total_score` — осознанная денормализация для быстрого рейтинга,
   обновляется в той же транзакции, что и `player_answers`.

## 3. Миграции

- Файлы `migrations/NNN_описание.sql` (`001_init.sql`, `002_add_quiz_category.sql`), применяются по порядку.
- Таблица `schema_migrations(version, applied_at)` хранит применённые версии.
- Опубликованную миграцию не редактируют — только новая миграция.
- Деструктивные изменения (DROP, изменение типа) — только после подтверждения пользователя.

## 4. Запросы и безопасность

- **Только параметризованные запросы:**
  ```python
  # Правильно
  cur.execute("SELECT id, title FROM quizzes WHERE owner_id = ?", (user_id,))
  # ЗАПРЕЩЕНО — SQL-инъекция
  cur.execute(f"SELECT * FROM quizzes WHERE owner_id = {user_id}")
  ```
- Имена столбцов для сортировки — только из белого списка, не из пользовательского ввода.
- Явный список столбцов вместо `SELECT *`; `password_hash` никогда не выбирается в публичные запросы.
- Многошаговые изменения (сохранение ответа + обновление очков, создание квиза с вопросами) — в транзакции:
  ```python
  with conn:  # commit или rollback автоматически
      conn.execute("INSERT INTO player_answers (...) VALUES (?, ?, ?, ?, ?, ?)", params)
      conn.execute("UPDATE players SET total_score = total_score + ? WHERE id = ?", (pts, pid))
  ```
- Избегай N+1: загружай вопросы с вариантами одним `JOIN` или двумя запросами с `IN (...)`.
- Пагинация `LIMIT ? OFFSET ?` для списков.
- Подключение — одно на запрос (`g.db`), закрывается в `teardown_appcontext`.
- Учётные данные БД — только из переменных окружения.

## 5. Полезные запросы

```sql
-- Рейтинг сессии
SELECT p.nickname, p.total_score,
       COALESCE(SUM(a.response_time_ms), 0) AS total_time,
       RANK() OVER (ORDER BY p.total_score DESC, COALESCE(SUM(a.response_time_ms),0) ASC) AS rank
FROM players p
LEFT JOIN player_answers a ON a.player_id = p.id
WHERE p.session_id = ?
GROUP BY p.id
ORDER BY rank
LIMIT 10;

-- Статистика по вопросу
SELECT o.id, o.text, COUNT(a.id) AS votes
FROM answer_options o
LEFT JOIN player_answers a ON a.option_id = o.id
WHERE o.question_id = ?
GROUP BY o.id;
```

## Чек-лист проверки

- [ ] Все запросы параметризованы, нет f-строк и конкатенации с данными пользователя.
- [ ] Внешние ключи и `ON DELETE` заданы, `PRAGMA foreign_keys = ON` включён.
- [ ] Ограничения `NOT NULL` / `UNIQUE` / `CHECK` отражают правила предметной области.
- [ ] Индексы на FK и поля фильтрации/сортировки.
- [ ] Связанные изменения выполняются в транзакции.
- [ ] Нет `SELECT *` и утечки `password_hash`.
- [ ] Изменение схемы оформлено новой миграцией, старые не изменены.
- [ ] Запросы совместимы с SQLite и PostgreSQL (или различия изолированы).
- [ ] Нет N+1 запросов в списках.
- [ ] Есть тесты репозиториев на временной БД (skill `testing-debugging`).
