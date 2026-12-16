-- Quran Quest: начальная схема базы данных
-- Совместима с SQLite и PostgreSQL (кроме типа INTEGER PRIMARY KEY → SERIAL/IDENTITY).

CREATE TABLE admins (
    id            INTEGER PRIMARY KEY,
    username      VARCHAR(40)  NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at TIMESTAMP
);

-- Тематический блок (Куран, Фикх, Акыйда…). Внутри — наборы двух видов: ребус и тест
CREATE TABLE topics (
    id          INTEGER PRIMARY KEY,
    position    INTEGER      NOT NULL DEFAULT 1 CHECK (position >= 1),
    title       VARCHAR(80)  NOT NULL UNIQUE,
    description TEXT,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Набор вопросов для одного типа игры
CREATE TABLE question_sets (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER      NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    topic_id    INTEGER      NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    title       VARCHAR(120) NOT NULL,
    description TEXT,
    game_type   VARCHAR(20)  NOT NULL CHECK (game_type IN ('rebus', 'quiz')),
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Вопрос. Для ребуса: prompt (загадка) + correct_answer (+ accepted_answers через «|»).
-- Для теста: prompt (вопрос) + варианты option_1..option_4 (А–Г) + correct_option (номер верного, 1–4).
CREATE TABLE questions (
    id               INTEGER PRIMARY KEY,
    set_id           INTEGER      NOT NULL REFERENCES question_sets(id) ON DELETE CASCADE,
    position         INTEGER      NOT NULL CHECK (position >= 1),
    prompt           TEXT         NOT NULL,
    image_url        VARCHAR(500),
    hint             VARCHAR(200),
    correct_answer   VARCHAR(100),
    accepted_answers VARCHAR(500),
    option_1         VARCHAR(200),
    option_2         VARCHAR(200),
    option_3         VARCHAR(200),
    option_4         VARCHAR(200),
    correct_option   INTEGER CHECK (correct_option BETWEEN 1 AND 4),
    explanation      TEXT,
    time_limit       INTEGER      NOT NULL DEFAULT 30 CHECK (time_limit BETWEEN 5 AND 120),
    points           INTEGER      NOT NULL DEFAULT 1000 CHECK (points BETWEEN 0 AND 5000),
    UNIQUE (set_id, position),
    CHECK (correct_answer IS NOT NULL OR correct_option IS NOT NULL)
);

-- Игровая комната (проведение игры по набору)
CREATE TABLE rooms (
    id                     INTEGER PRIMARY KEY,
    set_id                 INTEGER     NOT NULL REFERENCES question_sets(id) ON DELETE CASCADE,
    host_id                INTEGER     NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    pin                    CHAR(6)     NOT NULL CHECK (length(pin) = 6),
    status                 VARCHAR(12) NOT NULL DEFAULT 'lobby'
                           CHECK (status IN ('lobby', 'running', 'finished', 'aborted')),
    current_question_index INTEGER     NOT NULL DEFAULT -1,
    created_at             TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at             TIMESTAMP,
    finished_at            TIMESTAMP
);

-- Игрок-гость в конкретной комнате
CREATE TABLE players (
    id            INTEGER PRIMARY KEY,
    room_id       INTEGER     NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    nickname      VARCHAR(20) NOT NULL,
    token         CHAR(32)    NOT NULL UNIQUE,
    avatar        VARCHAR(8)  NOT NULL DEFAULT '',
    total_score   INTEGER     NOT NULL DEFAULT 0 CHECK (total_score >= 0),
    total_time_ms INTEGER     NOT NULL DEFAULT 0 CHECK (total_time_ms >= 0),
    correct_count INTEGER     NOT NULL DEFAULT 0 CHECK (correct_count >= 0),
    is_kicked     INTEGER     NOT NULL DEFAULT 0 CHECK (is_kicked IN (0, 1)),
    joined_at     TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (room_id, nickname)
);

-- Ответ игрока на вопрос (не более одного)
CREATE TABLE player_answers (
    id               INTEGER PRIMARY KEY,
    player_id        INTEGER      NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    question_id      INTEGER      NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    answer_text      VARCHAR(100),
    answer_option    INTEGER CHECK (answer_option BETWEEN 1 AND 4),
    is_correct       INTEGER      NOT NULL CHECK (is_correct IN (0, 1)),
    response_time_ms INTEGER      NOT NULL CHECK (response_time_ms >= 0),
    points_awarded   INTEGER      NOT NULL DEFAULT 0 CHECK (points_awarded >= 0),
    answered_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (player_id, question_id)
);

CREATE INDEX idx_question_sets_owner ON question_sets(owner_id);
CREATE INDEX idx_question_sets_topic ON question_sets(topic_id);
CREATE INDEX idx_questions_set       ON questions(set_id, position);
CREATE INDEX idx_rooms_set           ON rooms(set_id);
CREATE INDEX idx_rooms_host          ON rooms(host_id, created_at);
CREATE INDEX idx_rooms_pin_status    ON rooms(pin, status);
-- PIN уникален среди активных комнат (частичный индекс: SQLite 3.8+ и PostgreSQL)
CREATE UNIQUE INDEX uq_rooms_active_pin ON rooms(pin) WHERE status IN ('lobby', 'running');
CREATE INDEX idx_players_room_score  ON players(room_id, total_score DESC, total_time_ms);
CREATE INDEX idx_answers_question    ON player_answers(question_id);
