-- Игра «Арабча окуу»: ребёнок читает вслух арабский текст, учитель оценивает чтение
-- («Туура» / «Ката бар» / «Кайра оку»). Очки — за верное чтение плюс бонус за скорость.
-- SQLite не умеет менять CHECK, поэтому question_sets пересоздаётся (внешние ключи на время
-- миграции отключает migrate(), данные копируются целиком).
CREATE TABLE question_sets_new (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER      NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    topic_id    INTEGER      NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    title       VARCHAR(120) NOT NULL,
    description TEXT,
    game_type   VARCHAR(20)  NOT NULL CHECK (game_type IN ('rebus', 'quiz', 'arabic')),
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO question_sets_new (id, owner_id, topic_id, title, description, game_type, created_at, updated_at)
    SELECT id, owner_id, topic_id, title, description, game_type, created_at, updated_at FROM question_sets;
DROP TABLE question_sets;
ALTER TABLE question_sets_new RENAME TO question_sets;
CREATE INDEX idx_question_sets_owner ON question_sets(owner_id);
CREATE INDEX idx_question_sets_topic ON question_sets(topic_id);

-- Порядок чтения: all — все читают одновременно, turns — по очереди (читающего выбирает учитель)
ALTER TABLE rooms ADD COLUMN reading_mode VARCHAR(10) NOT NULL DEFAULT 'all' CHECK (reading_mode IN ('all', 'turns'));
